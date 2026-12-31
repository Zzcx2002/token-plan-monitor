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

/// Independent `⌘,` settings window implemented as a programmatic `NSWindowController`
/// with `.fullSizeContentView` (never a SwiftUI `Settings`/`Window` scene).
/// Never activates the app or steals key focus; uses `orderFront(nil)` non-activating show.
@MainActor
final class SettingsWindowController: NSWindowController {
    static func windowTitle(for tab: SettingsTab) -> String {
        "设置 - \(tab.title)"
    }

    convenience init(
        selectedTab: SettingsTab = .plan,
        runtime: FFIBridge.Runtime? = nil,
        snapshot: DashboardSnapshot? = nil,
        onPaletteChange: @escaping (DashboardPaletteKind) -> Void = { _ in },
        onDensityChange: @escaping (DashboardDensityKind) -> Void = { _ in },
        onBringToHookup: @escaping ([String]) -> Void = { _ in }
    ) {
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
        window.title = Self.windowTitle(for: selectedTab)
        window.titlebarAppearsTransparent = true
        window.isReleasedWhenClosed = false
        window.center()
        window.standardWindowButton(.miniaturizeButton)?.isEnabled = false
        window.standardWindowButton(.zoomButton)?.isEnabled = false
        window.onHide = {
            VaultDraftCenter.shared.lockAndClearAll()
        }
        self.init(window: window)

        let root = SettingsWindowView(
            initialTab: selectedTab,
            runtime: runtime,
            snapshot: snapshot,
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

    func hideNonActivating() {
        guard let window = window else { return }
        VaultDraftCenter.shared.lockAndClearAll()
        window.orderOut(nil)
    }
}
