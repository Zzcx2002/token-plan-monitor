import SwiftUI

enum IslandGridMetrics {
    static let expandedWidth: CGFloat = 392
    static let expandedHeight: CGFloat = 242
    static let collapsedHeight: CGFloat = 34
    static let outerPadding: CGFloat = 12
    static let statusPillWidth: CGFloat = 52
    static let statusPillHeight: CGFloat = 18
    static let elapsedWidth: CGFloat = 42
    static let botBadgeWidth: CGFloat = 34
    static let actionMinWidth: CGFloat = 96
    static let columnCount: Int = 5

    static let phaseSlotWidth: CGFloat = 16.0
    static let phaseIconSize: CGFloat = 8.5
    static let approvalGuardWidth: CGFloat = 3.0
    static let approvalGuardClearanceMin: CGFloat = 4.22
    static let brandColumnWidth: CGFloat = 18.0
    static let brandIconSize: CGFloat = 16.0
    static let columnGap: CGFloat = 6.0
    static let nestedIndent: CGFloat = 12.0
    static let nestedRailWidth: CGFloat = 2.0

    static func phaseRightClearance() -> CGFloat {
        phaseSlotWidth - approvalGuardWidth - phaseIconSize
    }
}

enum OverviewGridMetrics {
    static let columnCount: Int = 6
    static let outerHorizontalPadding: CGFloat = 14
    static let phaseParentSize: CGFloat = 10.0
    static let phaseChildSize: CGFloat = 8.5
    static let phaseToBrandGap: CGFloat = 6.0
    static let brandSize: CGFloat = 16.0
    static let brandToRoleGap: CGFloat = 8.0
    static let roleSlotWidth: CGFloat = 48.0
    static let roleToTitleGap: CGFloat = 8.0
    static let statusWidth: CGFloat = 56.0
    static let statusHeight: CGFloat = 18.0
    static let statusGap: CGFloat = 8.0
    static let elapsedWidth: CGFloat = 42.0
    static let subWrapThreshold: CGFloat = 400.0
    static let minGap: CGFloat = 4.5
}

enum AgentRowMode: Equatable {
    case island
    case overview
}

/// Deterministic fixed-grid column layout shared by rendering and unit geometry tests.
struct AgentRowLayout: Equatable {
    let mode: AgentRowMode
    let rowWidth: CGFloat
    let nested: Bool
    let contentOriginX: CGFloat
    let phaseRect: CGRect
    let brandRect: CGRect
    let roleRect: CGRect
    let titleRect: CGRect
    let botRect: CGRect?
    let statusRect: CGRect
    let elapsedRect: CGRect
    let col3Rect: CGRect
    let phaseIconSize: CGFloat
    let roleBadgeWidth: CGFloat
    let roleSlotWidth: CGFloat
    let showBotBadge: Bool
    let usesSubWrap: Bool

    var columnCount: Int {
        mode == .island ? IslandGridMetrics.columnCount : OverviewGridMetrics.columnCount
    }

    var statusToElapsedGap: CGFloat {
        elapsedRect.minX - statusRect.maxX
    }

    var phaseRightClearance: CGFloat {
        mode == .island
            ? IslandGridMetrics.phaseSlotWidth
                - IslandGridMetrics.approvalGuardWidth
                - IslandGridMetrics.phaseIconSize
            : 0
    }

    var firstStatusColumnIndex: Int {
        mode == .island ? 4 : 5
    }
}

enum AgentRowGrid {
    static func roleBadgeWidth(for text: String) -> CGFloat {
        let count = text.count
        let width = 36.0 + Double(max(0, min(3, count) - 2)) * 6.0
        return CGFloat(min(Double(R10DTokens.roleBadgeMaxWidth), max(Double(R10DTokens.roleBadgeMinWidth), width)))
    }

    static func layout(
        mode: AgentRowMode,
        rowWidth: CGFloat,
        nested: Bool,
        isBotDirect: Bool,
        roleBadge: String
    ) -> AgentRowLayout {
        let badgeWidth = roleBadgeWidth(for: roleBadge)
        switch mode {
        case .island:
            return islandLayout(
                rowWidth: rowWidth,
                nested: nested,
                isBotDirect: isBotDirect,
                badgeWidth: badgeWidth
            )
        case .overview:
            return overviewLayout(
                rowWidth: rowWidth,
                nested: nested,
                isBotDirect: isBotDirect,
                badgeWidth: badgeWidth
            )
        }
    }

    static func islandLayout(
        rowWidth: CGFloat,
        nested: Bool,
        isBotDirect: Bool,
        badgeWidth: CGFloat
    ) -> AgentRowLayout {
        let origin = IslandGridMetrics.outerPadding
        let innerWidth = max(0, rowWidth - origin * 2)
        let phaseX = origin
        let phaseRect = CGRect(
            x: phaseX,
            y: 0,
            width: IslandGridMetrics.phaseSlotWidth,
            height: 20
        )
        let brandX = phaseRect.maxX + IslandGridMetrics.columnGap
        let brandRect = CGRect(
            x: brandX,
            y: 0,
            width: IslandGridMetrics.brandColumnWidth,
            height: 18
        )
        let col3X = brandRect.maxX + IslandGridMetrics.columnGap
        let fixedAfterCol3 = IslandGridMetrics.columnGap
            + IslandGridMetrics.statusPillWidth
            + IslandGridMetrics.columnGap
            + IslandGridMetrics.elapsedWidth
        let col3Width = max(0, origin + innerWidth - col3X - fixedAfterCol3)
        let col3Rect = CGRect(x: col3X, y: 0, width: col3Width, height: 28)
        let contentX = col3X + (nested ? IslandGridMetrics.nestedIndent : 0)
        let availableForRoleAndTitle = max(0, col3Rect.maxX - contentX)
        // Fixed role slot keeps title starts aligned across 2-char / 3-char badges.
        let roleSlotWidth = R10DTokens.roleBadgeMaxWidth
        let roleRect = CGRect(x: contentX, y: 5, width: roleSlotWidth, height: 18)
        let botReserve = R10DTokens.botBadgeWidth + IslandGridMetrics.columnGap
        let remainingAfterRole = max(
            0,
            availableForRoleAndTitle - roleSlotWidth - IslandGridMetrics.columnGap
        )
        let showBot = isBotDirect && remainingAfterRole >= IslandGridMetrics.actionMinWidth
        let botRect = showBot
            ? CGRect(
                x: col3Rect.maxX - R10DTokens.botBadgeWidth,
                y: 5,
                width: R10DTokens.botBadgeWidth,
                height: 18
            )
            : nil
        let titleWidth = max(
            0,
            availableForRoleAndTitle - roleSlotWidth - IslandGridMetrics.columnGap
                - (showBot ? botReserve : 0)
        )
        let titleRect = CGRect(
            x: roleRect.maxX + IslandGridMetrics.columnGap,
            y: 4,
            width: titleWidth,
            height: 22
        )
        let statusX = col3Rect.maxX + IslandGridMetrics.columnGap
        let statusRect = CGRect(
            x: statusX,
            y: 5,
            width: IslandGridMetrics.statusPillWidth,
            height: IslandGridMetrics.statusPillHeight
        )
        let elapsedX = statusRect.maxX + IslandGridMetrics.columnGap
        let elapsedRect = CGRect(
            x: elapsedX,
            y: 5,
            width: IslandGridMetrics.elapsedWidth,
            height: 18
        )
        return AgentRowLayout(
            mode: .island,
            rowWidth: rowWidth,
            nested: nested,
            contentOriginX: origin,
            phaseRect: phaseRect,
            brandRect: brandRect,
            roleRect: roleRect,
            titleRect: titleRect,
            botRect: botRect,
            statusRect: statusRect,
            elapsedRect: elapsedRect,
            col3Rect: col3Rect,
            phaseIconSize: IslandGridMetrics.phaseIconSize,
            roleBadgeWidth: badgeWidth,
            roleSlotWidth: roleSlotWidth,
            showBotBadge: showBot,
            usesSubWrap: false
        )
    }

    static func overviewLayout(
        rowWidth: CGFloat,
        nested: Bool,
        isBotDirect: Bool,
        badgeWidth: CGFloat
    ) -> AgentRowLayout {
        let origin = OverviewGridMetrics.outerHorizontalPadding
        let phaseSlotWidth = OverviewGridMetrics.phaseParentSize
        let phaseSize = nested ? OverviewGridMetrics.phaseChildSize : OverviewGridMetrics.phaseParentSize
        let phaseRect = CGRect(
            x: origin + (phaseSlotWidth - phaseSize) / 2,
            y: 4 + (phaseSlotWidth - phaseSize) / 2,
            width: phaseSize,
            height: phaseSize
        )
        let brandX = origin + phaseSlotWidth + OverviewGridMetrics.phaseToBrandGap
        let brandRect = CGRect(
            x: brandX,
            y: 4,
            width: OverviewGridMetrics.brandSize,
            height: OverviewGridMetrics.brandSize
        )
        let roleX = brandRect.maxX + OverviewGridMetrics.brandToRoleGap
        let roleRect = CGRect(
            x: roleX,
            y: 4,
            width: OverviewGridMetrics.roleSlotWidth,
            height: 18
        )
        let titleX = roleRect.maxX + OverviewGridMetrics.roleToTitleGap
        let statusWidth = OverviewGridMetrics.statusWidth
        let elapsedWidth = OverviewGridMetrics.elapsedWidth
        let elapsedX = rowWidth - origin - elapsedWidth
        let statusX = elapsedX - OverviewGridMetrics.statusGap - statusWidth
        let titleWidth = max(
            0,
            statusX - OverviewGridMetrics.statusGap - titleX
        )
        let showBot = isBotDirect && titleWidth >= IslandGridMetrics.actionMinWidth
        let botRect = showBot
            ? CGRect(
                x: titleX + titleWidth - R10DTokens.botBadgeWidth,
                y: 4,
                width: R10DTokens.botBadgeWidth,
                height: 18
            )
            : nil
        let titleRect = CGRect(
            x: titleX,
            y: 4,
            width: max(0, titleWidth - (showBot ? R10DTokens.botBadgeWidth + 6 : 0)),
            height: 20
        )
        let statusRect = CGRect(
            x: statusX,
            y: 4,
            width: statusWidth,
            height: OverviewGridMetrics.statusHeight
        )
        let elapsedRect = CGRect(
            x: elapsedX,
            y: 4,
            width: elapsedWidth,
            height: 18
        )
        let col3Rect = CGRect(
            x: roleX,
            y: 0,
            width: rowWidth - origin - roleX,
            height: 28
        )
        return AgentRowLayout(
            mode: .overview,
            rowWidth: rowWidth,
            nested: nested,
            contentOriginX: origin,
            phaseRect: phaseRect,
            brandRect: brandRect,
            roleRect: roleRect,
            titleRect: titleRect,
            botRect: botRect,
            statusRect: statusRect,
            elapsedRect: elapsedRect,
            col3Rect: col3Rect,
            phaseIconSize: phaseSize,
            roleBadgeWidth: OverviewGridMetrics.roleSlotWidth,
            roleSlotWidth: OverviewGridMetrics.roleSlotWidth,
            showBotBadge: showBot,
            usesSubWrap: rowWidth < OverviewGridMetrics.subWrapThreshold
        )
    }
}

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
                .offset(x: IslandGridMetrics.approvalGuardWidth)
            } else {
                PhaseIndicatorView(
                    kind: agent.phase.phaseIconKind,
                    size: iconSize,
                    u: phaseU,
                    isDark: theme.isDark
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
        HStack(spacing: 6) {
            titleText
            if layout.showBotBadge {
                BotBadgeView(width: R10DTokens.botBadgeWidth, darkStyle: theme.isDark)
            }
            Spacer(minLength: 0)
        }
        .frame(
            width: layout.titleRect.width + (layout.showBotBadge ? R10DTokens.botBadgeWidth + 6 : 0),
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
                    .font(.system(size: 9, weight: .regular))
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
            return PillTokens(
                foreground: PhaseIconSpec.errorLight,
                backgroundBase: theme.tokens.well,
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
