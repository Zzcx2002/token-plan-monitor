import SwiftUI

enum IslandGridMetrics {
    static let expandedWidth: CGFloat = 384
    static let expandedHeight: CGFloat = 228
    static let collapsedHeight: CGFloat = 34
    static let outerPadding: CGFloat = 10
    static let rowPadding: CGFloat = 6
    static let parentRowHeight: CGFloat = 34
    static let childRowHeight: CGFloat = 26
    static let rowGap: CGFloat = 4
    static let expandedRowWidth: CGFloat = expandedWidth - outerPadding * 2

    static func expandedOuterWidth(rowWidth: CGFloat = expandedRowWidth) -> CGFloat {
        rowWidth + outerPadding * 2
    }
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
    static let phaseIconOffsetX: CGFloat = 7.0
    static let waSonarMaxRadiusApprox: CGFloat = 6.41
    static let minGuardToSonarClearance: CGFloat = 1.5

    static func phaseRightClearance() -> CGFloat {
        phaseSlotWidth - approvalGuardWidth - phaseIconSize
    }

    static func phaseIconCenterX() -> CGFloat {
        phaseIconOffsetX + phaseIconSize / 2.0
    }

    static func approvalGuardToSonarClearance() -> CGFloat {
        phaseIconCenterX() - waSonarMaxRadiusApprox - approvalGuardWidth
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
    static let parentRowHeight: CGFloat = 32.0
    static let childRowHeight: CGFloat = 26.0
    static let subWrapThreshold: CGFloat = 400.0
    static let minGap: CGFloat = 4.5
    static let botBadgeGap: CGFloat = 4.0

    static func rowHeight(nested: Bool) -> CGFloat {
        nested ? childRowHeight : parentRowHeight
    }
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
        let origin = IslandGridMetrics.rowPadding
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
            width: max(0, titleWidth - (showBot ? R10DTokens.botBadgeWidth + OverviewGridMetrics.botBadgeGap : 0)),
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

