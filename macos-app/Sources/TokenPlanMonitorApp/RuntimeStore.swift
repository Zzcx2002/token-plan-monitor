import CTpmFfi
import Foundation
import SwiftUI

extension DashboardSnapshot {
    static let empty = DashboardSnapshot(
        planName: "尚未配置",
        provider: "volcengine",
        offline: true,
        updatedAt: "",
        quotaUsed: 0,
        quotaTotal: 0,
        tokens: .zero,
        history: [],
        agents: [],
        models: [],
        accounts: [],
        agentGroups: [],
        staleHint: "尚无成功查询记录",
        resetPending: false
    )
}

/// Live `tpm-ffi` v2 runtime store. Holds the owned runtime handle, coalesces
/// C event callbacks and decodes `SnapshotDto` on `coalescerQueue`, then performs
/// a single `@MainActor` write to `@Published snapshot` with monotonic `revision` guard (`DC-4`).
@MainActor
final class RuntimeStore: ObservableObject {
    typealias SnapshotFetcher = @Sendable () -> String?

    nonisolated static let observedEventKinds: Set<UInt32> = [
        TpmEventKind.snapshotUpdated.rawValue,
        TpmEventKind.configChanged.rawValue,
        TpmEventKind.proxyStatusChanged.rawValue
    ]

    private final class CoalesceState: @unchecked Sendable {
        let lock = NSLock()
        let coalesceDelayMs: Int
        let snapshotFetcher: SnapshotFetcher
        var isShutDown = false
        var pendingRevision: UInt64 = 0
        var pendingWorkItem: DispatchWorkItem?
        var backgroundFetchCount: Int = 0

        init(coalesceDelayMs: Int, snapshotFetcher: @escaping SnapshotFetcher) {
            self.coalesceDelayMs = max(1, coalesceDelayMs)
            self.snapshotFetcher = snapshotFetcher
        }
    }

    nonisolated let runtime: FFIBridge.Runtime?
    private let callbackBox = FFIBridge.CallbackBox()
    private let coalescerQueue = DispatchQueue(
        label: "com.tpm.runtime.coalescer",
        qos: .utility
    )
    private let coalesceState: CoalesceState
    private var isShutDownMain = false

    @Published private(set) var snapshot: DashboardSnapshot = .empty
    @Published private(set) var abiVersion: UInt32 = FFIBridge.expectedABIVersion
    @Published private(set) var scopeHash: String = ""
    @Published private(set) var selfCheckJSON: String = ""
    @Published private(set) var lastError: String?
    @Published private(set) var lastAppliedRevision: UInt64 = 0
    @Published private(set) var coalescedReloadCount: Int = 0
    private(set) var started: Bool = false

    var callbackBoxRef: FFIBridge.CallbackBox { callbackBox }

    var coalescedBackgroundFetchCount: Int {
        coalesceState.lock.lock()
        defer { coalesceState.lock.unlock() }
        return coalesceState.backgroundFetchCount
    }

    init(
        dataDir: String,
        autoStart: Bool = false,
        coalesceDelayMs: Int = 75,
        snapshotFetcher: SnapshotFetcher? = nil
    ) {
        let rt = FFIBridge.Runtime(dataDir: dataDir)
        runtime = rt
        let fetcher: SnapshotFetcher = snapshotFetcher ?? { [weak rt] in
            try? rt?.snapshotJSON()
        }
        coalesceState = CoalesceState(coalesceDelayMs: coalesceDelayMs, snapshotFetcher: fetcher)
        abiVersion = tpm_ffi_abi_version()
        guard let rt = rt else {
            lastError = "无法创建 tpm-ffi 运行时"
            return
        }
        _ = AgentCatalogRegistry.hydrate(runtime: rt)
        callbackBox.setStore(self)
        _ = rt.registerCallback(box: callbackBox)
        scopeHash = (try? rt.scopeHash()) ?? ""
        _ = rt.refresh()
        reloadFromSnapshot(minimumRevision: 0)
        // Skip Keychain probe on startup so cold launches emit zero ACL prompts.
        selfCheckJSON = rt.selfCheckJSON(skipVault: true)
        if autoStart {
            if rt.start() == 0 {
                started = true
            }
        }
    }

    func startIfNeeded() {
        guard !isShutDownMain, !started, let runtime = runtime else { return }
        if runtime.start() == 0 {
            started = true
        }
    }

    func reload() {
        guard !isShutDownMain, let runtime = runtime else { return }
        _ = runtime.refresh()
        reloadFromSnapshot(minimumRevision: lastAppliedRevision)
    }

    /// Hop 1 (`coalescerQueue`): debounce callback events and fetch/decode off the main thread.
    nonisolated func enqueueCoalescedReload(kind: UInt32, revision: UInt64) {
        guard Self.observedEventKinds.contains(kind) else { return }
        coalesceState.lock.lock()
        guard !coalesceState.isShutDown else {
            coalesceState.lock.unlock()
            return
        }
        coalesceState.pendingRevision = max(coalesceState.pendingRevision, revision)
        coalesceState.pendingWorkItem?.cancel()
        let delayMs = coalesceState.coalesceDelayMs
        let targetRevision = coalesceState.pendingRevision
        let item = DispatchWorkItem { [weak self] in
            self?.performBackgroundSnapshotRead(targetRevision: targetRevision)
        }
        coalesceState.pendingWorkItem = item
        coalesceState.lock.unlock()
        coalescerQueue.asyncAfter(deadline: .now() + .milliseconds(delayMs), execute: item)
    }

    /// Executes directly on `coalescerQueue`, then performs Hop 2: a single `@MainActor` publish.
    nonisolated private func performBackgroundSnapshotRead(targetRevision: UInt64) {
        coalesceState.lock.lock()
        guard !coalesceState.isShutDown else {
            coalesceState.lock.unlock()
            return
        }
        let latestRequested = max(targetRevision, coalesceState.pendingRevision)
        let fetcher = coalesceState.snapshotFetcher
        coalesceState.pendingWorkItem = nil
        coalesceState.backgroundFetchCount += 1
        coalesceState.lock.unlock()

        let json = fetcher() ?? ""
        let parsed = FFIModelAdapter.snapshot(fromJSON: json)

        coalesceState.lock.lock()
        let stopped = coalesceState.isShutDown
        coalesceState.lock.unlock()
        guard !stopped else { return }

        Task { @MainActor [weak self] in
            guard let self, !self.isShutDownMain else { return }
            if let parsed {
                let effectiveRev = max(latestRequested, parsed.revision)
                _ = self.applyParsedSnapshot(
                    parsed,
                    revision: effectiveRev,
                    allowEqualRevision: false
                )
            } else {
                self.lastError = "快照 JSON 解析失败"
            }
        }
    }

    @discardableResult
    func applyParsedSnapshot(
        _ parsed: DashboardSnapshot,
        revision: UInt64,
        allowEqualRevision: Bool = false
    ) -> Bool {
        guard !isShutDownMain else { return false }
        let stale = allowEqualRevision
            ? (revision < lastAppliedRevision)
            : (revision <= lastAppliedRevision)
        if stale { return false }
        lastAppliedRevision = revision
        snapshot = parsed
        abiVersion = parsed.abiVersion
        lastError = nil
        coalescedReloadCount += 1
        return true
    }

    private func reloadFromSnapshot(minimumRevision: UInt64) {
        guard !isShutDownMain, let runtime = runtime else { return }
        let json = (try? runtime.snapshotJSON()) ?? ""
        if let parsed = FFIModelAdapter.snapshot(fromJSON: json) {
            let effectiveRev = max(minimumRevision, parsed.revision)
            _ = applyParsedSnapshot(
                parsed,
                revision: effectiveRev,
                allowEqualRevision: true
            )
        } else {
            lastError = "快照 JSON 解析失败"
        }
    }

    /// Strict teardown order: unregister callback -> stop collector -> drain queue -> release box -> free handle.
    func shutdown() {
        guard !isShutDownMain else { return }
        isShutDownMain = true
        coalesceState.lock.lock()
        coalesceState.isShutDown = true
        coalesceState.pendingWorkItem?.cancel()
        coalesceState.pendingWorkItem = nil
        coalesceState.lock.unlock()

        runtime?.unregisterAndStop()
        started = false
        coalescerQueue.sync {}
        runtime?.releaseCallbackBox()
        callbackBox.clearTarget()
        _ = runtime?.freeHandle()
    }
}
