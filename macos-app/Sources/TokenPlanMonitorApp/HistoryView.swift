import SwiftUI

struct HistoryPage: View {
    let snapshot: DashboardSnapshot
    var runtime: FFIBridge.Runtime? = nil
    @TPMTheme private var theme
    @Environment(\.tpmPaletteId) private var paletteId

    @State private var selectedTab: HistoryTabKind = .plan
    @State private var selectedRange: HistoryRangeKind = .d7
    @State private var selectedAccountId: String = "all"
    @State private var liveDetail: HistoryDetailModel? = nil
    @State private var isLoading: Bool = false
    @State private var isRefreshingOffline: Bool = false
    @State private var statusBannerText: String? = nil
    @State private var statusBannerIsError: Bool = false
    @State private var detailExpanded: Bool = false
    @State private var querySequence: Int = 0

    private var palette: SchemeAPalette {
        SchemeAPalette.resolve(selected: paletteId, theme: theme)
    }

    private var effectiveDetail: HistoryDetailModel? {
        liveDetail ?? snapshot.historyDetail
    }

    private var currencySymbol: String {
        effectiveDetail?.currencySymbol ?? snapshot.metered?.currencySymbol ?? "¥"
    }

    private var effectiveMeteredPoints: [MeteredHistoryPointModel] {
        if let pts = effectiveDetail?.meteredPoints, !pts.isEmpty {
            return pts
        }
        return snapshot.history.map { point in
            let denom = point.input + point.cacheRead
            let hit = denom > 0 ? Double(point.cacheRead) / Double(denom) * 100.0 : 0.0
            return MeteredHistoryPointModel(
                bucket: point.label,
                isOfficial: false,
                cost: "0",
                tokens: point.total,
                cacheRatePct: hit,
                dims: TokenTotals(input: point.input, output: point.output, cacheRead: point.cacheRead)
            )
        }
    }

    private var effectivePlanCycles: [HistoryCycleModel] {
        effectiveDetail?.cycles ?? []
    }

    private var resetMarksX: [Double] {
        effectiveDetail?.resetMarksX ?? []
    }

    private var thresholdPct: Double {
        effectiveDetail?.thresholdPct ?? Double(snapshot.configSettings?.alert.thresholdPercent ?? 10)
    }

    private var accountOptions: [AccountOptionModel] {
        var opts = [AccountOptionModel(id: "all", label: "全部账号")]
        if selectedTab == .plan {
            for acc in snapshot.accounts {
                opts.append(AccountOptionModel(id: acc.id, label: acc.name))
            }
        } else if let mOpts = effectiveDetail?.meteredAccountOptions {
            for o in mOpts where o.id != "all" {
                opts.append(o)
            }
        }
        return opts
    }

    private var detailRowCount: Int {
        if selectedTab == .plan {
            return effectivePlanCycles.reduce(0) { $0 + $1.samples.count }
        }
        return effectiveMeteredPoints.count
    }

    var body: some View {
        let p = palette
        VStack(alignment: .leading, spacing: 12) {
            toolbar(palette: p)
            if let statusBannerText {
                statusBanner(text: statusBannerText, isError: statusBannerIsError, palette: p)
            }
            chartCard(palette: p)
            detailDisclosureCard(palette: p)
        }
        .onAppear {
            if effectivePlanCycles.isEmpty && !effectiveMeteredPoints.isEmpty && runtime == nil {
                selectedTab = .metered
            }
            fetchHistoryIfLive()
        }
        .onChange(of: selectedRange) { _, _ in fetchHistoryIfLive() }
        .onChange(of: selectedAccountId) { _, _ in fetchHistoryIfLive() }
        .onChange(of: selectedTab) { _, _ in
            if !accountOptions.contains(where: { $0.id == selectedAccountId }) {
                selectedAccountId = "all"
            }
        }
        .onChange(of: snapshot.revision) { _, _ in fetchHistoryIfLive() }
    }

    private func toolbar(palette p: SchemeAPalette) -> some View {
        HStack(spacing: 8) {
            HStack(spacing: 2) {
                ForEach(HistoryTabKind.allCases) { tab in
                    let selected = selectedTab == tab
                    Button {
                        selectedTab = tab
                    } label: {
                        Text(tab.rawValue)
                            .font(.system(size: 11, weight: selected ? .semibold : .medium))
                            .foregroundStyle(selected ? p.buttonText.color : p.textSecondary.color)
                            .padding(.horizontal, 12)
                            .frame(height: 24)
                            .background(
                                RoundedRectangle(cornerRadius: 6, style: .continuous)
                                    .fill(selected ? p.buttonFill.color : Color.clear)
                            )
                    }
                    .buttonStyle(.plain)
                    .tpmLinkPointer()
                    .accessibilityLabel("历史视图 \(tab.rawValue)")
                    .accessibilityAddTraits(selected ? .isSelected : [])
                }
            }
            .padding(2)
            .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(p.wellInset.color))

            HStack(spacing: 4) {
                ForEach(HistoryRangeKind.allCases) { range in
                    let selected = selectedRange == range
                    Button {
                        selectedRange = range
                    } label: {
                        Text(range.rawValue)
                            .font(.system(size: 11, weight: selected ? .semibold : .medium).monospacedDigit())
                            .foregroundStyle(selected ? p.buttonText.color : p.textSecondary.color)
                            .padding(.horizontal, 9)
                            .frame(height: 24)
                            .background(
                                Capsule(style: .continuous)
                                    .fill(selected ? p.buttonFill.color : p.wellInset.color)
                            )
                    }
                    .buttonStyle(.plain)
                    .tpmLinkPointer()
                    .accessibilityLabel("时间范围 \(range.rawValue)")
                    .accessibilityAddTraits(selected ? .isSelected : [])
                }
            }

            if accountOptions.count > 2 {
                Picker("账号", selection: $selectedAccountId) {
                    ForEach(accountOptions, id: \.id) { opt in
                        Text(opt.label).tag(opt.id)
                    }
                }
                .labelsHidden()
                .frame(maxWidth: 160)
            }

            Spacer(minLength: 6)

            if isLoading {
                ProgressView()
                    .controlSize(.small)
                    .scaleEffect(0.75)
            }

            Button {
                triggerOfflineRefresh()
            } label: {
                HStack(spacing: 4) {
                    Image(systemName: "arrow.clockwise")
                        .font(.system(size: 10, weight: .semibold))
                    Text(isRefreshingOffline ? "刷新中…" : "刷新本地来源")
                        .font(.system(size: 11, weight: .medium))
                }
                .foregroundStyle(isRefreshingOffline ? p.muted.color : p.textSecondary.color)
                .padding(.horizontal, 8)
                .frame(minHeight: 24)
                .background(RoundedRectangle(cornerRadius: 6, style: .continuous).fill(p.wellInset.color))
            }
            .buttonStyle(.plain)
            .disabled(isRefreshingOffline || runtime == nil)
            .tpmLinkPointer()
            .accessibilityLabel("刷新本地来源")
        }
    }

    private func statusBanner(text: String, isError: Bool, palette p: SchemeAPalette) -> some View {
        HStack(spacing: 8) {
            Image(systemName: isError ? "exclamationmark.triangle.fill" : "info.circle.fill")
                .font(.system(size: 11))
                .foregroundStyle(isError ? p.error.color : p.accentLink.color)
            Text(text)
                .font(.system(size: 11))
                .foregroundStyle(isError ? p.error.color : p.text.color)
                .lineLimit(2)
            Spacer(minLength: 4)
            Button {
                statusBannerText = nil
            } label: {
                Image(systemName: "xmark")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(p.muted.color)
                    .frame(minWidth: 20, minHeight: 20)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("关闭提示")
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .background(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .fill((isError ? p.statusErrorTint : p.softTint).color)
        )
    }

    private func chartCard(palette p: SchemeAPalette) -> some View {
        SchemeACard(palette: p, padding: 14) {
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 10) {
                    Text(selectedTab == .plan ? "套餐余量历史" : "按量用量历史")
                        .tpmTextStyle(.t3)
                        .foregroundStyle(p.text.color)
                    Spacer(minLength: 6)
                    if selectedTab == .plan {
                        legendItem(
                            "重置断线",
                            HistoryChartColors.resetLineColor(isDark: p.isDark, isHighContrast: p.isHighContrast),
                            dashed: true,
                            palette: p
                        )
                        legendItem(
                            "告警阈值",
                            HistoryChartColors.thresholdLineColor(isDark: p.isDark, isHighContrast: p.isHighContrast),
                            dashed: true,
                            palette: p
                        )
                    } else {
                        ForEach(Array(TokenCategory.allCases.enumerated()), id: \.element.id) { idx, cat in
                            legendItem(cat.title, p.chartColors[idx], dashed: false, palette: p)
                        }
                    }
                }
                if selectedTab == .plan {
                    HistoryPlanChartView(
                        cycles: effectivePlanCycles,
                        resetMarksX: resetMarksX,
                        thresholdPct: thresholdPct,
                        rangeLabel: selectedRange.rawValue,
                        palette: p,
                        onRefreshOffline: runtime != nil ? { triggerOfflineRefresh() } : nil
                    )
                } else {
                    HistoryMeteredChartView(
                        points: effectiveMeteredPoints,
                        dailyBudget: effectiveDetail?.dailyBudget,
                        currencySymbol: currencySymbol,
                        rangeLabel: selectedRange.rawValue,
                        palette: p
                    )
                }
            }
        }
    }

    private func legendItem(_ title: String, _ color: RGBA, dashed: Bool, palette p: SchemeAPalette) -> some View {
        HStack(spacing: 4) {
            if dashed {
                Path { path in
                    path.move(to: CGPoint(x: 0, y: 3))
                    path.addLine(to: CGPoint(x: 12, y: 3))
                }
                .stroke(color.color, style: StrokeStyle(lineWidth: 1.5, dash: [3, 2]))
                .frame(width: 12, height: 6)
            } else {
                Circle().fill(color.color).frame(width: 6, height: 6)
            }
            Text(title)
                .font(.system(size: 10, weight: .medium))
                .foregroundStyle(p.muted.color)
        }
    }

    private func detailDisclosureCard(palette p: SchemeAPalette) -> some View {
        SchemeACard(palette: p, padding: 14) {
            DisclosureGroup(
                isExpanded: $detailExpanded,
                content: {
                    if selectedTab == .plan {
                        planDetailRows(palette: p)
                    } else {
                        meteredDetailRows(palette: p)
                    }
                },
                label: {
                    HStack {
                        Text("明细表（\(detailRowCount) 条）")
                            .tpmTextStyle(.t3)
                            .foregroundStyle(p.text.color)
                        Spacer(minLength: 8)
                        Text(detailExpanded ? "点击收起" : "点击展开")
                            .font(.system(size: 10))
                            .foregroundStyle(p.muted.color)
                    }
                }
            )
            .accentColor(p.accentLink.color)
        }
    }

    @ViewBuilder
    private func planDetailRows(palette p: SchemeAPalette) -> some View {
        let rows: [(accountId: String, sample: HistoryCycleSampleModel)] = effectivePlanCycles.flatMap { cycle in
            let id = cycle.accountId ?? "默认账号"
            return cycle.samples.reversed().map { (accountId: id, sample: $0) }
        }
        if rows.isEmpty {
            Text("暂无套餐历史明细。")
                .font(.system(size: 11))
                .foregroundStyle(p.muted.color)
                .padding(.top, 8)
        } else {
            VStack(spacing: 0) {
                ForEach(Array(rows.prefix(60).enumerated()), id: \.offset) { idx, row in
                    HStack(spacing: 8) {
                        Text(row.sample.timestampLabel)
                            .font(.system(size: 11, weight: .semibold).monospacedDigit())
                            .foregroundStyle(p.text.color)
                        Text(row.accountId)
                            .font(.system(size: 10))
                            .foregroundStyle(p.muted.color)
                            .lineLimit(1)
                        Spacer(minLength: 4)
                        Text(String(format: "剩余 %.1f%%", row.sample.remainingPct))
                            .font(.system(size: 11, weight: .semibold).monospacedDigit())
                            .foregroundStyle(p.textSecondary.color)
                        Text(String(format: "已用 %.1f%%", row.sample.usedPct))
                            .font(.system(size: 10).monospacedDigit())
                            .foregroundStyle(p.muted.color)
                        if let absLbl = row.sample.absoluteLabel, !absLbl.isEmpty {
                            Text(absLbl)
                                .font(.system(size: 10).monospacedDigit())
                                .foregroundStyle(p.muted.color)
                        }
                    }
                    .padding(.vertical, 6)
                    if idx < min(60, rows.count) - 1 {
                        Divider().overlay(p.seam.color)
                    }
                }
            }
            .padding(.top, 6)
        }
    }

    @ViewBuilder
    private func meteredDetailRows(palette p: SchemeAPalette) -> some View {
        let rows = Array(effectiveMeteredPoints.reversed().prefix(60))
        if rows.isEmpty {
            Text("暂无按量历史明细。")
                .font(.system(size: 11))
                .foregroundStyle(p.muted.color)
                .padding(.top, 8)
        } else {
            VStack(spacing: 0) {
                ForEach(Array(rows.enumerated()), id: \.offset) { idx, point in
                    HStack(spacing: 8) {
                        Text(point.bucket)
                            .font(.system(size: 11, weight: .semibold).monospacedDigit())
                            .foregroundStyle(p.text.color)
                        Text(point.isOfficial ? "官方" : "估算")
                            .font(.system(size: 10, weight: .medium))
                            .foregroundStyle(point.isOfficial ? p.statusOkText.color : p.muted.color)
                        Spacer(minLength: 4)
                        Text("输入 \(TokenFormat.compact(point.dims.input))")
                            .font(.system(size: 10).monospacedDigit())
                            .foregroundStyle(p.muted.color)
                        Text("输出 \(TokenFormat.compact(point.dims.output))")
                            .font(.system(size: 10).monospacedDigit())
                            .foregroundStyle(p.muted.color)
                        Text("缓存读 \(TokenFormat.compact(point.dims.cacheRead))")
                            .font(.system(size: 10).monospacedDigit())
                            .foregroundStyle(p.muted.color)
                        Text(String(format: "命中 %.1f%%", point.cacheRatePct))
                            .font(.system(size: 10).monospacedDigit())
                            .foregroundStyle(p.textSecondary.color)
                        Text("\(currencySymbol)\(point.cost)")
                            .font(.system(size: 11, weight: .semibold).monospacedDigit())
                            .foregroundStyle(p.accentLink.color)
                            .frame(minWidth: 52, alignment: .trailing)
                    }
                    .padding(.vertical, 6)
                    if idx < rows.count - 1 {
                        Divider().overlay(p.seam.color)
                    }
                }
            }
            .padding(.top, 6)
        }
    }

    private func fetchHistoryIfLive() {
        guard let runtime else { return }
        querySequence += 1
        let seq = querySequence
        let range = selectedRange
        let account = selectedAccountId == "all" ? nil : selectedAccountId
        isLoading = true
        DispatchQueue.global(qos: .userInitiated).async {
            let result = runtime.queryHistory(range: range, accountId: account)
            Task { @MainActor in
                guard seq == querySequence else { return }
                isLoading = false
                if let err = result.errorZh {
                    statusBannerIsError = true
                    statusBannerText = err
                } else {
                    liveDetail = result.detail
                    if let warn = result.warningZh, !warn.isEmpty {
                        statusBannerIsError = false
                        statusBannerText = warn
                    }
                }
            }
        }
    }

    private func triggerOfflineRefresh() {
        guard !isRefreshingOffline, let runtime else { return }
        isRefreshingOffline = true
        DispatchQueue.global(qos: .userInitiated).async {
            let res = runtime.refreshOfflineProvider(provider: nil)
            Task { @MainActor in
                isRefreshingOffline = false
                if let err = res.errorZh {
                    statusBannerIsError = true
                    statusBannerText = err
                } else {
                    statusBannerIsError = false
                    statusBannerText = res.refreshedCount > 0
                        ? "已刷新 \(res.refreshedCount) 个本地来源。"
                        : "当前无可刷新的本地来源（Codex / Antigravity）。"
                    fetchHistoryIfLive()
                }
            }
        }
    }
}
