import Foundation
import Testing
@testable import TokenPlanMonitorApp

@Suite struct M2Stage3PreviewTests {
    @Test func previewManifestLists24UniqueM2FilesAndPreserves10M1Files() {
        #expect(PreviewExporter.expectedFileNames.count == 10)
        #expect(PreviewExporterM2.expectedFileNames.count == 24)
        #expect(Set(PreviewExporterM2.expectedFileNames).count == 24)
        #expect(PreviewExporterM2.commit5ChangedFileNames.count == 9)
        #expect(Set(PreviewExporterM2.commit5ChangedFileNames).count == 9)
        #expect(PreviewExporterM2.expectedFileNames.contains("m2_overview_ultrawide_1440_dark.png"))
        #expect(PreviewExporterM2.expectedFileNames.contains("m2_tokens_narrow_700_dark.png"))
        #expect(PreviewExporterM2.expectedFileNames.contains("m2_overview_remote_and_d62_dark.png"))
        #expect(PreviewExporterM2.expectedFileNames.contains("m2_island_collapsed_r12_dark.png"))
        #expect(PreviewExporterM2.expectedFileNames.contains("m2_island_expanded_r12_dark.png"))
        #expect(PreviewExporterM2.expectedFileNames.contains("m2_island_notch_dormant_dark.png"))
        #expect(PreviewExporterM2.expectedFileNames.contains("m2_island_notch_compact_r12_dark.png"))
        #expect(PreviewExporterM2.expectedFileNames.contains("m2_island_notch_expanded_empty_dark.png"))
        #expect(PreviewExporterM2.expectedFileNames.contains("m2_desktop_card_r12_dark.png"))
        #expect(PreviewExporterM2.expectedFileNames.contains("m2_settings_agents_hc_dark.png"))
        #expect(PreviewExporterM2.expectedFileNames.contains("m2_hookup_zcode_blocked_dark.png"))
    }

    @Test func ultrawideAndHeatmapFixturesMatchStage3Contracts() {
        let uw = PreviewM2Fixtures.overviewUltrawideSnapshot()
        #expect(uw.accounts.count == 4)
        #expect(PlanTierClassifier.visibleTier(for: uw.accounts[0]) == "Lite")
        #expect(PlanTierClassifier.visibleTier(for: uw.accounts[1]) == "Pro")
        #expect(PlanTierClassifier.visibleTier(for: uw.accounts[2]) == "Max")
        #expect(PlanTierClassifier.visibleTier(for: uw.accounts[3]) == nil)
        #expect(!uw.showsToolbarOfflineSummary)
        #expect(uw.accounts[1].isStale)

        let dash = PreviewM2Fixtures.bentoDashboard(palette: .blue)
        #expect(dash.heatmap.count == 84)
        #expect(dash.heatmap.contains { $0.tier == .beforeCollection })
        let stats = BentoHeatmapStats.compute(from: dash.heatmap)
        #expect(stats.activeDays > 0)
        #expect(stats.longestStreak > 0)
        #expect(stats.peakTokens > 0)
        #expect(stats.avgDailyTokens > 0)
    }

    @MainActor
    @Test func remoteD62IslandSettingsAndHookupFixturesMatchContracts() {
        let d62 = PreviewM2Fixtures.remoteAndD62Snapshot()
        let phases = Set(d62.agents.map(\.phase))
        #expect(phases.contains(.running))
        #expect(phases.contains(.waitingApproval))
        #expect(phases.contains(.waiting))
        #expect(phases.contains(.completed))
        #expect(phases.contains(.error))
        #expect(BrandAssetRegistry.canonicalID("dsh") == "deepseek")
        #expect(RemotePillMetrics.tooltipLine(host: PreviewM2Fixtures.remoteHostSample) == "远程主机：gpu-box-01")

        let col = PreviewM2Fixtures.islandCollapsedSnapshot()
        if let lead = col.agents.first {
            #expect(IslandTitleFormatter.displayTitle(for: lead, surface: .collapsed) == "fix-auth")
        } else {
            Issue.record("missing collapsed island lead agent")
        }

        let exp = PreviewM2Fixtures.islandExpandedSnapshot()
        if let bare = exp.agents.first {
            #expect(IslandTitleFormatter.displayTitle(for: bare, surface: .expanded) == "主会话")
        } else {
            Issue.record("missing expanded island bare agent")
        }

        let settingsSnap = PreviewM2Fixtures.settingsAgentsSnapshot(palette: .blue)
        let store = SettingsAgentsStore(
            runtime: nil,
            initialScan: settingsSnap.installedAgentsScan,
            initialUpdates: settingsSnap.agentUpdates
        )
        #expect(store.resolveStatusBadge(for: "claude_code")?.label == "有更新 v2.2.0")
        #expect(store.resolveStatusBadge(for: "hermes")?.label == "检查失败")
        #expect(store.resolveStatusBadge(for: "cursor")?.label == "仅本地")
        #expect(store.step2FooterLabel() == "一键带入 9-CLI 接入 (4)")

        let hookup = HookupStore(runtime: nil, previewMode: true, forceZCodeRunning: true)
        hookup.selectedIds = Set(PreviewM2Fixtures.hookupDetectedClis)
        #expect(hookup.zcodeRunning)
        #expect(hookup.isBlocked("zcode"))
        #expect(!hookup.isSelected("zcode"))
        #expect(hookup.writableSelectedCount == 5)
    }
}
