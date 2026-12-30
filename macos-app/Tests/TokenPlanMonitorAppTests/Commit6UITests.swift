import AppKit
import Foundation
import SwiftUI
import Testing
@testable import TokenPlanMonitorApp

@Suite struct Commit6UITests {
    private var macosAppDir: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
    }

    private var repoRoot: URL {
        macosAppDir.deletingLastPathComponent()
    }

    private func sourceText(_ relativePath: String) throws -> String {
        try String(
            contentsOf: macosAppDir.appendingPathComponent(relativePath),
            encoding: .utf8
        )
    }

    @Test func high2IslandSonarGuardClearanceAndBrandAlignment() {
        #expect(IslandGridMetrics.approvalGuardWidth == 3.0)
        #expect(IslandGridMetrics.phaseIconOffsetX >= 6.75)
        #expect(IslandGridMetrics.phaseIconCenterX() >= 11.0)
        #expect(
            IslandGridMetrics.phaseIconCenterX() - IslandGridMetrics.waSonarMaxRadiusApprox
                >= IslandGridMetrics.approvalGuardWidth + 1.5
        )
        #expect(IslandGridMetrics.approvalGuardToSonarClearance() >= 1.5)
        let parent = AgentRowGrid.islandLayout(
            rowWidth: 392, nested: false, isBotDirect: false, badgeWidth: 42
        )
        let nested = AgentRowGrid.islandLayout(
            rowWidth: 392, nested: true, isBotDirect: false, badgeWidth: 36
        )
        #expect(parent.brandRect.minX == nested.brandRect.minX)
        #expect(parent.brandRect.width == IslandGridMetrics.brandColumnWidth)
        #expect(parent.phaseRect.width == IslandGridMetrics.phaseSlotWidth)
    }

    @Test func high2SourceUsesWidePhaseOffset() throws {
        let source = try sourceText("Sources/TokenPlanMonitorApp/AgentRowGridView.swift")
        #expect(source.contains(".offset(x: IslandGridMetrics.phaseIconOffsetX)"))
        #expect(!source.contains(".offset(x: IslandGridMetrics.approvalGuardWidth)"))
    }

    @Test func uiE1ErrorStateThemeColorsAndContrast() {
        #expect(PhaseIconSpec.errorColor(for: .standardLight) == RGBA(hex: "#B91C1C"))
        #expect(PhaseIconSpec.errorColor(for: .standardDark) == RGBA(hex: "#FF6961"))
        #expect(PhaseIconSpec.errorColor(for: .hcLight) == RGBA(hex: "#991B1B"))
        #expect(PhaseIconSpec.errorColor(for: .hcDark) == RGBA(hex: "#FF8A80"))

        let light = DesignTokens.tokens(for: .standardLight)
        let dark = DesignTokens.tokens(for: .standardDark)
        let hcLight = DesignTokens.tokens(for: .hcLight)
        let hcDark = DesignTokens.tokens(for: .hcDark)
        let lightRatio = PhaseIconSpec.errorColor(for: .standardLight)
            .contrastRatio(against: light.well)
        let darkRatio = PhaseIconSpec.errorColor(for: .standardDark)
            .contrastRatio(against: SemanticTokens.islandShell)
        let darkWellRatio = PhaseIconSpec.errorColor(for: .standardDark)
            .contrastRatio(against: dark.well)
        let hcLightRatio = PhaseIconSpec.errorColor(for: .hcLight)
            .contrastRatio(against: hcLight.card)
        let hcDarkRatio = PhaseIconSpec.errorColor(for: .hcDark)
            .contrastRatio(against: hcDark.well)
        #expect(lightRatio >= 4.5, "light error text \(lightRatio)")
        #expect(darkRatio > 6.3, "dark error pill text \(darkRatio)")
        #expect(darkWellRatio >= 4.5, "dark error text on well \(darkWellRatio)")
        #expect(hcLightRatio >= 7.5, "HC light error text \(hcLightRatio)")
        #expect(hcDarkRatio >= 7.5, "HC dark error text \(hcDarkRatio)")

        // W-C light stale icon legibility.
        #expect(PhaseIconSpec.wcLight == RGBA(hex: "#C2600A"))
        let wcRatio = PhaseIconSpec.wcLight.contrastRatio(against: light.well)
        #expect(wcRatio >= 3.0, "W-C light icon contrast \(wcRatio)")
    }

    @Test func uiE1SourceAdaptsErrorAndRaisesSubtitleFont() throws {
        let source = try sourceText("Sources/TokenPlanMonitorApp/AgentRowGridView.swift")
        #expect(source.contains("PhaseIconSpec.errorColor(for: theme.mode)"))
        #expect(source.contains("case .standardDark: backgroundBase = SemanticTokens.islandShell"))
        #expect(source.contains("case .hcLight: backgroundBase = theme.tokens.card"))
        #expect(source.contains("font(.system(size: 10, weight: .regular))"))
        #expect(!source.contains("font(.system(size: 9,"))
    }

    @MainActor
    @Test func medium4ZCodeBlockedIsExcludedFromWritableCountAndPayload() {
        let store = HookupStore(runtime: nil, previewMode: true, forceZCodeRunning: true)
        #expect(store.zcodeRunning)
        #expect(store.selectedIds.count == 9)
        #expect(store.writableSelectedCount == 8)
        #expect(store.writableSelectedIds == [
            "claude", "codex", "hermes", "openclaw", "opencode",
            "kimi_code", "minimax_code", "qwen_code"
        ])
        let payload = store.payloadForSelection()
        let targets = payload["targets"] as? [[String: Any]] ?? []
        #expect(targets.count == 8)
        #expect(!targets.contains { ($0["cli_target"] as? String) == "zcode" })

        store.selectedIds = ["zcode"]
        #expect(store.writableSelectedCount == 0)
        #expect(store.previewBatch() == false)
        #expect(store.lastError == HookupNotices.zcodeBlockMessage)
        #expect(store.applyBatch() == false)
        #expect(store.lastError == HookupNotices.zcodeBlockMessage)
    }

    @Test func medium4SinglePrimaryCTAAndSecondaryPreview() throws {
        let source = try sourceText("Sources/TokenPlanMonitorApp/HookupView.swift")
        let primaryCount = source.components(separatedBy: "PrimaryButtonStyle").count - 1
        #expect(primaryCount == 1, "confirm write must be the only primary CTA")
        #expect(source.contains("SecondaryButtonStyle(theme: theme)"))
        #expect(source.contains("预览配置变更"))
        #expect(!source.contains("预览并一键接入"))
        #expect(source.contains("store.writableSelectedCount"))
        #expect(source.contains("store.writableSelectedCount == 0"))
        #expect(source.contains("Capsule(style: .continuous)"))
        #expect(source.contains(".strokeBorder(amber.foreground.color.opacity(0.8), lineWidth: 1)"))
    }

    @Test func medium2LocGateRustAndSwiftCombined() throws {
        func countLines(_ dir: URL, ext: String) throws -> [(Int, String)] {
            let enumerator = FileManager.default.enumerator(at: dir, includingPropertiesForKeys: nil)
            var out: [(Int, String)] = []
            while let url = enumerator?.nextObject() as? URL {
                guard url.pathExtension == ext else { continue }
                let text = try String(contentsOf: url, encoding: .utf8)
                var lines = text.utf8.reduce(0) { $1 == 10 ? $0 + 1 : $0 }
                if !text.isEmpty && !text.hasSuffix("\n") { lines += 1 }
                out.append((lines, url.lastPathComponent))
            }
            return out
        }
        let rust = try countLines(repoRoot.appendingPathComponent("rust/crates"), ext: "rs")
        let swift = try countLines(
            repoRoot.appendingPathComponent("macos-app/Sources"),
            ext: "swift"
        )
        let rustOver600 = rust.filter { $0.0 > 600 }
        let swiftOver600 = swift.filter { $0.0 > 600 }
        #expect(rustOver600.isEmpty, "\(rustOver600)")
        #expect(rustOver600.count + swiftOver600.count <= 3, "\(swiftOver600)")
        #expect((rust + swift).filter { $0.0 > 2000 }.isEmpty)
        #expect(swift.filter { $0.1 == "HookupModels.swift" && $0.0 <= 600 }.count == 1)
        #expect(swift.filter { $0.1 == "PreviewExporter.swift" && $0.0 <= 600 }.count == 1)
        #expect(swift.filter { $0.1 == "AgentRowGridView.swift" && $0.0 <= 600 }.count == 1)
    }

    @Test func medium3TextNormsAndPolish() throws {
        #expect(ProviderDisplay.localizedName("volcengine") == "火山方舟")
        #expect(ProviderDisplay.localizedName("bailian") == "阿里云百炼")
        #expect(ProviderDisplay.localizedName("xiaomi_mimo") == "小米 MiMo")
        #expect(ProviderDisplay.localizedName("unknown_raw_id") == "自定义服务商")

        let hookupModels = try sourceText("Sources/TokenPlanMonitorApp/HookupModels.swift")
        #expect(!hookupModels.contains("custom_provider"))
        #expect(hookupModels.contains("自定义供应商配置"))
        #expect(!hookupModels.contains("(D-39)"))
        #expect(!hookupModels.contains("9-CLI"))
        #expect(!hookupModels.contains("Plan-First"))

        let hookupView = try sourceText("Sources/TokenPlanMonitorApp/HookupView.swift")
        #expect(!hookupView.contains("9-CLI"))
        #expect(!hookupView.contains("Plan-First"))

        let overview = try sourceText("Sources/TokenPlanMonitorApp/OverviewView.swift")
        #expect(overview.contains("ProviderDisplay.localizedName(snapshot.provider)"))
        #expect(!overview.contains("服务商 \\(snapshot.provider)"))

        for relative in [
            "Sources/TokenPlanMonitorApp/MainWindowView.swift",
            "Sources/TokenPlanMonitorApp/IslandView.swift",
            "Sources/TokenPlanMonitorApp/SettingsView.swift"
        ] {
            let source = try sourceText(relative)
            #expect(!source.contains("ABI v"), "\(relative)")
        }

        #expect(DesktopCardMetrics.height < 168)
        #expect(DesktopCardMetrics.height >= 96)
        #expect(OverviewGridMetrics.botBadgeGap <= 4.0)
        for mode in TPMThemeMode.allCases {
            let tokens = DesignTokens.tokens(for: mode)
            #expect(tokens.progressTrack != tokens.well)
            #expect(tokens.progressTrack != tokens.card)
            let ratio = tokens.progressTrack.contrastRatio(against: tokens.well)
            #expect(ratio >= 1.15, "progress track visibility \(mode) \(ratio)")
        }
    }
}
