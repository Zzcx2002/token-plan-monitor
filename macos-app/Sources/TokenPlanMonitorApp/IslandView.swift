import AppKit
import Combine
import SwiftUI

/// Expanded macOS 灵动岛 (`392pt`, 5-column grid) locked to opaque `#14161B`.
/// The shell stays opaque even when Reduce Transparency is enabled.
struct IslandView: View {
    let snapshot: DashboardSnapshot
    var forceStaticPhases: Bool = false
    private let islandTheme = ResolvedTheme.fixed(.standardDark, reduceTransparency: false)
    @StateObject private var clock = PhaseAnimationClock()
    @StateObject private var reduceMotionMonitor = ReduceMotionMonitor()

    private var motionReduced: Bool {
        forceStaticPhases
            || reduceMotionMonitor.reduceMotion
            || MotionMetrics.reduceMotionEnabled(theme: islandTheme)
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
        ZStack {
            NotchShape()
                .fill(SemanticTokens.islandShell.color)
            VStack(alignment: .leading, spacing: 6) {
                header
                VStack(spacing: 6) {
                    AgentGroupRowsView(
                        groups: Array(snapshot.effectiveAgentGroups.prefix(2)),
                        mode: .island,
                        theme: islandTheme,
                        rowWidth: IslandGridMetrics.expandedWidth,
                        clock: forceStaticPhases ? nil : clock,
                        staticReduceMotion: motionReduced,
                        elapsedTickSeconds: 0
                    )
                }
                Spacer(minLength: 0)
                tokenSlots
            }
            .padding(.horizontal, IslandGridMetrics.outerPadding)
            .padding(.top, 12)
            .padding(.bottom, 10)
        }
        .frame(
            width: IslandGridMetrics.expandedWidth,
            height: IslandGridMetrics.expandedHeight
        )
        .accessibilityLabel("macOS 灵动岛")
        .onAppear { updateClock() }
        .onDisappear { clock.stop() }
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

    private var header: some View {
        HStack(spacing: 8) {
            BrandIconView(id: "orca", size: 16, theme: islandTheme, island: true)
            Text("Token Plan Monitor")
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(SemanticTokens.islandText.color)
            Spacer(minLength: 4)
            if snapshot.resetPending {
                ResetPendingPill(theme: islandTheme, height: 18, fontSize: 10)
            }
            if snapshot.isStale || snapshot.offline {
                CacheStatusPill(text: snapshot.cachePillLabel, theme: islandTheme, height: 18, fontSize: 10)
            }
            Text("版本 0.4.0")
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
                    barColor: category == .cacheRead
                        ? SemanticTokens.islandLink
                        : SemanticTokens.islandAccent
                )
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .background(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(R10DTokens.islandTokenWellBackground.color)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .strokeBorder(SemanticTokens.islandHairline.color, lineWidth: 1)
        )
    }
}

/// Non-notch fallback: floating obsidian capsule docked under the menu bar.
struct IslandFloatingCapsuleView: View {
    let snapshot: DashboardSnapshot
    private let islandTheme = ResolvedTheme.fixed(.standardDark, reduceTransparency: false)

    var body: some View {
        let lead = snapshot.effectiveAgentGroups.compactMap(\.parent).first
        let compactLabel = lead.map { IslandTitleFormatter.displayTitle(for: $0, surface: .collapsed) } ?? ""
        let accessibleLabel = lead.map { IslandTitleFormatter.fullAccessibleTitle(for: $0) } ?? "macOS 灵动岛"
        return HStack(spacing: 6) {
            if let lead, !IslandTitleFormatter.hasBrandIconPNG(brandId: lead.brandId) {
                Image(systemName: "globe")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(SemanticTokens.islandSub.color)
            } else {
                BrandIconView(id: lead?.brandId ?? "orca", size: 14, theme: islandTheme, island: true)
            }
            Text(compactLabel.isEmpty ? "Token Plan Monitor" : compactLabel)
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(SemanticTokens.islandText.color)
                .lineLimit(1)
            if let host = RemotePillMetrics.normalizedHost(lead?.remoteHost) {
                RemotePillView(host: host, isDark: true, isHighContrast: false, compactSurface: true)
            }
            Spacer(minLength: 4)
            if snapshot.resetPending {
                ResetPendingPill(theme: islandTheme, height: 18, fontSize: 10)
            } else if snapshot.isStale || snapshot.offline {
                CacheStatusPill(text: snapshot.cachePillLabel, theme: islandTheme, height: 18, fontSize: 10)
            } else {
                Text("空闲")
                    .font(.system(size: 10, weight: .medium))
                    .foregroundStyle(SemanticTokens.islandSub.color)
            }
        }
        .padding(.horizontal, 10)
        .frame(width: 220, height: 34)
        .background(
            Capsule(style: .continuous)
                .fill(SemanticTokens.islandShell.color)
        )
        .overlay(
            Capsule(style: .continuous)
                .strokeBorder(SemanticTokens.islandHairline.color, lineWidth: 1)
        )
        .help(accessibleLabel)
        .accessibilityLabel(accessibleLabel)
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
                .foregroundStyle(R10DTokens.islandTokenWellText.color.opacity(0.8))
            Text(TokenFormat.compact(value))
                .font(.system(size: 11, weight: .semibold).monospacedDigit())
                .foregroundStyle(R10DTokens.islandTokenWellText.color)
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
