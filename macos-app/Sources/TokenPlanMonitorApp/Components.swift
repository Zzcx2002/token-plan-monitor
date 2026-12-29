import SwiftUI

enum TokenCategory: String, CaseIterable, Identifiable {
    case input
    case output
    case cacheRead

    var id: String { rawValue }

    var title: String {
        switch self {
        case .input: return "输入"
        case .output: return "输出"
        case .cacheRead: return "缓存读"
        }
    }

    func value(in totals: MockTokenTotals) -> Int {
        switch self {
        case .input: return totals.input
        case .output: return totals.output
        case .cacheRead: return totals.cacheRead
        }
    }
}

enum TokenFormat {
    static func compact(_ value: Int) -> String {
        if value >= 1_000_000 {
            return String(format: "%.2fM", Double(value) / 1_000_000.0)
        }
        if value >= 1_000 {
            return String(format: "%.1fK", Double(value) / 1_000.0)
        }
        return "\(value)"
    }
}

/// Solid L1 content card (`card` fill + `1pt` border). Never Liquid Glass.
struct CardContainer<Content: View>: View {
    let theme: ResolvedTheme
    var padding: CGFloat = 14
    @ViewBuilder let content: () -> Content

    var body: some View {
        content()
            .padding(padding)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .fill(theme.tokens.card.color)
            )
            .overlay(
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .strokeBorder(
                        theme.tokens.cardBorder.color,
                        lineWidth: DesignTokens.cardBorderWidth
                    )
            )
    }
}

/// Solid L2 well (`well` fill + border) nested inside cards.
struct WellContainer<Content: View>: View {
    let theme: ResolvedTheme
    var cornerRadius: CGFloat = 8
    var padding: CGFloat = 10
    @ViewBuilder let content: () -> Content

    var body: some View {
        content()
            .padding(padding)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .fill(theme.tokens.well.color)
            )
            .overlay(
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .strokeBorder(theme.tokens.wellBorder.color, lineWidth: 1)
            )
    }
}

struct PillLabel: View {
    let text: String
    let tokens: PillTokens
    var fixedWidth: CGFloat?
    var fontSize: CGFloat = 10

    var body: some View {
        Text(text)
            .font(.system(size: fontSize, weight: .semibold))
            .foregroundStyle(tokens.foreground.color)
            .lineLimit(1)
            .padding(.horizontal, fixedWidth == nil ? 8 : 0)
            .frame(width: fixedWidth, height: 20)
            .background(
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .fill(tokens.effectiveBackground.color)
            )
    }
}

struct BotBadge: View {
    let theme: ResolvedTheme
    var island: Bool = false
    var width: CGFloat = 34

    var body: some View {
        let tokens = island ? SemanticTokens.botBadgeIsland : theme.botBadge
        PillLabel(text: "Bot", tokens: tokens, fixedWidth: width, fontSize: 10)
    }
}

struct OfflinePill: View {
    let theme: ResolvedTheme
    var island: Bool = false

    var body: some View {
        let tokens = island ? SemanticTokens.offlinePillIsland : theme.offlinePill
        PillLabel(text: "离线", tokens: tokens)
    }
}

struct PrimaryButtonStyle: ButtonStyle {
    let theme: ResolvedTheme

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 12, weight: .semibold))
            .foregroundStyle(theme.tokens.buttonText.color)
            .padding(.horizontal, 12)
            .padding(.vertical, 6)
            .background(
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .fill(theme.tokens.buttonFill.color.opacity(configuration.isPressed ? 0.82 : 1.0))
            )
    }
}

struct TokenBar: View {
    let title: String
    let value: Int
    let maxValue: Int
    let barColor: RGBA
    let theme: ResolvedTheme
    var island: Bool = false

    var body: some View {
        let track = island ? SemanticTokens.islandWell : theme.tokens.well
        let label = island ? SemanticTokens.islandSub : theme.tokens.sub
        let valueColor = island ? SemanticTokens.islandText : theme.tokens.text
        VStack(alignment: .leading, spacing: 5) {
            HStack {
                Text(title)
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(label.color)
                Spacer(minLength: 6)
                Text(TokenFormat.compact(value))
                    .font(.system(size: 11, weight: .semibold).monospacedDigit())
                    .foregroundStyle(valueColor.color)
            }
            GeometryReader { geo in
                let fraction = maxValue > 0 ? min(1.0, Double(value) / Double(maxValue)) : 0
                ZStack(alignment: .leading) {
                    RoundedRectangle(cornerRadius: 3, style: .continuous)
                        .fill(track.color)
                        .overlay(
                            RoundedRectangle(cornerRadius: 3, style: .continuous)
                                .strokeBorder(
                                    island ? SemanticTokens.islandHairline.color : theme.tokens.wellBorder.color.opacity(0.55),
                                    lineWidth: 1
                                )
                        )
                    RoundedRectangle(cornerRadius: 3, style: .continuous)
                        .fill(barColor.color)
                        .frame(width: max(2, geo.size.width * CGFloat(fraction)))
                }
            }
            .frame(height: 6)
        }
    }
}

struct QuotaRing: View {
    let fraction: Double
    let theme: ResolvedTheme
    var size: CGFloat = 112

    var body: some View {
        ZStack {
            Circle()
                .stroke(theme.tokens.well.color, lineWidth: 12)
                .overlay(
                    Circle().stroke(theme.tokens.wellBorder.color.opacity(0.45), lineWidth: 1)
                )
            Circle()
                .trim(from: 0, to: max(0.02, min(1.0, fraction)))
                .stroke(
                    theme.tokens.accentNonText.color,
                    style: StrokeStyle(lineWidth: 12, lineCap: .round)
                )
                .rotationEffect(.degrees(-90))
            VStack(spacing: 2) {
                Text(String(format: "%.1f%%", fraction * 100))
                    .font(.system(size: 18, weight: .bold).monospacedDigit())
                    .foregroundStyle(theme.tokens.text.color)
                Text("套餐已用")
                    .font(.system(size: 10, weight: .medium))
                    .foregroundStyle(theme.tokens.sub.color)
            }
        }
        .frame(width: size, height: size)
    }
}

struct HistoryChart: View {
    let points: [MockHistoryPoint]
    let theme: ResolvedTheme

    var body: some View {
        Canvas { context, size in
            guard !points.isEmpty else { return }
            let maxTotal = max(1, points.map { $0.total }.max() ?? 1)
            let inset: CGFloat = 8
            let chartRect = CGRect(origin: .zero, size: size).insetBy(dx: inset, dy: inset)
            var gridPath = Path()
            for step in 0...3 {
                let y = chartRect.minY + chartRect.height * CGFloat(step) / 3.0
                gridPath.move(to: CGPoint(x: chartRect.minX, y: y))
                gridPath.addLine(to: CGPoint(x: chartRect.maxX, y: y))
            }
            context.stroke(
                gridPath,
                with: .color(theme.tokens.wellBorder.color.opacity(0.35)),
                lineWidth: 1
            )
            var line = Path()
            let stepX = chartRect.width / CGFloat(max(1, points.count - 1))
            for (index, point) in points.enumerated() {
                let x = chartRect.minX + stepX * CGFloat(index)
                let y = chartRect.maxY - chartRect.height * CGFloat(point.total) / CGFloat(maxTotal)
                if index == 0 {
                    line.move(to: CGPoint(x: x, y: y))
                } else {
                    line.addLine(to: CGPoint(x: x, y: y))
                }
            }
            context.stroke(line, with: .color(theme.tokens.link.color), lineWidth: 2)
            for (index, point) in points.enumerated() {
                let x = chartRect.minX + stepX * CGFloat(index)
                let y = chartRect.maxY - chartRect.height * CGFloat(point.total) / CGFloat(maxTotal)
                let dot = CGRect(x: x - 3, y: y - 3, width: 6, height: 6)
                context.fill(Path(ellipseIn: dot), with: .color(theme.tokens.link.color))
            }
        }
    }
}
