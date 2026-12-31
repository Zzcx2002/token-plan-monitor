import Foundation
import Testing
@testable import TokenPlanMonitorApp

@Suite struct HygieneTests {
    private var macosAppDir: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
    }

    private var sourcesDir: URL {
        macosAppDir.appendingPathComponent("Sources", isDirectory: true)
    }

    private func sourceFiles() -> [URL] {
        let enumerator = FileManager.default.enumerator(
            at: sourcesDir,
            includingPropertiesForKeys: nil
        )
        var files: [URL] = []
        while let url = enumerator?.nextObject() as? URL {
            if url.pathExtension == "swift"
                || url.lastPathComponent == "shim.h"
                || url.lastPathComponent == "module.modulemap"
            {
                files.append(url)
            }
        }
        return files
    }

    private func sourceText(_ relativePath: String) throws -> String {
        try String(
            contentsOf: macosAppDir.appendingPathComponent(relativePath),
            encoding: .utf8
        )
    }

    @Test func toolingGuardsAndLiquidGlassIsolation() throws {
        let package = try String(
            contentsOf: macosAppDir.appendingPathComponent("Package.swift"),
            encoding: .utf8
        )
        #expect(package.hasPrefix("// swift-tools-version: 6.0"))
        #expect(!package.contains("// swift-tools-version: 6.3"))
        #expect(package.contains(".macOS(.v14)"))
        #expect(package.contains(".executable(name: \"TokenPlanMonitor\", targets: [\"TokenPlanMonitorApp\"])"))
        #expect(!package.contains("mock_snapshot.json"))

        let glassURL = macosAppDir.appendingPathComponent(
            "Sources/TokenPlanMonitorApp/GlassSurfaceHelper.swift"
        )
        let glass = try String(contentsOf: glassURL, encoding: .utf8)
        #expect(glass.contains("#if compiler(>=6.2)"))
        #expect(glass.contains("if #available(macOS 26.0, *)"))
        #expect(!glass.contains("NSGlassEffectView"))
        #expect(glass.contains(".glassEffect("))
        #expect(glass.contains(".scrollEdgeEffectStyle(.soft, for: .all)"))
        #expect(glass.contains("NSVisualEffectView"))
        #expect(glass.contains(".sidebar"))
        #expect(glass.contains(".hudWindow"))
        #expect(glass.contains("accessibilityReduceTransparency"))

        let forbiddenPatterns: [(String, String)] = [
            ("mock_snapshot\\.json", "mock_snapshot.json"),
            ("MockData", "MockData"),
            ("activateIgnoringOtherApps", "activateIgnoringOtherApps"),
            ("\\bOC\\b", "standalone OC"),
            ("缓存写", "fourth token category label"),
            ("→", "U+2192 arrow"),
            ("RadialGradient", "RadialGradient"),
            ("auth\\.json", "auth.json reference"),
            ("accounts\\.google\\.com", "Google OAuth account endpoint"),
            ("oauth2\\.googleapis\\.com", "Google OAuth token endpoint")
        ]
        let files = sourceFiles()
        #expect(files.count >= 20)
        for file in files {
            let text = try String(contentsOf: file, encoding: .utf8)
            if file.lastPathComponent != "GlassSurfaceHelper.swift" {
                #expect(!text.contains("NSGlassEffectView"), "\(file.lastPathComponent)")
                #expect(!text.contains("NSVisualEffectView"), "\(file.lastPathComponent)")
                #expect(!text.contains(".glassEffect"), "\(file.lastPathComponent)")
                #expect(!text.contains(".scrollEdgeEffectStyle"), "\(file.lastPathComponent)")
            }
            if file.lastPathComponent != "TokenPlanMonitorApp.swift" {
                #expect(!text.contains("makeKeyAndOrderFront"), "\(file.lastPathComponent) must not call makeKeyAndOrderFront directly")
                #expect(!text.contains("NSApp.activate("), "\(file.lastPathComponent) must not call NSApp.activate directly")
            }
            for (pattern, label) in forbiddenPatterns {
                let regex = try NSRegularExpression(pattern: pattern)
                let range = NSRange(text.startIndex..., in: text)
                let hits = regex.numberOfMatches(in: text, range: range)
                #expect(hits == 0, "\(file.lastPathComponent) contains forbidden \(label)")
            }
        }

        let fixture = macosAppDir.appendingPathComponent(
            "Tests/TokenPlanMonitorAppTests/Fixtures/mock_snapshot.json"
        )
        #expect(FileManager.default.fileExists(atPath: fixture.path))
        let runtimeResources = sourcesDir.appendingPathComponent(
            "TokenPlanMonitorApp/Resources/mock_snapshot.json"
        )
        #expect(!FileManager.default.fileExists(atPath: runtimeResources.path))
    }

    @Test func requiredWindowAndModuleSplitAPIsPresent() throws {
        let requiredFiles = [
            "OverviewView.swift", "TokensView.swift", "HistoryView.swift",
            "HookupView.swift", "SettingsView.swift", "SettingsWindowController.swift",
            "AgentRowGridView.swift", "PhaseIndicatorViews.swift",
            "CompactDetailsView.swift", "FFIBridge.swift", "RuntimeStore.swift",
            "GlassSurfaceHelper.swift", "DesignTokens.swift", "BrandAssetRegistry.swift",
            "IslandView.swift", "NotchWindow.swift", "DesktopCardPanel.swift"
        ]
        for name in requiredFiles {
            let url = sourcesDir.appendingPathComponent("TokenPlanMonitorApp/\(name)")
            #expect(FileManager.default.fileExists(atPath: url.path), "missing \(name)")
        }

        let main = try sourceText("Sources/TokenPlanMonitorApp/MainWindowView.swift")
        #expect(main.contains("NavigationSplitView"))
        #expect(main.contains("MainPage.allCases"))
        let mainLines = main.split(separator: "\n").count
        #expect(mainLines < 600, "MainWindowView must be split into page modules")

        let settings = try sourceText("Sources/TokenPlanMonitorApp/SettingsWindowController.swift")
        #expect(settings.contains("NSWindowController"))
        #expect(settings.contains(".fullSizeContentView"))
        #expect(settings.contains("orderFront(nil)"))
        #expect(!settings.contains("NSApp.activate"))
        #expect(!settings.contains("makeKeyAndOrderFront"))

        let settingsView = try sourceText("Sources/TokenPlanMonitorApp/SettingsView.swift")
        #expect(settingsView.contains(".formStyle(.grouped)"))
        #expect(settingsView.contains(".scrollContentBackground(.hidden)"))
        #expect(settingsView.contains(".contentMargins(.top, 8, for: .scrollContent)"))
        #expect(settingsView.contains("VaultKeyFieldView"))
        let vaultComponents = try sourceText("Sources/TokenPlanMonitorApp/SettingsVaultComponents.swift")
        #expect(vaultComponents.contains("ClearConfirmBar"))

        let notch = try sourceText("Sources/TokenPlanMonitorApp/NotchWindow.swift")
        #expect(notch.contains("screen.frame"))
        #expect(notch.contains("safeAreaInsets.top > 0"))
        #expect(!notch.contains("visibleFrame"))
        for behavior in [".stationary", ".canJoinAllSpaces", ".fullScreenAuxiliary", ".ignoresCycle"] {
            #expect(notch.contains(behavior), "\(behavior)")
        }
        #expect(notch.contains("animatableData"))
        #expect(notch.contains("floatingCapsule"))

        let ffi = try sourceText("Sources/TokenPlanMonitorApp/FFIBridge.swift")
        for symbol in [
            "tpm_ffi_abi_version", "tpm_runtime_new", "tpm_runtime_free",
            "tpm_runtime_scope_hash", "tpm_runtime_snapshot_json",
            "tpm_runtime_register_callback", "tpm_runtime_refresh", "tpm_str_free",
            "tpm_runtime_start", "tpm_runtime_stop", "tpm_runtime_dispatch_json",
            "tpm_runtime_vault_write_json", "tpm_runtime_cli_agent_hook",
            "tpm_runtime_self_check_json"
        ] {
            #expect(ffi.contains(symbol), "missing FFI symbol \(symbol)")
        }
        #expect(ffi.contains("defer { tpm_str_free("))
        #expect(ffi.contains("tpm_active_allocations_optional"))
        #expect(ffi.contains("expectedABIVersion: UInt32 = 2"))

        let brand = try sourceText("Sources/TokenPlanMonitorApp/BrandAssetRegistry.swift")
        #expect(brand.contains("if id == \"openclaw\" && preferDark"))
        #expect(brand.contains("openclaw.png"))
        #expect(brand.contains("openclawBackingDiameter"))

        let app = try sourceText("Sources/TokenPlanMonitorApp/TokenPlanMonitorApp.swift")
        #expect(app.contains("NSApp.appearance = nil"))
        #expect(!app.contains("WindowGroup"))
        #expect(app.contains("static func presentInteractive"))
        #expect(app.contains("if noActivate {"))
        #expect(app.contains("--export-previews"))
        #expect(app.contains("TPM_TEST_NO_ACTIVATE"))
        #expect(app.contains("TPM_NO_TRAY"))

        let focusAudit = try sourceText("Sources/TokenPlanMonitorApp/FFIBridge.swift")
        #expect(!focusAudit.contains("MockData"))
    }

    @Test func mainShellHasFiveL1PagesAndNoThemeToggle() throws {
        let main = try sourceText("Sources/TokenPlanMonitorApp/MainWindowView.swift")
        #expect(main.contains("case overview"))
        #expect(main.contains("case tokens"))
        #expect(main.contains("case history"))
        #expect(main.contains("case hookup"))
        #expect(main.contains("case settings"))
        let titles = ["概览", "Token 统计", "用量历史", "Agent 接入", "设置"]
        for title in titles {
            #expect(main.contains(title), "missing L1 page \(title)")
        }
        #expect(!main.contains("themeToggle"))
        #expect(!main.contains("切换主题"))
        #expect(!main.contains("TabView"))
    }

    @Test func settingsShellUsesProgrammaticWindowAndZeroPlaintextBackfill() throws {
        let app = try sourceText("Sources/TokenPlanMonitorApp/TokenPlanMonitorApp.swift")
        #expect(!app.contains("Settings {"))
        #expect(app.contains("if noActivate {"))
        #expect(app.contains("return false"))
        let vault = try sourceText("Sources/TokenPlanMonitorApp/SettingsVaultComponents.swift")
        #expect(vault.contains("SecureField"))
        #expect(vault.contains("kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly"))
        #expect(vault.contains("VaultUXTokens.clearConfirmQuestion"))
        #expect(vault.contains("beginClearConfirm"))
        #expect(!vault.contains("draft = model.maskedSuffix"))
        let hookup = try sourceText("Sources/TokenPlanMonitorApp/HookupModels.swift")
        #expect(hookup.contains("hookup_probe_targets"))
        #expect(hookup.contains("hookup_preview_batch"))
        #expect(hookup.contains("hookup_apply_batch"))
        #expect(hookup.contains("hookup_rollback"))
        #expect(hookup.contains("hookup_claude_restore"))
        let hookupStore = try sourceText("Sources/TokenPlanMonitorApp/HookupStore.swift")
        #expect(hookupStore.contains("saveInferenceKey: Bool = true"))
        #expect(hookupStore.contains("writableSelectedIds"))
    }
}
