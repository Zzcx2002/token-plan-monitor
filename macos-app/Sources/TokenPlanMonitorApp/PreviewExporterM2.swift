import AppKit
import CryptoKit
import SwiftUI

@MainActor
enum PreviewExporterM2 {
    nonisolated static let expectedFileNames: [String] = [
        "m2_overview_bento_light.png",
        "m2_overview_bento_dark.png",
        "m2_overview_ultrawide_1440_dark.png",
        "m2_tokens_bento_wide_1280_light.png",
        "m2_tokens_bento_wide_1280_dark.png",
        "m2_tokens_narrow_700_dark.png",
        "m2_palette_indigo_light.png",
        "m2_palette_teal_light.png",
        "m2_palette_hc_light.png",
        "m2_palette_hc_dark.png",
        "m2_rt_light.png",
        "m2_rt_dark.png",
        "m2_overview_remote_and_d62_dark.png",
        "m2_island_collapsed_r12_dark.png",
        "m2_island_expanded_r12_dark.png",
        "m2_island_notch_dormant_dark.png",
        "m2_island_notch_compact_r12_dark.png",
        "m2_island_notch_expanded_empty_dark.png",
        "m2_desktop_card_r12_dark.png",
        "m2_settings_agents_installed_light.png",
        "m2_settings_agents_installed_dark.png",
        "m2_settings_agents_hc_dark.png",
        "m2_hookup_zcode_blocked_light.png",
        "m2_hookup_zcode_blocked_dark.png"
    ]

    nonisolated static let commit5ChangedFileNames: [String] = [
        "m2_island_notch_dormant_dark.png",
        "m2_island_notch_compact_r12_dark.png",
        "m2_island_notch_expanded_empty_dark.png",
        "m2_island_expanded_r12_dark.png",
        "m2_island_collapsed_r12_dark.png",
        "m2_overview_bento_light.png",
        "m2_overview_bento_dark.png",
        "m2_rt_light.png",
        "m2_rt_dark.png"
    ]

    nonisolated static let waveH1ChangedFileNames: [String] = PreviewExporterH1.expectedFileNames

    nonisolated static let mbaNotchMetrics = ScreenNotchMetrics(
        hasNotch: true,
        notchWidth: 179.0,
        notchHeight: 32.0,
        screenFrame: CGRect(x: 0, y: 0, width: 1470.0, height: 956.0)
    )

    static func exportAll(to directory: URL, fixturePath: String? = nil, diffOnly: Bool = false) throws {
        try PreviewDeterministicClock.withFixedClock {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            let manifestURL = directory.appendingPathComponent("manifest.json")
            let targetSet: Set<String>? = diffOnly ? Set(waveH1ChangedFileNames) : nil
            var entriesByFile: [String: [String: Any]] = [:]

            func shouldRender(_ fileName: String) -> Bool {
                guard let targetSet else { return true }
                if targetSet.contains(fileName) { return true }
                return !FileManager.default.fileExists(atPath: directory.appendingPathComponent(fileName).path)
            }

            try exportOverviewGroup(to: directory, fixturePath: fixturePath, shouldRender: shouldRender, into: &entriesByFile)
            try exportTokensAndPaletteGroup(to: directory, fixturePath: fixturePath, shouldRender: shouldRender, into: &entriesByFile)
            try exportRemoteAndIslandGroup(to: directory, shouldRender: shouldRender, into: &entriesByFile)
            try exportDesktopCardGroup(to: directory, shouldRender: shouldRender, into: &entriesByFile)
            try exportSettingsAgentsGroup(to: directory, shouldRender: shouldRender, into: &entriesByFile)
            try exportHookupBlockedGroup(to: directory, shouldRender: shouldRender, into: &entriesByFile)
            try PreviewExporterH1.exportAll(to: directory, shouldRender: shouldRender, into: &entriesByFile)

            let allFiles = expectedFileNames + waveH1ChangedFileNames
            var entries: [[String: Any]] = []
            for fileName in allFiles {
                if let entry = entriesByFile[fileName] {
                    entries.append(entry)
                } else {
                    entries.append(try existingEntry(directory: directory, fileName: fileName))
                }
            }

            let manifest: [String: Any] = [
                "phase": "Wave H1 Stage 3 (macOS)",
                "abi_version": FFIBridge.expectedABIVersion,
                "generated_at": PreviewDeterministicClock.iso8601String(),
                "preview_count": entries.count,
                "changed_pngs": waveH1ChangedFileNames,
                "previews": entries
            ]
            let data = try JSONSerialization.data(
                withJSONObject: manifest,
                options: [.prettyPrinted, .sortedKeys]
            )
            try data.write(to: manifestURL)
        }
    }

    private static func existingEntry(directory: URL, fileName: String) throws -> [String: Any] {
        let url = directory.appendingPathComponent(fileName)
        let data = try Data(contentsOf: url)
        let digest = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
        var width = 0
        var height = 0
        if let image = NSImage(data: data),
           let rep = image.representations.first
        {
            width = rep.pixelsWide
            height = rep.pixelsHigh
        }
        return [
            "file": fileName,
            "bytes": data.count,
            "sha256": digest,
            "width": width,
            "height": height,
            "scale": fileName.contains("desktop_card") ? 3 : 2,
            "mode": "preserved"
        ]
    }

    private static func exportOverviewGroup(
        to directory: URL,
        fixturePath: String?,
        shouldRender: (String) -> Bool,
        into entries: inout [String: [String: Any]]
    ) throws {
        if shouldRender("m2_overview_bento_light.png") {
            let lightSnap = PreviewM2Fixtures.overviewBentoSnapshot(palette: .blue, fixturePath: fixturePath)
            try append(
                directory: directory, fileName: "m2_overview_bento_light.png",
                view: MainWindowView(snapshot: lightSnap, abiVersion: FFIBridge.expectedABIVersion, previewMode: true, initialPage: .overview)
                    .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardLight))
                    .environment(\.colorScheme, .light)
                    .environment(\.tpmPreviewRendering, true),
                size: CGSize(width: 960, height: 860), scale: 2, opaque: true, mode: "standardLight", into: &entries
            )
        }
        if shouldRender("m2_overview_bento_dark.png") {
            let darkSnap = PreviewM2Fixtures.overviewBentoSnapshot(palette: .blue, fixturePath: fixturePath)
            try append(
                directory: directory, fileName: "m2_overview_bento_dark.png",
                view: MainWindowView(snapshot: darkSnap, abiVersion: FFIBridge.expectedABIVersion, previewMode: true, initialPage: .overview)
                    .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark))
                    .environment(\.colorScheme, .dark)
                    .environment(\.tpmPreviewRendering, true),
                size: CGSize(width: 960, height: 860), scale: 2, opaque: true, mode: "standardDark", into: &entries
            )
        }
        if shouldRender("m2_overview_ultrawide_1440_dark.png") {
            let ultrawideSnap = PreviewM2Fixtures.overviewUltrawideSnapshot()
            try append(
                directory: directory, fileName: "m2_overview_ultrawide_1440_dark.png",
                view: MainWindowView(snapshot: ultrawideSnap, abiVersion: FFIBridge.expectedABIVersion, previewMode: true, initialPage: .overview)
                    .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark))
                    .environment(\.colorScheme, .dark)
                    .environment(\.tpmPreviewRendering, true),
                size: CGSize(width: 1440, height: 1080), scale: 2, opaque: true, mode: "standardDark", into: &entries
            )
        }
    }

    private static func exportTokensAndPaletteGroup(
        to directory: URL,
        fixturePath: String?,
        shouldRender: (String) -> Bool,
        into entries: inout [String: [String: Any]]
    ) throws {
        let tokBlue = PreviewM2Fixtures.tokensBentoSnapshot(palette: .blue)
        if shouldRender("m2_tokens_bento_wide_1280_light.png") {
            try append(
                directory: directory, fileName: "m2_tokens_bento_wide_1280_light.png",
                view: MainWindowView(snapshot: tokBlue, abiVersion: FFIBridge.expectedABIVersion, previewMode: true, initialPage: .tokens)
                    .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardLight))
                    .environment(\.colorScheme, .light)
                    .environment(\.tpmPreviewRendering, true)
                    .environment(\.tpmPreviewExpandHeatmap, true),
                size: CGSize(width: 1280, height: 860), scale: 2, opaque: true, mode: "standardLight", into: &entries
            )
        }
        if shouldRender("m2_tokens_bento_wide_1280_dark.png") {
            try append(
                directory: directory, fileName: "m2_tokens_bento_wide_1280_dark.png",
                view: MainWindowView(snapshot: tokBlue, abiVersion: FFIBridge.expectedABIVersion, previewMode: true, initialPage: .tokens)
                    .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark))
                    .environment(\.colorScheme, .dark)
                    .environment(\.tpmPreviewRendering, true)
                    .environment(\.tpmPreviewExpandHeatmap, true),
                size: CGSize(width: 1280, height: 860), scale: 2, opaque: true, mode: "standardDark", into: &entries
            )
        }
        if shouldRender("m2_tokens_narrow_700_dark.png") {
            try append(
                directory: directory, fileName: "m2_tokens_narrow_700_dark.png",
                view: MainWindowView(
                    snapshot: tokBlue, abiVersion: FFIBridge.expectedABIVersion,
                    previewMode: true, initialPage: .tokens, previewSidebarCollapsed: true
                )
                .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark))
                .environment(\.colorScheme, .dark)
                .environment(\.tpmPreviewRendering, true)
                .environment(\.tpmPreviewExpandHeatmap, true),
                size: CGSize(width: 700, height: 920), scale: 2, opaque: true, mode: "standardDark", into: &entries
            )
        }

        let paletteSpecs: [(String, DashboardPaletteKind, TPMThemeMode, ColorScheme)] = [
            ("m2_palette_indigo_light.png", .indigo, .standardLight, .light),
            ("m2_palette_teal_light.png", .teal, .standardLight, .light),
            ("m2_palette_hc_light.png", .hc, .hcLight, .light),
            ("m2_palette_hc_dark.png", .hc, .hcDark, .dark)
        ]
        for (fileName, palette, mode, scheme) in paletteSpecs where shouldRender(fileName) {
            let snap = PreviewM2Fixtures.overviewBentoSnapshot(palette: palette, fixturePath: fixturePath)
            let height: CGFloat = palette == .hc ? 900 : 860
            try append(
                directory: directory, fileName: fileName,
                view: MainWindowView(snapshot: snap, abiVersion: FFIBridge.expectedABIVersion, previewMode: true, initialPage: .overview)
                    .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: mode))
                    .environment(\.colorScheme, scheme)
                    .environment(\.tpmPreviewRendering, true),
                size: CGSize(width: 960, height: height), scale: 2, opaque: true, mode: mode.displayName, into: &entries
            )
        }

        let rtSpecs: [(String, TPMThemeMode, ColorScheme)] = [
            ("m2_rt_light.png", .standardLight, .light),
            ("m2_rt_dark.png", .standardDark, .dark)
        ]
        for (fileName, mode, scheme) in rtSpecs where shouldRender(fileName) {
            let snap = PreviewM2Fixtures.overviewBentoSnapshot(palette: .blue, fixturePath: fixturePath)
            try append(
                directory: directory, fileName: fileName,
                view: MainWindowView(snapshot: snap, abiVersion: FFIBridge.expectedABIVersion, previewMode: true, initialPage: .overview)
                    .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: mode, reduceTransparency: true))
                    .environment(\.colorScheme, scheme)
                    .environment(\.tpmPreviewRendering, true),
                size: CGSize(width: 960, height: 860), scale: 2, opaque: true, mode: "\(mode.displayName)-RT", into: &entries
            )
        }
    }

    private static func exportRemoteAndIslandGroup(
        to directory: URL,
        shouldRender: (String) -> Bool,
        into entries: inout [String: [String: Any]]
    ) throws {
        if shouldRender("m2_overview_remote_and_d62_dark.png") {
            let remoteSnap = PreviewM2Fixtures.remoteAndD62Snapshot()
            try append(
                directory: directory, fileName: "m2_overview_remote_and_d62_dark.png",
                view: MainWindowView(snapshot: remoteSnap, abiVersion: FFIBridge.expectedABIVersion, previewMode: true, initialPage: .overview)
                    .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark))
                    .environment(\.colorScheme, .dark)
                    .environment(\.tpmPreviewRendering, true)
                    .environment(\.tpmPreviewTooltipHost, PreviewM2Fixtures.remoteHostSample),
                size: CGSize(width: 960, height: 1140), scale: 2, opaque: true, mode: "standardDark", into: &entries
            )
        }

        if shouldRender("m2_island_collapsed_r12_dark.png") {
            let colSnap = PreviewM2Fixtures.islandCollapsedSnapshot()
            try append(
                directory: directory, fileName: "m2_island_collapsed_r12_dark.png",
                view: IslandFloatingCapsuleView(snapshot: colSnap)
                    .padding(16)
                    .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark))
                    .environment(\.colorScheme, .dark),
                size: CGSize(width: 252, height: 66), scale: 2, opaque: false, mode: "obsidianDark", into: &entries
            )
        }

        if shouldRender("m2_island_expanded_r12_dark.png") {
            let expSnap = PreviewM2Fixtures.islandExpandedSnapshot()
            let expH = IslandExpandedMetrics.totalHeight(for: expSnap, hasNotch: true, notchHeight: mbaNotchMetrics.notchHeight)
            try append(
                directory: directory, fileName: "m2_island_expanded_r12_dark.png",
                view: IslandView(snapshot: expSnap, hasNotch: true, notchHeight: mbaNotchMetrics.notchHeight, forceStaticPhases: true, drawShadowInView: true)
                    .padding(.horizontal, 24)
                    .padding(.bottom, 32)
                    .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark))
                    .environment(\.colorScheme, .dark),
                size: CGSize(width: IslandExpandedMetrics.width + 48, height: expH + 32),
                scale: 2, opaque: false, mode: "obsidianDark", into: &entries
            )
        }

        if shouldRender("m2_island_notch_dormant_dark.png") {
            try append(
                directory: directory, fileName: "m2_island_notch_dormant_dark.png",
                view: IslandNotchDormantView(
                    notchWidth: mbaNotchMetrics.notchWidth,
                    notchHeight: mbaNotchMetrics.notchHeight,
                    includeHitSlop: false
                ),
                size: CGSize(width: mbaNotchMetrics.notchWidth, height: mbaNotchMetrics.notchHeight),
                scale: 2, opaque: false, mode: "obsidianDark", into: &entries
            )
        }

        if shouldRender("m2_island_notch_compact_r12_dark.png") {
            let colSnap = PreviewM2Fixtures.islandCollapsedSnapshot()
            let pres = IslandCompactMetrics.resolve(snapshot: colSnap)
            let size = IslandCompactMetrics.compactSize(notch: mbaNotchMetrics, wingWidth: pres.wingWidth)
            try append(
                directory: directory, fileName: "m2_island_notch_compact_r12_dark.png",
                view: IslandNotchCompactView(snapshot: colSnap, notch: mbaNotchMetrics, forceStaticPhases: true)
                    .padding(.horizontal, 16)
                    .padding(.bottom, 16)
                    .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark))
                    .environment(\.colorScheme, .dark),
                size: CGSize(width: size.width + 32, height: size.height + 16),
                scale: 2, opaque: false, mode: "obsidianDark", into: &entries
            )
        }

        if shouldRender("m2_island_notch_expanded_empty_dark.png") {
            let emptyH = IslandExpandedMetrics.totalHeight(for: .empty, hasNotch: true, notchHeight: mbaNotchMetrics.notchHeight)
            try append(
                directory: directory, fileName: "m2_island_notch_expanded_empty_dark.png",
                view: IslandView(snapshot: .empty, hasNotch: true, notchHeight: mbaNotchMetrics.notchHeight, forceStaticPhases: true, drawShadowInView: true)
                    .padding(.horizontal, 24)
                    .padding(.bottom, 32)
                    .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark))
                    .environment(\.colorScheme, .dark),
                size: CGSize(width: IslandExpandedMetrics.width + 48, height: emptyH + 32),
                scale: 2, opaque: false, mode: "obsidianDark", into: &entries
            )
        }
    }

    private static func exportDesktopCardGroup(
        to directory: URL,
        shouldRender: (String) -> Bool,
        into entries: inout [String: [String: Any]]
    ) throws {
        guard shouldRender("m2_desktop_card_r12_dark.png") else { return }
        let cardSnap = PreviewM2Fixtures.desktopCardSnapshot()
        try append(
            directory: directory, fileName: "m2_desktop_card_r12_dark.png",
            view: DesktopCardView(snapshot: cardSnap, forceStaticPhases: true)
                .padding(8)
                .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark, reduceTransparency: true))
                .environment(\.colorScheme, .dark)
                .environment(\.tpmPreviewRendering, true),
            size: CGSize(width: DesktopCardMetrics.width + 16, height: DesktopCardMetrics.height + 16),
            scale: 3, opaque: false, mode: "standardDark", into: &entries
        )
    }

    private static func exportSettingsAgentsGroup(
        to directory: URL,
        shouldRender: (String) -> Bool,
        into entries: inout [String: [String: Any]]
    ) throws {
        let specs: [(String, DashboardPaletteKind, TPMThemeMode, ColorScheme)] = [
            ("m2_settings_agents_installed_light.png", .blue, .standardLight, .light),
            ("m2_settings_agents_installed_dark.png", .blue, .standardDark, .dark),
            ("m2_settings_agents_hc_dark.png", .hc, .hcDark, .dark)
        ]
        for (fileName, palette, mode, scheme) in specs where shouldRender(fileName) {
            let snap = PreviewM2Fixtures.settingsAgentsSnapshot(palette: palette)
            try append(
                directory: directory, fileName: fileName,
                view: SettingsWindowView(initialTab: .agentMonitor, previewMode: true, snapshot: snap)
                    .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: mode))
                    .environment(\.colorScheme, scheme)
                    .environment(\.tpmPreviewRendering, true),
                size: CGSize(width: SettingsWindowMetrics.defaultWidth, height: 760),
                scale: 2, opaque: true, mode: mode.displayName, into: &entries
            )
        }
    }

    private static func exportHookupBlockedGroup(
        to directory: URL,
        shouldRender: (String) -> Bool,
        into entries: inout [String: [String: Any]]
    ) throws {
        let snap = PreviewM2Fixtures.hookupBlockedSnapshot()
        let specs: [(String, TPMThemeMode, ColorScheme)] = [
            ("m2_hookup_zcode_blocked_light.png", .standardLight, .light),
            ("m2_hookup_zcode_blocked_dark.png", .standardDark, .dark)
        ]
        for (fileName, mode, scheme) in specs where shouldRender(fileName) {
            let nav = AppNavigationState(selectedPage: .hookup, selectedPalette: .blue, selectedDensity: .bento)
            nav.preselectedHookupClis = PreviewM2Fixtures.hookupDetectedClis
            try append(
                directory: directory, fileName: fileName,
                view: MainWindowView(
                    snapshot: snap, abiVersion: FFIBridge.expectedABIVersion,
                    previewMode: true, initialPage: .hookup, navState: nav
                )
                .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: mode))
                .environment(\.colorScheme, scheme)
                .environment(\.tpmPreviewRendering, true),
                size: CGSize(width: 1100, height: 900),
                scale: 2, opaque: true, mode: mode.displayName, into: &entries
            )
        }
    }

    private static func append<V: View>(
        directory: URL,
        fileName: String,
        view: V,
        size: CGSize,
        scale: CGFloat,
        opaque: Bool,
        mode: String,
        into entries: inout [String: [String: Any]]
    ) throws {
        let (cgImage, data) = try PreviewExporter.renderPNG(
            view, size: size, scale: scale, opaque: opaque, fileName: fileName
        )
        try data.write(to: directory.appendingPathComponent(fileName))
        let digest = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
        entries[fileName] = [
            "file": fileName,
            "bytes": data.count,
            "sha256": digest,
            "width": cgImage.width,
            "height": cgImage.height,
            "scale": Int(scale),
            "mode": mode
        ]
    }
}
