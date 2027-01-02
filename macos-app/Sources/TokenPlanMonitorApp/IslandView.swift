import AppKit
import Combine
import SwiftUI

/// State 3 expanded macOS 灵动岛 (`384 pt` wide, dynamic height, opaque `#14161B`).
/// The shell stays opaque even when Reduce Transparency is enabled.
struct IslandView: View {
    let snapshot: DashboardSnapshot
    var hasNotch: Bool = true
    var notchHeight: CGFloat = 32.0
    var forceStaticPhases: Bool = false
    var drawShadowInView: Bool = false
    var onOpenMainWindow: () -> Void = {}
    var onCollapse: () -> Void = {}

    @StateObject private var reduceMotionMonitor = ReduceMotionMonitor()
    @StateObject private var elapsedTicker = ActiveElapsedTicker()
    @Environment(\.colorSchemeContrast) private var colorSchemeContrast
    @Environment(\.tpmOverrides) private var overrides

    private var increaseContrast: Bool {
        overrides.mode == .hcDark
            || overrides.mode == .hcLight
            || colorSchemeContrast == .increased
            || NSWorkspace.shared.accessibilityDisplayShouldIncreaseContrast
    }

    private var islandTheme: ResolvedTheme {
        ResolvedTheme.fixed(increaseContrast ? .hcDark : .standardDark, reduceTransparency: false)
    }

    private var motionReduced: Bool {
        forceStaticPhases
            || reduceMotionMonitor.reduceMotion
            || MotionMetrics.reduceMotionEnabled(theme: islandTheme)
    }

    private var rows: [IslandExpandedRowItem] {
        IslandExpandedMetrics.flattenedRows(from: snapshot)
    }

    private var visibleRows: [IslandExpandedRowItem] {
        Array(rows.prefix(IslandExpandedMetrics.maxVisibleRows))
    }

    private var overflowCount: Int {
        max(0, rows.count - IslandExpandedMetrics.maxVisibleRows)
    }

    private var topInset: CGFloat {
        IslandExpandedMetrics.topContentInset(hasNotch: hasNotch, notchHeight: notchHeight)
    }

    private var panelHeight: CGFloat {
        IslandExpandedMetrics.totalHeight(
            for: snapshot,
            hasNotch: hasNotch,
            notchHeight: notchHeight
        )
    }

    private var borderStrokeColor: Color {
        increaseContrast
            ? RGBA(hex: "#8E94A4").color
            : Color.white.opacity(0.12)
    }

    private var borderLineWidth: CGFloat {
        increaseContrast ? 1.0 : 0.5
    }

    @ViewBuilder
    private var shellBackground: some View {
        if hasNotch {
            let shape = UnevenRoundedRectangle(
                topLeadingRadius: 0,
                bottomLeadingRadius: IslandExpandedMetrics.notchedBottomRadius,
                bottomTrailingRadius: IslandExpandedMetrics.notchedBottomRadius,
                topTrailingRadius: 0,
                style: .continuous
            )
            shape
                .fill(SemanticTokens.islandShell.color)
                .overlay(
                    OpenTopNotchBorderShape(bottomRadius: IslandExpandedMetrics.notchedBottomRadius)
                        .stroke(borderStrokeColor, lineWidth: borderLineWidth)
                )
        } else {
            let shape = RoundedRectangle(
                cornerRadius: IslandExpandedMetrics.nonNotchedCornerRadius,
                style: .continuous
            )
            shape
                .fill(SemanticTokens.islandShell.color)
                .overlay(shape.strokeBorder(borderStrokeColor, lineWidth: borderLineWidth))
        }
    }

    var body: some View {
        let base = VStack(alignment: .leading, spacing: 0) {
            Color.clear
                .frame(height: topInset)
                .contentShape(Rectangle())
                .onTapGesture { onCollapse() }
            header
                .frame(height: IslandExpandedMetrics.headerHeight)
            Spacer().frame(height: IslandExpandedMetrics.sectionGap)
            bodySection
            Spacer().frame(height: IslandExpandedMetrics.sectionGap)
            footerWell
                .frame(height: IslandExpandedMetrics.footerHeight)
            Color.clear.frame(height: IslandExpandedMetrics.bottomPadding)
        }
        .padding(.horizontal, IslandExpandedMetrics.outerPadH)
        .frame(width: IslandExpandedMetrics.width, height: panelHeight, alignment: .top)
        .background(shellBackground)
        .accessibilityLabel("macOS 灵动岛")
        .onAppear { elapsedTicker.sync(snapshot: snapshot, forceStatic: forceStaticPhases) }
        .onDisappear { elapsedTicker.stop() }
        .onChange(of: snapshot) { _, next in elapsedTicker.sync(snapshot: next, forceStatic: forceStaticPhases) }
        .onReceive(
            NotificationCenter.default.publisher(
                for: NSWorkspace.accessibilityDisplayOptionsDidChangeNotification
            )
        ) { _ in
            reduceMotionMonitor.refresh()
        }

        if drawShadowInView {
            base.shadow(color: Color.black.opacity(0.32), radius: 12, x: 0, y: 8)
        } else {
            base
        }
    }

    private var header: some View {
        HStack(spacing: 6) {
            HStack(spacing: 6) {
                AppIconView(size: 16, dark: true, island: true)
                Text("Token Plan Monitor")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(RGBA(hex: "#F1F5F9").color)
                    .lineLimit(1)
            }
            .contentShape(Rectangle())
            .onTapGesture { onCollapse() }
            if snapshot.resetPending {
                ResetPendingPill(theme: islandTheme, height: 18, fontSize: 10)
            }
            if snapshot.isStale || snapshot.offline {
                CacheStatusPill(text: snapshot.cachePillLabel, theme: islandTheme, height: 18, fontSize: 10)
            } else if !snapshot.resetPending && !rows.isEmpty {
                let active = rows.filter { $0.agent.phase.isActive }.count
                Text(active > 0 ? "\(active) 活跃" : "待命")
                    .font(.system(size: 10, weight: .medium).monospacedDigit())
                    .foregroundStyle(RGBA(hex: "#CBD5E1").color)
                    .padding(.horizontal, 6)
                    .frame(height: 17)
                    .background(Capsule().fill(Color.white.opacity(0.08)))
            }
            Spacer(minLength: 4)
            Button(action: onOpenMainWindow) {
                Text("打开主窗")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(RGBA(hex: "#93C5FD").color)
                    .padding(.horizontal, 4)
                    .frame(minWidth: 24, minHeight: 24)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .tpmLinkPointer()
            Button(action: onCollapse) {
                Image(systemName: "chevron.up")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(RGBA(hex: "#CBD5E1").color)
                    .frame(minWidth: 24, minHeight: 24)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help("收起灵动岛")
            .accessibilityLabel("收起灵动岛")
        }
    }

    @ViewBuilder
    private var bodySection: some View {
        if rows.isEmpty {
            VStack(spacing: 2) {
                Text("当前无活跃代理")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(RGBA(hex: "#CBD5E1").color)
                Text("有任务启动时自动浮现")
                    .font(.system(size: 10.5, weight: .regular))
                    .foregroundStyle(RGBA(hex: increaseContrast ? "#B4BAC6" : "#9AA3B5").color)
            }
            .frame(maxWidth: .infinity)
            .frame(height: IslandExpandedMetrics.emptyBodyHeight)
            .background(
                RoundedRectangle(cornerRadius: 10, style: .continuous)
                    .fill(RGBA(hex: "#1D2028").color)
            )
        } else {
            VStack(spacing: IslandExpandedMetrics.rowGap) {
                ForEach(Array(visibleRows.enumerated()), id: \.element.id) { idx, item in
                    let nextIsNested = (idx + 1 < visibleRows.count) && visibleRows[idx + 1].nested
                    let hasExpandedChildren = !item.nested && nextIsNested
                    let hasFollowingSibling = item.nested && nextIsNested
                    let agent = item.summaryOverride.flatMap { summary -> AgentModel? in
                        guard !summary.isEmpty, item.agent.subagentCount > 0 else { return nil }
                        return AgentModel(
                            id: item.agent.id,
                            title: item.agent.title,
                            brandId: item.agent.brandId,
                            role: item.agent.role,
                            roleBadge: item.agent.roleBadge,
                            workspace: item.agent.workspace,
                            statusText: item.agent.statusText,
                            phase: item.agent.phase,
                            elapsedLabel: item.agent.elapsedLabel,
                            elapsedBaseSecs: item.agent.elapsedBaseSecs,
                            tokens: item.agent.tokens,
                            isBot: item.agent.isBot,
                            isBotDirect: item.agent.isBotDirect,
                            isSubagent: item.agent.isSubagent,
                            isOrca: item.agent.isOrca,
                            isOrphan: item.agent.isOrphan,
                            subagentCount: item.agent.subagentCount,
                            summary: summary,
                            source: item.agent.source,
                            remoteHost: item.agent.remoteHost
                        )
                    } ?? item.agent
                    AgentRowGridView(
                        agent: agent,
                        mode: .island,
                        theme: islandTheme,
                        rowWidth: IslandGridMetrics.expandedRowWidth,
                        nested: item.nested,
                        phaseU: nil,
                        elapsedTickSeconds: elapsedTicker.tickDeltaSeconds,
                        reduceMotion: motionReduced,
                        forceStaticPhases: forceStaticPhases,
                        hasExpandedChildren: hasExpandedChildren,
                        hasFollowingSibling: hasFollowingSibling,
                        rowGapBelow: IslandExpandedMetrics.rowGap
                    )
                }
                if overflowCount > 0 {
                    Button(action: onOpenMainWindow) {
                        Text("+\(overflowCount) 个更多任务 · 查看主窗")
                            .font(.system(size: 10.5, weight: .medium))
                            .foregroundStyle(RGBA(hex: "#93C5FD").color)
                            .frame(maxWidth: .infinity)
                            .frame(height: IslandExpandedMetrics.overflowStripHeight)
                    }
                    .buttonStyle(.plain)
                    .tpmLinkPointer()
                }
            }
        }
    }

    private var topThreeModelsSummary: String? {
        let source = snapshot.meteredModels.isEmpty ? snapshot.models : snapshot.meteredModels
        let top = Array(source.prefix(3))
        guard !top.isEmpty else { return nil }
        return top.map { m in
            let shortName = m.name.split(separator: "/").last.map(String.init) ?? m.name
            return "\(shortName) \(Int((m.share * 100).rounded()))%"
        }.joined(separator: " · ")
    }

    private var footerWell: some View {
        Group {
            if snapshot.tokens.total > 0 {
                let hitPct = snapshot.todayCacheHitRatePct ?? snapshot.tokens.cacheHitRatePct
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 8) {
                        ForEach(TokenCategory.allCases) { category in
                            HStack(spacing: 3) {
                                Text(category.title)
                                    .font(.system(size: 10, weight: .medium))
                                    .foregroundStyle(RGBA(hex: "#9AA3B5").color)
                                Text(TokenFormat.compact(category.value(in: snapshot.tokens)))
                                    .font(.system(size: 10, weight: .semibold).monospacedDigit())
                                    .foregroundStyle(R10DTokens.islandTokenWellText.color)
                            }
                        }
                        Spacer(minLength: 2)
                        Text(String(format: "命中 %.0f%%", hitPct))
                            .font(.system(size: 10, weight: .semibold).monospacedDigit())
                            .foregroundStyle(RGBA(hex: "#93C5FD").color)
                    }
                    if let summary = topThreeModelsSummary {
                        Text(summary)
                            .font(.system(size: 10, weight: .regular).monospacedDigit())
                            .foregroundStyle(RGBA(hex: "#CBD5E1").color)
                            .lineLimit(1)
                            .truncationMode(.tail)
                    }
                }
                .padding(.horizontal, 10)
            } else {
                Button(action: onOpenMainWindow) {
                    Text("点击打开主窗查看套餐与用量")
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(RGBA(hex: "#9AA3B5").color)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                }
                .buttonStyle(.plain)
                .tpmLinkPointer()
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .fill(R10DTokens.islandTokenWellBackground.color)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .strokeBorder(R10DTokens.islandFooterHairline(highContrast: increaseContrast).color, lineWidth: 1)
        )
    }
}

struct IslandCollapsedPresentation: Equatable {
    let lead: AgentModel?
    let titleText: String?
    let accessibleLabel: String
    let statusPhase: AgentPhaseKind
    let statusLabel: String
}

/// Non-notch fallback: floating obsidian capsule docked 8pt under the screen top.
struct IslandFloatingCapsuleView: View {
    let snapshot: DashboardSnapshot
    @Environment(\.colorSchemeContrast) private var colorSchemeContrast
    @Environment(\.tpmOverrides) private var overrides

    private var increaseContrast: Bool {
        overrides.mode == .hcDark
            || overrides.mode == .hcLight
            || colorSchemeContrast == .increased
            || NSWorkspace.shared.accessibilityDisplayShouldIncreaseContrast
    }

    private var islandTheme: ResolvedTheme {
        ResolvedTheme.fixed(increaseContrast ? .hcDark : .standardDark, reduceTransparency: false)
    }

    static func resolve(snapshot: DashboardSnapshot) -> IslandCollapsedPresentation {
        let groups = snapshot.effectiveAgentGroups
        let parents = groups.compactMap(\.parent)
        let subagents = groups.flatMap(\.subagents)
        let allRows = parents + subagents
        let lead = parents.first(where: { $0.phase.isActive })
            ?? subagents.first(where: { $0.phase.isActive })
            ?? parents.first
            ?? subagents.first
        let titleText: String?
        if let lead {
            let compact = IslandTitleFormatter.displayTitle(for: lead, surface: .collapsed)
            titleText = compact.isEmpty ? nil : compact
        } else {
            titleText = "Token Plan Monitor"
        }
        let accessibleLabel = lead.map { IslandTitleFormatter.fullAccessibleTitle(for: $0) } ?? "macOS 灵动岛"
        if let activeLead = (lead?.phase.isActive == true ? lead : allRows.first(where: { $0.phase.isActive })) {
            return IslandCollapsedPresentation(
                lead: lead,
                titleText: titleText,
                accessibleLabel: accessibleLabel,
                statusPhase: activeLead.phase,
                statusLabel: activeLead.phase.shortPillLabel
            )
        }
        return IslandCollapsedPresentation(
            lead: lead,
            titleText: titleText,
            accessibleLabel: accessibleLabel,
            statusPhase: .idle,
            statusLabel: "空闲"
        )
    }

    private func statusColor(for phase: AgentPhaseKind) -> Color {
        switch phase {
        case .running: return SemanticTokens.islandLink.color
        case .waitingApproval: return SemanticTokens.offlinePillIsland.foreground.color
        case .waiting: return PhaseIconSpec.waitingCapsuleStyle(for: .standardDark, islandSurface: true).foreground.color
        default: return SemanticTokens.islandSub.color
        }
    }

    var body: some View {
        let state = Self.resolve(snapshot: snapshot)
        let size = IslandCompactMetrics.nonNotchedCapsuleSize
        let borderColor = increaseContrast
            ? RGBA(hex: "#8E94A4").color
            : Color.white.opacity(0.09)
        let borderWidth: CGFloat = increaseContrast ? 1.0 : 0.5
        return HStack(spacing: 6) {
            if let lead = state.lead, !IslandTitleFormatter.hasBrandIconPNG(brandId: lead.brandId) {
                Image(systemName: "globe")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(SemanticTokens.islandSub.color)
            } else {
                BrandIconView(id: state.lead?.brandId ?? "orca", size: 14, theme: islandTheme, island: true)
            }
            if let title = state.titleText {
                Text(title)
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(SemanticTokens.islandText.color)
                    .lineLimit(1)
            }
            if let host = RemotePillMetrics.normalizedHost(state.lead?.remoteHost) {
                RemotePillView(host: host, isDark: true, isHighContrast: increaseContrast, compactSurface: true)
            }
            Spacer(minLength: 4)
            if snapshot.resetPending {
                ResetPendingPill(theme: islandTheme, height: 18, fontSize: 10)
            }
            if snapshot.isStale || snapshot.offline {
                CacheStatusPill(text: snapshot.cachePillLabel, theme: islandTheme, height: 18, fontSize: 10)
            } else if !snapshot.resetPending {
                Text(state.statusLabel)
                    .font(.system(size: 10, weight: .medium))
                    .foregroundStyle(statusColor(for: state.statusPhase))
                    .lineLimit(1)
            }
        }
        .padding(.horizontal, 10)
        .frame(width: size.width, height: size.height)
        .background(
            Capsule(style: .continuous)
                .fill(SemanticTokens.islandShell.color)
        )
        .overlay(
            Capsule(style: .continuous)
                .strokeBorder(borderColor, lineWidth: borderWidth)
        )
        .help(state.accessibleLabel)
        .contentShape(Capsule(style: .continuous))
        .accessibilityAddTraits(.isButton)
        .accessibilityLabel(state.accessibleLabel)
        .accessibilityHint("点击展开灵动岛")
    }
}
