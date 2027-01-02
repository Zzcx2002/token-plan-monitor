import AppKit
import Darwin
import Foundation

enum AppLaunchMode: Equatable {
    case agentHook(args: [String])
    case selfCheck(skipVault: Bool)
    case exportPreviews
    case gui
}

enum InstanceLockOutcome: Equatable {
    case acquired
    case alreadyRunning
    case error(String)
}

enum AppCLIRouter {
    static let maxStdinBytes = 262_144

    static func classify(arguments: [String] = CommandLine.arguments) -> AppLaunchMode {
        if arguments.count >= 2 && arguments[1] == "agent-hook" {
            return .agentHook(args: Array(arguments.dropFirst(2)))
        }
        let tail = arguments.dropFirst()
        if tail.contains("--self-check") {
            return .selfCheck(skipVault: tail.contains("--skip-vault"))
        }
        if tail.contains("--export-previews")
            || tail.contains("--export-previews-m2")
            || tail.contains("--export-previews-h2")
            || tail.contains("--export-previews-h3")
            || tail.contains("--export-previews-h4a")
        {
            return .exportPreviews
        }
        return .gui
    }

    static func shouldAcquireInstanceLock(
        arguments: [String] = CommandLine.arguments,
        env: [String: String] = ProcessInfo.processInfo.environment
    ) -> Bool {
        guard classify(arguments: arguments) == .gui else { return false }
        if env["XCTestConfigurationFilePath"] != nil { return false }
        let skip = env["TPM_SKIP_INSTANCE_LOCK"]?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        if skip == "1" || skip.lowercased() == "true" { return false }
        return true
    }

    static func parseInstanceLockResponse(_ dict: [String: Any]) -> InstanceLockOutcome {
        let ok = (dict["ok"] as? Bool) ?? false
        if ok {
            if let acquired = dict["acquired"] as? Bool {
                return acquired ? .acquired : .alreadyRunning
            }
            return .error("实例锁响应缺少 acquired 字段")
        }
        let msg = (dict["error_zh"] as? String) ?? "实例锁获取失败"
        return .error(msg)
    }

    static func readBoundedStdinIfPiped(maxBytes: Int = maxStdinBytes) -> String? {
        guard isatty(STDIN_FILENO) == 0 else { return nil }
        let handle = FileHandle.standardInput
        var collected = Data()
        let chunkSize = 8192
        while collected.count < maxBytes {
            let remaining = maxBytes - collected.count
            guard let chunk = try? handle.read(upToCount: min(chunkSize, remaining)),
                  !chunk.isEmpty
            else { break }
            collected.append(chunk)
        }
        guard !collected.isEmpty else { return nil }
        return String(data: collected, encoding: .utf8)
    }

    static func runAgentHookHeadless(
        args: [String],
        stdinOverride: String? = nil
    ) -> Int32 {
        let stdinText = stdinOverride ?? readBoundedStdinIfPiped()
        return FFIBridge.cliAgentHook(args: args, stdin: stdinText)
    }

    static func runSelfCheckHeadless(
        dataDir: String = FFIBridge.defaultDataDirectory(),
        skipVault: Bool = false
    ) -> (exitCode: Int32, json: String) {
        guard let runtime = FFIBridge.Runtime(dataDir: dataDir) else {
            return (1, "{\"ok\":false,\"error\":\"runtime allocation failed\"}")
        }
        let json = runtime.selfCheckJSON(skipVault: skipVault)
        _ = runtime.freeHandle()
        var ok = false
        if let data = json.data(using: .utf8),
           let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
        {
            ok = (obj["ok"] as? Bool) == true
        }
        return (ok ? 0 : 1, json)
    }
}

@MainActor
enum AppMenuBuilder {
    static func buildMainMenu(
        target: AnyObject,
        openSettingsAction: Selector,
        showMainWindowAction: Selector,
        toggleSidebarAction: Selector
    ) -> (mainMenu: NSMenu, windowsMenu: NSMenu) {
        let mainMenu = NSMenu()

        // App Menu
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
            action: openSettingsAction,
            keyEquivalent: ","
        )
        settingsItem.target = target
        settingsItem.keyEquivalentModifierMask = [.command]
        appMenu.addItem(settingsItem)
        appMenu.addItem(.separator())
        let quitItem = NSMenuItem(
            title: "退出 Token Plan Monitor",
            action: #selector(NSApplication.terminate(_:)),
            keyEquivalent: "q"
        )
        quitItem.keyEquivalentModifierMask = [.command]
        appMenu.addItem(quitItem)
        appMenuItem.submenu = appMenu
        mainMenu.addItem(appMenuItem)

        // File Menu
        let fileMenuItem = NSMenuItem()
        let fileMenu = NSMenu(title: "文件")
        let closeItem = NSMenuItem(
            title: "关闭窗口",
            action: #selector(NSWindow.performClose(_:)),
            keyEquivalent: "w"
        )
        closeItem.target = nil
        closeItem.keyEquivalentModifierMask = [.command]
        fileMenu.addItem(closeItem)
        fileMenuItem.submenu = fileMenu
        mainMenu.addItem(fileMenuItem)

        // Edit Menu (enables Cmd+Z/X/C/V/A in TextField/SecureField under .accessory)
        let editMenuItem = NSMenuItem()
        let editMenu = NSMenu(title: "编辑")
        let undoItem = NSMenuItem(title: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        undoItem.target = nil
        undoItem.keyEquivalentModifierMask = [.command]
        editMenu.addItem(undoItem)
        let redoItem = NSMenuItem(title: "重做", action: Selector(("redo:")), keyEquivalent: "z")
        redoItem.target = nil
        redoItem.keyEquivalentModifierMask = [.command, .shift]
        editMenu.addItem(redoItem)
        editMenu.addItem(.separator())
        let cutItem = NSMenuItem(title: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        cutItem.target = nil
        cutItem.keyEquivalentModifierMask = [.command]
        editMenu.addItem(cutItem)
        let copyItem = NSMenuItem(title: "拷贝", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        copyItem.target = nil
        copyItem.keyEquivalentModifierMask = [.command]
        editMenu.addItem(copyItem)
        let pasteItem = NSMenuItem(title: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        pasteItem.target = nil
        pasteItem.keyEquivalentModifierMask = [.command]
        editMenu.addItem(pasteItem)
        let selectAllItem = NSMenuItem(title: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        selectAllItem.target = nil
        selectAllItem.keyEquivalentModifierMask = [.command]
        editMenu.addItem(selectAllItem)
        editMenuItem.submenu = editMenu
        mainMenu.addItem(editMenuItem)

        // View Menu
        let viewMenuItem = NSMenuItem()
        let viewMenu = NSMenu(title: "显示")
        let toggleSidebarItem = NSMenuItem(
            title: "切换侧边栏",
            action: toggleSidebarAction,
            keyEquivalent: "s"
        )
        toggleSidebarItem.target = target
        toggleSidebarItem.keyEquivalentModifierMask = [.command, .option]
        viewMenu.addItem(toggleSidebarItem)
        viewMenuItem.submenu = viewMenu
        mainMenu.addItem(viewMenuItem)

        // Window Menu
        let windowMenuItem = NSMenuItem()
        let windowMenu = NSMenu(title: "窗口")
        let minimizeItem = NSMenuItem(
            title: "最小化",
            action: #selector(NSWindow.performMiniaturize(_:)),
            keyEquivalent: "m"
        )
        minimizeItem.target = nil
        minimizeItem.keyEquivalentModifierMask = [.command]
        windowMenu.addItem(minimizeItem)
        let zoomItem = NSMenuItem(
            title: "缩放",
            action: #selector(NSWindow.performZoom(_:)),
            keyEquivalent: ""
        )
        zoomItem.target = nil
        windowMenu.addItem(zoomItem)
        windowMenu.addItem(.separator())
        let mainItem = NSMenuItem(
            title: "Token Plan Monitor",
            action: showMainWindowAction,
            keyEquivalent: "1"
        )
        mainItem.target = target
        mainItem.keyEquivalentModifierMask = [.command]
        windowMenu.addItem(mainItem)
        windowMenuItem.submenu = windowMenu
        mainMenu.addItem(windowMenuItem)

        return (mainMenu, windowMenu)
    }
}
