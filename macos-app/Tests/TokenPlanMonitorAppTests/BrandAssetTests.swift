import AppKit
import Foundation
import Testing
@testable import TokenPlanMonitorApp

@Suite struct BrandAssetTests {
    private var fixtureURL: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .appendingPathComponent("Fixtures/mock_snapshot.json")
    }

    @Test func all42BrandPNGsAreRegisteredAndLoadable() throws {
        #expect(BrandAssetRegistry.baseIDs.count == 26)
        #expect(BrandAssetRegistry.darkPairIDs.count == 16)
        #expect(BrandAssetRegistry.allPNGFileNames.count == 42)
        #expect(BrandAssetRegistry.expectedPNGCount == 42)
        #expect(BrandAssetRegistry.baseIDs.contains("zcode"))
        #expect(BrandAssetRegistry.darkPairIDs.contains("zcode"))
        #expect(
            BrandAssetRegistry.darkPairIDs.sorted() == [
                "codex", "cursor", "gemini_cli", "hermes", "kimi", "kiro", "openai",
                "openclaw", "opencode", "orca", "qoder", "qwen", "trae", "windsurf",
                "xiaomi_mimo", "zcode"
            ]
        )
        let directory = BrandAssetRegistry.brandIconsDirectory
        #expect(directory != nil)
        var loaded = 0
        for name in BrandAssetRegistry.allPNGFileNames {
            let url = directory?.appendingPathComponent(name)
            #expect(FileManager.default.fileExists(atPath: url?.path ?? ""), "\(name)")
            if BrandAssetRegistry.image(named: name) != nil {
                loaded += 1
            }
        }
        #expect(loaded == 42)
        let files = try FileManager.default.contentsOfDirectory(atPath: directory?.path ?? "")
        #expect(files.filter { $0.hasSuffix(".png") }.count == 42)
    }

    @Test func darkVariantSelectionAndOpenclawBacking() {
        #expect(BrandAssetRegistry.hasDarkVariant("openclaw"))
        #expect(!BrandAssetRegistry.hasDarkVariant("claude"))
        #expect(BrandAssetRegistry.iconImage(for: "openclaw", dark: true) != nil)
        #expect(BrandAssetRegistry.iconImage(for: "openclaw", dark: false, island: true) != nil)
        #expect(BrandAssetRegistry.iconImage(for: "openclaw", dark: false, island: false) != nil)
        #expect(BrandAssetRegistry.usesOpenclawDarkBacking(id: "openclaw", dark: true, island: false))
        #expect(BrandAssetRegistry.usesOpenclawDarkBacking(id: "openclaw", dark: false, island: true))
        #expect(!BrandAssetRegistry.usesOpenclawDarkBacking(id: "openclaw", dark: false, island: false))
        #expect(!BrandAssetRegistry.usesOpenclawDarkBacking(id: "hermes", dark: true, island: true))
    }

    @Test func menuBarTemplateIconIs18ptAt2xAndTemplate() {
        let icon = BrandAssetRegistry.menuBarTemplateIcon()
        #expect(icon.isTemplate)
        #expect(abs(icon.size.width - 18) < 0.001)
        #expect(abs(icon.size.height - 18) < 0.001)
        let rep = icon.representations.compactMap { $0 as? NSBitmapImageRep }.first
        #expect(rep != nil)
        #expect(rep?.pixelsWide == 36)
        #expect(rep?.pixelsHigh == 36)
        #expect(MenuBarStatusMetrics.iconPointSize == 18)
        #expect(MenuBarStatusMetrics.iconPixelSize == 36)
    }

    @Test func testFixtureJSONLoadsFromTestsDirectoryWithThreeWayTokenFields() throws {
        let data = try Data(contentsOf: fixtureURL)
        let snapshot = try JSONDecoder().decode(DashboardSnapshot.self, from: data)
        #expect(snapshot.planName == "Agent Plan")
        #expect(snapshot.offline)
        #expect(snapshot.tokens.input > 0)
        #expect(snapshot.tokens.output > 0)
        #expect(snapshot.tokens.cacheRead > 0)
        #expect(TokenCategory.allCases.map(\.title) == ["输入", "输出", "缓存读"])
        #expect(snapshot.agents.first?.title == "Hermes")
        #expect(snapshot.agents.contains(where: { $0.id == "openclaw" }))
        #expect(snapshot.agents.contains(where: { $0.isBot }))
        #expect(snapshot.history.count == 7)
    }
}
