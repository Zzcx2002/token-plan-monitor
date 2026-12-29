import AppKit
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
                    .frame(
                        width: TokenGridPreviewMetrics.swatchWidth,
                        height: 24,
                        alignment: .leading
                    )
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

struct BrandAssetGridPreview: View {
    @TPMTheme private var theme
    private let columns = Array(repeating: GridItem(.fixed(112), spacing: 8), count: 7)
    private let names: [String]

    init() {
        names = BrandAssetRegistry.allPNGFileNames
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("品牌图标资产")
                    .font(.system(size: 15, weight: .bold))
                    .foregroundStyle(theme.tokens.text.color)
                Spacer()
                Text("\(names.count) PNG · \(BrandAssetRegistry.baseIDs.count) 基础 + \(BrandAssetRegistry.darkPairIDs.count) 暗色变体")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(theme.tokens.sub.color)
            }
            LazyVGrid(columns: columns, spacing: 8) {
                ForEach(names, id: \.self) { name in
                    let isDarkAsset = name.hasSuffix("_dark.png")
                    let tileBackground = isDarkAsset ? RGBA(hex: "#25262B") : RGBA(hex: "#FFFFFF")
                    let tileBorder = isDarkAsset
                        ? RGBA(r255: 255, g255: 255, b255: 255, alpha: 0.12)
                        : RGBA(r255: 15, g255: 23, b255: 42, alpha: 0.12)
                    let labelColor = isDarkAsset ? RGBA(hex: "#9BA3B4") : RGBA(hex: "#5A6272")
                    VStack(spacing: 4) {
                        ZStack {
                            if isDarkAsset && name == "openclaw_dark.png" {
                                Circle()
                                    .fill(SemanticTokens.openclawDarkBacking.color)
                                    .frame(width: 38, height: 38)
                            }
                            if let image = BrandAssetRegistry.image(named: name) {
                                Image(nsImage: image)
                                    .resizable()
                                    .interpolation(.high)
                                    .aspectRatio(contentMode: .fit)
                                    .frame(width: 28, height: 28)
                            } else {
                                RoundedRectangle(cornerRadius: 6)
                                    .fill(tileBackground.color)
                                    .frame(width: 28, height: 28)
                            }
                        }
                        Text(name.replacingOccurrences(of: ".png", with: ""))
                            .font(.system(size: 8, weight: .medium))
                            .foregroundStyle(labelColor.color)
                            .lineLimit(1)
                            .minimumScaleFactor(0.65)
                    }
                    .frame(width: 108, height: 56)
                    .background(
                        RoundedRectangle(cornerRadius: 8, style: .continuous)
                            .fill(tileBackground.color)
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: 8, style: .continuous)
                            .strokeBorder(tileBorder.color, lineWidth: 1)
                    )
                }
            }
        }
        .padding(14)
        .frame(width: 900, alignment: .leading)
        .background(theme.tokens.page.color)
    }
}

struct PreviewExportError: Error, CustomStringConvertible {
    let file: String
    var description: String { "failed to render preview \(file)" }
}

@MainActor
enum PreviewExporter {
    static func exportAll(to directory: URL) throws {
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let snapshot = (try? MockDataStore.load()) ?? MockDataStore.sample
        let abiVersion = FFIBridge.expectedABIVersion

        let mainSize = CGSize(
            width: MainWindowMetrics.defaultWidth,
            height: MainWindowMetrics.defaultHeight
        )
        let mainCases: [(String, TPMThemeMode, Bool)] = [
            ("main_light.png", .standardLight, false),
            ("main_dark.png", .standardDark, false),
            ("main_rt_light.png", .standardLight, true),
            ("main_rt_dark.png", .standardDark, true),
            ("main_hc_light.png", .hcLight, false),
            ("main_hc_dark.png", .hcDark, false)
        ]
        for (fileName, mode, reduceTransparency) in mainCases {
            let view = MainWindowView(
                snapshot: snapshot,
                abiVersion: abiVersion,
                previewMode: true
            )
            .environment(
                \.tpmOverrides,
                TPMEnvironmentOverrides(mode: mode, reduceTransparency: reduceTransparency)
            )
            .environment(\.tpmPreviewRendering, true)
            .environment(\.colorScheme, mode.isDark ? .dark : .light)
            .frame(width: mainSize.width, height: mainSize.height)
            try writeViewPNG(view, size: mainSize, scale: 2, to: directory.appendingPathComponent(fileName))
        }

        let settingsView = SettingsWindowView(initialTab: .plan, previewMode: true)
            .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardLight))
            .environment(\.tpmPreviewRendering, true)
            .environment(\.colorScheme, .light)
            .frame(
                width: SettingsWindowMetrics.defaultWidth,
                height: SettingsWindowMetrics.defaultHeight
            )
        try writeViewPNG(
            settingsView,
            size: CGSize(
                width: SettingsWindowMetrics.defaultWidth,
                height: SettingsWindowMetrics.defaultHeight
            ),
            scale: 2,
            to: directory.appendingPathComponent("settings_window.png")
        )

        let islandSize = CGSize(
            width: IslandGridMetrics.expandedWidth,
            height: IslandGridMetrics.expandedHeight
        )
        let islandView = IslandView(snapshot: snapshot)
            .frame(width: islandSize.width, height: islandSize.height)
        try writeViewPNG(
            islandView,
            size: islandSize,
            scale: 2,
            opaque: false,
            to: directory.appendingPathComponent("island_macos.png")
        )

        let cardSize = CGSize(width: DesktopCardMetrics.width, height: DesktopCardMetrics.height)
        let cardView = DesktopCardView(snapshot: snapshot)
            .environment(
                \.tpmOverrides,
                TPMEnvironmentOverrides(mode: .standardLight, reduceTransparency: true)
            )
            .environment(\.colorScheme, .light)
            .frame(width: cardSize.width, height: cardSize.height)
        try writeViewPNG(
            cardView,
            size: cardSize,
            scale: 2,
            opaque: false,
            to: directory.appendingPathComponent("desktop_card_rt_light.png")
        )

        let gridView = BrandAssetGridPreview()
            .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark))
            .environment(\.colorScheme, .dark)
        try writeViewPNG(
            gridView,
            size: CGSize(width: 900, height: 500),
            scale: 2,
            to: directory.appendingPathComponent("brand_assets_42.png")
        )

        let tokenGrid = TokenGridPreview()
        try writeViewPNG(
            tokenGrid,
            size: CGSize(
                width: TokenGridPreviewMetrics.width,
                height: TokenGridPreviewMetrics.height
            ),
            scale: 1,
            opaque: true,
            to: directory.appendingPathComponent("tokens_4mode_grid.png")
        )

        let menuIcon = MenuBarStatusPreview.render()
        if let png = pngData(forImage: menuIcon) {
            try png.write(to: directory.appendingPathComponent("menu_bar_status_icon.png"))
        } else {
            throw PreviewExportError(file: "menu_bar_status_icon.png")
        }
    }

    private static func writeViewPNG<V: View>(
        _ view: V,
        size: CGSize,
        scale: CGFloat,
        opaque: Bool = true,
        to url: URL
    ) throws {
        let renderer = ImageRenderer(content: view.frame(width: size.width, height: size.height))
        renderer.scale = scale
        renderer.isOpaque = opaque
        guard let cgImage = renderer.cgImage else {
            throw PreviewExportError(file: url.lastPathComponent)
        }
        let rep = NSBitmapImageRep(cgImage: cgImage)
        guard let data = rep.representation(using: .png, properties: [:]) else {
            throw PreviewExportError(file: url.lastPathComponent)
        }
        try data.write(to: url)
    }

    private static func pngData(forImage image: NSImage) -> Data? {
        if let rep = image.representations.compactMap({ $0 as? NSBitmapImageRep }).first {
            return rep.representation(using: .png, properties: [:])
        }
        guard let tiff = image.tiffRepresentation,
              let rep = NSBitmapImageRep(data: tiff)
        else {
            return nil
        }
        return rep.representation(using: .png, properties: [:])
    }
}
