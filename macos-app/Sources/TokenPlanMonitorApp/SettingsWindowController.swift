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

/// Independent `⌘,` settings window implemented as a programmatic `NSWindowController`
/// with `.fullSizeContentView` (not a SwiftUI `Window` scene).
@MainActor
final class SettingsWindowController: NSWindowController {
    static func windowTitle(for tab: SettingsTab) -> String {
        "设置 - \(tab.title)"
    }

    convenience init(selectedTab: SettingsTab = .plan) {
        let window = NSWindow(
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
        self.init(window: window)

        let root = SettingsWindowView(initialTab: selectedTab) { [weak self] tab in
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

    func showNonActivating() {
        guard let window = window else { return }
        if !window.isVisible {
            window.orderFront(nil)
        }
    }
}
