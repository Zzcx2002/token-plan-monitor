import Foundation
import Testing
@testable import TokenPlanMonitorApp

@Suite struct M2Stage1Tests {
    private func enableMockEnvironment() {
        setenv("TPM_TEST_NO_ACTIVATE", "1", 1)
        setenv("TPM_MOCK_VAULT", "1", 1)
    }

    private func makeTempDir(_ tag: String) -> URL {
        let url = FileManager.default.temporaryDirectory
            .appendingPathComponent("tpm-m2-s1-\(tag)-\(UUID().uuidString)", isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    @MainActor
    @Test func zcodeBlockedCardPaletteAndSelectionParity() throws {
        let stdLight = ZCodeBlockedCardTokens.style(for: .standardLight)
        #expect(stdLight.text == RGBA(hex: "#4B5563"))
        #expect(stdLight.background == RGBA(hex: "#EDEEF2"))
        #expect(!stdLight.hasHighContrastBorder)
        #expect(stdLight.text.contrastRatio(against: stdLight.background) >= 4.5)

        let stdDark = ZCodeBlockedCardTokens.style(for: .standardDark)
        #expect(stdDark.text == RGBA(hex: "#9CA3AF"))
        #expect(stdDark.background == RGBA(hex: "#1B1D22"))
        #expect(!stdDark.hasHighContrastBorder)
        #expect(stdDark.text.contrastRatio(against: stdDark.background) >= 4.5)

        let hcLight = ZCodeBlockedCardTokens.style(for: .hcLight)
        #expect(hcLight.text == RGBA(hex: "#353840"))
        #expect(hcLight.background == RGBA(hex: "#EDEEF3"))
        #expect(hcLight.hasHighContrastBorder)
        #expect(hcLight.text.contrastRatio(against: hcLight.background) >= 7.0)

        let hcDark = ZCodeBlockedCardTokens.style(for: .hcDark)
        #expect(hcDark.text == RGBA(hex: "#CFD6E4"))
        #expect(hcDark.background == RGBA(hex: "#15161B"))
        #expect(hcDark.hasHighContrastBorder)
        #expect(hcDark.text.contrastRatio(against: hcDark.background) >= 7.0)

        #expect(ZCodeBlockedCardTokens.pillLabel == "运行中已阻断")

        let store = HookupStore(runtime: nil, previewMode: true, forceZCodeRunning: true)
        #expect(store.isBlocked("zcode"))
        #expect(!store.isSelected("zcode"))
        #expect(store.targets.filter { store.isSelected($0.id) }.map(\.id) == store.writableSelectedIds)
        store.toggleSelection("zcode")
        #expect(!store.isSelected("zcode"))
        #expect(store.writableSelectedCount == 8)

        let macosAppDir = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        let hookupSrc = try String(
            contentsOf: macosAppDir.appendingPathComponent("Sources/TokenPlanMonitorApp/HookupView.swift"),
            encoding: .utf8
        ) + "\n" + (try String(
            contentsOf: macosAppDir.appendingPathComponent("Sources/TokenPlanMonitorApp/HookupH2Support.swift"),
            encoding: .utf8
        ))
        #expect(!hookupSrc.contains(".opacity(0.35)"))
        #expect(hookupSrc.contains(".disabled(zcodeRunning)"))
        #expect(hookupSrc.contains("ZCodeBlockedCardTokens.pillLabel"))
    }

    @Test func overviewToolbarDedupSingleMixedAndAllOffline() throws {
        func makeAccount(_ id: String, stale: Bool) -> AccountSnapshot {
            AccountSnapshot(
                id: id, name: id, brandId: "volcengine", provider: "volcengine",
                windows: [], isStale: stale
            )
        }
        func makeSnap(_ accounts: [AccountSnapshot], offline: Bool) -> DashboardSnapshot {
            DashboardSnapshot(
                planName: "Plan", provider: "volcengine", offline: offline,
                updatedAt: "2026-12-30 09:30", quotaUsed: 1, quotaTotal: 5,
                tokens: .zero, history: [], agents: [], models: [], accounts: accounts
            )
        }

        let singleStale = makeSnap([makeAccount("a1", stale: true)], offline: true)
        #expect(singleStale.showsPlanCardCachePill)
        #expect(!singleStale.allAccountsOfflineAggregate)
        #expect(!singleStale.showsToolbarOfflineSummary)

        let mixed = makeSnap([makeAccount("a1", stale: true), makeAccount("a2", stale: false)], offline: false)
        #expect(mixed.showsPlanCardCachePill)
        #expect(!mixed.allAccountsOfflineAggregate)
        #expect(!mixed.showsToolbarOfflineSummary)

        let allOffline = makeSnap([makeAccount("a1", stale: true), makeAccount("a2", stale: true)], offline: true)
        #expect(allOffline.showsPlanCardCachePill)
        #expect(allOffline.allAccountsOfflineAggregate)
        #expect(allOffline.showsToolbarOfflineSummary)

        let macosAppDir = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        let mainSrc = try String(
            contentsOf: macosAppDir.appendingPathComponent("Sources/TokenPlanMonitorApp/MainWindowView.swift"),
            encoding: .utf8
        )
        let toolbarRange = mainSrc.range(of: "struct ToolbarStripView")
        let toolbarSrc = toolbarRange.map { String(mainSrc[$0.lowerBound...]) } ?? mainSrc
        #expect(toolbarSrc.contains("snapshot.showsToolbarOfflineSummary"))
        #expect(!toolbarSrc.contains("snapshot.updatedLineLabel"))

        let overviewSrc = try String(
            contentsOf: macosAppDir.appendingPathComponent("Sources/TokenPlanMonitorApp/OverviewView.swift"),
            encoding: .utf8
        )
        #expect(overviewSrc.contains("snapshot.showsPlanCardCachePill"))
        #expect(overviewSrc.contains("Text(snapshot.updatedLineLabel)"))
    }

    @Test func glassSurfaceHelperRTFillsAndSingleBorder() throws {
        #expect(GlassSurfaceHelper.reduceTransparencyFill(for: .standardLight) == RGBA(hex: "#ECEEF2"))
        #expect(GlassSurfaceHelper.reduceTransparencyFill(for: .standardDark) == RGBA(hex: "#18191D"))
        #expect(GlassSurfaceHelper.reduceTransparencyFill(for: .hcLight) == RGBA(hex: "#EAEAF0"))
        #expect(GlassSurfaceHelper.reduceTransparencyFill(for: .hcDark) == RGBA(hex: "#121316"))
        #expect(GlassSurfaceHelper.reduceTransparencyBorder(for: .standardLight) == nil)
        #expect(GlassSurfaceHelper.reduceTransparencyBorder(for: .standardDark) == nil)
        #expect(GlassSurfaceHelper.reduceTransparencyBorder(for: .hcLight) == RGBA(hex: "#5E626E"))
        #expect(GlassSurfaceHelper.reduceTransparencyBorder(for: .hcDark) == RGBA(hex: "#8E94A4"))

        let macosAppDir = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        let glassSrc = try String(
            contentsOf: macosAppDir.appendingPathComponent("Sources/TokenPlanMonitorApp/GlassSurfaceHelper.swift"),
            encoding: .utf8
        )
        #expect(glassSrc.contains("#else"))
        #expect(glassSrc.contains("drawBorder: false"))
        #expect(glassSrc.contains("func tpmGlassEffect(cornerRadius: CGFloat)"))
        #expect(glassSrc.contains("func tpmScrollEdgeSoft()"))
    }

    @Test func m2FullSnapshotDTODecodesAllNewFields() throws {
        let payload: [String: Any] = [
            "abi_version": 2,
            "updated_label": "2026-12-30 09:30",
            "accounts": [[
                "id": "volc-1",
                "name": "Volc Agent",
                "brand_id": "volcengine",
                "plan_name": "Agent Plan Pro",
                "plan_tier": "Pro",
                "plan_tier_source": "api",
                "windows": [[
                    "label": "5h",
                    "used_percent": 30.0,
                    "tone": "ok",
                    "risk": "ok",
                    "threshold_percent": 10.0,
                    "reset_label": "01:00",
                    "quota": 200.0,
                    "used": 60.0,
                    "burn_rate_pct_per_hour": 8.5,
                    "eta_seconds": 7200,
                    "time_progress": 0.45
                ]]
            ]],
            "agents": [[
                "title": "Codex Main",
                "workspace": "phase-m2",
                "brand_id": "codex",
                "phase": "running",
                "source": "orca",
                "remote_host": "MacBook-Air"
            ]],
            "m3": [
                "token_stats": [
                    "models": [],
                    "buckets": [[
                        "label": "12-30",
                        "dims": ["input": 10, "output": 5, "cache_read": 20],
                        "by_model": [["claude-opus", 35]]
                    ]]
                ],
                "history": [
                    "currency_symbol": "¥",
                    "cycles": [],
                    "reset_marks_x": [0.5],
                    "threshold_pct": 10.0,
                    "metered_points": [],
                    "metered_points_by_account": [
                        "m1": [[
                            "bucket": "2026-12-30",
                            "is_official": true,
                            "cost": "1.25",
                            "tokens": 100,
                            "cache_rate_pct": 50.0,
                            "dims": ["input": 40, "output": 10, "cache_read": 50]
                        ]]
                    ],
                    "metered_account_options": [["m1", "DeepSeek"]],
                    "unit_label": "万 Token"
                ],
                "dashboard": [
                    "ui_prefs": ["density": "classic", "palette": "indigo"],
                    "hero": [
                        "effective_daily_budget": "25.00",
                        "today_cost": "4.25",
                        "today_cache_saved": "1.10",
                        "daily_budget_pct": 17.0,
                        "lowest_remaining_pct": 62.5,
                        "lowest_account_name": "Volc Agent",
                        "lowest_window_label": "5h",
                        "lowest_tone": "ok",
                        "nearest_reset_label": "01:00",
                        "active_agent_count": 2,
                        "active_subagent_count": 1,
                        "total_agent_count": 3
                    ],
                    "windows": [[
                        "dims": ["input": 10, "output": 5, "cache_read": 20, "total": 35],
                        "total_tokens": 35,
                        "requests": 2,
                        "cost": "0.50",
                        "cache_saved_cost": "0.20",
                        "cache_hit_rate_pct": 66.7,
                        "active_models": 1,
                        "active_sources": 1,
                        "tokens_delta_pct": 12.5,
                        "daily_avg_cost": "0.50",
                        "spark_tokens": [0.2, 1.0],
                        "spark_cost": [0.3, 1.0],
                        "spark_cache_hit": [0.5, 0.8],
                        "spark_activity": [0.4, 1.0]
                    ]],
                    "today_hourly": [[
                        "dims": ["input": 10, "output": 5, "cache_read": 20, "total": 35],
                        "cost": "0.50",
                        "cache_saved": "0.20",
                        "requests": 2
                    ]],
                    "earliest_day": "2026-10-01",
                    "heatmap": [[
                        "date": "2026-12-30",
                        "total_tokens": 35,
                        "cost_f64": 0.5,
                        "requests": 2,
                        "tier": "Level3"
                    ]],
                    "model_dict": [["model_key": "claude-opus", "display_name": "Claude Opus", "brand_id": "claude"]],
                    "source_dict": [["source_id": "claude_code", "label": "Claude Code"]],
                    "daily_cells": [[
                        "day_offset": 0, "source_idx": 0, "model_idx": 0, "requests": 2,
                        "dims": ["input": 10, "output": 5, "cache_read": 20, "total": 35],
                        "cost_f64": 0.5, "cache_saved_f64": 0.2
                    ]],
                    "hourly_cells": [[
                        "hour": 9, "source_idx": 0, "model_idx": 0, "requests": 2,
                        "dims": ["input": 10, "output": 5, "cache_read": 20, "total": 35],
                        "cost_f64": 0.5, "cache_saved_f64": 0.2
                    ]]
                ]
            ],
            "config_settings": [
                "provider": "volcengine",
                "region": "cn-beijing",
                "refresh_minutes": 30,
                "overview_mode": "single",
                "alert": ["enabled": true, "threshold_percent": 15, "notify_on_reset": true],
                "accounts": []
            ],
            "metered_prefs": [
                "schema_version": 1,
                "accounts": [],
                "proxy": ["enabled": false, "port": 18888, "inject_stream_usage": true],
                "log_reader": ["enabled": true],
                "fx": ["enabled": true, "target_currency": "CNY", "rates": ["USD": "7.2"]],
                "alert_enabled": false,
                "proxy_respect_env_proxy": true
            ]
        ]
        let data = try JSONSerialization.data(withJSONObject: payload)
        let json = try #require(String(data: data, encoding: .utf8))
        let snap = try #require(FFIModelAdapter.snapshot(fromJSON: json))

        let acc = try #require(snap.accounts.first)
        #expect(acc.planName == "Agent Plan Pro")
        #expect(acc.planTier == "Pro")
        #expect(acc.planTierSource == "api")
        let win = try #require(acc.windows.first)
        #expect(win.quota == 200.0)
        #expect(win.used == 60.0)
        #expect(win.burnRatePctPerHour == 8.5)
        #expect(win.etaSeconds == 7200)
        #expect(win.timeProgress == 0.45)

        let ag = try #require(snap.agents.first)
        #expect(ag.title == "Codex Main")
        #expect(ag.workspace == "phase-m2")
        #expect(ag.remoteHost == "MacBook-Air")

        #expect(snap.history.first?.byModel == [SparklineModelSlice(modelKey: "claude-opus", tokens: 35)])
        #expect(snap.historyDetail?.unitLabel == "万 Token")
        #expect(snap.historyDetail?.meteredPointsByAccount["m1"]?.first?.cost == "1.25")
        #expect(snap.dashboard?.uiPrefs.density == .classic)
        #expect(snap.dashboard?.uiPrefs.palette == .indigo)
        #expect(snap.dashboard?.hero.effectiveDailyBudget == "25.00")
        #expect(snap.dashboard?.windows.first?.tokensDeltaPct == 12.5)
        #expect(snap.dashboard?.heatmap.first?.tier == .level3)
        #expect(snap.configSettings?.refreshMinutes == 30)
        #expect(snap.configSettings?.overviewMode == "single")
        #expect(snap.meteredPrefs?.proxy.port == 18888)
        #expect(snap.meteredPrefs?.fx.rates["USD"] == "7.2")
    }

    @Test func ffiAgentOpsDispatchWrappersRoundTripCleanly() throws {
        enableMockEnvironment()
        let root = makeTempDir("ops")
        let dataDir = root.appendingPathComponent("data", isDirectory: true)
        let home = root.appendingPathComponent("home", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: root) }
        try FileManager.default.createDirectory(at: dataDir, withIntermediateDirectories: true)
        try FileManager.default.createDirectory(
            at: home.appendingPathComponent(".claude", isDirectory: true),
            withIntermediateDirectories: true
        )
        try Data("{\"theme\":\"light\"}\n".utf8).write(to: home.appendingPathComponent(".claude/settings.json"))

        guard let runtime = FFIBridge.Runtime(dataDir: dataDir.path) else {
            Issue.record("runtime allocation failed")
            return
        }
        let scan = try #require(runtime.scanInstalledAgents(homeOverride: home.path, includeProcesses: false))
        #expect(scan.ok)
        #expect(scan.spawnCount == 0)
        #expect(scan.detectedHookupClis.contains("claude"))

        let unconf = try #require(
            runtime.applyAgentOnboard(
                enableAgentIds: ["claude_code"],
                installHookAgentIds: ["claude_code"],
                confirmedHookInstall: false,
                homeOverride: home.path
            )
        )
        #expect(!unconf.ok)

        let upd = try #require(
            runtime.checkAgentUpdates(
                installedVersions: [:],
                agentIds: ["zcode"],
                forceRefresh: false
            )
        )
        #expect(upd.ok)
        #expect(upd.httpRequestsSent == 0)

        let probe = runtime.withReleasedRuntime { FFIBridge.activeAllocationsProbe() }
        #expect(probe <= 0 || probe == 0)
    }
}
