import Foundation
import SwiftUI
import Testing
@testable import TokenPlanMonitorApp

@Suite struct M2Stage2BentoTests {
    private var macosAppDir: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
    }

    private func makeTempDir(_ tag: String) -> URL {
        let url = FileManager.default.temporaryDirectory
            .appendingPathComponent("tpm-m2-s2-\(tag)-\(UUID().uuidString)", isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    @Test func exactSixByTwoSchemeAPalettesAndHCAAA() {
        #expect(DashboardPaletteKind.allCases.count == 6)
        let blueLight = SchemeAPalette.preset(.blue, isDark: false)
        #expect(blueLight.surface == RGBA(hex: "#F2F4F8"))
        #expect(blueLight.card == RGBA(hex: "#FFFFFF"))
        #expect(blueLight.wellInset == RGBA(hex: "#EAEEF5"))
        #expect(blueLight.accent == RGBA(hex: "#0060D1"))
        #expect(blueLight.statusWaitingTint == RGBA(hex: "#ECEDEF"))
        #expect(blueLight.statusWaitingText == RGBA(hex: "#47505E"))
        #expect(blueLight.tierBadgeBorder == nil)

        let graphiteLight = SchemeAPalette.preset(.graphite, isDark: false)
        #expect(graphiteLight.cardOuterBorder == RGBA(hex: "#DADEE4"))
        #expect(graphiteLight.accent == RGBA(hex: "#3F4756"))

        let indigoLight = SchemeAPalette.preset(.indigo, isDark: false)
        #expect(indigoLight.accent == RGBA(hex: "#4F46E5"))
        #expect(indigoLight.tierBadgeBg == RGBA(hex: "#EDEDFD"))
        #expect(indigoLight.tierBadgeFg == RGBA(hex: "#3F36B8"))

        let tealLight = SchemeAPalette.preset(.teal, isDark: false)
        #expect(tealLight.accent == RGBA(hex: "#0B7A70"))

        let warmLight = SchemeAPalette.preset(.warm, isDark: false)
        #expect(warmLight.surface == RGBA(hex: "#F5F1EA"))
        #expect(warmLight.card == RGBA(hex: "#FCFBF8"))
        #expect(warmLight.accent == RGBA(hex: "#246653"))

        let hcLight = SchemeAPalette.preset(.hc, isDark: false)
        #expect(hcLight.surface == RGBA(hex: "#EAEAF0"))
        #expect(hcLight.border == RGBA(hex: "#5E626E"))
        #expect(hcLight.hcBorder == RGBA(hex: "#5E626E"))
        #expect(hcLight.tierBadgeBorder == RGBA(hex: "#5E626E"))

        let blueDark = SchemeAPalette.preset(.blue, isDark: true)
        #expect(blueDark.surface == RGBA(hex: "#181A1F"))
        #expect(blueDark.card == RGBA(hex: "#22252C"))
        #expect(blueDark.accent == RGBA(hex: "#5AA8FF"))

        let hcDark = SchemeAPalette.preset(.hc, isDark: true)
        #expect(hcDark.surface == RGBA(hex: "#121316"))
        #expect(hcDark.card == RGBA(hex: "#1D1E24"))
        #expect(hcDark.border == RGBA(hex: "#8E94A4"))
        #expect(hcDark.hcBorder == RGBA(hex: "#8E94A4"))
        #expect(hcDark.tierBadgeBorder == RGBA(hex: "#8E94A4"))

        for isDark in [false, true] {
            for kind in DashboardPaletteKind.allCases {
                let p = SchemeAPalette.preset(kind, isDark: isDark)
                #expect(p.chartColors.count == 5)
                #expect(p.heatmapColors.count == 5)
                #expect(p.text.contrastRatio(against: p.card) >= 4.5, "\(kind) dark=\(isDark)")
                let lWell = p.wellInset.relativeLuminance()
                let lCard = p.card.relativeLuminance()
                #expect(lWell < lCard, "\(kind) dark=\(isDark) well < card")
            }
        }
    }

    @Test func monochromaticQuotaBarsAndPulseMinimumWindowSource() {
        let blue = SchemeAPalette.preset(.blue, isDark: false)
        let c5h = blue.quotaBarColor(windowLabel: "5 小时", windowIndex: 0, remainingPercent: 72, tone: "ok", risk: "ok")
        let c7d = blue.quotaBarColor(windowLabel: "每周", windowIndex: 1, remainingPercent: 60, tone: "ok", risk: "ok")
        let c30d = blue.quotaBarColor(windowLabel: "每月", windowIndex: 2, remainingPercent: 55, tone: "ok", risk: "ok")
        #expect(c5h == blue.chartColors[0])
        #expect(c7d == blue.chartColors[1])
        #expect(c30d == blue.chartColors[2])
        #expect(blue.quotaBarColor(windowLabel: "5h", windowIndex: 0, remainingPercent: 24, tone: "ok", risk: "ok") == blue.headroomTight)
        #expect(blue.quotaBarColor(windowLabel: "5h", windowIndex: 0, remainingPercent: 10, tone: "ok", risk: "ok") == blue.headroomCritical)

        // Pulse card reads MINIMUM remaining window (24% amber), NOT windows.first (72% blue).
        let account = AccountSnapshot(
            id: "a1", name: "Volc", brandId: "volcengine", provider: "volcengine",
            windows: [
                QuotaWindowModel(id: "5h", label: "5 小时", remainingPercent: 72, usedPercent: 28, resetLabel: "2h", resetPending: false, tone: "ok", risk: "ok", thresholdPercent: 10),
                QuotaWindowModel(id: "7d", label: "每周", remainingPercent: 24, usedPercent: 76, resetLabel: "3d", resetPending: false, tone: "ok", risk: "ok", thresholdPercent: 10)
            ]
        )
        #expect(blue.pulseAccountColor(for: account) == blue.headroomTight)
        #expect(blue.pulseAccountColor(for: account) != c5h)
    }

    @Test func appearancePrefsRoundTripViaDispatchAndModelAdapter() throws {
        setenv("TPM_TEST_NO_ACTIVATE", "1", 1)
        setenv("TPM_MOCK_VAULT", "1", 1)
        let dir = makeTempDir("appearance-rt")
        defer { try? FileManager.default.removeItem(at: dir) }
        let runtime = try #require(FFIBridge.Runtime(dataDir: dir.path))
        defer { runtime.freeHandle() }

        #expect(runtime.saveAppearancePrefs(palette: .indigo, density: .classic))
        let json = try runtime.snapshotJSON()
        let snap = try #require(FFIModelAdapter.snapshot(fromJSON: json))
        #expect(snap.appearancePalette == .indigo)
        #expect(snap.appearanceDensity == .classic)

        #expect(runtime.saveAppearancePrefs(palette: .warm))
        let snap2 = try #require(FFIModelAdapter.snapshot(fromJSON: try runtime.snapshotJSON()))
        #expect(snap2.appearancePalette == .warm)
        #expect(snap2.appearanceDensity == .classic)
    }

    @Test func fiveStepTypeScaleAndBentoBreakpoints() {
        #expect(TPMTypeScale.t1.size == 30)
        #expect(TPMTypeScale.t1.tracking == -0.66)
        #expect(TPMTypeScale.t1.usesMonospacedDigit)
        #expect(TPMTypeScale.t2.size == 22)
        #expect(TPMTypeScale.t2.tracking == -0.33)
        #expect(TPMTypeScale.t2.usesMonospacedDigit)
        #expect(TPMTypeScale.t3.size == 14)
        #expect(TPMTypeScale.t3.tracking == -0.11)
        #expect(TPMTypeScale.t4.size == 12)
        #expect(TPMTypeScale.t5.size == 11)
        #expect(TPMTypeScale.t5.tracking == 0.13)
        #expect(TPMTypeScale.minFontSize >= 10)
        #expect(TPMTypeScale.allCases.allSatisfy { $0.size >= 10 })

        #expect(BentoLayoutMetrics.minContentWidth == 580)
        #expect(BentoLayoutMetrics.canUseBento(density: .bento, contentWidth: 700))
        #expect(BentoLayoutMetrics.canUseBento(density: .bento, contentWidth: 580))
        #expect(!BentoLayoutMetrics.canUseBento(density: .bento, contentWidth: 579))
        #expect(!BentoLayoutMetrics.canUseBento(density: .classic, contentWidth: 1200))

        #expect(BentoLayoutMetrics.planGridColumns(contentWidth: 1120, planCount: 3) == 3)
        #expect(BentoLayoutMetrics.planCardWidth(contentWidth: 1600, planCount: 3) <= 460)
        #expect(BentoLayoutMetrics.planGridColumns(contentWidth: 1120, planCount: 2) == 2)
        #expect(BentoLayoutMetrics.planGridColumns(contentWidth: 700, planCount: 4) == 2)
        #expect(BentoLayoutMetrics.planGridColumns(contentWidth: 699, planCount: 4) == 1)
        #expect(BentoLayoutMetrics.usesCollapsedRail(contentWidth: 699))
        #expect(BentoLayoutMetrics.attributionColumnCount(contentWidth: 780) == 9)
        #expect(BentoLayoutMetrics.attributionColumnCount(contentWidth: 779) == 6)
        #expect(BentoLayoutMetrics.attributionColumnCount(contentWidth: 700) == 6)
        #expect(SettingsWindowMetrics.contentColumnMaxWidth == 880)
    }

    @Test func tinyProjectionAndHeatmapCollapsedStats() {
        let win = QuotaWindowModel(
            id: "5h", label: "5 小时", remainingPercent: 40, usedPercent: 60,
            resetLabel: "2h30m后重置", resetPending: false, tone: "ok", risk: "ok",
            thresholdPercent: 10, quota: 200, used: 120, burnRatePctPerHour: 12.5,
            etaSeconds: 11_520, timeProgress: nil
        )
        let tp = TinyProjectionFormatter.fallbackTimeProgress(for: win)
        #expect(tp != nil && abs(tp! - 0.5) < 0.01)
        let note = TinyProjectionFormatter.projectionNote(for: win)
        #expect(note == "120/200 · 12.5%/h · 预计 3h12m")

        let badWin = QuotaWindowModel(
            id: "bad", label: "5 小时", remainingPercent: 100, usedPercent: 0,
            resetLabel: "重置待确认", resetPending: true, tone: "ok", risk: "ok",
            thresholdPercent: 10, quota: 0, used: .nan, burnRatePctPerHour: .infinity, etaSeconds: nil
        )
        #expect(TinyProjectionFormatter.fallbackTimeProgress(for: badWin) == nil)
        #expect(TinyProjectionFormatter.projectionNote(for: badWin) == nil)

        #expect(BentoHeatmapStats.drawnCellCount(expanded: false) == 0)
        #expect(BentoHeatmapStats.drawnCellCount(expanded: true) == 84)
        let cells: [HeatmapDayCellModel] = [
            HeatmapDayCellModel(date: "2026-10-01", totalTokens: 0, costF64: 0, requests: 0, tier: .beforeCollection),
            HeatmapDayCellModel(date: "2026-10-02", totalTokens: 100, costF64: 0.1, requests: 1, tier: .level1),
            HeatmapDayCellModel(date: "2026-10-03", totalTokens: 300, costF64: 0.3, requests: 2, tier: .level3),
            HeatmapDayCellModel(date: "2026-10-04", totalTokens: 0, costF64: 0, requests: 0, tier: .zero)
        ]
        let stats = BentoHeatmapStats.compute(from: cells)
        #expect(stats.activeDays == 2)
        #expect(stats.longestStreak == 2)
        #expect(stats.peakTokens == 300)
        #expect(stats.avgDailyTokens == 133)
    }

    @Test func availabilityAndMotionSourceGuards() throws {
        let sourcesDir = macosAppDir.appendingPathComponent("Sources/TokenPlanMonitorApp", isDirectory: true)
        let files = try FileManager.default.contentsOfDirectory(at: sourcesDir, includingPropertiesForKeys: nil)
            .filter { $0.pathExtension == "swift" }
        for file in files {
            let text = try String(contentsOf: file, encoding: .utf8)
            if file.lastPathComponent != "Motion.swift" {
                #expect(!text.contains(".pointerStyle("), "\(file.lastPathComponent) must use .tpmLinkPointer()")
            }
        }
        let motionSrc = try String(contentsOf: sourcesDir.appendingPathComponent("Motion.swift"), encoding: .utf8)
        #expect(motionSrc.contains("if #available(macOS 15.0, *)"))
        #expect(motionSrc.contains("pressScale: CGFloat = 0.992"))
        #expect(motionSrc.contains("timingCurve(0.22, 1, 0.36, 1, duration: 0.09)"))
        #expect(motionSrc.contains("timingCurve(0.22, 1, 0.36, 1, duration: 0.14)"))
        #expect(motionSrc.contains("$0.animation = nil"))
    }
}
