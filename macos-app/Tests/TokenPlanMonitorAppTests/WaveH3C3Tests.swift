import Foundation
import Testing
@testable import TokenPlanMonitorApp

@Suite struct WaveH3C3Tests {
    private var macosAppDir: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
    }

    private func makeTempDir(_ tag: String) -> URL {
        let url = FileManager.default.temporaryDirectory
            .appendingPathComponent("tpm-h3-c3-\(tag)-\(UUID().uuidString)", isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func sourceText(_ relativePath: String) throws -> String {
        try String(
            contentsOf: macosAppDir.appendingPathComponent(relativePath),
            encoding: .utf8
        )
    }

    @Test func dc2RetiresPhaseAnimationClockAndEnforcesLeafTimeline() throws {
        let sourcesDir = macosAppDir.appendingPathComponent("Sources", isDirectory: true)
        let enumerator = FileManager.default.enumerator(at: sourcesDir, includingPropertiesForKeys: nil)
        while let url = enumerator?.nextObject() as? URL {
            if url.pathExtension == "swift" {
                let text = try String(contentsOf: url, encoding: .utf8)
                #expect(!text.contains("PhaseAnimationClock"), "\(url.lastPathComponent) still references PhaseAnimationClock")
            }
        }

        let waitGroup = PreviewM2Fixtures.makeGroup(
            parent: AgentModel(id: "p1", title: "Wait", brandId: "codex", role: "主代理", phase: .waiting),
            children: [AgentModel(id: "c1", title: "Done", brandId: "claude_code", role: "子代理", phase: .completed, isSubagent: true)],
            id: "g1"
        )
        let runGroup = PreviewM2Fixtures.makeGroup(
            parent: AgentModel(id: "p2", title: "Run", brandId: "claude_code", role: "主代理", phase: .running),
            children: [AgentModel(id: "c2", title: "Approve", brandId: "codex", role: "子代理", phase: .waitingApproval, isSubagent: true)],
            id: "g2"
        )
        #expect(PhaseAnimatedIndicatorView.pulsingAgentCount(in: [waitGroup]) == 0)
        #expect(PhaseAnimatedIndicatorView.pulsingAgentCount(in: [runGroup]) == 2)
        #expect(!PhaseAnimatedIndicatorView.shouldMountTimeline(phase: .waiting, reduceMotion: false))
        #expect(!PhaseAnimatedIndicatorView.shouldMountTimeline(phase: .completed, reduceMotion: false))
        #expect(!PhaseAnimatedIndicatorView.shouldMountTimeline(phase: .running, reduceMotion: true))
        #expect(PhaseAnimatedIndicatorView.shouldMountTimeline(phase: .running, reduceMotion: false))
        #expect(!PhaseAnimatedIndicatorView.shouldMountTimeline(phase: .running, reduceMotion: false, forceStatic: true))
    }

    @Test func dc4RuntimeStoreTwoHopCoalescingAndMonotonicGuard() async throws {
        setenv("TPM_TEST_NO_ACTIVATE", "1", 1)
        setenv("TPM_MOCK_VAULT", "1", 1)
        let dir = makeTempDir("dc4")
        defer { try? FileManager.default.removeItem(at: dir) }

        let storeSrc = try sourceText("Sources/TokenPlanMonitorApp/RuntimeStore.swift")
        #expect(!storeSrc.contains("readAndPublishSnapshot"))
        #expect(storeSrc.contains("performBackgroundSnapshotRead"))

        let counter = FetchCounter()
        let store = await MainActor.run {
            RuntimeStore(
                dataDir: dir.path,
                autoStart: false,
                coalesceDelayMs: 60,
                snapshotFetcher: {
                    counter.inc()
                    return "{\"abi_version\":2,\"revision\":10,\"updated_label\":\"2027-01-02 03:00\",\"accounts\":[],\"tokens\":{\"input\":10,\"output\":5,\"cache_read\":20}}"
                }
            )
        }

        // Wait deterministically until `init`'s `rt.refresh()` callback fetch & MainActor publish complete.
        var initDrained = false
        for _ in 0..<300 {
            let ready = await MainActor.run { store.lastAppliedRevision >= 10 }
            if counter.value >= 1 && ready {
                initDrained = true
                break
            }
            try await Task.sleep(nanoseconds: 10_000_000)
        }
        #expect(initDrained)

        // Monotonic revision guard runs atomically on MainActor so no concurrent publish interleaves.
        let (rejOlder, rejEqual, accEqual) = await MainActor.run {
            let currentRev = store.lastAppliedRevision
            let older = store.applyParsedSnapshot(.empty, revision: currentRev > 0 ? currentRev - 1 : 0, allowEqualRevision: true)
            let eqFalse = store.applyParsedSnapshot(.empty, revision: currentRev, allowEqualRevision: false)
            let eqTrue = store.applyParsedSnapshot(.empty, revision: currentRev, allowEqualRevision: true)
            return (currentRev > 0 ? older : false, eqFalse, eqTrue)
        }
        #expect(!rejOlder)
        #expect(!rejEqual)
        #expect(accEqual)

        // Capture baselines after the monotonic guard assertions so deltas measure only subsequent events.
        let baselineFetches = counter.value
        let baselinePublishes = await MainActor.run { store.coalescedReloadCount }

        // Ignored event kind produces 0 fetches and 0 publishes.
        store.enqueueCoalescedReload(kind: 99, revision: 500)
        try await Task.sleep(nanoseconds: 120_000_000)
        #expect(counter.value == baselineFetches)
        #expect(await MainActor.run { store.coalescedReloadCount } == baselinePublishes)

        // 10 rapid events coalesce into 1 background fetch and 1 publish.
        for rev in UInt64(100)...UInt64(109) {
            store.enqueueCoalescedReload(kind: TpmEventKind.snapshotUpdated.rawValue, revision: rev)
        }
        var done = false
        for _ in 0..<150 {
            try await Task.sleep(nanoseconds: 20_000_000)
            let (pub, rev) = await MainActor.run { (store.coalescedReloadCount, store.lastAppliedRevision) }
            if pub >= baselinePublishes + 1 && rev >= 109 {
                done = true
                break
            }
        }
        #expect(done)
        #expect(counter.value == baselineFetches + 1)
        #expect(await MainActor.run { store.coalescedReloadCount } == baselinePublishes + 1)
        let finalRev = await MainActor.run { store.lastAppliedRevision }
        #expect(finalRev >= 109)

        // Slow/contended in-flight fetch: follow-up higher revision arriving mid-fetch is not lost.
        store.enqueueCoalescedReload(kind: TpmEventKind.snapshotUpdated.rawValue, revision: 200)
        try await Task.sleep(nanoseconds: 10_000_000)
        store.enqueueCoalescedReload(kind: TpmEventKind.snapshotUpdated.rawValue, revision: 205)
        var followUpDone = false
        for _ in 0..<150 {
            try await Task.sleep(nanoseconds: 20_000_000)
            let rev = await MainActor.run { store.lastAppliedRevision }
            if rev >= 205 {
                followUpDone = true
                break
            }
        }
        #expect(followUpDone)
        await MainActor.run { store.shutdown() }
    }

    @Test func dc8AgentCatalogHydratesFromFFIWithoutHardcodedMirror() throws {
        setenv("TPM_MOCK_VAULT", "1", 1)
        let dir = makeTempDir("dc8")
        defer { try? FileManager.default.removeItem(at: dir) }

        let stateSrc = try sourceText("Sources/TokenPlanMonitorApp/SettingsAgentsState.swift")
        #expect(!stateSrc.contains("static let allEntries: [AgentCatalogItem]"))
        #expect(!stateSrc.contains("enum AgentCatalogRegistry"))

        AgentCatalogRegistry.resetCacheForTesting()
        let rt = try #require(FFIBridge.Runtime(dataDir: dir.path))
        defer { _ = rt.freeHandle() }

        #expect(AgentCatalogRegistry.hydrate(runtime: rt))
        #expect(AgentCatalogRegistry.allEntries.count == 21)
        #expect(AgentCatalogRegistry.localOnlyAgentIds.count == 7)
        #expect(AgentCatalogRegistry.closedSourceIdeAgents.count == 6)
        #expect(AgentCatalogRegistry.hookInstallTargetIds.count == 4)
        #expect(AgentCatalogRegistry.batchCliOrder.count == 9)
        #expect(AgentCatalogRegistry.tokenSources.count == 20)
        #expect(AgentCatalogRegistry.tokenSources.first?.id == "all")
        #expect(AgentCatalogRegistry.defaults.catalogVersionV3 >= 3)
        #expect(FFIBridge.activeAllocationsProbe() <= 0)
    }

    @Test func p11DesktopCardLayoutsWidgetPersistenceDarkSlotsAndOfflineDash() throws {
        setenv("TPM_MOCK_VAULT", "1", 1)
        let dir = makeTempDir("p11")
        defer { try? FileManager.default.removeItem(at: dir) }

        #expect(DesktopCardLayoutKind.allCases.count == 4)
        let barMin = DesktopCardMetrics.minSize(for: .bar, accountCount: 1, meteredCount: 0, hasAgents: false)
        let ringMin = DesktopCardMetrics.minSize(for: .ring, accountCount: 1, meteredCount: 0, hasAgents: false)
        let stack1 = DesktopCardMetrics.minSize(for: .stackedPlans, accountCount: 1, meteredCount: 0, hasAgents: false)
        let stack4 = DesktopCardMetrics.minSize(for: .stackedPlans, accountCount: 4, meteredCount: 0, hasAgents: false)
        let meteredMin = DesktopCardMetrics.minSize(for: .stackedMetered, accountCount: 0, meteredCount: 2, hasAgents: false)
        #expect(barMin.width >= 280 && barMin.height >= 116)
        #expect(ringMin.width >= 280 && ringMin.height >= 136)
        #expect(stack1.width >= 300 && stack1.height >= 168)
        #expect(stack4.height > stack1.height)
        #expect(meteredMin.width >= 300 && meteredMin.height >= 168)

        // All 6x2 presets satisfy L(hudSlot) < L(card).
        for isDark in [false, true] {
            for kind in DashboardPaletteKind.allCases {
                let p = SchemeAPalette.preset(kind, isDark: isDark)
                let slotL = DesktopCardMetrics.hudSlotColor(palette: p).relativeLuminance()
                let cardL = p.card.relativeLuminance()
                #expect(slotL < cardL, "HUD slot luminance \(kind) dark=\(isDark)")
            }
        }

        // P2-MAC-03 offline uncached detection.
        let uncachedSnap = DashboardSnapshot(
            planName: "Plan", provider: "volcengine", offline: true, updatedAt: "",
            quotaUsed: 0, quotaTotal: 0, tokens: .zero, history: [], agents: [], models: []
        )
        let cachedSnap = DashboardSnapshot(
            planName: "Plan", provider: "volcengine", offline: true, updatedAt: "2027-01-02 01:00",
            quotaUsed: 1, quotaTotal: 5, tokens: TokenTotals(input: 100, output: 20, cacheRead: 50),
            history: [], agents: [], models: []
        )
        #expect(DesktopCardMetrics.isOfflineUncached(uncachedSnap))
        #expect(!DesktopCardMetrics.isOfflineUncached(cachedSnap))

        // widget.json round-trip via FFI v2 save_config.
        let rt = try #require(FFIBridge.Runtime(dataDir: dir.path))
        defer { _ = rt.freeHandle() }
        #expect(rt.saveWidgetConfig(
            visible: true,
            layout: .stackedPlans,
            origin: CGPoint(x: 180, y: 240),
            size: CGSize(width: 340, height: 220)
        ))
        let snap1 = try #require(FFIModelAdapter.snapshot(fromJSON: try rt.snapshotJSON()))
        #expect(snap1.widgetConfig.layout == .stackedPlans)
        #expect(snap1.widgetConfig.x == 180)
        #expect(snap1.widgetConfig.y == 240)
        #expect(snap1.widgetConfig.width == 340)
        #expect(snap1.widgetConfig.height == 220)

        // Compact macOS size (< 320x124) preserved via mac_width / mac_height.
        #expect(rt.saveWidgetConfig(
            visible: false,
            layout: .bar,
            origin: CGPoint(x: 40, y: 60),
            size: CGSize(width: 280, height: 116),
            currentRawData: snap1.widgetRawData
        ))
        let snap2 = try #require(FFIModelAdapter.snapshot(fromJSON: try rt.snapshotJSON()))
        #expect(!snap2.widgetVisible)
        #expect(snap2.widgetConfig.layout == .bar)
        #expect(snap2.widgetConfig.width == 280)
        #expect(snap2.widgetConfig.height == 116)
    }

    @Test func p12RangeScopedCostCrossFilterExportsAndHig40() throws {
        setenv("TPM_MOCK_VAULT", "1", 1)
        let dir = makeTempDir("p12")
        defer { try? FileManager.default.removeItem(at: dir) }

        #expect(BentoLayoutMetrics.attributionColumnCount(contentWidth: 800) == 9)
        #expect(BentoLayoutMetrics.attributionColumnCount(contentWidth: 799) == 6)

        let modelDict = [
            ModelDictEntryModel(modelKey: "m-a", displayName: "Model A", brandId: "claude"),
            ModelDictEntryModel(modelKey: "m-b", displayName: "Model B", brandId: "deepseek")
        ]
        let sourceDict = [
            SourceDictEntryModel(sourceId: "claude_code", label: "Claude Code"),
            SourceDictEntryModel(sourceId: "codex", label: "Codex")
        ]
        let dailyCells = [
            DailyModelSourceCellModel(dayOffset: 0, sourceIdx: 0, modelIdx: 0, requests: 2, dims: DashboardDimsModel(input: 100, output: 50, cacheRead: 250, total: 400), costF64: 1.5, cacheSavedF64: 0.2),
            DailyModelSourceCellModel(dayOffset: 5, sourceIdx: 1, modelIdx: 1, requests: 3, dims: DashboardDimsModel(input: 200, output: 40, cacheRead: 160, total: 400), costF64: 4.0, cacheSavedF64: 0.5),
            DailyModelSourceCellModel(dayOffset: 20, sourceIdx: 0, modelIdx: 0, requests: 5, dims: DashboardDimsModel(input: 300, output: 100, cacheRead: 600, total: 1000), costF64: 10.0, cacheSavedF64: 1.0)
        ]
        let dash = DashboardViewModel(
            uiPrefs: .init(),
            hero: HeroDashboardSummaryModel(effectiveDailyBudget: nil, todayCost: "1.50", todayCacheSaved: "0.20", dailyBudgetPct: nil, lowestRemainingPct: nil, lowestAccountName: "", lowestWindowLabel: "", lowestTone: "unconfigured", nearestResetLabel: "", activeAgentCount: 0, activeSubagentCount: 0, totalAgentCount: 0),
            windows: [], todayHourly: [], earliestDay: "2026-12-01", heatmap: [],
            modelDict: modelDict, sourceDict: sourceDict, dailyCells: dailyCells, hourlyCells: []
        )
        let snap = DashboardSnapshot(
            planName: "Plan", provider: "volcengine", offline: false, updatedAt: "2027-01-02 01:00",
            quotaUsed: 1, quotaTotal: 5, tokens: TokenTotals(input: 600, output: 190, cacheRead: 1010),
            history: [], agents: [], models: [], dashboard: dash
        )

        let cost24h = BentoTokensAnalytics.costByModel(snapshot: snap, selectedRange: 0)
        let cost7d = BentoTokensAnalytics.costByModel(snapshot: snap, selectedRange: 1)
        let cost30d = BentoTokensAnalytics.costByModel(snapshot: snap, selectedRange: 2)
        #expect(abs((cost24h["m-a"] ?? 0) - 1.5) < 0.001)
        #expect(cost24h["m-b"] == nil)
        #expect(abs((cost7d["m-b"] ?? 0) - 4.0) < 0.001)
        #expect(abs((cost30d["m-a"] ?? 0) - 11.5) < 0.001)

        let rows30 = BentoTokensAnalytics.filteredRows(snapshot: snap, selectedRange: 2, sourceFilter: "claude_code")
        #expect(rows30.count == 1 && rows30.first?.modelKey == "m-a")
        let filteredTrend = BentoTokensAnalytics.trendBuckets(snapshot: snap, selectedRange: 2, sourceFilter: "all", modelFilter: "m-b")
        #expect(filteredTrend.reduce(0) { $0 + $1.total } == 400)
        let shares = BentoTokensAnalytics.modelShares(from: BentoTokensAnalytics.filteredRows(snapshot: snap, selectedRange: 2))
        #expect(shares.count == 2)

        let jsonData = try BentoTokensAnalytics.buildExportJSON(
            selectedRange: 2, sourceFilter: "all", modelFilter: "m-a",
            currencySymbol: "¥", rows: rows30, costs: cost30d, buckets: filteredTrend
        )
        let jsonStr = try #require(String(data: jsonData, encoding: .utf8))
        #expect(!jsonStr.contains("cache_write"))
        #expect(jsonStr.contains("\"cache_read\""))

        let rt = try #require(FFIBridge.Runtime(dataDir: dir.path))
        defer { _ = rt.freeHandle() }
        let csvResp = rt.dispatchJSON(["cmd": "export_metered_csv", "payload": ["days": 7, "with_bom": true]])
        #expect((csvResp["ok"] as? Bool) == true)
        #expect(csvResp["csv"] is String)
    }

    @Test func p13HistoryColorsContrastAndLiveDispatchRoundTrip() throws {
        setenv("TPM_MOCK_VAULT", "1", 1)
        let dir = makeTempDir("p13")
        defer { try? FileManager.default.removeItem(at: dir) }

        #expect(HistoryChartColors.resetLineColor(isDark: false, isHighContrast: false) == RGBA(hex: "#64748B"))
        #expect(HistoryChartColors.resetLineColor(isDark: true, isHighContrast: false) == RGBA(hex: "#94A3B8"))
        #expect(HistoryChartColors.resetLineColor(isDark: false, isHighContrast: true) == RGBA(hex: "#5E626E"))
        #expect(HistoryChartColors.resetLineColor(isDark: true, isHighContrast: true) == RGBA(hex: "#9AA0B0"))

        #expect(HistoryChartColors.thresholdLineColor(isDark: false, isHighContrast: false) == RGBA(hex: "#B45309"))
        #expect(HistoryChartColors.thresholdLineColor(isDark: true, isHighContrast: false) == RGBA(hex: "#FBBF24"))
        #expect(HistoryChartColors.thresholdLineColor(isDark: false, isHighContrast: true) == RGBA(hex: "#7C2D12"))
        #expect(HistoryChartColors.thresholdLineColor(isDark: true, isHighContrast: true) == RGBA(hex: "#FCD34D"))

        let stdLightCard = RGBA(hex: "#FFFFFF")
        let stdDarkCard = RGBA(hex: "#22252C")
        let hcLightCard = RGBA(hex: "#FFFFFF")
        let hcDarkCard = RGBA(hex: "#1D1E24")
        #expect(HistoryChartColors.resetLineColor(isDark: false, isHighContrast: false).contrastRatio(against: stdLightCard) >= 4.5)
        #expect(HistoryChartColors.resetLineColor(isDark: true, isHighContrast: false).contrastRatio(against: stdDarkCard) >= 4.5)
        #expect(HistoryChartColors.resetLineColor(isDark: false, isHighContrast: true).contrastRatio(against: hcLightCard) >= 6.0)
        #expect(HistoryChartColors.resetLineColor(isDark: true, isHighContrast: true).contrastRatio(against: hcDarkCard) >= 6.0)
        #expect(HistoryChartColors.thresholdLineColor(isDark: false, isHighContrast: false).contrastRatio(against: stdLightCard) >= 4.5)
        #expect(HistoryChartColors.thresholdLineColor(isDark: true, isHighContrast: false).contrastRatio(against: stdDarkCard) >= 4.5)
        #expect(HistoryChartColors.thresholdLineColor(isDark: false, isHighContrast: true).contrastRatio(against: hcLightCard) >= 7.0)
        #expect(HistoryChartColors.thresholdLineColor(isDark: true, isHighContrast: true).contrastRatio(against: hcDarkCard) >= 7.0)

        let rt = try #require(FFIBridge.Runtime(dataDir: dir.path))
        defer { _ = rt.freeHandle() }
        let hist = rt.queryHistory(range: .d7, accountId: nil)
        #expect(hist.errorZh == nil)
        #expect(hist.detail != nil)
        let refreshed = rt.refreshOfflineProvider(provider: nil)
        #expect(refreshed.errorZh == nil)
    }
}

private final class FetchCounter: @unchecked Sendable {
    private let lock = NSLock()
    private var count = 0
    func inc() {
        lock.lock()
        count += 1
        lock.unlock()
    }
    var value: Int {
        lock.lock()
        defer { lock.unlock() }
        return count
    }
}
