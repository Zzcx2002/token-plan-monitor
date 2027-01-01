import SwiftUI

/// Token Stats Bento v2 view: 4 equal-height KPI sparkline cards, 62/38 Trend + Model Share
/// cross-filter (`>= 780pt`), 16-source filter, CSV/JSON export, 9/6-col table (`800pt`), and heatmap.
struct BentoTokensSection: View {
    let snapshot: DashboardSnapshot
    let contentWidth: CGFloat
    let theme: ResolvedTheme
    let palette: SchemeAPalette
    var runtime: FFIBridge.Runtime? = nil
    var saveFileHandler: ((String, Data) -> Result<URL, Error>)? = nil

    @State private var selectedRange: Int = 0
    @State private var sourceFilter: String = "all"
    @State private var sortColumn: Int = 8
    @State private var sortAscending: Bool = false
    @State private var modelFilter: String? = nil
    @State private var exportStatusText: String? = nil
    @State private var exportStatusIsError: Bool = false

    private var activeWindow: WindowKpiSummaryModel? {
        guard let wins = snapshot.dashboard?.windows, !wins.isEmpty else { return nil }
        return wins[min(selectedRange, wins.count - 1)]
    }

    private var sourceOptions: [TokenSourceOption] {
        let fetched = AgentCatalogRegistry.tokenSources
        return fetched.isEmpty ? [TokenSourceOption(id: "all", label: "全部来源")] : fetched
    }

    private var activeSourceLabel: String {
        sourceOptions.first(where: { $0.id == sourceFilter })?.label ?? "全部来源"
    }

    private var activeRows: [TokenModelRowModel] {
        BentoTokensAnalytics.filteredRows(
            snapshot: snapshot,
            selectedRange: selectedRange,
            sourceFilter: sourceFilter
        )
    }

    private var costByModel: [String: Double] {
        BentoTokensAnalytics.costByModel(
            snapshot: snapshot,
            selectedRange: selectedRange,
            sourceFilter: sourceFilter
        )
    }

    private var trendBuckets: [BentoTrendBucket] {
        BentoTokensAnalytics.trendBuckets(
            snapshot: snapshot,
            selectedRange: selectedRange,
            sourceFilter: sourceFilter,
            modelFilter: modelFilter
        )
    }

    private var modelShares: [BentoModelShareSlice] {
        BentoTokensAnalytics.modelShares(from: activeRows)
    }

    private var filteredKpi: BentoFilteredKpiTotals? {
        BentoTokensAnalytics.filteredKpiTotals(
            snapshot: snapshot,
            selectedRange: selectedRange,
            sourceFilter: sourceFilter,
            modelFilter: modelFilter
        )
    }

    private var activeModelDisplayName: String {
        guard let key = modelFilter else { return "" }
        return activeRows.first(where: { $0.modelKey == key })?.displayName
            ?? snapshot.dashboard?.modelDict.first(where: { $0.modelKey == key })?.displayName
            ?? key
    }

    private var sortedRows: [TokenModelRowModel] {
        let costs = costByModel
        return activeRows.sorted { a, b in
            let asc: Bool
            switch sortColumn {
            case 0: asc = a.displayName < b.displayName
            case 1: asc = a.sourceLabel < b.sourceLabel
            case 2: asc = a.requests < b.requests
            case 3: asc = a.dims.input < b.dims.input
            case 4: asc = a.dims.output < b.dims.output
            case 5: asc = a.dims.cacheRead < b.dims.cacheRead
            case 6: asc = a.cacheHitRatePct < b.cacheHitRatePct
            case 7: asc = (costs[a.modelKey] ?? 0) < (costs[b.modelKey] ?? 0)
            default: asc = a.dims.total < b.dims.total
            }
            return sortAscending ? asc : !asc
        }
    }

    private func toggleModelFilter(_ key: String) {
        modelFilter = (modelFilter == key) ? nil : key
    }

    var body: some View {
        let sym = snapshot.metered?.currencySymbol ?? "¥"
        let win = activeWindow
        let colCount = BentoLayoutMetrics.attributionColumnCount(contentWidth: contentWidth)
        return VStack(alignment: .leading, spacing: BentoLayoutMetrics.gridGap) {
            rangeToolbar(symbol: sym)
            if modelFilter != nil {
                activeFilterBar
            }
            if let exportStatusText {
                exportFeedbackBanner(text: exportStatusText, isError: exportStatusIsError)
            }
            kpiGrid(symbol: sym, win: win)
            trendAndShareSection(symbol: sym)
            attributionCard(symbol: sym, colCount: colCount)
            BentoHeatmapView(
                cells: snapshot.dashboard?.heatmap ?? [],
                earliestDay: snapshot.dashboard?.earliestDay,
                palette: palette,
                currencySymbol: sym
            )
        }
    }

    private func rangeToolbar(symbol: String) -> some View {
        HStack(spacing: 6) {
            ForEach(0..<BentoTokensAnalytics.rangeLabels.count, id: \.self) { idx in
                let label = BentoTokensAnalytics.rangeLabels[idx]
                let selected = selectedRange == idx
                Button {
                    selectedRange = idx
                } label: {
                    Text(label)
                        .font(.system(size: 11, weight: selected ? .semibold : .medium).monospacedDigit())
                        .foregroundStyle(selected ? palette.buttonText.color : palette.textSecondary.color)
                        .padding(.horizontal, 10)
                        .frame(height: 24)
                        .background(
                            Capsule(style: .continuous)
                                .fill(selected ? palette.buttonFill.color : palette.wellInset.color)
                        )
                }
                .buttonStyle(.plain)
                .tpmLinkPointer()
                .accessibilityLabel("统计区间 \(label)")
                .accessibilityValue(selected ? "已选中" : "未选中")
                .accessibilityAddTraits(selected ? .isSelected : [])
            }

            Menu {
                ForEach(sourceOptions) { opt in
                    Button {
                        sourceFilter = opt.id
                    } label: {
                        if opt.id == sourceFilter {
                            Label(opt.label, systemImage: "checkmark")
                        } else {
                            Text(opt.label)
                        }
                    }
                }
            } label: {
                HStack(spacing: 4) {
                    Image(systemName: "line.3.horizontal.decrease.circle")
                        .font(.system(size: 11))
                    Text(activeSourceLabel)
                        .font(.system(size: 11, weight: .medium))
                        .lineLimit(1)
                }
                .foregroundStyle(palette.textSecondary.color)
                .padding(.horizontal, 8)
                .frame(height: 24)
                .background(
                    Capsule(style: .continuous)
                        .fill(palette.wellInset.color)
                )
            }
            .menuStyle(.borderlessButton)
            .fixedSize()
            .accessibilityLabel("来源筛选")
            .accessibilityValue(activeSourceLabel)

            Spacer(minLength: 6)

            if let tokS = snapshot.metered?.liveTokS, tokS > 0 {
                Text("\(tokS) tok/s")
                    .font(.system(size: 11, weight: .semibold).monospacedDigit())
                    .foregroundStyle(palette.accentLink.color)
            }

            exportButton(title: "导出 CSV", systemImage: "tablecells") {
                let res = BentoTokensExporter.exportCSV(
                    runtime: runtime,
                    selectedRange: selectedRange,
                    saveFileHandler: saveFileHandler
                )
                if let text = res.text {
                    exportStatusIsError = res.isError
                    exportStatusText = text
                }
            }
            exportButton(title: "导出 JSON", systemImage: "curlybraces") {
                let res = BentoTokensExporter.exportJSON(
                    selectedRange: selectedRange,
                    sourceFilter: sourceFilter,
                    modelFilter: modelFilter,
                    symbol: symbol,
                    rows: sortedRows,
                    costs: costByModel,
                    buckets: trendBuckets,
                    saveFileHandler: saveFileHandler
                )
                if let text = res.text {
                    exportStatusIsError = res.isError
                    exportStatusText = text
                }
            }
        }
    }

    private func exportButton(title: String, systemImage: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 4) {
                Image(systemName: systemImage)
                    .font(.system(size: 10, weight: .medium))
                Text(title)
                    .font(.system(size: 11, weight: .medium))
            }
            .foregroundStyle(palette.textSecondary.color)
            .padding(.horizontal, 8)
            .frame(height: 24)
            .background(
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .fill(palette.wellInset.color)
            )
            .overlay(
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .strokeBorder(palette.isHighContrast ? palette.border.color : palette.cardOuterBorder.color, lineWidth: palette.isHighContrast ? 1 : 0.5)
            )
        }
        .buttonStyle(.plain)
        .tpmLinkPointer()
        .accessibilityLabel(title)
    }

    private var activeFilterBar: some View {
        HStack(spacing: 6) {
            HStack(spacing: 6) {
                Text("已筛选模型：\(activeModelDisplayName)")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(palette.accentLink.color)
                    .lineLimit(1)
                Button {
                    modelFilter = nil
                } label: {
                    HStack(spacing: 2) {
                        Text("清除")
                            .font(.system(size: 10, weight: .semibold))
                        Image(systemName: "xmark.circle.fill")
                            .font(.system(size: 10))
                    }
                    .foregroundStyle(palette.accentLink.color)
                    .frame(minHeight: 20)
                }
                .buttonStyle(.plain)
                .tpmLinkPointer()
                .accessibilityLabel("清除模型筛选")
            }
            .padding(.horizontal, 10)
            .frame(height: 24)
            .background(Capsule(style: .continuous).fill(palette.softTint.color))
            Spacer(minLength: 0)
        }
    }

    private func exportFeedbackBanner(text: String, isError: Bool) -> some View {
        HStack(spacing: 8) {
            Image(systemName: isError ? "exclamationmark.triangle.fill" : "checkmark.circle.fill")
                .font(.system(size: 11))
                .foregroundStyle(isError ? palette.error.color : palette.statusOkText.color)
            Text(text)
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(isError ? palette.error.color : palette.text.color)
                .lineLimit(2)
            Spacer(minLength: 4)
            Button {
                exportStatusText = nil
            } label: {
                Image(systemName: "xmark")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(palette.muted.color)
                    .frame(minWidth: 20, minHeight: 20)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("关闭导出提示")
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .background(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .fill((isError ? palette.statusErrorTint : palette.statusOkTint).color)
        )
    }

    @ViewBuilder
    private func trendAndShareSection(symbol: String) -> some View {
        let rangeText = BentoTokensAnalytics.rangeLabel(selectedRange: selectedRange)
        let gap = BentoLayoutMetrics.gridGap
        if contentWidth >= BentoLayoutMetrics.trendShareSplitMinWidth {
            let trendW = floor((contentWidth - gap) * 0.62)
            let shareW = max(180, contentWidth - gap - trendW)
            HStack(alignment: .top, spacing: gap) {
                BentoTokensTrendCard(
                    buckets: trendBuckets,
                    rangeLabel: rangeText,
                    currencySymbol: symbol,
                    palette: palette
                )
                .frame(width: trendW)
                BentoTokensShareCard(
                    slices: modelShares,
                    modelFilter: modelFilter,
                    theme: theme,
                    palette: palette,
                    onToggleModel: toggleModelFilter
                )
                .frame(width: shareW)
            }
        } else {
            VStack(alignment: .leading, spacing: gap) {
                BentoTokensTrendCard(
                    buckets: trendBuckets,
                    rangeLabel: rangeText,
                    currencySymbol: symbol,
                    palette: palette
                )
                BentoTokensShareCard(
                    slices: modelShares,
                    modelFilter: modelFilter,
                    theme: theme,
                    palette: palette,
                    onToggleModel: toggleModelFilter
                )
            }
        }
    }

    private func kpiGrid(symbol: String, win: WindowKpiSummaryModel?) -> some View {
        let isEmptyHonest = (win == nil && snapshot.tokens.total == 0 && activeRows.isEmpty)
        let items: [(String, String, Double?, [Double])]
        if let fk = filteredKpi {
            items = [
                ("总 Token", TokenFormat.compact(fk.tokens), nil, []),
                ("估算花费", fk.cost > 0 ? String(format: "%@%.2f", symbol, fk.cost) : "—", nil, []),
                ("缓存命中率", fk.tokens > 0 ? String(format: "%.1f%%", fk.cacheHitPct) : "—", nil, []),
                ("活跃模型", "\(fk.activeModels)", nil, [])
            ]
        } else if isEmptyHonest {
            items = [
                ("总 Token", "—", nil, []),
                ("估算花费", "—", nil, []),
                ("缓存命中率", "—", nil, []),
                ("活跃模型", "—", nil, [])
            ]
        } else {
            let totalTokens = win?.totalTokens ?? snapshot.tokens.total
            let costStr: String = {
                if let wCost = win?.cost { return "\(symbol)\(wCost)" }
                if selectedRange == 0, let mCost = snapshot.metered?.todayCost { return "\(symbol)\(mCost)" }
                return "—"
            }()
            let hitDenom = snapshot.tokens.input + snapshot.tokens.cacheRead
            let hitStr: String = {
                if let h = win?.cacheHitRatePct { return String(format: "%.1f%%", h) }
                if hitDenom > 0 {
                    return String(format: "%.1f%%", Double(snapshot.tokens.cacheRead) / Double(hitDenom) * 100)
                }
                return "—"
            }()
            let activeModels = win?.activeModels ?? activeRows.count
            items = [
                ("总 Token", TokenFormat.compact(totalTokens), win?.tokensDeltaPct, win?.sparkTokens ?? []),
                ("估算花费", costStr, win?.costDeltaPct, win?.sparkCost ?? []),
                ("缓存命中率", hitStr, win?.cacheHitDeltaPct, win?.sparkCacheHit ?? []),
                ("活跃模型", "\(activeModels)", win?.activeModelsDeltaPct, win?.sparkActivity ?? [])
            ]
        }
        let cols = contentWidth >= 700 ? 4 : 2
        return LazyVGrid(
            columns: Array(repeating: GridItem(.flexible(), spacing: BentoLayoutMetrics.gridGap), count: cols),
            spacing: BentoLayoutMetrics.gridGap
        ) {
            ForEach(Array(items.enumerated()), id: \.offset) { idx, item in
                SchemeACard(palette: palette, padding: 12) {
                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            Text(item.0)
                                .tpmTextStyle(.t5)
                                .foregroundStyle(palette.muted.color)
                            Spacer(minLength: 4)
                            if let delta = item.2 {
                                Text(String(format: "%+.0f%%", delta))
                                    .font(.system(size: 10, weight: .semibold).monospacedDigit())
                                    .foregroundStyle(palette.textSecondary.color)
                            }
                        }
                        Text(item.1)
                            .tpmTextStyle(.t2)
                            .foregroundStyle(palette.text.color)
                            .lineLimit(1)
                        Group {
                            if item.3.count >= 2 {
                                sparkline(item.3, color: palette.chartColors[min(idx, 3)])
                            } else {
                                Color.clear
                            }
                        }
                        .frame(height: 18)
                    }
                }
            }
        }
    }

    private func sparkline(_ values: [Double], color: RGBA) -> some View {
        Canvas { ctx, size in
            guard values.count >= 2 else { return }
            let hi = max(1e-6, values.max() ?? 1)
            let lo = values.min() ?? 0
            let span = max(1e-6, hi - lo)
            var path = Path()
            for (i, v) in values.enumerated() {
                let x = size.width * CGFloat(i) / CGFloat(values.count - 1)
                let y = size.height - (size.height - 2) * CGFloat((v - lo) / span) - 1
                if i == 0 { path.move(to: CGPoint(x: x, y: y)) }
                else { path.addLine(to: CGPoint(x: x, y: y)) }
            }
            ctx.stroke(path, with: .color(color.color), style: StrokeStyle(lineWidth: 1.6, lineCap: .round, lineJoin: .round))
        }
    }

    private func attributionCard(symbol: String, colCount: Int) -> some View {
        let rows = sortedRows
        let costs = costByModel
        let grandTotal = max(1, rows.reduce(0) { $0 + $1.dims.total })
        return SchemeACard(palette: palette, padding: 14) {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text("模型归因明细")
                        .tpmTextStyle(.t3)
                        .foregroundStyle(palette.text.color)
                    Spacer(minLength: 8)
                    Text(colCount == 9 ? "9 列完整视图" : "6 列紧凑视图")
                        .font(.system(size: 10, weight: .medium))
                        .foregroundStyle(palette.muted.color)
                }
                tableHeader(colCount: colCount)
                Rectangle().fill(palette.seam.color).frame(height: palette.isHighContrast ? 1 : 0.5)
                if rows.isEmpty {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("暂无真实 Token 分项数据")
                            .tpmTextStyle(.t4)
                            .foregroundStyle(palette.textSecondary.color)
                        Text("完成一次 API 请求或启用本地日志采集后，此处将显示真实的输入、输出与缓存读明细。")
                            .font(.system(size: 11))
                            .foregroundStyle(palette.muted.color)
                    }
                    .padding(.vertical, 8)
                } else {
                    ForEach(Array(rows.prefix(12))) { row in
                        let selected = modelFilter == row.modelKey
                        let dimmed = modelFilter != nil && !selected
                        Button {
                            toggleModelFilter(row.modelKey)
                        } label: {
                            tableRow(row, symbol: symbol, colCount: colCount, cost: costs[row.modelKey] ?? 0, share: Double(row.dims.total) / Double(grandTotal) * 100.0)
                                .padding(.vertical, 5)
                                .padding(.horizontal, 4)
                                .background(
                                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                                        .fill(selected ? palette.softTint.color : Color.clear)
                                )
                                .opacity(dimmed ? 0.72 : 1.0)
                        }
                        .buttonStyle(.plain)
                        .tpmLinkPointer()
                        .accessibilityLabel(row.displayName)
                        .accessibilityValue(selected ? "已筛选" : "\(row.sourceLabel)，合计 \(TokenFormat.compact(row.dims.total)) Token")
                        .accessibilityAddTraits(selected ? .isSelected : [])
                    }
                }
            }
        }
    }

    static func columnWidth(colId: Int, colCount: Int) -> CGFloat? {
        if colId == 0 { return nil }
        if colCount == 9 {
            switch colId {
            case 1: return 68; case 2: return 56; case 3: return 68; case 4: return 64
            case 5: return 72; case 6: return 60; case 7: return 72; case 8: return 104
            default: return 64
            }
        }
        switch colId {
        case 1: return 64; case 3: return 60; case 4: return 56; case 5: return 64; case 8: return 68
        default: return 60
        }
    }

    static func fixedTrailingWidth(colCount: Int) -> CGFloat {
        let ids = colCount == 9 ? [1, 2, 3, 4, 5, 6, 7, 8] : [1, 3, 4, 5, 8]
        return ids.compactMap { columnWidth(colId: $0, colCount: colCount) }.reduce(0, +)
            + CGFloat(ids.count) * 4
    }

    private func tableHeader(colCount: Int) -> some View {
        let cols: [(Int, String)] = colCount == 9
            ? [(0, "模型"), (1, "来源"), (2, "请求数"), (3, "输入"), (4, "输出"), (5, "缓存读"), (6, "命中率"), (7, "估算花费"), (8, "占比与合计")]
            : [(0, "模型"), (1, "来源"), (3, "输入"), (4, "输出"), (5, "缓存读"), (8, "合计")]
        return HStack(spacing: 4) {
            ForEach(cols, id: \.0) { cid, title in
                let fixedW = Self.columnWidth(colId: cid, colCount: colCount)
                Button {
                    if sortColumn == cid { sortAscending.toggle() }
                    else { sortColumn = cid; sortAscending = false }
                } label: {
                    HStack(spacing: 2) {
                        Text(title)
                            .font(.system(size: 11, weight: sortColumn == cid ? .semibold : .regular))
                            .foregroundStyle(sortColumn == cid ? palette.accentLink.color : palette.muted.color)
                            .lineLimit(1)
                        if sortColumn == cid {
                            Image(systemName: sortAscending ? "chevron.up" : "chevron.down")
                                .font(.system(size: 10, weight: .semibold))
                                .foregroundStyle(palette.accentLink.color)
                        }
                    }
                    .frame(minWidth: fixedW == nil ? (colCount == 9 ? 170 : 150) : nil, maxWidth: fixedW == nil ? .infinity : fixedW, minHeight: 24, alignment: cid <= 1 ? .leading : .trailing)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .tpmLinkPointer()
                .accessibilityLabel("按\(title)排序")
                .accessibilityValue(sortColumn == cid ? (sortAscending ? "升序" : "降序") : "未排序")
                .accessibilityAddTraits(sortColumn == cid ? .isSelected : [])
            }
        }
    }

    private func tableRow(_ row: TokenModelRowModel, symbol: String, colCount: Int, cost: Double, share: Double) -> some View {
        HStack(spacing: 4) {
            HStack(spacing: 5) {
                BrandIconView(id: row.brandId, size: 13, theme: theme)
                Text(row.displayName).lineLimit(1)
            }
            .font(.system(size: 11, weight: .medium))
            .foregroundStyle(palette.text.color)
            .frame(minWidth: colCount == 9 ? 170 : 150, maxWidth: .infinity, alignment: .leading)
            Text(row.sourceLabel)
                .font(.system(size: 11)).foregroundStyle(palette.textSecondary.color).lineLimit(1)
                .frame(width: Self.columnWidth(colId: 1, colCount: colCount), alignment: .leading)
            if colCount == 9 { numCell("\(row.requests)", width: Self.columnWidth(colId: 2, colCount: colCount)) }
            numCell(TokenFormat.compact(row.dims.input), width: Self.columnWidth(colId: 3, colCount: colCount))
            numCell(TokenFormat.compact(row.dims.output), width: Self.columnWidth(colId: 4, colCount: colCount))
            numCell(TokenFormat.compact(row.dims.cacheRead), width: Self.columnWidth(colId: 5, colCount: colCount))
            if colCount == 9 {
                numCell(String(format: "%.1f%%", row.cacheHitRatePct), width: Self.columnWidth(colId: 6, colCount: colCount))
                numCell(cost > 0 ? String(format: "%@%.2f", symbol, cost) : "—", width: Self.columnWidth(colId: 7, colCount: colCount))
                numCell(String(format: "%.0f%% · %@", share, TokenFormat.compact(row.dims.total)), width: Self.columnWidth(colId: 8, colCount: colCount))
            } else {
                numCell(TokenFormat.compact(row.dims.total), width: Self.columnWidth(colId: 8, colCount: colCount))
            }
        }
    }

    private func numCell(_ text: String, width: CGFloat?) -> some View {
        Text(text).font(.system(size: 11).monospacedDigit()).foregroundStyle(palette.textSecondary.color).lineLimit(1).frame(width: width, alignment: .trailing)
    }
}
