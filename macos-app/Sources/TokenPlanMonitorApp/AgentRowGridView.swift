import SwiftUI

struct AgentRowGridView: View {
    let agent: AgentModel
    let mode: AgentRowMode
    let theme: ResolvedTheme
    let rowWidth: CGFloat
    let nested: Bool
    let phaseU: CGFloat
    let elapsedTickSeconds: Int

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
        .padding(.horizontal, island ? IslandGridMetrics.outerPadding : OverviewGridMetrics.outerHorizontalPadding)
        .frame(width: rowWidth, alignment: .leading)
        .frame(minHeight: 28)
        .background(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(rowBackgroundColor)
        )
    }

    private var rowBackgroundColor: Color {
        if island {
            return (nested ? R10DTokens.nestedRowBackground : R10DTokens.parentRowBackground).color
        }
        return theme.tokens.well.color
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
                PhaseIndicatorView(
                    kind: agent.phase.phaseIconKind,
                    size: iconSize,
                    u: phaseU,
                    isDark: true
                )
                .offset(x: IslandGridMetrics.phaseIconOffsetX)
            } else {
                PhaseIndicatorView(
                    kind: agent.phase.phaseIconKind,
                    size: iconSize,
                    u: phaseU,
                    isDark: theme.isDark,
                    errorColorOverride: PhaseIconSpec.errorColor(for: theme.mode)
                )
            }
        }
        .frame(
            width: island ? IslandGridMetrics.phaseSlotWidth : OverviewGridMetrics.phaseParentSize,
            height: 20,
            alignment: island ? .leading : .center
        )
    }

    private func brandColumn(layout: AgentRowLayout) -> some View {
        BrandIconView(
            id: agent.brandId,
            size: island ? IslandGridMetrics.brandIconSize : OverviewGridMetrics.brandSize,
            theme: theme,
            island: island
        )
        .frame(
            width: island ? IslandGridMetrics.brandColumnWidth : OverviewGridMetrics.brandSize,
            height: 20,
            alignment: .center
        )
    }

    private func roleBadgeView(width: CGFloat, islandStyle: Bool) -> some View {
        let fg: RGBA
        let bg: RGBA
        if islandStyle {
            fg = R10DTokens.islandRoleBadgeForeground
            bg = R10DTokens.islandRoleBadgeBackground
        } else if theme.isDark {
            fg = R10DTokens.overviewRoleBadgeDarkForeground
            bg = R10DTokens.overviewRoleBadgeDarkBackground
        } else {
            fg = R10DTokens.overviewRoleBadgeLightForeground
            bg = R10DTokens.overviewRoleBadgeLightBackground
        }
        return Text(agent.roleBadge)
            .font(.system(size: islandStyle ? 10 : 10.5, weight: .semibold))
            .foregroundStyle(fg.color)
            .lineLimit(1)
            .minimumScaleFactor(0.8)
            .frame(width: width, height: R10DTokens.roleBadgeHeight)
            .background(
                RoundedRectangle(cornerRadius: 5, style: .continuous)
                    .fill(bg.color)
            )
    }

    private func roleColumn(layout: AgentRowLayout) -> some View {
        roleBadgeView(width: layout.roleRect.width, islandStyle: false)
            .frame(width: layout.roleRect.width, height: 20)
    }

    private func titleColumn(layout: AgentRowLayout) -> some View {
        HStack(spacing: OverviewGridMetrics.botBadgeGap) {
            titleText
            if layout.showBotBadge {
                BotBadgeView(width: R10DTokens.botBadgeWidth, darkStyle: theme.isDark)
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
        VStack(alignment: .leading, spacing: 1) {
            Text(agent.title)
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(island ? SemanticTokens.islandText.color : theme.tokens.text.color)
                .lineLimit(1)
            if !subtitle.isEmpty {
                Text(subtitle)
                    .font(.system(size: 10, weight: .regular))
                    .foregroundStyle(island ? SemanticTokens.islandSub.color : theme.tokens.sub.color)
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
                HStack(spacing: 0) {
                    RoundedRectangle(cornerRadius: 1, style: .continuous)
                        .fill(R10DTokens.islandHairline.color)
                        .frame(width: IslandGridMetrics.nestedRailWidth, height: 22)
                    Spacer(minLength: 0)
                }
                .frame(width: IslandGridMetrics.nestedIndent - IslandGridMetrics.nestedRailWidth)
            }
            roleBadgeView(width: layout.roleBadgeWidth, islandStyle: true)
                .frame(width: layout.roleSlotWidth, alignment: .leading)
            Color.clear.frame(width: IslandGridMetrics.columnGap)
            titleText
            Spacer(minLength: 0)
            if layout.showBotBadge, layout.botRect != nil {
                BotBadgeView(width: R10DTokens.botBadgeWidth, darkStyle: true)
            }
        }
        .padding(.trailing, 0)
        .frame(width: col3Width, alignment: .leading)
    }

    private func statusColumn(layout: AgentRowLayout) -> some View {
        let width = island ? IslandGridMetrics.statusPillWidth : OverviewGridMetrics.statusWidth
        let height = island ? IslandGridMetrics.statusPillHeight : OverviewGridMetrics.statusHeight
        return PillLabel(
            text: agent.phase.statusLabel,
            tokens: statusPillTokens,
            fixedWidth: width,
            fontSize: 10,
            height: height,
            cornerRadius: 5
        )
        .frame(width: width, height: height)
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
            case .error:
                return PillTokens(
                    foreground: PhaseIconSpec.errorDark,
                    backgroundBase: SemanticTokens.islandWell,
                    backgroundTint: .clear,
                    hasBorder: false
                )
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
                foreground: theme.tokens.link,
                backgroundBase: theme.tokens.well,
                backgroundTint: .clear,
                hasBorder: false
            )
        case .waitingApproval:
            return theme.offlinePill
        case .error:
            let backgroundBase: RGBA
            switch theme.mode {
            case .standardLight: backgroundBase = theme.tokens.well
            case .standardDark: backgroundBase = SemanticTokens.islandShell
            case .hcLight: backgroundBase = theme.tokens.card
            case .hcDark: backgroundBase = theme.tokens.well
            }
            return PillTokens(
                foreground: PhaseIconSpec.errorColor(for: theme.mode),
                backgroundBase: backgroundBase,
                backgroundTint: .clear,
                hasBorder: false
            )
        default:
            return PillTokens(
                foreground: theme.tokens.sub,
                backgroundBase: theme.tokens.well,
                backgroundTint: .clear,
                hasBorder: false
            )
        }
    }

    private func elapsedColumn(layout: AgentRowLayout) -> some View {
        let label = AgentElapsedFormatter.liveLabel(for: agent, tickDeltaSeconds: elapsedTickSeconds)
        let inactive = !agent.phase.isTicking
        let color: Color
        if island {
            color = (inactive ? R10DTokens.islandElapsedInactive : SemanticTokens.islandText).color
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

/// Borderless cyan `Bot` badge (34pt, `is_bot_direct == true` only).
struct BotBadgeView: View {
    let width: CGFloat
    let darkStyle: Bool

    var body: some View {
        let tokens = darkStyle ? SemanticTokens.botBadgeDark : SemanticTokens.botBadgeLight
        Text("Bot")
            .font(.system(size: 10, weight: .semibold))
            .foregroundStyle(tokens.foreground.color)
            .lineLimit(1)
            .frame(width: width, height: 18)
            .background(
                RoundedRectangle(cornerRadius: 5, style: .continuous)
                    .fill(tokens.effectiveBackground.color)
            )
    }
}

/// Renders grouped agent rows using D-53 fixed columns; orphans never synthesize a fake parent.
struct AgentGroupRowsView: View {
    let groups: [AgentGroupModel]
    let mode: AgentRowMode
    let theme: ResolvedTheme
    let rowWidth: CGFloat
    let clock: PhaseAnimationClock?
    var staticReduceMotion: Bool = false
    var elapsedTickSeconds: Int = 0

    var body: some View {
        VStack(spacing: mode == .island ? 6 : 8) {
            ForEach(groups) { group in
                groupRows(group)
            }
        }
    }

    @ViewBuilder
    private func groupRows(_ group: AgentGroupModel) -> some View {
        if group.isOrphan {
            ForEach(group.subagents) { child in
                row(child, nested: false)
            }
        } else {
            if let parent = group.parent {
                row(parent, nested: false, summaryOverride: group.summaryLine)
                ForEach(group.subagents) { child in
                    row(child, nested: true)
                }
            } else {
                ForEach(group.subagents) { child in
                    row(child, nested: false)
                }
            }
        }
    }

    private func row(_ agent: AgentModel, nested: Bool, summaryOverride: String? = nil) -> some View {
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
                source: agent.source
            )
        }
        let kind = model.phase.phaseIconKind
        let u: CGFloat
        if staticReduceMotion {
            u = PhaseIconSpec.snapU(for: kind)
        } else if let clock = clock {
            u = clock.phaseU(for: kind)
        } else {
            u = PhaseIconSpec.snapU(for: kind)
        }
        return AgentRowGridView(
            agent: model,
            mode: mode,
            theme: theme,
            rowWidth: rowWidth,
            nested: nested,
            phaseU: u,
            elapsedTickSeconds: elapsedTickSeconds
        )
    }
}
