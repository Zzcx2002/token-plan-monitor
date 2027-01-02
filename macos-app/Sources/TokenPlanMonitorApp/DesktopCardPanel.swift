import AppKit
import Combine
import SwiftUI

enum DesktopCardMetrics {
    static let width: CGFloat = 384
    static let height: CGFloat = 118
    static let outerCornerRadius: CGFloat = 16
    static let innerCornerRadius: CGFloat = 12
    static let outerInset: CGFloat = 4
    static let contentPadding: CGFloat = 6
    static let hudSlotCornerRadius: CGFloat = 6
    static let originDefaultsKey = "tpm.desktopCard.origin"
    static let cachePillHeight: CGFloat = 18
    static let resetPillHeight: CGFloat = 18
    static let phaseIconSize: CGFloat = 8.0
    static let footerFontSize: CGFloat = 10.0

    static func phaseIconSize(for kind: PhaseIconKind) -> CGFloat {
        kind == .waitingCompact ? 8.0 : 8.0
    }
}

/// Non-activating borderless resizable panel for the desktop card (Liquid Glass outer chrome).
final class DesktopCardPanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

struct DesktopCardView: View {
    let snapshot: DashboardSnapshot
    var forceStaticPhases: Bool = false
    var layoutOverride: DesktopCardLayoutKind? = nil
    var cardSize: CGSize? = nil
    var isRefreshing: Bool = false
    var onSelectLayout: (DesktopCardLayoutKind) -> Void = { _ in }
    var onRefresh: () -> Void = {}
    var onOpenMainWindow: () -> Void = {}
    var onOpenSettings: () -> Void = {}
    var onHideCard: () -> Void = {}
    @TPMTheme private var theme
    @Environment(\.tpmPreviewRendering) private var previewRendering
    @StateObject private var reduceMotionMonitor = ReduceMotionMonitor()
    @StateObject private var elapsedTicker = ActiveElapsedTicker()

    private var palette: SchemeAPalette {
        SchemeAPalette.resolve(selected: snapshot.appearancePalette, theme: theme)
    }

    private var activeLayout: DesktopCardLayoutKind {
        layoutOverride ?? snapshot.widgetConfig.layout
    }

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

    private var computedMinSize: CGSize {
        DesktopCardMetrics.minSize(
            for: activeLayout,
            accountCount: snapshot.accounts.count,
            meteredCount: snapshot.metered?.accountDetails.count ?? 0,
            hasAgents: !agentRows.isEmpty
        )
    }

    private var targetPreviewSize: CGSize {
        let minS = computedMinSize
        if activeLayout == .bar {
            return CGSize(
                width: max(DesktopCardMetrics.width, minS.width),
                height: max(DesktopCardMetrics.height, minS.height)
            )
        }
        return CGSize(
            width: max(DesktopCardMetrics.width, minS.width),
            height: minS.height
        )
    }

    var body: some View {
        let p = palette
        let content = FloatingPanelChrome(
            kind: .hud,
            cornerRadius: DesktopCardMetrics.outerCornerRadius,
            theme: theme
        ) {
            VStack(alignment: .leading, spacing: 6) {
                header(palette: p)
                layoutBody(palette: p)
                if !agentRows.isEmpty {
                    agentFooter(palette: p)
                }
            }
            .padding(DesktopCardMetrics.contentPadding)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .background(
                RoundedRectangle(
                    cornerRadius: DesktopCardMetrics.innerCornerRadius,
                    style: .continuous
                )
                .fill(p.card.color)
            )
            .overlay(
                RoundedRectangle(
                    cornerRadius: DesktopCardMetrics.innerCornerRadius,
                    style: .continuous
                )
                .strokeBorder(
                    (p.isHighContrast ? p.border : p.cardOuterBorder).color,
                    lineWidth: 1
                )
            )
            .padding(DesktopCardMetrics.outerInset)
        }

        Group {
            if let cardSize {
                content.frame(width: cardSize.width, height: cardSize.height)
            } else {
                content.frame(width: targetPreviewSize.width, height: targetPreviewSize.height)
            }
        }
        .contentShape(RoundedRectangle(cornerRadius: DesktopCardMetrics.outerCornerRadius, style: .continuous))
        .onTapGesture(count: 2) {
            onOpenMainWindow()
        }
        .contextMenu {
            Menu("切换布局") {
                ForEach(DesktopCardLayoutKind.allCases) { kind in
                    Button {
                        onSelectLayout(kind)
                    } label: {
                        if kind == activeLayout {
                            Label(kind.label, systemImage: "checkmark")
                        } else {
                            Label(kind.label, systemImage: kind.symbolName)
                        }
                    }
                }
            }
            Button("刷新数据", action: onRefresh)
            Divider()
            Button("打开主窗口", action: onOpenMainWindow)
            Button("打开设置…", action: onOpenSettings)
            Divider()
            Button("隐藏桌面悬浮卡", action: onHideCard)
        }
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
    }

    @ViewBuilder
    private func layoutBody(palette p: SchemeAPalette) -> some View {
        switch activeLayout {
        case .bar:
            DesktopCardBarBody(snapshot: snapshot, palette: p)
        case .ring:
            DesktopCardRingBody(snapshot: snapshot, palette: p)
        case .stackedPlans:
            DesktopCardStackedPlansBody(snapshot: snapshot, theme: theme, palette: p)
        case .stackedMetered:
            DesktopCardStackedMeteredBody(snapshot: snapshot, theme: theme, palette: p)
        }
    }

    private func header(palette p: SchemeAPalette) -> some View {
        HStack(spacing: 4) {
            AppIconView(size: 16, dark: p.isDark)
            Text("Token Plan Monitor")
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(p.text.color)
                .lineLimit(1)
            if let acc = snapshot.primaryAccount,
               let tier = PlanTierClassifier.visibleTier(for: acc)
            {
                PlanTierBadgeView(tier: tier, palette: p, height: 15, fontSize: 10)
            }
            Spacer(minLength: 2)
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
            if previewRendering {
                Image(systemName: "square.grid.2x2")
                    .font(.system(size: 10, weight: .medium))
                    .foregroundStyle(p.textSecondary.color)
                    .frame(width: 24, height: 24)
            } else {
                Menu {
                    ForEach(DesktopCardLayoutKind.allCases) { kind in
                        Button {
                            onSelectLayout(kind)
                        } label: {
                            if kind == activeLayout {
                                Label(kind.label, systemImage: "checkmark")
                            } else {
                                Label(kind.label, systemImage: kind.symbolName)
                            }
                        }
                    }
                } label: {
                    Image(systemName: "square.grid.2x2")
                        .font(.system(size: 10, weight: .medium))
                        .foregroundStyle(p.textSecondary.color)
                        .frame(minWidth: 24, minHeight: 24)
                        .contentShape(Rectangle())
                }
                .menuStyle(.borderlessButton)
                .menuIndicator(.hidden)
                .frame(width: 24, height: 24)
                .help("切换布局（当前：\(activeLayout.label)）")
                .accessibilityLabel("切换桌面卡布局")
                .accessibilityValue(activeLayout.label)
            }

            Button(action: onRefresh) {
                Image(systemName: "arrow.clockwise")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(isRefreshing ? p.muted.color : p.textSecondary.color)
                    .frame(minWidth: 24, minHeight: 24)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .disabled(isRefreshing)
            .help(isRefreshing ? "刷新中…" : "刷新数据")
            .accessibilityLabel("刷新数据")
        }
    }

    private func agentFooter(palette p: SchemeAPalette) -> some View {
        HStack(spacing: 8) {
            ForEach(agentRows.prefix(3)) { agent in
                let chipTitle = Self.chipDisplayTitle(for: agent)
                let fullTitle = IslandTitleFormatter.fullAccessibleTitle(for: agent)
                HStack(spacing: 3) {
                    PhaseAnimatedIndicatorView(
                        phase: agent.phase,
                        size: (agent.phase == .running || agent.phase == .waitingApproval)
                            ? max(10, DesktopCardMetrics.phaseIconSize(for: agent.phase.phaseIconKind))
                            : DesktopCardMetrics.phaseIconSize(for: agent.phase.phaseIconKind),
                        mode: theme.mode,
                        compact: true,
                        reduceMotion: motionReduced,
                        forceStatic: forceStaticPhases
                    )
                    if Self.usesBrandPNG(for: agent) {
                        BrandIconView(id: agent.brandId, size: 14, theme: theme, nonCircularDarkSurface: true)
                    } else {
                        Image(systemName: "globe")
                            .font(.system(size: 10, weight: .medium))
                            .foregroundStyle(p.textSecondary.color)
                    }
                    if let host = RemotePillMetrics.normalizedHost(agent.remoteHost) {
                        RemotePillView(
                            host: host,
                            isDark: p.isDark,
                            isHighContrast: p.isHighContrast,
                            compactSurface: true
                        )
                    }
                    Text(chipTitle.isEmpty ? agent.roleBadge : chipTitle)
                        .font(.system(size: DesktopCardMetrics.footerFontSize, weight: .semibold))
                        .foregroundStyle(p.text.color)
                        .lineLimit(1)
                        .truncationMode(.tail)
                    Text(AgentElapsedFormatter.liveLabel(for: agent, tickDeltaSeconds: elapsedTicker.tickDeltaSeconds))
                        .font(.system(size: DesktopCardMetrics.footerFontSize, weight: .medium).monospacedDigit())
                        .foregroundStyle(
                            agent.phase.isTicking ? p.text.color : p.textSecondary.color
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
