import Foundation
import SwiftUI

@MainActor
final class HookupStore: ObservableObject {
    @Published var targets: [HookupTargetModel] = HookupTargets.ordered
    @Published var selectedIds: Set<String> = Set(HookupTargets.ordered.map(\.id))
    @Published var zcodeRunning: Bool = false
    @Published var zcodePids: [Int] = []
    @Published var zcodeLockPresent: Bool = false
    @Published var probeCompleted: Bool = false
    @Published var provider: String = "volcengine"
    @Published var accountId: String = "default_volcengine"
    @Published var planScope: String = "coding_plan"
    @Published var region: String = "cn-beijing"
    @Published var model: String = "ark-code-latest"
    @Published var baseUrl: String = "https://ark.cn-beijing.volces.com/api/coding"
    @Published var envKey: String = ""
    let keyVault = VaultKeyFieldModel()
    @Published var saveInferenceKey: Bool = true
    @Published var expandedDrawerId: String? = nil
    @Published var previewEntries: [[String: Any]] = []
    @Published var previewDisclosures: [String] = []
    @Published var planId: String? = nil
    @Published var journalId: String? = nil
    @Published var resultBannerText: String? = nil
    @Published var resultBannerTone: String = "ok"
    @Published var lastError: String? = nil
    @Published var vaultSaved: Bool = false
    @Published var vaultMaskedSuffix: String? = nil
    @Published var isApplying: Bool = false

    let runtime: FFIBridge.Runtime?
    let homeDirectory: URL
    let previewMode: Bool

    init(
        runtime: FFIBridge.Runtime? = nil,
        homeDirectory: URL? = nil,
        previewMode: Bool = false,
        forceZCodeRunning: Bool = false
    ) {
        self.runtime = runtime
        self.homeDirectory = homeDirectory ?? URL(fileURLWithPath: NSHomeDirectory(), isDirectory: true)
        self.previewMode = previewMode
        if previewMode {
            zcodeRunning = forceZCodeRunning
            probeCompleted = true
            provider = "xiaomi_mimo"
            accountId = "default_xiaomi_mimo"
            planScope = "token_plan"
            region = "cn"
            model = "mimo-v2.6-pro"
            baseUrl = "https://token-plan-cn.xiaomimimo.com/anthropic"
            saveInferenceKey = true
            if forceZCodeRunning {
                zcodePids = [4242]
                zcodeLockPresent = true
            }
            keyVault.saved = true
            keyVault.maskedSuffix = "••••••••4f2a"
        }
    }

    func updateProvider(_ newValue: String) {
        if provider != newValue {
            provider = newValue
            keyVault.switchContext(to: "provider:\(newValue)")
        }
    }

    func updateAccount(_ newValue: String) {
        if accountId != newValue {
            accountId = newValue
            keyVault.switchContext(to: "account:\(newValue)")
        }
    }

    var selectedCount: Int { selectedIds.count }

    /// Selected CLI targets that are actually writable (blocked ZCode excluded).
    var writableSelectedIds: [String] {
        targets.map(\.id).filter { id in
            selectedIds.contains(id) && !(zcodeRunning && id == "zcode")
        }
    }

    var writableSelectedCount: Int { writableSelectedIds.count }

    var mimoProviderSelected: Bool { provider == "xiaomi_mimo" }

    func isBlocked(_ id: String) -> Bool {
        zcodeRunning && id == "zcode"
    }

    func isSelected(_ id: String) -> Bool {
        selectedIds.contains(id) && !isBlocked(id)
    }

    func toggleSelection(_ id: String) {
        guard !isBlocked(id) else { return }
        if selectedIds.contains(id) {
            selectedIds.remove(id)
        } else {
            selectedIds.insert(id)
        }
    }

    func toggleDrawer(_ id: String) {
        expandedDrawerId = expandedDrawerId == id ? nil : id
    }

    func applyPreselection(_ ids: [String]?) {
        guard let ids, !ids.isEmpty else { return }
        selectedIds = Set(ids)
    }

    func probeTargets() {
        guard let runtime = runtime else {
            probeCompleted = true
            return
        }
        let command = HookupPayloadBuilder.probeCommand(
            zcodeConfigPath: HookupPayloadBuilder.configPath(
                for: "zcode",
                home: homeDirectory
            ).path
        )
        let response = runtime.dispatchJSON(command)
        if let running = response["zcode_running"] as? Bool {
            zcodeRunning = running
        }
        if let lockPresent = response["zcode_lock_present"] as? Bool {
            zcodeLockPresent = lockPresent
        }
        if let pids = response["zcode_pids"] as? [Int] {
            zcodePids = pids
        }
        if let message = response["zcode_block_message"] as? String, !message.isEmpty {
            lastError = zcodeRunning ? message : nil
        } else if !zcodeRunning {
            lastError = nil
        }
        if let rawTargets = response["targets"] as? [[String: Any]] {
            let mapped: [HookupTargetModel] = rawTargets.compactMap { item in
                guard let id = item["id"] as? String,
                      let spec = HookupTargets.target(id: id)
                else { return nil }
                return HookupTargetModel(
                    id: spec.id,
                    displayName: (item["display_name"] as? String) ?? spec.displayName,
                    brandIcon: (item["brand_icon"] as? String) ?? spec.brandIcon,
                    subtitle: spec.subtitle,
                    supportsRestoreDefault: (item["supports_restore_default"] as? Bool)
                        ?? spec.supportsRestoreDefault,
                    requiresProcessStopped: (item["requires_process_stopped"] as? Bool)
                        ?? spec.requiresProcessStopped,
                    primaryButtonLabel: (item["primary_button_label"] as? String)
                        ?? spec.primaryButtonLabel,
                    restoreButtonLabel: (item["restore_button_label"] as? String)
                        ?? spec.restoreButtonLabel,
                    envOverrideHint: (item["env_override_hint"] as? String) ?? spec.envOverrideHint,
                    supportsEnvKey: spec.supportsEnvKey
                )
            }
            if !mapped.isEmpty {
                targets = mapped
            }
        }
        probeCompleted = true
    }

    func recheckZCode() {
        probeTargets()
    }

    func payloadForSelection() -> [String: Any] {
        let ids = writableSelectedIds
        return HookupPayloadBuilder.batchPayload(
            targetIds: ids,
            home: homeDirectory,
            provider: provider,
            accountId: accountId,
            planScope: planScope,
            region: region,
            model: model,
            apiKey: keyVault.draft,
            baseUrl: baseUrl,
            envKey: envKey,
            apiMode: "",
            authStyle: ""
        )
    }

    /// Write-only vault persistence for the inference key (`D-51`).
    @discardableResult
    func persistInferenceKeyIfNeeded() -> Bool {
        guard saveInferenceKey else { return true }
        guard !keyVault.draft.isEmpty else { return true }
        guard let runtime = runtime else {
            keyVault.errorZh = "隔离运行时不可用"
            return false
        }
        let response = runtime.vaultWriteJSON([
            "op": "save_inference_key_scoped",
            "provider": provider,
            "account_id": accountId,
            "scope_slug": planScope,
            "api_key": keyVault.draft
        ])
        if response.ok && response.saved {
            keyVault.markSaved(
                maskedSuffix: response.maskedSuffix,
                akMaskedSuffix: response.akMaskedSuffix
            )
            vaultSaved = true
            vaultMaskedSuffix = response.maskedSuffix
            return true
        }
        keyVault.errorZh = HookupErrorText.clean(response.errorZh) ?? "保存推理密钥失败"
        return false
    }

    @discardableResult
    func clearSavedInferenceKey() -> Bool {
        guard let runtime = runtime else {
            keyVault.markDeleted()
            return true
        }
        let response = runtime.vaultWriteJSON([
            "op": "delete_inference_key",
            "provider": provider,
            "account_id": accountId,
            "scope_slug": planScope,
            "account_plan_scope": planScope
        ])
        if response.ok {
            keyVault.markDeleted()
            vaultSaved = false
            vaultMaskedSuffix = nil
            return true
        }
        keyVault.errorZh = HookupErrorText.clean(response.errorZh) ?? "清除推理密钥失败"
        return false
    }

    @discardableResult
    func previewBatch() -> Bool {
        lastError = nil
        resultBannerText = nil
        if writableSelectedIds.isEmpty && selectedIds.contains("zcode") && zcodeRunning {
            lastError = HookupNotices.zcodeBlockMessage
            resultBannerText = HookupNotices.zcodeBlockMessage
            resultBannerTone = "blocked"
            return false
        }
        guard !writableSelectedIds.isEmpty else {
            lastError = "请至少选择一个可写入的 CLI 目标"
            return false
        }
        guard let runtime = runtime else {
            lastError = "隔离运行时不可用"
            return false
        }
        guard persistInferenceKeyIfNeeded() else { return false }
        let command = HookupPayloadBuilder.previewCommand(payloadForSelection())
        let response = runtime.dispatchJSON(command)
        if (response["ok"] as? Bool) == true {
            planId = response["plan_id"] as? String
            previewEntries = (response["entries"] as? [[String: Any]]) ?? []
            previewDisclosures = (response["disclosures"] as? [String]) ?? []
            return true
        }
        lastError = HookupErrorText.clean(response["error_zh"] as? String) ?? "预览失败"
        previewEntries = []
        previewDisclosures = []
        planId = nil
        return false
    }

    @discardableResult
    func applyBatch() -> Bool {
        lastError = nil
        if writableSelectedIds.isEmpty && selectedIds.contains("zcode") && zcodeRunning {
            lastError = HookupNotices.zcodeBlockMessage
            resultBannerText = HookupNotices.zcodeBlockMessage
            resultBannerTone = "blocked"
            return false
        }
        guard !writableSelectedIds.isEmpty else {
            lastError = "请至少选择一个可写入的 CLI 目标"
            return false
        }
        guard let runtime = runtime else {
            lastError = "隔离运行时不可用"
            return false
        }
        guard persistInferenceKeyIfNeeded() else { return false }
        let command: [String: Any]
        if let planId = planId, !planId.isEmpty {
            command = HookupPayloadBuilder.applyCommand(planId: planId)
        } else {
            command = [
                "cmd": "hookup_apply_batch",
                "payload": payloadForSelection()
            ]
        }
        isApplying = true
        defer { isApplying = false }
        let response = runtime.dispatchJSON(command)
        journalId = response["journal_id"] as? String
        if (response["ok"] as? Bool) == true {
            resultBannerText = "已按固定锁序写入所选 CLI 配置"
            resultBannerTone = "ok"
            return true
        }
        if (response["rolled_back"] as? Bool) == true {
            resultBannerText = "写入失败，已自动逆序回滚"
            resultBannerTone = "rolled_back"
        } else {
            resultBannerText = "写入未完成"
            resultBannerTone = "error"
        }
        lastError = HookupErrorText.clean(response["error_zh"] as? String) ?? "写入失败"
        return false
    }

    @discardableResult
    func rollbackBatch() -> Bool {
        guard let runtime = runtime else { return false }
        let response = runtime.dispatchJSON(
            HookupPayloadBuilder.rollbackCommand(journalId: journalId)
        )
        if (response["ok"] as? Bool) == true {
            resultBannerText = "已逆序恢复批量写入前的配置"
            resultBannerTone = "ok"
            return true
        }
        lastError = HookupErrorText.clean(response["error_zh"] as? String) ?? "回滚失败"
        return false
    }

    @discardableResult
    func restoreClaude() -> Bool {
        guard let runtime = runtime else { return false }
        let settingsPath = HookupPayloadBuilder.configPath(
            for: "claude",
            home: homeDirectory
        ).path
        let response = runtime.dispatchJSON(
            HookupPayloadBuilder.claudeRestoreCommand(settingsPath: settingsPath)
        )
        if (response["ok"] as? Bool) == true {
            resultBannerText = "已恢复 Claude 默认配置"
            resultBannerTone = "ok"
            return true
        }
        lastError = HookupErrorText.clean(response["error_zh"] as? String) ?? "恢复默认失败"
        return false
    }
}
