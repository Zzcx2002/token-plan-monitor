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
    @Published var prefsWarningZh: String? = nil
    @Published var bailianCodingEndpoint: String = "cn"
    @Published var quotaRegionHintZh: String? = nil
    @Published var lastErrorKind: String? = nil
    @Published var resolvedTargets: [String: ResolvedHookupTargetModel] = [:]
    @Published var knownAllowlist: [String] = []
    @Published var probeAuthResult: HookupProbeAuthResult? = nil
    @Published var diffLines: [HookupDiffLineModel] = []
    @Published var skipProbeAuth: Bool = false
    @Published var pendingConfirmAction: HookupConfirmAction? = nil
    @Published var configuredAccounts: [PlanAccountConfigModel] = []
    @Published var lastAppliedTargets: [String] = []
    @Published var lastAppliedPaths: [String] = []
    private var hasHydratedFromSnapshot: Bool = false
    private var hasManualProviderOverride: Bool = false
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
    @Published var catalogResult: HookupCatalogResultModel? = nil
    @Published var isFetchingCatalog: Bool = false
    @Published var savedPrefsPresent: Bool = false
    @Published var savedTargetPrefs: [String: HookupSavedTargetPref] = [:]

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
        let ctx = HookupTargets.defaultContext(for: provider)
        return (ctx.accountId, ctx.scope, ctx.region, ctx.model, ctx.baseUrl)
    }

    func hydrateFromSnapshot(_ snapshot: DashboardSnapshot) {
        let accounts = snapshot.configSettings?.accounts ?? []
        configuredAccounts = accounts
        if let warn = snapshot.prefsWarningZh, !warn.isEmpty {
            prefsWarningZh = warn
        }
        guard !previewMode, !accounts.isEmpty else { return }
        if hasManualProviderOverride { return }
        if !hasHydratedFromSnapshot || !accounts.contains(where: { $0.accountId == accountId }) {
            let preferred = accounts.first(where: { $0.enabled }) ?? accounts[0]
            hasHydratedFromSnapshot = true
            selectAccount(preferred, triggerResolve: runtime != nil)
        }
    }

    private func resetTransientState() {
        planId = nil
        previewEntries = []
        previewDisclosures = []
        diffLines = []
        probeAuthResult = nil
        vaultReadError = nil
        lastError = nil
        lastErrorKind = nil
        resultBannerText = nil
        resolvedTargets = [:]
    }

    func selectAccount(_ account: PlanAccountConfigModel, triggerResolve: Bool = true) {
        hasManualProviderOverride = false
        let defaults = HookupTargets.defaultContext(for: account.provider, scope: account.planScope)
        if provider != account.provider {
            envKey = ""
        }
        provider = account.provider
        accountId = account.accountId
        region = account.region.isEmpty ? defaults.region : account.region
        accountPlanScope = account.planScope.isEmpty ? defaults.scope : account.planScope
        let effScope = (account.planScope.isEmpty || account.planScope == "all") ? defaults.scope : account.planScope
        planScope = effScope
        canonicalScopeSlug = effScope
        isTeam = effScope.hasSuffix("_team")
        let scopedDefaults = HookupTargets.defaultContext(for: account.provider, scope: effScope)
        apiMode = ""
        baseUrl = scopedDefaults.baseUrl
        model = scopedDefaults.model
        keyPoolHint = scopedDefaults.keyPoolHint
        keyPlaceholder = scopedDefaults.keyPlaceholder
        resetTransientState()
        keyVault.switchContext(to: "account:\(account.accountId):\(effScope)")
        if triggerResolve && !previewMode {
            resolveContext()
        }
    }

    /// Atomically resets all provider-scoped parameters (including `envKey`) and re-hydrates context from Rust.
    func updateProvider(_ newValue: String) {
        guard provider != newValue else { return }
        envKey = ""
        if let matched = configuredAccounts.first(where: { $0.provider == newValue && $0.enabled })
            ?? configuredAccounts.first(where: { $0.provider == newValue })
        {
            selectAccount(matched, triggerResolve: runtime != nil)
            return
        }
        hasManualProviderOverride = true
        let defaults = HookupTargets.defaultContext(for: newValue)
        provider = newValue
        planScope = defaults.scope
        accountPlanScope = defaults.scope
        canonicalScopeSlug = defaults.scope
        isTeam = defaults.scope.hasSuffix("_team")
        apiMode = ""
        baseUrl = defaults.baseUrl
        model = defaults.model
        accountId = defaults.accountId
        region = defaults.region
        keyPoolHint = defaults.keyPoolHint
        keyPlaceholder = defaults.keyPlaceholder
        resetTransientState()
        keyVault.switchContext(to: "provider:\(newValue)")
        if !previewMode {
            resolveContext()
        }
    }

    /// Atomically switches `planScope` (clearing `envKey`) and resets preview/diff/probe/Vault state before re-resolving context.
    func updatePlanScope(_ newScope: String) {
        guard planScope != newScope else { return }
        envKey = ""
        let defaults = HookupTargets.defaultContext(for: provider, scope: newScope)
        planScope = newScope
        canonicalScopeSlug = newScope
        isTeam = newScope.hasSuffix("_team")
        apiMode = ""
        baseUrl = (provider == "bailian" && newScope == "coding_plan")
            ? HookupPayloadBuilder.bailianCodingBaseUrl(endpoint: bailianCodingEndpoint)
            : defaults.baseUrl
        model = defaults.model
        keyPoolHint = defaults.keyPoolHint
        keyPlaceholder = defaults.keyPlaceholder
        resetTransientState()
        keyVault.switchContext(to: "scope:\(provider):\(newScope)")
        if !previewMode {
            resolveContext()
        }
    }

    func loadHookupPrefs() {
        guard let runtime else { return }
        let parsed = HookupPayloadBuilder.parseHookupPrefs(
            runtime.dispatchJSON(HookupPayloadBuilder.hookupPrefsGetCommand())
        )
        if parsed.ok {
            bailianCodingEndpoint = parsed.bailianCodingEndpoint
            quotaRegionHintZh = parsed.quotaRegionHintZh
            if let warn = parsed.prefsWarningZh { prefsWarningZh = warn }
        } else {
            prefsWarningZh = parsed.prefsWarningZh ?? parsed.errorZh
            lastErrorKind = parsed.errorKind
        }
    }

    func updateBailianCodingEndpoint(_ endpoint: String) {
        let norm = endpoint == "intl" ? "intl" : "cn"
        guard bailianCodingEndpoint != norm || baseUrl != HookupPayloadBuilder.bailianCodingBaseUrl(endpoint: norm) else {
            return
        }
        bailianCodingEndpoint = norm
        baseUrl = HookupPayloadBuilder.bailianCodingBaseUrl(endpoint: norm)
        quotaRegionHintZh = HookupPayloadBuilder.defaultBailianQuotaHintZh
        resetTransientState()
        if let runtime, !previewMode {
            let parsed = HookupPayloadBuilder.parseHookupPrefs(
                runtime.dispatchJSON(HookupPayloadBuilder.hookupPrefsSetCommand(bailianCodingEndpoint: norm))
            )
            if parsed.ok {
                bailianCodingEndpoint = parsed.bailianCodingEndpoint
                quotaRegionHintZh = parsed.quotaRegionHintZh
                prefsWarningZh = parsed.prefsWarningZh
            } else {
                prefsWarningZh = parsed.prefsWarningZh ?? parsed.errorZh
                lastErrorKind = parsed.errorKind
            }
            _ = resolveContext()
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
            homeOverride: homeDirectory.path,
            bailianCodingEndpoint: (provider == "bailian" && planScope == "coding_plan") ? bailianCodingEndpoint : nil
        )
        let resp = runtime.dispatchJSON(cmd)
        guard let ctx = HookupPayloadBuilder.parseResolvedContext(resp) else {
            lastErrorKind = resp["error_kind"] as? String
            if let err = HookupErrorText.clean(resp["vault_error_zh"] as? String) {
                vaultReadError = err
                keyVault.errorZh = "凭据库读取失败：\(err)"
            }
            if let warn = HookupErrorText.clean(resp["prefs_warning_zh"] as? String) {
                prefsWarningZh = warn
            }
            if let err = HookupErrorText.clean(resp["error_zh"] as? String) {
                lastError = err
            }
            return false
        }
        canonicalScopeSlug = ctx.canonicalScopeSlug
        keyPoolHint = ctx.keyPoolHint
        keyPlaceholder = ctx.keyPlaceholder
        knownAllowlist = ctx.knownAllowlist
        if let ep = ctx.bailianCodingEndpoint, !ep.isEmpty {
            bailianCodingEndpoint = ep
        }
        if let hint = ctx.quotaRegionHintZh, !hint.isEmpty {
            quotaRegionHintZh = hint
        }
        prefsWarningZh = ctx.prefsWarningZh
        if !ctx.defaultModel.isEmpty && model.isEmpty {
            model = ctx.defaultModel
        }
        applySavedPrefBackfill(from: ctx)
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
        // Strictly surface `vault_error_zh` / `vault_read_error` instead of folding it to unsaved.
        let effectiveVaultErr = ctx.vaultErrorZh ?? ctx.vaultReadError
        vaultReadError = effectiveVaultErr
        if let err = effectiveVaultErr, !err.isEmpty {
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
        loadHookupPrefs()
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
        lastErrorKind = parsed.errorKind
        if let verr = parsed.vaultErrorZh, !verr.isEmpty {
            vaultReadError = verr
            keyVault.errorZh = "凭据库读取失败：\(verr)"
        }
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
        HookupPayloadBuilder.confirmationSummary(
            for: action,
            writableSelectedCount: writableSelectedCount,
            previewEntries: previewEntries,
            lastAppliedTargets: lastAppliedTargets,
            lastAppliedPaths: lastAppliedPaths,
            resolvedTargets: resolvedTargets,
            home: homeDirectory
        )
    }
}
