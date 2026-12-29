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
                : "/tmp/tpm_m0_preview"
            do {
                try PreviewExporter.exportAll(to: URL(fileURLWithPath: outputPath, isDirectory: true))
                print("PREVIEW_EXPORT_OK \(outputPath)")
                exit(0)
            } catch {
                fputs("PREVIEW_EXPORT_FAILED \(error)\n", stderr)
                exit(1)
            }
        }

        installSignalHandlers()
        installMainMenu()

        let dataDir = env["TOKEN_PLAN_MONITOR_DATA_DIR"] ?? FFIBridge.defaultDataDirectory()
        let ffi = try? FFIBridge.exercise(dataDir: dataDir)
        ffiSnapshot = ffi
        let abiVersion = ffi?.abiVersion ?? FFIBridge.expectedABIVersion
        let snapshot = MockDataStore.loadOrSample(abiVersion: abiVersion)

        if noActivate {
            // Cold-start isolated probe: stay alive without creating visible windows
            // or touching menu bar chrome, guaranteeing zero foreground steals.
            return
        }

        settingsWindowController = SettingsWindowController()
        mainWindowController = MainWindowController(
            snapshot: snapshot,
            abiVersion: abiVersion,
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
            settingsWindowController = SettingsWindowController()
        }
        settingsWindowController?.showNonActivating()
    }
}
