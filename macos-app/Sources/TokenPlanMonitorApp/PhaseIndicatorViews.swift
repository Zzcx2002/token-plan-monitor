import SwiftUI

enum PhaseIconKind: String, CaseIterable {
    case runningArc = "R-A"
    case waitingApprovalSonar = "W-A"
    case waitingCompact = "W-C"
    case errorCross = "ErrorCross"
    case idleStatic = "Idle"
}

enum PhaseIconPalette {
    static func color(
        for kind: PhaseIconKind,
        isDark: Bool,
        errorOverride: RGBA? = nil
    ) -> RGBA {
        switch kind {
        case .runningArc:
            return isDark ? PhaseIconSpec.raDark : PhaseIconSpec.raLight
        case .waitingApprovalSonar:
            return isDark ? PhaseIconSpec.waDark : PhaseIconSpec.waLight
        case .waitingCompact:
            return isDark ? PhaseIconSpec.waDark : PhaseIconSpec.wcLight
        case .errorCross:
            if let errorOverride = errorOverride { return errorOverride }
            return isDark ? PhaseIconSpec.errorDark : PhaseIconSpec.errorLight
        case .idleStatic:
            return isDark ? RGBA(hex: "#8891A4") : RGBA(hex: "#5A6272")
        }
    }
}

/// Pure vector phase icon rendered with SwiftUI `Canvas` (no radial gradients, no text glyphs).
struct PhaseIndicatorView: View {
    let kind: PhaseIconKind
    let size: CGFloat
    let u: CGFloat
    let isDark: Bool
    var staticOnly: Bool = false
    var errorColorOverride: RGBA? = nil

    private var color: RGBA {
        PhaseIconPalette.color(
            for: kind,
            isDark: isDark,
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
                drawRunningArc(context: &context, center: center, s: s, u: phase)
            case .waitingApprovalSonar:
                drawWaitingApproval(context: &context, center: center, s: s, u: phase)
            case .waitingCompact:
                drawWaitingCompact(context: &context, center: center, s: s, u: phase)
            case .errorCross:
                drawErrorCross(context: &context, center: center, s: s)
            case .idleStatic:
                drawIdle(context: &context, center: center, s: s)
            }
        }
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }

    private func drawRunningArc(
        context: inout GraphicsContext,
        center: CGPoint,
        s: CGFloat,
        u: CGFloat
    ) {
        let fg = color
        let trackRadius = s * CGFloat(PhaseIconSpec.raTrackRadiusScale)
        let track = Path(ellipseIn: CGRect(
            x: center.x - trackRadius,
            y: center.y - trackRadius,
            width: trackRadius * 2,
            height: trackRadius * 2
        ))
        context.stroke(
            track,
            with: .color(fg.color.opacity(PhaseIconSpec.raTrackAlpha)),
            lineWidth: max(1.0, s * 0.09)
        )

        let sweep = PhaseIconSpec.raCometSweepDegrees
        let baseAngle = Double(u) * 360.0 - 90.0
        let fractions = PhaseIconSpec.raCometSegmentFractions
        let alphas = PhaseIconSpec.raCometAlphas
        var cursor = baseAngle - sweep
        let cometRadius = s * CGFloat(PhaseIconSpec.raTrackRadiusScale)
        for (index, fraction) in fractions.enumerated() {
            let span = sweep * fraction
            let start = cursor
            let end = cursor + span
            var arc = Path()
            arc.addArc(
                center: center,
                radius: cometRadius,
                startAngle: .degrees(start),
                endAngle: .degrees(end),
                clockwise: false
            )
            context.stroke(
                arc,
                with: .color(fg.color.opacity(alphas[index])),
                style: StrokeStyle(
                    lineWidth: max(1.2, s * 0.13),
                    lineCap: .round
                )
            )
            cursor = end
        }
        let kernelRadius = s * CGFloat(PhaseIconSpec.raKernelRadiusScale)
        let kernel = Path(ellipseIn: CGRect(
            x: center.x - kernelRadius,
            y: center.y - kernelRadius,
            width: kernelRadius * 2,
            height: kernelRadius * 2
        ))
        context.fill(kernel, with: .color(fg.color))
    }

    private func drawExclamation(
        context: inout GraphicsContext,
        center: CGPoint,
        s: CGFloat,
        radiusScale: CGFloat
    ) {
        let r0 = s * radiusScale
        let width = max(1.2, s * 0.11)
        let bar = Path(roundedRect: CGRect(
            x: center.x - width / 2,
            y: center.y - r0 * 0.62,
            width: width,
            height: r0 * 0.82
        ), cornerRadius: width / 2)
        context.fill(bar, with: .color(color.color))
        let dotRadius = max(0.8, s * 0.075)
        let dot = Path(ellipseIn: CGRect(
            x: center.x - dotRadius,
            y: center.y + r0 * 0.30,
            width: dotRadius * 2,
            height: dotRadius * 2
        ))
        context.fill(dot, with: .color(color.color))
    }

    private func drawWaitingApproval(
        context: inout GraphicsContext,
        center: CGPoint,
        s: CGFloat,
        u: CGFloat
    ) {
        let r0 = s * CGFloat(PhaseIconSpec.waExclamationRadiusScale)
        let rMax = s * CGFloat(PhaseIconSpec.waSonarMaxRadiusScale)
        drawExclamation(
            context: &context,
            center: center,
            s: s,
            radiusScale: CGFloat(PhaseIconSpec.waExclamationRadiusScale)
        )
        guard u < CGFloat(PhaseIconSpec.waSonarSilentThreshold) else { return }
        let cycle = Double(u) / PhaseIconSpec.waSonarSilentThreshold
        for beat in 0..<2 {
            let local = cycle * 2.0 - Double(beat)
            guard local > 0, local < 1 else { continue }
            let radius = r0 + (rMax - r0) * CGFloat(local)
            let ring = Path(ellipseIn: CGRect(
                x: center.x - radius,
                y: center.y - radius,
                width: radius * 2,
                height: radius * 2
            ))
            context.stroke(
                ring,
                with: .color(color.color.opacity(0.78 * (1.0 - local))),
                lineWidth: max(1.0, s * 0.09)
            )
        }
    }

    private func drawWaitingCompact(
        context: inout GraphicsContext,
        center: CGPoint,
        s: CGFloat,
        u: CGFloat
    ) {
        drawExclamation(
            context: &context,
            center: center,
            s: s,
            radiusScale: CGFloat(PhaseIconSpec.wcExclamationRadiusScale)
        )
        let lineWidth = PhaseIconSpec.wcBracketLineWidth(iconSize: s)
        let bracketRadius = PhaseIconSpec.wcBracketRadius(iconSize: s, u: u)
        let alpha = 0.55 + 0.35 * CGFloat(cos(2.0 * Double.pi * Double(u)))
        let span: CGFloat = 42
        var left = Path()
        left.addArc(
            center: center,
            radius: bracketRadius,
            startAngle: .degrees(180 - span),
            endAngle: .degrees(180 + span),
            clockwise: false
        )
        var right = Path()
        right.addArc(
            center: center,
            radius: bracketRadius,
            startAngle: .degrees(-span),
            endAngle: .degrees(span),
            clockwise: false
        )
        let style = StrokeStyle(lineWidth: lineWidth, lineCap: .round)
        context.stroke(left, with: .color(color.color.opacity(alpha)), style: style)
        context.stroke(right, with: .color(color.color.opacity(alpha)), style: style)
    }

    private func drawErrorCross(context: inout GraphicsContext, center: CGPoint, s: CGFloat) {
        let radius = s * 0.36
        let ring = Path(ellipseIn: CGRect(
            x: center.x - radius,
            y: center.y - radius,
            width: radius * 2,
            height: radius * 2
        ))
        context.stroke(
            ring,
            with: .color(color.color),
            lineWidth: max(1.2, s * 0.11)
        )
        let arm = s * 0.18
        var cross = Path()
        cross.move(to: CGPoint(x: center.x - arm, y: center.y - arm))
        cross.addLine(to: CGPoint(x: center.x + arm, y: center.y + arm))
        cross.move(to: CGPoint(x: center.x + arm, y: center.y - arm))
        cross.addLine(to: CGPoint(x: center.x - arm, y: center.y + arm))
        context.stroke(
            cross,
            with: .color(color.color),
            style: StrokeStyle(lineWidth: max(1.2, s * 0.12), lineCap: .square)
        )
    }

    private func drawIdle(context: inout GraphicsContext, center: CGPoint, s: CGFloat) {
        let radius = s * 0.30
        let ring = Path(ellipseIn: CGRect(
            x: center.x - radius,
            y: center.y - radius,
            width: radius * 2,
            height: radius * 2
        ))
        context.stroke(
            ring,
            with: .color(color.color.opacity(0.75)),
            lineWidth: max(1.0, s * 0.10)
        )
    }
}
