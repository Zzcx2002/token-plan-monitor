import Foundation
import SwiftUI

/// Live state and Rust FFI dispatch coordinator for `SettingsWindowView`.
@MainActor
final class SettingsLiveViewModel: ObservableObject {
    let vaultPool = SettingsVaultPool()
    @Published var selectedPlanAccountId: String = ""
    @Published var selectedMeteredAccountId: String = ""

    // Plan form fields
    @Published var planProvider: String = "volcengine"
    @Published var planScope: String = "coding_plan"
    @Published var planRegion: String = "cn-beijing"
    @Published var planLabel: String = ""
    @Published var planTierOverrideInput: String = ""
    @Published var newPlanAccountId: String = ""
    @Published var planAkDraft: String = ""
    @Published var planKeyPoolHint: String = "请选择套餐类型以查看密钥池提示"
    @Published var planKeyPlaceholder: String = "请输入 API Key"
    @Published var planVaultReadError: String? = nil

    // Metered form fields
    @Published var meteredProvider: String = "openai_compatible"
    @Published var meteredLabel: String = ""
    @Published var meteredBaseUrl: String = ""
    @Published var meteredRegion: String = "cn-beijing"
    @Published var meteredCurrency: String = "CNY"
    @Published var newMeteredAccountId: String = ""
    @Published var meteredKeyPoolHint: String = "按量计费密钥仅用于官方按量端点（如 /api/v3），禁止填入套餐专属 Key。"

    // Persisted preference toggles
    @Published var proxyAutoStart: Bool = false
    @Published var showOfflineBadge: Bool = true
    @Published var reduceMotionInApp: Bool = false

    @Published var tierFeedback: String? = nil
    @Published var accountFeedback: String? = nil
    @Published var meteredFeedback: String? = nil
    @Published var prefsFeedback: String? = nil

    private var lastSyncedConfig: ConfigSettingsModel?
    private var lastSyncedMetered: MeteredPrefsModel?

    static func defaultPlanScope(for provider: String) -> String {
        switch provider {
        case "volcengine": return "coding_plan"
        case "bailian": return "coding_plan"
        case "xiaomi_mimo": return "token_plan"
        default: return "all"
        }
    }

    static func availablePlanScopes(for provider: String) -> [(slug: String, title: String)] {
        switch provider {
        case "volcengine":
            return [
                ("coding_plan", "Coding Plan"),
                ("agent_plan", "Agent Plan"),
                ("coding_plan_team", "Coding 企业席位"),
                ("agent_plan_team", "Agent 企业席位")
            ]
        case "bailian":
            return [
                ("coding_plan", "Coding Plan"),
                ("token_plan", "Token Plan")
            ]
        case "xiaomi_mimo":
            return [("token_plan", "Token Plan")]
        default:
            return [("all", "全部")]
        }
    }

    func hydrate(from snapshot: DashboardSnapshot?, runtime: FFIBridge.Runtime?) {
        guard let snapshot else {
            planKeyPoolHint = "未连接运行时，配置与密钥池状态将在启动后显示。"
            return
        }
        lastSyncedConfig = snapshot.configSettings
        lastSyncedMetered = snapshot.meteredPrefs
        proxyAutoStart = snapshot.meteredPrefs?.proxy.enabled ?? false
        showOfflineBadge = snapshot.appearanceShowOfflineBadge
        reduceMotionInApp = snapshot.appearanceReduceMotionInApp

        let planAccounts = snapshot.configSettings?.accounts ?? []
        if selectedPlanAccountId.isEmpty, let first = planAccounts.first {
            selectedPlanAccountId = first.accountId
        } else if !selectedPlanAccountId.isEmpty,
                  !planAccounts.isEmpty,
                  !planAccounts.contains(where: { $0.accountId == selectedPlanAccountId }),
                  let first = planAccounts.first
        {
            selectedPlanAccountId = first.accountId
        }
        applySelectedPlanAccount(snapshot: snapshot, runtime: runtime)

        let meteredAccounts = snapshot.meteredPrefs?.accounts ?? []
        if selectedMeteredAccountId.isEmpty, let first = meteredAccounts.first {
            selectedMeteredAccountId = first.accountId
        } else if !selectedMeteredAccountId.isEmpty,
                  !meteredAccounts.isEmpty,
                  !meteredAccounts.contains(where: { $0.accountId == selectedMeteredAccountId }),
                  let first = meteredAccounts.first
        {
            selectedMeteredAccountId = first.accountId
        }
        applySelectedMeteredAccount(snapshot: snapshot)
    }

    func selectPlanAccount(_ accountId: String, snapshot: DashboardSnapshot?, runtime: FFIBridge.Runtime?) {
        vaultPool.lockAndClearAll()
        planAkDraft = ""
        selectedPlanAccountId = accountId
        applySelectedPlanAccount(snapshot: snapshot, runtime: runtime)
    }

    func applySelectedPlanAccount(snapshot: DashboardSnapshot?, runtime: FFIBridge.Runtime?) {
        let cfgAccounts = snapshot?.configSettings?.accounts ?? []
        if let cfg = cfgAccounts.first(where: { $0.accountId == selectedPlanAccountId }) {
            planProvider = cfg.provider
            planScope = cfg.planScope.isEmpty ? Self.defaultPlanScope(for: cfg.provider) : cfg.planScope
            planRegion = cfg.region
            planLabel = cfg.label
            planTierOverrideInput = cfg.planTierOverride ?? ""
        }
        if let live = snapshot?.accounts.first(where: { $0.id == selectedPlanAccountId }) {
            let ctrl = vaultPool.planControlVault(for: live.id)
            if let vErr = live.vaultErrorZh, !vErr.isEmpty {
                ctrl.errorZh = "凭据库读取失败：\(vErr)"
            } else {
                ctrl.saved = live.vaultSaved
                ctrl.maskedSuffix = live.vaultMaskedSuffix
                ctrl.akMaskedSuffix = live.vaultAkMaskedSuffix
                ctrl.errorZh = nil
            }
        }
        refreshPlanContext(runtime: runtime)
    }

    func selectMeteredAccount(_ accountId: String, snapshot: DashboardSnapshot?) {
        vaultPool.lockAndClearAll()
        selectedMeteredAccountId = accountId
        applySelectedMeteredAccount(snapshot: snapshot)
    }

    func applySelectedMeteredAccount(snapshot: DashboardSnapshot?) {
        let accounts = snapshot?.meteredPrefs?.accounts ?? []
        if let acc = accounts.first(where: { $0.accountId == selectedMeteredAccountId }) {
            meteredProvider = acc.provider
            meteredLabel = acc.label
            meteredBaseUrl = acc.baseUrl
            meteredRegion = acc.region
            meteredCurrency = acc.currency
        }
        if let status = snapshot?.metered?.vaultStatuses.first(where: { $0.accountId == selectedMeteredAccountId }) {
            let vault = vaultPool.meteredVault(for: status.accountId)
            if let vErr = status.vaultErrorZh, !vErr.isEmpty {
                vault.errorZh = "凭据库读取失败：\(vErr)"
            } else {
                vault.saved = status.vaultSaved
                vault.maskedSuffix = status.vaultMaskedSuffix
                vault.errorZh = nil
            }
        }
    }

    func realAccountPlanScope(for accountId: String, snapshot: DashboardSnapshot?) -> String {
        snapshot?.configSettings?.accounts
            .first(where: { $0.accountId == accountId })?
            .planScope
            ?? lastSyncedConfig?.accounts
                .first(where: { $0.accountId == accountId })?
                .planScope
            ?? "all"
    }

    func activePlanControlVault() -> VaultKeyFieldModel {
        vaultPool.planControlVault(for: selectedPlanAccountId)
    }

    func activePlanInferenceVault() -> VaultKeyFieldModel {
        vaultPool.planInferenceVault(for: selectedPlanAccountId, scopeSlug: planScope)
    }

    func activeMeteredVault() -> VaultKeyFieldModel {
        vaultPool.meteredVault(for: selectedMeteredAccountId)
    }

    func planQuotaText(snapshot: DashboardSnapshot?) -> String {
        guard let acc = snapshot?.accounts.first(where: { $0.id == selectedPlanAccountId }),
              let firstWin = acc.windows.first
        else { return "—" }
        if let used = firstWin.used, let quota = firstWin.quota, quota > 0 {
            return String(format: "%.2f / %.2f", used, quota)
        }
        return String(format: "已用 %.0f%%", firstWin.usedPercent)
    }

    func planUpdatedText(snapshot: DashboardSnapshot?) -> String {
        if let acc = snapshot?.accounts.first(where: { $0.id == selectedPlanAccountId }),
           let hint = acc.updatedHint, !hint.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        {
            return hint
        }
        if let raw = snapshot?.updatedAt, !raw.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return raw
        }
        return "—"
    }

    func meteredBalanceText(snapshot: DashboardSnapshot?) -> String {
        guard let details = snapshot?.metered?.accountDetails, !details.isEmpty else { return "—" }
        let sym = snapshot?.metered?.currencySymbol ?? "¥"
        let chosen = details.first { $0.name == meteredLabel } ?? details.first
        guard let bal = chosen?.balance, !bal.isEmpty else { return "—" }
        return "\(sym) \(bal)"
    }

    func meteredTodayCostText(snapshot: DashboardSnapshot?) -> String {
        guard let metered = snapshot?.metered,
              metered.enabled || !metered.accountDetails.isEmpty
        else { return "—" }
        let sym = metered.currencySymbol
        let cost = metered.todayCost.trimmingCharacters(in: .whitespacesAndNewlines)
        return cost.isEmpty ? "—" : "\(sym) \(cost)"
    }

    func refreshPlanContext(runtime: FFIBridge.Runtime?) {
        guard let runtime else {
            planKeyPoolHint = "请填入对应套餐（\(planScope)）专属密钥，避免混用按量 Key。"
            planKeyPlaceholder = "请输入 \(planScope) 专属密钥"
            planVaultReadError = nil
            return
        }
        let resp = runtime.dispatchJSON(
            HookupPayloadBuilder.resolveContextCommand(
                provider: planProvider,
                planScope: planScope,
                accountId: selectedPlanAccountId.isEmpty ? nil : selectedPlanAccountId,
                accountPlanScope: realAccountPlanScope(for: selectedPlanAccountId, snapshot: nil),
                region: planRegion,
                isTeam: planScope.hasSuffix("_team")
            )
        )
        guard (resp["ok"] as? Bool) == true else {
            return
        }
        if let hint = resp["key_pool_hint"] as? String, !hint.isEmpty {
            planKeyPoolHint = hint
        }
        if let placeholder = resp["key_placeholder"] as? String, !placeholder.isEmpty {
            planKeyPlaceholder = placeholder
        }
        let readErr = HookupErrorText.clean(resp["vault_error_zh"] as? String)
            ?? HookupErrorText.clean(resp["vault_read_error"] as? String)
        planVaultReadError = readErr
        let inf = activePlanInferenceVault()
        if let readErr, !readErr.isEmpty {
            inf.errorZh = "凭据库读取失败：\(readErr)"
        } else {
            inf.saved = (resp["vault_saved"] as? Bool) ?? false
            inf.maskedSuffix = resp["vault_masked_suffix"] as? String
            inf.errorZh = nil
        }
    }

    @discardableResult
    func savePlanControlCredentials(runtime: FFIBridge.Runtime?) -> Bool {
        let ctrl = activePlanControlVault()
        guard let runtime else {
            ctrl.errorZh = "隔离模式，未写入凭据库。"
            return false
        }
        guard !selectedPlanAccountId.isEmpty else {
            ctrl.errorZh = "请先选择或创建套餐账号。"
            return false
        }
        let resp = runtime.vaultWriteJSON([
            "op": "save_plan_credentials",
            "provider": planProvider,
            "account_id": selectedPlanAccountId,
            "access_key_id": planAkDraft,
            "secret_access_key": ctrl.draft
        ])
        planAkDraft = ""
        if resp.ok && resp.saved {
            ctrl.markSaved(maskedSuffix: resp.maskedSuffix, akMaskedSuffix: resp.akMaskedSuffix)
            return true
        }
        ctrl.errorZh = HookupErrorText.clean(resp.errorZh) ?? "保存套餐凭据失败"
        return false
    }

    @discardableResult
    func deletePlanControlCredentials(runtime: FFIBridge.Runtime?) -> Bool {
        let ctrl = activePlanControlVault()
        guard let runtime else {
            ctrl.markDeleted()
            return true
        }
        let resp = runtime.vaultWriteJSON([
            "op": "delete_plan_credentials",
            "provider": planProvider,
            "account_id": selectedPlanAccountId
        ])
        if resp.ok {
            ctrl.markDeleted()
            return true
        }
        ctrl.errorZh = HookupErrorText.clean(resp.errorZh) ?? "清除套餐凭据失败"
        return false
    }

    @discardableResult
    func savePlanInferenceKey(runtime: FFIBridge.Runtime?) -> Bool {
        let inf = activePlanInferenceVault()
        guard let runtime else {
            inf.errorZh = "隔离模式，未写入凭据库。"
            return false
        }
        guard !selectedPlanAccountId.isEmpty else {
            inf.errorZh = "请先选择或创建套餐账号。"
            return false
        }
        let resp = runtime.vaultWriteJSON([
            "op": "save_inference_key_scoped",
            "provider": planProvider,
            "account_id": selectedPlanAccountId,
            "scope_slug": planScope,
            "api_key": inf.draft
        ])
        if resp.ok && resp.saved {
            inf.markSaved(maskedSuffix: resp.maskedSuffix, akMaskedSuffix: resp.akMaskedSuffix)
            return true
        }
        inf.errorZh = HookupErrorText.clean(resp.errorZh) ?? "保存推理密钥失败"
        return false
    }

    @discardableResult
    func clearSavedInferenceKey(
        accountId: String,
        scopeSlug: String,
        snapshot: DashboardSnapshot?,
        runtime: FFIBridge.Runtime?
    ) -> Bool {
        let inf = vaultPool.planInferenceVault(for: accountId, scopeSlug: scopeSlug)
        guard let runtime else {
            inf.markDeleted()
            return true
        }
        // Strictly pass the account's real persisted `account_plan_scope` (never temporary UI `planScope`).
        let realScope = realAccountPlanScope(for: accountId, snapshot: snapshot)
        let resp = runtime.vaultWriteJSON([
            "op": "delete_inference_key",
            "provider": planProvider,
            "account_id": accountId,
            "scope_slug": scopeSlug,
            "account_plan_scope": realScope
        ])
        if resp.ok {
            inf.markDeleted()
            return true
        }
        inf.errorZh = HookupErrorText.clean(resp.errorZh) ?? "清除推理密钥失败"
        return false
    }

    @discardableResult
    func saveMeteredKey(runtime: FFIBridge.Runtime?) -> Bool {
        let vault = activeMeteredVault()
        guard let runtime else {
            vault.errorZh = "隔离模式，未写入凭据库。"
            return false
        }
        guard !selectedMeteredAccountId.isEmpty else {
            vault.errorZh = "请先选择或创建按量账号。"
            return false
        }
        let resp = runtime.vaultWriteJSON([
            "op": "save_metered_secret",
            "account_id": selectedMeteredAccountId,
            "provider": meteredProvider,
            "kind": "api_key",
            "secret": vault.draft
        ])
        if resp.ok && resp.saved {
            vault.markSaved(maskedSuffix: resp.maskedSuffix)
            return true
        }
        vault.errorZh = HookupErrorText.clean(resp.errorZh) ?? "保存按量密钥失败"
        return false
    }

    @discardableResult
    func clearMeteredKey(runtime: FFIBridge.Runtime?) -> Bool {
        let vault = activeMeteredVault()
        guard let runtime else {
            vault.markDeleted()
            return true
        }
        let resp = runtime.vaultWriteJSON([
            "op": "delete_metered_secrets",
            "account_id": selectedMeteredAccountId
        ])
        if resp.ok {
            vault.markDeleted()
            return true
        }
        vault.errorZh = HookupErrorText.clean(resp.errorZh) ?? "清除按量密钥失败"
        return false
    }

    @discardableResult
    func savePlanAccount(runtime: FFIBridge.Runtime?, snapshot: DashboardSnapshot?) -> Bool {
        guard let runtime else {
            accountFeedback = "隔离模式，未写入配置。"
            return false
        }
        let targetId = newPlanAccountId.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            ? selectedPlanAccountId
            : newPlanAccountId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !targetId.isEmpty else {
            accountFeedback = "请填写账号 ID。"
            return false
        }
        let account = PlanAccountConfigModel(
            accountId: targetId,
            provider: planProvider,
            region: planRegion,
            label: planLabel,
            enabled: true,
            planScope: planScope,
            planTierOverride: PlanTierClassifier.sanitizeOverride(planTierOverrideInput)
        )
        let resp = runtime.upsertPlanAccount(account, currentConfig: snapshot?.configSettings ?? lastSyncedConfig)
        if (resp["ok"] as? Bool) == true {
            selectedPlanAccountId = targetId
            newPlanAccountId = ""
            accountFeedback = "已保存套餐账号。"
            return true
        }
        accountFeedback = HookupErrorText.clean(resp["error_zh"] as? String) ?? "保存套餐账号失败。"
        return false
    }

    @discardableResult
    func deleteSelectedPlanAccount(runtime: FFIBridge.Runtime?) -> Bool {
        guard let runtime else {
            accountFeedback = "隔离模式，未删除配置。"
            return false
        }
        guard !selectedPlanAccountId.isEmpty else {
            accountFeedback = "请先选择待删除的套餐账号。"
            return false
        }
        let resp = runtime.deletePlanAccount(accountId: selectedPlanAccountId)
        if (resp["ok"] as? Bool) == true {
            accountFeedback = "已删除套餐账号及关联凭据。"
            selectedPlanAccountId = ""
            return true
        }
        accountFeedback = HookupErrorText.clean(resp["error_zh"] as? String) ?? "删除套餐账号失败。"
        return false
    }

    @discardableResult
    func savePlanTierOverride(runtime: FFIBridge.Runtime?, snapshot: DashboardSnapshot?) -> Bool {
        guard !selectedPlanAccountId.isEmpty else {
            tierFeedback = "请先选择套餐账号。"
            return false
        }
        guard let runtime else {
            tierFeedback = "隔离模式，未写入配置。"
            return false
        }
        let resp = runtime.savePlanTierOverride(
            accountId: selectedPlanAccountId,
            rawOverride: planTierOverrideInput,
            currentConfig: snapshot?.configSettings ?? lastSyncedConfig,
            fallbackProvider: planProvider,
            fallbackRegion: planRegion
        )
        if (resp["ok"] as? Bool) == true {
            tierFeedback = "已保存档位覆写。"
            return true
        }
        tierFeedback = HookupErrorText.clean(resp["error_zh"] as? String) ?? "保存档位覆写失败。"
        return false
    }

    @discardableResult
    func saveMeteredAccount(runtime: FFIBridge.Runtime?) -> Bool {
        guard let runtime else {
            meteredFeedback = "隔离模式，未写入配置。"
            return false
        }
        let targetId = newMeteredAccountId.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            ? selectedMeteredAccountId
            : newMeteredAccountId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !targetId.isEmpty else {
            meteredFeedback = "请填写按量账号 ID。"
            return false
        }
        let account = MeteredAccountConfigModel(
            accountId: targetId,
            provider: meteredProvider,
            label: meteredLabel,
            enabled: true,
            region: meteredRegion,
            baseUrl: meteredBaseUrl,
            reusePlanCredentials: false,
            currency: meteredCurrency,
            dailyBudget: nil,
            monthlyBudget: nil,
            balanceAlertThreshold: nil,
            spike10mThreshold: nil,
            proxyInjectKey: false,
            refreshMinutes: 15,
            allowUnauthenticatedPassthrough: true
        )
        let resp = runtime.upsertMeteredAccount(account)
        if (resp["ok"] as? Bool) == true {
            selectedMeteredAccountId = targetId
            newMeteredAccountId = ""
            meteredFeedback = "已保存按量账号。"
            return true
        }
        meteredFeedback = HookupErrorText.clean(resp["error_zh"] as? String) ?? "保存按量账号失败。"
        return false
    }

    @discardableResult
    func deleteSelectedMeteredAccount(runtime: FFIBridge.Runtime?) -> Bool {
        guard let runtime else {
            meteredFeedback = "隔离模式，未删除配置。"
            return false
        }
        guard !selectedMeteredAccountId.isEmpty else {
            meteredFeedback = "请先选择按量账号。"
            return false
        }
        let resp = runtime.deleteMeteredAccount(accountId: selectedMeteredAccountId)
        if (resp["ok"] as? Bool) == true {
            meteredFeedback = "已删除按量账号。"
            selectedMeteredAccountId = ""
            return true
        }
        meteredFeedback = HookupErrorText.clean(resp["error_zh"] as? String) ?? "删除按量账号失败。"
        return false
    }

    func updateProxyAutoStart(_ enabled: Bool, runtime: FFIBridge.Runtime?, snapshot: DashboardSnapshot?) {
        proxyAutoStart = enabled
        guard let runtime else { return }
        let resp = runtime.saveProxyAutoStart(enabled, currentMetered: snapshot?.meteredPrefs ?? lastSyncedMetered)
        prefsFeedback = (resp["ok"] as? Bool) == true ? "已保存代理自启设置。" : HookupErrorText.clean(resp["error_zh"] as? String)
    }

    func updateShowOfflineBadge(_ enabled: Bool, runtime: FFIBridge.Runtime?) {
        showOfflineBadge = enabled
        guard let runtime else { return }
        let ok = runtime.saveAppearancePrefs(showOfflineBadge: enabled)
        prefsFeedback = ok ? "已保存离线徽章偏好。" : "保存离线徽章偏好失败。"
    }

    func updateReduceMotionInApp(_ enabled: Bool, runtime: FFIBridge.Runtime?) {
        reduceMotionInApp = enabled
        guard let runtime else { return }
        let ok = runtime.saveAppearancePrefs(reduceMotionInApp: enabled)
        prefsFeedback = ok ? "已保存动效偏好。" : "保存动效偏好失败。"
    }
}
