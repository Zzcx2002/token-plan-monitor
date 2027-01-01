import SwiftUI

struct BentoHeatmapStats: Equatable {
    let activeDays: Int
    let longestStreak: Int
    let peakTokens: Int
    let avgDailyTokens: Int

    static let cols = 12
    static let rows = 7
    static let cellSize: CGFloat = 10
    static let cellGap: CGFloat = 3
    static let beforeCollectionNote = "早于数据起始日的格子留空显示"

    static func uncollectedStroke(isDark: Bool, isHighContrast: Bool) -> RGBA {
        switch (isDark, isHighContrast) {
        case (false, false): return RGBA(hex: "#8A92A3")
        case (true, false): return RGBA(hex: "#6E7687")
        case (false, true): return RGBA(hex: "#5E626E")
        case (true, true): return RGBA(hex: "#9AA0B0")
        }
    }

    static func drawnCellCount(expanded: Bool) -> Int {
        expanded ? cols * rows : 0
    }

    static func compute(from cells: [HeatmapDayCellModel]) -> BentoHeatmapStats {
        var activeDays = 0
        var collectedDays = 0
        var curStreak = 0
        var longestStreak = 0
        var peakTokens = 0
        var totalTokens = 0
        for cell in cells {
            if cell.tier == .beforeCollection {
                curStreak = 0
                continue
            }
            collectedDays += 1
            totalTokens += max(0, cell.totalTokens)
            if cell.totalTokens > peakTokens {
                peakTokens = cell.totalTokens
            }
            if cell.totalTokens > 0 {
                activeDays += 1
                curStreak += 1
                if curStreak > longestStreak {
                    longestStreak = curStreak
                }
            } else {
                curStreak = 0
            }
        }
        let avg = collectedDays > 0 ? totalTokens / collectedDays : 0
        return BentoHeatmapStats(
            activeDays: activeDays,
            longestStreak: longestStreak,
            peakTokens: peakTokens,
            avgDailyTokens: avg
        )
    }
}

/// Default-collapsed 12-week 84-day activity heatmap with `BeforeCollection` dashed outlines
/// and 4-metric summary (`活跃天数 / 最长连续 / 单日峰值 / 日均 Token`).
struct BentoHeatmapView: View {
    let cells: [HeatmapDayCellModel]
    let earliestDay: String?
    let palette: SchemeAPalette
    var currencySymbol: String = "¥"
    @State private var expanded: Bool = false
    @State private var hoveredIndex: Int? = nil
    @State private var selectedIndex: Int? = nil
    @Environment(\.tpmPreviewExpandHeatmap) private var previewExpandHeatmap

    private var isExpanded: Bool {
        expanded || previewExpandHeatmap
    }

    private var stats: BentoHeatmapStats {
        BentoHeatmapStats.compute(from: cells)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Text("近 12 周活跃热力")
                    .tpmTextStyle(.t3)
                    .foregroundStyle(palette.text.color)
                Spacer(minLength: 8)
                Button {
                    expanded.toggle()
                } label: {
                    let hcLightToggle = palette.isHighContrast && !palette.isDark
                    let fg = hcLightToggle
                        ? RGBA(hex: "#062F7A").color
                        : (isExpanded ? palette.accentLink.color : palette.text.color)
                    let bg = hcLightToggle
                        ? RGBA(hex: "#CAD3E5").color
                        : (isExpanded ? palette.softTint.color : palette.wellInset.color)
                    Text(isExpanded ? "收起热力图" : "展开热力图")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(fg)
                        .padding(.horizontal, 10)
                        .frame(height: 26)
                        .background(
                            RoundedRectangle(cornerRadius: 7, style: .continuous)
                                .fill(bg)
                        )
                        .overlay(
                            RoundedRectangle(cornerRadius: 7, style: .continuous)
                                .strokeBorder(
                                    palette.isHighContrast ? palette.border.color : palette.cardOuterBorder.color,
                                    lineWidth: 1
                                )
                        )
                }
                .buttonStyle(.plain)
                .tpmLinkPointer()
                .accessibilityLabel("近 12 周活跃热力图")
                .accessibilityValue(isExpanded ? "已展开" : "已折叠")
            }

            if isExpanded {
                SchemeACard(palette: palette, padding: 14) {
                    HStack(alignment: .top, spacing: 24) {
                        heatmapGrid
                        summaryColumn
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
            } else if cells.isEmpty {
                SchemeACard(palette: palette, padding: 12) {
                    Text("暂无活跃热力记录，产生请求或启用本地日志采集后将自动按日汇总。")
                        .font(.system(size: 11))
                        .foregroundStyle(palette.muted.color)
                }
            }
        }
    }

    private var heatmapGrid: some View {
        let count = BentoHeatmapStats.drawnCellCount(expanded: true)
        let displayed = Array(cells.prefix(count))
        return HStack(alignment: .top, spacing: BentoHeatmapStats.cellGap) {
            ForEach(0..<BentoHeatmapStats.cols, id: \.self) { col in
                VStack(spacing: BentoHeatmapStats.cellGap) {
                    ForEach(0..<BentoHeatmapStats.rows, id: \.self) { row in
                        let idx = col * BentoHeatmapStats.rows + row
                        if idx < displayed.count {
                            cellView(cell: displayed[idx], index: idx)
                        } else {
                            placeholderOutline
                        }
                    }
                }
            }
        }
    }

    private var uncollectedStrokeColor: Color {
        BentoHeatmapStats.uncollectedStroke(
            isDark: palette.isDark,
            isHighContrast: palette.isHighContrast
        ).color
    }

    private var placeholderOutline: some View {
        RoundedRectangle(cornerRadius: 2.5, style: .continuous)
            .stroke(uncollectedStrokeColor, style: StrokeStyle(lineWidth: 0.9, dash: [2, 2]))
            .frame(width: BentoHeatmapStats.cellSize, height: BentoHeatmapStats.cellSize)
    }

    private func cellView(cell: HeatmapDayCellModel, index: Int) -> some View {
        let activeIdx = selectedIndex ?? hoveredIndex
        let isFocused = activeIdx == index
        let isDimmed = activeIdx != nil && !isFocused
        let baseOpacity = isDimmed ? 0.58 : 1.0
        let tip = cellDetailLine(cell)
        return Button {
            selectedIndex = (selectedIndex == index) ? nil : index
        } label: {
            Group {
                if cell.tier == .beforeCollection {
                    RoundedRectangle(cornerRadius: 2.5, style: .continuous)
                        .stroke(
                            uncollectedStrokeColor,
                            style: StrokeStyle(lineWidth: isFocused ? 1.2 : 0.9, dash: [2, 2])
                        )
                } else {
                    RoundedRectangle(cornerRadius: 2.5, style: .continuous)
                        .fill(tierColor(cell.tier).color.opacity(baseOpacity))
                }
            }
            .frame(width: BentoHeatmapStats.cellSize, height: BentoHeatmapStats.cellSize)
            .overlay(
                RoundedRectangle(cornerRadius: 2.5, style: .continuous)
                    .strokeBorder(isFocused ? palette.accent.color : Color.clear, lineWidth: 1.5)
            )
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovering in
            if hovering {
                hoveredIndex = index
            } else if hoveredIndex == index {
                hoveredIndex = nil
            }
        }
        .help(tip)
        .accessibilityLabel(tip)
        .accessibilityValue(selectedIndex == index ? "已选中" : "")
        .accessibilityAddTraits(selectedIndex == index ? .isSelected : [])
    }

    private func cellDetailLine(_ cell: HeatmapDayCellModel) -> String {
        if cell.tier == .beforeCollection {
            return "\(cell.date) · 采集开始前暂无记录"
        }
        let cost = cell.costF64.isFinite ? cell.costF64 : 0
        return String(
            format: "%@ · Token %@ · 花费 %@%.2f · %d 次请求",
            cell.date,
            TokenFormat.compact(cell.totalTokens),
            currencySymbol,
            cost,
            cell.requests
        )
    }

    private func tierColor(_ tier: HeatmapTierKind) -> RGBA {
        switch tier {
        case .beforeCollection: return palette.muted
        case .zero: return palette.heatmapColors[0]
        case .level1: return palette.heatmapColors[1]
        case .level2: return palette.heatmapColors[2]
        case .level3: return palette.heatmapColors[3]
        case .level4: return palette.heatmapColors[4]
        }
    }

    private var summaryColumn: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 4) {
                Text("低")
                    .font(.system(size: 10, weight: .medium))
                    .foregroundStyle(palette.muted.color)
                ForEach(0..<5, id: \.self) { idx in
                    RoundedRectangle(cornerRadius: 2.5, style: .continuous)
                        .fill(palette.heatmapColors[idx].color)
                        .frame(width: 10, height: 10)
                }
                Text("高")
                    .font(.system(size: 10, weight: .medium))
                    .foregroundStyle(palette.muted.color)
            }
            LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], alignment: .leading, spacing: 8) {
                statBlock("活跃天数", "\(stats.activeDays) 天")
                statBlock("最长连续", "\(stats.longestStreak) 天")
                statBlock("单日峰值", TokenFormat.compact(stats.peakTokens))
                statBlock("日均 Token", TokenFormat.compact(stats.avgDailyTokens))
            }
            if let idx = selectedIndex ?? hoveredIndex, idx >= 0, idx < cells.count {
                Text(cellDetailLine(cells[idx]))
                    .font(.system(size: 10, weight: .semibold).monospacedDigit())
                    .foregroundStyle(palette.accentLink.color)
                    .lineLimit(2)
            }
            Text("数据起始 \(earliestDay?.isEmpty == false ? earliestDay! : "待采集")")
                .font(.system(size: 11, weight: .medium).monospacedDigit())
                .foregroundStyle(palette.textSecondary.color)
            Text(BentoHeatmapStats.beforeCollectionNote)
                .font(.system(size: 10))
                .foregroundStyle(palette.muted.color)
        }
    }

    private func statBlock(_ label: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label)
                .font(.system(size: 10, weight: .medium))
                .foregroundStyle(palette.muted.color)
            Text(value)
                .font(.system(size: 12, weight: .semibold).monospacedDigit())
                .foregroundStyle(palette.text.color)
        }
    }
}
