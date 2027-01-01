import AppKit
import Foundation
import Testing
@testable import TokenPlanMonitorApp

@Suite struct M0_M21_Tests {
    @Test func m0Medium1ForcesLightOpenClawWithCircularBacking() {
        #expect(BrandAssetRegistry.assetFileName(for: "openclaw", dark: true, island: false) == "openclaw.png")
        #expect(BrandAssetRegistry.assetFileName(for: "openclaw", dark: true, island: true) == "openclaw.png")
        #expect(BrandAssetRegistry.assetFileName(for: "openclaw", dark: false, island: false) == "openclaw.png")
        #expect(BrandAssetRegistry.assetFileName(for: "hermes", dark: true, island: false) == "hermes_dark.png")
        #expect(BrandAssetRegistry.iconImage(for: "openclaw", dark: true, island: true) != nil)

        let size16 = BrandAssetRegistry.openclawBackingDiameter(forIconSize: 16)
        let size14 = BrandAssetRegistry.openclawBackingDiameter(forIconSize: 14)
        let size18 = BrandAssetRegistry.openclawBackingDiameter(forIconSize: 18)
        let size30 = BrandAssetRegistry.openclawBackingDiameter(forIconSize: 30)
        #expect(size16 >= 20 && size16 <= 24)
        #expect(size14 >= 20 && size14 <= 24)
        #expect(size18 >= 20 && size18 <= 24)
        #expect(size30 == 24)
        #expect(BrandAssetRegistry.openclawIconDiameter(forBackingDiameter: size16) == size16 * 0.80)

        for surface in ["#25262B", "#1E1F24", "#14161B"] {
            let ratio = OpenClawBackingTokens.backingContrast(over: RGBA(hex: surface))
            #expect(ratio >= 3.0, "M0 MEDIUM-1 contrast on \(surface): \(ratio)")
        }
        #expect(OpenClawBackingTokens.backingColor.alpha == 0.35)
        #expect(BrandAssetRegistry.baseIDs.count == 29)
        #expect(BrandAssetRegistry.darkPairIDs.count == 19)
    }

    @Test func m21CompactViewportContainsAllThreeQuotaBars() {
        #expect(CompactDetailsMetrics.viewportSize == CGSize(width: 480, height: 338))
        #expect(CompactDetailsMetrics.quotaBarCount == 3)
        #expect(CompactDetailsMetrics.barHeight == 64)
        #expect(CompactDetailsMetrics.barSpacing == 10)
        #expect(CompactDetailsMetrics.headerHeight == 52)
        let rects = CompactDetailsMetrics.quotaBarRects()
        #expect(rects.count == 3)
        let viewport = CGRect(origin: .zero, size: CompactDetailsMetrics.viewportSize)
        for (index, rect) in rects.enumerated() {
            #expect(NSContainsRect(viewport, rect), "quota bar \(index) must be fully contained")
            #expect(rect.minX >= 0)
            #expect(rect.minY >= CompactDetailsMetrics.headerHeight)
            #expect(rect.maxX <= viewport.maxX)
        }
        #expect(NSContainsRect(viewport, rects[0]))
        #expect(NSContainsRect(viewport, rects[1]))
        #expect(NSContainsRect(viewport, rects[2]))
        #expect(CompactDetailsMetrics.allQuotaBarsContained())
        #expect(CompactDetailsMetrics.remainingHeightInViewport() > 0)

        let stale = PreviewScenario.snapshot(variant: .compactStale)
        #expect(stale.isStale)
        #expect(stale.quotaWindows().count == 3)
        #expect(DashboardSnapshot.empty.quotaWindows().isEmpty)
    }

    @Test func m21RemovesInline28ptConnectAgentRowFromCompactDetails() throws {
        let macosAppDir = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        let compact = try String(
            contentsOf: macosAppDir.appendingPathComponent(
                "Sources/TokenPlanMonitorApp/CompactDetailsView.swift"
            ),
            encoding: .utf8
        )
        #expect(!compact.contains("接入 Agent"))
        #expect(!compact.contains("details_scroll"))
        #expect(!compact.contains("28.0"))
        #expect(compact.contains("QuotaBarView"))
        #expect(compact.contains("NSContainsRect"))
    }

    @MainActor
    @Test func previewExporterTenNamedArtifacts() {
        #expect(PreviewExporter.expectedFileNames.count == 10)
        #expect(Set(PreviewExporter.expectedFileNames).count == 10)
        #expect(PreviewExporter.expectedFileNames == [
            "m1_overview_dark_openclaw.png",
            "m1_overview_light_stale.png",
            "m1_compact_480x338_stale.png",
            "m1_settings_d51_vault_light.png",
            "m1_settings_d51_vault_dark.png",
            "m1_settings_d51_vault_hc_light.png",
            "m1_hookup_9cli_zcode_block_light.png",
            "m1_hookup_9cli_zcode_block_dark.png",
            "m1_island_r10d_r10e_dark.png",
            "m1_desktop_card_r10c_r10e_dark.png"
        ])
    }
}
