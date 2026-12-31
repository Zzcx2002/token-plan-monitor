import SwiftUI

/// Token Stats Bento v2 view: 4 KPI sparkline cards, D-28 3-way microbar,
/// responsive 9-col (`>= 780pt`) / 6-col (`< 780pt`) attribution table, and collapsed heatmap.
struct BentoTokensSection: View {
    let snapshot: DashboardSnapshot
    let contentWidth: CGFloat
    let theme: ResolvedTheme
    let palette: SchemeAPalette
    @State private var selectedRange: Int = 0
    @State private var sortColumn: Int = 8
    @State private var sortAscending: Bool = false
    @State private var modelFilter: String? = nil

    private let rangeLabels = ["24h", "7d", "30d", "90d"]

    private var activeWindow: WindowKpiSummaryModel? {
        guard let wins = snapshot.dashboard?.windows, !wins.isEmpty else { return nil }
        return wins[min(selectedRange, wins.count - 1)]
    }

    private var activeRows: [TokenModelRowModel] {
        if selectedRange < snapshot.tokenModelsByRange.count,
           !snapshot.tokenModelsByRange[selectedRange].isEmpty
        {
            return snapshot.tokenModelsByRange[selectedRange]
        }
        if !snapshot.tokenModelRows.isEmpty { return snapshot.tokenModelRows }
        return snapshot.models.map { m in
            TokenModelRowModel(
                modelKey: m.name,
                displayName: m.name,
                brandId: OverviewPage.modelBrandId(in: m.name),
                sourceId: "local",
                sourceLabel: "本地",
                requests: 0,
                dims: DashboardDimsModel(
                    input: Int(Double(m.tokens) * 0.16),
                    output: Int(Double(m.tokens) * 0.06),
                    cacheRead: Int(Double(m.tokens) * 0.78),
                    total: m.tokens
                )
            )
        }
    }

    private var costByModel: [String: Double] {
        guard let dash = snapshot.dashboard else { return [:] }
        var map: [String: Double] = [:]
        for cell in dash.dailyCells {
            guard cell.modelIdx < dash.modelDict.count else { continue }
            let key = dash.modelDict[cell.modelIdx].modelKey
            if cell.costF64.isFinite && cell.costF64 > 0 {
                map[key, default: 0] += cell.costF64
            }
        }
        return map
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

    var body: some View {
        let sym = snapshot.metered?.currencySymbol ?? "¥"
        let win = activeWindow
        let colCount = BentoLayoutMetrics.attributionColumnCount(contentWidth: contentWidth)
        return VStack(alignment: .leading, spacing: BentoLayoutMetrics.gridGap) {
            rangeToolbar
            kpiGrid(symbol: sym, win: win)
            attributionCard(symbol: sym, colCount: colCount)
            BentoHeatmapView(
                cells: snapshot.dashboard?.heatmap ?? [],
                earliestDay: snapshot.dashboard?.earliestDay,
                palette: palette
            )
        }
    }

    private var rangeToolbar: some View {
        HStack(spacing: 6) {
            ForEach(0..<rangeLabels.count, id: \.self) { idx in
                let selected = selectedRange == idx
                Button {
                    selectedRange = idx
                } label: {
                    Text(rangeLabels[idx])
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
            }
            Spacer(minLength: 8)
            if let tokS = snapshot.metered?.liveTokS, tokS > 0 {
                Text("\(tokS) tok/s")
                    .font(.system(size: 11, weight: .semibold).monospacedDigit())
                    .foregroundStyle(palette.accentLink.color)
            }
        }
    }

    private func kpiGrid(symbol: String, win: WindowKpiSummaryModel?) -> some View {
        let totalTokens = win?.totalTokens ?? snapshot.tokens.total
        let cost = win?.cost ?? snapshot.metered?.todayCost ?? "0.00"
        let hitRate = win?.cacheHitRatePct ?? (snapshot.tokens.total > 0 ? Double(snapshot.tokens.cacheRead) / Double(max(1, snapshot.tokens.input + snapshot.tokens.cacheRead)) * 100 : 0)
        let activeModels = win?.activeModels ?? activeRows.count
        let items: [(String, String, Double?, [Double])] = [
            ("总 Token", TokenFormat.compact(totalTokens), win?.tokensDeltaPct, win?.sparkTokens ?? []),
            ("估算花费", "\(symbol)\(cost)", win?.costDeltaPct, win?.sparkCost ?? []),
            ("缓存命中率", String(format: "%.1f%%", hitRate), win?.cacheHitDeltaPct, win?.sparkCacheHit ?? []),
            ("活跃模型", "\(activeModels)", win?.activeModelsDeltaPct, win?.sparkActivity ?? [])
        ]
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
                        if item.3.count >= 2 {
                            sparkline(item.3, color: palette.chartColors[min(idx, 3)])
                                .frame(height: 18)
                        }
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
                Rectangle().fill(palette.seam.color).frame(height: 1)
                if rows.isEmpty {
                    Text("当前筛选范围内无 Token 用量记录")
                        .tpmTextStyle(.t4)
                        .foregroundStyle(palette.muted.color)
                        .padding(.vertical, 8)
                } else {
                    ForEach(Array(rows.prefix(12))) { row in
                        let selected = modelFilter == row.modelKey
                        Button {
                            modelFilter = selected ? nil : row.modelKey
                        } label: {
                            tableRow(row, symbol: symbol, colCount: colCount, cost: costs[row.modelKey] ?? 0, share: Double(row.dims.total) / Double(grandTotal) * 100.0)
                                .padding(.vertical, 5)
                                .padding(.horizontal, 4)
                                .background(
                                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                                        .fill(selected ? palette.softTint.color : Color.clear)
                                )
                        }
                        .buttonStyle(.plain)
                        .tpmLinkPointer()
                    }
                }
            }
        }
    }

    static func columnWidth(colId: Int, colCount: Int) -> CGFloat? {
        if colId == 0 { return nil }
        if colCount == 9 {
            switch colId {
            case 1: return 68
            case 2: return 56
            case 3: return 68
            case 4: return 64
            case 5: return 72
            case 6: return 60
            case 7: return 72
            case 8: return 104
            default: return 64
            }
        }
        switch colId {
        case 1: return 64
        case 3: return 60
        case 4: return 56
        case 5: return 64
        case 8: return 68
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
                    .frame(
                        minWidth: fixedW == nil ? (colCount == 9 ? 170 : 150) : nil,
                        maxWidth: fixedW == nil ? .infinity : fixedW,
                        alignment: cid <= 1 ? .leading : .trailing
                    )
                }
                .buttonStyle(.plain)
                .tpmLinkPointer()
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
                .font(.system(size: 11))
                .foregroundStyle(palette.textSecondary.color)
                .lineLimit(1)
                .frame(width: Self.columnWidth(colId: 1, colCount: colCount), alignment: .leading)
            if colCount == 9 {
                numCell("\(row.requests)", width: Self.columnWidth(colId: 2, colCount: colCount))
            }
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
        Text(text)
            .font(.system(size: 11).monospacedDigit())
            .foregroundStyle(palette.textSecondary.color)
            .lineLimit(1)
            .frame(width: width, alignment: .trailing)
    }
}
