import AppKit
import QuartzCore
import SwiftUI

/// macOS 灵动岛 shell shape: concave top Bezier ear curves + convex bottom corners.
struct NotchShape: Shape {
    var topEarWidth: CGFloat = 18
    var topEarDepth: CGFloat = 12
    var bottomRadius: CGFloat = 18

    var animatableData: AnimatablePair<CGFloat, AnimatablePair<CGFloat, CGFloat>> {
        get {
            AnimatablePair(topEarWidth, AnimatablePair(topEarDepth, bottomRadius))
        }
        set {
            topEarWidth = newValue.first
            topEarDepth = newValue.second.first
            bottomRadius = newValue.second.second
        }
    }

    func path(in rect: CGRect) -> Path {
        var path = Path()
        let minX = rect.minX
        let maxX = rect.maxX
        let minY = rect.minY
        let maxY = rect.maxY
        let earW = min(topEarWidth, rect.width / 4)
        let earD = min(topEarDepth, rect.height / 4)
        let r = min(bottomRadius, rect.height / 2)

        path.move(to: CGPoint(x: minX, y: minY + earD))
        path.addCurve(
            to: CGPoint(x: minX + earW, y: minY),
            control1: CGPoint(x: minX + earW * 0.25, y: minY + earD),
            control2: CGPoint(x: minX + earW * 0.75, y: minY)
        )
        path.addLine(to: CGPoint(x: maxX - earW, y: minY))
        path.addCurve(
            to: CGPoint(x: maxX, y: minY + earD),
            control1: CGPoint(x: maxX - earW * 0.75, y: minY),
            control2: CGPoint(x: maxX - earW * 0.25, y: minY + earD)
        )
        path.addLine(to: CGPoint(x: maxX, y: maxY - r))
        path.addQuadCurve(
            to: CGPoint(x: maxX - r, y: maxY),
            control: CGPoint(x: maxX, y: maxY)
        )
        path.addLine(to: CGPoint(x: minX + r, y: maxY))
        path.addQuadCurve(
            to: CGPoint(x: minX, y: maxY - r),
            control: CGPoint(x: minX, y: maxY)
        )
        path.closeSubpath()
        return path
    }
}

/// Borderless, transparent, non-activating panel hosting the macOS 灵动岛.
final class NotchWindow: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

enum IslandPresentationMode: Equatable {
    case notch
    case floatingCapsule
}

@MainActor
final class NotchWindowController: NSWindowController {
    static let collectionBehavior: NSWindow.CollectionBehavior = [
        .stationary,
        .canJoinAllSpaces,
        .fullScreenAuxiliary,
        .ignoresCycle
    ]

    static let floatingCapsuleSize = CGSize(width: 220, height: 34)
    static let expandedSize = CGSize(
        width: IslandGridMetrics.expandedWidth,
        height: IslandGridMetrics.expandedHeight
    )

    let presentationMode: IslandPresentationMode
    private var expanded: Bool = true

    init(snapshot: DashboardSnapshot) {
        let screen = NSScreen.main ?? NSScreen.screens.first
        let mode: IslandPresentationMode = screen.map { Self.presentation(for: $0) } ?? .floatingCapsule
        presentationMode = mode
        let size: CGSize
        let origin: CGPoint
        let frame = screen?.frame ?? CGRect(x: 0, y: 0, width: 1440, height: 900)
        switch mode {
        case .notch:
            size = Self.expandedSize
            origin = Self.contentOrigin(forScreenFrame: frame, size: size)
        case .floatingCapsule:
            size = Self.floatingCapsuleSize
            let screenFrame = screen?.frame ?? frame
            origin = CGPoint(
                x: screenFrame.midX - size.width / 2,
                y: screenFrame.maxY - size.height - 12
            )
        }
        let panel = NotchWindow(
            contentRect: CGRect(origin: origin, size: size),
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.level = .statusBar
        panel.isFloatingPanel = true
        panel.becomesKeyOnlyIfNeeded = true
        panel.hidesOnDeactivate = false
        panel.isMovableByWindowBackground = false
        panel.collectionBehavior = Self.collectionBehavior
        panel.setFrameOrigin(origin)

        let content: AnyView
        switch mode {
        case .notch:
            content = AnyView(
                IslandView(snapshot: snapshot)
                    .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark))
            )
        case .floatingCapsule:
            content = AnyView(
                IslandFloatingCapsuleView(snapshot: snapshot)
                    .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark))
            )
        }
        let host = NSHostingView(rootView: content)
        host.frame = CGRect(origin: .zero, size: size)
        panel.contentView = host
        super.init(window: panel)
        panel.contentView?.wantsLayer = true
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) is not supported")
    }

    /// `hasNotch` detection: safe area top inset > 0 (camera housing / notch).
    static func hasNotch(on screen: NSScreen) -> Bool {
        screen.safeAreaInsets.top > 0
    }

    static func presentation(for screen: NSScreen) -> IslandPresentationMode {
        hasNotch(on: screen) ? .notch : .floatingCapsule
    }

    /// Position using the full screen frame.
    static func contentOrigin(for screen: NSScreen, size: CGSize) -> CGPoint {
        contentOrigin(forScreenFrame: screen.frame, size: size)
    }

    static func contentOrigin(forScreenFrame frame: CGRect, size: CGSize) -> CGPoint {
        CGPoint(x: frame.midX - size.width / 2, y: frame.maxY - size.height)
    }

    /// Asymmetric Core Animation spring + content fade (`D-54`).
    func applyIslandTransition(expanding: Bool) {
        self.expanded = expanding
        guard let layer = window?.contentView?.layer else { return }
        let spec = expanding ? SpringSpec.islandExpand : SpringSpec.islandCollapse
        let spring = spec.makeAnimation(keyPath: "transform.scale")
        spring.fromValue = expanding ? 0.92 : 1.0
        spring.toValue = expanding ? 1.0 : 0.94
        let fade = MotionMetrics.islandContentKeyframes(expanding: expanding)
        layer.add(spring, forKey: "island.spring")
        layer.add(fade, forKey: "island.contentFade")
    }

    var isExpanded: Bool { expanded }

    func showNonActivating() {
        guard let window = window else { return }
        if !window.isVisible {
            window.orderFront(nil)
        }
    }
}
