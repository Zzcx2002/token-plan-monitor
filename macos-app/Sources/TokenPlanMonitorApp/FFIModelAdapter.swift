import Foundation
import SwiftUI

/// Decodes immutable `tpm_runtime_snapshot_json` v2 DTOs into `DashboardSnapshot`.
enum FFIModelAdapter {
    static func snapshot(fromJSON json: String) -> DashboardSnapshot? {
        guard let data = json.data(using: .utf8),
              let root = try? JSONSerialization.jsonObject(with: data),
              let obj = root as? [String: Any]
        else { return nil }

        let configuredAccounts = obj["config_accounts"] as? [[String: Any]] ?? []
        let scopeByAccountId: [String: String] = Dictionary(
            configuredAccounts.compactMap { entry in
                guard let id = entry["account_id"] as? String,
                      let scope = entry["plan_scope"] as? String, !scope.isEmpty
                else { return nil }
                return (id, scope)
            },
            uniquingKeysWith: { first, _ in first }
        )
        let accountsArray = obj["accounts"] as? [[String: Any]] ?? []
        let accounts: [AccountSnapshot] = accountsArray.enumerated().map { index, item in
            let accId = (item["id"] as? String) ?? "account-\(index)"
            let windows = (item["windows"] as? [[String: Any]] ?? []).enumerated().map { wIndex, w in
                let used = (w["used_percent"] as? Double) ?? 0
                let remaining = max(0, min(100, 100 - used))
                let resetLabel = (w["reset_label"] as? String) ?? ""
                return QuotaWindowModel(
                    id: "\(index)-\(wIndex)",
                    label: (w["label"] as? String) ?? "窗口",
                    remainingPercent: remaining,
                    usedPercent: used,
                    resetLabel: resetLabel,
                    resetPending: resetLabel.contains("待确认"),
                    tone: (w["tone"] as? String) ?? "ok",
                    risk: (w["risk"] as? String) ?? "ok",
                    thresholdPercent: (w["threshold_percent"] as? Double) ?? 10,
                    quota: FFIDashboardAdapter.finiteDouble(w["quota"]),
                    used: FFIDashboardAdapter.finiteDouble(w["used"]),
                    burnRatePctPerHour: FFIDashboardAdapter.finiteDouble(w["burn_rate_pct_per_hour"]),
                    etaSeconds: (w["eta_seconds"] as? NSNumber)?.uint64Value,
                    timeProgress: FFIDashboardAdapter.finiteDouble(w["time_progress"])
                )
            }
            let staleHint = item["stale_hint"] as? String
            let isStale = (item["is_stale"] as? Bool) ?? false
            let updatedHint = item["updated_hint"] as? String
            let vaultSaved = (item["vault_saved"] as? Bool) ?? false
            let suffix = item["vault_masked_suffix"] as? String
            let akSuffix = item["vault_ak_masked_suffix"] as? String
            return AccountSnapshot(
                id: accId,
                name: (item["name"] as? String) ?? "套餐",
                brandId: (item["brand_id"] as? String) ?? "volcengine",
                provider: (item["brand_id"] as? String) ?? "volcengine",
                windows: windows,
                lastError: item["last_error"] as? String,
                isStale: isStale,
                staleHint: staleHint,
                updatedHint: updatedHint,
                vaultSaved: vaultSaved,
                vaultMaskedSuffix: suffix,
                vaultAkMaskedSuffix: akSuffix,
                vaultErrorZh: item["vault_error_zh"] as? String,
                planName: item["plan_name"] as? String,
                planTier: item["plan_tier"] as? String,
                planTierSource: item["plan_tier_source"] as? String,
                planScope: (item["plan_scope"] as? String) ?? scopeByAccountId[accId]
            )
        }

        let m3 = obj["m3"] as? [String: Any] ?? [:]
        let agentGroups = parseAgentGroups(m3["agent_groups"] as? [[String: Any]] ?? [])
        let topAgents = parseAgentRows(obj["agents"] as? [[String: Any]] ?? [])

        var tokens = TokenTotals.zero
        if let tokenStats = m3["token_stats"] as? [String: Any],
           let buckets = tokenStats["buckets"] as? [[String: Any]]
        {
            var input = 0
            var output = 0
            var cacheRead = 0
            for bucket in buckets {
                if let dims = bucket["dims"] as? [String: Any] {
                    input += (dims["input"] as? Int) ?? 0
                    output += (dims["output"] as? Int) ?? 0
                    cacheRead += (dims["cache_read"] as? Int) ?? 0
                }
            }
            tokens = TokenTotals(input: input, output: output, cacheRead: cacheRead)
        } else if let metered = obj["metered"] as? [String: Any],
                  let dims = metered["today_dims"] as? [String: Any]
        {
            tokens = TokenTotals(
                input: (dims["input"] as? Int) ?? 0,
                output: (dims["output"] as? Int) ?? 0,
                cacheRead: (dims["cache_read"] as? Int) ?? 0
            )
        }

        var history: [HistoryPoint] = []
        if let tokenStats = m3["token_stats"] as? [String: Any],
           let buckets = tokenStats["buckets"] as? [[String: Any]]
        {
            history = buckets.enumerated().map { index, bucket in
                let dims = bucket["dims"] as? [String: Any] ?? [:]
                return HistoryPoint(
                    label: (bucket["label"] as? String) ?? "\(index + 1)",
                    input: (dims["input"] as? Int) ?? 0,
                    output: (dims["output"] as? Int) ?? 0,
                    cacheRead: (dims["cache_read"] as? Int) ?? 0,
                    byModel: FFIDashboardAdapter.parseByModel(bucket["by_model"])
                )
            }
        }

        var models: [ModelShare] = []
        if let tokenStats = m3["token_stats"] as? [String: Any],
           let rows = tokenStats["models"] as? [[String: Any]]
        {
            let totalModelTokens = max(
                1,
                rows.reduce(0) { partial, row in
                    let dims = row["dims"] as? [String: Any] ?? [:]
                    return partial + ((dims["total"] as? Int) ?? 0)
                }
            )
            models = rows.map { row in
                let dims = row["dims"] as? [String: Any] ?? [:]
                let total = (dims["total"] as? Int) ?? 0
                return ModelShare(
                    name: (row["display_name"] as? String) ?? "模型",
                    share: Double(total) / Double(totalModelTokens),
                    tokens: total
                )
            }
        }

        let meteredModelsRaw = m3["metered_models"] as? [[String: Any]] ?? []
        let meteredModels: [ModelShare] = meteredModelsRaw.compactMap { row in
            guard let name = row["display_name"] as? String ?? row["model_key"] as? String else { return nil }
            let total = (row["tokens"] as? Int) ?? 0
            let pct = FFIDashboardAdapter.finiteDouble(row["share_pct"]) ?? 0
            return ModelShare(name: name, share: pct / 100.0, tokens: total)
        }
        let planName = accounts.first?.name
            ?? (configuredAccounts.first?["label"] as? String)
            ?? "Agent Plan"
        let provider = accounts.first?.provider
            ?? (configuredAccounts.first?["provider"] as? String)
            ?? "volcengine"
        let updatedLabel = (obj["updated_label"] as? String) ?? ""
        let abi = (obj["abi_version"] as? Int).map { UInt32($0) } ?? FFIBridge.expectedABIVersion
        let appearance = obj["appearance"] as? [String: Any] ?? [:]
        let themePref = (appearance["theme"] as? String) ?? (obj["theme_pref"] as? String) ?? "system"
        let revision = (obj["revision"] as? NSNumber)?.uint64Value ?? 0
        let widgetRoot = obj["widget"] as? [String: Any]
        let widgetInner = (widgetRoot?["widget"] as? [String: Any]) ?? widgetRoot
        let widgetVisible = (widgetInner?["visible"] as? Bool) ?? true
        let widgetLayout = DesktopCardLayoutKind(raw: widgetInner?["layout"] as? String)
        let widgetX = FFIDashboardAdapter.finiteDouble(widgetInner?["x"])
        let widgetY = FFIDashboardAdapter.finiteDouble(widgetInner?["y"])
        let widgetW = FFIDashboardAdapter.finiteDouble(widgetInner?["mac_width"])
            ?? FFIDashboardAdapter.finiteDouble(widgetInner?["width"])
        let widgetH = FFIDashboardAdapter.finiteDouble(widgetInner?["mac_height"])
            ?? FFIDashboardAdapter.finiteDouble(widgetInner?["height"])
        let widgetConfig = WidgetConfigModel(
            visible: widgetVisible,
            layout: widgetLayout,
            x: widgetX,
            y: widgetY,
            width: widgetW,
            height: widgetH
        )
        let widgetRawData = widgetRoot.flatMap {
            try? JSONSerialization.data(withJSONObject: $0, options: [.sortedKeys])
        }
        let parsedDashboard = FFIDashboardAdapter.parseDashboard(m3["dashboard"] as? [String: Any])
        let todayCacheHitRatePct = parsedDashboard?.windows.first?.cacheHitRatePct
            ?? (tokens.total > 0 ? tokens.cacheHitRatePct : nil)
        let appearancePalette: DashboardPaletteKind = {
            if let raw = appearance["color_palette"] as? String, !raw.isEmpty {
                return DashboardPaletteKind(raw: raw)
            }
            return parsedDashboard?.uiPrefs.palette ?? .blue
        }()
        let appearanceDensity: DashboardDensityKind = {
            if let raw = appearance["dashboard_density"] as? String, !raw.isEmpty {
                return DashboardDensityKind(raw: raw)
            }
            return parsedDashboard?.uiPrefs.density ?? .bento
        }()
        let appearanceShowOfflineBadge = (appearance["show_offline_badge"] as? Bool) ?? true
        let appearanceReduceMotionInApp = (appearance["reduce_motion_in_app"] as? Bool) ?? false
        let tokenStatsDict = m3["token_stats"] as? [String: Any]
        let tokenModelRows = FFIDashboardAdapter.parseTokenModelRows(tokenStatsDict?["models"])
        let tokenModelsByRange = (tokenStatsDict?["models_by_range"] as? [Any] ?? [])
            .map { FFIDashboardAdapter.parseTokenModelRows($0) }
        let anyStale = accounts.contains(where: { $0.isStale })
        let resetPending = accounts.contains { account in
            account.windows.contains(where: { $0.resetPending })
        }
        let staleHint = accounts.compactMap(\.staleHint).first
        let quotaUsed = accounts.first?.windows.first?.usedPercent ?? 0
        let quotaTotal = 100.0

        return DashboardSnapshot(
            planName: planName,
            provider: provider,
            offline: anyStale,
            updatedAt: updatedLabel,
            quotaUsed: quotaUsed,
            quotaTotal: quotaTotal,
            tokens: tokens,
            history: history,
            agents: topAgents,
            models: models,
            meteredModels: meteredModels,
            todayCacheHitRatePct: todayCacheHitRatePct,
            accounts: accounts,
            agentGroups: agentGroups,
            staleHint: staleHint,
            resetPending: resetPending,
            metered: FFIDashboardAdapter.parseMeteredSummary(obj["metered"] as? [String: Any]),
            appearanceTheme: themePref,
            abiVersion: abi,
            dashboard: parsedDashboard,
            historyDetail: FFIDashboardAdapter.parseHistoryDetail(m3["history"] as? [String: Any]),
            configSettings: FFIDashboardAdapter.parseConfigSettings(obj["config_settings"] as? [String: Any]),
            meteredPrefs: FFIDashboardAdapter.parseMeteredPrefs(obj["metered_prefs"] as? [String: Any]),
            installedAgentsScan: FFIAgentOps.parseScanSnapshot(obj["installed_agents_scan"] as? [String: Any]),
            agentUpdates: FFIAgentOps.parseUpdateReport(obj["agent_updates"] as? [String: Any]),
            agentsConfig: FFIAgentOps.parseAgentsConfig(obj["agents_config"] as? [String: Any]),
            appearancePalette: appearancePalette,
            appearanceDensity: appearanceDensity,
            appearanceShowOfflineBadge: appearanceShowOfflineBadge,
            appearanceReduceMotionInApp: appearanceReduceMotionInApp,
            tokenModelRows: tokenModelRows,
            tokenModelsByRange: tokenModelsByRange,
            widgetVisible: widgetVisible,
            widgetConfig: widgetConfig,
            widgetRawData: widgetRawData,
            revision: revision,
            vaultErrorZh: obj["vault_error_zh"] as? String,
            prefsWarningZh: obj["prefs_warning_zh"] as? String
        )
    }

    static func parseAgentGroups(_ raw: [[String: Any]]) -> [AgentGroupModel] {
        raw.enumerated().map { index, item in
            let parentDict = item["parent"] as? [String: Any] ?? [:]
            let subDicts = item["subagents"] as? [[String: Any]] ?? []
            let parent = parseAgentRow(parentDict, fallbackIndex: index, isSubagent: false)
            let subagents = subDicts.enumerated().map { sIndex, sub in
                parseAgentRow(sub, fallbackIndex: index * 100 + sIndex, isSubagent: true)
            }
            let phase = AgentPhaseKind(rawStatus: item["collapsed_phase"] as? String)
            let rawStatus = (item["raw_status"] as? String) ?? phase.rawValue
            let displayStatus = (item["display_status"] as? String) ?? phase.statusLabel
            return AgentGroupModel(
                id: (item["id"] as? String) ?? "group-\(index)",
                parent: parent,
                subagents: subagents,
                collapsedPhase: phase,
                rawStatus: rawStatus,
                displayStatus: displayStatus,
                waitingForSubagents: (item["waiting_for_subagents"] as? Bool) ?? false,
                isOrphan: (item["is_orphan"] as? Bool) ?? false
            )
        }
    }

    static func parseAgentRows(_ raw: [[String: Any]]) -> [AgentModel] {
        raw.enumerated().map { index, item in
            parseAgentRow(item, fallbackIndex: index, isSubagent: (item["is_subagent"] as? Bool) ?? false)
        }
    }

    static func parseAgentRow(
        _ dict: [String: Any],
        fallbackIndex: Int,
        isSubagent: Bool
    ) -> AgentModel {
        let title = (dict["title"] as? String) ?? "Agent"
        let brandId = (dict["brand_id"] as? String) ?? "orca"
        let phase = AgentPhaseKind(rawStatus: dict["phase"] as? String)
        let statusText = (dict["status_text"] as? String) ?? phase.statusLabel
        let elapsedLabel = (dict["elapsed_label"] as? String) ?? ""
        let elapsedBase = dict["elapsed_base_secs"] as? Int
        let subagentCount = (dict["subagent_count"] as? Int) ?? 0
        let isOrca = (dict["is_orca"] as? Bool) ?? false
        let isBot = (dict["is_bot"] as? Bool) ?? false
        let isBotDirect = (dict["is_bot_direct"] as? Bool) ?? isBot
        let roleSource = (dict["subagent_kind"] as? String) ?? (isSubagent ? "子代理" : "主代理")
        let roleBadge = AgentRoleBadge.derive(role: roleSource, isOrphan: false)
        let summary = subagentCount > 0 ? "\(subagentCount) 个子代理活跃" : ""
        return AgentModel(
            id: "\(brandId)-\(fallbackIndex)-\(title)",
            title: title,
            brandId: brandId,
            role: roleSource,
            roleBadge: roleBadge,
            workspace: (dict["workspace"] as? String) ?? "",
            statusText: statusText,
            phase: phase,
            elapsedLabel: elapsedLabel,
            elapsedBaseSecs: elapsedBase,
            tokens: .zero,
            isBot: isBot,
            isBotDirect: isBotDirect,
            isSubagent: isSubagent,
            isOrca: isOrca,
            isOrphan: false,
            subagentCount: subagentCount,
            summary: summary,
            source: (dict["source"] as? String) ?? "",
            remoteHost: dict["remote_host"] as? String
        )
    }
}
