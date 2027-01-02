import Foundation
import SwiftUI

enum HistoryRangeKind: String, CaseIterable, Equatable, Identifiable {
    case h24 = "24h"
    case d7 = "7d"
    case d30 = "30d"
    case d90 = "90d"

    var id: String { rawValue }

    var days: Int {
        switch self {
        case .h24: return 1
        case .d7: return 7
        case .d30: return 30
        case .d90: return 90
        }
    }
}

enum HistoryTabKind: String, CaseIterable, Equatable, Identifiable {
    case plan = "套餐"
    case metered = "按量"

    var id: String { rawValue }
}

/// Exact Wave H3 frozen WCAG-verified dashed-line colors for `HistoryView` (`P1-3`).
enum HistoryChartColors {
    static func resetLineColor(isDark: Bool, isHighContrast: Bool) -> RGBA {
        switch (isDark, isHighContrast) {
        case (false, false): return RGBA(hex: "#64748B")
        case (true, false): return RGBA(hex: "#94A3B8")
        case (false, true): return RGBA(hex: "#5E626E")
        case (true, true): return RGBA(hex: "#9AA0B0")
        }
    }

    static func thresholdLineColor(isDark: Bool, isHighContrast: Bool) -> RGBA {
        switch (isDark, isHighContrast) {
        case (false, false): return RGBA(hex: "#B45309")
        case (true, false): return RGBA(hex: "#FBBF24")
        case (false, true): return RGBA(hex: "#7C2D12")
        case (true, true): return RGBA(hex: "#FCD34D")
        }
    }

    /// Exact Wave H4-A §2.1 X-axis tick text colors (Std AA / HC AAA).
    static func axisTickColor(isDark: Bool, isHighContrast: Bool) -> RGBA {
        switch (isDark, isHighContrast) {
        case (false, false): return RGBA(hex: "#525D70")
        case (true, false): return RGBA(hex: "#9AA3B5")
        case (false, true): return RGBA(hex: "#353840")
        case (true, true): return RGBA(hex: "#CFD6E4")
        }
    }
}

struct HistoryXAxisTick: Equatable, Identifiable {
    let id: Int
    let xNorm: Double
    let label: String
}

enum HistoryXAxisTickBuilder {
    static let minSlotWidth: CGFloat = 44.0
    static let minHorizontalGap: CGFloat = 8.0

    static func estimatedLabelWidth(for label: String) -> CGFloat {
        max(32.0, CGFloat(label.count) * 6.5)
    }

    static func targetTickBounds(for rangeLabel: String) -> ClosedRange<Int> {
        switch rangeLabel {
        case "24h": return 4...6
        case "7d": return 4...7
        case "30d", "90d": return 4...6
        default: return 4...6
        }
    }

    static func formatLabel(_ raw: String, rangeLabel: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "" }
        if rangeLabel == "24h" {
            let parts = trimmed.split(whereSeparator: { $0 == "T" || $0 == " " })
            if let timePart = parts.last(where: { $0.contains(":") }) {
                let comps = timePart.split(separator: ":")
                if comps.count >= 2 {
                    return "\(comps[0].prefix(2)):\(comps[1].prefix(2))"
                }
            }
            return trimmed
        }
        let datePart = trimmed.split(whereSeparator: { $0 == "T" || $0 == " " }).first.map(String.init) ?? trimmed
        let normalized = datePart.replacingOccurrences(of: "/", with: "-")
        let segs = normalized.split(separator: "-")
        if segs.count >= 3, segs[0].count == 4 {
            return "\(segs[1].prefix(2))-\(segs[2].prefix(2))"
        }
        if segs.count == 2 {
            return "\(segs[0].prefix(2))-\(segs[1].prefix(2))"
        }
        return normalized
    }

    static func buildTicks(
        samples: [(xNorm: Double, rawLabel: String)],
        rangeLabel: String,
        plotWidth: CGFloat
    ) -> [HistoryXAxisTick] {
        let sorted = samples
            .filter { $0.xNorm.isFinite }
            .map { (xNorm: max(0.0, min(1.0, $0.xNorm)), label: formatLabel($0.rawLabel, rangeLabel: rangeLabel)) }
            .filter { !$0.label.isEmpty }
            .sorted { $0.xNorm < $1.xNorm }
        guard !sorted.isEmpty else { return [] }

        var unique: [(xNorm: Double, label: String)] = []
        for item in sorted {
            if let last = unique.last, last.label == item.label {
                continue
            }
            unique.append(item)
        }
        guard unique.count > 1 else {
            return [HistoryXAxisTick(id: 0, xNorm: unique[0].xNorm, label: unique[0].label)]
        }

        let effectiveWidth = max(plotWidth, 88.0)
        let maxByWidth = max(2, Int(floor(effectiveWidth / minSlotWidth)))
        let bounds = targetTickBounds(for: rangeLabel)
        let preferredMax = rangeLabel == "7d" ? bounds.upperBound : min(bounds.upperBound, 5)
        let targetCount: Int
        if unique.count <= 2 || maxByWidth <= 2 {
            targetCount = 2
        } else {
            targetCount = min(unique.count, min(max(bounds.lowerBound, preferredMax), maxByWidth))
        }

        var selectedIndices: [Int] = [0]
        if targetCount > 2 {
            let startX = unique[0].xNorm
            let spanX = max(0.0001, unique[unique.count - 1].xNorm - startX)
            var used = Set<Int>([0, unique.count - 1])
            for i in 1..<(targetCount - 1) {
                let goal = startX + spanX * Double(i) / Double(targetCount - 1)
                let candidates = (1..<(unique.count - 1)).filter { !used.contains($0) }
                if let best = candidates.min(by: { abs(unique[$0].xNorm - goal) < abs(unique[$1].xNorm - goal) }) {
                    selectedIndices.append(best)
                    used.insert(best)
                }
            }
        }
        selectedIndices.append(unique.count - 1)
        selectedIndices.sort()

        func span(for idx: Int) -> (left: CGFloat, right: CGFloat) {
            let item = unique[idx]
            let w = estimatedLabelWidth(for: item.label)
            if idx == selectedIndices.first && item.xNorm <= 0.05 {
                return (0, min(effectiveWidth, w))
            }
            if idx == selectedIndices.last && item.xNorm >= 0.95 {
                return (max(0, effectiveWidth - w), effectiveWidth)
            }
            let center = max(w * 0.5, min(effectiveWidth - w * 0.5, CGFloat(item.xNorm) * effectiveWidth))
            return (center - w * 0.5, center + w * 0.5)
        }

        guard let firstIdx = selectedIndices.first, let lastIdx = selectedIndices.last else { return [] }
        let lastSpan = span(for: lastIdx)
        var kept: [Int] = [firstIdx]
        var prevRight = span(for: firstIdx).right
        for idx in selectedIndices.dropFirst().dropLast() {
            let s = span(for: idx)
            if s.left - prevRight >= minHorizontalGap && lastSpan.left - s.right >= minHorizontalGap {
                kept.append(idx)
                prevRight = s.right
            }
        }
        if lastIdx != firstIdx {
            kept.append(lastIdx)
        }

        return kept.enumerated().map { offset, idx in
            HistoryXAxisTick(id: offset, xNorm: unique[idx].xNorm, label: unique[idx].label)
        }
    }
}

struct HistoryXAxisTicksRow: View {
    let samples: [(xNorm: Double, rawLabel: String)]
    let rangeLabel: String
    let palette: SchemeAPalette

    var body: some View {
        let tickColor = HistoryChartColors.axisTickColor(
            isDark: palette.isDark,
            isHighContrast: palette.isHighContrast
        ).color
        GeometryReader { geo in
            let plotWidth = max(1, geo.size.width)
            let ticks = HistoryXAxisTickBuilder.buildTicks(
                samples: samples,
                rangeLabel: rangeLabel,
                plotWidth: plotWidth
            )
            ZStack(alignment: .topLeading) {
                ForEach(Array(ticks.enumerated()), id: \.element.id) { idx, tick in
                    let estW = HistoryXAxisTickBuilder.estimatedLabelWidth(for: tick.label)
                    let centerX: CGFloat = {
                        if idx == 0 && tick.xNorm <= 0.05 {
                            return min(plotWidth - estW * 0.5, estW * 0.5)
                        }
                        if idx == ticks.count - 1 && tick.xNorm >= 0.95 {
                            return max(estW * 0.5, plotWidth - estW * 0.5)
                        }
                        let rawX = CGFloat(tick.xNorm) * plotWidth
                        return max(estW * 0.5, min(plotWidth - estW * 0.5, rawX))
                    }()
                    Text(tick.label)
                        .font(.system(size: 10, weight: .medium).monospacedDigit())
                        .foregroundStyle(tickColor)
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                        .position(x: centerX, y: 8)
                }
            }
        }
        .frame(height: 16)
    }
}

extension FFIBridge.Runtime {
    func queryHistory(
        range: HistoryRangeKind,
        accountId: String?
    ) -> (detail: HistoryDetailModel?, warningZh: String?, errorZh: String?) {
        var payload: [String: Any] = [
            "range": range.rawValue,
            "days": range.days
        ]
        if let accountId, !accountId.isEmpty, accountId != "all" {
            payload["account_id"] = accountId
        }
        let resp = dispatchJSON(["cmd": "query_history", "payload": payload])
        guard (resp["ok"] as? Bool) == true else {
            return (nil, nil, (resp["error_zh"] as? String) ?? "读取历史数据失败。")
        }
        let detail = FFIDashboardAdapter.parseHistoryDetail(resp)
        return (detail, resp["prefs_warning_zh"] as? String, nil)
    }

    func refreshOfflineProvider(
        provider: String? = nil
    ) -> (refreshedCount: Int, warningZh: String?, errorZh: String?) {
        var payload: [String: Any] = [:]
        if let provider, !provider.isEmpty {
            payload["provider"] = provider
        }
        let resp = dispatchJSON(["cmd": "refresh_offline_provider", "payload": payload])
        guard (resp["ok"] as? Bool) == true else {
            return (0, nil, (resp["error_zh"] as? String) ?? "刷新本地来源失败。")
        }
        let refreshed = (resp["refreshed"] as? [[String: Any]]) ?? []
        return (refreshed.count, resp["prefs_warning_zh"] as? String, nil)
    }
}

struct HistoryPlanChartView: View {
    let cycles: [HistoryCycleModel]
    let resetMarksX: [Double]
    let thresholdPct: Double
    let rangeLabel: String
    let palette: SchemeAPalette
    var onRefreshOffline: (() -> Void)? = nil

    private var totalSamples: Int {
        cycles.reduce(0) { $0 + $1.samples.count }
    }

    private var latestRemainingPct: Double? {
        cycles.compactMap { $0.samples.last?.remainingPct }.last
    }

    private var accessibilitySummary: String {
        let remStr = latestRemainingPct.map { String(format: "%.1f%%", $0) } ?? "暂无"
        return "套餐余量历史，区间 \(rangeLabel)，共 \(cycles.count) 段周期 \(totalSamples) 个采样点，最新剩余 \(remStr)，重置断线 \(resetMarksX.count) 处，告警阈值 \(Int(thresholdPct.rounded()))%"
    }

    private var axisSamples: [(xNorm: Double, rawLabel: String)] {
        cycles.flatMap { cycle in
            cycle.samples.map { (xNorm: $0.xNorm, rawLabel: $0.timestampLabel) }
        }
    }

    var body: some View {
        let resetColor = HistoryChartColors.resetLineColor(
            isDark: palette.isDark,
            isHighContrast: palette.isHighContrast
        )
        let thresholdColor = HistoryChartColors.thresholdLineColor(
            isDark: palette.isDark,
            isHighContrast: palette.isHighContrast
        )
        let clampedThreshold = max(0, min(100, thresholdPct))
        if totalSamples == 0 {
            VStack(spacing: 8) {
                Image(systemName: "chart.xyaxis.line")
                    .font(.system(size: 20, weight: .medium))
                    .foregroundStyle(palette.muted.color)
                Text("当前区间（\(rangeLabel)）暂无套餐历史采样")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(palette.textSecondary.color)
                Text("完成首次配额轮询或刷新本地来源后，此处将展示余量趋势、重置断线与告警阈值。")
                    .font(.system(size: 11))
                    .foregroundStyle(palette.muted.color)
                    .multilineTextAlignment(.center)
                if let onRefreshOffline {
                    Button("刷新本地来源", action: onRefreshOffline)
                        .buttonStyle(.bordered)
                        .controlSize(.small)
                }
            }
            .frame(maxWidth: .infinity, minHeight: 184)
            .padding(12)
        } else {
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 6) {
                    VStack(alignment: .trailing) {
                        Text("100%")
                        Spacer()
                        Text("50%")
                        Spacer()
                        Text("0%")
                    }
                    .font(.system(size: 10).monospacedDigit())
                    .foregroundStyle(palette.muted.color)
                    .frame(width: 34, height: 180)

                    Canvas { ctx, size in
                        let w = max(1, size.width)
                        let h = max(1, size.height)

                        // Subtle horizontal baseline grid.
                        for frac in [0.0, 0.5, 1.0] {
                            let y = h * CGFloat(frac)
                            var grid = Path()
                            grid.move(to: CGPoint(x: 0, y: y))
                            grid.addLine(to: CGPoint(x: w, y: y))
                            ctx.stroke(grid, with: .color(palette.seam.color), lineWidth: 0.5)
                        }

                        // Vertical dashed reset-line breaks (`reset_marks_x`).
                        for mark in resetMarksX where mark.isFinite {
                            let x = max(0, min(1, mark)) * w
                            var line = Path()
                            line.move(to: CGPoint(x: x, y: 0))
                            line.addLine(to: CGPoint(x: x, y: h))
                            ctx.stroke(
                                line,
                                with: .color(resetColor.color),
                                style: StrokeStyle(lineWidth: 1.2, dash: [4, 3])
                            )
                        }

                        // Horizontal dashed alert threshold line (`threshold_pct`).
                        let threshY = h * CGFloat(1.0 - clampedThreshold / 100.0)
                        var thresh = Path()
                        thresh.move(to: CGPoint(x: 0, y: threshY))
                        thresh.addLine(to: CGPoint(x: w, y: threshY))
                        ctx.stroke(
                            thresh,
                            with: .color(thresholdColor.color),
                            style: StrokeStyle(lineWidth: 1.3, dash: [5, 3])
                        )

                        // Cycle series curves.
                        for (cIdx, cycle) in cycles.enumerated() {
                            let pts = cycle.samples.filter { $0.xNorm.isFinite && $0.remainingPct.isFinite }
                            guard !pts.isEmpty else { continue }
                            let color = palette.chartColors[cIdx % palette.chartColors.count]
                            var path = Path()
                            for (pIdx, s) in pts.enumerated() {
                                let x = max(0, min(1, s.xNorm)) * w
                                let y = h * CGFloat(1.0 - max(0, min(100, s.remainingPct)) / 100.0)
                                if pIdx == 0 {
                                    path.move(to: CGPoint(x: x, y: y))
                                } else {
                                    path.addLine(to: CGPoint(x: x, y: y))
                                }
                            }
                            if pts.count > 1 {
                                ctx.stroke(
                                    path,
                                    with: .color(color.color),
                                    style: StrokeStyle(lineWidth: 2.0, lineCap: .round, lineJoin: .round)
                                )
                            }
                            if let last = pts.last {
                                let lx = max(0, min(1, last.xNorm)) * w
                                let ly = h * CGFloat(1.0 - max(0, min(100, last.remainingPct)) / 100.0)
                                let dot = CGRect(x: lx - 3, y: ly - 3, width: 6, height: 6)
                                ctx.fill(Path(ellipseIn: dot), with: .color(color.color))
                            }
                        }
                    }
                    .frame(height: 180)
                    .frame(maxWidth: .infinity)
                }

                HistoryXAxisTicksRow(
                    samples: axisSamples,
                    rangeLabel: rangeLabel,
                    palette: palette
                )
                .padding(.leading, 40)

                HStack(spacing: 10) {
                    Text("告警阈值 \(Int(clampedThreshold.rounded()))%")
                        .font(.system(size: 10, weight: .semibold).monospacedDigit())
                        .foregroundStyle(thresholdColor.color)
                    if !resetMarksX.isEmpty {
                        Text("重置断线 \(resetMarksX.count) 处")
                            .font(.system(size: 10, weight: .medium).monospacedDigit())
                            .foregroundStyle(resetColor.color)
                    }
                    Spacer(minLength: 4)
                    if let rem = latestRemainingPct {
                        Text(String(format: "最新剩余 %.1f%%", rem))
                            .font(.system(size: 10, weight: .semibold).monospacedDigit())
                            .foregroundStyle(palette.textSecondary.color)
                    }
                }
            }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(accessibilitySummary)
        }
    }
}

struct HistoryMeteredChartView: View {
    let points: [MeteredHistoryPointModel]
    let dailyBudget: Double?
    let currencySymbol: String
    let rangeLabel: String
    let palette: SchemeAPalette

    private var accessibilitySummary: String {
        let total = points.reduce(0) { $0 + $1.tokens }
        return "按量历史趋势，区间 \(rangeLabel)，共 \(points.count) 个分桶，合计 \(TokenFormat.compact(total)) Token"
    }

    var body: some View {
        if points.isEmpty {
            VStack(spacing: 8) {
                Image(systemName: "chart.bar")
                    .font(.system(size: 20, weight: .medium))
                    .foregroundStyle(palette.muted.color)
                Text("当前区间（\(rangeLabel)）暂无按量历史记录")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(palette.textSecondary.color)
                Text("产生 API 请求或启用本地日志采集后，此处将按桶展示输入、输出与缓存读明细。")
                    .font(.system(size: 11))
                    .foregroundStyle(palette.muted.color)
                    .multilineTextAlignment(.center)
            }
            .frame(maxWidth: .infinity, minHeight: 184)
            .padding(12)
        } else {
            let maxVal = max(1, points.map { $0.dims.total }.max() ?? 1)
            VStack(alignment: .leading, spacing: 6) {
                HStack(alignment: .bottom, spacing: 4) {
                    ForEach(Array(points.enumerated()), id: \.offset) { _, p in
                        GeometryReader { geo in
                            let h = max(1, geo.size.height)
                            let iH = h * CGFloat(p.dims.input) / CGFloat(maxVal)
                            let oH = h * CGFloat(p.dims.output) / CGFloat(maxVal)
                            let cH = h * CGFloat(p.dims.cacheRead) / CGFloat(maxVal)
                            VStack(spacing: 0) {
                                Spacer(minLength: 0)
                                if cH > 0 { Rectangle().fill(palette.chartColors[2].color).frame(height: max(1, cH)) }
                                if oH > 0 { Rectangle().fill(palette.chartColors[1].color).frame(height: max(1, oH)) }
                                if iH > 0 { Rectangle().fill(palette.chartColors[0].color).frame(height: max(1, iH)) }
                            }
                            .clipShape(RoundedRectangle(cornerRadius: 2.5, style: .continuous))
                        }
                        .help("\(p.bucket) · \(TokenFormat.compact(p.dims.total)) · \(currencySymbol)\(p.cost)")
                    }
                }
                .frame(height: 176)

                HistoryXAxisTicksRow(
                    samples: points.enumerated().map { idx, p in
                        let xNorm = points.count > 1 ? Double(idx) / Double(points.count - 1) : 0.5
                        return (xNorm: xNorm, rawLabel: p.bucket)
                    },
                    rangeLabel: rangeLabel,
                    palette: palette
                )

                if let budget = dailyBudget, budget.isFinite, budget > 0 {
                    HStack {
                        Spacer()
                        Text(String(format: "日预算 %@%.2f", currencySymbol, budget))
                            .font(.system(size: 10, weight: .medium).monospacedDigit())
                            .foregroundStyle(palette.textSecondary.color)
                    }
                }
            }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(accessibilitySummary)
        }
    }
}
