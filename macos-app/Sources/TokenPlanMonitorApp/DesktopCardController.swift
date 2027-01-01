import AppKit
import Combine
import SwiftUI

@MainActor
private final class DesktopCardUIState: ObservableObject {
    @Published var activeLayout: DesktopCardLayoutKind
    @Published var isRefreshing: Bool = false

    init(initialLayout: DesktopCardLayoutKind) {
        self.activeLayout = initialLayout
    }
}

@MainActor
private struct LiveDesktopCardRootView: View {
    @ObservedObject var store: RuntimeStore
    @ObservedObject var uiState: DesktopCardUIState
    let onSelectLayout: (DesktopCardLayoutKind) -> Void
    let onRefresh: () -> Void
    let onOpenMainWindow: () -> Void
    let onOpenSettings: () -> Void
    let onHideCard: () -> Void

    var body: some View {
        GeometryReader { geo in
            DesktopCardView(
                snapshot: store.snapshot,
                layoutOverride: uiState.activeLayout,
                cardSize: geo.size,
                isRefreshing: uiState.isRefreshing,
                onSelectLayout: onSelectLayout,
                onRefresh: onRefresh,
                onOpenMainWindow: onOpenMainWindow,
                onOpenSettings: onOpenSettings,
                onHideCard: onHideCard
            )
        }
    }
}

@MainActor
final class DesktopCardController: NSWindowController {
    private var cancellables: Set<AnyCancellable> = []
    private var moveObserver: NSObjectProtocol?
    private var resizeObserver: NSObjectProtocol?
    private var persistWorkItem: DispatchWorkItem?
    private weak var storeRef: RuntimeStore?
    private let uiState: DesktopCardUIState

    var isCardVisible: Bool { window?.isVisible == true }

    static func restoredOrigin(size: CGSize, savedOrigin: CGPoint? = nil) -> CGPoint {
        let fallback = CGPoint(x: 120, y: 120)
        let candidate: CGPoint? = savedOrigin ?? {
            guard let raw = UserDefaults.standard.array(forKey: DesktopCardMetrics.originDefaultsKey) as? [Double],
                  raw.count == 2
            else { return nil }
            return CGPoint(x: raw[0], y: raw[1])
        }()
        guard let saved = candidate else { return fallback }
        let rect = CGRect(origin: saved, size: size)
        if NSScreen.screens.contains(where: { $0.visibleFrame.intersects(rect) }) {
            return saved
        }
        return fallback
    }

    private func schedulePersistGeometry() {
        persistWorkItem?.cancel()
        let item = DispatchWorkItem { [weak self] in
            Task { @MainActor [weak self] in
                self?.persistCurrentConfig()
            }
        }
        persistWorkItem = item
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.2, execute: item)
    }

    private func persistCurrentConfig() {
        guard let window = window else { return }
        let origin = window.frame.origin
        let size = window.frame.size
        UserDefaults.standard.set([Double(origin.x), Double(origin.y)], forKey: DesktopCardMetrics.originDefaultsKey)
        guard let store = storeRef else { return }
        _ = store.runtime?.saveWidgetConfig(
            visible: window.isVisible,
            layout: uiState.activeLayout,
            origin: origin,
            size: size,
            currentRawData: store.snapshot.widgetRawData
        )
    }

    private func enforceMinSize(for snapshot: DashboardSnapshot) {
        guard let window = window else { return }
        let hasAgents = snapshot.effectiveAgentGroups.contains {
            $0.parent != nil || !$0.subagents.isEmpty
        }
        let minS = DesktopCardMetrics.minSize(
            for: uiState.activeLayout,
            accountCount: snapshot.accounts.count,
            meteredCount: snapshot.metered?.accountDetails.count ?? 0,
            hasAgents: hasAgents
        )
        window.minSize = minS
        var frame = window.frame
        let nextW = max(frame.width, minS.width)
        let nextH = max(frame.height, minS.height)
        if nextW != frame.width || nextH != frame.height {
            frame.origin.y += (frame.height - nextH)
            frame.size = CGSize(width: nextW, height: nextH)
            window.setFrame(frame, display: true)
        }
    }

    init(
        store: RuntimeStore,
        onOpenMainWindow: @escaping () -> Void = {},
        onOpenSettings: @escaping () -> Void = {},
        onHideCard: @escaping () -> Void = {}
    ) {
        self.storeRef = store
        let cfg = store.snapshot.widgetConfig
        let initialLayout = cfg.layout
        self.uiState = DesktopCardUIState(initialLayout: initialLayout)
        let hasAgents = store.snapshot.effectiveAgentGroups.contains {
            $0.parent != nil || !$0.subagents.isEmpty
        }
        let minS = DesktopCardMetrics.minSize(
            for: initialLayout,
            accountCount: store.snapshot.accounts.count,
            meteredCount: store.snapshot.metered?.accountDetails.count ?? 0,
            hasAgents: hasAgents
        )
        let restoredSize = CGSize(
            width: max(minS.width, CGFloat(cfg.width ?? Double(DesktopCardMetrics.width))),
            height: max(minS.height, CGFloat(cfg.height ?? Double(max(DesktopCardMetrics.height, minS.height))))
        )
        let savedOrigin: CGPoint? = {
            if let x = cfg.x, let y = cfg.y { return CGPoint(x: x, y: y) }
            return nil
        }()
        let frame = CGRect(
            origin: Self.restoredOrigin(size: restoredSize, savedOrigin: savedOrigin),
            size: restoredSize
        )
        let panel = DesktopCardPanel(
            contentRect: frame,
            styleMask: [.borderless, .nonactivatingPanel, .resizable],
            backing: .buffered,
            defer: false
        )
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.hidesOnDeactivate = false
        panel.becomesKeyOnlyIfNeeded = true
        panel.isFloatingPanel = true
        panel.isMovableByWindowBackground = true
        panel.level = .floating
        panel.minSize = minS
        panel.collectionBehavior = [
            .stationary, .canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle
        ]
        super.init(window: panel)

        installLiveRoot(
            on: panel,
            store: store,
            onOpenMainWindow: onOpenMainWindow,
            onOpenSettings: onOpenSettings,
            onHideCard: onHideCard
        )

        moveObserver = NotificationCenter.default.addObserver(
            forName: NSWindow.didMoveNotification,
            object: panel,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor in self?.schedulePersistGeometry() }
        }
        resizeObserver = NotificationCenter.default.addObserver(
            forName: NSWindow.didEndLiveResizeNotification,
            object: panel,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor in self?.schedulePersistGeometry() }
        }

        store.$snapshot
            .sink { [weak self] next in
                guard let self else { return }
                self.enforceMinSize(for: next)
                self.syncVisibility(visible: next.widgetVisible)
            }
            .store(in: &cancellables)
    }

    private func installLiveRoot(
        on panel: DesktopCardPanel,
        store: RuntimeStore,
        onOpenMainWindow: @escaping () -> Void,
        onOpenSettings: @escaping () -> Void,
        onHideCard: @escaping () -> Void
    ) {
        let host = NSHostingView(
            rootView: LiveDesktopCardRootView(
                store: store,
                uiState: uiState,
                onSelectLayout: { [weak self] next in self?.applyLayout(next) },
                onRefresh: { [weak self] in self?.triggerRefresh() },
                onOpenMainWindow: onOpenMainWindow,
                onOpenSettings: onOpenSettings,
                onHideCard: onHideCard
            )
        )
        host.frame = CGRect(origin: .zero, size: panel.frame.size)
        host.autoresizingMask = [.width, .height]
        panel.contentView = host
    }

    private func applyLayout(_ next: DesktopCardLayoutKind) {
        uiState.activeLayout = next
        if let store = storeRef {
            enforceMinSize(for: store.snapshot)
        }
        persistCurrentConfig()
    }

    private func triggerRefresh() {
        guard !uiState.isRefreshing, let store = storeRef else { return }
        uiState.isRefreshing = true
        let rt = store.runtime
        let minRev = store.lastAppliedRevision
        DispatchQueue.global(qos: .userInitiated).async { [weak self, weak store] in
            _ = rt?.refresh()
            let json = (try? rt?.snapshotJSON()) ?? ""
            let parsed = FFIModelAdapter.snapshot(fromJSON: json)
            Task { @MainActor [weak self, weak store] in
                if let store, let parsed {
                    _ = store.applyParsedSnapshot(
                        parsed,
                        revision: max(minRev, parsed.revision),
                        allowEqualRevision: true
                    )
                }
                self?.uiState.isRefreshing = false
            }
        }
    }

    init(
        snapshot: DashboardSnapshot,
        onOpenMainWindow: @escaping () -> Void = {},
        onOpenSettings: @escaping () -> Void = {},
        onHideCard: @escaping () -> Void = {}
    ) {
        let cfg = snapshot.widgetConfig
        self.uiState = DesktopCardUIState(initialLayout: cfg.layout)
        let minS = DesktopCardMetrics.minSize(
            for: cfg.layout,
            accountCount: snapshot.accounts.count,
            meteredCount: snapshot.metered?.accountDetails.count ?? 0,
            hasAgents: snapshot.effectiveAgentGroups.contains { $0.parent != nil || !$0.subagents.isEmpty }
        )
        let size = CGSize(
            width: max(DesktopCardMetrics.width, minS.width),
            height: max(DesktopCardMetrics.height, minS.height)
        )
        let frame = CGRect(origin: Self.restoredOrigin(size: size), size: size)
        let panel = DesktopCardPanel(
            contentRect: frame,
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.hidesOnDeactivate = false
        panel.becomesKeyOnlyIfNeeded = true
        panel.isFloatingPanel = true
        panel.isMovableByWindowBackground = true
        panel.level = .floating
        panel.minSize = minS
        panel.collectionBehavior = [
            .stationary, .canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle
        ]
        let appearance = NSApp.effectiveAppearance
        let isDark = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
        let resolved = ResolvedTheme.resolve(
            colorScheme: isDark ? .dark : .light,
            increaseContrast: NSWorkspace.shared.accessibilityDisplayShouldIncreaseContrast,
            reduceTransparency: NSWorkspace.shared.accessibilityDisplayShouldReduceTransparency,
            reduceMotion: NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
        )
        let overrides = TPMEnvironmentOverrides(
            mode: resolved.mode,
            reduceTransparency: resolved.reduceTransparency,
            reduceMotion: resolved.reduceMotion
        )
        let host = NSHostingView(
            rootView: DesktopCardView(
                snapshot: snapshot,
                onOpenMainWindow: onOpenMainWindow,
                onOpenSettings: onOpenSettings,
                onHideCard: onHideCard
            )
            .environment(\.tpmOverrides, overrides)
        )
        host.frame = CGRect(origin: .zero, size: size)
        panel.contentView = host
        super.init(window: panel)
    }

    deinit {
        persistWorkItem?.cancel()
        if let moveObserver {
            NotificationCenter.default.removeObserver(moveObserver)
        }
        if let resizeObserver {
            NotificationCenter.default.removeObserver(resizeObserver)
        }
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) is not supported")
    }

    func showNonActivating() {
        guard let window = window else { return }
        if !window.isVisible {
            window.orderFront(nil)
        }
    }

    func syncVisibility(visible: Bool) {
        guard let window = window else { return }
        if visible {
            showNonActivating()
        } else if window.isVisible {
            window.orderOut(nil)
        }
    }
}
