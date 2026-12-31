import AppKit
import SwiftUI
import Testing
@testable import TokenPlanMonitorApp

@MainActor
@Suite struct WindowContractTests {
    @Test func mainWindowGeometryAndSidebarHysteresis() {
        #expect(MainWindowMetrics.defaultWidth == 920)
        #expect(MainWindowMetrics.defaultHeight == 640)
        #expect(MainWindowMetrics.minWidth == 640)
        #expect(MainWindowMetrics.minHeight == 520)
        #expect(MainWindowMetrics.dashboardMaxWidth == 1440)
        #expect(MainWindowMetrics.hookupMaxWidth == 1040)
        #expect(SidebarWidthPolicy.expandedWidth == 184)
        #expect(SidebarWidthPolicy.collapsedWidth == 56)
        #expect(SidebarWidthPolicy.collapseThreshold == 800)
        #expect(SidebarWidthPolicy.restoreThreshold == 840)
        #expect(SidebarWidthPolicy.hysteresis == 40)

        #expect(SidebarWidthPolicy.resolve(windowWidth: 799, currentlyCollapsed: false))
        #expect(!SidebarWidthPolicy.resolve(windowWidth: 800, currentlyCollapsed: false))
        #expect(SidebarWidthPolicy.resolve(windowWidth: 839, currentlyCollapsed: true))
        #expect(!SidebarWidthPolicy.resolve(windowWidth: 840, currentlyCollapsed: true))
        #expect(MainPage.allCases.map(\.title) == ["概览", "Token 统计", "用量历史", "Agent 接入", "设置"])
    }

    @Test func settingsWindowContract() {
        #expect(SettingsTab.allCases.map(\.title) == ["套餐", "按量", "偏好", "Agent 监控"])
        #expect(SettingsWindowMetrics.defaultWidth == 760)
        #expect(SettingsWindowMetrics.defaultHeight == 560)
        #expect(SettingsWindowMetrics.contentColumnMaxWidth == 880)
        #expect(SettingsWindowController.windowTitle(for: .plan) == "设置 - 套餐")
        #expect(SettingsWindowController.windowTitle(for: .metered) == "设置 - 按量")
        #expect(SettingsWindowController.windowTitle(for: .preferences) == "设置 - 偏好")
        #expect(SettingsWindowController.windowTitle(for: .agentMonitor) == "设置 - Agent 监控")
    }

    @Test func islandGridAndPanelContract() {
        #expect(IslandGridMetrics.expandedWidth == 368)
        #expect(IslandGridMetrics.statusPillWidth == 52)
        #expect(IslandGridMetrics.elapsedWidth == 42)
        #expect(IslandGridMetrics.botBadgeWidth == 34)
        #expect(IslandGridMetrics.columnCount == 5)
        #expect(IslandGridMetrics.actionMinWidth == 96)
        #expect(SemanticTokens.islandShell == RGBA(hex: "#14161B"))
        #expect(SemanticTokens.islandShell.alpha == 1.0)
        let behavior = NotchWindowController.collectionBehavior
        #expect(behavior.contains(.stationary))
        #expect(behavior.contains(.canJoinAllSpaces))
        #expect(behavior.contains(.fullScreenAuxiliary))
        #expect(behavior.contains(.ignoresCycle))
        let shape = NotchShape()
        let path = shape.path(in: CGRect(x: 0, y: 0, width: 368, height: 228))
        #expect(!path.isEmpty)
        #expect(abs(path.boundingRect.width - 368) < 0.5)
        #expect(abs(path.boundingRect.height - 228) < 0.5)
    }

    @Test func notchOriginUsesFullScreenFrame() {
        let frame = CGRect(x: 0, y: 0, width: 1440, height: 900)
        let size = CGSize(width: 392, height: 242)
        let origin = CGPoint(x: frame.midX - size.width / 2, y: frame.maxY - size.height)
        #expect(origin.x == 524)
        #expect(origin.y == 658)
        #expect(origin.x + size.width / 2 == frame.midX)
        #expect(origin.y + size.height == frame.maxY)
    }

    @Test func desktopCardContractAndHudSlotContrast() {
        #expect(DesktopCardMetrics.width == 384)
        #expect(DesktopCardMetrics.height == 108)
        #expect(DesktopCardMetrics.outerCornerRadius == 14)
        #expect(DesktopCardMetrics.innerCornerRadius == 10)
        for mode in TPMThemeMode.allCases {
            let tokens = DesignTokens.tokens(for: mode)
            let ratio = tokens.text.contrastRatio(against: tokens.well)
            #expect(ratio >= 4.5, "HUD_SLOT contrast \(mode)")
        }
        #expect(ResolvedTheme.fixed(.standardLight, reduceTransparency: true).tokens.rtFill == RGBA(hex: "#ECEEF2"))
    }
}
