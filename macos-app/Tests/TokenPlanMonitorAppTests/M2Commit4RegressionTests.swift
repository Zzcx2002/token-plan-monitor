import Combine
import Foundation
import SwiftUI
import Testing
@testable import TokenPlanMonitorApp

@Suite struct M2Commit4RegressionTests {
    private var macosAppDir: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
    }

    private func makeTempDir(_ tag: String) -> URL {
        let url = FileManager.default.temporaryDirectory
            .appendingPathComponent("tpm-m2-c4-\(tag)-\(UUID().uuidString)", isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func sourceText(_ relativePath: String) throws -> String {
        try String(contentsOf: macosAppDir.appendingPathComponent(relativePath), encoding: .utf8)
    }

    @MainActor
    @Test func qaHigh1AppNavigationStateReactivityAndHookupSync() {
        let nav = AppNavigationState(selectedPage: .overview, selectedPalette: .blue, selectedDensity: .bento)
        var publishCount = 0
        let cancellable = nav.objectWillChange.sink { _ in publishCount += 1 }
        defer { cancellable.cancel() }

        let snapshot = PreviewM2Fixtures.overviewBentoSnapshot(palette: .blue)
        let controller = MainWindowController(
            snapshot: snapshot,
            abiVersion: FFIBridge.expectedABIVersion,
            runtime: nil,
            navState: nav,
            onOpenSettings: {}
        )
        #expect(controller.navState === nav)

        nav.switchToHookup(preselecting: ["claude", "codex"])
        #expect(nav.selectedPage == .hookup)
        #expect(nav.preselectedHookupClis == ["claude", "codex"])
        #expect(nav.preselectionRevision == 1)
        #expect(publishCount >= 3)

        let beforePrefs = publishCount
        nav.selectedPalette = .indigo
        nav.selectedDensity = .classic
        #expect(publishCount >= beforePrefs + 2)

        let hookupStore = HookupStore(runtime: nil, previewMode: false)
        hookupStore.applyPreselection(nav.preselectedHookupClis)
        #expect(hookupStore.selectedIds == Set(["claude", "codex"]))

        nav.switchToHookup(preselecting: ["hermes"])
        #expect(nav.preselectionRevision == 2)
        hookupStore.applyPreselection(nav.preselectedHookupClis)
        #expect(hookupStore.selectedIds == Set(["hermes"]))
    }

    @MainActor
    @Test func qaHigh2AndUiP16WaitingOnlyNoTimerAndCompact1500ms() {
        let waitingParent = AgentModel(id: "w-p", title: "OpenCode", brandId: "opencode", role: "执行", phase: .waiting)
        let waitingChild = AgentModel(id: "w-c", title: "Codex", brandId: "codex", role: "验证", phase: .waiting, isSubagent: true)
        let waitingGroup = PreviewM2Fixtures.makeGroup(parent: waitingParent, children: [waitingChild], id: "g-wait")
        #expect(PhaseAnimatedIndicatorView.pulsingAgentCount(in: [waitingGroup]) == 0)
        #expect(!PhaseAnimatedIndicatorView.shouldMountTimeline(phase: .waiting, reduceMotion: false))

        let runningParent = AgentModel(id: "r-p", title: "Claude Code", brandId: "claude_code", role: "主代理", phase: .running)
        let runningGroup = PreviewM2Fixtures.makeGroup(parent: runningParent, children: [], id: "g-run")
        #expect(PhaseAnimatedIndicatorView.pulsingAgentCount(in: [runningGroup]) == 1)
        #expect(PhaseAnimatedIndicatorView.shouldMountTimeline(phase: .running, reduceMotion: false))
        #expect(!PhaseAnimatedIndicatorView.shouldMountTimeline(phase: .running, reduceMotion: true))

        let compactOverviewKind = AgentGroupRowsView.resolvedIconKind(phase: .waitingApproval, nested: true, mode: .overview)
        let compactIslandKind = AgentGroupRowsView.resolvedIconKind(phase: .waitingApproval, nested: false, mode: .island)
        let fullOverviewKind = AgentGroupRowsView.resolvedIconKind(phase: .waitingApproval, nested: false, mode: .overview)
        #expect(compactOverviewKind == .waitingCompact)
        #expect(compactIslandKind == .waitingCompact)
        #expect(fullOverviewKind == .waitingApprovalSonar)
        #expect(PhaseIconSpec.wcPeriodMs == 1500.0)
        #expect(abs(PhaseIconSpec.normalizedPhase(0.75, kind: .waitingCompact) - 0.5) < 0.0001)
    }

    @MainActor
    @Test func qaMed1HonestHookButtonConfigRoundTripAndErrorSanitize() throws {
        #expect(SettingsAgentsInstalledView.claudeHookSecondaryLabel == "移除 Hook")
        #expect(SettingsAgentsInstalledView.antigravityHookSecondaryLabel == "重新检测")

        let source = try sourceText("Sources/TokenPlanMonitorApp/SettingsAgentsInstalledView.swift")
        #expect(source.contains("pendingUninstallSpec"))
        #expect(source.contains("applyConfirmedUninstallClaudeHook"))

        // Error sanitization in update badge tooltip.
        let storeSanitize = SettingsAgentsStore(runtime: nil)
        storeSanitize.updateReport = AgentUpdateReportModel(
            ok: true, checkedAtSecs: 1000, httpRequestsSent: 0,
            results: [
                AgentUpdateResultModel(agentId: "claude_code", status: "check_failed", installedVersion: "2.1.0", latestVersion: nil, updateCommand: nil, releaseUrl: nil, fromCache: false, httpStatus: 503, errorReason: "HttpError: 503 Service Unavailable", checkedAtSecs: 1000),
                AgentUpdateResultModel(agentId: "codex", status: "offline", installedVersion: "0.42.0", latestVersion: nil, updateCommand: nil, releaseUrl: nil, fromCache: false, httpStatus: nil, errorReason: "os error 61: Connection refused", checkedAtSecs: 1000),
                AgentUpdateResultModel(agentId: "hermes", status: "check_failed", installedVersion: "1.3.0", latestVersion: nil, updateCommand: nil, releaseUrl: nil, fromCache: false, httpStatus: 504, errorReason: "远端超时", checkedAtSecs: 1000)
            ]
        )
        let httpTip = storeSanitize.resolveStatusBadge(for: "claude_code")?.tooltip ?? ""
        #expect(!httpTip.contains("HttpError"))
        #expect(httpTip.contains("远端返回异常响应"))
        let osTip = storeSanitize.resolveStatusBadge(for: "codex")?.tooltip ?? ""
        #expect(!osTip.contains("os error"))
        #expect(!osTip.contains("Connection refused"))
        #expect(osTip.contains("网络不可达或超时"))
        #expect(storeSanitize.resolveStatusBadge(for: "hermes")?.tooltip == "原因：远端超时")

        // Real FFI round-trip for monitorOrca & customKeywords.
        setenv("TPM_TEST_NO_ACTIVATE", "1", 1)
        setenv("TPM_MOCK_VAULT", "1", 1)
        let dir = makeTempDir("agents-cfg-rt")
        defer { try? FileManager.default.removeItem(at: dir) }
        let runtime = try #require(FFIBridge.Runtime(dataDir: dir.path))
        defer { runtime.freeHandle() }

        let store = SettingsAgentsStore(runtime: runtime)
        store.enabledAgents = Set(["claude_code", "codex"])
        store.masterEnabled = true
        store.showIsland = false
        store.showOnCard = true
        store.islandShowIdle = false
        store.monitorOrca = false
        store.customKeywords = "aider, mybot"
        store.saveMonitoringSettings()
        #expect(!store.statusFeedbackIsError)

        let reloaded = try #require(FFIModelAdapter.snapshot(fromJSON: try runtime.snapshotJSON()))
        let cfg = try #require(reloaded.agentsConfig)
        #expect(cfg.monitorOrcaSessions == false)
        #expect(cfg.showFloatingIsland == false)
        #expect(cfg.showOnCard == true)
        #expect(cfg.islandShowIdle == false)
        #expect(cfg.customKeywordsCSV == "aider, mybot")

        let hydrated = SettingsAgentsStore(runtime: nil, initialConfig: cfg)
        #expect(hydrated.monitorOrca == false)
        #expect(hydrated.customKeywords == "aider, mybot")
        #expect(hydrated.enabledAgents == Set(["claude_code", "codex"]))
    }

    @Test func qaMed2AndUiP15IslandCollapsedOrphanEmptyLabelAndD24() {
        let orphanChild = AgentModel(
            id: "orph-1", title: "Cline · lint", brandId: "cline",
            role: "子代理", roleBadge: "子代理", phase: .running, isSubagent: true, isOrphan: true
        )
        let orphanGroup = PreviewM2Fixtures.makeGroup(parent: nil, children: [orphanChild], id: "g-orph", orphan: true)
        let orphanSnap = DashboardSnapshot(
            planName: "Agent Plan", provider: "volcengine", offline: false, updatedAt: "",
            quotaUsed: 0, quotaTotal: 100, tokens: .zero, history: [], agents: [orphanChild],
            models: [], agentGroups: [orphanGroup]
        )
        let orphanState = IslandFloatingCapsuleView.resolve(snapshot: orphanSnap)
        #expect(orphanState.lead?.id == "orph-1")
        #expect(orphanState.titleText == "lint")
        #expect(orphanState.statusLabel == "运行中")

        let bareParent = AgentModel(id: "bare-1", title: "Claude Code", brandId: "claude_code", role: "主代理", phase: .waitingApproval)
        let bareSnap = DashboardSnapshot(
            planName: "Agent Plan", provider: "volcengine", offline: false, updatedAt: "",
            quotaUsed: 0, quotaTotal: 100, tokens: .zero, history: [], agents: [bareParent],
            models: [], agentGroups: [PreviewM2Fixtures.makeGroup(parent: bareParent, children: [], id: "g-bare")]
        )
        let bareState = IslandFloatingCapsuleView.resolve(snapshot: bareSnap)
        #expect(bareState.titleText == nil)
        #expect(bareState.titleText != "Token Plan Monitor")
        #expect(bareState.statusLabel == "待审批")

        let waitingOnly = AgentModel(id: "wt-1", title: "Codex · queue", brandId: "codex", role: "验证", phase: .waiting)
        let waitSnap = DashboardSnapshot(
            planName: "Agent Plan", provider: "volcengine", offline: false, updatedAt: "",
            quotaUsed: 0, quotaTotal: 100, tokens: .zero, history: [], agents: [waitingOnly],
            models: [], agentGroups: [PreviewM2Fixtures.makeGroup(parent: waitingOnly, children: [], id: "g-wt")]
        )
        let waitState = IslandFloatingCapsuleView.resolve(snapshot: waitSnap)
        #expect(waitState.statusLabel == "等待中")
        #expect(waitState.statusLabel != "空闲")

        let idleSnap = DashboardSnapshot(
            planName: "Agent Plan", provider: "volcengine", offline: false, updatedAt: "",
            quotaUsed: 0, quotaTotal: 100, tokens: .zero, history: [], agents: [],
            models: [], agentGroups: []
        )
        let idleState = IslandFloatingCapsuleView.resolve(snapshot: idleSnap)
        #expect(idleState.titleText == "Token Plan Monitor")
        #expect(idleState.statusLabel == "空闲")

        let fixtureCol = IslandFloatingCapsuleView.resolve(snapshot: PreviewM2Fixtures.islandCollapsedSnapshot())
        #expect(fixtureCol.statusLabel == "运行中")
    }

    @Test func uiP11ExpandedIslandOuterWidthStrictly384() {
        #expect(IslandGridMetrics.expandedRowWidth == 364)
        #expect(IslandGridMetrics.expandedOuterWidth() == 384)
        let layout = AgentRowGrid.islandLayout(
            rowWidth: IslandGridMetrics.expandedRowWidth,
            nested: false,
            isBotDirect: true,
            badgeWidth: 48
        )
        #expect(layout.showBotBadge)
        #expect(layout.elapsedRect.maxX <= IslandGridMetrics.expandedRowWidth - IslandGridMetrics.rowPadding)
    }

    @Test func uiP12QaMed3QaLow1HcWaitingApprovalContrastAndBorders() throws {
        let hcLightPill = ResolvedTheme.fixed(.hcLight).waitingApprovalPill
        #expect(hcLightPill.hasBorder)
        #expect(hcLightPill.foreground == RGBA(hex: "#783500"))
        #expect(hcLightPill.effectiveBackground == RGBA(hex: "#FEF1DC"))
        #expect(abs(hcLightPill.foreground.contrastRatio(against: hcLightPill.effectiveBackground) - 8.16) < 0.05)

        let hcDarkPill = ResolvedTheme.fixed(.hcDark).waitingApprovalPill
        #expect(hcDarkPill.hasBorder)
        #expect(hcDarkPill.foreground == RGBA(hex: "#FFE08A"))
        #expect(hcDarkPill.effectiveBackground == RGBA(hex: "#3A2910"))
        #expect(abs(hcDarkPill.foreground.contrastRatio(against: hcDarkPill.effectiveBackground) - 10.82) < 0.05)

        let componentsSrc = try sourceText("Sources/TokenPlanMonitorApp/Components.swift")
        #expect(componentsSrc.contains("tokens.hasBorder ? (borderColor ?? tokens.foreground).color : Color.clear"))
        let hookupSrc = try sourceText("Sources/TokenPlanMonitorApp/HookupView.swift")
            + "\n" + (try sourceText("Sources/TokenPlanMonitorApp/HookupH2Support.swift"))
        #expect(hookupSrc.contains("zcodePill.hasBorder ? zcodePill.foreground.color : Color.clear"))

        let hcSnap = PreviewM2Fixtures.overviewBentoSnapshot(palette: .hc)
        let phases = Set(hcSnap.agents.map(\.phase))
        #expect(phases.contains(.waitingApproval))
        #expect(phases.contains(.waiting))
    }

    @Test func uiP14DesktopCardBrandIconBranchAndExpandedTitle() {
        let cline = AgentModel(id: "c", title: "Cline · refactor", brandId: "cline", role: "执行", phase: .running)
        let copilot = AgentModel(id: "gh", title: "GitHub Copilot CLI · audit", brandId: "github_copilot", role: "审查", phase: .waitingApproval)
        let roo = AgentModel(id: "r", title: "Roo Code · build", brandId: "roo_code", role: "验证", phase: .waiting)
        let custom = AgentModel(id: "x", title: "MyBot · nightly", brandId: "custom:mybot", role: "执行", phase: .waiting)
        #expect(DesktopCardView.usesBrandPNG(for: cline))
        #expect(DesktopCardView.usesBrandPNG(for: copilot))
        #expect(DesktopCardView.usesBrandPNG(for: roo))
        #expect(!DesktopCardView.usesBrandPNG(for: custom))
        #expect(DesktopCardView.chipDisplayTitle(for: cline) == "refactor")
        #expect(DesktopCardView.chipDisplayTitle(for: copilot) == "audit")
        #expect(DesktopCardView.chipDisplayTitle(for: roo) == "build")
    }

    @Test func uiP22LightLuminancePolarityAndP24ResultBannerContrast() {
        for kind in DashboardPaletteKind.allCases {
            let p = SchemeAPalette.preset(kind, isDark: false)
            let lWell = p.wellInset.relativeLuminance()
            let lPage = p.surface.relativeLuminance()
            let lCard = p.card.relativeLuminance()
            #expect(lWell < lPage, "\(kind) well < surface")
            #expect(lPage < lCard, "\(kind) surface < card")
        }

        for mode in TPMThemeMode.allCases {
            let well = DesignTokens.tokens(for: mode).well
            let fg = HookupPage.resultBannerForeground(tone: "ok", mode: mode)
            #expect(fg.contrastRatio(against: well) >= 7.0, "\(mode) banner ok contrast")
        }
    }

    @Test func qaMed4TokensColumnBudgetAndQaMed5LazyBrandCache() {
        let fixed9 = BentoTokensSection.fixedTrailingWidth(colCount: 9)
        let fixed6 = BentoTokensSection.fixedTrailingWidth(colCount: 6)
        // Wide 1280pt minus 184pt sidebar minus 40pt outer padding minus 28pt card padding = 1028pt.
        #expect(1028 - fixed9 >= 200)
        // Narrow 700pt minus 56pt sidebar minus 40pt outer padding minus 28pt card padding = 576pt.
        #expect(576 - fixed6 >= 150)

        let localCache = NSCache<NSString, NSImage>()
        #expect(!BrandAssetRegistry.isCached(fileName: "orca.png", in: localCache))
        #expect(!BrandAssetRegistry.isCached(fileName: "claude.png", in: localCache))
        #expect(BrandAssetRegistry.image(named: "orca.png", in: localCache) != nil)
        #expect(BrandAssetRegistry.isCached(fileName: "orca.png", in: localCache))
        #expect(!BrandAssetRegistry.isCached(fileName: "claude.png", in: localCache))
    }
}
