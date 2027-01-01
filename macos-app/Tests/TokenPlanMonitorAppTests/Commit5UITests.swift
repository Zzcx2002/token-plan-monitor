import AppKit
import Foundation
import SwiftUI
import Testing
@testable import TokenPlanMonitorApp

@Suite struct Commit5UITests {
    private var macosAppDir: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
    }

    private func sourceText(_ relativePath: String) throws -> String {
        try String(
            contentsOf: macosAppDir.appendingPathComponent(relativePath),
            encoding: .utf8
        )
    }

    @Test func d1CredentialInputWellFillsCardAndRevealToggleStaysInline() throws {
        let available: CGFloat = 696
        let fieldWidth = VaultFieldLayout.inputFieldWidth(availableWidth: available)
        #expect(fieldWidth == 658)
        #expect(VaultFieldLayout.fieldFillRatio(availableWidth: available) > 0.94)
        #expect(VaultFieldLayout.fieldToToggleSpacing == 8)
        #expect(VaultFieldLayout.inputHeight == 32)
        #expect(fieldWidth + VaultFieldLayout.fieldToToggleSpacing + VaultUXTokens.revealSlotWidth == available)

        let source = try sourceText(
            "Sources/TokenPlanMonitorApp/SettingsVaultComponents.swift"
        )
        #expect(source.contains(".frame(maxWidth: .infinity, alignment: .leading)"))
        #expect(source.contains("HStack(spacing: VaultFieldLayout.fieldToToggleSpacing)"))
        #expect(source.contains(".frame(maxWidth: .infinity)"))
        #expect(source.contains("DraftRevealToggle(model: model, theme: theme)"))
    }

    @Test func p31SavedBadgeLeadsAtFieldAndTitleOrigin() throws {
        let source = try sourceText(
            "Sources/TokenPlanMonitorApp/SettingsVaultComponents.swift"
        )
        #expect(VaultFieldLayout.badgeAlignmentLeading)
        let badgeSegment = source.range(
            of: "if model.saved {",
            options: [],
            range: source.startIndex..<source.endIndex
        )
        #expect(badgeSegment != nil)
        #expect(source.contains("SavedBadgeView("))
        #expect(source.contains("""
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .frame(height: VaultUXTokens.savedBadgeHeight)
                .frame(maxWidth: .infinity, alignment: .leading)
"""))
        // Badge is no longer constrained to a 280pt trailing GeometryReader.
        #expect(!source.contains(".frame(maxWidth: 280)"))
    }

    @Test func d2SettingsPreviewHasSingleProviderSelectorAndNoDuplicateRow() throws {
        let source = try sourceText("Sources/TokenPlanMonitorApp/SettingsView.swift")
        #expect(!source.contains("previewRow(\"服务商\""))
        let previewStart = try #require(source.range(of: "private var previewContent"))
        let previewEnd = try #require(source.range(of: "private var previewVaultCard"))
        let previewBlock = String(source[previewStart.lowerBound..<previewEnd.lowerBound])
        #expect(previewBlock.components(separatedBy: "providerSelector").count - 1 == 1)
        let vaultStart = previewEnd
        let vaultEnd = try #require(source.range(of: "private var providerSelector"))
        let vaultBlock = String(source[vaultStart.lowerBound..<vaultEnd.lowerBound])
        #expect(!vaultBlock.contains("providerSelector"))
        #expect(source.contains("LabeledContent(\"服务商\"") == false)
    }

    @Test func p32WaitingCompactBracketHasZeroBoxOverflow() throws {
        for size in [CGFloat(8.0), 8.5, 10.0, 16.0] {
            for step in 0...100 {
                let u = CGFloat(step) / 100.0
                let extent = PhaseIconSpec.wcMaxStrokeExtent(iconSize: size, u: u)
                #expect(extent <= size / 2.0 + 1e-9, "size \(size) u \(u)")
            }
            let radius = PhaseIconSpec.wcBracketRadius(iconSize: size, u: 0.45)
            let lineWidth = PhaseIconSpec.wcBracketLineWidth(iconSize: size)
            let breath = 1.0 + 0.08 * CGFloat(sin(2.0 * Double.pi * 0.45))
            let nominal = size * CGFloat(PhaseIconSpec.wcBracketRadiusScale) * breath
            #expect(abs(radius - (nominal - lineWidth * 0.5)) < 1e-9)
            #expect(radius + lineWidth * 0.5 <= size / 2.0 + 1e-9)
        }
        let source = try sourceText(
            "Sources/TokenPlanMonitorApp/PhaseIndicatorViews.swift"
        )
        #expect(source.contains("wcBracketRadius(iconSize: s, u: u)"))
        #expect(source.contains("wcBracketLineWidth(iconSize: s)"))
    }

    @MainActor
    @Test func p32WaitingCompactPixelsStayInsideIconFrame() throws {
        let size: CGFloat = 8.0
        let padding: CGFloat = 8.0
        let canvas = size + padding * 2
        let scale: CGFloat = 4
        let view = ZStack {
            Color.white
            PhaseIndicatorView(
                kind: .waitingCompact,
                size: size,
                u: 0.45,
                isDark: true
            )
        }
        .frame(width: canvas, height: canvas)
        let renderer = ImageRenderer(content: view)
        renderer.scale = scale
        renderer.isOpaque = true
        let image = try #require(renderer.cgImage)
        let rep = NSBitmapImageRep(cgImage: image)
        let frameMin = Int(padding * scale)
        let frameMax = Int((padding + size) * scale)
        var drawnPixels = 0
        var minX = rep.pixelsWide
        var maxX = 0
        var minY = rep.pixelsHigh
        var maxY = 0
        for y in 0..<rep.pixelsHigh {
            for x in 0..<rep.pixelsWide {
                guard let color = rep.colorAt(x: x, y: y)?.usingColorSpace(.sRGB) else { continue }
                let gray = 0.2126 * color.redComponent
                    + 0.7152 * color.greenComponent
                    + 0.0722 * color.blueComponent
                if gray < 0.995 {
                    drawnPixels += 1
                    minX = min(minX, x)
                    maxX = max(maxX, x)
                    minY = min(minY, y)
                    maxY = max(maxY, y)
                }
            }
        }
        #expect(drawnPixels > 0)
        #expect(minX >= frameMin, "left overflow \(minX) < \(frameMin)")
        #expect(maxX < frameMax, "right overflow \(maxX) >= \(frameMax)")
        #expect(minY >= frameMin, "top overflow \(minY) < \(frameMin)")
        #expect(maxY < frameMax, "bottom overflow \(maxY) >= \(frameMax)")
    }

    @Test func p33IslandTitleStartsAlignAcrossVaryingBadgeWidths() {
        let parent36 = AgentRowGrid.islandLayout(
            rowWidth: 392, nested: false, isBotDirect: false, badgeWidth: 36
        )
        let parent42 = AgentRowGrid.islandLayout(
            rowWidth: 392, nested: false, isBotDirect: false, badgeWidth: 42
        )
        let parent48 = AgentRowGrid.islandLayout(
            rowWidth: 392, nested: false, isBotDirect: false, badgeWidth: 48
        )
        #expect(parent36.titleRect.minX == parent42.titleRect.minX)
        #expect(parent42.titleRect.minX == parent48.titleRect.minX)
        #expect(parent36.roleSlotWidth == 48)
        #expect(parent42.roleSlotWidth == 48)
        #expect(parent48.roleSlotWidth == 48)
        let nested = AgentRowGrid.islandLayout(
            rowWidth: 392, nested: true, isBotDirect: false, badgeWidth: 36
        )
        #expect(nested.titleRect.minX == parent36.titleRect.minX + IslandGridMetrics.nestedIndent)
        #expect(nested.brandRect.minX == parent36.brandRect.minX)
        #expect(nested.statusRect.minX == parent36.statusRect.minX)
        #expect(nested.elapsedRect.minX == parent36.elapsedRect.minX)
    }

    @MainActor
    @Test func p34HookupPreviewShowsXiaomiMimoDHM3Hint() throws {
        let store = HookupStore(runtime: nil, previewMode: true, forceZCodeRunning: true)
        #expect(store.provider == "xiaomi_mimo")
        #expect(store.mimoProviderSelected)
        #expect(store.saveInferenceKey == true)
        #expect(store.zcodeRunning)
        #expect(store.selectedCount == 9)
        #expect(store.baseUrl.contains("xiaomimimo"))
        #expect(store.model == "mimo-v2.6-pro")
        #expect(HookupNotices.mimoDHM3SingleLine.contains("小米 MiMo"))
        #expect(HookupNotices.zcodeBlockMessage.contains("provider_config.json"))
        #expect(HookupNotices.recheckLabel == "重新检测")
        let source = try sourceText("Sources/TokenPlanMonitorApp/HookupView.swift")
        #expect(source.contains("if store.mimoProviderSelected"))
        #expect(source.contains("Text(HookupNotices.mimoDHM3SingleLine)"))
        #expect(HookupGridMetrics.columnCount(forWidth: 760) == 2)
    }

    @Test func p35IslandFixtureIncludesAllFourPhaseStates() {
        let snapshot = PreviewScenario.snapshot(variant: .island)
        let islandRows = Array(snapshot.effectiveAgentGroups.prefix(2)).flatMap { group -> [AgentModel] in
            var rows: [AgentModel] = []
            if group.isOrphan {
                rows.append(contentsOf: group.subagents)
            } else {
                if let parent = group.parent { rows.append(parent) }
                rows.append(contentsOf: group.subagents)
            }
            return rows
        }
        let kinds = Set(islandRows.map { $0.phase.phaseIconKind })
        #expect(kinds.contains(.runningArc))
        #expect(kinds.contains(.waitingApprovalSonar))
        #expect(kinds.contains(.waitingCompact))
        #expect(kinds.contains(.errorCross))
        #expect(islandRows.contains(where: { $0.phase == .error }))
        #expect(islandRows.contains(where: { $0.phase == .waitingApproval }))
        #expect(islandRows.contains(where: { $0.phase == .running }))
        let source = try? sourceText("Sources/TokenPlanMonitorApp/PhaseIndicatorViews.swift")
        #expect(source?.contains("drawErrorCross") == true)
    }

    @MainActor
    @Test func p36ReduceMotionNotificationUpdatesMonitorAndClock() async throws {
        var flag = false
        let monitor = ReduceMotionMonitor(provider: { flag })
        #expect(!monitor.reduceMotion)
        flag = true
        NotificationCenter.default.post(
            name: NSWorkspace.accessibilityDisplayOptionsDidChangeNotification,
            object: nil
        )
        try await Task.sleep(nanoseconds: 120_000_000)
        #expect(monitor.reduceMotion)

        let clock = PhaseAnimationClock()
        clock.update(activeAgentCount: 2, reduceMotion: true)
        #expect(!clock.isRunning, "Reduce Motion notification stops the clock")
        clock.update(activeAgentCount: 2, reduceMotion: monitor.reduceMotion)
        #expect(!clock.isRunning)

        flag = false
        NotificationCenter.default.post(
            name: NSWorkspace.accessibilityDisplayOptionsDidChangeNotification,
            object: nil
        )
        try await Task.sleep(nanoseconds: 120_000_000)
        #expect(!monitor.reduceMotion)
        clock.update(activeAgentCount: 2, reduceMotion: monitor.reduceMotion)
        #expect(clock.isRunning, "clearing Reduce Motion resumes the clock")
        clock.stop()

        let island = try sourceText("Sources/TokenPlanMonitorApp/IslandView.swift")
        let desktop = try sourceText("Sources/TokenPlanMonitorApp/DesktopCardPanel.swift")
        for source in [island, desktop] {
            #expect(source.contains("NSWorkspace.accessibilityDisplayOptionsDidChangeNotification"))
            #expect(source.contains("onReceive("))
            #expect(source.contains("reduceMotionMonitor.refresh()"))
        }
    }

    @Test func p37MinimumCJKFontSizesAtLeast10pt() throws {
        #expect(DesktopCardMetrics.footerFontSize >= 10)
        #expect(HookupGridMetrics.subtitleFontSize >= 10)
        #expect(HookupGridMetrics.badgeFontSize >= 10)
        #expect(HookupGridMetrics.copyActionFontSize >= 10)
        for relative in [
            "Sources/TokenPlanMonitorApp/DesktopCardPanel.swift",
            "Sources/TokenPlanMonitorApp/HookupView.swift"
        ] {
            let source = try sourceText(relative)
            let regex = try NSRegularExpression(pattern: "\\(size: 9(\\.5)?\\b")
            let range = NSRange(source.startIndex..., in: source)
            #expect(regex.numberOfMatches(in: source, range: range) == 0, "\(relative)")
            #expect(!source.contains("size: 9,"))
            #expect(!source.contains("size: 9.5"))
        }
        let desktop = try sourceText("Sources/TokenPlanMonitorApp/DesktopCardPanel.swift")
        #expect(desktop.contains("DesktopCardMetrics.footerFontSize"))
        let hookup = try sourceText("Sources/TokenPlanMonitorApp/HookupView.swift")
            + "\n" + (try sourceText("Sources/TokenPlanMonitorApp/HookupH2Support.swift"))
        #expect(hookup.contains("HookupGridMetrics.subtitleFontSize"))
    }
}
