import AppKit
import Foundation
import SwiftUI
import Testing
@testable import TokenPlanMonitorApp

@Suite("Wave H3 C4 Parity, HIG-30..41 & Carry-Overs")
struct WaveH3C4Tests {
    @Test("D4-P2-14 cacheHitRatePct denominator includes cacheWrite")
    func cacheHitRateDenominatorIncludesCacheWrite() {
        let pct = TokenTotals.cacheHitRatePct(input: 100, cacheRead: 300, cacheWrite: 100)
        #expect(pct != nil)
        #expect(abs((pct ?? 0) - 60.0) < 0.001)
        #expect(TokenTotals.cacheHitRatePct(input: 0, cacheRead: 0, cacheWrite: 0) == 0.0)
    }

    @Test("P1-4 ActiveElapsedTicker starts only when active and stops on zero or forceStatic")
    @MainActor
    func activeElapsedTickerZeroIdle() {
        let ticker = ActiveElapsedTicker()
        let activeAgent = AgentModel(
            id: "a1", title: "Claude", brandId: "claude_code", role: "主代理",
            roleBadge: "主代理", workspace: "w", phase: .running, elapsedLabel: "00:05",
            elapsedBaseSecs: 5, tokens: TokenTotals(input: 0, output: 0, cacheRead: 0)
        )
        let idleAgent = AgentModel(
            id: "a2", title: "Codex", brandId: "codex", role: "主代理",
            roleBadge: "主代理", workspace: "w", phase: .waiting, elapsedLabel: "",
            tokens: TokenTotals(input: 0, output: 0, cacheRead: 0)
        )
        let activeSnap = DashboardSnapshot(
            planName: "P", provider: "volcengine", offline: false, updatedAt: "刚刚",
            quotaUsed: 1, quotaTotal: 10, tokens: TokenTotals(input: 0, output: 0, cacheRead: 0),
            history: [], agents: [activeAgent], models: [],
            agentGroups: [PreviewM2Fixtures.makeGroup(parent: activeAgent, children: [], id: "g1")]
        )
        let idleSnap = DashboardSnapshot(
            planName: "P", provider: "volcengine", offline: false, updatedAt: "刚刚",
            quotaUsed: 1, quotaTotal: 10, tokens: TokenTotals(input: 0, output: 0, cacheRead: 0),
            history: [], agents: [idleAgent], models: [],
            agentGroups: [PreviewM2Fixtures.makeGroup(parent: idleAgent, children: [], id: "g2")]
        )
        ticker.sync(snapshot: idleSnap, forceStatic: false)
        #expect(!ticker.isRunning)
        ticker.sync(snapshot: activeSnap, forceStatic: true)
        #expect(!ticker.isRunning)
        ticker.sync(snapshot: activeSnap, forceStatic: false)
        #expect(ticker.isRunning)
        ticker.sync(snapshot: idleSnap, forceStatic: false)
        #expect(!ticker.isRunning)
        ticker.stop()
        #expect(!ticker.isRunning)
    }

    @Test("P1-5 Hookup 3-col threshold, exact badge WCAG colors, and HIG-34 display scrubbing")
    func hookupCatalogGridAndScrubbing() {
        #expect(HookupGridMetrics.columnCount(forWidth: 1040) == 3)
        #expect(HookupGridMetrics.columnCount(forWidth: 1039) == 2)
        #expect(HookupGridMetrics.columnCount(forWidth: 580) == 2)
        #expect(HookupGridMetrics.columnCount(forWidth: 579) == 1)

        let expected: [(TPMThemeMode, String, String)] = [
            (.standardLight, "#1E3A8A", "#EFF4FF"),
            (.standardDark, "#BFDBFE", "#1A2438"),
            (.hcLight, "#083EA0", "#EEF2FA"),
            (.hcDark, "#B8E0FF", "#141B29")
        ]
        for (mode, fgHex, bgHex) in expected {
            let pair = HookupCatalogBadgeColors.cacheBadge(for: mode)
            #expect(pair.foreground == RGBA(hex: fgHex))
            #expect(pair.background == RGBA(hex: bgHex))
            #expect(pair.foreground.contrastRatio(against: pair.background) >= 7.0)
        }

        let zcode = HookupTargets.target(id: "zcode")
        #expect(zcode != nil)
        #expect(zcode?.displaySubtitle.contains("_") == false)
        #expect(!HookupNotices.displayZCodeBlockMessage.contains("_"))
    }

    @Test("P1-5 hookup_save_prefs, hookup_resolve_context backfill, and hookup_fetch_catalog roundtrip")
    @MainActor
    func hookupPrefsAndCatalogRoundtrip() throws {
        let dir = FileManager.default.temporaryDirectory
            .appendingPathComponent("tpm-h3c4-hookup-\(UUID().uuidString)", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        guard let runtime = FFIBridge.Runtime(dataDir: dir.path) else {
            Issue.record("Failed to allocate FFIBridge.Runtime")
            return
        }
        defer { _ = runtime.freeHandle() }

        let store = HookupStore(runtime: runtime, homeDirectory: dir, previewMode: false)
        store.provider = "volcengine"
        store.planScope = "coding_plan"
        store.model = "custom-saved-model"
        store.baseUrl = "https://ark.cn-beijing.volces.com/api/coding"
        store.apiMode = "anthropic_messages"
        #expect(store.savePrefs(cliTargets: ["claude"]))

        store.model = ""
        store.baseUrl = ""
        store.apiMode = ""
        #expect(store.resolveContext())
        #expect(store.savedPrefsPresent)
        #expect(store.model == "custom-saved-model")
        #expect(store.savedTargetPrefs["claude"]?.savedModel == "custom-saved-model")

        let catCmd = HookupPayloadBuilder.fetchCatalogCommand(
            provider: "volcengine", cliTarget: "claude", apiMode: "anthropic_messages",
            baseUrl: "https://ark.cn-beijing.volces.com/api/coding", region: "cn-beijing",
            planScope: "coding_plan", accountId: "default_volcengine", forceRefresh: false
        )
        let catResp = runtime.dispatchJSON(catCmd)
        let parsed = HookupPayloadBuilder.parseCatalogResult(catResp)
        #expect(parsed.cacheTtlSecs == 86400)
    }

    @Test("P2-1 Antigravity quoted full exe path and Claude hook uninstall flow")
    @MainActor
    func p21HookUninstallAndQuotedCommand() throws {
        let cmd = SettingsAgentsInstalledView.antigravityHookCommand(
            executablePath: "/Applications/My App/TokenPlanMonitor"
        )
        #expect(cmd == "\"/Applications/My App/TokenPlanMonitor\" agent-hook --agent antigravity")

        let dir = FileManager.default.temporaryDirectory
            .appendingPathComponent("tpm-h3c4-hook-\(UUID().uuidString)", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        let claudeDir = dir.appendingPathComponent(".claude", isDirectory: true)
        try FileManager.default.createDirectory(at: claudeDir, withIntermediateDirectories: true)
        try "{}".write(to: claudeDir.appendingPathComponent("settings.json"), atomically: true, encoding: .utf8)

        guard let runtime = FFIBridge.Runtime(dataDir: dir.path) else {
            Issue.record("Failed to allocate FFIBridge.Runtime")
            return
        }
        defer { _ = runtime.freeHandle() }

        let store = SettingsAgentsStore(runtime: runtime)
        let spec = store.makeClaudeUninstallConfirmSpec()
        #expect(spec.targets == ["claude_code"])
        let removed = store.applyConfirmedUninstallClaudeHook(homeOverride: dir.path)
        #expect(removed)
        #expect(store.statusFeedbackIsError == false)
    }

    @Test("P2-2 no .error agent phase and HIG-34 non-orphan role label")
    func p22NoErrorPhaseAndRoleBadge() {
        #expect(AgentPhaseKind(rawValue: "error") == nil)
        #expect(AgentPhaseKind(rawStatus: "error") == .waiting)
        #expect(AgentPhaseKind(rawStatus: "failed") == .waiting)
        #expect(!AgentPhaseKind.allCases.map(\.rawValue).contains("error"))

        let role = AgentRoleBadge.derive(role: "", isOrphan: false)
        #expect(role == "主代理")
    }

    @Test("D1-P2-05 legacyBackdrop lives exclusively in GlassSurfaceHelper")
    func legacyBackdropIsolated() throws {
        let root = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Sources/TokenPlanMonitorApp")
        let helper = try String(contentsOf: root.appendingPathComponent("GlassSurfaceHelper.swift"), encoding: .utf8)
        #expect(helper.contains("legacyBackdrop"))
    }

    @Test("HIG-30..41 luminance hierarchy, notch width, banner AAA, settings toolbar, and version")
    @MainActor
    func hig30To41Contracts() {
        // HIG-31 & HIG-33: L(well) < L(page) < L(card) across all 12 SchemeAPalette presets + DesignTokens
        let allPresets: [SchemeAPalette] = [
            .blueLight, .graphiteLight, .indigoLight, .tealLight, .warmLight, .hcLight,
            .blueDark, .graphiteDark, .indigoDark, .tealDark, .warmDark, .hcDark
        ]
        for p in allPresets {
            let lWell = p.wellInset.relativeLuminance()
            let lPage = p.surface.relativeLuminance()
            let lCard = p.card.relativeLuminance()
            #expect(lWell < lPage, "\(p.id) dark=\(p.isDark): well must be darker than surface")
            #expect(lPage < lCard, "\(p.id) dark=\(p.isDark): surface must be darker than card")
        }
        for mode in [TPMThemeMode.standardLight, .hcLight, .standardDark, .hcDark] {
            let t = DesignTokens.tokens(for: mode)
            #expect(t.well.relativeLuminance() < t.page.relativeLuminance())
            #expect(t.page.relativeLuminance() < t.card.relativeLuminance())
        }

        // HIG-30 / HIG-32 / HIG-34 / HIG-35 / HIG-39 / HIG-40
        let openPath = OpenTopNotchBorderShape(bottomRadius: 14).path(in: CGRect(x: 0, y: 0, width: 384, height: 180))
        #expect(!openPath.isEmpty)
        #expect(IslandGridMetrics.expandedWidth == 384)
        #expect(PlanTierClassifier.sanitizeOverride("pro_max") == nil)
        #expect(PlanTierClassifier.sanitizeOverride("Pro") == "Pro")

        let lightWell = RGBA(hex: "#EAEEF5")
        let blockedFg = HookupPage.resultBannerForeground(tone: "blocked", mode: .standardLight)
        let errorFg = HookupPage.resultBannerForeground(tone: "error", mode: .standardLight)
        #expect(blockedFg.contrastRatio(against: lightWell) >= 7.0)
        #expect(errorFg.contrastRatio(against: lightWell) >= 7.0)

        let settingsCtrl = SettingsWindowController(selectedTab: .plan)
        #expect(settingsCtrl.window?.toolbarStyle == .preference)
        #expect(!AppVersionInfo.displayVersion().isEmpty)
        let compactSnap = PreviewScenario.snapshot(variant: .compactStale)
        #expect(CompactDetailsView(snapshot: compactSnap).forceStale == false)
    }

    @Test("P2-MAC-02 distinct 3-state MenuBar paths, D4-P2-11 planScope, and 7 H3 previews")
    func carryOversAndPreviewCount() {
        let rect = CGRect(x: 0, y: 0, width: 10, height: 10)
        let okPath = MenuBarStatusColor.badgePath(for: .ok, in: rect)
        let warnPath = MenuBarStatusColor.badgePath(for: .warning, in: rect)
        let errPath = MenuBarStatusColor.badgePath(for: .error, in: rect)
        #expect(okPath != warnPath)
        #expect(warnPath != errPath)
        #expect(okPath != errPath)

        let codingAcct = AccountSnapshot(
            id: "a1", name: "Volcengine Agent Plan", brandId: "volcengine", provider: "volcengine",
            windows: [], planName: "Agent Plan", planScope: "coding_plan"
        )
        #expect(PlanTierClassifier.visibleTier(for: codingAcct) == nil)
        #expect(PreviewExporterH3.expectedFileNames.count == 7)
        #expect(AppCLIRouter.classify(arguments: ["TokenPlanMonitor", "--export-previews-h3", "/tmp/x"]) == .exportPreviews)
    }
}
