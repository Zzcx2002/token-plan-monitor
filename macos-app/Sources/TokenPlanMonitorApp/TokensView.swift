import SwiftUI

struct TokensPage: View {
    let snapshot: DashboardSnapshot
    var contentWidth: CGFloat = 920
    var selectedDensity: DashboardDensityKind = .bento
    var selectedPalette: DashboardPaletteKind = .blue
    var runtime: FFIBridge.Runtime? = nil
    var onSelectDensity: (DashboardDensityKind) -> Void = { _ in }
    @TPMTheme private var theme
    @State private var localDensity: DashboardDensityKind = .bento

    private var palette: SchemeAPalette {
        SchemeAPalette.resolve(selected: selectedPalette, theme: theme)
    }

    private var effectiveDensity: DashboardDensityKind {
        BentoLayoutMetrics.canUseBento(density: localDensity, contentWidth: contentWidth) ? .bento : .classic
    }

    private var totalsMax: Int {
        max(1, [snapshot.tokens.input, snapshot.tokens.output, snapshot.tokens.cacheRead].max() ?? 1)
    }

    private var totalTokens: Int {
        max(1, snapshot.tokens.total)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 8) {
                Spacer(minLength: 0)
                if contentWidth >= BentoLayoutMetrics.minContentWidth {
                    BentoDensitySwitcher(
                        density: $localDensity,
                        theme: theme,
                        palette: palette,
                        onSelect: onSelectDensity
                    )
                }
            }
            if effectiveDensity == .bento {
                BentoTokensSection(
                    snapshot: snapshot,
                    contentWidth: contentWidth,
                    theme: theme,
                    palette: palette,
                    runtime: runtime
                )
            } else {
                classicBody
            }
        }
        .tpmNoAnimationOnPaletteChange(palette.id)
        .onAppear { localDensity = selectedDensity }
        .onChange(of: selectedDensity) { _, next in localDensity = next }
    }

    private var classicBody: some View {
        VStack(alignment: .leading, spacing: 16) {
            threeSegmentCard
            HStack(spacing: 16) {
                ForEach(TokenCategory.allCases) { category in
                    CardContainer(theme: theme) {
                        VStack(alignment: .leading, spacing: 8) {
                            Text(category.title)
                                .font(.system(size: 12, weight: .semibold))
                                .foregroundStyle(theme.tokens.sub.color)
                            Text(TokenFormat.compact(category.value(in: snapshot.tokens)))
                                .font(.system(size: 18, weight: .bold).monospacedDigit())
                                .foregroundStyle(theme.tokens.text.color)
                            Text("占比 \(Int((Double(category.value(in: snapshot.tokens)) / Double(totalTokens) * 100).rounded()))%")
                                .font(.system(size: 10, weight: .medium).monospacedDigit())
                                .foregroundStyle(theme.tokens.sub.color)
                        }
                    }
                }
            }
            CardContainer(theme: theme) {
                VStack(alignment: .leading, spacing: 10) {
                    Text("模型用量构成")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(theme.tokens.text.color)
                    ForEach(snapshot.models) { model in
                        HStack(spacing: 8) {
                            BrandIconView(
                                id: OverviewPage.modelBrandId(in: model.name),
                                size: 14,
                                theme: theme
                            )
                            Text(model.name)
                                .font(.system(size: 11, weight: .medium))
                                .foregroundStyle(theme.tokens.text.color)
                            Spacer(minLength: 4)
                            Text(TokenFormat.compact(model.tokens))
                                .font(.system(size: 11, weight: .semibold).monospacedDigit())
                                .foregroundStyle(theme.tokens.text.color)
                            Text("\(Int((model.share * 100).rounded()))%")
                                .font(.system(size: 11, weight: .medium).monospacedDigit())
                                .foregroundStyle(theme.tokens.sub.color)
                        }
                    }
                }
            }
            CardContainer(theme: theme) {
                VStack(alignment: .leading, spacing: 10) {
                    Text("三日用量明细")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(theme.tokens.text.color)
                    WellContainer(theme: theme, padding: 0) {
                        VStack(spacing: 0) {
                            let recent = Array(snapshot.history.suffix(3))
                            ForEach(Array(recent.enumerated()), id: \.element.id) { idx, point in
                                HStack {
                                    Text(point.label)
                                        .font(.system(size: 11, weight: .medium).monospacedDigit())
                                        .foregroundStyle(theme.tokens.text.color)
                                    Spacer()
                                    Text("输入 \(TokenFormat.compact(point.input))")
                                        .font(.system(size: 11).monospacedDigit())
                                        .foregroundStyle(theme.tokens.sub.color)
                                    Text("输出 \(TokenFormat.compact(point.output))")
                                        .font(.system(size: 11).monospacedDigit())
                                        .foregroundStyle(theme.tokens.sub.color)
                                    Text("缓存读 \(TokenFormat.compact(point.cacheRead))")
                                        .font(.system(size: 11).monospacedDigit())
                                        .foregroundStyle(theme.tokens.sub.color)
                                }
                                .padding(.horizontal, 12)
                                .padding(.vertical, 9)
                                if idx < recent.count - 1 {
                                    Divider().overlay(theme.tokens.wellBorder.color.opacity(0.3))
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    private var threeSegmentCard: some View {
        CardContainer(theme: theme) {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Text("Token 构成")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(theme.tokens.text.color)
                    Spacer()
                    Text("仅输入 / 输出 / 缓存读三类")
                        .font(.system(size: 10, weight: .medium))
                        .foregroundStyle(theme.tokens.sub.color)
                }
                GeometryReader { geo in
                    let avail = max(0, geo.size.width - 4)
                    let inputW = avail * CGFloat(snapshot.tokens.input) / CGFloat(totalTokens)
                    let outputW = avail * CGFloat(snapshot.tokens.output) / CGFloat(totalTokens)
                    let cacheW = max(2, avail - inputW - outputW)
                    HStack(spacing: 2) {
                        RoundedRectangle(cornerRadius: 3)
                            .fill(theme.tokens.buttonFill.color)
                            .frame(width: max(2, inputW))
                        RoundedRectangle(cornerRadius: 3)
                            .fill(theme.tokens.accentNonText.color)
                            .frame(width: max(2, outputW))
                        RoundedRectangle(cornerRadius: 3)
                            .fill(theme.tokens.link.color.opacity(0.65))
                            .frame(width: cacheW)
                    }
                }
                .frame(height: 10)
                HStack(spacing: 12) {
                    ForEach(TokenCategory.allCases) { category in
                        Text("\(category.title) \(TokenFormat.compact(category.value(in: snapshot.tokens)))")
                            .font(.system(size: 10, weight: .medium).monospacedDigit())
                            .foregroundStyle(theme.tokens.sub.color)
                        if category != TokenCategory.allCases.last {
                            Spacer(minLength: 0)
                        }
                    }
                }
            }
        }
    }
}
