import SwiftUI

enum DesktopCardLayoutKind: String, CaseIterable, Equatable, Identifiable {
    case bar = "bar"
    case ring = "ring"
    case stackedPlans = "stacked_plans"
    case stackedMetered = "stacked_metered"

    var id: String { rawValue }

    init(raw: String?) {
        switch (raw ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
        case "ring": self = .ring
        case "stacked_plans": self = .stackedPlans
        case "stacked_metered": self = .stackedMetered
        default: self = .bar
        }
    }

    var label: String {
        switch self {
        case .bar: return "条形布局"
        case .ring: return "环形布局"
        case .stackedPlans: return "多套餐堆叠"
        case .stackedMetered: return "按量堆叠"
        }
    }

    var symbolName: String {
        switch self {
        case .bar: return "chart.bar.xaxis"
        case .ring: return "circle.dashed"
        case .stackedPlans: return "square.stack.3d.up"
        case .stackedMetered: return "dollarsign.square"
        }
    }
}

struct WidgetConfigModel: Equatable {
    var visible: Bool
    var layout: DesktopCardLayoutKind
    var x: Double?
    var y: Double?
    var width: Double?
    var height: Double?

    static let `default` = WidgetConfigModel(
        visible: true,
        layout: .bar,
        x: nil,
        y: nil,
        width: nil,
        height: nil
    )
}

extension DesktopCardMetrics {
    /// Dynamic minimum card size (`P1-1` / `D-30`) preventing clipping across all 4 layouts.
    static func minSize(
        for layout: DesktopCardLayoutKind,
        accountCount: Int,
        meteredCount: Int,
        hasAgents: Bool
    ) -> CGSize {
        let agentExtra: CGFloat = hasAgents ? 24 : 0
        switch layout {
        case .bar:
            return CGSize(width: 280, height: hasAgents ? 132 : 116)
        case .ring:
            return CGSize(width: 280, height: hasAgents ? 156 : 136)
        case .stackedPlans:
            let rows = max(1, accountCount)
            let h = max(168, min(520, 66 + CGFloat(rows) * 44 + agentExtra))
            return CGSize(width: 300, height: h)
        case .stackedMetered:
            let rows = min(4, max(0, meteredCount))
            let h = max(168, min(460, 108 + CGFloat(rows) * 28 + agentExtra))
            return CGSize(width: 300, height: h)
        }
    }

    /// Always uses `palette.wellInset`, enforcing `L(hudSlot) < L(card)` across all 6x2 presets.
    static func hudSlotColor(palette: SchemeAPalette) -> RGBA {
        palette.wellInset
    }

    /// Honest offline-uncached detection (`P2-MAC-03`): displays `"—"` instead of `"0"`.
    static func isOfflineUncached(_ snapshot: DashboardSnapshot) -> Bool {
        snapshot.offline
            && snapshot.tokens.total == 0
            && snapshot.updatedAt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    static func slotBorderColor(palette: SchemeAPalette) -> RGBA {
        palette.isHighContrast ? palette.border : palette.cardOuterBorder
    }
}

struct DesktopCardHudSlotView: View {
    let title: String
    let value: String
    let palette: SchemeAPalette

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title)
                .font(.system(size: 10, weight: .medium))
                .foregroundStyle(palette.muted.color)
                .lineLimit(1)
            Text(value)
                .font(.system(size: 12, weight: .bold).monospacedDigit())
                .foregroundStyle(palette.text.color)
                .lineLimit(1)
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 5)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: DesktopCardMetrics.hudSlotCornerRadius, style: .continuous)
                .fill(DesktopCardMetrics.hudSlotColor(palette: palette).color)
        )
        .overlay(
            RoundedRectangle(cornerRadius: DesktopCardMetrics.hudSlotCornerRadius, style: .continuous)
                .strokeBorder(DesktopCardMetrics.slotBorderColor(palette: palette).color, lineWidth: palette.isHighContrast ? 1 : 0.5)
        )
    }
}

/// `bar` layout: primary account quota bar(s) when available + 3-category Token HUD slots.
struct DesktopCardBarBody: View {
    let snapshot: DashboardSnapshot
    let palette: SchemeAPalette

    private var uncached: Bool {
        DesktopCardMetrics.isOfflineUncached(snapshot)
    }

    private var primaryWindows: [QuotaWindowModel] {
        guard let first = snapshot.primaryAccount else { return [] }
        return Array(first.windows.prefix(2))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if !primaryWindows.isEmpty {
                HStack(spacing: 8) {
                    ForEach(Array(primaryWindows.enumerated()), id: \.offset) { idx, win in
                        quotaBarStrip(win: win, index: idx)
                    }
                }
            }
            HStack(spacing: 8) {
                ForEach(TokenCategory.allCases) { category in
                    let raw = category.value(in: snapshot.tokens)
                    let display = uncached ? "—" : TokenFormat.compact(raw)
                    DesktopCardHudSlotView(title: category.title, value: display, palette: palette)
                }
            }
        }
    }

    private func quotaBarStrip(win: QuotaWindowModel, index: Int) -> some View {
        let color = palette.quotaBarColor(
            windowLabel: win.label,
            windowIndex: index,
            remainingPercent: win.remainingPercent,
            tone: win.tone,
            risk: win.risk
        )
        let frac = uncached ? 0 : max(0, min(1, win.remainingPercent / 100.0))
        return VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 4) {
                Text(win.label)
                    .font(.system(size: 10, weight: .medium))
                    .foregroundStyle(palette.muted.color)
                    .lineLimit(1)
                Spacer(minLength: 2)
                Text(uncached ? "—" : String(format: "%.0f%%", win.remainingPercent))
                    .font(.system(size: 10, weight: .semibold).monospacedDigit())
                    .foregroundStyle(palette.textSecondary.color)
            }
            GeometryReader { geo in
                ZStack(alignment: .leading) {
                    RoundedRectangle(cornerRadius: 2.5)
                        .fill(DesktopCardMetrics.hudSlotColor(palette: palette).color)
                    if frac > 0 {
                        RoundedRectangle(cornerRadius: 2.5)
                            .fill(color.color)
                            .frame(width: max(2, geo.size.width * CGFloat(frac)))
                    }
                }
            }
            .frame(height: 5)
        }
        .frame(maxWidth: .infinity)
    }
}

/// `ring` layout: up to 3 circular quota gauges for primary account (honest `"—"` when uncached).
struct DesktopCardRingBody: View {
    let snapshot: DashboardSnapshot
    let palette: SchemeAPalette

    private var uncached: Bool {
        DesktopCardMetrics.isOfflineUncached(snapshot)
    }

    private var ringWindows: [QuotaWindowModel] {
        guard let first = snapshot.primaryAccount else { return [] }
        return Array(first.windows.prefix(3))
    }

    var body: some View {
        if ringWindows.isEmpty {
            HStack(spacing: 12) {
                ringCell(label: "剩余余量", remainingPct: nil, color: palette.accent)
                VStack(alignment: .leading, spacing: 4) {
                    Text(uncached ? "暂无缓存数据" : "Token 用量")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(palette.text.color)
                    HStack(spacing: 8) {
                        ForEach(TokenCategory.allCases) { category in
                            let val = uncached ? "—" : TokenFormat.compact(category.value(in: snapshot.tokens))
                            Text("\(category.title) \(val)")
                                .font(.system(size: 10, weight: .medium).monospacedDigit())
                                .foregroundStyle(palette.muted.color)
                                .lineLimit(1)
                        }
                    }
                }
                Spacer(minLength: 0)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .center)
        } else {
            HStack(spacing: 10) {
                ForEach(Array(ringWindows.enumerated()), id: \.offset) { idx, win in
                    let color = palette.quotaBarColor(
                        windowLabel: win.label,
                        windowIndex: idx,
                        remainingPercent: win.remainingPercent,
                        tone: win.tone,
                        risk: win.risk
                    )
                    ringCell(
                        label: win.label,
                        remainingPct: uncached ? nil : win.remainingPercent,
                        color: color
                    )
                    .frame(maxWidth: .infinity)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .center)
        }
    }

    private func ringCell(label: String, remainingPct: Double?, color: RGBA) -> some View {
        let frac = remainingPct.map { max(0, min(1, $0 / 100.0)) } ?? 0
        return VStack(spacing: 4) {
            ZStack {
                Canvas { ctx, size in
                    let sw: CGFloat = 5
                    let r = max(8, (min(size.width, size.height) - sw) * 0.5)
                    let center = CGPoint(x: size.width * 0.5, y: size.height * 0.5)
                    let track = Path(ellipseIn: CGRect(x: center.x - r, y: center.y - r, width: r * 2, height: r * 2))
                    ctx.stroke(track, with: .color(DesktopCardMetrics.hudSlotColor(palette: palette).color), lineWidth: sw)
                    if frac > 0.005 {
                        var arc = Path()
                        arc.addArc(
                            center: center,
                            radius: r,
                            startAngle: .degrees(-90),
                            endAngle: .degrees(-90 + frac * 360.0),
                            clockwise: false
                        )
                        ctx.stroke(arc, with: .color(color.color), style: StrokeStyle(lineWidth: sw, lineCap: .round))
                    }
                }
                .frame(width: 52, height: 52)
                Text(remainingPct.map { String(format: "%.0f%%", $0) } ?? "—")
                    .font(.system(size: 11, weight: .bold).monospacedDigit())
                    .foregroundStyle(palette.text.color)
            }
            Text(label)
                .font(.system(size: 10, weight: .medium))
                .foregroundStyle(palette.muted.color)
                .lineLimit(1)
        }
    }
}

/// `stacked_plans` layout: dynamically stacks one compact card row per configured plan account.
struct DesktopCardStackedPlansBody: View {
    let snapshot: DashboardSnapshot
    let theme: ResolvedTheme
    let palette: SchemeAPalette

    private var uncached: Bool {
        DesktopCardMetrics.isOfflineUncached(snapshot)
    }

    var body: some View {
        let accounts = snapshot.accounts
        if accounts.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                Text("尚未添加套餐账号")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(palette.text.color)
                Text("前往设置添加套餐凭据后可在此堆叠对比各账号余量。")
                    .font(.system(size: 10))
                    .foregroundStyle(palette.muted.color)
                    .lineLimit(2)
            }
            .padding(8)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
            .background(
                RoundedRectangle(cornerRadius: DesktopCardMetrics.hudSlotCornerRadius, style: .continuous)
                    .fill(DesktopCardMetrics.hudSlotColor(palette: palette).color)
            )
        } else {
            let stack = VStack(spacing: 6) {
                ForEach(accounts) { account in
                    accountRow(account)
                }
            }
            if accounts.count > 6 {
                ScrollView { stack }
            } else {
                stack
            }
        }
    }

    private func accountRow(_ account: AccountSnapshot) -> some View {
        let lowest = SchemeAPalette.lowestRemainingWindow(for: account)
        let rem = lowest?.remaining
        let barColor: RGBA = {
            if let l = lowest {
                return palette.quotaBarColor(
                    windowLabel: l.window.label,
                    windowIndex: l.index,
                    remainingPercent: l.remaining,
                    tone: l.window.tone,
                    risk: l.window.risk
                )
            }
            return palette.muted
        }()
        let rowUncached = uncached || (account.isStale && account.windows.isEmpty)
        return VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 6) {
                BrandIconView(id: account.brandId, size: 13, theme: theme, nonCircularDarkSurface: true)
                Text(account.name)
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(palette.text.color)
                    .lineLimit(1)
                if let tier = PlanTierClassifier.visibleTier(for: account) {
                    PlanTierBadgeView(tier: tier, palette: palette, height: 15, fontSize: 10)
                }
                Spacer(minLength: 4)
                Text(rowUncached ? "—" : (rem.map { String(format: "%.0f%%", $0) } ?? "—"))
                    .font(.system(size: 11, weight: .bold).monospacedDigit())
                    .foregroundStyle(rowUncached ? palette.muted.color : palette.text.color)
            }
            GeometryReader { geo in
                ZStack(alignment: .leading) {
                    RoundedRectangle(cornerRadius: 2.5)
                        .fill(palette.card.color)
                    if !rowUncached, let rem, rem > 0.2 {
                        RoundedRectangle(cornerRadius: 2.5)
                            .fill(barColor.color)
                            .frame(width: max(2, geo.size.width * CGFloat(min(100, rem) / 100.0)))
                    }
                }
            }
            .frame(height: 5)
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 6)
        .background(
            RoundedRectangle(cornerRadius: DesktopCardMetrics.hudSlotCornerRadius, style: .continuous)
                .fill(DesktopCardMetrics.hudSlotColor(palette: palette).color)
        )
        .overlay(
            RoundedRectangle(cornerRadius: DesktopCardMetrics.hudSlotCornerRadius, style: .continuous)
                .strokeBorder(DesktopCardMetrics.slotBorderColor(palette: palette).color, lineWidth: palette.isHighContrast ? 1 : 0.5)
        )
    }
}

/// `stacked_metered` layout: spend/budget headline, 3-category HUD slots, and per-account rows.
struct DesktopCardStackedMeteredBody: View {
    let snapshot: DashboardSnapshot
    let theme: ResolvedTheme
    let palette: SchemeAPalette

    private var uncached: Bool {
        DesktopCardMetrics.isOfflineUncached(snapshot)
    }

    var body: some View {
        let sym = snapshot.metered?.currencySymbol ?? "¥"
        let details = snapshot.metered?.accountDetails ?? []
        let meteredMissing = uncached || snapshot.metered == nil
        let todayStr = meteredMissing ? "—" : "\(sym)\(snapshot.metered?.todayCost ?? "0")"
        let monthStr = meteredMissing ? "—" : "\(sym)\(snapshot.metered?.monthCost ?? "0")"
        let tokS = snapshot.metered?.liveTokS ?? 0

        return VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Text("今日 \(todayStr)")
                    .font(.system(size: 12, weight: .bold).monospacedDigit())
                    .foregroundStyle(palette.text.color)
                Text("本月 \(monthStr)")
                    .font(.system(size: 10, weight: .medium).monospacedDigit())
                    .foregroundStyle(palette.textSecondary.color)
                Spacer(minLength: 4)
                if tokS > 0 && !uncached {
                    Text("\(tokS) tok/s")
                        .font(.system(size: 10, weight: .semibold).monospacedDigit())
                        .foregroundStyle(palette.accentLink.color)
                }
            }
            HStack(spacing: 8) {
                ForEach(TokenCategory.allCases) { category in
                    let raw = category.value(in: snapshot.tokens)
                    let display = uncached ? "—" : TokenFormat.compact(raw)
                    DesktopCardHudSlotView(title: category.title, value: display, palette: palette)
                }
            }
            if details.isEmpty {
                Text("暂无按量账号明细")
                    .font(.system(size: 10.5, weight: .medium))
                    .foregroundStyle(palette.textSecondary.color)
            } else {
                VStack(spacing: 4) {
                    ForEach(Array(details.prefix(4).enumerated()), id: \.offset) { _, item in
                        HStack(spacing: 6) {
                            BrandIconView(id: item.brandId, size: 12, theme: theme, nonCircularDarkSurface: true)
                            Text(item.name)
                                .font(.system(size: 10, weight: .medium))
                                .foregroundStyle(palette.text.color)
                                .lineLimit(1)
                            Spacer(minLength: 4)
                            Text(uncached ? "—" : "\(sym)\(item.todayCost)")
                                .font(.system(size: 10, weight: .semibold).monospacedDigit())
                                .foregroundStyle(palette.textSecondary.color)
                            if let bal = item.balance, !bal.isEmpty, !uncached {
                                Text("余 \(sym)\(bal)")
                                    .font(.system(size: 10).monospacedDigit())
                                    .foregroundStyle(palette.muted.color)
                            }
                        }
                        .padding(.horizontal, 6)
                        .padding(.vertical, 3)
                        .background(
                            RoundedRectangle(cornerRadius: 4, style: .continuous)
                                .fill(DesktopCardMetrics.hudSlotColor(palette: palette).color)
                        )
                    }
                }
            }
        }
    }
}
