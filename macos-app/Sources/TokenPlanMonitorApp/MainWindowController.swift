import AppKit
import SwiftUI

@MainActor
final class MainWindowController: NSWindowController {
    let navState: AppNavigationState

    init(
        snapshot: DashboardSnapshot,
        abiVersion: UInt32,
        runtime: FFIBridge.Runtime? = nil,
        navState: AppNavigationState? = nil,
        onOpenSettings: @escaping () -> Void
    ) {
        let resolvedNav = navState ?? AppNavigationState(
            selectedPalette: snapshot.appearancePalette,
            selectedDensity: snapshot.appearanceDensity
        )
        self.navState = resolvedNav
        let contentRect = NSRect(
            x: 0,
            y: 0,
            width: MainWindowMetrics.defaultWidth,
            height: MainWindowMetrics.defaultHeight
        )
        let window = NSWindow(
            contentRect: contentRect,
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = "Token Plan Monitor"
        window.titlebarAppearsTransparent = true
        window.isReleasedWhenClosed = false
        window.minSize = NSSize(
            width: MainWindowMetrics.minWidth,
            height: MainWindowMetrics.minHeight
        )
        window.center()
        let host = NSHostingView(
            rootView: MainWindowView(
                snapshot: snapshot,
                abiVersion: abiVersion,
                previewMode: false,
                runtime: runtime,
                navState: resolvedNav,
                onOpenSettings: onOpenSettings
            )
        )
        host.frame = contentRect
        window.contentView = host
        super.init(window: window)
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) is not supported")
    }

    /// Non-activating show: `orderFront(nil)` only.
    func showNonActivating() {
        guard let window = window else { return }
        if !window.isVisible {
            window.orderFront(nil)
        }
    }
}
