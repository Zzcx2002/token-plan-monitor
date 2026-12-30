import SwiftUI

/// Expanded macOS 灵动岛 (`392pt`, 5-column grid) locked to opaque `#14161B`.
/// The shell stays opaque even when Reduce Transparency is enabled.
struct IslandView: View {
    let snapshot: MockSnapshot
    private let islandTheme = ResolvedTheme.fixed(.standardDark, reduceTransparency: false)

    private var totalsMax: Int {
        max(1, [snapshot.tokens.input, snapshot.tokens.output, snapshot.tokens.cacheRead].max() ?? 1)
    }

    var body: some View {
        ZStack {
            NotchShape()
                .fill(SemanticTokens.islandShell.color)
            VStack(alignment: .leading, spacing: 8) {
                header
                VStack(spacing: 6) {
                    ForEach(snapshot.agents.prefix(3)) { agent in
                        IslandAgentRow(agent: agent, theme: islandTheme)
                    }
                }
                Spacer(minLength: 0)
                tokenSlots
            }
            .padding(.horizontal, IslandGridMetrics.outerPadding)
            .padding(.top, 14)
            .padding(.bottom, IslandGridMetrics.outerPadding)
        }
        .frame(
            width: IslandGridMetrics.expandedWidth,
            height: IslandGridMetrics.expandedHeight
        )
        .accessibilityLabel("macOS 灵动岛")
    }

    private var header: some View {
        HStack(spacing: 8) {
            BrandIconView(id: "orca", size: 16, theme: islandTheme, island: true)
            Text("Token Plan Monitor")
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(SemanticTokens.islandText.color)
            Spacer(minLength: 4)
            if snapshot.offline {
                OfflinePill(theme: islandTheme, island: true)
            }
            Text("v1")
                .font(.system(size: 10, weight: .medium).monospacedDigit())
                .foregroundStyle(SemanticTokens.islandSub.color)
        }
    }

    private var tokenSlots: some View {
        HStack(spacing: 8) {
            ForEach(TokenCategory.allCases) { category in
                IslandTokenSlot(
                    title: category.title,
                    value: category.value(in: snapshot.tokens),
                    maxValue: totalsMax,
                    barColor: category == .cacheRead ? SemanticTokens.islandLink : SemanticTokens.islandAccent
                )
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .background(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(SemanticTokens.islandWell.color)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .strokeBorder(SemanticTokens.islandHairline.color, lineWidth: 1)
        )
    }
}

struct IslandAgentRow: View {
    let agent: MockAgent
    let theme: ResolvedTheme

    var body: some View {
        HStack(spacing: 6) {
            BrandIconView(id: agent.id, size: 16, theme: theme, island: true)
                .frame(width: 22, alignment: .center)
            VStack(alignment: .leading, spacing: 0) {
                Text(agent.name)
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(SemanticTokens.islandText.color)
                    .lineLimit(1)
                Text(agent.role)
                    .font(.system(size: 9, weight: .regular))
                    .foregroundStyle(SemanticTokens.islandSub.color)
                    .lineLimit(1)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            Group {
                if agent.isBot {
                    BotBadge(theme: theme, island: true, width: IslandGridMetrics.botBadgeWidth)
                } else {
                    Color.clear.frame(width: IslandGridMetrics.botBadgeWidth, height: 20)
                }
            }
            .frame(width: IslandGridMetrics.botBadgeWidth)
            PillLabel(
                text: agent.statusLabel,
                tokens: statusPill,
                fixedWidth: IslandGridMetrics.statusPillWidth,
                fontSize: 10
            )
            .frame(width: IslandGridMetrics.statusPillWidth)
            Text(agent.elapsedDisplay)
                .font(.system(size: 10, weight: .medium).monospacedDigit())
                .foregroundStyle(
                    agent.elapsed.isEmpty
                        ? SemanticTokens.islandSub.color
                        : SemanticTokens.islandText.color
                )
                .frame(width: IslandGridMetrics.elapsedWidth, alignment: .trailing)
        }
    }

    private var statusPill: PillTokens {
        switch agent.status {
        case "running":
            return PillTokens.solid(
                foreground: SemanticTokens.islandLink,
                background: SemanticTokens.islandWell
            )
        case "waiting":
            return SemanticTokens.offlinePillIsland
        default:
            return PillTokens.solid(
                foreground: SemanticTokens.islandSub,
                background: SemanticTokens.islandWell
            )
        }
    }
}

struct IslandTokenSlot: View {
    let title: String
    let value: Int
    let maxValue: Int
    let barColor: RGBA

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title)
                .font(.system(size: 10, weight: .medium))
                .foregroundStyle(SemanticTokens.islandSub.color)
            Text(TokenFormat.compact(value))
                .font(.system(size: 11, weight: .semibold).monospacedDigit())
                .foregroundStyle(SemanticTokens.islandText.color)
            GeometryReader { geo in
                let fraction = maxValue > 0 ? min(1.0, Double(value) / Double(maxValue)) : 0
                ZStack(alignment: .leading) {
                    RoundedRectangle(cornerRadius: 2)
                        .fill(SemanticTokens.islandShell.color)
                    RoundedRectangle(cornerRadius: 2)
                        .fill(barColor.color)
                        .frame(width: max(2, geo.size.width * CGFloat(fraction)))
                }
            }
            .frame(height: 4)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}
