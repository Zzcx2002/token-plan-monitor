import SwiftUI

struct HistoryPage: View {
    let snapshot: DashboardSnapshot
    @TPMTheme private var theme
    @Environment(\.tpmPaletteId) private var paletteId

    private var palette: SchemeAPalette {
        SchemeAPalette.resolve(selected: paletteId, theme: theme)
    }

    private func seriesColor(_ category: TokenCategory) -> Color {
        let colors = palette.chartColors
        switch category {
        case .input: return colors[0].color
        case .output: return colors[1].color
        case .cacheRead: return colors[2].color
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            CardContainer(theme: theme) {
                VStack(alignment: .leading, spacing: 10) {
                    HStack {
                        Text("用量历史")
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(theme.tokens.text.color)
                        Spacer()
                        HStack(spacing: 10) {
                            ForEach(TokenCategory.allCases) { category in
                                HStack(spacing: 4) {
                                    Circle()
                                        .fill(seriesColor(category))
                                        .frame(width: 6, height: 6)
                                    Text(category.title)
                                        .font(.system(size: 10, weight: .medium))
                                        .foregroundStyle(theme.tokens.sub.color)
                                }
                            }
                        }
                        .accessibilityElement(children: .combine)
                        .accessibilityLabel("图例：输入、输出、缓存读")
                    }
                    WellContainer(theme: theme, padding: 8) {
                        HistoryChart(points: snapshot.history, theme: theme, palette: palette)
                            .frame(height: 190)
                    }
                }
            }
            CardContainer(theme: theme) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("每日记录")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(theme.tokens.text.color)
                    if snapshot.history.isEmpty {
                        Text("暂无每日记录。产生请求或启用本地日志采集后，此处将按日展示输入、输出与缓存读明细。")
                            .font(.system(size: 11))
                            .foregroundStyle(theme.tokens.sub.color)
                            .padding(.vertical, 6)
                    } else {
                        ForEach(snapshot.history.reversed()) { point in
                            HStack {
                                Text(point.label)
                                    .font(.system(size: 11, weight: .semibold).monospacedDigit())
                                    .foregroundStyle(theme.tokens.text.color)
                                Spacer()
                                Text("输入 \(TokenFormat.compact(point.input))")
                                    .font(.system(size: 10).monospacedDigit())
                                    .foregroundStyle(theme.tokens.sub.color)
                                Text("输出 \(TokenFormat.compact(point.output))")
                                    .font(.system(size: 10).monospacedDigit())
                                    .foregroundStyle(theme.tokens.sub.color)
                                Text("缓存读 \(TokenFormat.compact(point.cacheRead))")
                                    .font(.system(size: 10).monospacedDigit())
                                    .foregroundStyle(theme.tokens.sub.color)
                                Text(TokenFormat.compact(point.total))
                                    .font(.system(size: 11, weight: .semibold).monospacedDigit())
                                    .foregroundStyle(theme.tokens.link.color)
                                    .frame(width: 56, alignment: .trailing)
                            }
                            .padding(.vertical, 4)
                        }
                    }
                }
            }
        }
    }
}
