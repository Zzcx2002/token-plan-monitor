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

