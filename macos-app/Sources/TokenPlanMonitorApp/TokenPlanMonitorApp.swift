import AppKit
import Darwin
import SwiftUI

@main
struct TokenPlanMonitorApp {
    @MainActor static var retainedDelegate: AppDelegate?

    @MainActor
    static func main() {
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
    private var ffiSnapshot: FFISnapshot?

    func applicationDidFinishLaunching(_ notification: Notification) {
        let env = ProcessInfo.processInfo.environment
        let noActivate = env["TPM_TEST_NO_ACTIVATE"] == "1"
        let noTray = env["TPM_NO_TRAY"] == "1"

        // Default to system appearance; no custom theme override in the app shell.
        NSApp.appearance = nil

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
            do {
                try PreviewExporterM2.exportAll(
                    to: URL(fileURLWithPath: outputPath, isDirectory: true),
                    fixturePath: fixturePath
                )
                print("PREVIEW_M2_EXPORT_OK \(outputPath)")
                exit(0)
            } catch {
                fputs("PREVIEW_M2_EXPORT_FAILED \(error)\n", stderr)
                exit(1)
            }
        }

        installSignalHandlers()
        installMainMenu()

        let dataDir = env["TOKEN_PLAN_MONITOR_DATA_DIR"] ?? FFIBridge.defaultDataDirectory()
        ffiSnapshot = try? FFIBridge.exercise(dataDir: dataDir)
        let store = RuntimeStore(dataDir: dataDir, autoStart: !noActivate)
        runtimeStore = store
        let abiVersion = store.abiVersion
        let snapshot = store.snapshot

        if noActivate {
            // Cold-start isolated probe: stay alive without creating visible windows
            // or touching menu bar chrome, guaranteeing zero foreground steals.
            return
        }

        let nav = AppNavigationState(
            selectedPalette: snapshot.appearancePalette,
            selectedDensity: snapshot.appearanceDensity
        )
        navState = nav
        settingsWindowController = SettingsWindowController(
            selectedTab: .plan,
            runtime: store.runtime,
            snapshot: snapshot,
            onPaletteChange: { nav.selectedPalette = $0 },
            onDensityChange: { nav.selectedDensity = $0 },
            onBringToHookup: { [weak self] clis in
                nav.switchToHookup(preselecting: clis)
                self?.mainWindowController?.showNonActivating()
            }
        )
        mainWindowController = MainWindowController(
            snapshot: snapshot,
            abiVersion: abiVersion,
            runtime: store.runtime,
            navState: nav,
            onOpenSettings: { [weak self] in self?.showSettingsWindow() }
        )
        mainWindowController?.showNonActivating()

        notchController = NotchWindowController(snapshot: snapshot)
        notchController?.showNonActivating()

        desktopCardController = DesktopCardController(snapshot: snapshot)
        statusItemController = MenuBarStatusItemController(snapshot: snapshot, noTray: noTray)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        false
    }

    func applicationShouldHandleReopen(
        _ sender: NSApplication,
        hasVisibleWindows flag: Bool
    ) -> Bool {
        if !flag {
            mainWindowController?.showNonActivating()
        }
        return true
    }

    func applicationWillTerminate(_ notification: Notification) {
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
        let mainMenu = NSMenu()

        let appMenuItem = NSMenuItem()
        let appMenu = NSMenu(title: "Token Plan Monitor")
        appMenu.addItem(
            withTitle: "关于 Token Plan Monitor",
            action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)),
            keyEquivalent: ""
        )
        appMenu.addItem(.separator())
        let settingsItem = NSMenuItem(
            title: "设置…",
            action: #selector(openSettings(_:)),
            keyEquivalent: ","
        )
        settingsItem.target = self
        settingsItem.keyEquivalentModifierMask = [.command]
        appMenu.addItem(settingsItem)
        appMenu.addItem(.separator())
        appMenu.addItem(
            withTitle: "退出 Token Plan Monitor",
            action: #selector(NSApplication.terminate(_:)),
            keyEquivalent: "q"
        )
        appMenuItem.submenu = appMenu
        mainMenu.addItem(appMenuItem)

        let windowMenuItem = NSMenuItem()
        let windowMenu = NSMenu(title: "窗口")
        let mainItem = NSMenuItem(
            title: "Token Plan Monitor",
            action: #selector(showMainWindow(_:)),
            keyEquivalent: "1"
        )
        mainItem.target = self
        windowMenu.addItem(mainItem)
        windowMenuItem.submenu = windowMenu
        mainMenu.addItem(windowMenuItem)

        NSApp.mainMenu = mainMenu
    }

    @objc func openSettings(_ sender: Any?) {
        showSettingsWindow()
    }

    @objc func showMainWindow(_ sender: Any?) {
        mainWindowController?.showNonActivating()
    }

    func showSettingsWindow() {
        if settingsWindowController == nil {
            settingsWindowController = SettingsWindowController(selectedTab: .plan)
        }
        settingsWindowController?.showNonActivating()
    }
}
