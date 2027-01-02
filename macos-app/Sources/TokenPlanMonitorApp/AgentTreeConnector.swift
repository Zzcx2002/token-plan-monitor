import SwiftUI

/// Exact §2.1 WCAG-verified colors and line widths for continuous `HIG-36` `L`-tree connectors.
enum AgentTreeConnectorStyle {
    static func strokeColor(isDark: Bool, isHighContrast: Bool) -> RGBA {
        switch (isDark, isHighContrast) {
        case (false, false): return RGBA(hex: "#64748B")
        case (true, false): return RGBA(hex: "#7B8598")
        case (false, true): return RGBA(hex: "#5E626E")
        case (true, true): return RGBA(hex: "#9AA0B0")
        }
    }

    static func lineWidth(isHighContrast: Bool) -> CGFloat {
        isHighContrast ? 1.5 : 1.0
    }
}

struct AgentTreeConnectorSegments: Equatable {
    let stemX: CGFloat
    let verticalStartY: CGFloat?
    let verticalEndY: CGFloat?
    let horizontalStartX: CGFloat?
    let horizontalEndX: CGFloat?
    let horizontalY: CGFloat?

    var isEmpty: Bool {
        verticalStartY == nil && horizontalStartX == nil
    }
}

enum AgentTreeConnectorGeometry {
    static func segments(
        mode: AgentRowMode,
        rowHeight: CGFloat,
        nested: Bool,
        hasExpandedChildren: Bool,
        hasFollowingSibling: Bool,
        rowGapBelow: CGFloat
    ) -> AgentTreeConnectorSegments {
        let stemX: CGFloat
        let armEndX: CGFloat
        let anchorBottom: CGFloat
        switch mode {
        case .island:
            let col3Origin = IslandGridMetrics.rowPadding
                + IslandGridMetrics.phaseSlotWidth
                + IslandGridMetrics.columnGap
                + IslandGridMetrics.brandColumnWidth
                + IslandGridMetrics.columnGap
            stemX = col3Origin + 4.0
            armEndX = col3Origin + IslandGridMetrics.nestedIndent - 1.0
            anchorBottom = (rowHeight + R10DTokens.roleBadgeHeight) * 0.5
        case .overview:
            stemX = 7.0
            armEndX = 12.5
            anchorBottom = (rowHeight + OverviewGridMetrics.phaseParentSize) * 0.5
        }

        let gap = max(0, rowGapBelow)
        if !nested && hasExpandedChildren {
            return AgentTreeConnectorSegments(
                stemX: stemX,
                verticalStartY: anchorBottom,
                verticalEndY: rowHeight + gap,
                horizontalStartX: nil,
                horizontalEndX: nil,
                horizontalY: nil
            )
        }
        if nested && hasFollowingSibling {
            let midY = rowHeight * 0.5
            return AgentTreeConnectorSegments(
                stemX: stemX,
                verticalStartY: 0,
                verticalEndY: rowHeight + gap,
                horizontalStartX: stemX,
                horizontalEndX: armEndX,
                horizontalY: midY
            )
        }
        if nested {
            let midY = rowHeight * 0.5
            return AgentTreeConnectorSegments(
                stemX: stemX,
                verticalStartY: 0,
                verticalEndY: midY,
                horizontalStartX: stemX,
                horizontalEndX: armEndX,
                horizontalY: midY
            )
        }
        return AgentTreeConnectorSegments(
            stemX: stemX,
            verticalStartY: nil,
            verticalEndY: nil,
            horizontalStartX: nil,
            horizontalEndX: nil,
            horizontalY: nil
        )
    }

    static func connectorOverlayHeight(
        rowHeight: CGFloat,
        nested: Bool,
        hasExpandedChildren: Bool,
        hasFollowingSibling: Bool,
        rowGapBelow: CGFloat
    ) -> CGFloat {
        let bridgesGap = (!nested && hasExpandedChildren) || (nested && hasFollowingSibling)
        return bridgesGap ? (rowHeight + max(0, rowGapBelow)) : rowHeight
    }
}

struct AgentTreeConnectorOverlay: View {
    let mode: AgentRowMode
    let rowWidth: CGFloat
    let rowHeight: CGFloat
    let nested: Bool
    let hasExpandedChildren: Bool
    let hasFollowingSibling: Bool
    let rowGapBelow: CGFloat
    let isDark: Bool
    let isHighContrast: Bool

    var body: some View {
        let seg = AgentTreeConnectorGeometry.segments(
            mode: mode,
            rowHeight: rowHeight,
            nested: nested,
            hasExpandedChildren: hasExpandedChildren,
            hasFollowingSibling: hasFollowingSibling,
            rowGapBelow: rowGapBelow
        )
        let overlayH = AgentTreeConnectorGeometry.connectorOverlayHeight(
            rowHeight: rowHeight,
            nested: nested,
            hasExpandedChildren: hasExpandedChildren,
            hasFollowingSibling: hasFollowingSibling,
            rowGapBelow: rowGapBelow
        )
        let strokeColor = AgentTreeConnectorStyle.strokeColor(
            isDark: isDark,
            isHighContrast: isHighContrast
        ).color
        let lw = AgentTreeConnectorStyle.lineWidth(isHighContrast: isHighContrast)
        Canvas { ctx, _ in
            if let vStart = seg.verticalStartY, let vEnd = seg.verticalEndY {
                var vPath = Path()
                vPath.move(to: CGPoint(x: seg.stemX, y: vStart))
                vPath.addLine(to: CGPoint(x: seg.stemX, y: vEnd))
                ctx.stroke(
                    vPath,
                    with: .color(strokeColor),
                    style: StrokeStyle(lineWidth: lw, lineCap: .butt, lineJoin: .miter)
                )
            }
            if let hStart = seg.horizontalStartX,
               let hEnd = seg.horizontalEndX,
               let hY = seg.horizontalY
            {
                var hPath = Path()
                hPath.move(to: CGPoint(x: hStart - lw * 0.5, y: hY))
                hPath.addLine(to: CGPoint(x: hEnd, y: hY))
                ctx.stroke(
                    hPath,
                    with: .color(strokeColor),
                    style: StrokeStyle(lineWidth: lw, lineCap: .butt, lineJoin: .miter)
                )
            }
        }
        .frame(width: rowWidth, height: overlayH, alignment: .topLeading)
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }
}
