import AppKit
import SwiftUI

/// State 1 (`.dormant`): opaque notch-flush obsidian silhouette (`shadow = 0`, `rim = 0`, `0.00%` CPU).
struct IslandNotchDormantView: View {
    let notchWidth: CGFloat
    let notchHeight: CGFloat
    var includeHitSlop: Bool = false

    var body: some View {
        let shape = UnevenRoundedRectangle(
            topLeadingRadius: 0,
            bottomLeadingRadius: IslandCompactMetrics.dormantBottomRadius,
            bottomTrailingRadius: IslandCompactMetrics.dormantBottomRadius,
            topTrailingRadius: 0,
            style: .continuous
        )
        VStack(spacing: 0) {
            shape
                .fill(SemanticTokens.islandShell.color)
                .frame(width: notchWidth, height: notchHeight)
            if includeHitSlop {
                Color.clear
                    .frame(width: notchWidth, height: IslandCompactMetrics.dormantHitSlopBottom)
            }
        }
        .contentShape(Rectangle())
        .accessibilityAddTraits(.isButton)
        .accessibilityLabel("macOS 灵动岛待命")
        .accessibilityHint("点击展开灵动岛")
    }
}

/// Open-top notch border shape (`HIG-30`): strokes strictly left, bottom, and right edges at `y=0`.
struct OpenTopNotchBorderShape: Shape {
    let bottomRadius: CGFloat

    func path(in rect: CGRect) -> Path {
        let r = max(0, min(bottomRadius, min(rect.width * 0.5, rect.height)))
        var p = Path()
        p.move(to: CGPoint(x: rect.minX, y: rect.minY))
        p.addLine(to: CGPoint(x: rect.minX, y: rect.maxY - r))
        p.addArc(
            center: CGPoint(x: rect.minX + r, y: rect.maxY - r),
            radius: r,
            startAngle: .degrees(180),
            endAngle: .degrees(90),
            clockwise: true
        )
        p.addLine(to: CGPoint(x: rect.maxX - r, y: rect.maxY))
        p.addArc(
            center: CGPoint(x: rect.maxX - r, y: rect.maxY - r),
            radius: r,
            startAngle: .degrees(90),
            endAngle: .degrees(0),
            clockwise: true
        )
        p.addLine(to: CGPoint(x: rect.maxX, y: rect.minY))
        return p
    }
}

/// State 2 (`.compact`): symmetric left/right wings flanking the hardware notch (`48..68 pt`).
struct IslandNotchCompactView: View {
    let snapshot: DashboardSnapshot
    let notch: ScreenNotchMetrics
    var forceStaticPhases: Bool = false

    @StateObject private var reduceMotionMonitor = ReduceMotionMonitor()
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

    var body: some View {
        let pres = IslandCompactMetrics.resolve(snapshot: snapshot)
        let wingW = max(IslandCompactMetrics.minWingWidth, pres.wingWidth)
        let totalSize = IslandCompactMetrics.compactSize(notch: notch, wingWidth: wingW)
        let borderColor = increaseContrast
            ? RGBA(hex: "#8E94A4").color
            : Color.white.opacity(0.09)
        let borderWidth: CGFloat = increaseContrast ? 1.0 : 0.5
        let shape = UnevenRoundedRectangle(
            topLeadingRadius: 0,
            bottomLeadingRadius: IslandCompactMetrics.compactBottomRadius,
            bottomTrailingRadius: IslandCompactMetrics.compactBottomRadius,
            topTrailingRadius: 0,
            style: .continuous
        )
        let labelColor: Color = {
            if pres.waitingApprovalCount > 0 { return RGBA(hex: "#FBBF24").color }
            if pres.isWaitingOnly { return RGBA(hex: "#BAC2D0").color }
            return RGBA(hex: "#E6EAF2").color
        }()

        HStack(spacing: 0) {
            leftWing(pres: pres, width: wingW, height: totalSize.height)
            Color.clear.frame(width: notch.notchWidth, height: totalSize.height)
            rightWing(pres: pres, labelColor: labelColor, width: wingW, height: totalSize.height)
        }
        .frame(width: totalSize.width, height: totalSize.height)
        .background(
            shape
                .fill(SemanticTokens.islandShell.color)
                .overlay(
                    OpenTopNotchBorderShape(bottomRadius: IslandCompactMetrics.compactBottomRadius)
                        .stroke(borderColor, lineWidth: borderWidth)
                )
        )
        .contentShape(Rectangle())
        .accessibilityAddTraits(.isButton)
        .accessibilityLabel("macOS 灵动岛紧凑状态 \(pres.rightLabel)")
        .accessibilityHint("点击展开灵动岛")
        .onReceive(
            NotificationCenter.default.publisher(
                for: NSWorkspace.accessibilityDisplayOptionsDidChangeNotification
            )
        ) { _ in
            reduceMotionMonitor.refresh()
        }
    }

    private func leftWing(
        pres: IslandCompactMetrics.Presentation,
        width: CGFloat,
        height: CGFloat
    ) -> some View {
        let staticPhase = forceStaticPhases || pres.isWaitingOnly || motionReduced
        let hasExtra = pres.extraCount > 0 && width >= 62
        let iconSize: CGFloat = hasExtra ? 14 : 16
        return HStack(spacing: hasExtra ? 3 : 5) {
            PhaseAnimatedIndicatorView(
                phase: pres.phase,
                size: 9.0,
                mode: .standardDark,
                compact: true,
                reduceMotion: staticPhase,
                forceStatic: staticPhase
            )
            if let lead = pres.leadAgent,
               !IslandTitleFormatter.hasBrandIconPNG(brandId: lead.brandId)
            {
                Image(systemName: "globe")
                    .font(.system(size: iconSize - 2, weight: .medium))
                    .foregroundStyle(RGBA(hex: "#9AA3B5").color)
            } else {
                BrandIconView(
                    id: pres.leadAgent?.brandId ?? "orca",
                    size: iconSize,
                    theme: islandTheme,
                    island: true
                )
            }
            if hasExtra {
                Text("+\(pres.extraCount)")
                    .font(.system(size: 10, weight: .semibold).monospacedDigit())
                    .foregroundStyle(RGBA(hex: "#CBD5E1").color)
                    .lineLimit(1)
                    .fixedSize(horizontal: true, vertical: false)
            }
        }
        .padding(.leading, hasExtra ? 6 : IslandCompactMetrics.padLeading)
        .padding(.trailing, hasExtra ? 4 : IslandCompactMetrics.notchGap)
        .frame(width: width, height: height, alignment: .leading)
        .clipped()
    }

    private func rightWing(
        pres: IslandCompactMetrics.Presentation,
        labelColor: Color,
        width: CGFloat,
        height: CGFloat
    ) -> some View {
        HStack(spacing: 4) {
            Text(pres.rightLabel)
                .font(.system(size: 11.5, weight: .semibold).monospacedDigit())
                .foregroundStyle(labelColor)
                .lineLimit(1)
                .fixedSize(horizontal: true, vertical: false)
        }
        .padding(.leading, IslandCompactMetrics.notchGap)
        .padding(.trailing, IslandCompactMetrics.padTrailing)
        .frame(width: width, height: height, alignment: .trailing)
    }
}

/// Live `@ObservedObject RuntimeStore` root view switching across the 3 island states.
struct LiveNotchIslandRootView: View {
    @ObservedObject var store: RuntimeStore
    @ObservedObject var stateMachine: IslandStateMachine
    let onOpenMainWindow: () -> Void
    @Environment(\.colorSchemeContrast) private var colorSchemeContrast

    private var increaseContrast: Bool {
        colorSchemeContrast == .increased
            || NSWorkspace.shared.accessibilityDisplayShouldIncreaseContrast
    }

    var body: some View {
        let notch = stateMachine.notchMetrics
        let snapshot = store.snapshot
        let islandMode: TPMThemeMode = increaseContrast ? .hcDark : .standardDark
        Group {
            if notch.hasNotch {
                switch stateMachine.visualState {
                case .dormant:
                    IslandNotchDormantView(
                        notchWidth: notch.notchWidth,
                        notchHeight: notch.notchHeight,
                        includeHitSlop: true
                    )
                    .onTapGesture { stateMachine.handleClickToggle() }
                case .compact:
                    IslandNotchCompactView(
                        snapshot: snapshot,
                        notch: notch
                    )
                    .onTapGesture { stateMachine.handleClickToggle() }
                case .expanded:
                    IslandView(
                        snapshot: snapshot,
                        hasNotch: true,
                        notchHeight: notch.notchHeight,
                        onOpenMainWindow: onOpenMainWindow,
                        onCollapse: { stateMachine.handleClickToggle() }
                    )
                }
            } else {
                switch stateMachine.visualState {
                case .dormant, .compact:
                    IslandFloatingCapsuleView(snapshot: snapshot)
                        .onTapGesture { stateMachine.handleClickToggle() }
                case .expanded:
                    IslandView(
                        snapshot: snapshot,
                        hasNotch: false,
                        notchHeight: 0,
                        onOpenMainWindow: onOpenMainWindow,
                        onCollapse: { stateMachine.handleClickToggle() }
                    )
                }
            }
        }
        .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: islandMode))
    }
}
