import Foundation

/// Pure JSON parsers and `FFIBridge.Runtime` dispatch wrappers for agent scan,
/// update check, and onboarding routed through `tpm_runtime_dispatch_json`.
enum FFIAgentOps {
    static func parseScanSnapshot(_ dict: [String: Any]?) -> InstallScanSnapshotModel? {
        guard let dict = dict else { return nil }
        let agents = (dict["agents"] as? [[String: Any]] ?? []).compactMap { a -> InstalledAgentRecordModel? in
            guard let agentId = a["agent_id"] as? String else { return nil }
            return InstalledAgentRecordModel(
                agentId: agentId,
                displayName: (a["display_name"] as? String) ?? agentId,
                installed: (a["installed"] as? Bool) ?? false,
                running: (a["running"] as? Bool) ?? false,
                detectedChannel: (a["detected_channel"] as? String) ?? "",
                primaryTrack: (a["primary_track"] as? String) ?? "",
                version: a["version"] as? String,
                versionSource: a["version_source"] as? String,
                cliVersion: a["cli_version"] as? String,
                desktopVersion: a["desktop_version"] as? String,
                binaryPath: a["binary_path"] as? String,
                hookInstalled: (a["hook_installed"] as? Bool) ?? false,
                hookSupported: (a["hook_supported"] as? Bool) ?? false,
                hookupCliId: a["hookup_cli_id"] as? String
            )
        }
        return InstallScanSnapshotModel(
            ok: (dict["ok"] as? Bool) ?? false,
            agents: agents,
            detectedHookupClis: (dict["detected_hookup_clis"] as? [String]) ?? [],
            spawnCount: (dict["spawn_count"] as? Int) ?? 0,
            tierAUs: (dict["tier_a_us"] as? Int) ?? 0,
            tierBUs: (dict["tier_b_us"] as? Int) ?? 0,
            tierCUs: (dict["tier_c_us"] as? Int) ?? 0
        )
    }

    static func parseAgentsConfig(_ dict: [String: Any]?) -> AgentsConfigModel? {
        guard let dict else { return nil }
        let defaults = AgentCatalogRegistry.defaults
        let inner = (dict["agents"] as? [String: Any]) ?? dict
        let customRaw = (inner["custom_agents"] as? [[String: Any]]) ?? []
        let customAgents: [CustomAgentConfigModel] = customRaw.compactMap { item in
            guard let id = item["agent_id"] as? String,
                  let label = item["label"] as? String,
                  let pattern = item["pattern"] as? String
            else { return nil }
            let rawData = try? JSONSerialization.data(withJSONObject: item, options: [.sortedKeys])
            return CustomAgentConfigModel(agentId: id, label: label, pattern: pattern, rawDictionaryData: rawData)
        }
        let enabledAgents: [String] = {
            if let explicit = inner["enabled_agents"] as? [String] {
                return explicit
            }
            return defaults.enabledAgents
        }()
        return AgentsConfigModel(
            enabled: (inner["enabled"] as? Bool) ?? defaults.enabled,
            showFloatingIsland: (inner["show_floating_island"] as? Bool) ?? defaults.showFloatingIsland,
            showOnCard: (inner["show_on_card"] as? Bool) ?? defaults.showOnCard,
            islandShowIdle: (inner["island_show_idle"] as? Bool) ?? defaults.islandShowIdle,
            monitorOrcaSessions: (inner["monitor_orca_sessions"] as? Bool) ?? defaults.monitorOrcaSessions,
            enabledAgents: enabledAgents,
            customAgents: customAgents
        )
    }

    static func parseUpdateReport(_ dict: [String: Any]?) -> AgentUpdateReportModel? {
        guard let dict = dict else { return nil }
        let results = (dict["results"] as? [[String: Any]] ?? []).compactMap { r -> AgentUpdateResultModel? in
            guard let agentId = r["agent_id"] as? String else { return nil }
            return AgentUpdateResultModel(
                agentId: agentId,
                status: (r["status"] as? String) ?? "unknown",
                installedVersion: r["installed_version"] as? String,
                latestVersion: r["latest_version"] as? String,
                updateCommand: r["update_command"] as? String,
                releaseUrl: r["release_url"] as? String,
                fromCache: (r["from_cache"] as? Bool) ?? false,
                httpStatus: r["http_status"] as? Int,
                errorReason: r["error_reason"] as? String,
                checkedAtSecs: FFIDashboardAdapter.finiteDouble(r["checked_at_secs"])
            )
        }
        return AgentUpdateReportModel(
            ok: (dict["ok"] as? Bool) ?? false,
            checkedAtSecs: FFIDashboardAdapter.finiteDouble(dict["checked_at_secs"]) ?? 0,
            httpRequestsSent: (dict["http_requests_sent"] as? Int) ?? 0,
            results: results
        )
    }

    static func parseOnboardResult(_ dict: [String: Any]?) -> AgentOnboardResultModel? {
        guard let dict = dict else { return nil }
        let hookReport = (dict["hook_report"] as? [String: Any]).map { hr in
            HookInstallReportModel(
                succeeded: (hr["succeeded"] as? Bool) ?? false,
                installedAgents: (hr["installed_agents"] as? [String]) ?? [],
                failedAgent: hr["failed_agent"] as? String,
                errorZh: hr["error_zh"] as? String,
                rolledBack: (hr["rolled_back"] as? Bool) ?? false,
                rollbackErrors: (hr["rollback_errors"] as? [String]) ?? []
            )
        }
        let uninstallReport = (dict["uninstall_hook_report"] as? [String: Any]).map { hr in
            HookInstallReportModel(
                succeeded: (hr["succeeded"] as? Bool) ?? false,
                installedAgents: (hr["installed_agents"] as? [String]) ?? [],
                failedAgent: hr["failed_agent"] as? String,
                errorZh: hr["error_zh"] as? String,
                rolledBack: (hr["rolled_back"] as? Bool) ?? false,
                rollbackErrors: (hr["rollback_errors"] as? [String]) ?? []
            )
        }
        let rev = (dict["revision"] as? NSNumber)?.uint64Value
        return AgentOnboardResultModel(
            ok: (dict["ok"] as? Bool) ?? false,
            enabledAgents: (dict["enabled_agents"] as? [String]) ?? [],
            hookReport: hookReport,
            uninstallHookReport: uninstallReport,
            detectedHookupClis: (dict["detected_hookup_clis"] as? [String]) ?? [],
            zcodeRunning: (dict["zcode_running"] as? Bool) ?? false,
            zcodeBlockMessage: dict["zcode_block_message"] as? String,
            revision: rev,
            errorZh: dict["error_zh"] as? String
        )
    }
}

extension FFIBridge.Runtime {
    func scanInstalledAgents(
        homeOverride: String? = nil,
        includeProcesses: Bool = true
    ) -> InstallScanSnapshotModel? {
        var payload: [String: Any] = ["include_processes": includeProcesses]
        if let homeOverride, !homeOverride.isEmpty {
            payload["home_override"] = homeOverride
        }
        let resp = dispatchJSON(["cmd": "scan_installed_agents", "payload": payload])
        return FFIAgentOps.parseScanSnapshot(resp)
    }

    func checkAgentUpdates(
        installedVersions: [String: String]? = nil,
        agentIds: [String]? = nil,
        forceRefresh: Bool = false
    ) -> AgentUpdateReportModel? {
        var payload: [String: Any] = ["force_refresh": forceRefresh]
        if let installedVersions {
            payload["installed_versions"] = installedVersions
        }
        if let agentIds, !agentIds.isEmpty {
            payload["agent_ids"] = agentIds
        }
        let resp = dispatchJSON(["cmd": "check_agent_updates", "payload": payload])
        return FFIAgentOps.parseUpdateReport(resp)
    }

    func applyAgentOnboard(
        enableAgentIds: [String],
        installHookAgentIds: [String],
        confirmedHookInstall: Bool,
        exePath: String? = nil,
        homeOverride: String? = nil
    ) -> AgentOnboardResultModel? {
        var payload: [String: Any] = [
            "enable_agent_ids": enableAgentIds,
            "install_hook_agent_ids": installHookAgentIds,
            "confirmed_hook_install": confirmedHookInstall
        ]
        if let exePath, !exePath.isEmpty {
            payload["exe_path"] = exePath
        }
        if let homeOverride, !homeOverride.isEmpty {
            payload["home_override"] = homeOverride
        }
        let resp = dispatchJSON(["cmd": "apply_agent_onboard", "payload": payload])
        return FFIAgentOps.parseOnboardResult(resp)
    }

    func uninstallAgentHooks(
        agentIds: [String],
        confirmed: Bool,
        exePath: String? = nil,
        homeOverride: String? = nil
    ) -> AgentOnboardResultModel? {
        var payload: [String: Any] = [
            "enable_agent_ids": [String](),
            "install_hook_agent_ids": [String](),
            "confirmed_hook_install": false,
            "uninstall_hook_agent_ids": agentIds,
            "confirmed_hook_uninstall": confirmed
        ]
        if let exePath, !exePath.isEmpty {
            payload["exe_path"] = exePath
        }
        if let homeOverride, !homeOverride.isEmpty {
            payload["home_override"] = homeOverride
        }
        let resp = dispatchJSON(["cmd": "apply_agent_onboard", "payload": payload])
        return FFIAgentOps.parseOnboardResult(resp)
    }

    static func makeCustomSlug(_ raw: String) -> String {
        let lower = raw.lowercased()
        var out = ""
        var prevDash = false
        for scalar in lower.unicodeScalars {
            if scalar.isASCII && CharacterSet.alphanumerics.contains(scalar) {
                out.unicodeScalars.append(scalar)
                prevDash = false
            } else if !prevDash && !out.isEmpty {
                out.append("-")
                prevDash = true
            }
        }
        let trimmed = out.trimmingCharacters(in: CharacterSet(charactersIn: "-"))
        return trimmed.isEmpty ? "agent" : String(trimmed.prefix(32))
    }

    static func reconcileCustomSpecs(
        keywords: String,
        existing: [CustomAgentConfigModel]
    ) -> [[String: Any]] {
        let separators = CharacterSet(charactersIn: ",，;\n")
        var usedIds = Set<String>()
        var specs: [[String: Any]] = []
        let tokens = keywords
            .components(separatedBy: separators)
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
        for token in tokens {
            let lower = token.lowercased()
            let matched = existing.first {
                $0.pattern.lowercased() == lower || $0.label.lowercased() == lower
            }
            if let prev = matched {
                var dict: [String: Any] = [:]
                if let rawData = prev.rawDictionaryData,
                   let parsed = try? JSONSerialization.jsonObject(with: rawData) as? [String: Any]
                {
                    dict = parsed
                }
                let isPositional = prev.agentId.hasPrefix("custom_")
                    && prev.agentId.dropFirst(7).allSatisfy(\.isNumber)
                    && prev.agentId.count > 7
                var keptId = isPositional ? "custom:\(makeCustomSlug(prev.pattern))" : prev.agentId
                if usedIds.contains(keptId) {
                    var n = 2
                    while usedIds.contains("\(keptId)-\(n)") { n += 1 }
                    keptId = "\(keptId)-\(n)"
                }
                usedIds.insert(keptId)
                dict["agent_id"] = keptId
                dict["label"] = prev.label
                dict["pattern"] = prev.pattern
                specs.append(dict)
            } else {
                var cand = "custom:\(makeCustomSlug(token))"
                if usedIds.contains(cand) {
                    var n = 2
                    while usedIds.contains("\(cand)-\(n)") { n += 1 }
                    cand = "\(cand)-\(n)"
                }
                usedIds.insert(cand)
                specs.append([
                    "agent_id": cand,
                    "label": token,
                    "pattern": lower
                ])
            }
        }
        return specs
    }

    @discardableResult
    func saveAppearancePrefs(
        palette: DashboardPaletteKind? = nil,
        density: DashboardDensityKind? = nil,
        showOfflineBadge: Bool? = nil,
        reduceMotionInApp: Bool? = nil
    ) -> Bool {
        var appearance: [String: Any] = [:]
        if let palette { appearance["color_palette"] = palette.rawValue }
        if let density { appearance["dashboard_density"] = density.rawValue }
        if let showOfflineBadge { appearance["show_offline_badge"] = showOfflineBadge }
        if let reduceMotionInApp { appearance["reduce_motion_in_app"] = reduceMotionInApp }
        guard !appearance.isEmpty else { return true }
        let resp = dispatchJSON([
            "cmd": "save_config",
            "payload": ["appearance": appearance]
        ])
        return (resp["ok"] as? Bool) == true
    }

    func saveProxyAutoStart(
        _ enabled: Bool,
        currentMetered: MeteredPrefsModel?
    ) -> [String: Any] {
        var root: [String: Any] = ["schema_version": 1]
        if let data = currentMetered?.rawDictionaryData,
           let parsed = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
        {
            root = parsed
            if root["schema_version"] == nil { root["schema_version"] = 1 }
        }
        var proxy = (root["proxy"] as? [String: Any]) ?? ["port": 18765, "inject_stream_usage": true]
        proxy["enabled"] = enabled
        root["proxy"] = proxy
        return dispatchJSON([
            "cmd": "save_config",
            "payload": ["metered": root]
        ])
    }

    func upsertPlanAccount(
        _ account: PlanAccountConfigModel,
        currentConfig: ConfigSettingsModel?
    ) -> [String: Any] {
        var settingsDict: [String: Any] = [:]
        if let data = currentConfig?.rawDictionaryData,
           let parsed = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
        {
            settingsDict = parsed
        }
        var accounts = (settingsDict["accounts"] as? [[String: Any]]) ?? []
        var entry: [String: Any] = [
            "account_id": account.accountId,
            "provider": account.provider,
            "region": account.region,
            "label": account.label,
            "enabled": account.enabled,
            "plan_scope": account.planScope
        ]
        if let ov = account.planTierOverride.flatMap(PlanTierClassifier.sanitizeOverride) {
            entry["plan_tier_override"] = ov
        }
        if let idx = accounts.firstIndex(where: { ($0["account_id"] as? String) == account.accountId }) {
            var merged = accounts[idx]
            for (k, v) in entry { merged[k] = v }
            if account.planTierOverride == nil || PlanTierClassifier.sanitizeOverride(account.planTierOverride ?? "") == nil {
                merged.removeValue(forKey: "plan_tier_override")
            }
            accounts[idx] = merged
        } else {
            accounts.append(entry)
        }
        settingsDict["accounts"] = accounts
        let configFile: [String: Any] = [
            "schema_version": 1,
            "settings": settingsDict
        ]
        return dispatchJSON([
            "cmd": "save_config",
            "payload": ["config": configFile]
        ])
    }

    func deletePlanAccount(accountId: String) -> [String: Any] {
        dispatchJSON([
            "cmd": "delete_plan_account",
            "payload": ["account_id": accountId]
        ])
    }

    func upsertMeteredAccount(_ account: MeteredAccountConfigModel) -> [String: Any] {
        var dict: [String: Any] = [
            "account_id": account.accountId,
            "provider": account.provider,
            "label": account.label,
            "enabled": account.enabled,
            "region": account.region,
            "base_url": account.baseUrl,
            "reuse_plan_credentials": account.reusePlanCredentials,
            "currency": account.currency,
            "proxy_inject_key": account.proxyInjectKey,
            "refresh_minutes": account.refreshMinutes,
            "allow_unauthenticated_passthrough": account.allowUnauthenticatedPassthrough
        ]
        if let d = account.dailyBudget, !d.isEmpty { dict["daily_budget"] = d }
        if let m = account.monthlyBudget, !m.isEmpty { dict["monthly_budget"] = m }
        if let b = account.balanceAlertThreshold, !b.isEmpty { dict["balance_alert_threshold"] = b }
        if let s = account.spike10mThreshold, !s.isEmpty { dict["spike_10m_threshold"] = s }
        return dispatchJSON([
            "cmd": "set_metered_account",
            "payload": ["account": dict]
        ])
    }

    func deleteMeteredAccount(accountId: String) -> [String: Any] {
        dispatchJSON([
            "cmd": "set_metered_account",
            "payload": ["account_id": accountId, "delete": true]
        ])
    }

    @discardableResult
    func saveWidgetConfig(
        visible: Bool? = nil,
        layout: DesktopCardLayoutKind? = nil,
        origin: CGPoint? = nil,
        size: CGSize? = nil,
        currentRawData: Data? = nil
    ) -> Bool {
        var root: [String: Any] = ["schema_version": 1]
        if let currentRawData,
           let parsed = try? JSONSerialization.jsonObject(with: currentRawData) as? [String: Any]
        {
            root = parsed
            if root["schema_version"] == nil {
                root["schema_version"] = 1
            }
        }
        var widgetDict = (root["widget"] as? [String: Any]) ?? [:]
        if let visible {
            widgetDict["visible"] = visible
        }
        if let layout {
            widgetDict["layout"] = layout.rawValue
        }
        if let origin, origin.x.isFinite, origin.y.isFinite {
            widgetDict["x"] = Int(origin.x.rounded())
            widgetDict["y"] = Int(origin.y.rounded())
        }
        if let size, size.width.isFinite, size.height.isFinite {
            widgetDict["mac_width"] = Int(size.width.rounded())
            widgetDict["mac_height"] = Int(size.height.rounded())
            widgetDict["width"] = max(320, Int(size.width.rounded()))
            widgetDict["height"] = max(124, Int(size.height.rounded()))
        }
        root["widget"] = widgetDict
        let resp = dispatchJSON([
            "cmd": "save_config",
            "payload": ["widget": root]
        ])
        return (resp["ok"] as? Bool) == true
    }

    @discardableResult
    func saveWidgetVisible(_ visible: Bool, currentRawData: Data? = nil) -> Bool {
        saveWidgetConfig(visible: visible, currentRawData: currentRawData)
    }

    /// Saves or clears `plan_tier_override` inside `config.settings.accounts[].extra`
    /// while preserving all sibling settings and accounts losslessly.
    func savePlanTierOverride(
        accountId: String,
        rawOverride: String,
        currentConfig: ConfigSettingsModel?,
        fallbackProvider: String = "volcengine",
        fallbackRegion: String = "cn-beijing"
    ) -> [String: Any] {
        var settingsDict: [String: Any] = [:]
        if let data = currentConfig?.rawDictionaryData,
           let parsed = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
        {
            settingsDict = parsed
        }
        var accounts = (settingsDict["accounts"] as? [[String: Any]]) ?? []
        let sanitized = PlanTierClassifier.sanitizeOverride(rawOverride)
        if let idx = accounts.firstIndex(where: { ($0["account_id"] as? String) == accountId }) {
            if let sanitized {
                accounts[idx]["plan_tier_override"] = sanitized
            } else {
                accounts[idx].removeValue(forKey: "plan_tier_override")
            }
        } else {
            var entry: [String: Any] = [
                "account_id": accountId,
                "provider": fallbackProvider,
                "region": fallbackRegion,
                "label": "",
                "enabled": true,
                "plan_scope": "all"
            ]
            if let sanitized {
                entry["plan_tier_override"] = sanitized
            }
            accounts.append(entry)
        }
        settingsDict["accounts"] = accounts
        let configFile: [String: Any] = [
            "schema_version": 1,
            "settings": settingsDict
        ]
        return dispatchJSON([
            "cmd": "save_config",
            "payload": ["config": configFile]
        ])
    }

    func saveAgentsMonitoringConfig(
        enabledAgents: [String],
        masterEnabled: Bool,
        showIsland: Bool,
        showOnCard: Bool,
        islandShowIdle: Bool,
        monitorOrca: Bool = true,
        customKeywords: String = "",
        existingCustomAgents: [CustomAgentConfigModel] = []
    ) -> [String: Any] {
        let customSpecs = FFIBridge.Runtime.reconcileCustomSpecs(
            keywords: customKeywords,
            existing: existingCustomAgents
        )
        return dispatchJSON([
            "cmd": "save_config",
            "payload": [
                "agents": [
                    "agents": [
                        "enabled": masterEnabled,
                        "show_floating_island": showIsland,
                        "show_on_card": showOnCard,
                        "island_show_idle": islandShowIdle,
                        "monitor_orca_sessions": monitorOrca,
                        "enabled_agents": Array(Set(enabledAgents)).sorted(),
                        "custom_agents": customSpecs
                    ]
                ]
            ]
        ])
    }
}
