import AppKit
import Foundation
import SwiftUI
import Testing
@testable import TokenPlanMonitorApp

@Suite struct R10E_D54Tests {
    @Test func d54SpringsHoverAndValidationShakeConstants() {
        let expand = SpringSpec.islandExpand
        #expect(expand.stiffness == 340)
        #expect(expand.damping == 28)
        let collapse = SpringSpec.islandCollapse
        #expect(collapse.stiffness == 420)
        #expect(collapse.damping == 36)
        let quota = SpringSpec.quotaBar
        #expect(quota.stiffness == 310)
        #expect(abs(quota.damping - 35.21) < 1e-9)
        let sidebar = SpringSpec.sidebar
        #expect(sidebar.stiffness == 480)
        #expect(abs(sidebar.damping - 43.8) < 1e-9)
        let drawer = SpringSpec.drawer
        #expect(drawer.stiffness == 420)
        #expect(abs(drawer.damping - 41.0) < 1e-9)
        #expect(MotionMetrics.islandExpandSpring == expand)
        #expect(MotionMetrics.islandCollapseSpring == collapse)
        #expect(MotionMetrics.quotaBarSpring == quota)
        #expect(MotionMetrics.sidebarSpring == sidebar)
        #expect(MotionMetrics.drawerSpring == drawer)
        #expect(expand.dampingRatio > 0.5)
        #expect(collapse.dampingRatio > 0.8)

        let animation = expand.makeAnimation()
        #expect(animation.stiffness == 340)
        #expect(animation.damping == 28)
        #expect(animation.mass == 1.0)
        #expect(animation.duration > 0)

        #expect(MotionMetrics.hoverInMs == 90.0)
        #expect(MotionMetrics.hoverOutMs == 140.0)
        #expect(MotionMetrics.validationShakeMs == 260.0)
        #expect(MotionMetrics.validationShakeAmplitude == 5.0)
        #expect(MotionMetrics.validationShakeDecay == 9.5)
        #expect(MotionMetrics.validationShakeFrequencyHz == 5.5)
        #expect(MotionMetrics.quotaBarDeadbandFraction == 0.005)
        #expect(MotionMetrics.shouldAnimateQuotaBar(previous: 0.10, next: 0.104) == false)
        #expect(MotionMetrics.shouldAnimateQuotaBar(previous: 0.10, next: 0.105) == true)

        let t = 0.045
        let expected = 5.0 * exp(-9.5 * t) * sin(2.0 * Double.pi * 5.5 * t)
        #expect(abs(MotionMetrics.validationShakeOffset(timeSeconds: t) - expected) < 1e-9)
        #expect(MotionMetrics.validationShakeOffset(timeSeconds: 0) == 0)
        #expect(MotionMetrics.validationShakeOffset(timeSeconds: 0.3) == 0)
    }

    @Test func d54AsymmetricIslandFadeWindows() {
        #expect(MotionMetrics.expandContentFadeStart == 0.45)
        #expect(MotionMetrics.expandContentFadeEnd == 0.85)
        #expect(MotionMetrics.collapseContentFadeStart == 1.0)
        #expect(MotionMetrics.collapseContentFadeEnd == 0.65)
        #expect(MotionMetrics.expandContentOpacity(progress: 0.40) == 0)
        #expect(MotionMetrics.expandContentOpacity(progress: 0.45) == 0)
        #expect(abs(MotionMetrics.expandContentOpacity(progress: 0.65) - 0.5) < 0.001)
        #expect(MotionMetrics.expandContentOpacity(progress: 0.85) == 1)
        #expect(MotionMetrics.expandContentOpacity(progress: 1.0) == 1)
        #expect(MotionMetrics.collapseContentOpacity(progress: 0) == 1)
        #expect(MotionMetrics.collapseContentOpacity(progress: 0.65) < 1)
        #expect(MotionMetrics.collapseContentOpacity(progress: 1.0) == 0)
        let expandAnim = MotionMetrics.islandContentKeyframes(expanding: true)
        #expect(expandAnim.keyPath == "opacity")
        #expect(expandAnim.keyTimes?.count == 4)
        #expect(expandAnim.duration > 0)
        let collapseAnim = MotionMetrics.islandContentKeyframes(expanding: false)
        #expect(collapseAnim.keyTimes?.count == 3)
        #expect(collapseAnim.duration > 0)
    }

    @MainActor
    @Test func d54PhaseIconSpecsAndReduceMotionSnapshots() {
        #expect(PhaseIconSpec.raPeriodMs == 1200.0)
        #expect(PhaseIconSpec.raSnapU == 0.25)
        #expect(PhaseIconSpec.waPeriodMs == 1800.0)
        #expect(PhaseIconSpec.waSnapU == 0.22)
        #expect(PhaseIconSpec.wcPeriodMs == 1500.0)
        #expect(PhaseIconSpec.wcSnapU == 0.45)
        #expect(PhaseIconSpec.raTrackRadiusScale == 0.40)
        #expect(PhaseIconSpec.raTrackAlpha == 0.18)
        #expect(PhaseIconSpec.raCometSegmentFractions == [0.45, 0.30, 0.25])
        #expect(PhaseIconSpec.raCometAlphas == [0.30, 0.62, 1.00])
        #expect(PhaseIconSpec.raCometSweepDegrees == 270.0)
        #expect(PhaseIconSpec.raKernelRadiusScale == 0.14)
        #expect(PhaseIconSpec.waExclamationRadiusScale == 0.36)
        #expect(PhaseIconSpec.waSonarMaxRadiusScale == 0.68)
        #expect(PhaseIconSpec.waSonarSilentThreshold == 0.65)
        #expect(PhaseIconSpec.wcExclamationRadiusScale == 0.32)
        #expect(PhaseIconSpec.wcBracketRadiusScale == 0.45)
        #expect(PhaseIconSpec.wcCardSize == 8.0)
        #expect(PhaseIconSpec.wcOverviewSubrowSize == 8.5)
        #expect(PhaseIconSpec.raLight == RGBA(hex: "#007AFF"))
        #expect(PhaseIconSpec.raDark == RGBA(hex: "#60A5FA"))
        #expect(PhaseIconSpec.waLight == RGBA(hex: "#C2600A"))
        #expect(PhaseIconSpec.waDark == RGBA(hex: "#FBBF24"))
        #expect(PhaseIconSpec.errorLight == RGBA(hex: "#DC2626"))
        #expect(PhaseIconSpec.errorDark == RGBA(hex: "#FF6961"))
        #expect(PhaseIconSpec.snapU(for: .runningArc) == 0.25)
        #expect(PhaseIconSpec.snapU(for: .waitingApprovalSonar) == 0.22)
        #expect(PhaseIconSpec.snapU(for: .waitingCompact) == 0.45)
        #expect(DesktopCardMetrics.phaseIconSize(for: .waitingCompact) == 8.0)
        #expect(MenuBarStatusItemController.animationFPS == 0)
        #expect(HoverPreviewView.animationFPS == 0)
    }

    @MainActor
    @Test func d54ClockStopsAtIdleAndUnderReduceMotion() {
        #expect(!PhaseAnimatedIndicatorView.shouldMountTimeline(phase: .waiting, reduceMotion: false))
        #expect(!PhaseAnimatedIndicatorView.shouldMountTimeline(phase: .completed, reduceMotion: false))
        #expect(!PhaseAnimatedIndicatorView.shouldMountTimeline(phase: .running, reduceMotion: true))
        #expect(!PhaseAnimatedIndicatorView.shouldMountTimeline(phase: .waitingApproval, reduceMotion: true))
        #expect(PhaseIconSpec.snapU(for: .runningArc) == 0.25)
        #expect(PhaseIconSpec.snapU(for: .waitingApprovalSonar) == 0.22)
        #expect(PhaseIconSpec.snapU(for: .waitingCompact) == 0.45)

        #expect(PhaseAnimatedIndicatorView.shouldMountTimeline(phase: .running, reduceMotion: false))
        let before = PhaseIconSpec.normalizedPhase(0.0, kind: .runningArc)
        let after = PhaseIconSpec.normalizedPhase(0.3, kind: .runningArc)
        #expect(before != after)
        #expect(!PhaseAnimatedIndicatorView.shouldMountTimeline(phase: .running, reduceMotion: false, forceStatic: true))
    }

    @MainActor
    @Test func d54FourPhaseIconsAreGrayscaleDistinguishableVectors() throws {
        let kinds: [PhaseIconKind] = [.runningArc, .waitingApprovalSonar, .waitingCompact, .errorCross]
        var masks: [String: String] = [:]
        for kind in kinds {
            let view = ZStack {
                Color.white
                PhaseIndicatorView(
                    kind: kind,
                    size: 24,
                    u: PhaseIconSpec.snapU(for: kind),
                    isDark: true,
                    staticOnly: true
                )
            }
            let renderer = ImageRenderer(content: view.frame(width: 24, height: 24))
            renderer.scale = 2
            renderer.isOpaque = true
            let cgImage = try #require(renderer.cgImage)
            let rep = NSBitmapImageRep(cgImage: cgImage)
            var mask = ""
            for y in 0..<rep.pixelsHigh {
                for x in 0..<rep.pixelsWide {
                    let color = rep.colorAt(x: x, y: y)?.usingColorSpace(.sRGB)
                    let r = Double(color?.redComponent ?? 1)
                    let g = Double(color?.greenComponent ?? 1)
                    let b = Double(color?.blueComponent ?? 1)
                    let gray = 0.2126 * r + 0.7152 * g + 0.0722 * b
                    mask.append(gray < 0.86 ? "1" : "0")
                }
            }
            #expect(mask.contains("1"), "\(kind) must render vector pixels")
            masks[kind.rawValue] = mask
        }
        let unique = Set(masks.values)
        #expect(unique.count == 4, "four phase icons must remain distinct in grayscale")
    }

    @MainActor
    @Test func d54WaitingApprovalSonarIsSilentAfterThreshold() throws {
        func nonBackgroundCount(u: CGFloat) throws -> Int {
            let view = ZStack {
                Color.white
                PhaseIndicatorView(
                    kind: .waitingApprovalSonar,
                    size: 32,
                    u: u,
                    isDark: true
                )
            }
            let renderer = ImageRenderer(content: view.frame(width: 32, height: 32))
            renderer.scale = 2
            renderer.isOpaque = true
            let cgImage = try #require(renderer.cgImage)
            let rep = NSBitmapImageRep(cgImage: cgImage)
            var count = 0
            for y in 0..<rep.pixelsHigh {
                for x in 0..<rep.pixelsWide {
                    if let color = rep.colorAt(x: x, y: y)?.usingColorSpace(.sRGB) {
                        let gray = 0.2126 * color.redComponent
                            + 0.7152 * color.greenComponent
                            + 0.0722 * color.blueComponent
                        if gray < 0.995 { count += 1 }
                    }
                }
            }
            return count
        }
        let withSonar = try nonBackgroundCount(u: 0.22)
        let silent = try nonBackgroundCount(u: 0.8)
        #expect(silent < withSonar, "sonar rings must be silent at u >= 0.65")
    }
}
