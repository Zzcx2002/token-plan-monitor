import AppKit
import Combine
import SwiftUI

enum DesktopCardMetrics {
    static let width: CGFloat = 384
    static let height: CGFloat = 108
    static let outerCornerRadius: CGFloat = 14
    static let innerCornerRadius: CGFloat = 10
    static let outerInset: CGFloat = 4
    static let cachePillHeight: CGFloat = 18
    static let resetPillHeight: CGFloat = 18
    static let phaseIconSize: CGFloat = 8.0
    static let footerFontSize: CGFloat = 10.0

    static func phaseIconSize(for kind: PhaseIconKind) -> CGFloat {
        kind == .waitingCompact ? 8.0 : 8.0
    }
}

/// Non-activating borderless panel for the desktop card (Liquid Glass outer chrome).
final class DesktopCardPanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

struct DesktopCardView: View {
    let snapshot: DashboardSnapshot
    var forceStaticPhases: Bool = false
    @TPMTheme private var theme
    @StateObject private var reduceMotionMonitor = ReduceMotionMonitor()

    private var motionReduced: Bool {
        forceStaticPhases
            || theme.reduceMotion
            || reduceMotionMonitor.reduceMotion
            || MotionMetrics.reduceMotionEnabled(theme: theme)
    }

    static func usesBrandPNG(for agent: AgentModel) -> Bool {
        IslandTitleFormatter.hasBrandIconPNG(brandId: agent.brandId)
    }

    static func chipDisplayTitle(for agent: AgentModel) -> String {
        IslandTitleFormatter.displayTitle(for: agent, surface: .expanded)
    }

    private var agentRows: [AgentModel] {
        var rows: [AgentModel] = []
        for group in snapshot.effectiveAgentGroups {
            if let parent = group.parent {
                rows.append(parent)
                rows.append(contentsOf: group.subagents)
            } else {
                rows.append(contentsOf: group.subagents)
            }
        }
        return DesktopCardRowSelector.preferredRows(rows, limit: 3)
    }

    var body: some View {
        FloatingPanelChrome(
            kind: .hud,
            cornerRadius: DesktopCardMetrics.outerCornerRadius,
            theme: theme
        ) {
            VStack(alignment: .leading, spacing: 6) {
                header
                HStack(spacing: 8) {
                    ForEach(TokenCategory.allCases) { category in
                        hudSlot(category)
                    }
                }
                if !agentRows.isEmpty {
                    agentFooter
                }
            }
            .padding(8)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .background(
                RoundedRectangle(
                    cornerRadius: DesktopCardMetrics.innerCornerRadius,
                    style: .continuous
                )
                .fill(theme.tokens.card.color)
            )
            .overlay(
                RoundedRectangle(
                    cornerRadius: DesktopCardMetrics.innerCornerRadius,
                    style: .continuous
                )
                .strokeBorder(theme.tokens.cardBorder.color, lineWidth: 1)
            )
            .padding(DesktopCardMetrics.outerInset)
        }
        .frame(width: DesktopCardMetrics.width, height: DesktopCardMetrics.height)
        .onReceive(
            NotificationCenter.default.publisher(
                for: NSWorkspace.accessibilityDisplayOptionsDidChangeNotification
            )
        ) { _ in
            reduceMotionMonitor.refresh()
        }
    }

    private var header: some View {
        let palette = SchemeAPalette.resolve(selected: snapshot.appearancePalette, theme: theme)
        return HStack(spacing: 6) {
            BrandIconView(id: "orca", size: 15, theme: theme)
            Text("Token Plan Monitor")
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(theme.tokens.text.color)
                .lineLimit(1)
            if let acc = snapshot.primaryAccount,
               let tier = PlanTierClassifier.visibleTier(for: acc)
            {
                PlanTierBadgeView(tier: tier, palette: palette, height: 15, fontSize: 10)
            }
            Spacer(minLength: 4)
            if snapshot.isStale || snapshot.offline {
                CacheStatusPill(
                    text: snapshot.desktopCacheLabel,
                    theme: theme,
                    height: DesktopCardMetrics.cachePillHeight,
                    fontSize: R10CTokens.desktopCacheFontSize
                )
                .help(snapshot.staleDetail)
            }
            if snapshot.resetPending {
                ResetPendingPill(
                    theme: theme,
                    height: DesktopCardMetrics.resetPillHeight,
                    fontSize: 10
                )
            }
        }
    }

    private var agentFooter: some View {
        HStack(spacing: 8) {
            ForEach(agentRows.prefix(3)) { agent in
                let chipTitle = Self.chipDisplayTitle(for: agent)
                let fullTitle = IslandTitleFormatter.fullAccessibleTitle(for: agent)
                HStack(spacing: 3) {
                    PhaseAnimatedIndicatorView(
                        phase: agent.phase,
                        size: DesktopCardMetrics.phaseIconSize(for: agent.phase.phaseIconKind),
                        mode: theme.mode,
                        compact: true,
                        reduceMotion: motionReduced,
                        forceStatic: forceStaticPhases
                    )
                    if Self.usesBrandPNG(for: agent) {
                        BrandIconView(id: agent.brandId, size: 12, theme: theme)
                    } else {
                        Image(systemName: "globe")
                            .font(.system(size: 10, weight: .medium))
                            .foregroundStyle(theme.tokens.sub.color)
                    }
                    if let host = RemotePillMetrics.normalizedHost(agent.remoteHost) {
                        RemotePillView(
                            host: host,
                            isDark: theme.isDark,
                            isHighContrast: theme.isHighContrast,
                            compactSurface: true
                        )
                    }
                    Text(chipTitle.isEmpty ? agent.roleBadge : chipTitle)
                        .font(.system(size: DesktopCardMetrics.footerFontSize, weight: .semibold))
                        .foregroundStyle(theme.tokens.text.color)
                        .lineLimit(1)
                        .truncationMode(.tail)
                    Text(AgentElapsedFormatter.liveLabel(for: agent, tickDeltaSeconds: 0))
                        .font(.system(size: DesktopCardMetrics.footerFontSize, weight: .medium).monospacedDigit())
                        .foregroundStyle(
                            agent.phase.isTicking ? theme.tokens.text.color : theme.tokens.sub.color
                        )
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                        .layoutPriority(1)
                }
                .help(fullTitle)
                .accessibilityLabel(fullTitle)
            }
            Spacer(minLength: 0)
        }
    }

    private func hudSlot(_ category: TokenCategory) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(category.title)
                .font(.system(size: 10, weight: .medium))
                .foregroundStyle(theme.tokens.sub.color)
            Text(TokenFormat.compact(category.value(in: snapshot.tokens)))
                .font(.system(size: 12, weight: .bold).monospacedDigit())
                .foregroundStyle(theme.tokens.text.color)
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 5)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .fill(theme.tokens.hudSlot.color)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .strokeBorder(theme.tokens.wellBorder.color, lineWidth: 1)
        )
    }
}

/// Selects compact footer rows to keep all three active phase states visible.
enum DesktopCardRowSelector {
    static let phasePreference: [PhaseIconKind] = [
        .runningArc, .waitingApprovalSonar, .waitingCompact, .errorCross, .idleStatic
    ]

    static func preferredRows(_ rows: [AgentModel], limit: Int = 3) -> [AgentModel] {
        var selected: [AgentModel] = []
        for kind in phasePreference where selected.count < limit {
            if let match = rows.first(where: { $0.phase.phaseIconKind == kind }) {
                selected.append(match)
            }
        }
        for row in rows where selected.count < limit {
            if !selected.contains(where: { $0.id == row.id }) {
                selected.append(row)
            }
        }
        return selected
    }
}

@MainActor
private struct LiveDesktopCardRootView: View {
    @ObservedObject var store: RuntimeStore

    var body: some View {
        DesktopCardView(snapshot: store.snapshot)
    }
}

@MainActor
final class DesktopCardController: NSWindowController {
    private var cancellables: Set<AnyCancellable> = []

    var isCardVisible: Bool { window?.isVisible == true }

    init(store: RuntimeStore) {
        let size = CGSize(width: DesktopCardMetrics.width, height: DesktopCardMetrics.height)
        let frame = CGRect(origin: CGPoint(x: 120, y: 120), size: size)
        let panel = DesktopCardPanel(
            contentRect: frame,
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.hidesOnDeactivate = false
        panel.becomesKeyOnlyIfNeeded = true
        panel.isFloatingPanel = true
        panel.level = .floating
        panel.collectionBehavior = [
            .stationary, .canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle
        ]
        let host = NSHostingView(rootView: LiveDesktopCardRootView(store: store))
        host.frame = CGRect(origin: .zero, size: size)
        panel.contentView = host
        super.init(window: panel)

        store.$snapshot
            .sink { [weak self] next in
                self?.syncVisibility(visible: next.widgetVisible)
            }
            .store(in: &cancellables)
    }

    init(snapshot: DashboardSnapshot) {
        let size = CGSize(width: DesktopCardMetrics.width, height: DesktopCardMetrics.height)
        let frame = CGRect(origin: CGPoint(x: 120, y: 120), size: size)
        let panel = DesktopCardPanel(
            contentRect: frame,
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.hidesOnDeactivate = false
        panel.becomesKeyOnlyIfNeeded = true
        panel.isFloatingPanel = true
        panel.level = .floating
        panel.collectionBehavior = [
            .stationary, .canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle
        ]
        let appearance = NSApp.effectiveAppearance
        let isDark = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
        let resolved = ResolvedTheme.resolve(
            colorScheme: isDark ? .dark : .light,
            increaseContrast: NSWorkspace.shared.accessibilityDisplayShouldIncreaseContrast,
            reduceTransparency: NSWorkspace.shared.accessibilityDisplayShouldReduceTransparency,
            reduceMotion: NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
        )
        let overrides = TPMEnvironmentOverrides(
            mode: resolved.mode,
            reduceTransparency: resolved.reduceTransparency,
            reduceMotion: resolved.reduceMotion
        )
        let host = NSHostingView(
            rootView: DesktopCardView(snapshot: snapshot)
                .environment(\.tpmOverrides, overrides)
        )
        host.frame = CGRect(origin: .zero, size: size)
        panel.contentView = host
        super.init(window: panel)
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) is not supported")
    }

    func showNonActivating() {
        guard let window = window else { return }
        if !window.isVisible {
            window.orderFront(nil)
        }
    }

    func syncVisibility(visible: Bool) {
        guard let window = window else { return }
        if visible {
            showNonActivating()
        } else if window.isVisible {
            window.orderOut(nil)
        }
    }
}
