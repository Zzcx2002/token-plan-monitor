import AppKit
import Foundation
import SwiftUI
import Testing
@testable import TokenPlanMonitorApp

@Suite struct R10D_D53Tests {
    @Test func islandFiveColumnFixedGridGeometry() {
        #expect(IslandGridMetrics.expandedWidth == 384)
        #expect(IslandGridMetrics.outerPadding == 10)
        #expect(IslandGridMetrics.rowPadding == 6)
        #expect(IslandGridMetrics.expandedRowWidth == 364)
        #expect(IslandGridMetrics.expandedHeight == 228)
        #expect(IslandGridMetrics.columnCount == 5)
        #expect(IslandGridMetrics.phaseSlotWidth == 16.0)
        #expect(IslandGridMetrics.phaseIconSize == 8.5)
        #expect(IslandGridMetrics.approvalGuardWidth == 3.0)
        #expect(IslandGridMetrics.phaseRightClearance() >= 4.22)
        #expect(IslandGridMetrics.brandColumnWidth == 18.0)
        #expect(IslandGridMetrics.brandIconSize == 16.0)
        #expect(IslandGridMetrics.columnGap == 6.0)
        #expect(IslandGridMetrics.statusPillWidth == 52.0)
        #expect(IslandGridMetrics.statusPillHeight == 18.0)
        #expect(IslandGridMetrics.elapsedWidth == 42.0)
        #expect(IslandGridMetrics.botBadgeWidth == 34.0)
        #expect(IslandGridMetrics.actionMinWidth == 96.0)
        #expect(IslandGridMetrics.nestedIndent == 12.0)
        #expect(R10DTokens.roleBadgeMinWidth == 36)
        #expect(R10DTokens.roleBadgeMaxWidth == 48)
        #expect(R10DTokens.roleBadgeHeight == 18)

        let parent = AgentRowGrid.islandLayout(
            rowWidth: IslandGridMetrics.expandedRowWidth,
            nested: false,
            isBotDirect: true,
            badgeWidth: 42
        )
        let nested = AgentRowGrid.islandLayout(
            rowWidth: IslandGridMetrics.expandedRowWidth,
            nested: true,
            isBotDirect: true,
            badgeWidth: 42
        )
        #expect(parent.columnCount == 5)
        #expect(parent.phaseRect.width == 16)
        #expect(parent.brandRect.width == 18)
        #expect(parent.brandRect.minX == nested.brandRect.minX, "nested indent must not push col 2")
        #expect(parent.brandRect.width == nested.brandRect.width)
        #expect(parent.statusRect.width == 52)
        #expect(parent.statusRect.height == 18)
        #expect(parent.elapsedRect.width == 42)
        #expect(parent.statusRect.minX == nested.statusRect.minX)
        #expect(parent.elapsedRect.minX == nested.elapsedRect.minX)
        #expect(nested.roleRect.minX - parent.roleRect.minX == 12.0)
        #expect(parent.showBotBadge)
        #expect(parent.botRect?.width == 34)
        #expect(parent.phaseRightClearance >= 4.22)
        #expect(parent.elapsedRect.maxX <= IslandGridMetrics.expandedRowWidth - IslandGridMetrics.rowPadding)
        #expect(parent.statusRect.maxX <= parent.elapsedRect.minX)

        let noBot = AgentRowGrid.islandLayout(
            rowWidth: IslandGridMetrics.expandedRowWidth,
            nested: false,
            isBotDirect: false,
            badgeWidth: 42
        )
        #expect(!noBot.showBotBadge)
        #expect(noBot.botRect == nil)

        let narrow = AgentRowGrid.islandLayout(
            rowWidth: 260,
            nested: false,
            isBotDirect: true,
            badgeWidth: 42
        )
        #expect(!narrow.showBotBadge, "Bot badge requires >= 96pt remaining width")
    }

    @Test func overviewSixColumnFixedGridGeometry() {
        #expect(OverviewGridMetrics.columnCount == 6)
        #expect(OverviewGridMetrics.statusWidth == 56.0)
        #expect(OverviewGridMetrics.statusGap == 8.0)
        #expect(OverviewGridMetrics.elapsedWidth == 42.0)
        #expect(OverviewGridMetrics.phaseParentSize == 10.0)
        #expect(OverviewGridMetrics.phaseChildSize == 8.5)
        #expect(OverviewGridMetrics.phaseToBrandGap == 6.0)
        #expect(OverviewGridMetrics.brandSize == 16.0)
        #expect(OverviewGridMetrics.brandToRoleGap == 8.0)
        #expect(OverviewGridMetrics.roleSlotWidth == 48.0)
        #expect(OverviewGridMetrics.roleToTitleGap == 8.0)
        #expect(OverviewGridMetrics.subWrapThreshold == 400)

        let regular = AgentRowGrid.overviewLayout(
            rowWidth: 704,
            nested: false,
            isBotDirect: false,
            badgeWidth: 48
        )
        let child = AgentRowGrid.overviewLayout(
            rowWidth: 704,
            nested: true,
            isBotDirect: false,
            badgeWidth: 48
        )
        #expect(regular.columnCount == 6)
        #expect(regular.phaseRect.width == 10.0)
        #expect(child.phaseRect.width == 8.5)
        #expect(regular.brandRect.width == 16)
        #expect(regular.brandRect.minX == child.brandRect.minX)
        #expect(regular.roleRect.width == 48)
        #expect(regular.roleRect.minX == child.roleRect.minX)
        #expect(regular.statusRect.width == 56)
        #expect(regular.elapsedRect.width == 42)
        #expect(regular.statusToElapsedGap == 8.0)
        #expect(regular.elapsedRect.maxX == 704 - OverviewGridMetrics.outerHorizontalPadding)
        #expect(regular.titleRect.minX == regular.roleRect.maxX + 8)
        #expect(regular.titleRect.maxX <= regular.statusRect.minX)
        #expect(!regular.usesSubWrap)

        let narrow = AgentRowGrid.overviewLayout(
            rowWidth: 399,
            nested: false,
            isBotDirect: false,
            badgeWidth: 48
        )
        #expect(narrow.usesSubWrap)
        let boundary = AgentRowGrid.overviewLayout(
            rowWidth: 400,
            nested: false,
            isBotDirect: false,
            badgeWidth: 48
        )
        #expect(!boundary.usesSubWrap)
    }

    @Test func roleBadgeIsTwoToThreeChineseCharacters() {
        #expect(AgentRoleBadge.derive(role: "explore", isOrphan: false) == "探索")
        #expect(AgentRoleBadge.derive(role: "reviewer", isOrphan: false) == "审查")
        #expect(AgentRoleBadge.derive(role: "主代理", isOrphan: false) == "主代理")
        #expect(AgentRoleBadge.derive(role: "子代理", isOrphan: true) == "子代理")
        #expect(AgentRoleBadge.derive(role: "主", isOrphan: true) == "子代理")
        for badge in ["探索", "审查", "执行", "主代理", "子代理"] {
            #expect((2...3).contains(badge.count))
            #expect(badge.unicodeScalars.allSatisfy { (0x4E00...0x9FFF).contains($0.value) })
            let width = AgentRowGrid.roleBadgeWidth(for: badge)
            #expect(width >= 36 && width <= 48)
        }
    }

    @Test func elapsedTicksOnlyForActivePhases() {
        let active = PreviewScenario.snapshot(variant: .overviewLiveDark)
            .effectiveAgentGroups
            .first?.parent
        #expect(active?.phase == .running)
        #expect(active?.phase.isTicking == true)
        let activeLabel = AgentElapsedFormatter.liveLabel(for: active!, tickDeltaSeconds: 3)
        #expect(activeLabel == "03:45")

        let waitingApproval = AgentModel(
            id: "w", title: "W", role: "执行", phase: .waitingApproval,
            elapsedLabel: "00:10", elapsedBaseSecs: 10
        )
        #expect(AgentElapsedFormatter.liveLabel(for: waitingApproval, tickDeltaSeconds: 5) == "00:15")
        #expect(AgentElapsedFormatter.format(totalSeconds: 3725) == "1h02")
        #expect(AgentElapsedFormatter.format(totalSeconds: 59) == "00:59")

        let idle = AgentModel(id: "i", title: "I", role: "执行", phase: .idle, elapsedLabel: "01:00")
        #expect(AgentElapsedFormatter.liveLabel(for: idle, tickDeltaSeconds: 10) == "—")
        #expect(AgentElapsedFormatter.liveLabel(for: idle, tickDeltaSeconds: 10) == "\u{2014}")
        #expect(R10DTokens.islandElapsedInactive == RGBA(hex: "#8891A4"))
    }

    @Test func silentOrcaFiveLayerDefenseHidesAllInactiveBots() {
        #expect(OrcaVisibility.defenseLayers == 5)
        let snapshot = PreviewScenario.snapshot(variant: .island)
        #expect(snapshot.agentGroups.filter(\.isSilentOrca).count == 5)
        let visible = snapshot.effectiveAgentGroups
        #expect(!visible.contains(where: { $0.isSilentOrca }))
        #expect(!visible.contains(where: { group in
            group.parent?.isOrca == true && group.parent?.phase.isActive == false
        }))
        #expect(!visible.flatMap { group -> [AgentModel] in
            var out: [AgentModel] = []
            if let p = group.parent { out.append(p) }
            out.append(contentsOf: group.subagents)
            return out
        }.contains(where: { $0.isOrca && !$0.phase.isActive }))
    }

    @Test func orphanHasZeroFakeParentAndSummaryRow() {
        let snapshot = PreviewScenario.snapshot(variant: .island)
        let visible = snapshot.effectiveAgentGroups
        let orphan = visible.first(where: { $0.isOrphan })
        #expect(orphan != nil)
        #expect(orphan?.parent == nil, "orphan group must not synthesize a fake parent row")
        #expect(orphan?.subagents.first?.title == "OpenClaw")
        let parentSummary = visible.compactMap(\.parent).first(where: { $0.subagentCount > 0 })
        #expect(parentSummary?.summary == "1 个子代理活跃")
        let groupWithSummary = visible.first(where: { $0.id == "group-hermes" })
        #expect(groupWithSummary?.summaryLine == "1 个子代理活跃")
        let allRoles = visible.flatMap { group -> [AgentModel] in
            var out: [AgentModel] = []
            if let p = group.parent { out.append(p) }
            out.append(contentsOf: group.subagents)
            return out
        }.map(\.roleBadge)
        #expect(!allRoles.contains("主"))
    }

    @MainActor
    @Test func islandShellIsAlwaysOpaqueObsidianAndNotchShapeAnimates() {
        #expect(SemanticTokens.islandShell == RGBA(hex: "#14161B"))
        #expect(SemanticTokens.islandShell.alpha == 1.0)
        #expect(R10DTokens.islandTokenWellBackground == RGBA(hex: "#0E1015"))
        #expect(R10DTokens.islandTokenWellText == RGBA(hex: "#D5D9E2"))
        let shape = NotchShape(topEarWidth: 18, topEarDepth: 12, bottomRadius: 18)
        let intermediate = shape.animatableData
        #expect(intermediate.first == 18)
        #expect(intermediate.second.first == 12)
        #expect(intermediate.second.second == 18)
        var animated = shape
        animated.animatableData = AnimatablePair(20, AnimatablePair(14, 20))
        #expect(animated.topEarWidth == 20)
        #expect(animated.topEarDepth == 14)
        #expect(animated.bottomRadius == 20)
        let path = animated.path(in: CGRect(x: 0, y: 0, width: 392, height: 242))
        #expect(!path.isEmpty)
        #expect(abs(path.boundingRect.width - 392) < 0.5)
        #expect(abs(path.boundingRect.height - 242) < 0.5)

        let behavior = NotchWindowController.collectionBehavior
        #expect(behavior.contains(.stationary))
        #expect(behavior.contains(.canJoinAllSpaces))
        #expect(behavior.contains(.fullScreenAuxiliary))
        #expect(behavior.contains(.ignoresCycle))
        #expect(NotchWindowController.expandedSize.width == 384)
        #expect(NotchWindowController.expandedSize.height == 180)
        #expect(NotchWindowController.windowLevel.rawValue == NSWindow.Level.statusBar.rawValue + 3)
        #expect(IslandExpandedMetrics.topContentInset(hasNotch: true, notchHeight: 32) == 38)
        #expect(IslandExpandedMetrics.topContentInset(hasNotch: false, notchHeight: 0) == 12)
        #expect(IslandExpandedMetrics.totalHeight(for: .empty, hasNotch: true, notchHeight: 32) == 180)
        #expect(IslandExpandedMetrics.totalHeight(for: .empty, hasNotch: false, notchHeight: 0) == 154)
        #expect(NotchWindowController.floatingCapsuleSize == CGSize(width: 220, height: 34))
        let frame = CGRect(x: 0, y: 0, width: 1440, height: 900)
        let origin = NotchWindowController.contentOrigin(
            forScreenFrame: frame,
            size: CGSize(width: 368, height: 162)
        )
        #expect(origin.x == 536)
        #expect(origin.y == 738)
    }
}
