import AppKit
import CryptoKit
import SwiftUI

@MainActor
enum PreviewExporterM2 {
    static let expectedFileNames: [String] = [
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
        "m2_desktop_card_r12_dark.png",
        "m2_settings_agents_installed_light.png",
        "m2_settings_agents_installed_dark.png",
        "m2_settings_agents_hc_dark.png",
        "m2_hookup_zcode_blocked_light.png",
        "m2_hookup_zcode_blocked_dark.png"
    ]

    static func exportAll(to directory: URL, fixturePath: String? = nil) throws {
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let manifestURL = directory.appendingPathComponent("manifest.json")
        var previousHashes: [String: String] = [:]
        if let prevData = try? Data(contentsOf: manifestURL),
           let prevObj = try? JSONSerialization.jsonObject(with: prevData) as? [String: Any],
           let prevPreviews = prevObj["previews"] as? [[String: Any]]
        {
            for item in prevPreviews {
                if let file = item["file"] as? String, let sha = item["sha256"] as? String {
                    previousHashes[file] = sha
                }
            }
        }
        var entries: [[String: Any]] = []

        try exportOverviewGroup(to: directory, fixturePath: fixturePath, into: &entries)
        try exportTokensAndPaletteGroup(to: directory, fixturePath: fixturePath, into: &entries)
        try exportRemoteAndIslandGroup(to: directory, into: &entries)
        try exportDesktopCardGroup(to: directory, into: &entries)
        try exportSettingsAgentsGroup(to: directory, into: &entries)
        try exportHookupBlockedGroup(to: directory, into: &entries)

        let changedPngs: [String]
        if previousHashes.isEmpty {
            changedPngs = expectedFileNames
        } else {
            changedPngs = entries.compactMap { entry in
                guard let file = entry["file"] as? String, let sha = entry["sha256"] as? String else { return nil }
                return previousHashes[file] == sha ? nil : file
            }
        }

        let manifest: [String: Any] = [
            "phase": "Phase M2 Commit 4",
            "abi_version": FFIBridge.expectedABIVersion,
            "generated_at": ISO8601DateFormatter().string(from: Date()),
            "preview_count": entries.count,
            "changed_pngs": changedPngs,
            "previews": entries
        ]
        let data = try JSONSerialization.data(
            withJSONObject: manifest,
            options: [.prettyPrinted, .sortedKeys]
        )
        try data.write(to: manifestURL)
    }

    private static func exportOverviewGroup(
        to directory: URL,
        fixturePath: String?,
        into entries: inout [[String: Any]]
    ) throws {
        let lightSnap = PreviewM2Fixtures.overviewBentoSnapshot(palette: .blue, fixturePath: fixturePath)
        let darkSnap = PreviewM2Fixtures.overviewBentoSnapshot(palette: .blue, fixturePath: fixturePath)
        let ultrawideSnap = PreviewM2Fixtures.overviewUltrawideSnapshot()

        try append(
            directory: directory, fileName: "m2_overview_bento_light.png",
            view: MainWindowView(snapshot: lightSnap, abiVersion: FFIBridge.expectedABIVersion, previewMode: true, initialPage: .overview)
                .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardLight))
                .environment(\.colorScheme, .light)
                .environment(\.tpmPreviewRendering, true),
            size: CGSize(width: 960, height: 860), scale: 2, opaque: true, mode: "standardLight", into: &entries
        )
        try append(
            directory: directory, fileName: "m2_overview_bento_dark.png",
            view: MainWindowView(snapshot: darkSnap, abiVersion: FFIBridge.expectedABIVersion, previewMode: true, initialPage: .overview)
                .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark))
                .environment(\.colorScheme, .dark)
                .environment(\.tpmPreviewRendering, true),
            size: CGSize(width: 960, height: 860), scale: 2, opaque: true, mode: "standardDark", into: &entries
        )
        try append(
            directory: directory, fileName: "m2_overview_ultrawide_1440_dark.png",
            view: MainWindowView(snapshot: ultrawideSnap, abiVersion: FFIBridge.expectedABIVersion, previewMode: true, initialPage: .overview)
                .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark))
                .environment(\.colorScheme, .dark)
                .environment(\.tpmPreviewRendering, true),
            size: CGSize(width: 1440, height: 1080), scale: 2, opaque: true, mode: "standardDark", into: &entries
        )
    }

    private static func exportTokensAndPaletteGroup(
        to directory: URL,
        fixturePath: String?,
        into entries: inout [[String: Any]]
    ) throws {
        let tokBlue = PreviewM2Fixtures.tokensBentoSnapshot(palette: .blue)
        try append(
            directory: directory, fileName: "m2_tokens_bento_wide_1280_light.png",
            view: MainWindowView(snapshot: tokBlue, abiVersion: FFIBridge.expectedABIVersion, previewMode: true, initialPage: .tokens)
                .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardLight))
                .environment(\.colorScheme, .light)
                .environment(\.tpmPreviewRendering, true)
                .environment(\.tpmPreviewExpandHeatmap, true),
            size: CGSize(width: 1280, height: 860), scale: 2, opaque: true, mode: "standardLight", into: &entries
        )
        try append(
            directory: directory, fileName: "m2_tokens_bento_wide_1280_dark.png",
            view: MainWindowView(snapshot: tokBlue, abiVersion: FFIBridge.expectedABIVersion, previewMode: true, initialPage: .tokens)
                .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark))
                .environment(\.colorScheme, .dark)
                .environment(\.tpmPreviewRendering, true)
                .environment(\.tpmPreviewExpandHeatmap, true),
            size: CGSize(width: 1280, height: 860), scale: 2, opaque: true, mode: "standardDark", into: &entries
        )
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

        let paletteSpecs: [(String, DashboardPaletteKind, TPMThemeMode, ColorScheme)] = [
            ("m2_palette_indigo_light.png", .indigo, .standardLight, .light),
            ("m2_palette_teal_light.png", .teal, .standardLight, .light),
            ("m2_palette_hc_light.png", .hc, .hcLight, .light),
            ("m2_palette_hc_dark.png", .hc, .hcDark, .dark)
        ]
        for (fileName, palette, mode, scheme) in paletteSpecs {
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
        for (fileName, mode, scheme) in rtSpecs {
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
        into entries: inout [[String: Any]]
    ) throws {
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

        let colSnap = PreviewM2Fixtures.islandCollapsedSnapshot()
        try append(
            directory: directory, fileName: "m2_island_collapsed_r12_dark.png",
            view: IslandFloatingCapsuleView(snapshot: colSnap)
                .padding(16)
                .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark))
                .environment(\.colorScheme, .dark),
            size: CGSize(width: 252, height: 66), scale: 2, opaque: false, mode: "obsidianDark", into: &entries
        )

        let expSnap = PreviewM2Fixtures.islandExpandedSnapshot()
        try append(
            directory: directory, fileName: "m2_island_expanded_r12_dark.png",
            view: IslandView(snapshot: expSnap, forceStaticPhases: true)
                .padding(16)
                .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark))
                .environment(\.colorScheme, .dark),
            size: CGSize(
                width: IslandGridMetrics.expandedWidth + 32,
                height: IslandGridMetrics.expandedHeight + 32
            ),
            scale: 2, opaque: false, mode: "obsidianDark", into: &entries
        )
    }

    private static func exportDesktopCardGroup(
        to directory: URL,
        into entries: inout [[String: Any]]
    ) throws {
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
        into entries: inout [[String: Any]]
    ) throws {
        let specs: [(String, DashboardPaletteKind, TPMThemeMode, ColorScheme)] = [
            ("m2_settings_agents_installed_light.png", .blue, .standardLight, .light),
            ("m2_settings_agents_installed_dark.png", .blue, .standardDark, .dark),
            ("m2_settings_agents_hc_dark.png", .hc, .hcDark, .dark)
        ]
        for (fileName, palette, mode, scheme) in specs {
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
        into entries: inout [[String: Any]]
    ) throws {
        let snap = PreviewM2Fixtures.hookupBlockedSnapshot()
        let specs: [(String, TPMThemeMode, ColorScheme)] = [
            ("m2_hookup_zcode_blocked_light.png", .standardLight, .light),
            ("m2_hookup_zcode_blocked_dark.png", .standardDark, .dark)
        ]
        for (fileName, mode, scheme) in specs {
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
        into entries: inout [[String: Any]]
    ) throws {
        let (cgImage, data) = try PreviewExporter.renderPNG(
            view, size: size, scale: scale, opaque: opaque, fileName: fileName
        )
        try data.write(to: directory.appendingPathComponent(fileName))
        let digest = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
        entries.append([
            "file": fileName,
            "bytes": data.count,
            "sha256": digest,
            "width": cgImage.width,
            "height": cgImage.height,
            "scale": Int(scale),
            "mode": mode
        ])
    }
}
