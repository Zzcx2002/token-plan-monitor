import SwiftUI

struct HistoryPage: View {
    let snapshot: DashboardSnapshot
    @TPMTheme private var theme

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
                                        .fill(
                                            (category == .cacheRead
                                                ? theme.tokens.link
                                                : theme.tokens.accentNonText).color
                                        )
                                        .frame(width: 6, height: 6)
                                    Text(category.title)
                                        .font(.system(size: 10, weight: .medium))
                                        .foregroundStyle(theme.tokens.sub.color)
                                }
                            }
                        }
                    }
                    WellContainer(theme: theme, padding: 8) {
                        HistoryChart(points: snapshot.history, theme: theme)
                            .frame(height: 170)
                    }
                }
            }
            CardContainer(theme: theme) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("每日记录")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(theme.tokens.text.color)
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
