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
    @Published var accountPlanScope: String = "coding_plan"
    @Published var canonicalScopeSlug: String = "coding_plan"
    @Published var isTeam: Bool = false
    @Published var apiMode: String = ""
    @Published var region: String = "cn-beijing"
    @Published var model: String = "ark-code-latest"
    @Published var baseUrl: String = "https://ark.cn-beijing.volces.com/api/coding"
    @Published var envKey: String = ""
    @Published var keyPoolHint: String = "请填入对应套餐（Coding Plan）专属密钥，避免混用按量 Key。"
    @Published var keyPlaceholder: String = "UUID / ARK Key（方舟 API Key）"
    @Published var vaultReadError: String? = nil
    @Published var resolvedTargets: [String: ResolvedHookupTargetModel] = [:]
    @Published var knownAllowlist: [String] = []
    @Published var probeAuthResult: HookupProbeAuthResult? = nil
    @Published var diffLines: [HookupDiffLineModel] = []
    @Published var skipProbeAuth: Bool = false
    @Published var pendingConfirmAction: HookupConfirmAction? = nil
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
            accountPlanScope = "token_plan"
            canonicalScopeSlug = "token_plan"
            region = "cn"
            model = "mimo-v2.6-pro"
            baseUrl = "https://token-plan-cn.xiaomimimo.com/anthropic"
            keyPoolHint = "小米 MiMo Token Plan 专属密钥池（tp- / ttp- / tpp-...），禁止混用监控 Key。"
            keyPlaceholder = "tp- / ttp- / tpp-..."
            saveInferenceKey = true
            if forceZCodeRunning {
                zcodePids = [4242]
                zcodeLockPresent = true
            }
            keyVault.saved = true
            keyVault.maskedSuffix = "••••••••4f2a"
            var previewMap: [String: ResolvedHookupTargetModel] = [:]
            for spec in HookupTargets.ordered {
                let cfg = self.homeDirectory
                    .appendingPathComponent(".preview/\(spec.id).conf").path
                previewMap[spec.id] = ResolvedHookupTargetModel(
                    cliTarget: spec.id,
                    configPath: cfg,
                    authProfilesPath: spec.id == "openclaw" ? self.homeDirectory.appendingPathComponent(".preview/openclaw-profiles.json").path : nil,
                    modelsPath: spec.id == "openclaw" ? self.homeDirectory.appendingPathComponent(".preview/openclaw-models.json").path : nil,
                    apiMode: spec.id == "claude" ? "anthropic_messages" : "openai",
                    baseUrl: baseUrl,
                    envOverrideUsed: nil,
                    supportsRestoreDefault: spec.supportsRestoreDefault
                )
            }
            resolvedTargets = previewMap
        }
    }

    static func defaultContext(for provider: String) -> (accountId: String, scope: String, region: String, model: String, baseUrl: String) {
        switch provider {
        case "bailian":
            return ("default_bailian", "coding_plan", "cn-beijing", "qwen3-coder-plus", "https://coding.dashscope.aliyuncs.com/apps/anthropic")
        case "xiaomi_mimo":
            return ("default_xiaomi_mimo", "token_plan", "cn", "mimo-v2.6-pro", "https://token-plan-cn.xiaomimimo.com/anthropic")
        default:
            return ("default_volcengine", "coding_plan", "cn-beijing", "ark-code-latest", "https://ark.cn-beijing.volces.com/api/coding")
        }
    }

    /// Atomically resets all provider-scoped parameters and re-hydrates single-truth context from Rust.
    func updateProvider(_ newValue: String) {
        guard provider != newValue else { return }
        let defaults = Self.defaultContext(for: newValue)
        provider = newValue
        planScope = defaults.scope
        accountPlanScope = defaults.scope
        canonicalScopeSlug = defaults.scope
        isTeam = false
        apiMode = ""
        baseUrl = defaults.baseUrl
        model = defaults.model
        accountId = defaults.accountId
        region = defaults.region
        planId = nil
        previewEntries = []
        previewDisclosures = []
        diffLines = []
        probeAuthResult = nil
        vaultReadError = nil
        lastError = nil
        resultBannerText = nil
        resolvedTargets = [:]
        keyVault.switchContext(to: "provider:\(newValue)")
        if !previewMode {
            resolveContext()
        }
    }

    func updateAccount(_ newValue: String, realPlanScope: String? = nil) {
        guard accountId != newValue else { return }
        accountId = newValue
        if let realPlanScope, !realPlanScope.isEmpty {
            accountPlanScope = realPlanScope
        }
        planId = nil
        diffLines = []
        probeAuthResult = nil
        keyVault.switchContext(to: "account:\(newValue)")
        if !previewMode {
            resolveContext()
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

    /// `D-49` full-batch hard block when ZCode is running and included in selection.
    var isFullBatchBlockedByZCode: Bool {
        zcodeRunning && selectedIds.contains("zcode")
    }

    var canWriteBatch: Bool {
        guard let pid = planId, !pid.isEmpty else { return false }
        return !isFullBatchBlockedByZCode && writableSelectedCount > 0 && !isApplying
    }

    var canRollback: Bool {
        guard let jid = journalId else { return false }
        return !jid.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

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
        planId = nil
    }

    func toggleDrawer(_ id: String) {
        expandedDrawerId = expandedDrawerId == id ? nil : id
    }

    func applyPreselection(_ ids: [String]?) {
        guard let ids, !ids.isEmpty else { return }
        selectedIds = Set(ids)
    }

    @discardableResult
    func resolveContext() -> Bool {
        guard let runtime else { return false }
        let orderedIds = targets.map(\.id)
        let cmd = HookupPayloadBuilder.resolveContextCommand(
            provider: provider,
            planScope: planScope,
            accountId: accountId,
            accountPlanScope: accountPlanScope,
            region: region,
            isTeam: isTeam,
            cliTargets: orderedIds,
            homeOverride: homeDirectory.path
        )
        let resp = runtime.dispatchJSON(cmd)
        guard let ctx = HookupPayloadBuilder.parseResolvedContext(resp) else {
            if let err = HookupErrorText.clean(resp["error_zh"] as? String) {
                lastError = err
            }
            return false
        }
        canonicalScopeSlug = ctx.canonicalScopeSlug
        keyPoolHint = ctx.keyPoolHint
        keyPlaceholder = ctx.keyPlaceholder
        knownAllowlist = ctx.knownAllowlist
        if !ctx.defaultModel.isEmpty && model.isEmpty {
            model = ctx.defaultModel
        }
        var map: [String: ResolvedHookupTargetModel] = [:]
        for item in ctx.resolvedTargets {
            map[item.cliTarget] = item
        }
        resolvedTargets = map
        if let firstTarget = ctx.resolvedTargets.first {
            if baseUrl.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                baseUrl = firstTarget.baseUrl
            }
            if apiMode.isEmpty {
                apiMode = firstTarget.apiMode
            }
        }
        // Strictly surface `vault_read_error` instead of folding it to unsaved.
        vaultReadError = ctx.vaultReadError
        if let err = ctx.vaultReadError, !err.isEmpty {
            keyVault.errorZh = "凭据库读取失败：\(err)"
        } else {
            vaultSaved = ctx.vaultSaved
            vaultMaskedSuffix = ctx.vaultMaskedSuffix
            keyVault.saved = ctx.vaultSaved
            keyVault.maskedSuffix = ctx.vaultMaskedSuffix
            keyVault.errorZh = nil
        }
        return true
    }

    func probeTargets() {
        guard let runtime = runtime else {
            probeCompleted = true
            return
        }
        _ = resolveContext()
        let zcodePath = resolvedTargets["zcode"]?.configPath
        let command = HookupPayloadBuilder.probeCommand(zcodeConfigPath: zcodePath)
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
                    envOverrideHint: (item["env_override_used"] as? String)
                        ?? (item["env_override_hint"] as? String)
                        ?? spec.envOverrideHint,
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
            resolvedTargets: resolvedTargets,
            provider: provider,
            accountId: accountId,
            planScope: planScope,
            region: region,
            model: model,
            apiKey: keyVault.draft,
            baseUrlOverride: "",
            envKey: envKey,
            apiModeOverride: apiMode,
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
        let scopeSlug = canonicalScopeSlug.isEmpty ? planScope : canonicalScopeSlug
        let response = runtime.vaultWriteJSON([
            "op": "save_inference_key_scoped",
            "provider": provider,
            "account_id": accountId,
            "scope_slug": scopeSlug,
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
        let scopeSlug = canonicalScopeSlug.isEmpty ? planScope : canonicalScopeSlug
        let response = runtime.vaultWriteJSON([
            "op": "delete_inference_key",
            "provider": provider,
            "account_id": accountId,
            "scope_slug": scopeSlug,
            "account_plan_scope": accountPlanScope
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

    /// Preflight `hookup_probe_auth` gate: blocks write (0 B touched) on 401/403,
    /// wrong key pool, blocked URL, or network failure.
    @discardableResult
    func runProbeAuth() -> Bool {
        guard let runtime else { return false }
        let mode = apiMode.isEmpty ? (resolvedTargets["claude"]?.apiMode ?? "openai") : apiMode
        let cmd = HookupPayloadBuilder.probeAuthCommand(
            provider: provider,
            planScope: planScope,
            accountId: accountId,
            accountPlanScope: accountPlanScope,
            apiMode: mode,
            baseUrl: baseUrl,
            apiKey: keyVault.draft,
            envKey: envKey,
            model: model
        )
        let resp = runtime.dispatchJSON(cmd)
        let parsed = HookupPayloadBuilder.parseProbeAuthResult(resp)
        probeAuthResult = parsed
        if parsed.isBlockingFailure {
            lastError = parsed.messageZh
            resultBannerText = parsed.messageZh
            resultBannerTone = "blocked"
            planId = nil
            return false
        }
        return true
    }

    static func buildDiffLines(from entries: [[String: Any]], home: URL) -> [HookupDiffLineModel] {
        HookupPayloadBuilder.buildDiffLines(from: entries, home: home)
    }

    func confirmationSummary(for action: HookupConfirmAction) -> (title: String, message: String, confirmLabel: String) {
        switch action {
        case .apply:
            let paths = previewEntries.compactMap { $0["resolved_path"] as? String }
                .map { HookupRedactor.redactPath($0, home: homeDirectory) }
            let joined = paths.isEmpty ? "（未解析目标路径）" : paths.joined(separator: "\n")
            return (
                "确认写入 \(writableSelectedCount) 个 CLI 配置",
                "1. 受影响 CLI 数量：\(writableSelectedCount) 个\n2. 目标路径（已脱敏）：\n\(joined)\n3. 备份策略：写入前自动生成 .bak.<时间戳> 备份（保留最近 5 份）",
                "确认执行写入"
            )
        case .rollback:
            return (
                "确认回滚上次批量写入",
                "1. 受影响 CLI 数量：最近一次写入日志中的全部目标\n2. 目标路径：按回滚日志逐项恢复\n3. 备份策略：保留现有自动备份副本，可再次复核",
                "确认回滚"
            )
        case .restoreClaude:
            let path = resolvedTargets["claude"]?.configPath ?? "~/.claude/settings.json"
            let redacted = HookupRedactor.redactPath(path, home: homeDirectory)
            return (
                "确认恢复 Claude Code 默认配置",
                "1. 受影响 CLI 数量：1 个（Claude Code）\n2. 目标路径（已脱敏）：\(redacted)\n3. 备份策略：恢复前自动备份当前配置",
                "确认恢复默认"
            )
        }
    }

    @discardableResult
    func previewBatch() -> Bool {
        lastError = nil
        resultBannerText = nil
        if isFullBatchBlockedByZCode {
            lastError = HookupNotices.zcodeBlockMessage
            resultBannerText = HookupNotices.zcodeBlockMessage
            resultBannerTone = "blocked"
            planId = nil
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
        if resolvedTargets.isEmpty {
            _ = resolveContext()
        }
        guard persistInferenceKeyIfNeeded() else { return false }
        let command = HookupPayloadBuilder.previewCommand(payloadForSelection())
        let response = runtime.dispatchJSON(command)
        if (response["ok"] as? Bool) == true {
            planId = response["plan_id"] as? String
            previewEntries = (response["entries"] as? [[String: Any]]) ?? []
            previewDisclosures = (response["disclosures"] as? [String]) ?? []
            diffLines = Self.buildDiffLines(from: previewEntries, home: homeDirectory)
            return true
        }
        lastError = HookupErrorText.clean(response["error_zh"] as? String) ?? "预览失败"
        previewEntries = []
        previewDisclosures = []
        diffLines = []
        planId = nil
        return false
    }

    @discardableResult
    func applyBatch() -> Bool {
        lastError = nil
        if isFullBatchBlockedByZCode {
            lastError = HookupNotices.zcodeBlockMessage
            resultBannerText = HookupNotices.zcodeBlockMessage
            resultBannerTone = "blocked"
            return false
        }
        guard let planId = planId, !planId.isEmpty else {
            lastError = "请先执行配置预览并核对变更后再写入"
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
        if envKey.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && !skipProbeAuth {
            guard runProbeAuth() else { return false }
        }
        guard persistInferenceKeyIfNeeded() else { return false }
        isApplying = true
        defer { isApplying = false }
        let response = runtime.dispatchJSON(HookupPayloadBuilder.applyCommand(planId: planId))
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
        guard canRollback, let runtime = runtime else { return false }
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
        if resolvedTargets["claude"] == nil {
            _ = resolveContext()
        }
        guard let settingsPath = resolvedTargets["claude"]?.configPath, !settingsPath.isEmpty else {
            lastError = "未能解析 Claude 配置路径"
            return false
        }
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
