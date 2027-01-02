import Foundation
import Testing
@testable import TokenPlanMonitorApp

@Suite("Wave H4-A C4b macOS Fixes & Polish")
struct WaveH4AC4bTests {
    @Test("AppVersionInfo fallbackVersion is 0.5.0")
    func fallbackVersionIs050() {
        #expect(AppVersionInfo.fallbackVersion == "0.5.0")
        #expect(AppVersionInfo.displayVersion(bundle: Bundle(for: BundleToken.self)) == "0.5.0")
    }

    @Test("MED-MAC-1 continuous L-tree connector geometry and §2.1 colors/widths")
    func lTreeConnectorGeometryAndStyle() {
        #expect(AgentTreeConnectorStyle.strokeColor(isDark: false, isHighContrast: false) == RGBA(hex: "#64748B"))
        #expect(AgentTreeConnectorStyle.strokeColor(isDark: true, isHighContrast: false) == RGBA(hex: "#7B8598"))
        #expect(AgentTreeConnectorStyle.strokeColor(isDark: false, isHighContrast: true) == RGBA(hex: "#5E626E"))
        #expect(AgentTreeConnectorStyle.strokeColor(isDark: true, isHighContrast: true) == RGBA(hex: "#9AA0B0"))
        #expect(AgentTreeConnectorStyle.lineWidth(isHighContrast: false) == 1.0)
        #expect(AgentTreeConnectorStyle.lineWidth(isHighContrast: true) == 1.5)

        for mode in [AgentRowMode.island, .overview] {
            let parentH: CGFloat = mode == .island ? 34 : 32
            let childH: CGFloat = 26
            let gap: CGFloat = mode == .island ? 4 : 8

            let parentSeg = AgentTreeConnectorGeometry.segments(
                mode: mode, rowHeight: parentH, nested: false,
                hasExpandedChildren: true, hasFollowingSibling: false, rowGapBelow: gap
            )
            #expect(!parentSeg.isEmpty)
            #expect(parentSeg.verticalEndY == parentH + gap)
            #expect(parentSeg.horizontalStartX == nil)

            let middleChild = AgentTreeConnectorGeometry.segments(
                mode: mode, rowHeight: childH, nested: true,
                hasExpandedChildren: false, hasFollowingSibling: true, rowGapBelow: gap
            )
            #expect(middleChild.verticalStartY == 0)
            #expect(middleChild.verticalEndY == childH + gap)
            #expect(middleChild.horizontalY == childH * 0.5)
            #expect(middleChild.horizontalStartX == middleChild.stemX)
            #expect((middleChild.horizontalEndX ?? 0) > middleChild.stemX)

            let lastChild = AgentTreeConnectorGeometry.segments(
                mode: mode, rowHeight: childH, nested: true,
                hasExpandedChildren: false, hasFollowingSibling: false, rowGapBelow: gap
            )
            #expect(lastChild.verticalStartY == 0)
            #expect(lastChild.verticalEndY == childH * 0.5)
            #expect(lastChild.horizontalY == childH * 0.5)

            let standalone = AgentTreeConnectorGeometry.segments(
                mode: mode, rowHeight: parentH, nested: false,
                hasExpandedChildren: false, hasFollowingSibling: false, rowGapBelow: gap
            )
            #expect(standalone.isEmpty)
        }
    }

    @Test("MED-MAC-2 adaptive X-axis ticks across 24h/7d/30d/90d, overlap guard, and §2.1 colors")
    func historyXAxisTicksAndColors() {
        #expect(HistoryChartColors.axisTickColor(isDark: false, isHighContrast: false) == RGBA(hex: "#525D70"))
        #expect(HistoryChartColors.axisTickColor(isDark: true, isHighContrast: false) == RGBA(hex: "#9AA3B5"))
        #expect(HistoryChartColors.axisTickColor(isDark: false, isHighContrast: true) == RGBA(hex: "#353840"))
        #expect(HistoryChartColors.axisTickColor(isDark: true, isHighContrast: true) == RGBA(hex: "#CFD6E4"))

        let samples24h: [(Double, String)] = [
            (0.0, "2026-12-30 00:00:00"), (0.16, "2026-12-30 04:00:00"),
            (0.33, "2026-12-30 08:00:00"), (0.50, "2026-12-30 12:00:00"),
            (0.66, "2026-12-30 16:00:00"), (0.83, "2026-12-30 20:00:00"),
            (1.0, "2026-12-30 23:55:00")
        ]
        let ticks24h = HistoryXAxisTickBuilder.buildTicks(samples: samples24h, rangeLabel: "24h", plotWidth: 460)
        #expect((4...6).contains(ticks24h.count))
        #expect(ticks24h.allSatisfy { $0.label.count == 5 && $0.label.contains(":") })

        let samples7d: [(Double, String)] = [
            (0.0, "12-24"), (0.16, "12-25"), (0.33, "12-26"),
            (0.50, "12-27"), (0.66, "12-28"), (0.83, "12-29"), (1.0, "12-30")
        ]
        let ticks7d = HistoryXAxisTickBuilder.buildTicks(samples: samples7d, rangeLabel: "7d", plotWidth: 460)
        #expect((4...7).contains(ticks7d.count))
        #expect(ticks7d.allSatisfy { $0.label.count == 5 && $0.label.contains("-") })

        let samples30d: [(Double, String)] = (0..<10).map { i in
            (Double(i) / 9.0, String(format: "2026-12-%02d", 1 + i * 3))
        }
        let ticks30d = HistoryXAxisTickBuilder.buildTicks(samples: samples30d, rangeLabel: "30d", plotWidth: 460)
        #expect((4...6).contains(ticks30d.count))

        let samples90d: [(Double, String)] = (0..<10).map { (i: Int) -> (Double, String) in
            let month: Int = 10 + (i / 4)
            let day: Int = 1 + (i % 4) * 7
            return (Double(i) / 9.0, String(format: "2026-%02d-%02d", month, day))
        }
        let ticks90d = HistoryXAxisTickBuilder.buildTicks(samples: samples90d, rangeLabel: "90d", plotWidth: 460)
        #expect((4...6).contains(ticks90d.count))

        // Narrow plot overlap guard must keep horizontal gap >= 8pt.
        let narrow = HistoryXAxisTickBuilder.buildTicks(samples: samples7d, rangeLabel: "7d", plotWidth: 140)
        #expect(narrow.count >= 2)
        for i in 1..<narrow.count {
            let prev = narrow[i - 1]
            let curr = narrow[i]
            let prevW = HistoryXAxisTickBuilder.estimatedLabelWidth(for: prev.label)
            let currW = HistoryXAxisTickBuilder.estimatedLabelWidth(for: curr.label)
            let prevRight = (i - 1 == 0 && prev.xNorm <= 0.05) ? prevW : CGFloat(prev.xNorm) * 140.0 + prevW * 0.5
            let currLeft = (i == narrow.count - 1 && curr.xNorm >= 0.95) ? (140.0 - currW) : CGFloat(curr.xNorm) * 140.0 - currW * 0.5
            #expect(currLeft - prevRight >= HistoryXAxisTickBuilder.minHorizontalGap - 0.01)
        }
    }

    @Test("M-H3-P3-03 openclaw_dark resolves cleanly on non-circular dark surfaces")
    func openClawNonCircularDarkIcon() {
        #expect(BrandAssetRegistry.nonCircularDarkIconImage(for: "openclaw") != nil)
        #expect(!BrandIconView.usesCircularBacking(id: "openclaw", darkSurface: true, island: false, nonCircularDarkSurface: true))
        #expect(BrandIconView.usesCircularBacking(id: "openclaw", darkSurface: true, island: true, nonCircularDarkSurface: false))
        #expect(BrandIconView.resolvedImage(id: "openclaw", darkSurface: true, island: false, nonCircularDarkSurface: true) != nil)
    }

    @Test("H4-A preview exporter registers exact 2 PNG names and CLI route")
    func h4aPreviewExporterRegistration() {
        #expect(PreviewExporterH4A.expectedFileNames == [
            "h4a_mac_overview_ltree_and_settings_v050.png",
            "h4a_mac_history_xaxis_ticks_light_dark.png"
        ])
        #expect(AppCLIRouter.classify(arguments: ["TokenPlanMonitor", "--export-previews-h4a", "/tmp/out"]) == .exportPreviews)
    }
}

private final class BundleToken {}
