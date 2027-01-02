import AppKit
import Combine

enum MenuBarStatusState: Equatable {
    case ok
    case warning
    case error
    case active
    case muted

    var labelZh: String {
        switch self {
        case .ok: return "正常"
        case .warning: return "待审批"
        case .error: return "异常"
        case .active: return "运行中"
        case .muted: return "离线"
        }
    }
}

enum MenuBarStatusMetrics {
    static let iconPointSize: CGFloat = 18
    static let iconPixelSize: Int = 36
    static let dotPointSize: CGFloat = 5
    static let animationFPS: Int = 0
}

enum MenuBarStatusColor {
    // Dark (#1C1C1E) accessible status palette.
    static let ok = NSColor(srgbRed: 0x30 / 255.0, green: 0xD1 / 255.0, blue: 0x58 / 255.0, alpha: 1)
    static let warning = NSColor(srgbRed: 0xFF / 255.0, green: 0x9F / 255.0, blue: 0x0A / 255.0, alpha: 1)
    static let error = NSColor(srgbRed: 0xFF / 255.0, green: 0x69 / 255.0, blue: 0x61 / 255.0, alpha: 1)
    static let active = NSColor(srgbRed: 0x60 / 255.0, green: 0xA5 / 255.0, blue: 0xFA / 255.0, alpha: 1)
    static let muted = NSColor(srgbRed: 0x9A / 255.0, green: 0xA3 / 255.0, blue: 0xB5 / 255.0, alpha: 1)

    // Light (#F5F5F7) accessible status palette.
    static let lightOk = NSColor(srgbRed: 0x16 / 255.0, green: 0x80 / 255.0, blue: 0x3C / 255.0, alpha: 1)
    static let lightWarning = NSColor(srgbRed: 0xB4 / 255.0, green: 0x53 / 255.0, blue: 0x09 / 255.0, alpha: 1)
    static let lightError = NSColor(srgbRed: 0xC8 / 255.0, green: 0x1E / 255.0, blue: 0x1E / 255.0, alpha: 1)
    static let lightActive = NSColor(srgbRed: 0x00 / 255.0, green: 0x60 / 255.0, blue: 0xD1 / 255.0, alpha: 1)
    static let lightMuted = NSColor(srgbRed: 0x5E / 255.0, green: 0x66 / 255.0, blue: 0x75 / 255.0, alpha: 1)

    static func color(for state: MenuBarStatusState, isDark: Bool) -> NSColor {
        if isDark {
            switch state {
            case .ok: return ok
            case .warning: return warning
            case .error: return error
            case .active: return active
            case .muted: return muted
            }
        }
        switch state {
        case .ok: return lightOk
        case .warning: return lightWarning
        case .error: return lightError
        case .active: return lightActive
        case .muted: return lightMuted
        }
    }

    static func strokeColor(isDark: Bool) -> NSColor {
        isDark
            ? NSColor(srgbRed: 0x1C / 255.0, green: 0x1C / 255.0, blue: 0x1E / 255.0, alpha: 1)
            : NSColor(srgbRed: 0xF5 / 255.0, green: 0xF5 / 255.0, blue: 0xF7 / 255.0, alpha: 1)
    }

    static func badgePath(for state: MenuBarStatusState, in rect: CGRect) -> CGPath {
        let path = CGMutablePath()
        switch state {
        case .warning:
            // Filled triangle cue for warning/waiting-approval (non-color-only).
            path.move(to: CGPoint(x: rect.midX, y: rect.maxY))
            path.addLine(to: CGPoint(x: rect.maxX, y: rect.minY))
            path.addLine(to: CGPoint(x: rect.minX, y: rect.minY))
            path.closeSubpath()
        case .error:
            // Filled diamond cue for error (non-color-only).
            path.move(to: CGPoint(x: rect.midX, y: rect.maxY))
            path.addLine(to: CGPoint(x: rect.maxX, y: rect.midY))
            path.addLine(to: CGPoint(x: rect.midX, y: rect.minY))
            path.addLine(to: CGPoint(x: rect.minX, y: rect.midY))
            path.closeSubpath()
        case .ok, .active, .muted:
            path.addEllipse(in: rect)
        }
        return path
    }
}

@MainActor
final class MenuBarStatusItemController: NSObject {
    static let animationFPS: Int = 0
    private var statusItem: NSStatusItem?
    private weak var statusBadgeLayer: CAShapeLayer?
    private weak var desktopCardItem: NSMenuItem?
    private var cancellables: Set<AnyCancellable> = []

    private let onOpenMainWindow: () -> Void
    private let onToggleDesktopCard: () -> Void
    private let onOpenSettings: () -> Void
    private let onQuit: () -> Void

    init(
        store: RuntimeStore,
        noTray: Bool,
        onOpenMainWindow: @escaping () -> Void,
        onToggleDesktopCard: @escaping () -> Void,
        onOpenSettings: @escaping () -> Void,
        onQuit: @escaping () -> Void
    ) {
        self.onOpenMainWindow = onOpenMainWindow
        self.onToggleDesktopCard = onToggleDesktopCard
        self.onOpenSettings = onOpenSettings
        self.onQuit = onQuit
        super.init()
        guard !noTray else { return }
        installStatusItem(snapshot: store.snapshot)
        store.$snapshot
            .sink { [weak self] next in
                self?.applySnapshot(next)
            }
            .store(in: &cancellables)
    }

    init(snapshot: DashboardSnapshot, noTray: Bool) {
        self.onOpenMainWindow = {}
        self.onToggleDesktopCard = {}
        self.onOpenSettings = {}
        self.onQuit = { NSApp.terminate(nil) }
        super.init()
        guard !noTray else { return }
        installStatusItem(snapshot: snapshot)
    }

    func buildMenu() -> NSMenu {
        let menu = NSMenu(title: "Token Plan Monitor")

        let openItem = NSMenuItem(
            title: "打开主窗口",
            action: #selector(handleOpenMainWindow),
            keyEquivalent: ""
        )
        openItem.target = self
        menu.addItem(openItem)

        let cardItem = NSMenuItem(
            title: "切换桌面悬浮卡",
            action: #selector(handleToggleDesktopCard),
            keyEquivalent: ""
        )
        cardItem.target = self
        desktopCardItem = cardItem
        menu.addItem(cardItem)

        let settingsItem = NSMenuItem(
            title: "设置…",
            action: #selector(handleOpenSettings),
            keyEquivalent: ","
        )
        settingsItem.keyEquivalentModifierMask = [.command]
        settingsItem.target = self
        menu.addItem(settingsItem)

        menu.addItem(.separator())

        let quitItem = NSMenuItem(
            title: "退出",
            action: #selector(handleQuit),
            keyEquivalent: "q"
        )
        quitItem.keyEquivalentModifierMask = [.command]
        quitItem.target = self
        menu.addItem(quitItem)

        return menu
    }

    private func installStatusItem(snapshot: DashboardSnapshot) {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        if let button = item.button {
            let icon = AppIconAssets.menuBarTemplateIcon18()
            icon.size = NSSize(
                width: MenuBarStatusMetrics.iconPointSize,
                height: MenuBarStatusMetrics.iconPointSize
            )
            button.image = icon
            button.imagePosition = .imageOnly
            button.wantsLayer = true
            let badge = CAShapeLayer()
            badge.lineJoin = .round
            button.layer?.addSublayer(badge)
            statusBadgeLayer = badge
        }
        item.menu = buildMenu()
        statusItem = item
        applySnapshot(snapshot)
    }

    func applySnapshot(_ snapshot: DashboardSnapshot) {
        let state = Self.statusState(for: snapshot)
        let summary = Self.statusSummary(for: snapshot)
        let isDark = statusItem?.button?.effectiveAppearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
        if let badge = statusBadgeLayer {
            let isAlert = state == .warning || state == .error
            let rect = isAlert
                ? CGRect(x: 11.0, y: 1.0, width: 6.0, height: 6.0)
                : CGRect(x: 12.2, y: 1.5, width: 4.5, height: 4.5)
            badge.path = MenuBarStatusColor.badgePath(for: state, in: rect)
            badge.fillColor = MenuBarStatusColor.color(for: state, isDark: isDark).cgColor
            badge.strokeColor = MenuBarStatusColor.strokeColor(isDark: isDark).cgColor
            badge.lineWidth = isAlert ? 0.75 : 0.5
        }
        if let button = statusItem?.button {
            button.toolTip = summary
            button.setAccessibilityLabel("Token Plan Monitor")
            button.setAccessibilityValue(summary)
        }
        desktopCardItem?.state = snapshot.widgetVisible ? .on : .off
    }

    private static func allAgents(in snapshot: DashboardSnapshot) -> [AgentModel] {
        snapshot.effectiveAgentGroups.flatMap { group -> [AgentModel] in
            var out: [AgentModel] = []
            if let parent = group.parent { out.append(parent) }
            out.append(contentsOf: group.subagents)
            return out
        }
    }

    static func statusState(for snapshot: DashboardSnapshot) -> MenuBarStatusState {
        let agents = allAgents(in: snapshot)
        let hasError = (snapshot.vaultErrorZh?.isEmpty == false)
            || snapshot.accounts.contains {
                ($0.lastError?.isEmpty == false) || ($0.vaultErrorZh?.isEmpty == false)
            }
        if hasError { return .error }
        if agents.contains(where: { $0.phase == .waitingApproval }) { return .warning }
        if agents.contains(where: { $0.phase == .running }) { return .active }
        if snapshot.offline || snapshot.isStale { return .muted }
        return .ok
    }

    static func statusSummary(for snapshot: DashboardSnapshot) -> String {
        let agents = allAgents(in: snapshot)
        let errCount = snapshot.accounts.filter {
            ($0.lastError?.isEmpty == false) || ($0.vaultErrorZh?.isEmpty == false)
        }.count + ((snapshot.vaultErrorZh?.isEmpty == false) ? 1 : 0)
        let warnCount = agents.filter { $0.phase == .waitingApproval }.count
        let activeCount = agents.filter { $0.phase == .running }.count
        let state = statusState(for: snapshot)
        var parts = ["Token Plan Monitor · \(state.labelZh)"]
        if errCount > 0 { parts.append("异常 \(errCount)") }
        if warnCount > 0 { parts.append("待审批 \(warnCount)") }
        if activeCount > 0 { parts.append("运行中 \(activeCount)") }
        if snapshot.offline || snapshot.isStale { parts.append(snapshot.cachePillLabel) }
        return parts.joined(separator: " · ")
    }

    static func dotColor(for snapshot: DashboardSnapshot, isDark: Bool = true) -> NSColor {
        MenuBarStatusColor.color(for: statusState(for: snapshot), isDark: isDark)
    }

    @objc private func handleOpenMainWindow() { onOpenMainWindow() }
    @objc private func handleToggleDesktopCard() { onToggleDesktopCard() }
    @objc private func handleOpenSettings() { onOpenSettings() }
    @objc private func handleQuit() { onQuit() }

    func remove() {
        cancellables.removeAll()
        if let statusItem = statusItem {
            NSStatusBar.system.removeStatusItem(statusItem)
        }
        statusItem = nil
    }
}

enum MenuBarStatusPreview {
    /// Non-activating preview renderer: E-Glass menu bar glyph + dual-surface status cue.
    static func render(
        pixelSize: Int = MenuBarStatusMetrics.iconPixelSize,
        state: MenuBarStatusState = .ok,
        isDark: Bool = true
    ) -> NSImage {
        let rep = NSBitmapImageRep(
            bitmapDataPlanes: nil,
            pixelsWide: pixelSize,
            pixelsHigh: pixelSize,
            bitsPerSample: 8,
            samplesPerPixel: 4,
            hasAlpha: true,
            isPlanar: false,
            colorSpaceName: .deviceRGB,
            bytesPerRow: 0,
            bitsPerPixel: 0
        )
        guard let rep,
              let ctx = NSGraphicsContext(bitmapImageRep: rep)?.cgContext
        else {
            return NSImage(size: NSSize(width: 18, height: 18))
        }
        let bg = isDark
            ? NSColor(srgbRed: 0x1C / 255.0, green: 0x1C / 255.0, blue: 0x1E / 255.0, alpha: 1)
            : NSColor(srgbRed: 0xF5 / 255.0, green: 0xF5 / 255.0, blue: 0xF7 / 255.0, alpha: 1)
        ctx.setFillColor(bg.cgColor)
        ctx.fill(CGRect(x: 0, y: 0, width: pixelSize, height: pixelSize))
        let scale = CGFloat(pixelSize) / 18.0
        ctx.scaleBy(x: scale, y: scale)

        let glyph = AppIconAssets.menuBarTemplateIcon18()
        if let cgGlyph = glyph.cgImage(forProposedRect: nil, context: nil, hints: nil) {
            let tint = isDark
                ? NSColor(srgbRed: 0.95, green: 0.96, blue: 0.97, alpha: 1).cgColor
                : NSColor(srgbRed: 0.12, green: 0.14, blue: 0.18, alpha: 1).cgColor
            ctx.saveGState()
            ctx.clip(to: CGRect(x: 0, y: 0, width: 18, height: 18), mask: cgGlyph)
            ctx.setFillColor(tint)
            ctx.fill(CGRect(x: 0, y: 0, width: 18, height: 18))
            ctx.restoreGState()
        }
        let isAlert = state == .warning || state == .error
        let rect = isAlert
            ? CGRect(x: 11.0, y: 1.0, width: 6.0, height: 6.0)
            : CGRect(x: 12.2, y: 1.5, width: 4.5, height: 4.5)
        let badge = MenuBarStatusColor.badgePath(for: state, in: rect)
        ctx.addPath(badge)
        ctx.setFillColor(MenuBarStatusColor.color(for: state, isDark: isDark).cgColor)
        ctx.fillPath()
        ctx.addPath(badge)
        ctx.setStrokeColor(MenuBarStatusColor.strokeColor(isDark: isDark).cgColor)
        ctx.setLineWidth(isAlert ? 0.75 : 0.5)
        ctx.strokePath()

        let image = NSImage(size: NSSize(width: 18, height: 18))
        image.addRepresentation(rep)
        return image
    }
}
