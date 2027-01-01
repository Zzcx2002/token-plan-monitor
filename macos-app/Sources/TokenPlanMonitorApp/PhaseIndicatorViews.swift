import SwiftUI

enum PhaseIconKind: String, CaseIterable {
    case runningArc = "R-A"
    case waitingApprovalSonar = "W-A"
    case waitingCompact = "W-C"
    case waitingDots = "W-B"
    case completedCheck = "Completed"
    case errorCross = "ErrorCross"
    case idleStatic = "Idle"
}

enum PhaseIconPalette {
    static func color(
        for kind: PhaseIconKind,
        isDark: Bool,
        mode: TPMThemeMode? = nil,
        errorOverride: RGBA? = nil
    ) -> RGBA {
        let resolvedMode = mode ?? (isDark ? .standardDark : .standardLight)
        switch kind {
        case .runningArc:
            return PhaseIconSpec.d62Color(for: .running, mode: resolvedMode)
        case .waitingApprovalSonar, .waitingCompact:
            return PhaseIconSpec.d62Color(for: .waitingApproval, mode: resolvedMode)
        case .waitingDots:
            return PhaseIconSpec.d62Color(for: .waiting, mode: resolvedMode)
        case .completedCheck:
            return PhaseIconSpec.d62Color(for: .completed, mode: resolvedMode)
        case .errorCross:
            if let errorOverride { return errorOverride }
            return PhaseIconSpec.d62Color(for: .error, mode: resolvedMode)
        case .idleStatic:
            return PhaseIconSpec.d62Color(for: .idle, mode: resolvedMode)
        }
    }
}

/// Option B pure vector phase indicator rendered via SwiftUI `Canvas`
/// (zero radial gradients, zero text glyphs).
struct PhaseIndicatorView: View {
    let kind: PhaseIconKind
    let size: CGFloat
    let u: CGFloat
    let isDark: Bool
    var themeMode: TPMThemeMode? = nil
    var staticOnly: Bool = false
    var errorColorOverride: RGBA? = nil

    private var effectiveMode: TPMThemeMode {
        themeMode ?? (isDark ? .standardDark : .standardLight)
    }

    private var color: RGBA {
        PhaseIconPalette.color(
            for: kind,
            isDark: isDark,
            mode: effectiveMode,
            errorOverride: errorColorOverride
        )
    }

    var body: some View {
        Canvas { context, canvasSize in
            let s = min(canvasSize.width, canvasSize.height)
            let center = CGPoint(x: canvasSize.width / 2, y: canvasSize.height / 2)
            let phase = staticOnly ? PhaseIconSpec.snapU(for: kind) : max(0, min(1, u))
            switch kind {
            case .runningArc:
                drawRunningSpokes(context: &context, center: center, s: s, u: phase)
            case .waitingApprovalSonar:
                drawWaitingApproval(context: &context, center: center, s: s, u: phase)
            case .waitingCompact:
                drawWaitingCompact(context: &context, center: center, s: s, u: phase)
            case .waitingDots:
                drawWaitingDots(context: &context, center: center, s: s)
            case .completedCheck:
                drawCompletedCheck(context: &context, center: center, s: s)
            case .errorCross:
                drawErrorCross(context: &context, center: center, s: s)
            case .idleStatic:
                drawWaitingDots(context: &context, center: center, s: s)
            }
        }
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }

    private func roundedTrianglePath(center: CGPoint, k: CGFloat, cut: CGFloat) -> Path {
        let cyOpt = center.y + 0.04 * k
        let v: [CGPoint] = [
            CGPoint(x: center.x, y: cyOpt - 0.44 * k),
            CGPoint(x: center.x + 0.44 * k, y: cyOpt + 0.34 * k),
            CGPoint(x: center.x - 0.44 * k, y: cyOpt + 0.34 * k)
        ]
        func lerp(_ a: CGPoint, _ b: CGPoint, dist: CGFloat) -> CGPoint {
            let dx = b.x - a.x
            let dy = b.y - a.y
            let len = max(1e-4, sqrt(dx * dx + dy * dy))
            let t = min(0.45, max(0, dist / len))
            return CGPoint(x: a.x + dx * t, y: a.y + dy * t)
        }
        var path = Path()
        for i in 0..<3 {
            let prev = v[(i + 2) % 3]
            let curr = v[i]
            let next = v[(i + 1) % 3]
            let pIn = lerp(curr, prev, dist: cut)
            let pOut = lerp(curr, next, dist: cut)
            if i == 0 { path.move(to: pIn) } else { path.addLine(to: pIn) }
            path.addQuadCurve(to: pOut, control: curr)
        }
        path.closeSubpath()
        return path
    }

    private func drawTriangleExclamation(context: inout GraphicsContext, center: CGPoint, k: CGFloat, cutout: Color) {
        let cyOpt = center.y + 0.04 * k
        let lw = max(1.0, 0.115 * k)
        var stem = Path()
        stem.move(to: CGPoint(x: center.x, y: cyOpt - 0.17 * k))
        stem.addLine(to: CGPoint(x: center.x, y: cyOpt + 0.06 * k))
        context.stroke(stem, with: .color(cutout), style: StrokeStyle(lineWidth: lw, lineCap: .round))
        let rDot = max(0.75, 0.068 * k)
        let dot = CGRect(x: center.x - rDot, y: cyOpt + 0.21 * k - rDot, width: rDot * 2, height: rDot * 2)
        context.fill(Path(ellipseIn: dot), with: .color(cutout))
    }

    /// Option B `Running`: 6-spoke rounded chrysanthemum (`HC` min-spoke alpha `0.78`).
    private func drawRunningSpokes(context: inout GraphicsContext, center: CGPoint, s: CGFloat, u: CGFloat) {
        let rIn = 0.18 * s
        let lw = max(1.2, 0.135 * s)
        let rOut = max(rIn + 0.5, 0.47 * s - 0.5 * lw)
        let floorAlpha = PhaseIconSpec.d62RunningMinSpokeAlpha(mode: effectiveMode)
        let useU = Double(staticOnly ? CGFloat(PhaseIconSpec.raSnapU) : u).truncatingRemainder(dividingBy: 1.0)
        let normalizedU = useU < 0 ? useU + 1.0 : useU
        for k in 0..<PhaseIconSpec.d62RunningSpokeCount {
            let rad = (Double(k) * 60.0 - 90.0) * Double.pi / 180.0
            let rawT = (Double(k) / 6.0 - normalizedU).truncatingRemainder(dividingBy: 1.0)
            let t = rawT < 0 ? rawT + 1.0 : rawT
            let alpha = floorAlpha + (1.0 - floorAlpha) * t * t
            var spoke = Path()
            spoke.move(to: CGPoint(x: center.x + CGFloat(cos(rad)) * rIn, y: center.y + CGFloat(sin(rad)) * rIn))
            spoke.addLine(to: CGPoint(x: center.x + CGFloat(cos(rad)) * rOut, y: center.y + CGFloat(sin(rad)) * rOut))
            context.stroke(spoke, with: .color(color.color.opacity(alpha)), style: StrokeStyle(lineWidth: lw, lineCap: .round))
        }
    }

    /// Option B `Waiting` / `Idle`: static horizontal three dots (`0.00%` CPU).
    private func drawWaitingDots(context: inout GraphicsContext, center: CGPoint, s: CGFloat) {
        let dx = 0.33 * s
        let rDot = min(0.125 * s, max(min(0.95, 0.125 * s), 0.115 * s))
        for offsetX in [-dx, 0, dx] {
            let rect = CGRect(x: center.x + offsetX - rDot, y: center.y - rDot, width: rDot * 2, height: rDot * 2)
            context.fill(Path(ellipseIn: rect), with: .color(color.color))
        }
    }

    /// Option B `WaitingApproval`: rounded triangle `!` + one-way sonar (`u < 0.65`).
    private func drawWaitingApproval(context: inout GraphicsContext, center: CGPoint, s: CGFloat, u: CGFloat) {
        let cutout = PhaseIconSpec.d62CutoutColor(for: effectiveMode).color
        let lwSonar = max(1.15, 0.10 * s)
        if staticOnly {
            let kSonar = 1.24 * s
            let sonar = roundedTrianglePath(center: center, k: kSonar, cut: 0.11 * kSonar)
            context.stroke(sonar, with: .color(color.color.opacity(0.34)), lineWidth: lwSonar)
        } else if u < CGFloat(PhaseIconSpec.waSonarSilentThreshold) {
            let q = Double(u) / PhaseIconSpec.waSonarSilentThreshold
            let eased = 1.0 - pow(1.0 - q, 3)
            let kSonar = s * CGFloat(1.0 + 0.36 * eased)
            let alpha = 0.62 * pow(1.0 - q, 2)
            let sonar = roundedTrianglePath(center: center, k: kSonar, cut: 0.11 * kSonar)
            context.stroke(sonar, with: .color(color.color.opacity(alpha)), lineWidth: lwSonar)
        }
        let tri = roundedTrianglePath(center: center, k: s, cut: 0.11 * s)
        context.fill(tri, with: .color(color.color))
        drawTriangleExclamation(context: &context, center: center, k: s, cutout: cutout)
    }

    /// Option B compact `WaitingApproval`: clean triangle at `<= 10.5pt`; top dual arcs at `> 10.5pt`.
    private func drawWaitingCompact(context: inout GraphicsContext, center: CGPoint, s: CGFloat, u: CGFloat) {
        let cutout = PhaseIconSpec.d62CutoutColor(for: effectiveMode).color
        let lw = PhaseIconSpec.wcBracketLineWidth(iconSize: s)
        let _ = PhaseIconSpec.wcBracketRadius(iconSize: s, u: u)
        if s <= PhaseIconSpec.d62CompactArcThreshold {
            let k = 0.96 * s
            let tri = roundedTrianglePath(center: center, k: k, cut: 0.11 * k)
            context.fill(tri, with: .color(color.color))
            drawTriangleExclamation(context: &context, center: center, k: k, cutout: cutout)
            return
        }
        let useU = staticOnly ? CGFloat(PhaseIconSpec.wcSnapU) : u
        let breath = pow(sin(Double.pi * Double(useU)), 2)
        let alpha = staticOnly ? 0.50 : 0.25 + 0.62 * breath
        let rArc = 0.47 * s
        var leftArc = Path()
        leftArc.addArc(center: center, radius: rArc, startAngle: .degrees(-146), endAngle: .degrees(-114), clockwise: false)
        var rightArc = Path()
        rightArc.addArc(center: center, radius: rArc, startAngle: .degrees(-66), endAngle: .degrees(-34), clockwise: false)
        let stroke = StrokeStyle(lineWidth: max(0.95, lw), lineCap: .round)
        context.stroke(leftArc, with: .color(color.color.opacity(alpha)), style: stroke)
        context.stroke(rightArc, with: .color(color.color.opacity(alpha)), style: stroke)
        let k = 0.80 * s
        let shifted = CGPoint(x: center.x, y: center.y + 0.04 * s)
        let tri = roundedTrianglePath(center: shifted, k: k, cut: 0.11 * k)
        context.fill(tri, with: .color(color.color))
        drawTriangleExclamation(context: &context, center: shifted, k: k, cutout: cutout)
    }

    /// Option B `Completed`: solid circle with cutout checkmark (`0.00%` CPU).
    private func drawCompletedCheck(context: inout GraphicsContext, center: CGPoint, s: CGFloat) {
        let cutout = PhaseIconSpec.d62CutoutColor(for: effectiveMode).color
        let r = 0.43 * s
        context.fill(Path(ellipseIn: CGRect(x: center.x - r, y: center.y - r, width: r * 2, height: r * 2)), with: .color(color.color))
        var check = Path()
        check.move(to: CGPoint(x: center.x - 0.20 * s, y: center.y + 0.01 * s))
        check.addLine(to: CGPoint(x: center.x - 0.05 * s, y: center.y + 0.16 * s))
        check.addLine(to: CGPoint(x: center.x + 0.22 * s, y: center.y - 0.14 * s))
        context.stroke(check, with: .color(cutout), style: StrokeStyle(lineWidth: max(1.2, 0.13 * s), lineCap: .round, lineJoin: .round))
    }

    /// Option B `Error`: borderless bold diagonal cross (`arm=0.33*s`).
    private func drawErrorCross(context: inout GraphicsContext, center: CGPoint, s: CGFloat) {
        let arm = 0.33 * s
        let lw = max(1.65, 0.20 * s)
        var cross = Path()
        cross.move(to: CGPoint(x: center.x - arm, y: center.y - arm))
        cross.addLine(to: CGPoint(x: center.x + arm, y: center.y + arm))
        cross.move(to: CGPoint(x: center.x + arm, y: center.y - arm))
        cross.addLine(to: CGPoint(x: center.x - arm, y: center.y + arm))
        context.stroke(cross, with: .color(color.color), style: StrokeStyle(lineWidth: lw, lineCap: .round))
    }
}

/// Mounts `TimelineView(.animation(minimumInterval: 1.0 / 32.0))` ONLY when
/// `phase.isPulsing && !reduceMotion && !forceStatic`. Otherwise renders `0.00%` CPU static vector.
struct PhaseAnimatedIndicatorView: View {
    let phase: AgentPhaseKind
    let size: CGFloat
    let mode: TPMThemeMode
    var compact: Bool = false
    var reduceMotion: Bool = false
    var forceStatic: Bool = false
    var errorColorOverride: RGBA? = nil

    static func pulsingAgentCount(in groups: [AgentGroupModel]) -> Int {
        groups.reduce(0) { partial, group in
            let parentPulsing = group.parent?.phase.isPulsing == true ? 1 : 0
            let childPulsing = group.subagents.filter { $0.phase.isPulsing }.count
            return partial + parentPulsing + childPulsing
        }
    }

    static func shouldMountTimeline(
        phase: AgentPhaseKind,
        reduceMotion: Bool,
        forceStatic: Bool = false
    ) -> Bool {
        phase.isPulsing && !reduceMotion && !forceStatic
    }

    var body: some View {
        let kind = phase.d62IconKind(compact: compact)
        if Self.shouldMountTimeline(phase: phase, reduceMotion: reduceMotion, forceStatic: forceStatic) {
            TimelineView(.animation(minimumInterval: 1.0 / 32.0)) { timeline in
                let now = timeline.date.timeIntervalSinceReferenceDate
                let u = PhaseIconSpec.normalizedPhase(now, kind: kind)
                PhaseIndicatorView(
                    kind: kind,
                    size: size,
                    u: u,
                    isDark: mode.isDark,
                    themeMode: mode,
                    staticOnly: false,
                    errorColorOverride: errorColorOverride
                )
            }
        } else {
            PhaseIndicatorView(
                kind: kind,
                size: size,
                u: PhaseIconSpec.snapU(for: kind),
                isDark: mode.isDark,
                themeMode: mode,
                staticOnly: true,
                errorColorOverride: errorColorOverride
            )
        }
    }
}
