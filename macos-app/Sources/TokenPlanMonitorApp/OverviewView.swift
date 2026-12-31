import AppKit
import Combine
import SwiftUI

struct OverviewPage: View {
    let snapshot: DashboardSnapshot
    var forceStaticPhases: Bool = false
    @TPMTheme private var theme
    @StateObject private var clock = PhaseAnimationClock()
    @StateObject private var reduceMotionMonitor = ReduceMotionMonitor()

    private var motionReduced: Bool {
        forceStaticPhases
            || theme.reduceMotion
            || reduceMotionMonitor.reduceMotion
            || MotionMetrics.reduceMotionEnabled(theme: theme)
    }

    private var totalsMax: Int {
        max(1, [snapshot.tokens.input, snapshot.tokens.output, snapshot.tokens.cacheRead].max() ?? 1)
    }

    private var activeCount: Int {
        snapshot.effectiveAgentGroups.reduce(0) { partial, group in
            let parentActive = group.parent?.phase.isActive == true ? 1 : 0
            let children = group.subagents.filter { $0.phase.isActive }.count
            return partial + parentActive + children
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .top, spacing: 16) {
                quotaCard
                    .frame(maxWidth: .infinity)
                tokenUsageCard
                    .frame(maxWidth: .infinity)
            }

            agentCard

            modelShareCard
        }
        .onAppear {
            updateClock()
        }
        .onDisappear {
            clock.stop()
        }
        .onReceive(
            NotificationCenter.default.publisher(
                for: NSWorkspace.accessibilityDisplayOptionsDidChangeNotification
            )
        ) { _ in
            reduceMotionMonitor.refresh()
            updateClock()
        }
    }

    private func updateClock() {
        let reduced = motionReduced
        clock.update(activeAgentCount: reduced ? 0 : activeCount, reduceMotion: reduced)
    }

    private var quotaCard: some View {
        CardContainer(theme: theme) {
            HStack(spacing: 16) {
                QuotaRing(fraction: snapshot.quotaFraction, theme: theme)
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 8) {
                        Text(snapshot.planName)
                            .font(.system(size: 15, weight: .bold))
                            .foregroundStyle(theme.tokens.text.color)
                            .lineLimit(1)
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
                        .foregroundStyle(theme.tokens.sub.color)
                    Text(snapshot.updatedLineLabel)
                        .font(.system(size: 11, weight: .regular).monospacedDigit())
                        .foregroundStyle(theme.tokens.sub.color)
                    Text(String(format: "已用 %.2f / %.2f", snapshot.quotaUsed, snapshot.quotaTotal))
                        .font(.system(size: 12, weight: .semibold).monospacedDigit())
                        .foregroundStyle(theme.tokens.text.color)
                    if snapshot.isStale {
                        Text(snapshot.staleDetail)
                            .font(.system(size: 10))
                            .foregroundStyle(theme.tokens.sub.color)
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
                    .foregroundStyle(theme.tokens.text.color)
                WellContainer(theme: theme) {
                    VStack(alignment: .leading, spacing: 9) {
                        ForEach(TokenCategory.allCases) { category in
                            TokenBar(
                                title: category.title,
                                value: category.value(in: snapshot.tokens),
                                maxValue: totalsMax,
                                barColor: category == .cacheRead
                                    ? theme.tokens.link
                                    : theme.tokens.accentNonText,
                                theme: theme
                            )
                        }
                    }
                }
            }
        }
    }

    private var agentCard: some View {
        CardContainer(theme: theme, padding: 10) {
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 8) {
                    Text("本地 AI Agent")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(theme.tokens.text.color)
                    Spacer(minLength: 4)
                    Text("\(snapshot.effectiveAgentGroups.count) 组")
                        .font(.system(size: 11, weight: .medium).monospacedDigit())
                        .foregroundStyle(theme.tokens.sub.color)
                }
                GeometryReader { geo in
                    let rowWidth = max(380, geo.size.width)
                    AgentGroupRowsView(
                        groups: snapshot.effectiveAgentGroups,
                        mode: .overview,
                        theme: theme,
                        rowWidth: rowWidth,
                        clock: forceStaticPhases ? nil : clock,
                        staticReduceMotion: motionReduced,
                        elapsedTickSeconds: 0
                    )
                }
                .frame(height: agentGridHeight)
            }
        }
    }

    private var agentGridHeight: CGFloat {
        let rows = snapshot.effectiveAgentGroups.reduce(0) { partial, group in
            if group.isOrphan {
                return partial + group.subagents.count
            }
            return partial + (group.parent == nil ? group.subagents.count : 1 + group.subagents.count)
        }
        return max(40, CGFloat(rows) * 28 + CGFloat(max(0, rows - 1)) * 8 + 4)
    }

    private var modelShareCard: some View {
        CardContainer(theme: theme, padding: 10) {
            VStack(alignment: .leading, spacing: 10) {
                Text("模型占比")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(theme.tokens.text.color)
                ForEach(snapshot.models) { model in
                    VStack(alignment: .leading, spacing: 5) {
                        HStack {
                            BrandIconView(
                                id: Self.modelBrandId(in: model.name),
                                size: 14,
                                theme: theme
                            )
                            Text(model.name)
                                .font(.system(size: 11, weight: .medium))
                                .foregroundStyle(theme.tokens.text.color)
                            Spacer()
                            Text("\(Int((model.share * 100).rounded()))%")
                                .font(.system(size: 11, weight: .semibold).monospacedDigit())
                                .foregroundStyle(theme.tokens.sub.color)
                        }
                        GeometryReader { geo in
                            ZStack(alignment: .leading) {
                                RoundedRectangle(cornerRadius: 3)
                                    .fill(theme.tokens.progressTrack.color)
                                RoundedRectangle(cornerRadius: 3)
                                    .fill(theme.tokens.accentNonText.color)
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
