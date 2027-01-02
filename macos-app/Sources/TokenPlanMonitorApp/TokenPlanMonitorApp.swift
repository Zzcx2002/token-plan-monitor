import AppKit
import Combine
import Darwin
import SwiftUI

/// Centralized gate for startup FFI self-test, appearance mapping, and interactive activation.
@MainActor
enum AppActivationPolicy {
    nonisolated static var isNoActivateEnvironment: Bool {
        let value = ProcessInfo.processInfo.environment["TPM_TEST_NO_ACTIVATE"]?
            .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return value == "1" || value.lowercased() == "true"
    }

    static func shouldRunFFIExercise(
        env: [String: String] = ProcessInfo.processInfo.environment
    ) -> Bool {
        env["TPM_MACOS_RUN_FFI_EXERCISE"] == "1"
    }

    static func appearance(for theme: String) -> NSAppearance? {
        switch theme.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
        case "dark": return NSAppearance(named: .darkAqua)
        case "light": return NSAppearance(named: .aqua)
        default: return nil
        }
    }

    static func applyAppearance(theme: String) {
        NSApp.appearance = appearance(for: theme)
    }

    @discardableResult
    static func presentInteractive(
        _ window: NSWindow,
        noActivate: Bool = isNoActivateEnvironment
    ) -> Bool {
        if noActivate {
            if !window.isVisible {
                window.orderFront(nil)
            }
            return false
        }
        NSApp.activate(ignoringOtherApps: true)
        window.makeKeyAndOrderFront(nil)
        return true
    }
}

@main
struct TokenPlanMonitorApp {
    @MainActor static var retainedDelegate: AppDelegate?

    @MainActor
    static func main() {
        switch AppCLIRouter.classify(arguments: CommandLine.arguments) {
        case .agentHook(let args):
            let rc = AppCLIRouter.runAgentHookHeadless(args: args)
            Darwin.exit(rc)
        case .selfCheck(let skipVault):
            let dataDir = FFIBridge.defaultDataDirectory()
            let (rc, json) = AppCLIRouter.runSelfCheckHeadless(dataDir: dataDir, skipVault: skipVault)
            print(json)
            fflush(stdout)
            Darwin.exit(rc)
        case .exportPreviews, .gui:
            break
        }
        let app = NSApplication.shared
        let delegate = AppDelegate()
        retainedDelegate = delegate
        app.delegate = delegate
        app.setActivationPolicy(.accessory)
        app.run()
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    private var runtimeStore: RuntimeStore?
    private var navState: AppNavigationState?
    private var mainWindowController: MainWindowController?
    private var settingsWindowController: SettingsWindowController?
    private var notchController: NotchWindowController?
    private var desktopCardController: DesktopCardController?
    private var statusItemController: MenuBarStatusItemController?
    private var signalSources: [DispatchSourceSignal] = []
    private var cancellables: Set<AnyCancellable> = []
    private var ffiSnapshot: FFISnapshot?
    private var noActivateMode = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        let env = ProcessInfo.processInfo.environment
        let noActivate = env["TPM_TEST_NO_ACTIVATE"] == "1" || env["TPM_TEST_NO_ACTIVATE"]?.lowercased() == "true"
        let noTray = env["TPM_NO_TRAY"] == "1"
        noActivateMode = noActivate

        // Default to system appearance until persisted config loads.
        NSApp.appearance = nil

        if handlePreviewExportIfRequested() {
            return
        }

        installSignalHandlers()
        installMainMenu()

        let dataDir = env["TOKEN_PLAN_MONITOR_DATA_DIR"] ?? FFIBridge.defaultDataDirectory()
        if AppActivationPolicy.shouldRunFFIExercise(env: env) {
            ffiSnapshot = try? FFIBridge.exercise(dataDir: dataDir)
        }
        let store = RuntimeStore(dataDir: dataDir, autoStart: false)
        if AppCLIRouter.shouldAcquireInstanceLock(arguments: CommandLine.arguments, env: env),
           let runtime = store.runtime
        {
            let outcome = AppCLIRouter.parseInstanceLockResponse(
                runtime.dispatchJSON(["cmd": "acquire_instance_lock"])
            )
            if outcome == .alreadyRunning {
                store.shutdown()
                Darwin.exit(0)
            }
        }
        if !noActivate {
            store.startIfNeeded()
        }
        runtimeStore = store
        let snapshot = store.snapshot
        AppActivationPolicy.applyAppearance(theme: snapshot.appearanceTheme)

        let nav = AppNavigationState(
            selectedPalette: snapshot.appearancePalette,
            selectedDensity: snapshot.appearanceDensity
        )
        navState = nav
        mainWindowController = MainWindowController(
            store: store,
            navState: nav,
            onOpenSettings: { [weak self] in self?.showSettingsWindow(tab: .plan) },
            onOpenSettingsTab: { [weak self] tab in self?.showSettingsWindow(tab: tab) }
        )
        _ = mainWindowController?.showInteractive(noActivate: noActivate)

        notchController = NotchWindowController(
            store: store,
            onOpenMainWindow: { [weak self] in self?.showMainWindowInteractive() }
        )
        notchController?.showNonActivating()

        desktopCardController = DesktopCardController(
            store: store,
            onOpenMainWindow: { [weak self] in self?.showMainWindowInteractive() },
            onOpenSettings: { [weak self] in self?.showSettingsWindow(tab: .plan) },
            onHideCard: { [weak self] in self?.toggleDesktopCard() }
        )
        desktopCardController?.syncVisibility(visible: snapshot.widgetVisible)

        statusItemController = MenuBarStatusItemController(
            store: store,
            noTray: noTray,
            onOpenMainWindow: { [weak self] in self?.showMainWindowInteractive() },
            onToggleDesktopCard: { [weak self] in self?.toggleDesktopCard() },
            onOpenSettings: { [weak self] in self?.showSettingsWindow(tab: .plan) },
            onQuit: { NSApp.terminate(nil) }
        )

        store.$snapshot
            .sink { [weak self] next in
                guard let self else { return }
                AppActivationPolicy.applyAppearance(theme: next.appearanceTheme)
                if nav.selectedPalette != next.appearancePalette {
                    nav.selectedPalette = next.appearancePalette
                }
                if nav.selectedDensity != next.appearanceDensity {
                    nav.selectedDensity = next.appearanceDensity
                }
                self.desktopCardController?.syncVisibility(visible: next.widgetVisible)
            }
            .store(in: &cancellables)

        if noActivate, let dumpPath = env["TPM_DIAG_WINDOW_DUMP_PATH"], !dumpPath.isEmpty {
            scheduleDiagnosticWindowDump(to: dumpPath, store: store)
        }
    }

    private func handlePreviewExportIfRequested() -> Bool {
        if let previewIndex = CommandLine.arguments.firstIndex(of: "--export-previews") {
            let outputPath = CommandLine.arguments.count > previewIndex + 1
                ? CommandLine.arguments[previewIndex + 1]
                : "/tmp/tpm_m1_preview"
            var fixturePath: String?
            if let fixtureIndex = CommandLine.arguments.firstIndex(of: "--fixture"),
               CommandLine.arguments.count > fixtureIndex + 1
            {
                fixturePath = CommandLine.arguments[fixtureIndex + 1]
            }
            do {
                try PreviewExporter.exportAll(
                    to: URL(fileURLWithPath: outputPath, isDirectory: true),
                    fixturePath: fixturePath
                )
                print("PREVIEW_EXPORT_OK \(outputPath)")
                exit(0)
            } catch {
                fputs("PREVIEW_EXPORT_FAILED \(error)\n", stderr)
                exit(1)
            }
        }
        if let previewM2Index = CommandLine.arguments.firstIndex(of: "--export-previews-m2") {
            let outputPath = CommandLine.arguments.count > previewM2Index + 1
                ? CommandLine.arguments[previewM2Index + 1]
                : "/tmp/tpm_m2_preview"
            var fixturePath: String?
            if let fixtureIndex = CommandLine.arguments.firstIndex(of: "--fixture"),
               CommandLine.arguments.count > fixtureIndex + 1
            {
                fixturePath = CommandLine.arguments[fixtureIndex + 1]
            }
            let diffOnly = CommandLine.arguments.contains("--diff-only")
            do {
                try PreviewExporterM2.exportAll(
                    to: URL(fileURLWithPath: outputPath, isDirectory: true),
                    fixturePath: fixturePath,
                    diffOnly: diffOnly
                )
                print("PREVIEW_M2_EXPORT_OK \(outputPath)")
                exit(0)
            } catch {
                fputs("PREVIEW_M2_EXPORT_FAILED \(error)\n", stderr)
                exit(1)
            }
        }
        if let previewH2Index = CommandLine.arguments.firstIndex(of: "--export-previews-h2") {
            let outputPath = CommandLine.arguments.count > previewH2Index + 1
                ? CommandLine.arguments[previewH2Index + 1]
                : "/tmp/tpm_h2_preview"
            do {
                try PreviewExporterH2.exportAll(
                    to: URL(fileURLWithPath: outputPath, isDirectory: true)
                )
                print("PREVIEW_H2_EXPORT_OK \(outputPath)")
                exit(0)
            } catch {
                fputs("PREVIEW_H2_EXPORT_FAILED \(error)\n", stderr)
                exit(1)
            }
        }
        if let previewH3Index = CommandLine.arguments.firstIndex(of: "--export-previews-h3") {
            let outputPath: String = {
                if let outIdx = CommandLine.arguments.firstIndex(of: "--out"),
                   CommandLine.arguments.count > outIdx + 1
                {
                    return CommandLine.arguments[outIdx + 1]
                }
                if CommandLine.arguments.count > previewH3Index + 1,
                   !CommandLine.arguments[previewH3Index + 1].hasPrefix("--")
                {
                    return CommandLine.arguments[previewH3Index + 1]
                }
                return "/tmp/tpm_h3_preview"
            }()
            do {
                try PreviewExporterH3.exportAll(
                    to: URL(fileURLWithPath: outputPath, isDirectory: true)
                )
                print("PREVIEW_H3_EXPORT_OK \(outputPath)")
                exit(0)
            } catch {
                fputs("PREVIEW_H3_EXPORT_FAILED \(error)\n", stderr)
                exit(1)
            }
        }
        if let previewH4AIndex = CommandLine.arguments.firstIndex(of: "--export-previews-h4a") {
            let outputPath: String = {
                if let outIdx = CommandLine.arguments.firstIndex(of: "--out"),
                   CommandLine.arguments.count > outIdx + 1
                {
                    return CommandLine.arguments[outIdx + 1]
                }
                if CommandLine.arguments.count > previewH4AIndex + 1,
                   !CommandLine.arguments[previewH4AIndex + 1].hasPrefix("--")
                {
                    return CommandLine.arguments[previewH4AIndex + 1]
                }
                return "/tmp/tpm_h4a_preview"
            }()
            do {
                try PreviewExporterH4A.exportAll(
                    to: URL(fileURLWithPath: outputPath, isDirectory: true)
                )
                print("PREVIEW_H4A_EXPORT_OK \(outputPath)")
                exit(0)
            } catch {
                fputs("PREVIEW_H4A_EXPORT_FAILED \(error)\n", stderr)
                exit(1)
            }
        }
        return false
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        false
    }

    func applicationShouldHandleReopen(
        _ sender: NSApplication,
        hasVisibleWindows flag: Bool
    ) -> Bool {
        if !flag {
            showMainWindowInteractive()
        }
        return true
    }

    func applicationWillTerminate(_ notification: Notification) {
        cancellables.removeAll()
        statusItemController?.remove()
        statusItemController = nil
        runtimeStore?.shutdown()
    }

    private func installSignalHandlers() {
        for sig in [SIGTERM, SIGINT] {
            signal(sig, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: sig, queue: .main)
            source.setEventHandler {
                NSApp.terminate(nil)
            }
            source.resume()
            signalSources.append(source)
        }
    }

    private func installMainMenu() {
        let built = AppMenuBuilder.buildMainMenu(
            target: self,
            openSettingsAction: #selector(openSettings(_:)),
            showMainWindowAction: #selector(showMainWindow(_:)),
            toggleSidebarAction: #selector(toggleSidebar(_:))
        )
        NSApp.mainMenu = built.mainMenu
        NSApp.windowsMenu = built.windowsMenu
    }

    @objc func openSettings(_ sender: Any?) { showSettingsWindow(tab: .plan) }
    @objc func showMainWindow(_ sender: Any?) { showMainWindowInteractive() }
    @objc func toggleSidebar(_ sender: Any?) {
        NSApp.sendAction(#selector(NSSplitViewController.toggleSidebar(_:)), to: nil, from: sender)
    }

    private func showMainWindowInteractive() {
        _ = mainWindowController?.showInteractive(noActivate: noActivateMode)
    }

    private func showSettingsWindow(tab: SettingsTab = .plan) {
        if settingsWindowController == nil, let store = runtimeStore {
            let nav = navState
            settingsWindowController = SettingsWindowController(
                selectedTab: tab,
                store: store,
                onPaletteChange: { nav?.selectedPalette = $0 },
                onDensityChange: { nav?.selectedDensity = $0 },
                onBringToHookup: { [weak self] clis in
                    nav?.switchToHookup(preselecting: clis)
                    self?.showMainWindowInteractive()
                }
            )
        } else {
            settingsWindowController?.selectTab(tab)
        }
        _ = settingsWindowController?.showInteractive(noActivate: noActivateMode)
    }

    private func toggleDesktopCard() {
        guard let store = runtimeStore else { return }
        let currentVisible = desktopCardController?.isCardVisible ?? store.snapshot.widgetVisible
        let nextVisible = !currentVisible
        desktopCardController?.syncVisibility(visible: nextVisible)
        _ = store.runtime?.saveWidgetVisible(nextVisible, currentRawData: store.snapshot.widgetRawData)
    }

    private func scheduleDiagnosticWindowDump(to path: String, store: RuntimeStore) {
        var heightT1: CGFloat = 0
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.8) { [weak self] in
            guard let self else { return }
            heightT1 = self.mainWindowController?.window?.frame.height ?? 0
            // Trigger a benign config save to verify live async coalesced callback delivery.
            _ = store.runtime?.dispatchJSON([
                "cmd": "save_config",
                "payload": ["appearance": ["color_palette": store.snapshot.appearancePalette.rawValue]]
            ])
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 2.2) { [weak self] in
            guard let self else { return }
            let notchWin = self.notchController?.window
            let mainWin = self.mainWindowController?.window
            let glassStats = Self.inspectGlassViews(in: mainWin?.contentView)
            let notchMetrics = self.notchController?.notchMetrics ?? .nonNotched
            let shell = self.notchController?.visibleShellSize ?? .zero
            let payload: [String: Any] = [
                "notch_visual_state": self.notchController?.visualState.rawValue ?? "none",
                "notch_has_notch": notchMetrics.hasNotch,
                "notch_width": notchMetrics.notchWidth,
                "notch_height": notchMetrics.notchHeight,
                "notch_screen_max_y": notchMetrics.screenFrame.maxY,
                "notch_window_level": notchWin?.level.rawValue ?? -1,
                "notch_window_frame_x": notchWin?.frame.minX ?? 0,
                "notch_window_frame_y": notchWin?.frame.minY ?? 0,
                "notch_window_frame_w": notchWin?.frame.width ?? 0,
                "notch_window_frame_h": notchWin?.frame.height ?? 0,
                "notch_window_top_edge": (notchWin?.frame.minY ?? 0) + (notchWin?.frame.height ?? 0),
                "notch_visible_shell_w": shell.width,
                "notch_visible_shell_h": shell.height,
                "main_full_size_content_view": mainWin?.styleMask.contains(.fullSizeContentView) ?? false,
                "main_height_t1": heightT1,
                "main_height_t2": mainWin?.frame.height ?? 0,
                "main_empty_glass_count": glassStats.empty,
                "main_app_empty_glass_count": glassStats.appEmpty,
                "main_nested_glass_count": glassStats.nested,
                "main_glass_view_details": glassStats.details,
                "runtime_last_revision": store.lastAppliedRevision,
                "runtime_coalesced_reload_count": store.coalescedReloadCount,
                "desktop_card_visible": self.desktopCardController?.isCardVisible ?? false
            ]
            if let data = try? JSONSerialization.data(withJSONObject: payload, options: [.prettyPrinted, .sortedKeys]) {
                try? data.write(to: URL(fileURLWithPath: path))
            }
        }
    }

    private static func inspectGlassViews(in root: NSView?) -> (empty: Int, appEmpty: Int, nested: Int, details: [[String: Any]]) {
        guard let root else { return (0, 0, 0, []) }
        var emptyCount = 0
        var appEmptyCount = 0
        var nestedCount = 0
        var details: [[String: Any]] = []
        func walk(_ view: NSView, insideGlass: Bool) {
            let className = NSStringFromClass(type(of: view))
            let isGlass = className.contains("GlassEffect" + "View")
            if isGlass {
                let superName = view.superview.map { NSStringFromClass(type(of: $0)) } ?? "nil"
                let isEmpty = view.subviews.isEmpty
                let isAppHosted = className == ("NSGlassEffect" + "View")
                    && (superName.contains("ViewHost") || superName.contains("NSHostingView"))
                if insideGlass { nestedCount += 1 }
                if isEmpty {
                    emptyCount += 1
                    if isAppHosted { appEmptyCount += 1 }
                }
                details.append([
                    "class": className,
                    "superview": superName,
                    "w": Int(view.frame.width.rounded()),
                    "h": Int(view.frame.height.rounded()),
                    "subviews": view.subviews.count,
                    "inside_glass": insideGlass,
                    "app_hosted": isAppHosted
                ])
            }
            for sub in view.subviews {
                walk(sub, insideGlass: insideGlass || isGlass)
            }
        }
        walk(root, insideGlass: false)
        return (emptyCount, appEmptyCount, nestedCount, details)
    }
}
