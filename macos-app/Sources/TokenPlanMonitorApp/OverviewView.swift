import AppKit
import Combine
import SwiftUI

struct OverviewPage: View {
    let snapshot: DashboardSnapshot
    var forceStaticPhases: Bool = false
    var contentWidth: CGFloat = 920
    var selectedDensity: DashboardDensityKind = .bento
    var selectedPalette: DashboardPaletteKind = .blue
    var onSelectDensity: (DashboardDensityKind) -> Void = { _ in }
    var onSwitchToTokens: () -> Void = {}
    var onOpenAgents: () -> Void = {}
    @TPMTheme private var theme
    @StateObject private var reduceMotionMonitor = ReduceMotionMonitor()
    @StateObject private var elapsedTicker = ActiveElapsedTicker()
    @State private var localDensity: DashboardDensityKind = .bento

    private var palette: SchemeAPalette {
        SchemeAPalette.resolve(selected: selectedPalette, theme: theme)
    }

    private var effectiveDensity: DashboardDensityKind {
        BentoLayoutMetrics.canUseBento(density: localDensity, contentWidth: contentWidth) ? .bento : .classic
    }

    private var motionReduced: Bool {
        forceStaticPhases
            || theme.reduceMotion
            || reduceMotionMonitor.reduceMotion
            || MotionMetrics.reduceMotionEnabled(theme: theme)
    }

    private var totalsMax: Int {
        max(1, [snapshot.tokens.input, snapshot.tokens.output, snapshot.tokens.cacheRead].max() ?? 1)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 8) {
                Spacer(minLength: 0)
                if contentWidth >= BentoLayoutMetrics.minContentWidth {
                    BentoDensitySwitcher(
                        density: $localDensity,
                        theme: theme,
                        palette: palette,
                        onSelect: onSelectDensity
                    )
                }
            }

            if effectiveDensity == .bento {
                BentoOverviewSection(
                    snapshot: snapshot,
                    contentWidth: contentWidth,
                    theme: theme,
                    palette: palette,
                    onSwitchToTokens: onSwitchToTokens,
                    onOpenAgents: onOpenAgents
                )
            } else {
                HStack(alignment: .top, spacing: 16) {
                    quotaCard
                        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                    tokenUsageCard
                        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                }
                .fixedSize(horizontal: false, vertical: true)
            }

            agentCard

            modelShareCard
        }
        .tpmNoAnimationOnPaletteChange(palette.id)
        .onAppear {
            localDensity = selectedDensity
            elapsedTicker.sync(snapshot: snapshot, forceStatic: forceStaticPhases)
        }
        .onDisappear {
            elapsedTicker.stop()
        }
        .onChange(of: snapshot) { _, next in
            elapsedTicker.sync(snapshot: next, forceStatic: forceStaticPhases)
        }
        .onChange(of: selectedDensity) { _, next in
            localDensity = next
        }
        .onReceive(
            NotificationCenter.default.publisher(
                for: NSWorkspace.accessibilityDisplayOptionsDidChangeNotification
            )
        ) { _ in
            reduceMotionMonitor.refresh()
        }
    }

    private var quotaCard: some View {
        CardContainer(theme: theme) {
            HStack(spacing: 16) {
                QuotaRing(fraction: snapshot.quotaFraction, theme: theme)
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 8) {
                        Text(snapshot.planName)
                            .font(.system(size: 15, weight: .bold))
                            .foregroundStyle(palette.text.color)
                            .lineLimit(1)
                        if let acc = snapshot.primaryAccount,
                           let tier = PlanTierClassifier.visibleTier(for: acc)
                        {
                            PlanTierBadgeView(tier: tier, palette: palette, height: 18, fontSize: 11)
                        }
                        if snapshot.showsPlanCardCachePill {
                            CacheStatusPill(
                                text: snapshot.cachePillLabel,
                                theme: theme,
                                height: R10CTokens.mainCachePillHeight,
                                fontSize: 11
                            )
                            .help(snapshot.staleDetail)
                        }
                    }
                    Text("服务商 \(ProviderDisplay.localizedName(snapshot.provider))")
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(palette.muted.color)
                    Text(snapshot.updatedLineLabel)
                        .font(.system(size: 11, weight: .regular).monospacedDigit())
                        .foregroundStyle(palette.muted.color)
                    Text(String(format: "已用 %.2f / %.2f", snapshot.quotaUsed, snapshot.quotaTotal))
                        .font(.system(size: 12, weight: .semibold).monospacedDigit())
                        .foregroundStyle(palette.text.color)
                    if snapshot.isStale {
                        Text(snapshot.staleDetail)
                            .font(.system(size: 10))
                            .foregroundStyle(palette.muted.color)
                            .lineLimit(2)
                            .help(snapshot.staleDetail)
                    }
                }
                Spacer(minLength: 0)
            }
        }
    }

    private var tokenUsageCard: some View {
        CardContainer(theme: theme) {
            VStack(alignment: .leading, spacing: 10) {
                Text("Token 用量")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(palette.text.color)
                WellContainer(theme: theme) {
                    VStack(alignment: .leading, spacing: 9) {
                        ForEach(TokenCategory.allCases) { category in
                            TokenBar(
                                title: category.title,
                                value: category.value(in: snapshot.tokens),
                                maxValue: totalsMax,
                                barColor: category == .cacheRead
                                    ? palette.accentLink
                                    : palette.accent,
                                theme: theme
                            )
                        }
                    }
                }
            }
        }
    }

    private var agentCard: some View {
        let groups = snapshot.effectiveAgentGroups
        let hasRemote = groups.contains { group in
            let pRemote = group.parent.flatMap { RemotePillMetrics.normalizedHost($0.remoteHost) } != nil
            let cRemote = group.subagents.contains { RemotePillMetrics.normalizedHost($0.remoteHost) != nil }
            return pRemote || cRemote
        }
        let totalRows = groups.reduce(0) { partial, group in
            partial + (group.isOrphan ? group.subagents.count : (group.parent != nil ? 1 : 0) + group.subagents.count)
        }
        let sectionTitle = hasRemote ? "AI Agent（含远程）" : "本地 AI Agent"
        let countLabel = totalRows > groups.count ? "\(groups.count) 组 · \(totalRows) 项" : "\(groups.count) 组"
        return SchemeACard(palette: palette, padding: 10) {
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 8) {
                    Text(sectionTitle)
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(palette.text.color)
                    Spacer(minLength: 4)
                    Text(countLabel)
                        .font(.system(size: 11, weight: .medium).monospacedDigit())
                        .foregroundStyle(palette.muted.color)
                }
                GeometryReader { geo in
                    let rowWidth = max(380, geo.size.width)
                    AgentGroupRowsView(
                        groups: groups,
                        mode: .overview,
                        theme: theme,
                        rowWidth: rowWidth,
                        forceStaticPhases: forceStaticPhases,
                        staticReduceMotion: motionReduced,
                        elapsedTickSeconds: elapsedTicker.tickDeltaSeconds
                    )
                }
                .frame(height: agentGridHeight)
            }
        }
    }

    private var agentGridHeight: CGFloat {
        var totalHeight: CGFloat = 0
        var rowCount = 0
        for group in snapshot.effectiveAgentGroups {
            if group.isOrphan {
                totalHeight += CGFloat(group.subagents.count) * OverviewGridMetrics.parentRowHeight
                rowCount += group.subagents.count
            } else {
                if group.parent != nil {
                    totalHeight += OverviewGridMetrics.parentRowHeight
                    rowCount += 1
                }
                totalHeight += CGFloat(group.subagents.count) * OverviewGridMetrics.childRowHeight
                rowCount += group.subagents.count
            }
        }
        return max(40, totalHeight + CGFloat(max(0, rowCount - 1)) * 8 + 4)
    }

    private var modelShareCard: some View {
        SchemeACard(palette: palette, padding: 10) {
            VStack(alignment: .leading, spacing: 10) {
                Text("模型占比")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(palette.text.color)
                ForEach(snapshot.models) { model in
                    VStack(alignment: .leading, spacing: 5) {
                        HStack {
                            BrandIconView(
                                id: Self.modelBrandId(in: model.name),
                                size: 14,
                                theme: theme,
                                nonCircularDarkSurface: true
                            )
                            Text(model.name)
                                .font(.system(size: 11, weight: .medium))
                                .foregroundStyle(palette.text.color)
                            Spacer()
                            Text("\(Int((model.share * 100).rounded()))%")
                                .font(.system(size: 11, weight: .semibold).monospacedDigit())
                                .foregroundStyle(palette.muted.color)
                        }
                        GeometryReader { geo in
                            ZStack(alignment: .leading) {
                                RoundedRectangle(cornerRadius: 3)
                                    .fill(palette.wellInset.color)
                                RoundedRectangle(cornerRadius: 3)
                                    .fill(palette.accent.color)
                                    .frame(width: max(2, geo.size.width * CGFloat(model.share)))
                            }
                        }
                        .frame(height: 6)
                    }
                }
            }
        }
    }

    static func modelBrandId(in name: String) -> String {
        let lower = name.lowercased()
        if lower.contains("doubao") { return "doubao" }
        if lower.contains("deepseek") { return "deepseek" }
        if lower.contains("glm") { return "glm" }
        if lower.contains("claude") { return "claude" }
        if lower.contains("gpt") || lower.contains("openai") { return "openai" }
        if lower.contains("gemini") { return "gemini" }
        if lower.contains("qwen") { return "qwen" }
        if lower.contains("kimi") { return "kimi" }
        if lower.contains("minimax") { return "minimax" }
        if lower.contains("mimo") { return "xiaomi_mimo" }
        return "orca"
    }
}
