import SwiftUI

/// Segmented `Bento | 经典` density capsule rendered inside floating Liquid Glass chrome.
struct BentoDensitySwitcher: View {
    @Binding var density: DashboardDensityKind
    let theme: ResolvedTheme
    let palette: SchemeAPalette
    var onSelect: (DashboardDensityKind) -> Void = { _ in }

    var body: some View {
        HStack(spacing: 2) {
            segmentButton(.bento, label: "Bento")
            segmentButton(.classic, label: "经典")
        }
        .padding(2)
        .background(Capsule(style: .continuous).fill(palette.wellInset.color))
        .overlay(Capsule(style: .continuous).strokeBorder(palette.border.color, lineWidth: 1))
        .tpmNoAnimationOnPaletteChange(density)
    }

    private func segmentButton(_ target: DashboardDensityKind, label: String) -> some View {
        let selected = density == target
        return Button {
            density = target
            onSelect(target)
        } label: {
            Text(label)
                .font(.system(size: 11, weight: selected ? .semibold : .medium))
                .foregroundStyle(selected ? palette.text.color : palette.muted.color)
                .padding(.horizontal, 10)
                .frame(minHeight: 24)
                .background(
                    Capsule(style: .continuous)
                        .fill(selected ? palette.card.color : Color.clear)
                )
                .contentShape(Capsule(style: .continuous))
        }
        .buttonStyle(.plain)
        .accessibilityLabel("\(label)布局")
        .accessibilityValue(selected ? "已选中" : "未选中")
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}

/// Overview Bento v2: Hero health pulse + spend/Agent card + responsive 3/2/1-col plan grid.
struct BentoOverviewSection: View {
    let snapshot: DashboardSnapshot
    let contentWidth: CGFloat
    let theme: ResolvedTheme
    let palette: SchemeAPalette
    var onSwitchToTokens: () -> Void = {}
    var onOpenAgents: () -> Void = {}

    private var heroCols: Int { BentoLayoutMetrics.heroColumns(contentWidth: contentWidth) }

    var body: some View {
        VStack(alignment: .leading, spacing: BentoLayoutMetrics.gridGap) {
            if heroCols == 2 {
                HStack(alignment: .top, spacing: BentoLayoutMetrics.gridGap) {
                    BentoHeroLeftCard(snapshot: snapshot, palette: palette)
                        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                    BentoHeroRightCard(
                        snapshot: snapshot,
                        palette: palette,
                        onSwitchToTokens: onSwitchToTokens,
                        onOpenAgents: onOpenAgents
                    )
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                }
                .fixedSize(horizontal: false, vertical: true)
            } else {
                BentoHeroLeftCard(snapshot: snapshot, palette: palette)
                BentoHeroRightCard(
                    snapshot: snapshot,
                    palette: palette,
                    onSwitchToTokens: onSwitchToTokens,
                    onOpenAgents: onOpenAgents
                )
            }
            BentoPlanCardsGrid(snapshot: snapshot, contentWidth: contentWidth, theme: theme, palette: palette)
        }
    }
}

/// Left Hero card: `74pt` chord-style vector radial gauge + health pill + 3-node reset timeline.
struct BentoHeroLeftCard: View {
    let snapshot: DashboardSnapshot
    let palette: SchemeAPalette

    private typealias LowestQuotaInfo = (rem: Double?, title: String, barColor: RGBA, tone: String)

    private var lowestTuple: LowestQuotaInfo {
        var best: (rem: Double, title: String, barColor: RGBA, tone: String)?
        for acc in snapshot.accounts {
            if let lw = SchemeAPalette.lowestRemainingWindow(for: acc) {
                let color = palette.pulseAccountColor(for: acc)
                if best == nil || lw.remaining < best!.rem {
                    best = (lw.remaining, "\(acc.name) · \(lw.window.label)", color, lw.window.tone)
                }
            }
        }
        if let best {
            return (best.rem, best.title, best.barColor, best.tone)
        }
        if let hero = snapshot.dashboard?.hero, let rem = hero.lowestRemainingPct {
            let color = palette.quotaBarColor(
                windowLabel: hero.lowestWindowLabel,
                windowIndex: 0,
                remainingPercent: rem,
                tone: hero.lowestTone,
                risk: ""
            )
            let name = hero.lowestAccountName.isEmpty ? "未配置套餐" : "\(hero.lowestAccountName) · \(hero.lowestWindowLabel)"
            return (rem, name, color, hero.lowestTone)
        }
        return (nil, "暂无套餐配额", palette.wellInset, "")
    }

    private var resetNodes: [(account: AccountSnapshot, rem: Double, resetText: String, color: RGBA)] {
        let raw: [(Int, AccountSnapshot, Double, String, RGBA)] = snapshot.accounts.compactMap { acc in
            guard let lw = SchemeAPalette.lowestRemainingWindow(for: acc) else { return nil }
            let secs = TinyProjectionFormatter.resetCountdownSeconds(lw.window.resetLabel) ?? Int.max
            let trimmed = lw.window.resetLabel.trimmingCharacters(in: .whitespacesAndNewlines)
            let label = (trimmed.isEmpty || trimmed == "—") ? "待定" : trimmed
            return (secs, acc, lw.remaining, label, palette.pulseAccountColor(for: acc))
        }
        return raw.sorted { $0.0 < $1.0 }.prefix(3).map { ($0.1, $0.2, $0.3, $0.4) }
    }

    private var healthSummary: String {
        guard !snapshot.accounts.isEmpty else { return "暂无已配置套餐" }
        var ok = 0, steady = 0, warn = 0
        for acc in snapshot.accounts {
            guard let lw = SchemeAPalette.lowestRemainingWindow(for: acc) else { continue }
            if lw.remaining >= 60 { ok += 1 }
            else if lw.remaining >= 30 { steady += 1 }
            else { warn += 1 }
        }
        return "\(snapshot.accounts.count) 套餐 · \(ok) 充沛 · \(steady) 关注 · \(warn) 预警"
    }

    var body: some View {
        let info = lowestTuple
        let alertColor = palette.alertColor(remainingPercent: info.rem, tone: info.tone)
        let shortest = TinyProjectionFormatter.shortestResetLabel(
            accounts: snapshot.accounts,
            fallback: snapshot.dashboard?.hero.nearestResetLabel ?? ""
        )
        return SchemeACard(palette: palette, padding: 14, fillHeight: true) {
            heroContent(info: info, alertColor: alertColor, shortest: shortest)
        }
    }

    @ViewBuilder
    private func heroContent(info: LowestQuotaInfo, alertColor: RGBA, shortest: String) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("配额健康脉冲")
                .tpmTextStyle(.t3)
                .foregroundStyle(palette.text.color)
            HStack(spacing: 14) {
                radialGauge(info: info, alertColor: alertColor)
                healthMetaColumn(info: info, shortest: shortest)
                Spacer(minLength: 0)
            }
            resetTimeline
        }
        .frame(minHeight: BentoLayoutMetrics.heroCardHeight - 28, alignment: .topLeading)
    }

    private func radialGauge(info: LowestQuotaInfo, alertColor: RGBA) -> some View {
        ZStack {
            Canvas { ctx, size in
                drawRadialGauge(ctx: &ctx, size: size, rem: info.rem, barColor: info.barColor)
            }
            .frame(width: 78, height: 78)
            VStack(spacing: 1) {
                Text(info.rem.map { String(format: "%.0f%%", $0) } ?? "—")
                    .tpmTextStyle(.t2)
                    .foregroundStyle(alertColor.color)
                Text("最低余量")
                    .font(.system(size: 10, weight: .medium))
                    .foregroundStyle(palette.muted.color)
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("最低余量 \(info.title)")
        .accessibilityValue(info.rem.map { String(format: "%.0f%%", $0) } ?? "暂无数据")
    }

    private func drawRadialGauge(ctx: inout GraphicsContext, size: CGSize, rem: Double?, barColor: RGBA) {
        let sw: CGFloat = 6.5
        let r = max(8, (min(size.width, size.height) - sw) * 0.5 - 1)
        let center = CGPoint(x: size.width * 0.5, y: size.height * 0.5)
        let track = Path(ellipseIn: CGRect(x: center.x - r, y: center.y - r, width: r * 2, height: r * 2))
        ctx.stroke(track, with: .color(palette.wellInset.color), lineWidth: sw)
        guard let rem else { return }
        let clamped = max(0, min(100, rem))
        if clamped > 0.2 {
            var arc = Path()
            arc.addArc(
                center: center, radius: r,
                startAngle: .degrees(-90),
                endAngle: .degrees(-90 + clamped * 3.6),
                clockwise: false
            )
            ctx.stroke(arc, with: .color(barColor.color), style: StrokeStyle(lineWidth: sw, lineCap: .butt))
        }
        let rad: Double = (-90.0 + 30.0 * 3.6) * Double.pi / 180.0
        let cosR = CGFloat(cos(rad))
        let sinR = CGFloat(sin(rad))
        let innerR: CGFloat = r - sw * 0.55
        let outerR: CGFloat = r + sw * 0.55
        var tick = Path()
        tick.move(to: CGPoint(x: center.x + innerR * cosR, y: center.y + innerR * sinR))
        tick.addLine(to: CGPoint(x: center.x + outerR * cosR, y: center.y + outerR * sinR))
        ctx.stroke(tick, with: .color(palette.headroomThreshold.color), style: StrokeStyle(lineWidth: 1.5, lineCap: .round))
    }

    private func healthMetaColumn(info: LowestQuotaInfo, shortest: String) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(healthSummary)
                .tpmTextStyle(.t5)
                .foregroundStyle(palette.tierBadgeFg.color)
                .lineLimit(1)
                .padding(.horizontal, 8)
                .frame(height: 20)
                .background(Capsule(style: .continuous).fill(palette.tierBadgeBg.color))
                .overlay(
                    Capsule(style: .continuous)
                        .strokeBorder(palette.tierBadgeBorder?.color ?? Color.clear, lineWidth: 1)
                )
            Text(info.title)
                .tpmTextStyle(.t4)
                .foregroundStyle(palette.textSecondary.color)
                .lineLimit(1)
            Text(shortest.isEmpty ? "最近重置 · —" : "最近重置 · \(shortest)")
                .tpmTextStyle(.t5)
                .foregroundStyle(palette.muted.color)
                .lineLimit(1)
        }
    }

    private var resetTimeline: some View {
        let nodes = resetNodes
        return VStack(spacing: 4) {
            ZStack {
                Rectangle()
                    .fill(palette.seam.color)
                    .frame(height: 2)
                HStack(spacing: 0) {
                    ForEach(Array(nodes.enumerated()), id: \.offset) { _, node in
                        Circle()
                            .fill(node.color.color)
                            .frame(width: 9, height: 9)
                            .overlay(Circle().stroke(palette.card.color, lineWidth: 1.5))
                            .frame(maxWidth: .infinity)
                    }
                }
            }
            .frame(height: 12)
            HStack(spacing: 4) {
                ForEach(Array(nodes.enumerated()), id: \.offset) { _, node in
                    VStack(spacing: 1) {
                        Text(node.account.name)
                            .font(.system(size: 10, weight: .medium))
                            .foregroundStyle(palette.textSecondary.color)
                            .lineLimit(1)
                        Text(String(format: "%@ · %.0f%%", node.resetText, node.rem))
                            .font(.system(size: 10).monospacedDigit())
                            .foregroundStyle(palette.muted.color)
                            .lineLimit(1)
                    }
                    .frame(maxWidth: .infinity)
                }
            }
        }
    }
}

/// Right Hero card: T1 spend + `缓存已省` badge + 24h budget pace tick + 3-way Token microbar + `tok/s`.
struct BentoHeroRightCard: View {
    let snapshot: DashboardSnapshot
    let palette: SchemeAPalette
    var onSwitchToTokens: () -> Void = {}
    var onOpenAgents: () -> Void = {}

    private var symbol: String { snapshot.metered?.currencySymbol ?? "¥" }
    private var todayCost: String {
        if let heroCost = snapshot.dashboard?.hero.todayCost, heroCost != "0" { return heroCost }
        return snapshot.metered?.todayCost ?? "0.00"
    }
    private var cacheSaved: String { snapshot.dashboard?.hero.todayCacheSaved ?? "0" }
    private var budgetPct: Double? { snapshot.dashboard?.hero.dailyBudgetPct }
    private var flattenedGroupAgents: [AgentModel] {
        var result: [AgentModel] = []
        for group in snapshot.effectiveAgentGroups {
            if let parent = group.parent {
                result.append(parent)
            }
            result.append(contentsOf: group.subagents)
        }
        return result
    }
    private var activeAgents: Int {
        guard !snapshot.effectiveAgentGroups.isEmpty else {
            return snapshot.dashboard?.hero.activeAgentCount ?? 0
        }
        return flattenedGroupAgents.filter { $0.phase == .running }.count
    }
    private var approvalAgents: Int {
        flattenedGroupAgents.filter { $0.phase == .waitingApproval }.count
    }
    private var activeSubagents: Int {
        let groups = snapshot.effectiveAgentGroups
        if !groups.isEmpty {
            return groups.flatMap(\.subagents).filter(\.phase.isActive).count
        }
        return snapshot.dashboard?.hero.activeSubagentCount ?? 0
    }

    var body: some View {
        let totalTok = max(1, snapshot.tokens.total)
        let pace = TinyProjectionFormatter.dayPaceFraction()
        let savedVal = Double(cacheSaved) ?? 0
        return SchemeACard(palette: palette, padding: 14, fillHeight: true) {
            VStack(alignment: .leading, spacing: 9) {
                HStack {
                    Text("今日消费与 Agent 态势")
                        .tpmTextStyle(.t3)
                        .foregroundStyle(palette.text.color)
                    Spacer(minLength: 8)
                    Button("查看明细", action: onSwitchToTokens)
                        .font(.system(size: 11, weight: .semibold))
                        .buttonStyle(.plain)
                        .foregroundStyle(palette.accentLink.color)
                        .frame(minWidth: 24, minHeight: 24)
                        .contentShape(Rectangle())
                        .tpmLinkPointer()
                }
                HStack(alignment: .firstTextBaseline, spacing: 10) {
                    Text("\(symbol)\(todayCost)")
                        .tpmTextStyle(.t1)
                        .foregroundStyle(palette.text.color)
                        .lineLimit(1)
                    if savedVal > 0 {
                        Text("缓存已省 \(symbol)\(cacheSaved)")
                            .font(.system(size: 11, weight: .medium).monospacedDigit())
                            .foregroundStyle(palette.tierBadgeFg.color)
                            .padding(.horizontal, 8)
                            .frame(height: 20)
                            .background(Capsule(style: .continuous).fill(palette.tierBadgeBg.color))
                            .overlay(
                                Capsule(style: .continuous)
                                    .strokeBorder(palette.tierBadgeBorder?.color ?? Color.clear, lineWidth: 1)
                            )
                    }
                    Spacer(minLength: 0)
                }
                budgetBar(pace: pace)
                tokenMicrobar(totalTok: totalTok)
                HStack(spacing: 6) {
                    agentBadge("执行中 \(activeAgents)", isWarning: false)
                    agentBadge("待审批 \(approvalAgents)", isWarning: approvalAgents > 0)
                    agentBadge("子代理 \(activeSubagents)", isWarning: false, neutral: true)
                }
            }
            .padding(.bottom, 2)
            .fixedSize(horizontal: false, vertical: true)
            .frame(minHeight: BentoLayoutMetrics.heroCardHeight - 28, alignment: .topLeading)
        }
    }

    private func budgetBar(pace: Double) -> some View {
        let label: String
        if let pct = budgetPct {
            let state = pct > pace * 100 + 5 ? "偏快" : "低于匀速节奏"
            label = String(format: "日预算已用 %.1f%% · %@", pct, state)
        } else {
            label = "未设置日预算 · 今日实时估算"
        }
        return VStack(alignment: .leading, spacing: 4) {
            Text(label)
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(palette.muted.color)
                .lineLimit(1)
            GeometryReader { geo in
                ZStack(alignment: .leading) {
                    RoundedRectangle(cornerRadius: 2.5).fill(palette.wellInset.color)
                    if let pct = budgetPct {
                        let fillW = max(2, geo.size.width * CGFloat(min(1, max(0, pct / 100))))
                        let fillColor = pct >= 100 ? palette.headroomCritical : (pct >= 80 ? palette.headroomTight : palette.accent)
                        RoundedRectangle(cornerRadius: 2.5).fill(fillColor.color).frame(width: fillW)
                        Rectangle()
                            .fill(palette.text.color.opacity(0.9))
                            .frame(width: 1.5, height: 9)
                            .offset(x: geo.size.width * CGFloat(pace))
                    }
                }
            }
            .frame(height: 5)
        }
    }

    private func tokenMicrobar(totalTok: Int) -> some View {
        let tokS = snapshot.metered?.liveTokS ?? 0
        let caption = tokS > 0
            ? "输入 \(TokenFormat.compact(snapshot.tokens.input)) · 输出 \(TokenFormat.compact(snapshot.tokens.output)) · 缓存读 \(TokenFormat.compact(snapshot.tokens.cacheRead)) · \(tokS) tok/s"
            : "输入 \(TokenFormat.compact(snapshot.tokens.input)) · 输出 \(TokenFormat.compact(snapshot.tokens.output)) · 缓存读 \(TokenFormat.compact(snapshot.tokens.cacheRead))"
        return VStack(alignment: .leading, spacing: 4) {
            GeometryReader { geo in
                let avail = max(0, geo.size.width - 2), denom = CGFloat(totalTok)
                let iW = avail * CGFloat(snapshot.tokens.input) / denom, oW = avail * CGFloat(snapshot.tokens.output) / denom
                let cW = max(0, avail - iW - oW)
                HStack(spacing: 1) {
                    RoundedRectangle(cornerRadius: 1.5).fill(palette.chartColors[0].color).frame(width: max(0, iW))
                    RoundedRectangle(cornerRadius: 1.5).fill(palette.chartColors[1].color).frame(width: max(0, oW))
                    RoundedRectangle(cornerRadius: 1.5).fill(palette.chartColors[2].color).frame(width: cW)
                }
            }
            .frame(height: 5)
            .background(RoundedRectangle(cornerRadius: 2.5).fill(palette.wellInset.color))
            Text(caption)
                .font(.system(size: 10, weight: .medium).monospacedDigit())
                .foregroundStyle(palette.muted.color)
                .lineLimit(1)
        }
    }

    private func agentBadge(_ label: String, isWarning: Bool, neutral: Bool = false) -> some View {
        Button(action: onOpenAgents) {
            HStack(spacing: 4) {
                Text(label)
                    .font(.system(size: 11, weight: .medium).monospacedDigit())
                    .lineLimit(1)
                Image(systemName: "chevron.right")
                    .font(.system(size: 10, weight: .semibold))
            }
            .foregroundStyle(isWarning ? palette.statusWarningText.color : palette.text.color)
            .frame(maxWidth: .infinity)
            .frame(height: 28)
            .background(
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .fill(isWarning ? palette.statusWarningTint.color : (neutral ? palette.wellInset.color : palette.softTint.color))
            )
            .overlay(
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .strokeBorder(palette.hcBorder?.color ?? Color.clear, lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
        .tpmLinkPointer()
    }
}

/// Responsive 3-col (`>=1120pt && >=3` cards, max `460pt`) / 2-col / 1-col plan cards grid.
struct BentoPlanCardsGrid: View {
    let snapshot: DashboardSnapshot
    let contentWidth: CGFloat
    let theme: ResolvedTheme
    let palette: SchemeAPalette

    var body: some View {
        let accounts = snapshot.accounts
        let cols = BentoLayoutMetrics.planGridColumns(contentWidth: contentWidth, planCount: accounts.count)
        let cardW = BentoLayoutMetrics.planCardWidth(contentWidth: contentWidth, planCount: accounts.count)
        let rowCount = accounts.isEmpty ? 0 : (accounts.count + cols - 1) / cols
        if accounts.isEmpty {
            SchemeACard(palette: palette) {
                Text("尚未配置套餐账号，可在“设置”中添加")
                    .tpmTextStyle(.t4)
                    .foregroundStyle(palette.muted.color)
            }
        } else {
            VStack(spacing: BentoLayoutMetrics.gridGap) {
                ForEach(0..<rowCount, id: \.self) { rowIdx in
                    let start = rowIdx * cols
                    let end = min(accounts.count, start + cols)
                    let rowAccounts = Array(accounts[start..<end])
                    HStack(alignment: .top, spacing: BentoLayoutMetrics.gridGap) {
                        ForEach(rowAccounts) { account in
                            BentoPlanCardView(account: account, snapshot: snapshot, theme: theme, palette: palette)
                                .frame(
                                    width: cardW,
                                    alignment: .top
                                )
                                .frame(maxHeight: .infinity, alignment: .top)
                        }
                        if rowAccounts.count < cols {
                            Spacer(minLength: 0)
                        }
                    }
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .center)
                }
            }
            .frame(maxWidth: .infinity, alignment: .center)
        }
    }
}
