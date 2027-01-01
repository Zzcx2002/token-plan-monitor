import AppKit
import Combine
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
/// Overrides `constrainFrameRect` so macOS never pushes the panel down below the menu bar.
final class NotchWindow: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }

    override func constrainFrameRect(_ frameRect: NSRect, to screen: NSScreen?) -> NSRect {
        frameRect
    }
}

final class NotchTrackingHostingView<Content: View>: NSHostingView<Content> {
    var onMouseEntered: (() -> Void)?
    var onMouseExited: (() -> Void)?
    private var trackingArea: NSTrackingArea?

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let trackingArea {
            removeTrackingArea(trackingArea)
        }
        let area = NSTrackingArea(
            rect: bounds,
            options: [.mouseEnteredAndExited, .activeAlways, .inVisibleRect],
            owner: self,
            userInfo: nil
        )
        addTrackingArea(area)
        trackingArea = area
    }

    override func mouseEntered(with event: NSEvent) {
        onMouseEntered?()
    }

    override func mouseExited(with event: NSEvent) {
        onMouseExited?()
    }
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

    static let windowLevel = NSWindow.Level(rawValue: NSWindow.Level.statusBar.rawValue + 3)
    static let floatingCapsuleSize = IslandCompactMetrics.nonNotchedCapsuleSize
    static let expandedSize = CGSize(
        width: IslandExpandedMetrics.width,
        height: IslandExpandedMetrics.totalHeight(for: .empty, hasNotch: true, notchHeight: 32)
    )

    let presentationMode: IslandPresentationMode
    let stateMachine: IslandStateMachine
    private var cancellables: Set<AnyCancellable> = []
    private var lastVisualState: IslandVisualState
    private weak var screenOverride: NSScreen?
    private var localClickMonitor: Any?
    private var globalClickMonitor: Any?
    private var pendingShrinkWorkItem: DispatchWorkItem?

    var notchMetrics: ScreenNotchMetrics { stateMachine.notchMetrics }
    var visualState: IslandVisualState { stateMachine.visualState }
    var isExpanded: Bool { stateMachine.visualState == .expanded }
    var panelLevelRaw: Int { window?.level.rawValue ?? 0 }

    var visibleShellSize: CGSize {
        let notch = stateMachine.notchMetrics
        let snap = stateMachine.snapshot
        if notch.hasNotch {
            switch stateMachine.visualState {
            case .dormant:
                return CGSize(width: notch.notchWidth, height: notch.notchHeight)
            case .compact:
                let pres = IslandCompactMetrics.resolve(snapshot: snap)
                return IslandCompactMetrics.compactSize(notch: notch, wingWidth: pres.wingWidth)
            case .expanded:
                return CGSize(
                    width: IslandExpandedMetrics.width,
                    height: IslandExpandedMetrics.totalHeight(
                        for: snap,
                        hasNotch: true,
                        notchHeight: notch.notchHeight
                    )
                )
            }
        }
        switch stateMachine.visualState {
        case .dormant, .compact:
            return Self.floatingCapsuleSize
        case .expanded:
            return CGSize(
                width: IslandExpandedMetrics.width,
                height: IslandExpandedMetrics.totalHeight(
                    for: snap,
                    hasNotch: false,
                    notchHeight: 0
                )
            )
        }
    }

    init(
        store: RuntimeStore,
        screen: NSScreen? = nil,
        onOpenMainWindow: @escaping () -> Void = {}
    ) {
        self.screenOverride = screen
        let resolvedScreen = screen ?? NSScreen.main ?? NSScreen.screens.first
        let metrics = ScreenNotchMetrics.detect(for: resolvedScreen)
        presentationMode = metrics.hasNotch ? .notch : .floatingCapsule
        let machine = IslandStateMachine(snapshot: store.snapshot, notchMetrics: metrics)
        stateMachine = machine
        lastVisualState = machine.visualState

        let initialFrame = Self.panelFrame(
            state: machine.visualState,
            snapshot: store.snapshot,
            notch: metrics
        )
        let panel = NotchWindow(
            contentRect: initialFrame,
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        // Critical ordering: set isFloatingPanel BEFORE level so macOS does not overwrite level 28.
        panel.isFloatingPanel = true
        panel.level = Self.windowLevel
        panel.becomesKeyOnlyIfNeeded = true
        panel.hidesOnDeactivate = false
        panel.isMovableByWindowBackground = false
        panel.collectionBehavior = Self.collectionBehavior

        let root = LiveNotchIslandRootView(
            store: store,
            stateMachine: machine,
            onOpenMainWindow: onOpenMainWindow
        )
        let host = NotchTrackingHostingView(rootView: root)
        host.frame = CGRect(origin: .zero, size: initialFrame.size)
        host.onMouseEntered = { [weak machine] in
            Task { @MainActor in machine?.handleMouseEntered() }
        }
        host.onMouseExited = { [weak machine] in
            Task { @MainActor in machine?.handleMouseExited() }
        }
        panel.contentView = host
        super.init(window: panel)
        panel.contentView?.wantsLayer = true
        panel.setFrame(initialFrame, display: false, animate: false)
        bindObservers(store: store)
    }

    convenience init(snapshot: DashboardSnapshot, screen: NSScreen? = nil) {
        let tempDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("tpm-notch-preview-\(UUID().uuidString)", isDirectory: true)
        let store = RuntimeStore(dataDir: tempDir.path, autoStart: false)
        store.applyParsedSnapshot(snapshot, revision: max(1, snapshot.revision + 1), allowEqualRevision: true)
        self.init(store: store, screen: screen, onOpenMainWindow: {})
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) is not supported")
    }

    deinit {
        pendingShrinkWorkItem?.cancel()
        if let m = localClickMonitor { NSEvent.removeMonitor(m) }
        if let m = globalClickMonitor { NSEvent.removeMonitor(m) }
    }

    private func setOutsideClickMonitors(active: Bool) {
        if !active {
            if let m = localClickMonitor { NSEvent.removeMonitor(m); localClickMonitor = nil }
            if let m = globalClickMonitor { NSEvent.removeMonitor(m); globalClickMonitor = nil }
            return
        }
        guard localClickMonitor == nil && globalClickMonitor == nil else { return }
        localClickMonitor = NSEvent.addLocalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown]) { [weak self] event in
            guard let self, let panel = self.window else { return event }
            let screenPoint = event.window.map { $0.convertPoint(toScreen: event.locationInWindow) } ?? NSEvent.mouseLocation
            if !panel.frame.contains(screenPoint) {
                self.stateMachine.collapseImmediately()
            }
            return event
        }
        globalClickMonitor = NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown]) { [weak self] _ in
            Task { @MainActor [weak self] in
                guard let self, let panel = self.window else { return }
                if !panel.frame.contains(NSEvent.mouseLocation) {
                    self.stateMachine.collapseImmediately()
                }
            }
        }
    }

    private func bindObservers(store: RuntimeStore) {
        store.$snapshot
            .sink { [weak self] next in
                guard let self else { return }
                self.stateMachine.updateSnapshot(next)
                if self.pendingShrinkWorkItem == nil {
                    self.syncPanelGeometryAndVisibility(snapshot: next)
                }
            }
            .store(in: &cancellables)

        stateMachine.$isPinnedExpanded
            .sink { [weak self] pinned in
                self?.setOutsideClickMonitors(active: pinned)
            }
            .store(in: &cancellables)

        stateMachine.$visualState
            .sink { [weak self] nextState in
                guard let self else { return }
                let prev = self.lastVisualState
                self.lastVisualState = nextState
                self.pendingShrinkWorkItem?.cancel()
                self.pendingShrinkWorkItem = nil
                if prev == .expanded && nextState != .expanded {
                    if MotionMetrics.reduceMotionEnabled() {
                        self.applyIslandTransition(expanding: false)
                        self.syncPanelGeometryAndVisibility(snapshot: self.stateMachine.snapshot)
                    } else {
                        self.applyIslandTransition(expanding: false)
                        let item = DispatchWorkItem { [weak self] in
                            guard let self else { return }
                            self.pendingShrinkWorkItem = nil
                            guard self.stateMachine.visualState != .expanded else { return }
                            self.syncPanelGeometryAndVisibility(snapshot: self.stateMachine.snapshot)
                        }
                        self.pendingShrinkWorkItem = item
                        DispatchQueue.main.asyncAfter(deadline: .now() + 0.18, execute: item)
                    }
                } else {
                    self.syncPanelGeometryAndVisibility(snapshot: self.stateMachine.snapshot)
                    if prev != nextState && nextState == .expanded {
                        self.applyIslandTransition(expanding: true)
                    }
                }
            }
            .store(in: &cancellables)

        NotificationCenter.default.publisher(for: NSApplication.didChangeScreenParametersNotification)
            .sink { [weak self] _ in
                guard let self else { return }
                let screen = self.screenOverride ?? NSScreen.main ?? NSScreen.screens.first
                self.stateMachine.updateNotchMetrics(ScreenNotchMetrics.detect(for: screen))
                self.syncPanelGeometryAndVisibility(snapshot: self.stateMachine.snapshot)
            }
            .store(in: &cancellables)
    }

    private func syncPanelGeometryAndVisibility(snapshot: DashboardSnapshot) {
        guard let panel = window else { return }
        let notch = stateMachine.notchMetrics
        let showIsland = snapshot.agentsConfig?.showFloatingIsland ?? true
        let showIdle = snapshot.agentsConfig?.islandShowIdle ?? true
        let hasTasks = IslandCompactMetrics.resolve(snapshot: snapshot).hasActiveOrWaiting
        let shouldHide = !showIsland || (!notch.hasNotch && !hasTasks && !showIdle)
        if shouldHide {
            if panel.isVisible { panel.orderOut(nil) }
            return
        }
        let targetFrame = Self.panelFrame(
            state: stateMachine.visualState,
            snapshot: snapshot,
            notch: notch
        )
        panel.hasShadow = (stateMachine.visualState == .expanded)
        panel.setFrame(targetFrame, display: true, animate: false)
        panel.contentView?.frame = CGRect(origin: .zero, size: targetFrame.size)
        if stateMachine.visualState == .expanded {
            panel.invalidateShadow()
        }
        if !panel.isVisible {
            panel.orderFront(nil)
        }
    }

    static func hasNotch(on screen: NSScreen) -> Bool {
        screen.safeAreaInsets.top > 0
    }

    static func presentation(for screen: NSScreen) -> IslandPresentationMode {
        hasNotch(on: screen) ? .notch : .floatingCapsule
    }

    static func contentOrigin(for screen: NSScreen, size: CGSize) -> CGPoint {
        contentOrigin(forScreenFrame: screen.frame, size: size)
    }

    static func contentOrigin(forScreenFrame frame: CGRect, size: CGSize) -> CGPoint {
        CGPoint(x: frame.midX - size.width / 2, y: frame.maxY - size.height)
    }

    static func panelFrame(
        state: IslandVisualState,
        snapshot: DashboardSnapshot,
        notch: ScreenNotchMetrics
    ) -> CGRect {
        let frame = notch.screenFrame
        let size: CGSize
        let topMargin: CGFloat
        if notch.hasNotch {
            topMargin = 0
            switch state {
            case .dormant:
                size = CGSize(
                    width: notch.notchWidth,
                    height: notch.notchHeight + IslandCompactMetrics.dormantHitSlopBottom
                )
            case .compact:
                let pres = IslandCompactMetrics.resolve(snapshot: snapshot)
                size = IslandCompactMetrics.compactSize(notch: notch, wingWidth: pres.wingWidth)
            case .expanded:
                size = CGSize(
                    width: IslandExpandedMetrics.width,
                    height: IslandExpandedMetrics.totalHeight(
                        for: snapshot,
                        hasNotch: true,
                        notchHeight: notch.notchHeight
                    )
                )
            }
        } else {
            topMargin = IslandCompactMetrics.nonNotchedTopMargin
            switch state {
            case .dormant, .compact:
                size = floatingCapsuleSize
            case .expanded:
                size = CGSize(
                    width: IslandExpandedMetrics.width,
                    height: IslandExpandedMetrics.totalHeight(
                        for: snapshot,
                        hasNotch: false,
                        notchHeight: 0
                    )
                )
            }
        }
        return CGRect(
            x: frame.midX - size.width / 2,
            y: frame.maxY - size.height - topMargin,
            width: size.width,
            height: size.height
        )
    }

    /// Asymmetric Core Animation spring + content fade (`D-54`), instant under Reduce Motion.
    func applyIslandTransition(expanding: Bool) {
        guard let layer = window?.contentView?.layer else { return }
        if MotionMetrics.reduceMotionEnabled() {
            layer.removeAnimation(forKey: "island.spring")
            layer.removeAnimation(forKey: "island.contentFade")
            return
        }
        layer.anchorPoint = CGPoint(x: 0.5, y: 1.0)
        layer.position = CGPoint(
            x: layer.bounds.midX,
            y: layer.bounds.maxY
        )
        let spec = expanding ? SpringSpec.islandExpand : SpringSpec.islandCollapse
        let spring = spec.makeAnimation(keyPath: "transform.scale")
        spring.fromValue = expanding ? 0.92 : 1.0
        spring.toValue = expanding ? 1.0 : 0.94
        let fade = MotionMetrics.islandContentKeyframes(expanding: expanding)
        layer.add(spring, forKey: "island.spring")
        layer.add(fade, forKey: "island.contentFade")
    }

    func showNonActivating() {
        syncPanelGeometryAndVisibility(snapshot: stateMachine.snapshot)
    }
}
