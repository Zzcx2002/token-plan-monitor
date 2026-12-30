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

/// Live `tpm-ffi` v2 runtime store. Holds the owned runtime handle, registers the event
/// callback, and decodes immutable snapshot JSON into `DashboardSnapshot`.
@MainActor
final class RuntimeStore: ObservableObject {
    let runtime: FFIBridge.Runtime?
    private let callbackBox = FFIBridge.CallbackBox()
    @Published private(set) var snapshot: DashboardSnapshot = .empty
    @Published private(set) var abiVersion: UInt32 = FFIBridge.expectedABIVersion
    @Published private(set) var scopeHash: String = ""
    @Published private(set) var selfCheckJSON: String = ""
    @Published private(set) var lastError: String?
    private(set) var started: Bool = false

    init(dataDir: String, autoStart: Bool = false) {
        let rt = FFIBridge.Runtime(dataDir: dataDir)
        runtime = rt
        abiVersion = tpm_ffi_abi_version()
        guard let rt = rt else {
            lastError = "无法创建 tpm-ffi 运行时"
            return
        }
        _ = rt.registerCallback(box: callbackBox)
        scopeHash = (try? rt.scopeHash()) ?? ""
        _ = rt.refresh()
        reloadFromSnapshot()
        selfCheckJSON = rt.selfCheckJSON(skipVault: FFIBridge.isMockVaultEnvironment)
        if autoStart {
            if rt.start() == 0 {
                started = true
            }
        }
    }

    func reload() {
        guard let runtime = runtime else { return }
        _ = runtime.refresh()
        reloadFromSnapshot()
    }

    private func reloadFromSnapshot() {
        guard let runtime = runtime else { return }
        let json = (try? runtime.snapshotJSON()) ?? ""
        if let parsed = FFIModelAdapter.snapshot(fromJSON: json) {
            snapshot = parsed
            abiVersion = parsed.abiVersion
        } else {
            lastError = "快照 JSON 解析失败"
        }
    }

    func shutdown() {
        guard let runtime = runtime else { return }
        if started {
            _ = runtime.stop()
            started = false
        }
        _ = runtime.clearCallback()
    }
}
