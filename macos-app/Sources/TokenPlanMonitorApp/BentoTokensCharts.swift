import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct BentoTokensTrendCard: View {
    let buckets: [BentoTrendBucket]
    let rangeLabel: String
    let currencySymbol: String
    let palette: SchemeAPalette
    @State private var activeIndex: Int? = nil

    private var avgTotal: Double {
        guard !buckets.isEmpty else { return 0 }
        return Double(buckets.reduce(0) { $0 + $1.total }) / Double(buckets.count)
    }

    var body: some View {
        let maxVal = max(1, buckets.map(\.total).max() ?? 1)
        let inspected = activeIndex.flatMap { $0 >= 0 && $0 < buckets.count ? buckets[$0] : nil }
        return SchemeACard(palette: palette, padding: 14) {
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 8) {
                    Text("用量趋势（\(rangeLabel)）")
                        .tpmTextStyle(.t3)
                        .foregroundStyle(palette.text.color)
                    if !buckets.isEmpty {
                        if let b = inspected {
                            Text("\(b.label) · 合计 \(TokenFormat.compact(b.total)) · \(currencySymbol)\(String(format: "%.2f", b.cost))")
                                .font(.system(size: 10, weight: .semibold).monospacedDigit())
                                .foregroundStyle(palette.textSecondary.color)
                                .lineLimit(1)
                        } else {
                            Text("均值 \(TokenFormat.compact(Int(avgTotal.rounded())))")
                                .font(.system(size: 10, weight: .medium).monospacedDigit())
                                .foregroundStyle(palette.muted.color)
                                .lineLimit(1)
                        }
                    }
                    Spacer(minLength: 4)
                    legendDot("输入", palette.chartColors[0])
                    legendDot("输出", palette.chartColors[1])
                    legendDot("缓存读", palette.chartColors[2])
                }
                if buckets.isEmpty {
                    Text("当前筛选条件下暂无趋势数据。")
                        .font(.system(size: 11))
                        .foregroundStyle(palette.muted.color)
                        .frame(maxWidth: .infinity, minHeight: 152, alignment: .center)
                } else {
                    chartCanvas(maxVal: maxVal)
                        .frame(height: 140)
                        .accessibilityElement(children: .ignore)
                        .accessibilityLabel("Token 用量趋势图，\(rangeLabel)，共 \(buckets.count) 个分桶，均值 \(TokenFormat.compact(Int(avgTotal.rounded())))")
                    HStack(spacing: 6) {
                        Text(buckets.first?.label ?? "")
                            .font(.system(size: 10, weight: .medium).monospacedDigit())
                            .foregroundStyle(palette.muted.color)
                        Spacer(minLength: 4)
                        if buckets.count >= 3 {
                            Text(buckets[buckets.count / 2].label)
                                .font(.system(size: 10, weight: .medium).monospacedDigit())
                                .foregroundStyle(palette.muted.color)
                                .lineLimit(1)
                        }
                        Spacer(minLength: 4)
                        Text(buckets.last?.label ?? "")
                            .font(.system(size: 10, weight: .medium).monospacedDigit())
                            .foregroundStyle(palette.muted.color)
                    }
                }
            }
            .frame(minHeight: 204, alignment: .topLeading)
        }
    }

    private func legendDot(_ title: String, _ color: RGBA) -> some View {
        HStack(spacing: 3) {
            Circle().fill(color.color).frame(width: 6, height: 6)
            Text(title)
                .font(.system(size: 10))
                .foregroundStyle(palette.muted.color)
        }
    }

    private func chartCanvas(maxVal: Int) -> some View {
        HStack(alignment: .bottom, spacing: 2) {
            ForEach(Array(buckets.enumerated()), id: \.element.id) { idx, bucket in
                let isDimmed = activeIndex != nil && activeIndex != idx
                GeometryReader { geo in
                    let h = max(1, geo.size.height)
                    let iH = h * CGFloat(bucket.input) / CGFloat(maxVal)
                    let oH = h * CGFloat(bucket.output) / CGFloat(maxVal)
                    let cH = h * CGFloat(bucket.cacheRead) / CGFloat(maxVal)
                    VStack(spacing: 0) {
                        Spacer(minLength: 0)
                        if cH > 0 { Rectangle().fill(palette.chartColors[2].color).frame(height: max(1, cH)) }
                        if oH > 0 { Rectangle().fill(palette.chartColors[1].color).frame(height: max(1, oH)) }
                        if iH > 0 { Rectangle().fill(palette.chartColors[0].color).frame(height: max(1, iH)) }
                    }
                    .clipShape(RoundedRectangle(cornerRadius: 2, style: .continuous))
                    .opacity(isDimmed ? 0.58 : 1.0)
                }
                .contentShape(Rectangle())
                .onHover { hovering in
                    if hovering { activeIndex = idx }
                    else if activeIndex == idx { activeIndex = nil }
                }
                .onTapGesture {
                    activeIndex = (activeIndex == idx) ? nil : idx
                }
            }
        }
        .overlay(alignment: .bottom) {
            if avgTotal > 0 {
                GeometryReader { geo in
                    let y = max(1, geo.size.height * (1.0 - CGFloat(avgTotal) / CGFloat(maxVal)))
                    Path { p in
                        p.move(to: CGPoint(x: 0, y: y))
                        p.addLine(to: CGPoint(x: geo.size.width, y: y))
                    }
                    .stroke(palette.muted.color.opacity(0.8), style: StrokeStyle(lineWidth: 1, dash: [4, 3]))
                }
                .allowsHitTesting(false)
            }
        }
    }
}

struct BentoTokensShareCard: View {
    let slices: [BentoModelShareSlice]
    let modelFilter: String?
    let theme: ResolvedTheme
    let palette: SchemeAPalette
    let onToggleModel: (String) -> Void

    var body: some View {
        SchemeACard(palette: palette, padding: 14) {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Text("模型占比")
                        .tpmTextStyle(.t3)
                        .foregroundStyle(palette.text.color)
                    Spacer(minLength: 4)
                    Text("点击切片联动筛选")
                        .font(.system(size: 10))
                        .foregroundStyle(palette.muted.color)
                }
                if slices.isEmpty {
                    Text("暂无模型占比数据。")
                        .font(.system(size: 11))
                        .foregroundStyle(palette.muted.color)
                        .frame(maxWidth: .infinity, minHeight: 152, alignment: .center)
                } else {
                    segmentedBar
                    VStack(spacing: 4) {
                        ForEach(Array(slices.enumerated()), id: \.element.id) { idx, slice in
                            sliceRow(slice, color: palette.chartColors[idx % palette.chartColors.count])
                        }
                    }
                }
            }
            .frame(minHeight: 204, alignment: .topLeading)
        }
    }

    private var segmentedBar: some View {
        let gap: CGFloat = 2
        let count = slices.count
        let total = max(1, slices.reduce(0) { $0 + $1.tokens })
        return GeometryReader { geo in
            let avail = max(0, geo.size.width - gap * CGFloat(max(0, count - 1)))
            HStack(spacing: gap) {
                ForEach(Array(slices.enumerated()), id: \.element.id) { idx, slice in
                    let isSelected = modelFilter != nil && slice.modelKey == modelFilter
                    let isDimmed = modelFilter != nil && !isSelected
                    let w = max(2, avail * CGFloat(slice.tokens) / CGFloat(total))
                    RoundedRectangle(cornerRadius: 2.5, style: .continuous)
                        .fill(palette.chartColors[idx % palette.chartColors.count].color.opacity(isDimmed ? 0.58 : 1.0))
                        .frame(width: min(avail, w), height: 8)
                        .contentShape(Rectangle())
                        .onTapGesture {
                            if let key = slice.modelKey { onToggleModel(key) }
                        }
                }
            }
        }
        .frame(height: 8)
    }

    private func sliceRow(_ slice: BentoModelShareSlice, color: RGBA) -> some View {
        let isSelected = modelFilter != nil && slice.modelKey == modelFilter
        let isDimmed = modelFilter != nil && !isSelected
        return Button {
            if let key = slice.modelKey { onToggleModel(key) }
        } label: {
            HStack(spacing: 6) {
                Circle().fill(color.color).frame(width: 7, height: 7)
                Text(slice.displayName)
                    .font(.system(size: 11, weight: isSelected ? .semibold : .medium))
                    .foregroundStyle(palette.text.color)
                    .lineLimit(1)
                Spacer(minLength: 4)
                Text(String(format: "%.1f%%", slice.sharePct))
                    .font(.system(size: 11, weight: .semibold).monospacedDigit())
                    .foregroundStyle(palette.textSecondary.color)
                Text(TokenFormat.compact(slice.tokens))
                    .font(.system(size: 10).monospacedDigit())
                    .foregroundStyle(palette.muted.color)
                    .frame(width: 46, alignment: .trailing)
            }
            .padding(.horizontal, 6)
            .padding(.vertical, 4)
            .background(
                RoundedRectangle(cornerRadius: 6, style: .continuous)
                    .fill(isSelected ? palette.softTint.color : Color.clear)
            )
            .opacity(isDimmed ? 0.58 : 1.0)
        }
        .buttonStyle(.plain)
        .disabled(slice.modelKey == nil)
        .accessibilityLabel(slice.displayName)
        .accessibilityValue(isSelected ? "已筛选" : String(format: "占比 %.1f%%", slice.sharePct))
        .accessibilityAddTraits(isSelected ? .isSelected : [])
    }
}

@MainActor
enum BentoTokensExporter {
    static func exportCSV(
        runtime: FFIBridge.Runtime?,
        selectedRange: Int,
        saveFileHandler: ((String, Data) -> Result<URL, Error>)?
    ) -> (text: String?, isError: Bool) {
        guard let runtime else {
            return ("当前为离线预览模式，无法导出服务端 CSV。", true)
        }
        let days = BentoTokensAnalytics.rangeDaySpan(selectedRange: selectedRange)
        let resp = runtime.dispatchJSON([
            "cmd": "export_metered_csv",
            "payload": ["days": days, "with_bom": true]
        ])
        guard (resp["ok"] as? Bool) == true, let csv = resp["csv"] as? String else {
            return ((resp["error_zh"] as? String) ?? "导出 CSV 失败。", true)
        }
        let rowCount = (resp["row_count"] as? Int) ?? 0
        let fileName = "token-usage-\(BentoTokensAnalytics.rangeLabel(selectedRange: selectedRange)).csv"
        return persist(
            defaultName: fileName,
            data: Data(csv.utf8),
            ext: "csv",
            summary: "已导出 CSV（\(rowCount) 条）",
            saveFileHandler: saveFileHandler
        )
    }

    static func exportJSON(
        selectedRange: Int,
        sourceFilter: String,
        modelFilter: String?,
        symbol: String,
        rows: [TokenModelRowModel],
        costs: [String: Double],
        buckets: [BentoTrendBucket],
        saveFileHandler: ((String, Data) -> Result<URL, Error>)?
    ) -> (text: String?, isError: Bool) {
        do {
            let data = try BentoTokensAnalytics.buildExportJSON(
                selectedRange: selectedRange,
                sourceFilter: sourceFilter,
                modelFilter: modelFilter,
                currencySymbol: symbol,
                rows: rows,
                costs: costs,
                buckets: buckets
            )
            let fileName = "token-usage-\(BentoTokensAnalytics.rangeLabel(selectedRange: selectedRange)).json"
            return persist(
                defaultName: fileName,
                data: data,
                ext: "json",
                summary: "已导出 JSON（\(rows.count) 项模型）",
                saveFileHandler: saveFileHandler
            )
        } catch {
            return ("导出 JSON 编码失败：\(error.localizedDescription)", true)
        }
    }

    private static func persist(
        defaultName: String,
        data: Data,
        ext: String,
        summary: String,
        saveFileHandler: ((String, Data) -> Result<URL, Error>)?
    ) -> (text: String?, isError: Bool) {
        if let saveFileHandler {
            switch saveFileHandler(defaultName, data) {
            case .success(let url):
                return ("\(summary)：\(url.lastPathComponent)", false)
            case .failure(let err):
                return ("保存失败：\(err.localizedDescription)", true)
            }
        }
        let panel = NSSavePanel()
        panel.nameFieldStringValue = defaultName
        panel.allowedContentTypes = [ext == "csv" ? .commaSeparatedText : .json]
        guard panel.runModal() == .OK, let url = panel.url else { return (nil, false) }
        do {
            try data.write(to: url, options: .atomic)
            return ("\(summary)：\(url.lastPathComponent)", false)
        } catch {
            return ("保存失败：\(error.localizedDescription)", true)
        }
    }
}
