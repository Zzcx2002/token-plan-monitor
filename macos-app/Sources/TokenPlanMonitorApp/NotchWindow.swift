import AppKit
import SwiftUI

enum IslandGridMetrics {
    static let expandedWidth: CGFloat = 392
    static let expandedHeight: CGFloat = 242
    static let collapsedHeight: CGFloat = 34
    static let outerPadding: CGFloat = 12
    static let statusPillWidth: CGFloat = 52
    static let elapsedWidth: CGFloat = 42
    static let botBadgeWidth: CGFloat = 34
    static let actionMinWidth: CGFloat = 96
    static let columnCount: Int = 5
}

/// macOS 灵动岛 shell shape: concave top Bezier ear curves + convex bottom corners.
struct NotchShape: Shape {
    var topEarWidth: CGFloat = 18
    var topEarDepth: CGFloat = 12
    var bottomRadius: CGFloat = 18

    func path(in rect: CGRect) -> Path {
        var path = Path()
        let minX = rect.minX
        let maxX = rect.maxX
        let minY = rect.minY
        let maxY = rect.maxY
        let earW = min(topEarWidth, rect.width / 4)
        let earD = min(topEarDepth, rect.height / 4)
        let r = min(bottomRadius, rect.height / 2)

        // Start on the left side just below the concave top-left ear.
        path.move(to: CGPoint(x: minX, y: minY + earD))
        // Concave top-left ear curving up to the top edge.
        path.addCurve(
            to: CGPoint(x: minX + earW, y: minY),
            control1: CGPoint(x: minX + earW * 0.25, y: minY + earD),
            control2: CGPoint(x: minX + earW * 0.75, y: minY)
        )
        path.addLine(to: CGPoint(x: maxX - earW, y: minY))
        // Concave top-right ear mirror.
        path.addCurve(
            to: CGPoint(x: maxX, y: minY + earD),
            control1: CGPoint(x: maxX - earW * 0.75, y: minY),
            control2: CGPoint(x: maxX - earW * 0.25, y: minY + earD)
        )
        path.addLine(to: CGPoint(x: maxX, y: maxY - r))
        // Convex bottom-right corner.
        path.addQuadCurve(
            to: CGPoint(x: maxX - r, y: maxY),
            control: CGPoint(x: maxX, y: maxY)
        )
        path.addLine(to: CGPoint(x: minX + r, y: maxY))
        // Convex bottom-left corner.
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

@MainActor
final class NotchWindowController: NSWindowController {
    static let collectionBehavior: NSWindow.CollectionBehavior = [
        .stationary,
        .canJoinAllSpaces,
        .fullScreenAuxiliary,
        .ignoresCycle
    ]

    init(snapshot: MockSnapshot) {
        let screenFrame = NSScreen.main?.frame ?? CGRect(x: 0, y: 0, width: 1440, height: 900)
        let size = CGSize(
            width: IslandGridMetrics.expandedWidth,
            height: IslandGridMetrics.expandedHeight
        )
        let origin = CGPoint(
            x: screenFrame.midX - size.width / 2,
            y: screenFrame.maxY - size.height
        )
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

        let host = NSHostingView(
            rootView: IslandView(snapshot: snapshot)
                .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark))
        )
        host.frame = CGRect(origin: .zero, size: size)
        panel.contentView = host
        super.init(window: panel)
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) is not supported")
    }

    /// `hasNotch` fallback: safe area top inset > 0 (notch / camera housing).
    static func hasNotch(on screen: NSScreen) -> Bool {
        screen.safeAreaInsets.top > 0
    }

    /// Position using the full screen frame.
    static func contentOrigin(for screen: NSScreen, size: CGSize) -> CGPoint {
        let frame = screen.frame
        return CGPoint(x: frame.midX - size.width / 2, y: frame.maxY - size.height)
    }

    func showNonActivating() {
        guard let window = window else { return }
        window.orderFront(nil)
    }
}
