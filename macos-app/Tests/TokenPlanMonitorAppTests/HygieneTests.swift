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

    private func sourceFiles() -> [URL] {
        let sources = macosAppDir.appendingPathComponent("Sources", isDirectory: true)
        let enumerator = FileManager.default.enumerator(
            at: sources,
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

    @Test func toolingGuardsAndLiquidGlassIsolation() throws {
        let package = try String(
            contentsOf: macosAppDir.appendingPathComponent("Package.swift"),
            encoding: .utf8
        )
        #expect(package.hasPrefix("// swift-tools-version: 6.0"))
        #expect(!package.contains("// swift-tools-version: 6.3"))

        let glassURL = macosAppDir.appendingPathComponent(
            "Sources/TokenPlanMonitorApp/GlassSurfaceHelper.swift"
        )
        let glass = try String(contentsOf: glassURL, encoding: .utf8)
        #expect(glass.contains("#if compiler(>=6.2)"))
        #expect(glass.contains("if #available(macOS 26.0, *)"))
        #expect(glass.contains("NSGlassEffectView"))
        #expect(glass.contains(".glassEffect("))
        #expect(glass.contains("NSVisualEffectView"))
        #expect(glass.contains(".sidebar"))
        #expect(glass.contains(".hudWindow"))
        #expect(glass.contains("accessibilityReduceTransparency"))

        let forbiddenActivate = "activate" + "IgnoringOtherApps"
        let forbiddenOrderFront = "makeKey" + "AndOrderFront"
        let forbiddenFourthCategory = "缓存" + "写"
        let regex = try NSRegularExpression(pattern: "\\b" + "O" + "C" + "\\b")
        for file in sourceFiles() {
            let text = try String(contentsOf: file, encoding: .utf8)
            if file.lastPathComponent != "GlassSurfaceHelper.swift" {
                #expect(!text.contains("NSGlassEffectView"), "\(file.lastPathComponent)")
                #expect(!text.contains("NSVisualEffectView"), "\(file.lastPathComponent)")
                #expect(!text.contains(".glassEffect"), "\(file.lastPathComponent)")
            }
            #expect(!text.contains(forbiddenActivate), "\(file.lastPathComponent)")
            #expect(!text.contains(forbiddenOrderFront), "\(file.lastPathComponent)")
            #expect(!text.contains(forbiddenFourthCategory), "\(file.lastPathComponent)")
            let range = NSRange(text.startIndex..., in: text)
            #expect(regex.numberOfMatches(in: text, range: range) == 0, "\(file.lastPathComponent)")
        }
    }

    @Test func requiredWindowAPIsPresent() throws {
        let sources = macosAppDir.appendingPathComponent("Sources/TokenPlanMonitorApp")
        let main = try String(
            contentsOf: sources.appendingPathComponent("MainWindowView.swift"),
            encoding: .utf8
        )
        #expect(main.contains("NavigationSplitView"))
        #expect(main.contains("MainPage.allCases"))
        let settings = try String(
            contentsOf: sources.appendingPathComponent("SettingsWindowController.swift"),
            encoding: .utf8
        )
        #expect(settings.contains("NSWindowController"))
        #expect(settings.contains(".fullSizeContentView"))
        let settingsView = try String(
            contentsOf: sources.appendingPathComponent("SettingsView.swift"),
            encoding: .utf8
        )
        #expect(settingsView.contains(".formStyle(.grouped)"))
        #expect(settingsView.contains(".scrollContentBackground(.hidden)"))
        #expect(settingsView.contains(".contentMargins(.top, 8, for: .scrollContent)"))
        let notch = try String(
            contentsOf: sources.appendingPathComponent("NotchWindow.swift"),
            encoding: .utf8
        )
        #expect(notch.contains("screen.frame"))
        #expect(notch.contains("safeAreaInsets.top > 0"))
        #expect(!notch.contains("visibleFrame"))
        let ffi = try String(
            contentsOf: sources.appendingPathComponent("FFIBridge.swift"),
            encoding: .utf8
        )
        #expect(ffi.contains("defer { tpm_str_free("))
        #expect(ffi.contains("tpm_active_allocations_optional"))
    }
}
