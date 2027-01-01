import AppKit
import SwiftUI

enum SettingsTab: String, CaseIterable, Identifiable {
    case plan
    case metered
    case preferences
    case agentMonitor

    var id: String { rawValue }

    var title: String {
        switch self {
        case .plan: return "套餐"
        case .metered: return "按量"
        case .preferences: return "偏好"
        case .agentMonitor: return "Agent 监控"
        }
    }
}

enum SettingsWindowMetrics {
    static let defaultWidth: CGFloat = 760
    static let defaultHeight: CGFloat = 560
    static let contentColumnMaxWidth: CGFloat = 880
}

/// Settings window that notifies `D-51` draft cleanup whenever it is hidden or closed.
final class SettingsWipeWindow: NSWindow {
    var onHide: (() -> Void)?

    override func orderOut(_ sender: Any?) {
        onHide?()
        super.orderOut(sender)
    }

    override func close() {
        onHide?()
        super.close()
    }
}

@MainActor
final class SettingsTabCoordinator: ObservableObject {
    @Published var selectedTab: SettingsTab

    init(selectedTab: SettingsTab) {
        self.selectedTab = selectedTab
    }
}

@MainActor
private struct LiveSettingsWindowRootView: View {
    @ObservedObject var store: RuntimeStore
    @ObservedObject var tabCoordinator: SettingsTabCoordinator
    let onPaletteChange: (DashboardPaletteKind) -> Void
    let onDensityChange: (DashboardDensityKind) -> Void
    let onBringToHookup: ([String]) -> Void
    let onTabChange: (SettingsTab) -> Void

    var body: some View {
        SettingsWindowView(
            initialTab: tabCoordinator.selectedTab,
            runtime: store.runtime,
            snapshot: store.snapshot,
            tabCoordinator: tabCoordinator,
            onPaletteChange: onPaletteChange,
            onDensityChange: onDensityChange,
            onBringToHookup: onBringToHookup,
            onTabChange: onTabChange
        )
    }
}

/// Independent `⌘,` settings window implemented as a programmatic `NSWindowController`
/// with `.fullSizeContentView` (never a SwiftUI `Settings`/`Window` scene).
/// Non-activating helper preserves zero focus steals; interactive helper honors `TPM_TEST_NO_ACTIVATE`.
@MainActor
final class SettingsWindowController: NSWindowController {
    let tabCoordinator: SettingsTabCoordinator

    static func windowTitle(for tab: SettingsTab) -> String {
        "设置 - \(tab.title)"
    }

    init(
        selectedTab: SettingsTab = .plan,
        store: RuntimeStore,
        onPaletteChange: @escaping (DashboardPaletteKind) -> Void = { _ in },
        onDensityChange: @escaping (DashboardDensityKind) -> Void = { _ in },
        onBringToHookup: @escaping ([String]) -> Void = { _ in }
    ) {
        let coordinator = SettingsTabCoordinator(selectedTab: selectedTab)
        self.tabCoordinator = coordinator
        let window = Self.makeWindow(selectedTab: selectedTab)
        super.init(window: window)
        let root = LiveSettingsWindowRootView(
            store: store,
            tabCoordinator: coordinator,
            onPaletteChange: onPaletteChange,
            onDensityChange: onDensityChange,
            onBringToHookup: onBringToHookup
        ) { [weak self] tab in
            self?.window?.title = Self.windowTitle(for: tab)
        }
        let host = NSHostingView(rootView: root)
        host.frame = CGRect(
            x: 0,
            y: 0,
            width: SettingsWindowMetrics.defaultWidth,
            height: SettingsWindowMetrics.defaultHeight
        )
        window.contentView = host
    }

    init(
        selectedTab: SettingsTab = .plan,
        runtime: FFIBridge.Runtime? = nil,
        snapshot: DashboardSnapshot? = nil,
        onPaletteChange: @escaping (DashboardPaletteKind) -> Void = { _ in },
        onDensityChange: @escaping (DashboardDensityKind) -> Void = { _ in },
        onBringToHookup: @escaping ([String]) -> Void = { _ in }
    ) {
        let coordinator = SettingsTabCoordinator(selectedTab: selectedTab)
        self.tabCoordinator = coordinator
        let window = Self.makeWindow(selectedTab: selectedTab)
        super.init(window: window)
        let root = SettingsWindowView(
            initialTab: selectedTab,
            runtime: runtime,
            snapshot: snapshot,
            tabCoordinator: coordinator,
            onPaletteChange: onPaletteChange,
            onDensityChange: onDensityChange,
            onBringToHookup: onBringToHookup
        ) { [weak self] tab in
            self?.window?.title = Self.windowTitle(for: tab)
        }
        let host = NSHostingView(rootView: root)
        host.frame = CGRect(
            x: 0,
            y: 0,
            width: SettingsWindowMetrics.defaultWidth,
            height: SettingsWindowMetrics.defaultHeight
        )
        window.contentView = host
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) is not supported")
    }

    func selectTab(_ tab: SettingsTab) {
        tabCoordinator.selectedTab = tab
        window?.title = Self.windowTitle(for: tab)
    }

    private static func makeWindow(selectedTab: SettingsTab) -> SettingsWipeWindow {
        let window = SettingsWipeWindow(
            contentRect: NSRect(
                x: 0,
                y: 0,
                width: SettingsWindowMetrics.defaultWidth,
                height: SettingsWindowMetrics.defaultHeight
            ),
            styleMask: [.titled, .closable, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        window.title = windowTitle(for: selectedTab)
        window.titlebarAppearsTransparent = true
        window.isReleasedWhenClosed = false
        window.center()
        window.standardWindowButton(.miniaturizeButton)?.isEnabled = false
        window.standardWindowButton(.zoomButton)?.isEnabled = false
        window.onHide = {
            VaultDraftCenter.shared.lockAndClearAll()
        }
        return window
    }

    /// Non-activating show: `orderFront(nil)` only.
    func showNonActivating() {
        guard let window = window else { return }
        if !window.isVisible {
            window.orderFront(nil)
        }
    }

    func showWindowNonActivating() {
        showNonActivating()
    }

    @discardableResult
    func showInteractive(noActivate: Bool) -> Bool {
        guard let window = window else { return false }
        return AppActivationPolicy.presentInteractive(window, noActivate: noActivate)
    }

    func hideNonActivating() {
        guard let window = window else { return }
        VaultDraftCenter.shared.lockAndClearAll()
        window.orderOut(nil)
    }
}
