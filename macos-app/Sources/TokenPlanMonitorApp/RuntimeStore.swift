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
/// C event callbacks off the callback stack on a background serial queue with
/// monotonic `revision` protection, and publishes snapshots on `@MainActor`.
@MainActor
final class RuntimeStore: ObservableObject {
    nonisolated static let observedEventKinds: Set<UInt32> = [
        TpmEventKind.snapshotUpdated.rawValue,
        TpmEventKind.configChanged.rawValue,
        TpmEventKind.proxyStatusChanged.rawValue
    ]

    private final class CoalesceState: @unchecked Sendable {
        let lock = NSLock()
        let coalesceDelayMs: Int
        var isShutDown = false
        var pendingRevision: UInt64 = 0
        var pendingWorkItem: DispatchWorkItem?

        init(coalesceDelayMs: Int) {
            self.coalesceDelayMs = max(1, coalesceDelayMs)
        }
    }

    let runtime: FFIBridge.Runtime?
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

    init(dataDir: String, autoStart: Bool = false, coalesceDelayMs: Int = 75) {
        coalesceState = CoalesceState(coalesceDelayMs: coalesceDelayMs)
        let rt = FFIBridge.Runtime(dataDir: dataDir)
        runtime = rt
        abiVersion = tpm_ffi_abi_version()
        guard let rt = rt else {
            lastError = "无法创建 tpm-ffi 运行时"
            return
        }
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

    /// Schedules an off-callback-stack debounced snapshot read on `coalescerQueue`.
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

    nonisolated private func performBackgroundSnapshotRead(targetRevision: UInt64) {
        coalesceState.lock.lock()
        guard !coalesceState.isShutDown else {
            coalesceState.lock.unlock()
            return
        }
        let latestRequested = max(targetRevision, coalesceState.pendingRevision)
        coalesceState.pendingWorkItem = nil
        coalesceState.lock.unlock()

        Task { @MainActor [weak self] in
            self?.readAndPublishSnapshot(requestedRevision: latestRequested)
        }
    }

    @MainActor
    private func readAndPublishSnapshot(requestedRevision: UInt64) {
        guard !isShutDownMain, let runtime = runtime else { return }
        let queue = coalescerQueue
        let state = coalesceState
        queue.async { [weak self, runtime] in
            state.lock.lock()
            let stopped = state.isShutDown
            state.lock.unlock()
            guard !stopped else { return }
            let json = (try? runtime.snapshotJSON()) ?? ""
            guard let parsed = FFIModelAdapter.snapshot(fromJSON: json) else {
                Task { @MainActor [weak self] in
                    guard let self, !self.isShutDownMain else { return }
                    self.lastError = "快照 JSON 解析失败"
                }
                return
            }
            let effectiveRev = max(requestedRevision, parsed.revision)
            Task { @MainActor [weak self] in
                guard let self else { return }
                _ = self.applyParsedSnapshot(
                    parsed,
                    revision: effectiveRev,
                    allowEqualRevision: false
                )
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
