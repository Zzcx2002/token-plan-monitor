import Foundation
import SwiftUI

struct HookupSavedTargetPref: Equatable {
    let savedModel: String?
    let savedApiMode: String?
    let savedBaseUrl: String?
    let savedAuthStyle: String?
    let savedEnvKey: String?
    let savedReasoningEffort: String?
    let savedSubagentModel: String?
    let savedAutoModeModel: String?

    var hasAnyValue: Bool {
        [
            savedModel, savedApiMode, savedBaseUrl, savedAuthStyle,
            savedEnvKey, savedReasoningEffort, savedSubagentModel, savedAutoModeModel
        ].contains { value in
            guard let value else { return false }
            return !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        }
    }

    static func parse(_ dict: [String: Any]) -> HookupSavedTargetPref? {
        func nonEmpty(_ key: String) -> String? {
            guard let raw = (dict[key] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines),
                  !raw.isEmpty
            else { return nil }
            return raw
        }
        let pref = HookupSavedTargetPref(
            savedModel: nonEmpty("saved_model"),
            savedApiMode: nonEmpty("saved_api_mode"),
            savedBaseUrl: nonEmpty("saved_base_url"),
            savedAuthStyle: nonEmpty("saved_auth_style"),
            savedEnvKey: nonEmpty("saved_env_key"),
            savedReasoningEffort: nonEmpty("saved_reasoning_effort"),
            savedSubagentModel: nonEmpty("saved_subagent_model"),
            savedAutoModeModel: nonEmpty("saved_auto_mode_model")
        )
        return pref.hasAnyValue ? pref : nil
    }
}

struct HookupCatalogModelItem: Equatable, Identifiable {
    let id: String
    let displayName: String
    let description: String?
}

struct HookupCatalogResultModel: Equatable {
    let ok: Bool
    let models: [HookupCatalogModelItem]
    let modelIds: [String]
    let source: String
    let sourceBadge: String
    let cacheHit: Bool
    let isStale: Bool
    let fetchedAtSecs: Double?
    let cacheAgeSecs: Double?
    let cacheTtlSecs: Double
    let resolvedUrlKey: String
    let notice: String
    let isError: Bool
    let planAgreementRequired: Bool

    var isCacheBadgeVisible: Bool {
        cacheHit || source == "local_cache" || source == "live_online" || !sourceBadge.isEmpty
    }

    var badgeText: String {
        if cacheHit || source == "local_cache" {
            if let age = cacheAgeSecs {
                let hrs = max(0, Int(age / 3600.0))
                return isStale ? "缓存已过期 (\(hrs)h)" : "24h 缓存 · \(hrs)h 前"
            }
            return isStale ? "24h 缓存已过期" : "24h 缓存"
        }
        if !sourceBadge.isEmpty {
            return sourceBadge
        }
        switch source {
        case "live_online": return "在线目录"
        case "static_fallback": return "内置清单"
        default: return "未加载"
        }
    }
}

enum HookupCatalogBadgeColors {
    struct Pair: Equatable {
        let foreground: RGBA
        let background: RGBA
    }

    static func cacheBadge(for mode: TPMThemeMode) -> Pair {
        switch mode {
        case .standardLight:
            return Pair(foreground: RGBA(hex: "#1E3A8A"), background: RGBA(hex: "#EFF4FF"))
        case .standardDark:
            return Pair(foreground: RGBA(hex: "#BFDBFE"), background: RGBA(hex: "#1A2438"))
        case .hcLight:
            return Pair(foreground: RGBA(hex: "#083EA0"), background: RGBA(hex: "#EEF2FA"))
        case .hcDark:
            return Pair(foreground: RGBA(hex: "#B8E0FF"), background: RGBA(hex: "#141B29"))
        }
    }
}

extension HookupTargetModel {
    /// UI-safe subtitle with raw config filenames removed (`HIG-34`).
    var displaySubtitle: String {
        if id == "zcode" {
            return "本地供应商配置 · 运行态硬阻断"
        }
        if id == "qwen_code" {
            return "配置最小合并"
        }
        return subtitle
    }
}

extension HookupNotices {
    /// UI-safe ZCode block banner copy without raw config filename (`HIG-34`).
    static let displayZCodeBlockMessage =
        "检测到 ZCode 正在运行（退出或轮询锁可能覆写本地供应商配置），已阻止写入"
}

extension HookupPayloadBuilder {
    static func fetchCatalogCommand(
        provider: String,
        cliTarget: String,
        apiMode: String,
        baseUrl: String,
        region: String,
        planScope: String,
        accountId: String?,
        forceRefresh: Bool,
        apiKey: String? = nil
    ) -> [String: Any] {
        var payload: [String: Any] = [
            "provider": provider,
            "cli_target": cliTarget,
            "api_mode": apiMode.isEmpty ? "anthropic_messages" : apiMode,
            "source_kind": "plan",
            "base_url": baseUrl,
            "region": region,
            "plan_scope": planScope,
            "force_refresh": forceRefresh
        ]
        if let accountId, !accountId.isEmpty {
            payload["account_id"] = accountId
        }
        if let apiKey, !apiKey.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            payload["api_key"] = apiKey.trimmingCharacters(in: .whitespacesAndNewlines)
        }
        return ["cmd": "hookup_fetch_catalog", "payload": payload]
    }

    static func parseCatalogResult(_ dict: [String: Any]) -> HookupCatalogResultModel {
        let rawModels = (dict["models"] as? [[String: Any]]) ?? []
        let models = rawModels.compactMap { item -> HookupCatalogModelItem? in
            guard let id = item["id"] as? String, !id.isEmpty else { return nil }
            let name = (item["display_name"] as? String) ?? id
            return HookupCatalogModelItem(
                id: id,
                displayName: name.isEmpty ? id : name,
                description: item["description"] as? String
            )
        }
        let ids = (dict["model_ids"] as? [String]) ?? models.map(\.id)
        return HookupCatalogResultModel(
            ok: (dict["ok"] as? Bool) ?? false,
            models: models,
            modelIds: ids,
            source: (dict["source"] as? String) ?? "empty",
            sourceBadge: (dict["source_badge"] as? String) ?? "",
            cacheHit: (dict["cache_hit"] as? Bool) ?? false,
            isStale: (dict["is_stale"] as? Bool) ?? false,
            fetchedAtSecs: (dict["fetched_at_secs"] as? NSNumber)?.doubleValue,
            cacheAgeSecs: (dict["cache_age_secs"] as? NSNumber)?.doubleValue,
            cacheTtlSecs: (dict["cache_ttl_secs"] as? NSNumber)?.doubleValue ?? 86400,
            resolvedUrlKey: (dict["resolved_url_key"] as? String) ?? "",
            notice: (dict["notice"] as? String) ?? "",
            isError: (dict["is_error"] as? Bool) ?? false,
            planAgreementRequired: (dict["plan_agreement_required"] as? Bool) ?? false
        )
    }

    static func saveHookupPrefsCommand(
        provider: String,
        planScope: String,
        region: String,
        isTeam: Bool,
        cliTargets: [String],
        model: String,
        apiMode: String,
        baseUrl: String,
        envKey: String,
        authStyle: String = "",
        bailianCodingEndpoint: String? = nil
    ) -> [String: Any] {
        var pref: [String: Any] = [
            "model": model,
            "api_mode": apiMode,
            "base_url": baseUrl
        ]
        if !envKey.isEmpty { pref["env_key"] = envKey }
        if !authStyle.isEmpty { pref["auth_style"] = authStyle }
        let entries: [[String: Any]] = cliTargets.map { cli in
            [
                "cli_target": cli,
                "provider": provider,
                "plan_scope": planScope,
                "region": region,
                "is_team": isTeam,
                "pref": pref
            ]
        }
        var payload: [String: Any] = [
            "provider": provider,
            "plan_scope": planScope,
            "region": region,
            "is_team": isTeam,
            "targets": entries
        ]
        if let bailianCodingEndpoint, !bailianCodingEndpoint.isEmpty {
            payload["bailian_coding_endpoint"] = bailianCodingEndpoint
        }
        return ["cmd": "hookup_save_prefs", "payload": payload]
    }
}

@MainActor
extension HookupStore {
    func applySavedPrefBackfill(from ctx: HookupResolvedContextModel) {
        savedPrefsPresent = ctx.savedPrefsPresent
        var prefsMap: [String: HookupSavedTargetPref] = [:]
        for item in ctx.resolvedTargets {
            if let sp = item.savedPref {
                prefsMap[item.cliTarget] = sp
            }
        }
        savedTargetPrefs = prefsMap
        guard ctx.savedPrefsPresent else { return }
        if let preferred = ctx.resolvedTargets.first(where: { $0.savedPref != nil })?.savedPref {
            if let sm = preferred.savedModel, !sm.isEmpty { model = sm }
            if let smode = preferred.savedApiMode, !smode.isEmpty { apiMode = smode }
            if let sbase = preferred.savedBaseUrl, !sbase.isEmpty { baseUrl = sbase }
            if let senv = preferred.savedEnvKey, !senv.isEmpty { envKey = senv }
        }
    }

    @discardableResult
    func fetchCatalog(forceRefresh: Bool = false, cliTarget: String = "claude") -> Bool {
        guard let runtime else {
            catalogResult = HookupCatalogResultModel(
                ok: false, models: [], modelIds: [], source: "empty",
                sourceBadge: "离线预览", cacheHit: false, isStale: false,
                fetchedAtSecs: nil, cacheAgeSecs: nil, cacheTtlSecs: 86400,
                resolvedUrlKey: "", notice: "预览模式未连接在线目录。",
                isError: false, planAgreementRequired: false
            )
            return false
        }
        isFetchingCatalog = true
        defer { isFetchingCatalog = false }
        let cmd = HookupPayloadBuilder.fetchCatalogCommand(
            provider: provider,
            cliTarget: cliTarget,
            apiMode: apiMode,
            baseUrl: baseUrl,
            region: region,
            planScope: planScope,
            accountId: accountId,
            forceRefresh: forceRefresh,
            apiKey: keyVault.draft.isEmpty ? nil : keyVault.draft
        )
        let parsed = HookupPayloadBuilder.parseCatalogResult(runtime.dispatchJSON(cmd))
        catalogResult = parsed
        if parsed.ok, let first = parsed.modelIds.first, model.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            model = first
        }
        return parsed.ok
    }

    @discardableResult
    func savePrefs(cliTargets: [String]? = nil) -> Bool {
        guard let runtime, !previewMode else { return false }
        let targetsToSave = (cliTargets ?? writableSelectedIds).filter { !$0.isEmpty }
        guard !targetsToSave.isEmpty else { return false }
        let cmd = HookupPayloadBuilder.saveHookupPrefsCommand(
            provider: provider,
            planScope: planScope,
            region: region,
            isTeam: isTeam,
            cliTargets: targetsToSave,
            model: model,
            apiMode: apiMode,
            baseUrl: baseUrl,
            envKey: envKey,
            bailianCodingEndpoint: (provider == "bailian" && planScope == "coding_plan") ? bailianCodingEndpoint : nil
        )
        let parsed = HookupPayloadBuilder.parseHookupPrefs(runtime.dispatchJSON(cmd))
        if parsed.ok {
            prefsWarningZh = parsed.prefsWarningZh
            return true
        }
        prefsWarningZh = parsed.prefsWarningZh ?? parsed.errorZh
        return false
    }
}

struct HookupCatalogControlBar: View {
    @ObservedObject var store: HookupStore
    let theme: ResolvedTheme

    var body: some View {
        let badgeColors = HookupCatalogBadgeColors.cacheBadge(for: theme.mode)
        HStack(spacing: 8) {
            if let cat = store.catalogResult, !cat.modelIds.isEmpty {
                Menu {
                    ForEach(cat.models) { item in
                        Button(item.displayName == item.id ? item.id : "\(item.displayName) (\(item.id))") {
                            store.model = item.id
                        }
                    }
                } label: {
                    HStack(spacing: 4) {
                        Image(systemName: "list.bullet")
                            .font(.system(size: 10, weight: .semibold))
                        Text("选择在线模型 (\(cat.modelIds.count))")
                            .font(.system(size: 11, weight: .medium))
                    }
                    .foregroundStyle(theme.tokens.text.color)
                    .padding(.horizontal, 8)
                    .frame(height: 24)
                    .background(
                        RoundedRectangle(cornerRadius: 6, style: .continuous)
                            .fill(theme.tokens.well.color)
                    )
                }
                .buttonStyle(.plain)
            }
            Button {
                _ = store.fetchCatalog(forceRefresh: store.catalogResult != nil)
            } label: {
                HStack(spacing: 4) {
                    Image(systemName: "arrow.clockwise")
                        .font(.system(size: 10, weight: .semibold))
                    Text(store.isFetchingCatalog ? "拉取中..." : (store.catalogResult == nil ? "拉取模型目录" : "刷新目录"))
                        .font(.system(size: 11, weight: .medium))
                }
            }
            .buttonStyle(SecondaryButtonStyle(theme: theme))
            .disabled(store.isFetchingCatalog)
            if let cat = store.catalogResult, cat.isCacheBadgeVisible {
                Text(cat.badgeText)
                    .font(.system(size: 10, weight: .semibold).monospacedDigit())
                    .foregroundStyle(badgeColors.foreground.color)
                    .padding(.horizontal, 7)
                    .padding(.vertical, 3)
                    .background(
                        Capsule(style: .continuous)
                            .fill(badgeColors.background.color)
                    )
                    .overlay(
                        Capsule(style: .continuous)
                            .strokeBorder(
                                theme.isHighContrast ? badgeColors.foreground.color.opacity(0.6) : Color.clear,
                                lineWidth: 1
                            )
                    )
                    .help(cat.notice)
                    .accessibilityIdentifier("hookup_catalog_cache_badge")
            }
            Spacer(minLength: 4)
            if let cat = store.catalogResult, !cat.notice.isEmpty {
                Text(cat.notice)
                    .font(.system(size: 10, weight: .medium))
                    .foregroundStyle(cat.isError ? SchemeAPalette.resolve(selected: .blue, theme: theme).error.color : theme.tokens.sub.color)
                    .lineLimit(1)
            }
        }
    }
}
