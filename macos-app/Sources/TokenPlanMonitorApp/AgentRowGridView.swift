import SwiftUI

struct AgentRowGridView: View {
    let agent: AgentModel
    let mode: AgentRowMode
    let theme: ResolvedTheme
    let rowWidth: CGFloat
    let nested: Bool
    var phaseU: CGFloat? = nil
    let elapsedTickSeconds: Int
    var reduceMotion: Bool = false
    var forceStaticPhases: Bool = false
    var hasExpandedChildren: Bool = false
    var hasFollowingSibling: Bool = false
    var rowGapBelow: CGFloat = 0
    @Environment(\.tpmPaletteId) private var paletteId

    var isLastChild: Bool {
        nested && !hasFollowingSibling
    }

    private var palette: SchemeAPalette {
        SchemeAPalette.resolve(selected: paletteId, theme: theme)
    }

    private var layout: AgentRowLayout {
        AgentRowGrid.layout(
            mode: mode,
            rowWidth: rowWidth,
            nested: nested,
            isBotDirect: agent.isBotDirect,
            roleBadge: agent.roleBadge
        )
    }

    private var island: Bool { mode == .island }

    private var rowHeight: CGFloat {
        island
            ? (nested ? IslandGridMetrics.childRowHeight : IslandGridMetrics.parentRowHeight)
            : OverviewGridMetrics.rowHeight(nested: nested)
    }

    static func waitingApprovalTooltip(phase: AgentPhaseKind, statusText: String) -> String? {
        guard phase == .waitingApproval else { return nil }
        let trimmed = statusText.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty || trimmed == "待审批" || trimmed == "等待审批" {
            return nil
        }
        return trimmed
    }

    var body: some View {
        let layout = layout
        HStack(spacing: 0) {
            phaseColumn(layout: layout)
            Color.clear.frame(width: island ? IslandGridMetrics.columnGap : OverviewGridMetrics.phaseToBrandGap)
            brandColumn(layout: layout)
            Color.clear.frame(width: island ? IslandGridMetrics.columnGap : OverviewGridMetrics.brandToRoleGap)
            if island {
                roleAndTitleColumn(layout: layout)
                Color.clear.frame(width: IslandGridMetrics.columnGap)
                statusColumn(layout: layout)
                Color.clear.frame(width: IslandGridMetrics.columnGap)
                elapsedColumn(layout: layout)
            } else {
                roleColumn(layout: layout)
                Color.clear.frame(width: OverviewGridMetrics.roleToTitleGap)
                titleColumn(layout: layout)
                Spacer(minLength: 0)
                statusColumn(layout: layout)
                Color.clear.frame(width: OverviewGridMetrics.statusGap)
                elapsedColumn(layout: layout)
            }
        }
        .padding(.horizontal, island ? IslandGridMetrics.rowPadding : OverviewGridMetrics.outerHorizontalPadding)
        .frame(width: rowWidth, height: rowHeight, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(rowBackgroundColor)
        )
        .overlay(alignment: .topLeading) {
            if (!nested && hasExpandedChildren) || nested {
                AgentTreeConnectorOverlay(
                    mode: mode,
                    rowWidth: rowWidth,
                    rowHeight: rowHeight,
                    nested: nested,
                    hasExpandedChildren: hasExpandedChildren,
                    hasFollowingSibling: hasFollowingSibling,
                    rowGapBelow: rowGapBelow,
                    isDark: island ? true : theme.isDark,
                    isHighContrast: theme.isHighContrast
                )
            }
        }
    }

    private var rowBackgroundColor: Color {
        if island {
            return (nested ? R10DTokens.nestedRowBackground : R10DTokens.parentRowBackground).color
        }
        return palette.wellInset.color
    }

    private func phaseColumn(layout: AgentRowLayout) -> some View {
        let iconSize = layout.phaseIconSize
        let showGuard = agent.phase == .waitingApproval
        return ZStack(alignment: .leading) {
            if island {
                // Obsidian slot backing keeps the W-A sonar ring separated from the guard
                // bar by >= 1.5pt of #14161B clearance (`HIGH-2`).
                RoundedRectangle(cornerRadius: 4, style: .continuous)
                    .fill(SemanticTokens.islandShell.color)
                    .frame(width: IslandGridMetrics.phaseSlotWidth, height: 18)
                if showGuard {
                    RoundedRectangle(cornerRadius: 1.5, style: .continuous)
                        .fill(R10DTokens.approvalGuard.color)
                        .frame(width: IslandGridMetrics.approvalGuardWidth, height: 16)
                }
                if let fixedU = phaseU {
                    PhaseIndicatorView(
                        kind: agent.phase.d62IconKind(compact: true),
                        size: iconSize,
                        u: fixedU,
                        isDark: true,
                        themeMode: .standardDark,
                        staticOnly: true
                    )
                    .offset(x: IslandGridMetrics.phaseIconOffsetX)
                } else {
                    PhaseAnimatedIndicatorView(
                        phase: agent.phase,
                        size: iconSize,
                        mode: .standardDark,
                        compact: true,
                        reduceMotion: reduceMotion,
                        forceStatic: forceStaticPhases
                    )
                    .offset(x: IslandGridMetrics.phaseIconOffsetX)
                }
            } else {
                if let fixedU = phaseU {
                    PhaseIndicatorView(
                        kind: agent.phase.d62IconKind(compact: nested),
                        size: iconSize,
                        u: fixedU,
                        isDark: theme.isDark,
                        themeMode: theme.mode,
                        staticOnly: true,
                        errorColorOverride: PhaseIconSpec.errorColor(for: theme.mode)
                    )
                } else {
                    PhaseAnimatedIndicatorView(
                        phase: agent.phase,
                        size: iconSize,
                        mode: theme.mode,
                        compact: nested,
                        reduceMotion: reduceMotion,
                        forceStatic: forceStaticPhases,
                        errorColorOverride: PhaseIconSpec.errorColor(for: theme.mode)
                    )
                }
            }
        }
        .frame(
            width: island ? IslandGridMetrics.phaseSlotWidth : OverviewGridMetrics.phaseParentSize,
            height: 20,
            alignment: island ? .leading : .center
        )
    }

    private func brandColumn(layout: AgentRowLayout) -> some View {
        let isCustom = !IslandTitleFormatter.hasBrandIconPNG(brandId: agent.brandId)
        return Group {
            if isCustom {
                Image(systemName: "globe")
                    .font(.system(size: island ? 13 : 13, weight: .medium))
                    .foregroundStyle(island ? SemanticTokens.islandSub.color : theme.tokens.sub.color)
            } else {
                BrandIconView(
                    id: agent.brandId,
                    size: island ? IslandGridMetrics.brandIconSize : OverviewGridMetrics.brandSize,
                    theme: theme,
                    island: island,
                    nonCircularDarkSurface: !island
                )
            }
        }
        .frame(
            width: island ? IslandGridMetrics.brandColumnWidth : OverviewGridMetrics.brandSize,
            height: 20,
            alignment: .center
        )
    }

    private func roleBadgeView(width: CGFloat, islandStyle: Bool) -> some View {
        let fg: RGBA
        let bg: RGBA
        let border: RGBA?
        if islandStyle {
            fg = R10DTokens.islandRoleBadgeForeground
            bg = R10DTokens.islandRoleBadgeBackground
            border = nil
        } else if theme.isHighContrast {
            fg = palette.text
            bg = palette.card
            border = theme.hcBorderColor ?? theme.tokens.wellBorder
        } else if theme.isDark {
            fg = R10DTokens.overviewRoleBadgeDarkForeground
            bg = R10DTokens.overviewRoleBadgeDarkBackground
            border = nil
        } else {
            fg = R10DTokens.overviewRoleBadgeLightForeground
            bg = R10DTokens.overviewRoleBadgeLightBackground
            border = nil
        }
        return Text(agent.roleBadge)
            .font(.system(size: islandStyle ? 10 : 10.5, weight: .semibold))
            .foregroundStyle(fg.color)
            .lineLimit(1)
            .frame(width: width, height: R10DTokens.roleBadgeHeight)
            .background(
                RoundedRectangle(cornerRadius: 5, style: .continuous)
                    .fill(bg.color)
            )
            .overlay(
                RoundedRectangle(cornerRadius: 5, style: .continuous)
                    .strokeBorder(border?.color ?? Color.clear, lineWidth: 1)
            )
    }

    private func roleColumn(layout: AgentRowLayout) -> some View {
        roleBadgeView(width: layout.roleRect.width, islandStyle: false)
            .frame(width: layout.roleRect.width, height: 20)
    }

    private func titleColumn(layout: AgentRowLayout) -> some View {
        HStack(spacing: OverviewGridMetrics.botBadgeGap) {
            if let host = RemotePillMetrics.normalizedHost(agent.remoteHost) {
                RemotePillView(
                    host: host,
                    isDark: theme.isDark,
                    isHighContrast: theme.mode == .hcLight || theme.mode == .hcDark,
                    compactSurface: false
                )
            }
            titleText
            if layout.showBotBadge {
                BotBadgeView(
                    width: R10DTokens.botBadgeWidth,
                    darkStyle: theme.isDark,
                    highContrast: theme.isHighContrast
                )
            }
            Spacer(minLength: 0)
        }
        .frame(
            width: layout.titleRect.width
                + (layout.showBotBadge ? R10DTokens.botBadgeWidth + OverviewGridMetrics.botBadgeGap : 0),
            alignment: .leading
        )
    }

    private var titleText: some View {
        let displayTitle = island
            ? IslandTitleFormatter.displayTitle(for: agent, surface: .expanded)
            : IslandTitleFormatter.cleanTitle(agent.title)
        let fullTitle = IslandTitleFormatter.fullAccessibleTitle(for: agent)
        return VStack(alignment: .leading, spacing: 1) {
            HStack(spacing: 4) {
                if island, let host = RemotePillMetrics.normalizedHost(agent.remoteHost) {
                    RemotePillView(host: host, isDark: true, isHighContrast: theme.isHighContrast, compactSurface: true)
                }
                Text(displayTitle)
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(island ? SemanticTokens.islandText.color : theme.tokens.text.color)
                    .lineLimit(1)
                    .help(fullTitle)
                    .accessibilityLabel(fullTitle)
            }
            if island && !nested && !subtitle.isEmpty {
                Text(subtitle)
                    .font(.system(size: 10, weight: .regular))
                    .foregroundStyle(SemanticTokens.islandSub.color)
                    .lineLimit(1)
            }
        }
    }

    private var subtitle: String {
        if agent.subagentCount > 0 {
            return agent.summary.isEmpty ? "\(agent.subagentCount) 个子代理活跃" : agent.summary
        }
        if !agent.workspace.isEmpty {
            return agent.workspace
        }
        return ""
    }

    private func roleAndTitleColumn(layout: AgentRowLayout) -> some View {
        let col3Width = layout.col3Rect.width
        return HStack(spacing: 0) {
            if nested {
                Color.clear
                    .frame(width: IslandGridMetrics.nestedIndent, height: IslandGridMetrics.childRowHeight)
            }
            roleBadgeView(width: layout.roleBadgeWidth, islandStyle: true)
                .frame(width: layout.roleSlotWidth, alignment: .leading)
            Color.clear.frame(width: IslandGridMetrics.columnGap)
            titleText
            Spacer(minLength: 0)
            if layout.showBotBadge, layout.botRect != nil {
                BotBadgeView(width: R10DTokens.botBadgeWidth, darkStyle: true, highContrast: theme.isHighContrast)
            }
        }
        .padding(.trailing, 0)
        .frame(width: col3Width, alignment: .leading)
    }

    private func statusColumn(layout: AgentRowLayout) -> some View {
        let width = island ? IslandGridMetrics.statusPillWidth : OverviewGridMetrics.statusWidth
        let height = island ? IslandGridMetrics.statusPillHeight : OverviewGridMetrics.statusHeight
        let tip = Self.waitingApprovalTooltip(phase: agent.phase, statusText: agent.statusText)
        let pillTokens = statusPillTokens
        let pill = PillLabel(
            text: agent.phase.shortPillLabel,
            tokens: pillTokens,
            fixedWidth: width,
            fontSize: 10,
            height: height,
            cornerRadius: 5,
            borderColor: (!island && theme.isHighContrast) ? (theme.hcBorderColor ?? pillTokens.foreground) : nil
        )
        .frame(width: width, height: height)
        if let tip {
            return AnyView(pill.help(tip))
        }
        return AnyView(pill)
    }

    private var statusPillTokens: PillTokens {
        if island {
            switch agent.phase {
            case .running:
                return PillTokens(
                    foreground: SemanticTokens.islandLink,
                    backgroundBase: SemanticTokens.islandWell,
                    backgroundTint: .clear,
                    hasBorder: false
                )
            case .waitingApproval:
                return SemanticTokens.offlinePillIsland
            case .waiting:
                return PhaseIconSpec.waitingCapsuleStyle(for: .standardDark, islandSurface: true)
            default:
                return PillTokens(
                    foreground: SemanticTokens.islandSub,
                    backgroundBase: SemanticTokens.islandWell,
                    backgroundTint: .clear,
                    hasBorder: false
                )
            }
        }
        switch agent.phase {
        case .running:
            return PillTokens(
                foreground: palette.accentLink,
                backgroundBase: palette.tierBadgeBg,
                backgroundTint: .clear,
                hasBorder: theme.isHighContrast
            )
        case .waitingApproval:
            return theme.waitingApprovalPill
        case .waiting:
            return PhaseIconSpec.waitingCapsuleStyle(for: theme.mode, islandSurface: false)
        case .completed:
            return PillTokens(
                foreground: palette.statusOkText,
                backgroundBase: palette.statusOkTint,
                backgroundTint: .clear,
                hasBorder: theme.isHighContrast
            )
        default:
            return PillTokens(
                foreground: theme.tokens.sub,
                backgroundBase: theme.tokens.card,
                backgroundTint: .clear,
                hasBorder: theme.isHighContrast
            )
        }
    }

    private func elapsedColumn(layout: AgentRowLayout) -> some View {
        let label = AgentElapsedFormatter.liveLabel(for: agent, tickDeltaSeconds: elapsedTickSeconds)
        let inactive = !agent.phase.isTicking
        let color: Color
        if island {
            color = (inactive ? R10DTokens.islandElapsedInactive(highContrast: theme.isHighContrast) : SemanticTokens.islandText).color
        } else {
            color = (inactive ? theme.tokens.sub : theme.tokens.text).color
        }
        return Text(label)
            .font(.system(size: 10, weight: .medium).monospacedDigit())
            .foregroundStyle(color)
            .lineLimit(1)
            .frame(width: island ? IslandGridMetrics.elapsedWidth : OverviewGridMetrics.elapsedWidth, alignment: .trailing)
    }
}

/// Borderless cyan assistant badge (34pt, `is_bot_direct == true` only); adds 1pt border in HC.
struct BotBadgeView: View {
    let width: CGFloat
    let darkStyle: Bool
    var highContrast: Bool = false

    var body: some View {
        let base = darkStyle ? SemanticTokens.botBadgeDark : SemanticTokens.botBadgeLight
        let fg: RGBA = highContrast
            ? (darkStyle ? SemanticTokens.botBadgeHCDark.foreground : SemanticTokens.botBadgeHCLight.foreground)
            : base.foreground
        let bg: RGBA = highContrast
            ? (darkStyle ? SemanticTokens.botBadgeHCDark.effectiveBackground : SemanticTokens.botBadgeHCLight.effectiveBackground)
            : base.effectiveBackground
        let border: RGBA? = highContrast
            ? RGBA(hex: darkStyle ? "#8E94A4" : "#5E626E")
            : nil
        Text("助手")
            .font(.system(size: 10, weight: .semibold))
            .foregroundStyle(fg.color)
            .lineLimit(1)
            .frame(width: width, height: 18)
            .background(
                RoundedRectangle(cornerRadius: 5, style: .continuous)
                    .fill(bg.color)
            )
            .overlay(
                RoundedRectangle(cornerRadius: 5, style: .continuous)
                    .strokeBorder(border?.color ?? Color.clear, lineWidth: 1)
            )
    }
}

/// Renders grouped agent rows using D-53 fixed columns; orphans never synthesize a fake parent.
struct AgentGroupRowsView: View {
    let groups: [AgentGroupModel]
    let mode: AgentRowMode
    let theme: ResolvedTheme
    let rowWidth: CGFloat
    var forceStaticPhases: Bool = false
    var staticReduceMotion: Bool = false
    var elapsedTickSeconds: Int = 0

    var body: some View {
        VStack(spacing: mode == .island ? IslandGridMetrics.rowGap : 8) {
            ForEach(groups) { group in
                groupRows(group)
            }
        }
    }

    @ViewBuilder
    private func groupRows(_ group: AgentGroupModel) -> some View {
        let gap: CGFloat = mode == .island ? IslandGridMetrics.rowGap : 8
        if group.isOrphan {
            ForEach(group.subagents) { child in
                row(child, nested: false, hasExpandedChildren: false, hasFollowingSibling: false, rowGapBelow: gap)
            }
        } else {
            if let parent = group.parent {
                row(
                    parent,
                    nested: false,
                    summaryOverride: group.summaryLine,
                    hasExpandedChildren: !group.subagents.isEmpty,
                    hasFollowingSibling: false,
                    rowGapBelow: gap
                )
                ForEach(Array(group.subagents.enumerated()), id: \.element.id) { idx, child in
                    row(
                        child,
                        nested: true,
                        hasExpandedChildren: false,
                        hasFollowingSibling: idx < group.subagents.count - 1,
                        rowGapBelow: gap
                    )
                }
            } else {
                ForEach(group.subagents) { child in
                    row(child, nested: false, hasExpandedChildren: false, hasFollowingSibling: false, rowGapBelow: gap)
                }
            }
        }
    }

    static func resolvedIconKind(phase: AgentPhaseKind, nested: Bool, mode: AgentRowMode) -> PhaseIconKind {
        phase.d62IconKind(compact: nested || mode == .island)
    }

    private func row(
        _ agent: AgentModel,
        nested: Bool,
        summaryOverride: String? = nil,
        hasExpandedChildren: Bool = false,
        hasFollowingSibling: Bool = false,
        rowGapBelow: CGFloat = 0
    ) -> some View {
        var model = agent
        if let summaryOverride = summaryOverride, !summaryOverride.isEmpty, agent.subagentCount > 0 {
            model = AgentModel(
                id: agent.id,
                title: agent.title,
                brandId: agent.brandId,
                role: agent.role,
                roleBadge: agent.roleBadge,
                workspace: agent.workspace,
                statusText: agent.statusText,
                phase: agent.phase,
                elapsedLabel: agent.elapsedLabel,
                elapsedBaseSecs: agent.elapsedBaseSecs,
                tokens: agent.tokens,
                isBot: agent.isBot,
                isBotDirect: agent.isBotDirect,
                isSubagent: agent.isSubagent,
                isOrca: agent.isOrca,
                isOrphan: agent.isOrphan,
                subagentCount: agent.subagentCount,
                summary: summaryOverride,
                source: agent.source,
                remoteHost: agent.remoteHost
            )
        }
        return AgentRowGridView(
            agent: model,
            mode: mode,
            theme: theme,
            rowWidth: rowWidth,
            nested: nested,
            phaseU: nil,
            elapsedTickSeconds: elapsedTickSeconds,
            reduceMotion: staticReduceMotion,
            forceStaticPhases: forceStaticPhases,
            hasExpandedChildren: hasExpandedChildren,
            hasFollowingSibling: hasFollowingSibling,
            rowGapBelow: rowGapBelow
        )
    }
}
