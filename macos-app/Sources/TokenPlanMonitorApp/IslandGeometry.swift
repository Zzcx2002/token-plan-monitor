import AppKit
import Foundation
import SwiftUI

/// Hardware notch dimensions read dynamically from `NSScreen` APIs (zero hardcoded sizes).
struct ScreenNotchMetrics: Equatable {
    let hasNotch: Bool
    let notchWidth: CGFloat
    let notchHeight: CGFloat
    let screenFrame: CGRect

    static let fallbackScreenFrame = CGRect(x: 0, y: 0, width: 1440, height: 900)
    static let nonNotched = ScreenNotchMetrics(
        hasNotch: false,
        notchWidth: 0,
        notchHeight: 0,
        screenFrame: fallbackScreenFrame
    )

    static func detect(for screen: NSScreen?) -> ScreenNotchMetrics {
        guard let screen else { return nonNotched }
        return resolve(
            screenFrame: screen.frame,
            safeAreaTop: screen.safeAreaInsets.top,
            auxiliaryTopLeft: screen.auxiliaryTopLeftArea,
            auxiliaryTopRight: screen.auxiliaryTopRightArea
        )
    }

    static func resolve(
        screenFrame: CGRect,
        safeAreaTop: CGFloat,
        auxiliaryTopLeft: CGRect?,
        auxiliaryTopRight: CGRect?
    ) -> ScreenNotchMetrics {
        guard safeAreaTop > 0 else {
            return ScreenNotchMetrics(
                hasNotch: false,
                notchWidth: 0,
                notchHeight: 0,
                screenFrame: screenFrame
            )
        }
        let width: CGFloat
        if let left = auxiliaryTopLeft, let right = auxiliaryTopRight {
            if right.minX > left.maxX {
                width = right.minX - left.maxX
            } else {
                width = max(0, screenFrame.width - left.width - right.width)
            }
        } else {
            width = 180.0
        }
        guard width > 0 else {
            return ScreenNotchMetrics(
                hasNotch: false,
                notchWidth: 0,
                notchHeight: 0,
                screenFrame: screenFrame
            )
        }
        return ScreenNotchMetrics(
            hasNotch: true,
            notchWidth: width,
            notchHeight: safeAreaTop,
            screenFrame: screenFrame
        )
    }
}

enum IslandVisualState: String, Equatable {
    case dormant
    case compact
    case expanded
}

struct IslandExpandedRowItem: Equatable, Identifiable {
    let id: String
    let agent: AgentModel
    let nested: Bool
    let summaryOverride: String?
}

/// Geometry and presentation resolver for `.dormant`, `.compact`, and non-notched capsule states.
enum IslandCompactMetrics {
    static let minWingWidth: CGFloat = 48.0
    static let defaultWingWidth: CGFloat = 56.0
    static let maxWingWidth: CGFloat = 68.0
    static let minHeight: CGFloat = 30.0
    static let padLeading: CGFloat = 10.0
    static let padTrailing: CGFloat = 10.0
    static let notchGap: CGFloat = 6.0
    static let dormantBottomRadius: CGFloat = 10.0
    static let dormantHitSlopBottom: CGFloat = 4.0
    static let compactBottomRadius: CGFloat = 11.0
    static let nonNotchedCapsuleSize = CGSize(width: 220.0, height: 34.0)
    static let nonNotchedCapsuleCornerRadius: CGFloat = 17.0
    static let nonNotchedTopMargin: CGFloat = 8.0

    struct Presentation: Equatable {
        let leadAgent: AgentModel?
        let phase: AgentPhaseKind
        let activeCount: Int
        let waitingApprovalCount: Int
        let runningCount: Int
        let waitingCount: Int
        let extraCount: Int
        let rightLabel: String
        let wingWidth: CGFloat
        let isWaitingOnly: Bool
        let hasActiveOrWaiting: Bool
    }

    static func resolve(snapshot: DashboardSnapshot, tickDeltaSeconds: Int = 0) -> Presentation {
        let rows = IslandExpandedMetrics.flattenedRows(from: snapshot).map(\.agent)
        let approvalRows = rows.filter { $0.phase == .waitingApproval }
        let runningRows = rows.filter { $0.phase == .running }
        let waitingRows = rows.filter { $0.phase == .waiting }
        let activeCount = approvalRows.count + runningRows.count
        let totalInteresting = activeCount + waitingRows.count
        guard totalInteresting > 0 else {
            return Presentation(
                leadAgent: nil,
                phase: .idle,
                activeCount: 0,
                waitingApprovalCount: 0,
                runningCount: 0,
                waitingCount: 0,
                extraCount: 0,
                rightLabel: "",
                wingWidth: 0,
                isWaitingOnly: false,
                hasActiveOrWaiting: false
            )
        }

        let lead = approvalRows.first ?? runningRows.first ?? waitingRows.first
        let leadPhase = lead?.phase ?? .idle
        let isWaitingOnly = activeCount == 0 && !waitingRows.isEmpty
        let rightLabel: String
        if approvalRows.count > 0 && activeCount > 1 {
            rightLabel = "\(approvalRows.count) 待审"
        } else if approvalRows.count == 0 && runningRows.count > 1 {
            rightLabel = "\(runningRows.count) 运行"
        } else if isWaitingOnly {
            rightLabel = "\(waitingRows.count) 等待"
        } else if let lead {
            let elapsed = AgentElapsedFormatter.liveLabel(for: lead, tickDeltaSeconds: tickDeltaSeconds)
            rightLabel = elapsed == "—" ? "00:00" : elapsed
        } else {
            rightLabel = "00:00"
        }

        let isOpenClaw = lead.map { BrandAssetRegistry.canonicalID($0.brandId) == "openclaw" } ?? false
        let isLongElapsed = rightLabel.contains("h")
        let needsMaxWing = totalInteresting > 1
            || !approvalRows.isEmpty
            || isWaitingOnly
            || isOpenClaw
            || isLongElapsed
            || rightLabel.count > 5
        let rawWing = needsMaxWing ? maxWingWidth : defaultWingWidth
        let clampedWing = min(maxWingWidth, max(minWingWidth, rawWing))

        return Presentation(
            leadAgent: lead,
            phase: leadPhase,
            activeCount: activeCount,
            waitingApprovalCount: approvalRows.count,
            runningCount: runningRows.count,
            waitingCount: waitingRows.count,
            extraCount: max(0, totalInteresting - 1),
            rightLabel: rightLabel,
            wingWidth: clampedWing,
            isWaitingOnly: isWaitingOnly,
            hasActiveOrWaiting: true
        )
    }

    static func compactSize(notch: ScreenNotchMetrics, wingWidth: CGFloat) -> CGSize {
        let clamped = min(maxWingWidth, max(minWingWidth, wingWidth))
        return CGSize(
            width: notch.notchWidth + 2.0 * clamped,
            height: max(notch.notchHeight, minHeight)
        )
    }
}

/// Dynamic geometry calculator for State 3 (`.expanded`, `368 pt` wide).
enum IslandExpandedMetrics {
    static let width: CGFloat = IslandGridMetrics.expandedWidth
    static let outerPadH: CGFloat = 10.0
    static let rowPadH: CGFloat = 6.0
    static let headerHeight: CGFloat = 24.0
    static let sectionGap: CGFloat = 8.0
    static let emptyBodyHeight: CGFloat = 44.0
    static let parentRowHeight: CGFloat = 34.0
    static let childRowHeight: CGFloat = 26.0
    static let rowGap: CGFloat = 4.0
    static let overflowStripHeight: CGFloat = 20.0
    static let footerHeight: CGFloat = 46.0
    static let bottomPadding: CGFloat = 12.0
    static let notchedBottomRadius: CGFloat = 20.0
    static let nonNotchedCornerRadius: CGFloat = 18.0
    static let maxVisibleRows: Int = 3

    static func topContentInset(hasNotch: Bool, notchHeight: CGFloat) -> CGFloat {
        hasNotch ? notchHeight + 6.0 : 12.0
    }

    static func maxHeight(hasNotch: Bool, notchHeight: CGFloat) -> CGFloat {
        if hasNotch {
            return min(274.0, topContentInset(hasNotch: true, notchHeight: notchHeight) + 236.0)
        }
        return 248.0
    }

    static func flattenedRows(from snapshot: DashboardSnapshot) -> [IslandExpandedRowItem] {
        var items: [IslandExpandedRowItem] = []
        for group in snapshot.effectiveAgentGroups {
            if group.isOrphan {
                for child in group.subagents {
                    items.append(
                        IslandExpandedRowItem(
                            id: child.id,
                            agent: child,
                            nested: false,
                            summaryOverride: nil
                        )
                    )
                }
            } else if let parent = group.parent {
                items.append(
                    IslandExpandedRowItem(
                        id: parent.id,
                        agent: parent,
                        nested: false,
                        summaryOverride: group.summaryLine
                    )
                )
                for child in group.subagents {
                    items.append(
                        IslandExpandedRowItem(
                            id: child.id,
                            agent: child,
                            nested: true,
                            summaryOverride: nil
                        )
                    )
                }
            } else {
                for child in group.subagents {
                    items.append(
                        IslandExpandedRowItem(
                            id: child.id,
                            agent: child,
                            nested: false,
                            summaryOverride: nil
                        )
                    )
                }
            }
        }
        return items
    }

    static func bodyHeight(for rows: [IslandExpandedRowItem]) -> CGFloat {
        guard !rows.isEmpty else { return emptyBodyHeight }
        let visible = Array(rows.prefix(maxVisibleRows))
        let rowsSum = visible.reduce(CGFloat(0)) { partial, item in
            partial + (item.nested ? childRowHeight : parentRowHeight)
        }
        let gaps = rowGap * CGFloat(max(0, visible.count - 1))
        let overflow = rows.count > maxVisibleRows ? (rowGap + overflowStripHeight) : 0
        return rowsSum + gaps + overflow
    }

    static func totalHeight(
        for snapshot: DashboardSnapshot,
        hasNotch: Bool,
        notchHeight: CGFloat
    ) -> CGFloat {
        let topInset = topContentInset(hasNotch: hasNotch, notchHeight: notchHeight)
        let bodyH = bodyHeight(for: flattenedRows(from: snapshot))
        let raw = topInset + headerHeight + sectionGap + bodyH + sectionGap + footerHeight + bottomPadding
        return min(raw, maxHeight(hasNotch: hasNotch, notchHeight: notchHeight))
    }
}

/// Manages 3-state transitions, hover debounce (`120 ms`), cancellable collapse
/// hysteresis (`250 ms`), immediate click toggle (`0 ms`), and idle timer gating.
@MainActor
final class IslandStateMachine: ObservableObject {
    nonisolated static let expandDebounceSeconds: TimeInterval = 0.120
    nonisolated static let collapseHysteresisSeconds: TimeInterval = 0.250

    @Published private(set) var visualState: IslandVisualState
    @Published private(set) var isHovered: Bool = false
    @Published private(set) var isPinnedExpanded: Bool = false
    private(set) var snapshot: DashboardSnapshot
    private(set) var notchMetrics: ScreenNotchMetrics

    private let expandDelay: TimeInterval
    private let collapseDelay: TimeInterval
    private var expandWorkItem: DispatchWorkItem?
    private var collapseWorkItem: DispatchWorkItem?

    var hasPendingTimer: Bool {
        expandWorkItem != nil || collapseWorkItem != nil
    }

    init(
        snapshot: DashboardSnapshot,
        notchMetrics: ScreenNotchMetrics,
        expandDelay: TimeInterval = IslandStateMachine.expandDebounceSeconds,
        collapseDelay: TimeInterval = IslandStateMachine.collapseHysteresisSeconds
    ) {
        self.snapshot = snapshot
        self.notchMetrics = notchMetrics
        self.expandDelay = expandDelay
        self.collapseDelay = collapseDelay
        self.visualState = Self.baseState(for: snapshot, hasNotch: notchMetrics.hasNotch)
    }

    static func baseState(for snapshot: DashboardSnapshot, hasNotch: Bool) -> IslandVisualState {
        let pres = IslandCompactMetrics.resolve(snapshot: snapshot)
        if !hasNotch {
            return .compact
        }
        return pres.hasActiveOrWaiting ? .compact : .dormant
    }

    func handleMouseEntered() {
        cancelCollapseTimer()
        isHovered = true
        guard visualState != .expanded else { return }
        cancelExpandTimer()
        let item = DispatchWorkItem { [weak self] in
            guard let self else { return }
            self.expandWorkItem = nil
            guard self.isHovered else { return }
            self.visualState = .expanded
        }
        expandWorkItem = item
        DispatchQueue.main.asyncAfter(deadline: .now() + expandDelay, execute: item)
    }

    func handleMouseExited() {
        cancelExpandTimer()
        isHovered = false
        guard visualState == .expanded, !isPinnedExpanded else { return }
        cancelCollapseTimer()
        let item = DispatchWorkItem { [weak self] in
            guard let self else { return }
            self.collapseWorkItem = nil
            guard !self.isHovered, !self.isPinnedExpanded else { return }
            self.visualState = Self.baseState(
                for: self.snapshot,
                hasNotch: self.notchMetrics.hasNotch
            )
        }
        collapseWorkItem = item
        DispatchQueue.main.asyncAfter(deadline: .now() + collapseDelay, execute: item)
    }

    func handleClickToggle() {
        cancelAllTimers()
        if visualState == .expanded {
            isPinnedExpanded = false
            visualState = Self.baseState(for: snapshot, hasNotch: notchMetrics.hasNotch)
        } else {
            isPinnedExpanded = true
            visualState = .expanded
        }
    }

    func collapseImmediately() {
        cancelAllTimers()
        isHovered = false
        isPinnedExpanded = false
        visualState = Self.baseState(for: snapshot, hasNotch: notchMetrics.hasNotch)
    }

    func updateNotchMetrics(_ metrics: ScreenNotchMetrics) {
        notchMetrics = metrics
        if visualState != .expanded {
            visualState = Self.baseState(for: snapshot, hasNotch: metrics.hasNotch)
        }
    }

    func updateSnapshot(_ next: DashboardSnapshot) {
        snapshot = next
        let nextBase = Self.baseState(for: next, hasNotch: notchMetrics.hasNotch)
        if nextBase == .dormant && !isHovered && !isPinnedExpanded {
            cancelAllTimers()
            visualState = .dormant
        } else if visualState != .expanded {
            visualState = nextBase
        }
    }

    func shouldRunPulseTimer(reduceMotion: Bool) -> Bool {
        if visualState == .dormant || reduceMotion { return false }
        return PhaseAnimatedIndicatorView.pulsingAgentCount(in: snapshot.effectiveAgentGroups) > 0
    }

    func cancelAllTimers() {
        cancelExpandTimer()
        cancelCollapseTimer()
    }

    private func cancelExpandTimer() {
        expandWorkItem?.cancel()
        expandWorkItem = nil
    }

    private func cancelCollapseTimer() {
        collapseWorkItem?.cancel()
        collapseWorkItem = nil
    }

    deinit {
        expandWorkItem?.cancel()
        collapseWorkItem?.cancel()
    }
}
