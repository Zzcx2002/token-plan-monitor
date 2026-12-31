import AppKit
import QuartzCore
import SwiftUI

/// Critically damped spring specification mapped 1:1 to Core Animation `CASpringAnimation`.
struct SpringSpec: Equatable {
    let stiffness: Double
    let damping: Double
    let mass: Double

    init(stiffness: Double, damping: Double, mass: Double = 1.0) {
        self.stiffness = stiffness
        self.damping = damping
        self.mass = mass
    }

    var dampingRatio: Double {
        damping / (2.0 * sqrt(stiffness * mass))
    }

    func makeAnimation(keyPath: String = "transform.scale") -> CASpringAnimation {
        let animation = CASpringAnimation(keyPath: keyPath)
        animation.mass = mass
        animation.stiffness = stiffness
        animation.damping = damping
        animation.initialVelocity = 0
        animation.duration = animation.settlingDuration
        return animation
    }

    static let islandExpand = SpringSpec(stiffness: 340, damping: 28)
    static let islandCollapse = SpringSpec(stiffness: 420, damping: 36)
    static let quotaBar = SpringSpec(stiffness: 310, damping: 35.21)
    static let sidebar = SpringSpec(stiffness: 480, damping: 43.8)
    static let drawer = SpringSpec(stiffness: 420, damping: 41.0)
}

/// `R10E` (`D-54`) motion timings, deadbands, asymmetric island fades and validation shake.
enum MotionMetrics {
    static let hoverInMs = 90.0
    static let hoverOutMs = 140.0
    static let pressScale: CGFloat = 0.992
    static let hoverInAnimation = Animation.timingCurve(0.22, 1, 0.36, 1, duration: 0.09)
    static let hoverOutAnimation = Animation.timingCurve(0.22, 1, 0.36, 1, duration: 0.14)
    static let validationShakeMs = 260.0
    static let validationShakeAmplitude = 5.0
    static let validationShakeDecay = 9.5
    static let validationShakeFrequencyHz = 5.5
    static let quotaBarDeadbandFraction = 0.005
    static let phaseTimerInterval: TimeInterval = 1.0 / 64.0
    static let transientTickMs = 15
    static let phaseTickMs = 30

    static let islandExpandSpring = SpringSpec.islandExpand
    static let islandCollapseSpring = SpringSpec.islandCollapse
    static let quotaBarSpring = SpringSpec.quotaBar
    static let sidebarSpring = SpringSpec.sidebar
    static let drawerSpring = SpringSpec.drawer

    /// Asymmetric content fade windows: expand `[0.45, 0.85]`, collapse `[1.0, 0.65]`.
    static let expandContentFadeStart = 0.45
    static let expandContentFadeEnd = 0.85
    static let collapseContentFadeStart = 1.0
    static let collapseContentFadeEnd = 0.65

    static func validationShakeOffset(timeSeconds: Double) -> Double {
        guard timeSeconds >= 0, timeSeconds <= validationShakeMs / 1000.0 else { return 0 }
        return validationShakeAmplitude
            * exp(-validationShakeDecay * timeSeconds)
            * sin(2.0 * Double.pi * validationShakeFrequencyHz * timeSeconds)
    }

    static func expandContentOpacity(progress: CGFloat) -> CGFloat {
        let p = Double(max(0, min(1, progress)))
        if p <= expandContentFadeStart { return 0 }
        if p >= expandContentFadeEnd { return 1 }
        return CGFloat((p - expandContentFadeStart) / (expandContentFadeEnd - expandContentFadeStart))
    }

    static func collapseContentOpacity(progress: CGFloat) -> CGFloat {
        let p = Double(max(0, min(1, progress)))
        // Fade first, then collapse the shell (`[1.0 -> 0.65]` window).
        if p <= collapseContentFadeEnd {
            let t = p / collapseContentFadeEnd
            return CGFloat(1.0 - 0.35 * t)
        }
        let t = (p - collapseContentFadeEnd) / (collapseContentFadeStart - collapseContentFadeEnd)
        return CGFloat(0.65 * (1.0 - t))
    }

    static func islandContentKeyframes(expanding: Bool) -> CAKeyframeAnimation {
        let animation = CAKeyframeAnimation(keyPath: "opacity")
        if expanding {
            animation.keyTimes = [0, 0.45, 0.85, 1].map { NSNumber(value: $0) }
            animation.values = [0.0, 0.0, 1.0, 1.0]
        } else {
            animation.keyTimes = [0, 0.65, 1].map { NSNumber(value: $0) }
            animation.values = [1.0, 0.65, 0.0]
        }
        animation.duration = expanding
            ? SpringSpec.islandExpand.makeAnimation().duration
            : SpringSpec.islandCollapse.makeAnimation().duration
        animation.isRemovedOnCompletion = false
        return animation
    }

    static func shouldAnimateQuotaBar(previous: Double, next: Double) -> Bool {
        abs(next - previous) >= quotaBarDeadbandFraction - 1e-9
    }

    static func reduceMotionEnabled(theme: ResolvedTheme? = nil) -> Bool {
        if theme?.reduceMotion == true { return true }
        let env = ProcessInfo.processInfo.environment
        if env["TPM_REDUCE_MOTION"] == "1" { return true }
        return NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
    }
}

/// Static snapshots for `Reduce Motion` (`R-A u=0.25`, `W-A u=0.22`, `W-C u=0.45`).
enum PhaseIconSpec {
    static let shortcut = "四态灰度可辨"

    static let raPeriodMs = 1200.0
    static let raSnapU = 0.25
    static let waPeriodMs = 1800.0
    static let waSnapU = 0.22
    static let wcPeriodMs = 1500.0
    static let wcSnapU = 0.45

    static let raTrackRadiusScale = 0.40
    static let raTrackAlpha = 0.18
    static let raCometSegmentFractions = [0.45, 0.30, 0.25]
    static let raCometAlphas = [0.30, 0.62, 1.00]
    static let raCometSweepDegrees = 270.0
    static let raKernelRadiusScale = 0.14

    static let waExclamationRadiusScale = 0.36
    static let waSonarMaxRadiusScale = 0.68
    static let waSonarSilentThreshold = 0.65

    static let wcExclamationRadiusScale = 0.32
    static let wcBracketRadiusScale = 0.45
    static let wcCardSize: CGFloat = 8.0
    static let wcOverviewSubrowSize: CGFloat = 8.5

    static let raLight = RGBA(hex: "#007AFF")
    static let raDark = RGBA(hex: "#60A5FA")
    static let waLight = RGBA(hex: "#C2600A")
    static let waDark = RGBA(hex: "#FBBF24")
    static let errorLight = RGBA(hex: "#DC2626")
    static let errorDark = RGBA(hex: "#FF6961")
    static let errorLightAA = RGBA(hex: "#B91C1C")
    static let errorHCLight = RGBA(hex: "#991B1B")
    static let errorHCDark = RGBA(hex: "#FF8A80")
    static let wcLight = RGBA(hex: "#C2600A")

    static let d62RunningSpokeCount = 6
    static let d62RunningMinSpokeAlphaStd = 0.30
    static let d62RunningMinSpokeAlphaHC = 0.78
    static let d62CompactArcThreshold: CGFloat = 10.5
    static let d62TimelineInterval: TimeInterval = 1.0 / 32.0

    /// Exact 4-mode HC icon color table matching `agent_phase_colors.rs`.
    static func d62Color(for phase: AgentPhaseKind, mode: TPMThemeMode) -> RGBA {
        switch (phase, mode) {
        case (.running, .standardLight): return RGBA(hex: "#007AFF")
        case (.running, .standardDark): return RGBA(hex: "#60A5FA")
        case (.running, .hcLight): return RGBA(hex: "#083EA0")
        case (.running, .hcDark): return RGBA(hex: "#78C8FF")
        case (.waiting, .standardLight): return RGBA(hex: "#5E6776")
        case (.waiting, .standardDark): return RGBA(hex: "#A3ACBC")
        case (.waiting, .hcLight): return RGBA(hex: "#353840")
        case (.waiting, .hcDark): return RGBA(hex: "#CBD2DF")
        case (.waitingApproval, .standardLight): return RGBA(hex: "#C2600A")
        case (.waitingApproval, .standardDark): return RGBA(hex: "#FBBF24")
        case (.waitingApproval, .hcLight): return RGBA(hex: "#964600")
        case (.waitingApproval, .hcDark): return RGBA(hex: "#FCD34D")
        case (.completed, .standardLight): return RGBA(hex: "#1E7A34")
        case (.completed, .standardDark): return RGBA(hex: "#34D399")
        case (.completed, .hcLight): return RGBA(hex: "#116329")
        case (.completed, .hcDark): return RGBA(hex: "#4ADE80")
        case (.error, .standardLight): return RGBA(hex: "#DC2626")
        case (.error, .standardDark): return RGBA(hex: "#F87171")
        case (.error, .hcLight): return RGBA(hex: "#B91C1C")
        case (.error, .hcDark): return RGBA(hex: "#FF8A8A")
        case (.idle, .standardLight): return RGBA(hex: "#646975")
        case (.idle, .standardDark): return RGBA(hex: "#8E96A6")
        case (.idle, .hcLight): return RGBA(hex: "#353840")
        case (.idle, .hcDark): return RGBA(hex: "#CBD2DF")
        }
    }

    static func d62CutoutColor(for mode: TPMThemeMode) -> RGBA {
        switch mode {
        case .standardLight, .hcLight: return RGBA(hex: "#FFFFFF")
        case .standardDark: return RGBA(hex: "#14161B")
        case .hcDark: return RGBA(hex: "#0E1015")
        }
    }

    static func d62RunningMinSpokeAlpha(mode: TPMThemeMode) -> Double {
        (mode == .hcLight || mode == .hcDark) ? d62RunningMinSpokeAlphaHC : d62RunningMinSpokeAlphaStd
    }

    /// Neutral slate-gray `"等待中"` capsule style matching `palette_presets_data*.rs` & `island_title.rs`.
    static func waitingCapsuleStyle(for mode: TPMThemeMode, islandSurface: Bool = false) -> PillTokens {
        if islandSurface {
            return PillTokens.solid(foreground: RGBA(hex: "#BAC2D0"), background: RGBA(hex: "#252936"))
        }
        switch mode {
        case .standardLight:
            return PillTokens.solid(foreground: RGBA(hex: "#47505E"), background: RGBA(hex: "#ECEDEF"))
        case .standardDark:
            return PillTokens.solid(foreground: RGBA(hex: "#B8C0CE"), background: RGBA(hex: "#393B42"))
        case .hcLight:
            return PillTokens(foreground: RGBA(hex: "#2B2E36"), backgroundBase: RGBA(hex: "#E7E7E8"), backgroundTint: .clear, hasBorder: true)
        case .hcDark:
            return PillTokens(foreground: RGBA(hex: "#DCE2EE"), backgroundBase: RGBA(hex: "#3D3F46"), backgroundTint: .clear, hasBorder: true)
        }
    }

    /// Theme-adapted non-island error status/icon color (`UI-E1`).
    static func errorColor(for mode: TPMThemeMode) -> RGBA {
        switch mode {
        case .standardLight: return errorLightAA
        case .standardDark: return errorDark
        case .hcLight: return errorHCLight
        case .hcDark: return errorHCDark
        }
    }

    static func wcBracketLineWidth(iconSize: CGFloat) -> CGFloat {
        max(1.0, iconSize * 0.10)
    }

    /// W-C bracket arc radius minus half the stroke width so the stroked outer edge
    /// never exceeds the icon box (`P3-2` zero overflow).
    static func wcBracketRadius(iconSize: CGFloat, u: CGFloat) -> CGFloat {
        let breath = 1.0 + 0.08 * CGFloat(sin(2.0 * Double.pi * Double(u)))
        let lineWidth = wcBracketLineWidth(iconSize: iconSize)
        let nominal = iconSize * CGFloat(wcBracketRadiusScale) * breath
        return max(0, nominal - lineWidth * 0.5)
    }

    static func wcMaxStrokeExtent(iconSize: CGFloat, u: CGFloat) -> CGFloat {
        wcBracketRadius(iconSize: iconSize, u: u)
            + wcBracketLineWidth(iconSize: iconSize) * 0.5
    }

    static func snapU(for kind: PhaseIconKind) -> CGFloat {
        switch kind {
        case .runningArc: return CGFloat(raSnapU)
        case .waitingApprovalSonar: return CGFloat(waSnapU)
        case .waitingCompact: return CGFloat(wcSnapU)
        case .waitingDots, .completedCheck, .errorCross, .idleStatic: return 0
        }
    }

    static func normalizedPhase(_ now: TimeInterval, kind: PhaseIconKind) -> CGFloat {
        let periodMs: Double
        switch kind {
        case .runningArc: periodMs = raPeriodMs
        case .waitingApprovalSonar: periodMs = waPeriodMs
        case .waitingCompact: periodMs = wcPeriodMs
        case .waitingDots, .completedCheck, .errorCross, .idleStatic: return 0
        }
        let ms = max(0, now * 1000.0)
        return CGFloat((ms.truncatingRemainder(dividingBy: periodMs)) / periodMs)
    }
}

/// Event-driven clock: runs only when at least one agent is active AND Reduce Motion is off.
@MainActor
final class PhaseAnimationClock: ObservableObject {
    @Published private(set) var now: TimeInterval = 0
    @Published private(set) var tickCount: Int = 0
    private var timer: Timer?
    private(set) var activeAgentCount: Int = 0
    private(set) var reduceMotion: Bool = false

    var isRunning: Bool { timer != nil }

    static func pulsingAgentCount(in groups: [AgentGroupModel]) -> Int {
        groups.reduce(0) { partial, group in
            let parentPulsing = group.parent?.phase.isPulsing == true ? 1 : 0
            let childPulsing = group.subagents.filter { $0.phase.isPulsing }.count
            return partial + parentPulsing + childPulsing
        }
    }

    func update(activeAgentCount: Int, reduceMotion: Bool) {
        self.activeAgentCount = max(0, activeAgentCount)
        self.reduceMotion = reduceMotion
        if self.activeAgentCount > 0 && !reduceMotion {
            start()
        } else {
            stop()
        }
    }

    private func start() {
        guard timer == nil else { return }
        let scheduled = Timer(timeInterval: MotionMetrics.phaseTimerInterval, repeats: true) {
            [weak self] _ in
            Task { @MainActor [weak self] in
                self?.advance()
            }
        }
        RunLoop.main.add(scheduled, forMode: .common)
        timer = scheduled
    }

    func stop() {
        timer?.invalidate()
        timer = nil
    }

    func advance(by delta: TimeInterval = MotionMetrics.phaseTimerInterval) {
        guard !reduceMotion, activeAgentCount > 0 else { return }
        now += delta
        tickCount += 1
    }

    func phaseU(for kind: PhaseIconKind) -> CGFloat {
        if reduceMotion || activeAgentCount == 0 {
            return PhaseIconSpec.snapU(for: kind)
        }
        return PhaseIconSpec.normalizedPhase(now, kind: kind)
    }

    deinit {
        timer?.invalidate()
    }
}
/// Observes macOS accessibility display option changes (`P3-6`).
/// Posting `NSWorkspace.accessibilityDisplayOptionsDidChangeNotification` refreshes
/// `reduceMotion` immediately so active timers can stop or resume without re-appearance.
@MainActor
final class ReduceMotionMonitor: ObservableObject {
    @Published private(set) var reduceMotion: Bool
    private let provider: () -> Bool
    private var observer: NSObjectProtocol?

    init(provider: @escaping () -> Bool = { MotionMetrics.reduceMotionEnabled() }) {
        self.provider = provider
        self.reduceMotion = provider()
        observer = NotificationCenter.default.addObserver(
            forName: NSWorkspace.accessibilityDisplayOptionsDidChangeNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor [weak self] in
                self?.refresh()
            }
        }
    }

    func refresh() {
        reduceMotion = provider()
    }

    deinit {
        if let observer = observer {
            NotificationCenter.default.removeObserver(observer)
        }
    }
}

/// Static hover preview: always `0 FPS` (`R10E`).
struct HoverPreviewView: View {
    static let animationFPS = 0
    static let staleHintTooltipOnly = true

    let snapshot: DashboardSnapshot
    @TPMTheme private var theme

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("数据状态")
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(theme.tokens.text.color)
            Text(snapshot.updatedLineLabel)
                .font(.system(size: 11, weight: .medium).monospacedDigit())
                .foregroundStyle(theme.tokens.sub.color)
            if snapshot.isStale {
                Text(snapshot.staleDetail)
                    .font(.system(size: 11))
                    .foregroundStyle(theme.tokens.sub.color)
            }
        }
        .padding(10)
        .frame(width: 240, alignment: .leading)
        .background(theme.tokens.card.color)
    }
}

/// Interactive card hover/press feedback honoring asymmetric timing and Reduce Motion.
private struct BentoCardInteractionModifier: ViewModifier {
    let hoverFill: Color
    let cornerRadius: CGFloat
    let isPressed: Bool
    @State private var isHovered = false
    @Environment(\.accessibilityReduceMotion) private var systemReduceMotion
    @TPMTheme private var theme

    private var reduceMotion: Bool {
        theme.reduceMotion || systemReduceMotion
    }

    func body(content: Content) -> some View {
        content
            .overlay(
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .fill(hoverFill.opacity(isHovered ? 0.35 : 0))
                    .allowsHitTesting(false)
            )
            .scaleEffect(isPressed && !reduceMotion ? MotionMetrics.pressScale : 1.0)
            .animation(
                reduceMotion ? nil : (isHovered ? MotionMetrics.hoverInAnimation : MotionMetrics.hoverOutAnimation),
                value: isHovered
            )
            .animation(
                reduceMotion ? nil : MotionMetrics.hoverInAnimation,
                value: isPressed
            )
            .onHover { hovering in
                isHovered = hovering
            }
            .tpmLinkPointer()
    }
}

extension View {
    /// macOS 15+ link pointer wrapped cleanly for `.macOS(.v14)` deployment target.
    @ViewBuilder
    func tpmLinkPointer() -> some View {
        if #available(macOS 15.0, *) {
            self.pointerStyle(.link)
        } else {
            self
        }
    }

    /// Suppresses implicit interpolation when palette or theme switches.
    func tpmNoAnimationOnPaletteChange<T: Hashable>(_ value: T) -> some View {
        self.transaction { $0.animation = nil }
            .id(value)
    }

    func bentoCardInteraction(
        hoverFill: Color,
        cornerRadius: CGFloat = 12,
        isPressed: Bool = false
    ) -> some View {
        self.modifier(
            BentoCardInteractionModifier(
                hoverFill: hoverFill,
                cornerRadius: cornerRadius,
                isPressed: isPressed
            )
        )
    }
}
