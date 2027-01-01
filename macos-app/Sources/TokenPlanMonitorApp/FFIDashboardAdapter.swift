import Foundation

/// Pure JSON parsers for M2 dashboard, history detail, and read-only settings DTOs.
enum FFIDashboardAdapter {
    static func finiteDouble(_ value: Any?) -> Double? {
        guard let num = value as? NSNumber else { return nil }
        let d = num.doubleValue
        return d.isFinite ? d : nil
    }

    static func parseDims(_ dict: [String: Any]?) -> DashboardDimsModel {
        guard let dict = dict else { return .zero }
        let input = (dict["input"] as? Int) ?? 0
        let output = (dict["output"] as? Int) ?? 0
        let cacheRead = (dict["cache_read"] as? Int) ?? 0
        let total = (dict["total"] as? Int) ?? (input + output + cacheRead)
        return DashboardDimsModel(input: input, output: output, cacheRead: cacheRead, total: total)
    }

    static func parseSparkline(_ raw: Any?) -> [Double] {
        guard let arr = raw as? [Any] else { return [] }
        return arr.compactMap { finiteDouble($0) }
    }

    static func parseByModel(_ raw: Any?) -> [SparklineModelSlice] {
        guard let items = raw as? [[Any]] else { return [] }
        return items.compactMap { pair in
            guard pair.count >= 2,
                  let key = pair[0] as? String,
                  let num = pair[1] as? NSNumber
            else { return nil }
            return SparklineModelSlice(modelKey: key, tokens: num.intValue)
        }
    }

    static func parseDashboard(_ dict: [String: Any]?) -> DashboardViewModel? {
        guard let dict = dict else { return nil }
        let prefsRaw = dict["ui_prefs"] as? [String: Any] ?? [:]
        let uiPrefs = DashboardUIPrefsModel(
            density: DashboardDensityKind(raw: prefsRaw["density"] as? String),
            palette: DashboardPaletteKind(raw: prefsRaw["palette"] as? String)
        )
        let heroRaw = dict["hero"] as? [String: Any] ?? [:]
        let hero = HeroDashboardSummaryModel(
            effectiveDailyBudget: heroRaw["effective_daily_budget"] as? String,
            todayCost: (heroRaw["today_cost"] as? String) ?? "0",
            todayCacheSaved: (heroRaw["today_cache_saved"] as? String) ?? "0",
            dailyBudgetPct: finiteDouble(heroRaw["daily_budget_pct"]),
            lowestRemainingPct: finiteDouble(heroRaw["lowest_remaining_pct"]),
            lowestAccountName: (heroRaw["lowest_account_name"] as? String) ?? "",
            lowestWindowLabel: (heroRaw["lowest_window_label"] as? String) ?? "",
            lowestTone: (heroRaw["lowest_tone"] as? String) ?? "unconfigured",
            nearestResetLabel: (heroRaw["nearest_reset_label"] as? String) ?? "",
            activeAgentCount: (heroRaw["active_agent_count"] as? Int) ?? 0,
            activeSubagentCount: (heroRaw["active_subagent_count"] as? Int) ?? 0,
            totalAgentCount: (heroRaw["total_agent_count"] as? Int) ?? 0
        )
        let windows = (dict["windows"] as? [[String: Any]] ?? []).map { w in
            WindowKpiSummaryModel(
                dims: parseDims(w["dims"] as? [String: Any]),
                totalTokens: (w["total_tokens"] as? Int) ?? 0,
                requests: (w["requests"] as? Int) ?? 0,
                cost: (w["cost"] as? String) ?? "0",
                cacheSavedCost: (w["cache_saved_cost"] as? String) ?? "0",
                cacheHitRatePct: finiteDouble(w["cache_hit_rate_pct"]) ?? 0,
                activeModels: (w["active_models"] as? Int) ?? 0,
                activeSources: (w["active_sources"] as? Int) ?? 0,
                tokensDeltaPct: finiteDouble(w["tokens_delta_pct"]),
                costDeltaPct: finiteDouble(w["cost_delta_pct"]),
                cacheHitDeltaPct: finiteDouble(w["cache_hit_delta_pct"]),
                activeModelsDeltaPct: finiteDouble(w["active_models_delta_pct"]),
                dailyAvgCost: (w["daily_avg_cost"] as? String) ?? "0",
                sparkTokens: parseSparkline(w["spark_tokens"]),
                sparkCost: parseSparkline(w["spark_cost"]),
                sparkCacheHit: parseSparkline(w["spark_cache_hit"]),
                sparkActivity: parseSparkline(w["spark_activity"])
            )
        }
        let todayHourly = (dict["today_hourly"] as? [[String: Any]] ?? []).map { h in
            HourlyPointModel(
                dims: parseDims(h["dims"] as? [String: Any]),
                cost: (h["cost"] as? String) ?? "0",
                cacheSaved: (h["cache_saved"] as? String) ?? "0",
                requests: (h["requests"] as? Int) ?? 0
            )
        }
        let heatmap = (dict["heatmap"] as? [[String: Any]] ?? []).map { c in
            HeatmapDayCellModel(
                date: (c["date"] as? String) ?? "",
                totalTokens: (c["total_tokens"] as? Int) ?? 0,
                costF64: finiteDouble(c["cost_f64"]) ?? 0,
                requests: (c["requests"] as? Int) ?? 0,
                tier: HeatmapTierKind(raw: c["tier"] as? String)
            )
        }
        let modelDict = (dict["model_dict"] as? [[String: Any]] ?? []).map { m in
            ModelDictEntryModel(
                modelKey: (m["model_key"] as? String) ?? "",
                displayName: (m["display_name"] as? String) ?? "",
                brandId: (m["brand_id"] as? String) ?? ""
            )
        }
        let sourceDict = (dict["source_dict"] as? [[String: Any]] ?? []).map { s in
            SourceDictEntryModel(
                sourceId: (s["source_id"] as? String) ?? "",
                label: (s["label"] as? String) ?? ""
            )
        }
        let dailyCells = (dict["daily_cells"] as? [[String: Any]] ?? []).map { c in
            DailyModelSourceCellModel(
                dayOffset: (c["day_offset"] as? Int) ?? 0,
                sourceIdx: (c["source_idx"] as? Int) ?? 0,
                modelIdx: (c["model_idx"] as? Int) ?? 0,
                requests: (c["requests"] as? Int) ?? 0,
                dims: parseDims(c["dims"] as? [String: Any]),
                costF64: finiteDouble(c["cost_f64"]) ?? 0,
                cacheSavedF64: finiteDouble(c["cache_saved_f64"]) ?? 0
            )
        }
        let hourlyCells = (dict["hourly_cells"] as? [[String: Any]] ?? []).map { c in
            HourlyModelSourceCellModel(
                hour: (c["hour"] as? Int) ?? 0,
                sourceIdx: (c["source_idx"] as? Int) ?? 0,
                modelIdx: (c["model_idx"] as? Int) ?? 0,
                requests: (c["requests"] as? Int) ?? 0,
                dims: parseDims(c["dims"] as? [String: Any]),
                costF64: finiteDouble(c["cost_f64"]) ?? 0,
                cacheSavedF64: finiteDouble(c["cache_saved_f64"]) ?? 0
            )
        }
        return DashboardViewModel(
            uiPrefs: uiPrefs,
            hero: hero,
            windows: windows,
            todayHourly: todayHourly,
            earliestDay: dict["earliest_day"] as? String,
            heatmap: heatmap,
            modelDict: modelDict,
            sourceDict: sourceDict,
            dailyCells: dailyCells,
            hourlyCells: hourlyCells
        )
    }

    private static func parseMeteredPoint(_ dict: [String: Any]) -> MeteredHistoryPointModel {
        let d = dict["dims"] as? [String: Any] ?? [:]
        return MeteredHistoryPointModel(
            bucket: (dict["bucket"] as? String) ?? "",
            isOfficial: (dict["is_official"] as? Bool) ?? false,
            cost: (dict["cost"] as? String) ?? "0",
            tokens: (dict["tokens"] as? Int) ?? 0,
            cacheRatePct: finiteDouble(dict["cache_rate_pct"]) ?? 0,
            dims: TokenTotals(
                input: (d["input"] as? Int) ?? 0,
                output: (d["output"] as? Int) ?? 0,
                cacheRead: (d["cache_read"] as? Int) ?? 0
            )
        )
    }

    static func parseHistoryDetail(_ dict: [String: Any]?) -> HistoryDetailModel? {
        guard let dict = dict else { return nil }
        let cycles = (dict["cycles"] as? [[String: Any]] ?? []).map { c in
            let samples = (c["samples"] as? [[String: Any]] ?? []).map { s in
                HistoryCycleSampleModel(
                    timestampLabel: (s["timestamp_label"] as? String) ?? "",
                    xNorm: finiteDouble(s["x_norm"]) ?? 0,
                    remainingPct: finiteDouble(s["remaining_pct"]) ?? 0,
                    usedPct: finiteDouble(s["used_pct"]) ?? 0,
                    absoluteLabel: s["absolute_label"] as? String
                )
            }
            return HistoryCycleModel(accountId: c["account_id"] as? String, samples: samples)
        }
        let meteredPoints = (dict["metered_points"] as? [[String: Any]] ?? []).map(parseMeteredPoint)
        var byAccount: [String: [MeteredHistoryPointModel]] = [:]
        if let map = dict["metered_points_by_account"] as? [String: [[String: Any]]] {
            for (k, list) in map {
                byAccount[k] = list.map(parseMeteredPoint)
            }
        }
        let options: [AccountOptionModel] = (dict["metered_account_options"] as? [[Any]] ?? []).compactMap { pair in
            guard pair.count >= 2,
                  let id = pair[0] as? String,
                  let label = pair[1] as? String
            else { return nil }
            return AccountOptionModel(id: id, label: label)
        }
        return HistoryDetailModel(
            currencySymbol: (dict["currency_symbol"] as? String) ?? "¥",
            cycles: cycles,
            resetMarksX: parseSparkline(dict["reset_marks_x"]),
            thresholdPct: finiteDouble(dict["threshold_pct"]) ?? 10,
            meteredPoints: meteredPoints,
            meteredPointsByAccount: byAccount,
            meteredAccountOptions: options,
            dailyBudget: finiteDouble(dict["daily_budget"]),
            unitLabel: dict["unit_label"] as? String
        )
    }

    static func parseConfigSettings(_ dict: [String: Any]?) -> ConfigSettingsModel? {
        guard let dict = dict else { return nil }
        let alertRaw = dict["alert"] as? [String: Any] ?? [:]
        let alert = AlertSettingsModel(
            enabled: (alertRaw["enabled"] as? Bool) ?? true,
            thresholdPercent: (alertRaw["threshold_percent"] as? Int) ?? 10,
            notifyOnReset: (alertRaw["notify_on_reset"] as? Bool) ?? false
        )
        let accounts = (dict["accounts"] as? [[String: Any]] ?? []).compactMap { a -> PlanAccountConfigModel? in
            guard let id = a["account_id"] as? String,
                  let provider = a["provider"] as? String
            else { return nil }
            return PlanAccountConfigModel(
                accountId: id,
                provider: provider,
                region: (a["region"] as? String) ?? "cn-beijing",
                label: (a["label"] as? String) ?? "",
                enabled: (a["enabled"] as? Bool) ?? true,
                planScope: (a["plan_scope"] as? String) ?? "all",
                planTierOverride: a["plan_tier_override"] as? String
            )
        }
        let rawData = try? JSONSerialization.data(withJSONObject: dict, options: [.sortedKeys])
        return ConfigSettingsModel(
            provider: (dict["provider"] as? String) ?? "volcengine",
            region: (dict["region"] as? String) ?? "cn-beijing",
            refreshMinutes: (dict["refresh_minutes"] as? Int) ?? 15,
            alert: alert,
            accounts: accounts,
            activeTargetId: (dict["active_target_id"] as? String) ?? "",
            overviewMode: (dict["overview_mode"] as? String) ?? "all",
            rawDictionaryData: rawData
        )
    }

    static func parseMeteredPrefs(_ dict: [String: Any]?) -> MeteredPrefsModel? {
        guard let dict = dict else { return nil }
        let accounts = (dict["accounts"] as? [[String: Any]] ?? []).compactMap { a -> MeteredAccountConfigModel? in
            guard let id = a["account_id"] as? String,
                  let provider = a["provider"] as? String
            else { return nil }
            return MeteredAccountConfigModel(
                accountId: id,
                provider: provider,
                label: (a["label"] as? String) ?? "",
                enabled: (a["enabled"] as? Bool) ?? true,
                region: (a["region"] as? String) ?? "cn-beijing",
                baseUrl: (a["base_url"] as? String) ?? "",
                reusePlanCredentials: (a["reuse_plan_credentials"] as? Bool) ?? false,
                currency: (a["currency"] as? String) ?? "CNY",
                dailyBudget: a["daily_budget"] as? String,
                monthlyBudget: a["monthly_budget"] as? String,
                balanceAlertThreshold: a["balance_alert_threshold"] as? String,
                spike10mThreshold: a["spike_10m_threshold"] as? String,
                proxyInjectKey: (a["proxy_inject_key"] as? Bool) ?? false,
                refreshMinutes: (a["refresh_minutes"] as? Int) ?? 15,
                allowUnauthenticatedPassthrough: (a["allow_unauthenticated_passthrough"] as? Bool) ?? true
            )
        }
        let pRaw = dict["proxy"] as? [String: Any] ?? [:]
        let proxy = MeteredProxyConfigModel(
            enabled: (pRaw["enabled"] as? Bool) ?? false,
            port: (pRaw["port"] as? Int) ?? 18765,
            injectStreamUsage: (pRaw["inject_stream_usage"] as? Bool) ?? true
        )
        let lRaw = dict["log_reader"] as? [String: Any] ?? [:]
        let lr = MeteredLogReaderConfigModel(
            enabled: (lRaw["enabled"] as? Bool) ?? true,
            claudeEnabled: (lRaw["claude_enabled"] as? Bool) ?? true,
            codexEnabled: (lRaw["codex_enabled"] as? Bool) ?? true,
            antigravityEnabled: (lRaw["antigravity_enabled"] as? Bool) ?? true,
            mimocodeEnabled: (lRaw["mimocode_enabled"] as? Bool) ?? true,
            opencodeEnabled: (lRaw["opencode_enabled"] as? Bool) ?? true,
            hermesEnabled: (lRaw["hermes_enabled"] as? Bool) ?? true,
            openclawEnabled: (lRaw["openclaw_enabled"] as? Bool) ?? true,
            orcaEnabled: (lRaw["orca_enabled"] as? Bool) ?? true
        )
        let fxRaw = dict["fx"] as? [String: Any] ?? [:]
        var rates: [String: String] = [:]
        if let rawRates = fxRaw["rates"] as? [String: Any] {
            for (k, v) in rawRates {
                if let s = v as? String { rates[k] = s }
            }
        }
        let fx = FxConversionConfigModel(
            enabled: (fxRaw["enabled"] as? Bool) ?? false,
            targetCurrency: (fxRaw["target_currency"] as? String) ?? "CNY",
            rates: rates
        )
        let rawData = try? JSONSerialization.data(withJSONObject: dict, options: [.sortedKeys])
        return MeteredPrefsModel(
            schemaVersion: (dict["schema_version"] as? Int) ?? 1,
            accounts: accounts,
            proxy: proxy,
            logReader: lr,
            fx: fx,
            alertEnabled: (dict["alert_enabled"] as? Bool) ?? true,
            proxyRespectEnvProxy: (dict["proxy_respect_env_proxy"] as? Bool) ?? true,
            rawDictionaryData: rawData
        )
    }

    static func parseTokenModelRows(_ raw: Any?) -> [TokenModelRowModel] {
        guard let rows = raw as? [[String: Any]] else { return [] }
        return rows.map { row in
            TokenModelRowModel(
                modelKey: (row["model_key"] as? String) ?? "",
                displayName: (row["display_name"] as? String) ?? "模型",
                brandId: (row["brand_id"] as? String) ?? "orca",
                sourceId: (row["source_id"] as? String) ?? "",
                sourceLabel: (row["source_label"] as? String) ?? "本地",
                requests: (row["requests"] as? Int) ?? 0,
                dims: parseDims(row["dims"] as? [String: Any])
            )
        }
    }

    static func parseMeteredSummary(_ dict: [String: Any]?) -> MeteredSummary? {
        guard let dict = dict else { return nil }
        let rawAccounts = dict["accounts"] as? [[String: Any]] ?? []
        let accounts = rawAccounts.compactMap { $0["name"] as? String }
        let details: [MeteredAccountDetailModel] = rawAccounts.map { item in
            MeteredAccountDetailModel(
                name: (item["name"] as? String) ?? "按量账号",
                brandId: (item["brand_id"] as? String) ?? "openai_compatible",
                todayCost: (item["today_cost"] as? String) ?? "0",
                todayTokens: (item["today_tokens"] as? Int) ?? 0,
                balance: item["balance"] as? String,
                pointsBalance: item["points_balance"] as? String,
                isEstimated: (item["is_estimated"] as? Bool) ?? false
            )
        }
            let vaultStatuses: [MeteredVaultStatusModel] = (dict["vault_status"] as? [[String: Any]] ?? []).compactMap { v in
            guard let id = v["account_id"] as? String else { return nil }
            return MeteredVaultStatusModel(
                accountId: id,
                provider: (v["provider"] as? String) ?? "openai_compatible",
                label: (v["label"] as? String) ?? "",
                enabled: (v["enabled"] as? Bool) ?? true,
                vaultSaved: (v["vault_saved"] as? Bool) ?? false,
                vaultMaskedSuffix: v["vault_masked_suffix"] as? String,
                vaultErrorZh: v["vault_error_zh"] as? String
            )
        }
        return MeteredSummary(
            enabled: (dict["enabled"] as? Bool) ?? false,
            todayCost: (dict["today_cost"] as? String) ?? "0",
            monthCost: (dict["month_cost"] as? String) ?? "0",
            currencySymbol: (dict["currency_symbol"] as? String) ?? "¥",
            currencyCode: (dict["currency_code"] as? String) ?? "CNY",
            todayTokens: (dict["today_tokens"] as? Int) ?? 0,
            liveTokS: (dict["live_tok_s"] as? NSNumber)?.intValue ?? 0,
            accounts: accounts,
            accountDetails: details,
            vaultStatuses: vaultStatuses
        )
    }
}
