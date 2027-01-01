import AppKit
import Foundation
import SwiftUI
import Testing
@testable import TokenPlanMonitorApp

@Suite struct M2Commit5RegressionTests {
    private func makeTempDir(_ tag: String) -> URL {
        let url = FileManager.default.temporaryDirectory
            .appendingPathComponent("tpm-m2-c5-\(tag)-\(UUID().uuidString)", isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func makeSnapshot(groups: [AgentGroupModel]) -> DashboardSnapshot {
        let flat = PreviewM2Fixtures.flattenAgents(groups)
        return DashboardSnapshot(
            planName: "Agent Plan",
            provider: "volcengine",
            offline: false,
            updatedAt: "2026-12-31 12:00",
            quotaUsed: 1.0,
            quotaTotal: 5.0,
            tokens: .zero,
            history: [],
            agents: flat,
            models: [],
            accounts: [],
            agentGroups: groups,
            abiVersion: FFIBridge.expectedABIVersion
        )
    }

    @MainActor
    @Test func notchWindowLevelAndNonActivatingPanel() throws {
        setenv("TPM_TEST_NO_ACTIVATE", "1", 1)
        setenv("TPM_MOCK_VAULT", "1", 1)
        let dir = makeTempDir("level")
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = RuntimeStore(dataDir: dir.path, autoStart: false)
        defer { store.shutdown() }
        let controller = NotchWindowController(store: store, onOpenMainWindow: {})
        let panel = try #require(controller.window as? NotchWindow)
        #expect(panel.isFloatingPanel)
        #expect(panel.level.rawValue == NSWindow.Level.statusBar.rawValue + 3)
        #expect(panel.level.rawValue == 28)
        #expect(panel.styleMask.contains(.nonactivatingPanel))
        #expect(!panel.canBecomeKey)
        #expect(!panel.canBecomeMain)
    }

    @MainActor
    @Test func constrainFrameRectAndDynamicScreenNotchDetection() {
        let panel = NotchWindow(
            contentRect: CGRect(x: 645, y: 924, width: 179, height: 32),
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        let flushTop = CGRect(x: 645.5, y: 920.0, width: 179.0, height: 36.0)
        #expect(panel.constrainFrameRect(flushTop, to: nil) == flushTop)
        #expect(flushTop.minY + flushTop.height == 956.0)

        let mba = ScreenNotchMetrics.resolve(
            screenFrame: CGRect(x: 0, y: 0, width: 1470, height: 956),
            safeAreaTop: 32,
            auxiliaryTopLeft: CGRect(x: 0, y: 924, width: 645.5, height: 32),
            auxiliaryTopRight: CGRect(x: 824.5, y: 924, width: 645.5, height: 32)
        )
        #expect(mba.hasNotch)
        #expect(mba.notchWidth == 179.0)
        #expect(mba.notchHeight == 32.0)

        let custom = ScreenNotchMetrics.resolve(
            screenFrame: CGRect(x: 0, y: 0, width: 1728, height: 1117),
            safeAreaTop: 38,
            auxiliaryTopLeft: CGRect(x: 0, y: 1079, width: 764, height: 38),
            auxiliaryTopRight: CGRect(x: 964, y: 1079, width: 764, height: 38)
        )
        #expect(custom.hasNotch)
        #expect(custom.notchWidth == 200.0)
        #expect(custom.notchHeight == 38.0)

        let external = ScreenNotchMetrics.resolve(
            screenFrame: CGRect(x: 0, y: 0, width: 1920, height: 1080),
            safeAreaTop: 0,
            auxiliaryTopLeft: nil,
            auxiliaryTopRight: nil
        )
        #expect(!external.hasNotch)
        #expect(external.notchWidth == 0)
        #expect(external.notchHeight == 0)
    }

    @MainActor
    @Test func threeStateIslandTransitionsTimersAndZeroIdleTimer() async throws {
        let mba = ScreenNotchMetrics(
            hasNotch: true,
            notchWidth: 179,
            notchHeight: 32,
            screenFrame: CGRect(x: 0, y: 0, width: 1470, height: 956)
        )

        // Launch defaults: never .expanded.
        let idleMachine = IslandStateMachine(snapshot: .empty, notchMetrics: mba, expandDelay: 0.03, collapseDelay: 0.06)
        #expect(idleMachine.visualState == .dormant)
        #expect(!idleMachine.hasPendingTimer)
        #expect(!idleMachine.shouldRunPulseTimer(reduceMotion: false))

        let runAgent = AgentModel(id: "r1", title: "Claude Code · fix", brandId: "claude_code", role: "主代理", phase: .running, elapsedLabel: "02:14", elapsedBaseSecs: 134)
        let runSnap = makeSnapshot(groups: [PreviewM2Fixtures.makeGroup(parent: runAgent, children: [], id: "g1")])
        let runPres = IslandCompactMetrics.resolve(snapshot: runSnap)
        #expect(runPres.wingWidth == 56.0)
        #expect(runPres.rightLabel == "02:14")
        #expect(IslandCompactMetrics.compactSize(notch: mba, wingWidth: runPres.wingWidth) == CGSize(width: 291, height: 32))

        let compactMachine = IslandStateMachine(snapshot: runSnap, notchMetrics: mba)
        #expect(compactMachine.visualState == .compact)
        #expect(compactMachine.shouldRunPulseTimer(reduceMotion: false))
        #expect(!compactMachine.shouldRunPulseTimer(reduceMotion: true))

        // Waiting-only: zero pulse timer & max wing clamp.
        let waitAgent = AgentModel(id: "w1", title: "Codex · queue", brandId: "codex", role: "执行", phase: .waiting)
        let waitSnap = makeSnapshot(groups: [PreviewM2Fixtures.makeGroup(parent: waitAgent, children: [], id: "gw")])
        let waitPres = IslandCompactMetrics.resolve(snapshot: waitSnap)
        #expect(waitPres.isWaitingOnly)
        #expect(waitPres.rightLabel == "1 等待")
        #expect(waitPres.wingWidth >= 48 && waitPres.wingWidth <= 68)
        let waitMachine = IslandStateMachine(snapshot: waitSnap, notchMetrics: mba)
        #expect(!waitMachine.shouldRunPulseTimer(reduceMotion: false))

        // Multi waitingApproval prioritizes amber count and clamps to 68pt wing.
        let wa1 = AgentModel(id: "wa1", title: "Cline · a", brandId: "cline", role: "审查", phase: .waitingApproval, elapsedLabel: "00:22", elapsedBaseSecs: 22)
        let waSnap = makeSnapshot(groups: [PreviewM2Fixtures.makeGroup(parent: wa1, children: [runAgent], id: "gwa")])
        let waPres = IslandCompactMetrics.resolve(snapshot: waSnap)
        #expect(waPres.rightLabel == "1 待审")
        #expect(waPres.wingWidth == 68.0)

        // OpenClaw uses 68pt wing max.
        let ocAgent = AgentModel(id: "oc1", title: "OpenClaw · task", brandId: "openclaw", role: "执行", phase: .running, elapsedLabel: "00:10", elapsedBaseSecs: 10)
        let ocPres = IslandCompactMetrics.resolve(snapshot: makeSnapshot(groups: [PreviewM2Fixtures.makeGroup(parent: ocAgent, children: [], id: "goc")]))
        #expect(ocPres.wingWidth == 68.0)

        // Dynamic expanded heights: 0/1/2/3/>3 rows.
        let p2 = AgentModel(id: "r2", title: "Codex · test", brandId: "codex", role: "验证", phase: .running)
        let p3 = AgentModel(id: "r3", title: "Hermes · plan", brandId: "hermes", role: "规划", phase: .waiting)
        let p4 = AgentModel(id: "r4", title: "Roo Code · lint", brandId: "roo_code", role: "审查", phase: .waiting)
        let s1 = runSnap
        let s2 = makeSnapshot(groups: [
            PreviewM2Fixtures.makeGroup(parent: runAgent, children: [], id: "g1"),
            PreviewM2Fixtures.makeGroup(parent: p2, children: [], id: "g2")
        ])
        let s3 = makeSnapshot(groups: [
            PreviewM2Fixtures.makeGroup(parent: runAgent, children: [], id: "g1"),
            PreviewM2Fixtures.makeGroup(parent: p2, children: [], id: "g2"),
            PreviewM2Fixtures.makeGroup(parent: p3, children: [], id: "g3")
        ])
        let s4 = makeSnapshot(groups: [
            PreviewM2Fixtures.makeGroup(parent: runAgent, children: [], id: "g1"),
            PreviewM2Fixtures.makeGroup(parent: p2, children: [], id: "g2"),
            PreviewM2Fixtures.makeGroup(parent: p3, children: [], id: "g3"),
            PreviewM2Fixtures.makeGroup(parent: p4, children: [], id: "g4")
        ])
        #expect(IslandExpandedMetrics.totalHeight(for: .empty, hasNotch: true, notchHeight: 32) == 162)
        #expect(IslandExpandedMetrics.totalHeight(for: s1, hasNotch: true, notchHeight: 32) == 152)
        #expect(IslandExpandedMetrics.totalHeight(for: s2, hasNotch: true, notchHeight: 32) == 190)
        #expect(IslandExpandedMetrics.totalHeight(for: s3, hasNotch: true, notchHeight: 32) == 228)
        #expect(IslandExpandedMetrics.totalHeight(for: s4, hasNotch: true, notchHeight: 32) == 252)
        #expect(IslandExpandedMetrics.totalHeight(for: s4, hasNotch: true, notchHeight: 32) <= 256)
        #expect(IslandExpandedMetrics.totalHeight(for: .empty, hasNotch: false, notchHeight: 0) == 136)
        #expect(IslandExpandedMetrics.totalHeight(for: s1, hasNotch: false, notchHeight: 0) == 126)
        #expect(IslandExpandedMetrics.totalHeight(for: s2, hasNotch: false, notchHeight: 0) == 164)
        #expect(IslandExpandedMetrics.totalHeight(for: s3, hasNotch: false, notchHeight: 0) == 202)
        #expect(IslandExpandedMetrics.totalHeight(for: s4, hasNotch: false, notchHeight: 0) == 226)
        #expect(IslandExpandedMetrics.totalHeight(for: s4, hasNotch: false, notchHeight: 0) <= 230)

        // Exact debounce constants & click toggle (0 ms).
        #expect(IslandStateMachine.expandDebounceSeconds == 0.120)
        #expect(IslandStateMachine.collapseHysteresisSeconds == 0.250)
        idleMachine.handleClickToggle()
        #expect(idleMachine.visualState == .expanded)
        idleMachine.handleClickToggle()
        #expect(idleMachine.visualState == .dormant)

        // Hover expand + cancellable collapse hysteresis.
        idleMachine.handleMouseEntered()
        #expect(idleMachine.visualState == .dormant)
        try await Task.sleep(nanoseconds: 60_000_000)
        #expect(idleMachine.visualState == .expanded)
        idleMachine.handleMouseExited()
        try await Task.sleep(nanoseconds: 25_000_000)
        idleMachine.handleMouseEntered()
        try await Task.sleep(nanoseconds: 60_000_000)
        #expect(idleMachine.visualState == .expanded, "re-enter must cancel collapse timer")
        idleMachine.handleMouseExited()
        try await Task.sleep(nanoseconds: 100_000_000)
        #expect(idleMachine.visualState == .dormant)

        // Non-notched launch default is .compact (floating capsule), never .expanded.
        let extMachine = IslandStateMachine(snapshot: .empty, notchMetrics: .nonNotched)
        #expect(extMachine.visualState == .compact)
    }

    @MainActor
    @Test func runtimeStoreAsyncCoalescedCallbackMonotonicRevisionAndSafeTeardown() async throws {
        setenv("TPM_TEST_NO_ACTIVATE", "1", 1)
        setenv("TPM_MOCK_VAULT", "1", 1)
        let dir = makeTempDir("store-cb")
        defer { try? FileManager.default.removeItem(at: dir) }

        #expect(RuntimeStore.observedEventKinds == Set([1, 3, 5]))
        weak var weakStore: RuntimeStore?
        var callbackRef: FFIBridge.CallbackBox?
        do {
            let store = RuntimeStore(dataDir: dir.path, autoStart: false, coalesceDelayMs: 50)
            weakStore = store
            callbackRef = store.callbackBoxRef
            let initialRev = store.lastAppliedRevision
            let initialReloads = store.coalescedReloadCount

            // Monotonic guard rejects older/equal revision.
            #expect(!store.applyParsedSnapshot(.empty, revision: initialRev, allowEqualRevision: false))
            #expect(store.lastAppliedRevision == initialRev)

            // Trigger config change event (kind 3) via FFI dispatch.
            let resp = store.runtime?.dispatchJSON([
                "cmd": "save_config",
                "payload": ["appearance": ["color_palette": "teal"]]
            ])
            #expect((resp?["ok"] as? Bool) == true)

            // Wait for off-stack coalesced reload to publish on MainActor.
            var updated = false
            for _ in 0..<25 {
                try await Task.sleep(nanoseconds: 40_000_000)
                if store.coalescedReloadCount > initialReloads && store.snapshot.appearancePalette == .teal {
                    updated = true
                    break
                }
            }
            #expect(updated, "coalesced async callback should update store.snapshot")
            #expect(store.lastAppliedRevision > initialRev)
            #expect(store.selfCheckJSON.contains("\"ok\":true"))

            store.shutdown()
            #expect(callbackRef?.store == nil)
        }
        #expect(weakStore == nil, "CallbackBox must hold weak store with zero retain cycle")
        #expect(FFIBridge.activeAllocationsProbe() <= 0)
    }

    @MainActor
    @Test func ffiExerciseGateNoActivateGuardAppearanceAndTrayMenu() {
        #expect(!AppActivationPolicy.shouldRunFFIExercise(env: [:]))
        #expect(!AppActivationPolicy.shouldRunFFIExercise(env: ["TPM_MACOS_RUN_FFI_EXERCISE": "0"]))
        #expect(AppActivationPolicy.shouldRunFFIExercise(env: ["TPM_MACOS_RUN_FFI_EXERCISE": "1"]))

        let window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 200, height: 120),
            styleMask: [.titled],
            backing: .buffered,
            defer: false
        )
        defer { window.orderOut(nil) }
        #expect(!AppActivationPolicy.presentInteractive(window, noActivate: true))

        defer { NSApp.appearance = nil }
        AppActivationPolicy.applyAppearance(theme: "dark")
        #expect(NSApp.appearance?.name == .darkAqua)
        AppActivationPolicy.applyAppearance(theme: "light")
        #expect(NSApp.appearance?.name == .aqua)
        AppActivationPolicy.applyAppearance(theme: "system")
        #expect(NSApp.appearance == nil)

        let tray = MenuBarStatusItemController(snapshot: .empty, noTray: true)
        let menu = tray.buildMenu()
        #expect(menu.items.count == 5)
        #expect(menu.items[0].title == "打开主窗口")
        #expect(menu.items[1].title == "切换桌面悬浮卡")
        #expect(menu.items[2].title == "设置…")
        #expect(menu.items[2].keyEquivalent == ",")
        #expect(menu.items[3].isSeparatorItem)
        #expect(menu.items[4].title == "退出 Token Plan Monitor")
        #expect(menu.items[4].keyEquivalent == "q")
    }
}
