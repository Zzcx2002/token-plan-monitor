import Foundation
import Testing
@testable import TokenPlanMonitorApp

@Suite struct R10C_D52Tests {
    @Test func d52OfflineCacheLabelsAndFormatting() {
        let snapshot = PreviewScenario.snapshot(variant: .overviewStaleLight)
        #expect(snapshot.isStale)
        #expect(snapshot.offline)
        #expect(snapshot.cachePillLabel == "缓存")
        #expect(snapshot.updatedLineLabel == "上次更新 12-30 09:30")
        #expect(snapshot.desktopCacheLabel == "缓存 · 09:30")
        #expect(snapshot.resetPending)
        #expect(snapshot.resetPendingLabel == "重置待确认")
        #expect(!snapshot.resetPendingLabel.contains("后重置"))
        #expect(snapshot.staleDetail.contains("离线缓存"))

        let live = PreviewScenario.snapshot(variant: .overviewLiveDark)
        #expect(!live.isStale)
        #expect(!live.resetPending)
        #expect(live.updatedLineLabel == "上次更新 12-30 09:30")
        #expect(live.desktopCacheLabel == "缓存 · 09:30")
        #expect(DateLabelFormat.mmddHHmm("2026-12-30 09:30") == "12-30 09:30")
        #expect(DateLabelFormat.hhmm("2026-12-30 09:30") == "09:30")
        #expect(DateLabelFormat.mmddHHmm("12-30 09:30") == "12-30 09:30")
    }

    @Test @MainActor func d52StaleHintIsHoverTooltipOnlyAndZeroSidebarDot() throws {
        #expect(HoverPreviewView.staleHintTooltipOnly)
        let macosAppDir = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        let main = try String(
            contentsOf: macosAppDir.appendingPathComponent(
                "Sources/TokenPlanMonitorApp/MainWindowView.swift"
            ),
            encoding: .utf8
        )
        #expect(main.contains("CacheStatusPill"))
        #expect(main.contains("R10CTokens.mainCachePillHeight"))
        #expect(main.contains(".help(snapshot.staleDetail)"))
        #expect(!main.contains("红点"))
        #expect(!main.contains("staleBadge"))
        let sidebarStart = main.range(of: "struct SidebarView")
        let sidebarEnd = main.range(of: "struct ToolbarStripView")
        if let sidebarStart = sidebarStart, let sidebarEnd = sidebarEnd {
            let sidebar = String(main[sidebarStart.lowerBound..<sidebarEnd.lowerBound])
            #expect(!sidebar.contains("stale"))
            #expect(!sidebar.contains("CacheStatusPill"))
        }
    }

    @Test func desktopCardCacheAndResetR10CMetrics() {
        #expect(DesktopCardMetrics.width == 384)
        #expect(DesktopCardMetrics.height == 118)
        #expect(DesktopCardMetrics.height < 168)
        #expect(DesktopCardMetrics.cachePillHeight == 18)
        #expect(DesktopCardMetrics.resetPillHeight == 18)
        #expect(DesktopCardMetrics.resetPillHeight == R10CTokens.desktopResetPillHeight)
        let cardSnapshot = PreviewScenario.snapshot(variant: .desktopCard)
        #expect(cardSnapshot.isStale)
        #expect(cardSnapshot.desktopCacheLabel.hasPrefix("缓存 · "))
        #expect(cardSnapshot.resetPending)
        #expect(cardSnapshot.resetPendingLabel == "重置待确认")
        #expect(!cardSnapshot.resetPendingLabel.contains("后重置"))
    }

    @Test func threeTokenCategoriesOnly() {
        #expect(TokenCategory.allCases.count == 3)
        #expect(TokenCategory.allCases.map(\.title) == ["输入", "输出", "缓存读"])
        #expect(!TokenCategory.allCases.map(\.title).contains("缓存写"))
    }
}
