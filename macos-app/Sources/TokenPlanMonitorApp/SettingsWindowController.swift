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
            showInlineTabBar: false,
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
            self?.syncToolbarAndTitle(for: tab)
        }
        let host = NSHostingView(rootView: root)
        host.frame = CGRect(
            x: 0,
            y: 0,
            width: SettingsWindowMetrics.defaultWidth,
            height: SettingsWindowMetrics.defaultHeight
        )
        window.contentView = host
        attachPreferenceToolbar(to: window, selectedTab: selectedTab)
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
            showInlineTabBar: false,
            onPaletteChange: onPaletteChange,
            onDensityChange: onDensityChange,
            onBringToHookup: onBringToHookup
        ) { [weak self] tab in
            self?.syncToolbarAndTitle(for: tab)
        }
        let host = NSHostingView(rootView: root)
        host.frame = CGRect(
            x: 0,
            y: 0,
            width: SettingsWindowMetrics.defaultWidth,
            height: SettingsWindowMetrics.defaultHeight
        )
        window.contentView = host
        attachPreferenceToolbar(to: window, selectedTab: selectedTab)
    }

    private var toolbarDelegate: SettingsPreferenceToolbarDelegate?

    required init?(coder: NSCoder) {
        fatalError("init(coder:) is not supported")
    }

    func selectTab(_ tab: SettingsTab) {
        tabCoordinator.selectedTab = tab
        syncToolbarAndTitle(for: tab)
    }

    private func syncToolbarAndTitle(for tab: SettingsTab) {
        window?.title = Self.windowTitle(for: tab)
        window?.toolbar?.selectedItemIdentifier = NSToolbarItem.Identifier(tab.rawValue)
    }

    private func attachPreferenceToolbar(to window: NSWindow, selectedTab: SettingsTab) {
        let delegate = SettingsPreferenceToolbarDelegate { [weak self] tab in
            self?.selectTab(tab)
        }
        self.toolbarDelegate = delegate
        let toolbar = NSToolbar(identifier: "TokenPlanMonitorSettingsToolbar")
        toolbar.delegate = delegate
        toolbar.displayMode = .iconAndLabel
        toolbar.allowsUserCustomization = false
        toolbar.selectedItemIdentifier = NSToolbarItem.Identifier(selectedTab.rawValue)
        window.toolbar = toolbar
        window.toolbarStyle = .preference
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

private final class SettingsPreferenceToolbarDelegate: NSObject, NSToolbarDelegate {
    let onSelect: (SettingsTab) -> Void

    init(onSelect: @escaping (SettingsTab) -> Void) {
        self.onSelect = onSelect
    }

    private func itemId(for tab: SettingsTab) -> NSToolbarItem.Identifier {
        NSToolbarItem.Identifier(tab.rawValue)
    }

    private func symbolName(for tab: SettingsTab) -> String {
        switch tab {
        case .plan: return "creditcard"
        case .metered: return "chart.line.uptrend.xyaxis"
        case .preferences: return "gearshape"
        case .agentMonitor: return "cpu"
        }
    }

    func toolbarAllowedItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] {
        SettingsTab.allCases.map(itemId(for:))
    }

    func toolbarDefaultItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] {
        SettingsTab.allCases.map(itemId(for:))
    }

    func toolbarSelectableItemIdentifiers(_ toolbar: NSToolbar) -> [NSToolbarItem.Identifier] {
        SettingsTab.allCases.map(itemId(for:))
    }

    func toolbar(
        _ toolbar: NSToolbar,
        itemForItemIdentifier itemIdentifier: NSToolbarItem.Identifier,
        willBeInsertedIntoToolbar flag: Bool
    ) -> NSToolbarItem? {
        guard let tab = SettingsTab.allCases.first(where: { $0.rawValue == itemIdentifier.rawValue }) else {
            return nil
        }
        let item = NSToolbarItem(itemIdentifier: itemIdentifier)
        item.label = tab.title
        item.paletteLabel = tab.title
        item.image = NSImage(systemSymbolName: symbolName(for: tab), accessibilityDescription: tab.title)
        item.target = self
        item.action = #selector(didSelectItem(_:))
        return item
    }

    @objc private func didSelectItem(_ sender: NSToolbarItem) {
        guard let tab = SettingsTab.allCases.first(where: { $0.rawValue == sender.itemIdentifier.rawValue }) else {
            return
        }
        onSelect(tab)
    }
}
