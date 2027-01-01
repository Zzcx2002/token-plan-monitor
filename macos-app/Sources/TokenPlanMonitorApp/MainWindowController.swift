import AppKit
import SwiftUI

@MainActor
private struct LiveMainWindowRootView: View {
    @ObservedObject var store: RuntimeStore
    @ObservedObject var navState: AppNavigationState
    let onOpenSettingsTab: (SettingsTab) -> Void

    var body: some View {
        MainWindowView(
            snapshot: store.snapshot,
            abiVersion: store.abiVersion,
            previewMode: false,
            runtime: store.runtime,
            navState: navState,
            onOpenSettings: { onOpenSettingsTab(.plan) },
            onOpenSettingsTab: onOpenSettingsTab
        )
    }
}

@MainActor
final class MainWindowController: NSWindowController {
    let navState: AppNavigationState
    private var resizeObserver: NSObjectProtocol?

    init(
        store: RuntimeStore,
        navState: AppNavigationState? = nil,
        onOpenSettings: @escaping () -> Void = {},
        onOpenSettingsTab: ((SettingsTab) -> Void)? = nil
    ) {
        let resolvedNav = navState ?? AppNavigationState(
            selectedPalette: store.snapshot.appearancePalette,
            selectedDensity: store.snapshot.appearanceDensity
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
            styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        window.title = "Token Plan Monitor"
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.isReleasedWhenClosed = false
        window.minSize = NSSize(
            width: MainWindowMetrics.minWidth,
            height: MainWindowMetrics.minHeight
        )
        window.center()
        let openTab: (SettingsTab) -> Void = onOpenSettingsTab ?? { _ in onOpenSettings() }
        let host = NSHostingView(
            rootView: LiveMainWindowRootView(
                store: store,
                navState: resolvedNav,
                onOpenSettingsTab: openTab
            )
        )
        host.frame = contentRect
        window.contentView = host
        super.init(window: window)
        resolvedNav.windowWidth = window.frame.width
        resizeObserver = NotificationCenter.default.addObserver(
            forName: NSWindow.didResizeNotification,
            object: window,
            queue: .main
        ) { [weak window, weak resolvedNav] _ in
            guard let width = window?.frame.width, let resolvedNav else { return }
            DispatchQueue.main.async {
                if abs(resolvedNav.windowWidth - width) >= 1.0 {
                    resolvedNav.windowWidth = width
                }
            }
        }
    }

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
            styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        window.title = "Token Plan Monitor"
        window.titleVisibility = .hidden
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
        resolvedNav.windowWidth = window.frame.width
        resizeObserver = NotificationCenter.default.addObserver(
            forName: NSWindow.didResizeNotification,
            object: window,
            queue: .main
        ) { [weak window, weak resolvedNav] _ in
            guard let width = window?.frame.width else { return }
            Task { @MainActor in
                resolvedNav?.windowWidth = width
            }
        }
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) is not supported")
    }

    deinit {
        if let resizeObserver {
            NotificationCenter.default.removeObserver(resizeObserver)
        }
    }

    /// Non-activating show: `orderFront(nil)` only.
    func showNonActivating() {
        guard let window = window else { return }
        if !window.isVisible {
            window.orderFront(nil)
        }
    }

    @discardableResult
    func showInteractive(noActivate: Bool) -> Bool {
        guard let window = window else { return false }
        return AppActivationPolicy.presentInteractive(window, noActivate: noActivate)
    }
}
