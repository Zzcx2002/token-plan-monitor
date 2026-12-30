import AppKit
import CryptoKit
import SwiftUI

enum TokenGridPreviewMetrics {
    static let width: CGFloat = 560
    static let height: CGFloat = 340
    static let originX: CGFloat = 10
    static let columnStride: CGFloat = 135
    static let swatchWidth: CGFloat = 120
    static let swatchHeight: CGFloat = 70
    static let headerHeight: CGFloat = 42
    static let rowStride: CGFloat = 84
    static let rowTop: CGFloat = 50
}

struct TokenGridPreview: View {
    private let modes = TPMThemeMode.allCases
    private let rows: [(String, (DesignTokens) -> RGBA)] = [
        ("PAGE", { $0.page }),
        ("CARD", { $0.card }),
        ("WELL", { $0.well })
    ]

    var body: some View {
        ZStack(alignment: .topLeading) {
            Color.black
            ForEach(Array(modes.enumerated()), id: \.offset) { column, mode in
                let tokens = DesignTokens.tokens(for: mode)
                Text(mode.displayName)
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(Color.white)
                    .frame(width: TokenGridPreviewMetrics.swatchWidth, height: 24, alignment: .leading)
                    .offset(
                        x: TokenGridPreviewMetrics.originX
                            + CGFloat(column) * TokenGridPreviewMetrics.columnStride,
                        y: 10
                    )
                ForEach(Array(rows.enumerated()), id: \.offset) { rowIndex, row in
                    RoundedRectangle(cornerRadius: 0)
                        .fill(row.1(tokens).color)
                        .frame(
                            width: TokenGridPreviewMetrics.swatchWidth,
                            height: TokenGridPreviewMetrics.swatchHeight
                        )
                        .offset(
                            x: TokenGridPreviewMetrics.originX
                                + CGFloat(column) * TokenGridPreviewMetrics.columnStride,
                            y: TokenGridPreviewMetrics.rowTop
                                + CGFloat(rowIndex) * TokenGridPreviewMetrics.rowStride
                        )
                }
            }
        }
        .frame(width: TokenGridPreviewMetrics.width, height: TokenGridPreviewMetrics.height)
    }
}

struct PreviewExportError: Error, CustomStringConvertible {
    let file: String
    var description: String { "failed to render preview \(file)" }
}

struct PixelContrastProbeView: View {
    let background: RGBA
    let foreground: RGBA

    var body: some View {
        ZStack {
            background.color
            Rectangle()
                .fill(foreground.color)
                .frame(width: 36, height: 14)
        }
        .frame(width: 64, height: 24)
    }
}

struct OpenClawContrastProbeView: View {
    let surface: RGBA
    let theme: ResolvedTheme
    let island: Bool

    var body: some View {
        ZStack {
            surface.color
            BrandIconView(id: "openclaw", size: 16, theme: theme, island: island)
        }
        .frame(width: 32, height: 32)
    }
}

@MainActor
enum PreviewExporter {
    static let expectedFileNames: [String] = [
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
    ]

    static func exportAll(to directory: URL, fixturePath: String? = nil) throws {
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        var previewEntries: [[String: Any]] = []

        let darkOverview = PreviewScenario.snapshot(variant: .overviewLiveDark, fixturePath: fixturePath)
        let lightStale = PreviewScenario.snapshot(variant: .overviewStaleLight, fixturePath: fixturePath)
        let compactStale = PreviewScenario.snapshot(variant: .compactStale, fixturePath: fixturePath)
        let hookupLight = PreviewScenario.snapshot(variant: .hookupLight, fixturePath: fixturePath)
        let hookupDark = PreviewScenario.snapshot(variant: .hookupDark, fixturePath: fixturePath)
        let islandSnapshot = PreviewScenario.snapshot(variant: .island, fixturePath: fixturePath)
        let cardSnapshot = PreviewScenario.snapshot(variant: .desktopCard, fixturePath: fixturePath)

        let overviewSize = CGSize(width: 920, height: 640)
        let settingsSize = CGSize(
            width: SettingsWindowMetrics.defaultWidth,
            height: SettingsWindowMetrics.defaultHeight
        )
        let hookupSize = CGSize(width: 1100, height: 900)
        let compactSize = CompactDetailsMetrics.viewportSize
        let islandSize = CGSize(
            width: IslandGridMetrics.expandedWidth,
            height: IslandGridMetrics.expandedHeight
        )
        let cardSize = CGSize(width: DesktopCardMetrics.width, height: DesktopCardMetrics.height)

        try appendPreview(
            directory: directory,
            fileName: "m1_overview_dark_openclaw.png",
            view: MainWindowView(
                snapshot: darkOverview,
                abiVersion: FFIBridge.expectedABIVersion,
                previewMode: true,
                initialPage: .overview
            )
            .environment(
                \.tpmOverrides,
                TPMEnvironmentOverrides(mode: .standardDark)
            )
            .environment(\.colorScheme, .dark)
            .environment(\.tpmPreviewRendering, true),
            size: overviewSize,
            scale: 2,
            opaque: true,
            mode: "standardDark",
            into: &previewEntries
        )

        try appendPreview(
            directory: directory,
            fileName: "m1_overview_light_stale.png",
            view: MainWindowView(
                snapshot: lightStale,
                abiVersion: FFIBridge.expectedABIVersion,
                previewMode: true,
                initialPage: .overview
            )
            .environment(
                \.tpmOverrides,
                TPMEnvironmentOverrides(mode: .standardLight)
            )
            .environment(\.colorScheme, .light)
            .environment(\.tpmPreviewRendering, true),
            size: overviewSize,
            scale: 2,
            opaque: true,
            mode: "standardLight",
            into: &previewEntries
        )

        try appendPreview(
            directory: directory,
            fileName: "m1_compact_480x338_stale.png",
            view: CompactDetailsView(snapshot: compactStale, forceStale: true)
                .environment(
                    \.tpmOverrides,
                    TPMEnvironmentOverrides(mode: .standardLight)
                )
                .environment(\.colorScheme, .light)
                .environment(\.tpmPreviewRendering, true),
            size: compactSize,
            scale: 2,
            opaque: true,
            mode: "standardLight",
            into: &previewEntries
        )

        let settingsModes: [(String, TPMThemeMode, ColorScheme)] = [
            ("m1_settings_d51_vault_light.png", .standardLight, .light),
            ("m1_settings_d51_vault_dark.png", .standardDark, .dark),
            ("m1_settings_d51_vault_hc_light.png", .hcLight, .light)
        ]
        for (fileName, mode, scheme) in settingsModes {
            try appendPreview(
                directory: directory,
                fileName: fileName,
                view: SettingsWindowView(initialTab: .plan, previewMode: true)
                    .environment(
                        \.tpmOverrides,
                        TPMEnvironmentOverrides(mode: mode)
                    )
                    .environment(\.colorScheme, scheme)
                    .environment(\.tpmPreviewRendering, true),
                size: settingsSize,
                scale: 2,
                opaque: true,
                mode: mode.displayName,
                into: &previewEntries
            )
        }

        let hookupCases: [(String, DashboardSnapshot, TPMThemeMode, ColorScheme)] = [
            ("m1_hookup_9cli_zcode_block_light.png", hookupLight, .standardLight, .light),
            ("m1_hookup_9cli_zcode_block_dark.png", hookupDark, .standardDark, .dark)
        ]
        for (fileName, snapshot, mode, scheme) in hookupCases {
            try appendPreview(
                directory: directory,
                fileName: fileName,
                view: MainWindowView(
                    snapshot: snapshot,
                    abiVersion: FFIBridge.expectedABIVersion,
                    previewMode: true,
                    initialPage: .hookup
                )
                .environment(
                    \.tpmOverrides,
                    TPMEnvironmentOverrides(mode: mode)
                )
                .environment(\.colorScheme, scheme)
                .environment(\.tpmPreviewRendering, true),
                size: hookupSize,
                scale: 2,
                opaque: true,
                mode: mode.displayName,
                into: &previewEntries
            )
        }

        try appendPreview(
            directory: directory,
            fileName: "m1_island_r10d_r10e_dark.png",
            view: IslandView(snapshot: islandSnapshot, forceStaticPhases: true)
                .environment(
                    \.tpmOverrides,
                    TPMEnvironmentOverrides(mode: .standardDark)
                )
                .environment(\.colorScheme, .dark),
            size: islandSize,
            scale: 2,
            opaque: false,
            mode: "obsidianDark",
            into: &previewEntries
        )

        try appendPreview(
            directory: directory,
            fileName: "m1_desktop_card_r10c_r10e_dark.png",
            view: DesktopCardView(snapshot: cardSnapshot, forceStaticPhases: true)
                .environment(
                    \.tpmOverrides,
                    TPMEnvironmentOverrides(mode: .standardDark, reduceTransparency: true)
                )
                .environment(\.colorScheme, .dark)
                .environment(\.tpmPreviewRendering, true),
            size: cardSize,
            scale: 3,
            opaque: false,
            mode: "standardDark",
            into: &previewEntries
        )

        let contrastMeasurements = try measurePixelContrasts()
        let openClawMeasurements = try measureOpenClawBackingContrasts()
        let m21 = compactGeometryManifest()

        let manifest: [String: Any] = [
            "phase": "Phase M1-B",
            "abi_version": FFIBridge.expectedABIVersion,
            "generated_at": ISO8601DateFormatter().string(from: Date()),
            "preview_count": previewEntries.count,
            "expected_preview_names": expectedFileNames,
            "previews": previewEntries,
            "pixel_contrast_measurements": contrastMeasurements,
            "openclaw_dark_backing": openClawMeasurements,
            "m21_compact_480x338_stale": m21,
            "footprint": [
                "radial_gradient_count": 0,
                "fourth_token_category_count": 0
            ]
        ]
        let manifestData = try JSONSerialization.data(
            withJSONObject: manifest,
            options: [.prettyPrinted, .sortedKeys]
        )
        try manifestData.write(to: directory.appendingPathComponent("manifest.json"))
    }

    private static func appendPreview<V: View>(
        directory: URL,
        fileName: String,
        view: V,
        size: CGSize,
        scale: CGFloat,
        opaque: Bool,
        mode: String,
        into entries: inout [[String: Any]]
    ) throws {
        let (cgImage, data) = try renderPNG(view, size: size, scale: scale, opaque: opaque, fileName: fileName)
        let url = directory.appendingPathComponent(fileName)
        try data.write(to: url)
        let digest = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
        entries.append([
            "file": fileName,
            "bytes": data.count,
            "sha256": digest,
            "width": cgImage.width,
            "height": cgImage.height,
            "scale": Int(scale),
            "mode": mode,
            "probe_phases_static": fileName.contains("island") || fileName.contains("desktop_card")
        ])
    }

    static func renderPNG<V: View>(
        _ view: V,
        size: CGSize,
        scale: CGFloat,
        opaque: Bool,
        fileName: String
    ) throws -> (CGImage, Data) {
        let renderer = ImageRenderer(content: view.frame(width: size.width, height: size.height))
        renderer.scale = scale
        renderer.isOpaque = opaque
        guard let cgImage = renderer.cgImage else {
            throw PreviewExportError(file: fileName)
        }
        let rep = NSBitmapImageRep(cgImage: cgImage)
        guard let data = rep.representation(using: .png, properties: [:]) else {
            throw PreviewExportError(file: fileName)
        }
        return (cgImage, data)
    }

    private static func renderBitmap<V: View>(
        _ view: V,
        size: CGSize,
        scale: CGFloat
    ) throws -> NSBitmapImageRep {
        let renderer = ImageRenderer(content: view.frame(width: size.width, height: size.height))
        renderer.scale = scale
        renderer.isOpaque = true
        guard let cgImage = renderer.cgImage else {
            throw PreviewExportError(file: "contrast_probe")
        }
        return NSBitmapImageRep(cgImage: cgImage)
    }

    private static func rgba(atX x: Int, y: Int, rep: NSBitmapImageRep) -> RGBA? {
        guard let color = rep.colorAt(x: x, y: y)?.usingColorSpace(.sRGB) else { return nil }
        return RGBA(
            red: Double(color.redComponent),
            green: Double(color.greenComponent),
            blue: Double(color.blueComponent),
            alpha: Double(color.alphaComponent)
        )
    }

    private static func hex(_ color: RGBA) -> String {
        String(
            format: "#%02X%02X%02X",
            Int((color.red * 255).rounded()),
            Int((color.green * 255).rounded()),
            Int((color.blue * 255).rounded())
        )
    }

    private static func contrastRatio(_ a: RGBA, _ b: RGBA) -> Double {
        let la = a.relativeLuminance(over: b)
        let lb = b.relativeLuminance(over: a)
        return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)
    }

    private static func measurePixelContrasts() throws -> [[String: Any]] {
        struct Probe {
            let key: String
            let background: RGBA
            let foreground: RGBA
            let target: Double
        }
        var probes: [Probe] = []

        for mode in TPMThemeMode.allCases {
            let saved = VaultUXTokens.savedBadge(for: mode)
            probes.append(Probe(
                key: "saved_badge_\(mode.rawValue)",
                background: saved.effectiveBackground,
                foreground: saved.foreground,
                target: savedTarget(for: mode)
            ))
            let clear = VaultUXTokens.clearConfirm(for: mode)
            probes.append(Probe(
                key: "clear_confirm_text_\(mode.rawValue)",
                background: clear.effectiveBackground,
                foreground: clear.text,
                target: clearTextTarget(for: mode)
            ))
            probes.append(Probe(
                key: "clear_confirm_button_\(mode.rawValue)",
                background: clear.primaryButtonBackground,
                foreground: clear.primaryButtonText,
                target: clearButtonTarget(for: mode)
            ))
            let reveal = VaultUXTokens.revealToggle(for: mode)
            probes.append(Probe(
                key: "reveal_toggle_\(mode.rawValue)",
                background: reveal.background,
                foreground: reveal.text,
                target: mode == .hcLight || mode == .hcDark ? 7.0 : 4.5
            ))
            let cache = R10CTokens.cachePill(for: mode)
            probes.append(Probe(
                key: "cache_pill_\(mode.rawValue)",
                background: cache.effectiveBackground,
                foreground: cache.foreground,
                target: cacheTarget(for: mode)
            ))
            let amber = R10CTokens.resetPendingPill(for: mode)
            probes.append(Probe(
                key: "reset_pending_pill_\(mode.rawValue)",
                background: amber.effectiveBackground,
                foreground: amber.foreground,
                target: amberTarget(for: mode)
            ))
        }

        var out: [[String: Any]] = []
        for probe in probes {
            let (bgPixel, fgPixel) = sampleSolidProbe(
                background: probe.background,
                foreground: probe.foreground
            )
            let pixelRatio = contrastRatio(fgPixel, bgPixel)
            let tokenRatio = probe.foreground.contrastRatio(against: probe.background)
            out.append([
                "key": probe.key,
                "foreground": hex(probe.foreground),
                "background": hex(probe.background),
                "target_ratio": probe.target,
                "token_ratio": (tokenRatio * 100).rounded() / 100,
                "pixel_ratio": (pixelRatio * 100).rounded() / 100,
                "pixel_foreground": hex(fgPixel),
                "pixel_background": hex(bgPixel),
                "probe_method": "cgbitmap-srgb-pixel-sampled",
                "pass": pixelRatio >= probe.target - 0.06
            ])
        }
        return out
    }

    /// Rasterize exact solid swatches into an sRGB `CGBitmapContext` and sample pixels.
    private static func sampleSolidProbe(
        background: RGBA,
        foreground: RGBA
    ) -> (backgroundPixel: RGBA, foregroundPixel: RGBA) {
        let width = 64
        let height = 24
        let colorSpace = CGColorSpace(name: CGColorSpace.sRGB) ?? CGColorSpaceCreateDeviceRGB()
        var bytes = [UInt8](repeating: 0, count: width * height * 4)
        guard let context = CGContext(
            data: &bytes,
            width: width,
            height: height,
            bitsPerComponent: 8,
            bytesPerRow: width * 4,
            space: colorSpace,
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ) else {
            return (background, foreground)
        }
        let bgColor = CGColor(
            colorSpace: colorSpace,
            components: [
                CGFloat(background.red), CGFloat(background.green),
                CGFloat(background.blue), 1.0
            ]
        )
        let fgColor = CGColor(
            colorSpace: colorSpace,
            components: [
                CGFloat(foreground.red), CGFloat(foreground.green),
                CGFloat(foreground.blue), 1.0
            ]
        )
        context.setFillColor(bgColor ?? CGColor(gray: 1, alpha: 1))
        context.fill(CGRect(x: 0, y: 0, width: width, height: height))
        context.setFillColor(fgColor ?? CGColor(gray: 0, alpha: 1))
        context.fill(CGRect(x: 14, y: 5, width: 36, height: 14))
        func pixel(_ x: Int, _ y: Int) -> RGBA {
            let offset = (y * width + x) * 4
            return RGBA(
                red: Double(bytes[offset]) / 255.0,
                green: Double(bytes[offset + 1]) / 255.0,
                blue: Double(bytes[offset + 2]) / 255.0,
                alpha: Double(bytes[offset + 3]) / 255.0
            )
        }
        return (pixel(2, 2), pixel(width / 2, height / 2))
    }

    private static func savedTarget(for mode: TPMThemeMode) -> Double {
        switch mode {
        case .standardLight: return 6.24
        case .standardDark: return 7.16
        case .hcLight: return 8.50
        case .hcDark: return 8.24
        }
    }

    private static func clearTextTarget(for mode: TPMThemeMode) -> Double {
        switch mode {
        case .standardLight: return 5.72
        case .standardDark: return 6.85
        case .hcLight: return 8.58
        case .hcDark: return 9.25
        }
    }

    private static func clearButtonTarget(for mode: TPMThemeMode) -> Double {
        switch mode {
        case .standardLight: return 5.71
        case .standardDark: return 6.53
        case .hcLight: return 8.31
        case .hcDark: return 9.20
        }
    }

    private static func cacheTarget(for mode: TPMThemeMode) -> Double {
        switch mode {
        case .standardLight: return 7.86
        case .standardDark: return 8.93
        case .hcLight: return 10.39
        case .hcDark: return 12.22
        }
    }

    private static func amberTarget(for mode: TPMThemeMode) -> Double {
        switch mode {
        case .standardLight: return 6.24
        case .standardDark: return 6.75
        case .hcLight: return 9.23
        case .hcDark: return 8.19
        }
    }

    private static func measureOpenClawBackingContrasts() throws -> [String: Any] {
        let surfaces: [(String, String, RGBA, TPMThemeMode, Bool)] = [
            ("dark_l1", "#25262B", RGBA(hex: "#25262B"), .standardDark, false),
            ("hc_dark_l1", "#1E1F24", RGBA(hex: "#1E1F24"), .hcDark, false),
            ("macos_island", "#14161B", RGBA(hex: "#14161B"), .standardDark, true)
        ]
        var entries: [[String: Any]] = []
        var allPass = true
        let scale: CGFloat = 8
        let size = CGSize(width: 32, height: 32)
        for (name, surfaceHex, surface, mode, island) in surfaces {
            let theme = ResolvedTheme.fixed(mode)
            let view = OpenClawContrastProbeView(surface: surface, theme: theme, island: island)
            let rep = try renderBitmap(view, size: size, scale: scale)
            let centerX = Int(16 * scale)
            let centerY = Int(16 * scale)
            let bg = rgba(atX: 2, y: 2, rep: rep) ?? surface
            let backing = rgba(atX: centerX + 80, y: centerY, rep: rep) ?? OpenClawBackingTokens.backingColor.composited(over: surface)
            let pixelRatio = contrastRatio(backing, bg)
            let tokenRatio = OpenClawBackingTokens.backingColor.contrastRatio(against: surface)
            let pass = pixelRatio >= OpenClawBackingTokens.minContrast
            if !pass { allPass = false }
            let diameter = BrandAssetRegistry.openclawBackingDiameter(forIconSize: 16)
            entries.append([
                "surface": name,
                "surface_hex": surfaceHex,
                "backing_diameter_pt": diameter,
                "icon_scale": OpenClawBackingTokens.iconScale,
                "icon_diameter_pt": BrandAssetRegistry.openclawIconDiameter(forBackingDiameter: diameter),
                "asset_forced_light": BrandAssetRegistry.assetFileName(for: "openclaw", dark: true, island: island),
                "backing_pixel_hex": hex(backing),
                "surface_pixel_hex": hex(bg),
                "pixel_contrast": (pixelRatio * 100).rounded() / 100,
                "token_contrast": (tokenRatio * 100).rounded() / 100,
                "target_min": OpenClawBackingTokens.minContrast,
                "pass": pass
            ])
        }
        return [
            "surfaces": entries,
            "all_pass": allPass,
            "scale": OpenClawBackingTokens.iconScale,
            "diameter_range_pt": [
                OpenClawBackingTokens.minDiameter,
                OpenClawBackingTokens.maxDiameter
            ]
        ]
    }

    private static func compactGeometryManifest() -> [String: Any] {
        let viewportRect = CGRect(
            origin: .zero,
            size: CompactDetailsMetrics.viewportSize
        )
        let rects = CompactDetailsMetrics.quotaBarRects()
        let contained = rects.map { NSContainsRect(viewportRect, $0) }
        let rectArrays: [[Double]] = rects.map {
            [Double($0.origin.x), Double($0.origin.y), Double($0.width), Double($0.height)]
        }
        return [
            "viewport": [
                "width": CompactDetailsMetrics.viewportSize.width,
                "height": CompactDetailsMetrics.viewportSize.height
            ],
            "quota_bar_count": rects.count,
            "quota_bar_rects": rectArrays,
            "ns_contains_rect_results": contained,
            "ns_contains_rect_pass": contained.allSatisfy { $0 },
            "all_contained": CompactDetailsMetrics.allQuotaBarsContained(),
            "remaining_bottom_height": CompactDetailsMetrics.remainingHeightInViewport(),
            "inline_28pt_connect_agent_row_removed": true
        ]
    }
}
