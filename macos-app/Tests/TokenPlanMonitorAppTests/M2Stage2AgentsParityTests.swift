import Foundation
import Testing
@testable import TokenPlanMonitorApp

@Suite struct M2Stage2AgentsParityTests {
    private func makeTempDir(_ tag: String) -> URL {
        let url = FileManager.default.temporaryDirectory
            .appendingPathComponent("tpm-m2-s2-ag-\(tag)-\(UUID().uuidString)", isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    @Test func planTierGate0AndUserOverrideRoundTrip() throws {
        #expect(PlanTierClassifier.classify("Lite") == .entry)
        #expect(PlanTierClassifier.classify("Pro") == .standard)
        #expect(PlanTierClassifier.classify("Max") == .top)
        #expect(PlanTierClassifier.sanitizeOverride("  pro ") == "Pro")
        #expect(PlanTierClassifier.sanitizeOverride("_") == nil)
        #expect(PlanTierClassifier.sanitizeOverride("A\u{2192}B") == nil)

        let codingParsed = AccountSnapshot(
            id: "vc-coding", name: "火山方舟 Coding Plan", brandId: "volcengine",
            provider: "volcengine", windows: [], planName: "Coding Plan Pro",
            planTier: "Pro", planTierSource: "parsed"
        )
        #expect(PlanTierClassifier.visibleTier(for: codingParsed) == nil)

        let codingUser = AccountSnapshot(
            id: "vc-coding", name: "火山方舟 Coding Plan", brandId: "volcengine",
            provider: "volcengine", windows: [], planName: "Coding Plan Pro",
            planTier: "Max", planTierSource: "user"
        )
        #expect(PlanTierClassifier.visibleTier(for: codingUser) == "Max")

        let agyHeadless = AccountSnapshot(
            id: "agy", name: "Antigravity", brandId: "antigravity",
            provider: "antigravity", windows: [], planTier: "Pro", planTierSource: nil
        )
        #expect(PlanTierClassifier.visibleTier(for: agyHeadless) == nil)

        // Verify lossless `plan_tier_override` round-trip preserving sibling account & settings.
        setenv("TPM_TEST_NO_ACTIVATE", "1", 1)
        setenv("TPM_MOCK_VAULT", "1", 1)
        let dir = makeTempDir("tier-override")
        defer { try? FileManager.default.removeItem(at: dir) }
        let runtime = try #require(FFIBridge.Runtime(dataDir: dir.path))
        defer { runtime.freeHandle() }

        let seedSettings: [String: Any] = [
            "provider": "volcengine",
            "region": "cn-beijing",
            "refresh_minutes": 30,
            "alert": ["enabled": true, "threshold_percent": 15, "notify_on_reset": true],
            "accounts": [
                ["account_id": "acc_1", "provider": "volcengine", "region": "cn-beijing", "label": "One", "enabled": true, "plan_scope": "coding_plan"],
                ["account_id": "acc_2", "provider": "bailian", "region": "cn-beijing", "label": "Two", "enabled": true, "plan_scope": "token_plan"]
            ]
        ]
        let seedResp = runtime.dispatchJSON([
            "cmd": "save_config",
            "payload": ["config": ["schema_version": 1, "settings": seedSettings]]
        ])
        #expect((seedResp["ok"] as? Bool) == true)
        let loaded1 = try #require(FFIModelAdapter.snapshot(fromJSON: try runtime.snapshotJSON()))
        let saveResp = runtime.savePlanTierOverride(
            accountId: "acc_1",
            rawOverride: "  max ",
            currentConfig: loaded1.configSettings
        )
        #expect((saveResp["ok"] as? Bool) == true)
        let loaded2 = try #require(FFIModelAdapter.snapshot(fromJSON: try runtime.snapshotJSON()))
        #expect(loaded2.configSettings?.refreshMinutes == 30)
        #expect(loaded2.configSettings?.accounts.count == 2)
        #expect(loaded2.configSettings?.accounts.first { $0.accountId == "acc_1" }?.planTierOverride == "Max")
        #expect(loaded2.configSettings?.accounts.first { $0.accountId == "acc_2" }?.label == "Two")
    }

    @Test func singleLineAgentRowsAndWaitingApprovalTooltip() {
        #expect(OverviewGridMetrics.parentRowHeight == 32)
        #expect(OverviewGridMetrics.childRowHeight == 26)
        #expect(OverviewGridMetrics.rowHeight(nested: false) == 32)
        #expect(OverviewGridMetrics.rowHeight(nested: true) == 26)
        #expect(OverviewGridMetrics.statusWidth == 56)
        #expect(AgentPhaseKind.waitingApproval.shortPillLabel == "待审批")

        #expect(AgentRowGridView.waitingApprovalTooltip(phase: .waitingApproval, statusText: "待审批 · Bash") == "待审批 · Bash")
        #expect(AgentRowGridView.waitingApprovalTooltip(phase: .waitingApproval, statusText: "待审批") == nil)
        #expect(AgentRowGridView.waitingApprovalTooltip(phase: .waitingApproval, statusText: "等待审批") == nil)
        #expect(AgentRowGridView.waitingApprovalTooltip(phase: .running, statusText: "执行中") == nil)
    }

    @Test func islandPrefixStrippingCustomGlobeAndEmptyFallback() {
        let ag = AgentModel(id: "1", title: "Antigravity · grampus", brandId: "antigravity", role: "执行", phase: .running)
        #expect(IslandTitleFormatter.displayTitle(for: ag, surface: .collapsed) == "grampus")
        #expect(IslandTitleFormatter.displayTitle(for: ag, surface: .expanded) == "grampus")
        #expect(IslandTitleFormatter.fullAccessibleTitle(for: ag) == "Antigravity · grampus")

        let mid = AgentModel(id: "2", title: "CursorTest", brandId: "cursor", role: "执行", phase: .running)
        #expect(IslandTitleFormatter.displayTitle(for: mid, surface: .collapsed) == "CursorTest")

        let bareParent = AgentModel(id: "3", title: "Claude", brandId: "claude_code", role: "主代理", phase: .running)
        #expect(IslandTitleFormatter.displayTitle(for: bareParent, surface: .collapsed) == "")
        #expect(IslandTitleFormatter.displayTitle(for: bareParent, surface: .expanded) == "主会话")

        let bareSub = AgentModel(id: "4", title: "Codex", brandId: "codex", role: "审查", statusText: "等待审批 · Bash", phase: .waitingApproval, isSubagent: true)
        #expect(IslandTitleFormatter.displayTitle(for: bareSub, surface: .collapsed) == "Bash")
        #expect(IslandTitleFormatter.displayTitle(for: bareSub, surface: .expanded) == "Bash")
        #expect(!IslandTitleFormatter.displayTitle(for: bareSub, surface: .expanded).hasPrefix(" · "))

        let custom = AgentModel(id: "5", title: "MyBot · staging", brandId: "custom:mybot", role: "执行", phase: .running)
        #expect(!IslandTitleFormatter.hasBrandIconPNG(brandId: custom.brandId))
        #expect(IslandTitleFormatter.displayTitle(for: custom, surface: .collapsed) == "MyBot · staging")
        #expect(IslandTitleFormatter.displayTitle(for: custom, surface: .expanded) == "MyBot · staging")
    }

    @Test func d62FiveStatesHCSpokeAlphaAndTimelineGuard() {
        #expect(PhaseIconSpec.d62RunningSpokeCount == 6)
        #expect(PhaseIconSpec.d62RunningMinSpokeAlpha(mode: .standardLight) == 0.30)
        #expect(PhaseIconSpec.d62RunningMinSpokeAlpha(mode: .hcLight) == 0.78)
        #expect(PhaseIconSpec.d62RunningMinSpokeAlpha(mode: .hcDark) == 0.78)
        #expect(PhaseIconSpec.d62CompactArcThreshold == 10.5)

        #expect(AgentPhaseKind.running.d62IconKind(compact: false) == .runningArc)
        #expect(AgentPhaseKind.waiting.d62IconKind(compact: false) == .waitingDots)
        #expect(AgentPhaseKind.waitingApproval.d62IconKind(compact: false) == .waitingApprovalSonar)
        #expect(AgentPhaseKind.waitingApproval.d62IconKind(compact: true) == .waitingCompact)
        #expect(AgentPhaseKind.completed.d62IconKind(compact: false) == .completedCheck)
        #expect(AgentPhaseKind.error.d62IconKind(compact: false) == .errorCross)

        #expect(PhaseAnimatedIndicatorView.shouldMountTimeline(phase: .running, reduceMotion: false))
        #expect(PhaseAnimatedIndicatorView.shouldMountTimeline(phase: .waitingApproval, reduceMotion: false))
        #expect(!PhaseAnimatedIndicatorView.shouldMountTimeline(phase: .waiting, reduceMotion: false))
        #expect(!PhaseAnimatedIndicatorView.shouldMountTimeline(phase: .completed, reduceMotion: false))
        #expect(!PhaseAnimatedIndicatorView.shouldMountTimeline(phase: .error, reduceMotion: false))
        #expect(!PhaseAnimatedIndicatorView.shouldMountTimeline(phase: .running, reduceMotion: true))
        #expect(!PhaseAnimatedIndicatorView.shouldMountTimeline(phase: .waitingApproval, reduceMotion: true))

        let waitLight = PhaseIconSpec.waitingCapsuleStyle(for: .standardLight)
        #expect(waitLight.foreground == RGBA(hex: "#47505E"))
        #expect(waitLight.effectiveBackground == RGBA(hex: "#ECEDEF"))
        let waitIsland = PhaseIconSpec.waitingCapsuleStyle(for: .standardDark, islandSurface: true)
        #expect(waitIsland.foreground == RGBA(hex: "#BAC2D0"))
        #expect(waitIsland.effectiveBackground == RGBA(hex: "#252936"))
    }

    @Test func indigoRemotePillAndFullWidthColonTooltip() {
        #expect(RemotePillMetrics.label == "远程")
        #expect(RemotePillMetrics.mainWidth == 35)
        #expect(RemotePillMetrics.mainHeight == 16)
        #expect(RemotePillMetrics.surfaceWidth == 34)
        #expect(RemotePillMetrics.surfaceHeight == 15)
        #expect(RemotePillMetrics.fontSize == 10)

        let hcDark = RemotePillColors.forMain(isDark: true, isHC: true)
        #expect(hcDark.foreground == RGBA(hex: "#D8DEFF"))
        #expect(hcDark.background == RGBA(hex: "#272B4A"))
        #expect(hcDark.border == RGBA(hex: "#8E94A4"))
        #expect(hcDark.foreground.contrastRatio(against: hcDark.background) >= 10.3)

        let hcLight = RemotePillColors.forMain(isDark: false, isHC: true)
        #expect(hcLight.border == RGBA(hex: "#5E626E"))

        let tip = RemotePillMetrics.tooltipLine(host: "MacBook-Air")
        #expect(tip == "远程主机：MacBook-Air")
        #expect(tip.contains("\u{FF1A}") && !tip.contains(":"))
        #expect(RemotePillMetrics.normalizedHost("   ") == nil)
        #expect(OpenClawBackingTokens.backingColor == RGBA(r255: 255, g255: 255, b255: 255, alpha: 0.35))
    }

    @MainActor
    @Test func settingsAgentsR12BInstalledCardAndManualUpdateContract() {
        #expect(AgentCatalogRegistry.allEntries.count == 21)
        #expect(AgentCatalogRegistry.localOnlyAgentIds.count == 7)
        #expect(SettingsAgentsInstalledView.installedRowHeight == 36)

        let scan = InstallScanSnapshotModel(
            ok: true,
            agents: [
                InstalledAgentRecordModel(agentId: "claude_code", displayName: "Claude Code", installed: true, running: true, detectedChannel: "CLI", primaryTrack: "cli", version: "1.2.3", versionSource: "cli", cliVersion: "1.2.3", desktopVersion: nil, binaryPath: nil, hookInstalled: false, hookSupported: true, hookupCliId: "claude"),
                InstalledAgentRecordModel(agentId: "antigravity", displayName: "Antigravity", installed: true, running: true, detectedChannel: "桌面", primaryTrack: "desktop", version: "2.0.0", versionSource: "app", cliVersion: nil, desktopVersion: "2.0.0", binaryPath: nil, hookInstalled: false, hookSupported: true, hookupCliId: nil),
                InstalledAgentRecordModel(agentId: "codex", displayName: "Codex", installed: true, running: false, detectedChannel: "CLI", primaryTrack: "cli", version: "0.40.0", versionSource: "cli", cliVersion: "0.40.0", desktopVersion: nil, binaryPath: nil, hookInstalled: false, hookSupported: false, hookupCliId: "codex")
            ],
            detectedHookupClis: ["claude", "codex"],
            spawnCount: 0, tierAUs: 100, tierBUs: 100, tierCUs: 100
        )
        let store = SettingsAgentsStore(runtime: nil, initialScan: scan)
        // Zero startup / idle update requests.
        #expect(store.updateCheckCallCount == 0)
        #expect(store.updateReport == nil)

        let (installed, uninstalled) = store.partitionCatalog()
        #expect(installed.count == 3)
        #expect(uninstalled.count == 18)

        // Step 1 excludes closed-source antigravity, zero `_`, zero `D-40`.
        let pending = store.pendingHookInstallTargets()
        #expect(pending == ["claude_code"])
        let confirm = store.makeHookConfirmSpec()
        #expect(confirm?.body.contains("Claude Code") == true)
        #expect(confirm?.body.contains("Antigravity") == false)
        #expect(confirm?.body.contains("_") == false)
        #expect(confirm?.body.contains("D-40") == false)

        // Step 2 footer label & Hookup pre-selection.
        #expect(store.step2FooterLabel() == "一键带入 9-CLI 接入 (2)")
        let hookup = HookupStore(runtime: nil, previewMode: false)
        var switchedTo: [String] = []
        #expect(store.bringDetectedClisToHookup(hookupStore: hookup, onSwitchToHookup: { switchedTo = $0 }))
        #expect(switchedTo == ["claude", "codex"])
        #expect(hookup.selectedIds == Set(["claude", "codex"]))

        // Manual click uses `forceRefresh: false`.
        store.checkUpdatesManual(forceRefresh: false)
        #expect(store.updateCheckCallCount == 1)
        #expect(store.lastUpdateCheckForceRefresh == false)

        // Honest offline / check_failed + LocalOnly.
        store.updateReport = AgentUpdateReportModel(
            ok: true, checkedAtSecs: 1000, httpRequestsSent: 0,
            results: [
                AgentUpdateResultModel(agentId: "claude_code", status: "update_available", installedVersion: "1.2.3", latestVersion: "1.3.0", updateCommand: "npm i -g @anthropic-ai/claude-code@latest", releaseUrl: nil, fromCache: false, httpStatus: 200, errorReason: nil, checkedAtSecs: 1000),
                AgentUpdateResultModel(agentId: "codex", status: "offline", installedVersion: "0.40.0", latestVersion: nil, updateCommand: nil, releaseUrl: nil, fromCache: false, httpStatus: nil, errorReason: "timeout", checkedAtSecs: 1000)
            ]
        )
        let updBadge = store.resolveStatusBadge(for: "claude_code")
        #expect(updBadge?.label == "有更新 v1.3.0")
        #expect(updBadge?.kind == .amberUpdate)
        #expect(updBadge?.clickable == true)

        let offBadge = store.resolveStatusBadge(for: "codex")
        #expect(offBadge?.label == "离线")
        #expect(offBadge?.kind == .honestFailure)
        #expect(offBadge?.label != "已是最新")

        #expect(store.resolveStatusBadge(for: "antigravity")?.label == "仅本地")

        var copied = ""
        #expect(store.performManualUpdateAction(for: "claude_code", copyHandler: { copied = $0 }, openURLHandler: { _ in false }))
        #expect(copied == "npm i -g @anthropic-ai/claude-code@latest")

        #expect(store.sanitizeErrorZh("D-40 foo_bar os error Access is denied") == "安装 L1 Hook 失败，已执行回滚。")
    }
}
