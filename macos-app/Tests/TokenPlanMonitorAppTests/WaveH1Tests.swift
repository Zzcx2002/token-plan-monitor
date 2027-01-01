import AppKit
import Foundation
import Testing
@testable import TokenPlanMonitorApp

@MainActor
@Suite(.serialized) struct WaveH1Tests {
    private func makeTempDir(_ tag: String) -> URL {
        let url = FileManager.default.temporaryDirectory
            .appendingPathComponent("tpm-h1-\(tag)-\(UUID().uuidString)", isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func enableMock() {
        setenv("TPM_TEST_NO_ACTIVATE", "1", 1)
        setenv("TPM_MOCK_VAULT", "1", 1)
    }

    @Test func cliRouterAndInstanceLockOutcomes() {
        #expect(AppCLIRouter.classify(arguments: ["TokenPlanMonitor", "agent-hook", "--agent", "claude_code"]) == .agentHook(args: ["--agent", "claude_code"]))
        #expect(AppCLIRouter.classify(arguments: ["TokenPlanMonitor", "--self-check"]) == .selfCheck(skipVault: false))
        #expect(AppCLIRouter.classify(arguments: ["TokenPlanMonitor", "--self-check", "--skip-vault"]) == .selfCheck(skipVault: true))
        #expect(AppCLIRouter.classify(arguments: ["TokenPlanMonitor", "--export-previews-m2", "/tmp/out"]) == .exportPreviews)
        #expect(AppCLIRouter.classify(arguments: ["TokenPlanMonitor"]) == .gui)

        #expect(!AppCLIRouter.shouldAcquireInstanceLock(arguments: ["TPM", "agent-hook"], env: [:]))
        #expect(!AppCLIRouter.shouldAcquireInstanceLock(arguments: ["TPM", "--self-check"], env: [:]))
        #expect(!AppCLIRouter.shouldAcquireInstanceLock(arguments: ["TPM", "--export-previews-m2", "/tmp"], env: [:]))
        #expect(!AppCLIRouter.shouldAcquireInstanceLock(arguments: ["TPM"], env: ["TPM_SKIP_INSTANCE_LOCK": "1"]))
        #expect(AppCLIRouter.shouldAcquireInstanceLock(arguments: ["TPM"], env: [:]))

        #expect(AppCLIRouter.parseInstanceLockResponse(["ok": true, "acquired": true]) == .acquired)
        #expect(AppCLIRouter.parseInstanceLockResponse(["ok": true, "acquired": false]) == .alreadyRunning)
        if case .error = AppCLIRouter.parseInstanceLockResponse(["ok": false, "error_zh": "异常"]) {
            #expect(true)
        } else {
            Issue.record("expected .error outcome")
        }
    }

    @Test func unsavedPlaceholderAndBannerColorTokens() {
        let unsaved = VaultUXTokens.displayPlaceholder(saved: false, unsavedPlaceholder: "sk-sp-...", width: 420)
        #expect(unsaved == "sk-sp-...")
        #expect(!unsaved.contains("已安全保存"))

        let saved = VaultUXTokens.displayPlaceholder(saved: true, unsavedPlaceholder: "sk-sp-...", width: 420)
        #expect(saved == "已安全保存（留空保持不变，输入新密钥将覆盖）")

        #expect(VaultUXTokens.unsavedPlaceholderStyle(for: .standardLight).foreground == RGBA(hex: "#525D70"))
        #expect(VaultUXTokens.unsavedPlaceholderStyle(for: .standardDark).foreground == RGBA(hex: "#9AA3B5"))
        #expect(VaultUXTokens.unsavedPlaceholderStyle(for: .hcLight).foreground == RGBA(hex: "#353840"))
        #expect(VaultUXTokens.unsavedPlaceholderStyle(for: .hcDark).foreground == RGBA(hex: "#CBD2DF"))

        #expect(HookupBannerTokens.keyPoolHint(for: .standardLight).foreground == RGBA(hex: "#1E3A8A"))
        #expect(HookupBannerTokens.keyPoolHint(for: .standardDark).foreground == RGBA(hex: "#BFDBFE"))
        #expect(HookupBannerTokens.keyPoolHint(for: .hcLight).border != nil)
        #expect(HookupBannerTokens.keyPoolHint(for: .hcDark).border != nil)

        #expect(HookupBannerTokens.probeAuthBlock(for: .standardLight).foreground == RGBA(hex: "#B91C1C"))
        #expect(HookupBannerTokens.probeAuthBlock(for: .standardDark).foreground == RGBA(hex: "#FCA5A5"))
        #expect(HookupBannerTokens.probeAuthBlock(for: .hcLight).border != nil)
        #expect(HookupBannerTokens.probeAuthBlock(for: .hcDark).border != nil)

        #expect(HookupBannerTokens.diffAddedLine(for: .standardLight).background == RGBA(hex: "#ECFDF5"))
        #expect(HookupBannerTokens.diffNeutralLine(for: .hcDark).background == RGBA(hex: "#121316"))
    }

    @Test func settingsVaultIsolationAndLiveCrudPersistence() throws {
        enableMock()
        let dataDir = makeTempDir("settings")
        defer { try? FileManager.default.removeItem(at: dataDir) }
        guard let runtime = FFIBridge.Runtime(dataDir: dataDir.path) else {
            Issue.record("runtime allocation failed")
            return
        }
        defer { runtime.freeHandle() }

        let vm = SettingsLiveViewModel()
        vm.selectedPlanAccountId = "plan_a"
        vm.selectedMeteredAccountId = "metered_a"
        let planCtrl = vm.activePlanControlVault()
        let planInf = vm.activePlanInferenceVault()
        let metered = vm.activeMeteredVault()
        #expect(planCtrl !== planInf)
        #expect(planInf !== metered)
        #expect(planCtrl !== metered)
        #expect(vm.planQuotaText(snapshot: nil) == "—")
        #expect(vm.planUpdatedText(snapshot: nil) == "—")
        #expect(vm.meteredBalanceText(snapshot: nil) == "—")
        #expect(vm.meteredTodayCostText(snapshot: nil) == "—")

        vm.planProvider = "volcengine"
        vm.planScope = "coding_plan"
        vm.planRegion = "cn-beijing"
        vm.planLabel = "主账号"
        vm.planTierOverrideInput = "Max"
        #expect(vm.savePlanAccount(runtime: runtime, snapshot: nil))

        vm.newMeteredAccountId = "payg_1"
        vm.meteredProvider = "openai_compatible"
        vm.meteredLabel = "方舟按量"
        vm.meteredBaseUrl = "https://ark.cn-beijing.volces.com/api/v3"
        #expect(vm.saveMeteredAccount(runtime: runtime))

        vm.updateShowOfflineBadge(false, runtime: runtime)
        vm.updateReduceMotionInApp(true, runtime: runtime)
        vm.updateProxyAutoStart(true, runtime: runtime, snapshot: nil)

        let snapJSON = try runtime.snapshotJSON()
        let snap = FFIModelAdapter.snapshot(fromJSON: snapJSON)
        #expect(snap?.appearanceShowOfflineBadge == false)
        #expect(snap?.appearanceReduceMotionInApp == true)
        #expect(snap?.meteredPrefs?.proxy.enabled == true)
        #expect(snap?.configSettings?.accounts.first?.planTierOverride == "Max")

        // Delete plan & metered accounts cleanly.
        vm.selectedPlanAccountId = "plan_a"
        #expect(vm.deleteSelectedPlanAccount(runtime: runtime))
        vm.selectedMeteredAccountId = "payg_1"
        #expect(vm.deleteSelectedMeteredAccount(runtime: runtime))
    }

    @Test func hookupProbeGateAtomicResetDiffRedactionAndZCodeFullBatch() throws {
        enableMock()
        let dataDir = makeTempDir("hookup-h1")
        let home = makeTempDir("hookup-h1-home")
        defer {
            try? FileManager.default.removeItem(at: dataDir)
            try? FileManager.default.removeItem(at: home)
        }
        guard let runtime = FFIBridge.Runtime(dataDir: dataDir.path) else {
            Issue.record("runtime allocation failed")
            return
        }
        defer { runtime.freeHandle() }

        let store = HookupStore(runtime: runtime, homeDirectory: home)
        #expect(store.resolveContext())
        #expect(store.resolvedTargets.count == 9)

        store.planScope = "agent_plan"
        store.isTeam = true
        store.apiMode = "custom"
        store.updateProvider("bailian")
        #expect(store.provider == "bailian")
        #expect(store.planScope == "coding_plan")
        #expect(store.isTeam == false)
        #expect(store.apiMode != "custom")
        #expect(store.accountId == "default_bailian")

        // Blocked URL via hookup_probe_auth -> 0 B touched
        store.baseUrl = "https://ark.cn-beijing.volces.com/api/v3"
        store.keyVault.setDraft("sk-sp-canary-secret-123456")
        #expect(store.runProbeAuth() == false)
        #expect(store.probeAuthResult?.isBlockingFailure == true)
        let probeMsg = store.probeAuthResult?.messageZh ?? ""
        #expect(!probeMsg.contains("sk-sp-canary-secret-123456"))

        // Diff redaction + planId==nil write block + 3-disclosure text
        store.planId = nil
        #expect(!store.canWriteBatch)
        #expect(!store.applyBatch())
        let diffs = HookupStore.buildDiffLines(from: [[
            "cli_target": "claude",
            "resolved_path": home.appendingPathComponent(".claude/settings.json").path,
            "will_create": false,
            "old_model": "old-m",
            "new_model": "new-m",
            "normalized_base_url": "https://coding.dashscope.aliyuncs.com/apps/anthropic",
            "masked_key": "sk-sp•••9f0e"
        ]], home: home)
        #expect(diffs.contains { $0.text.contains("****9f0e") })
        let summary = store.confirmationSummary(for: .apply)
        #expect(summary.message.contains("受影响 CLI 数量"))
        #expect(summary.message.contains("已脱敏"))
        #expect(summary.message.contains("备份策略"))

        // Full-batch ZCode block
        store.zcodeRunning = true
        store.selectedIds = ["claude", "zcode"]
        #expect(store.isFullBatchBlockedByZCode)
        #expect(!store.previewBatch())
        #expect(store.lastError == HookupNotices.zcodeBlockMessage)
    }

    @Test func customAgentsPreserveSlugLabelAndExtra() throws {
        let extraRaw = try JSONSerialization.data(
            withJSONObject: ["agent_id": "custom:my-tool", "label": "My Tool Label", "pattern": "mytool", "icon": "custom_x"]
        )
        let existing = [
            CustomAgentConfigModel(agentId: "custom:my-tool", label: "My Tool Label", pattern: "mytool", rawDictionaryData: extraRaw)
        ]
        let out = FFIBridge.Runtime.reconcileCustomSpecs(keywords: "mytool, Brand New", existing: existing)
        #expect(out.count == 2)
        #expect((out[0]["agent_id"] as? String) == "custom:my-tool")
        #expect((out[0]["label"] as? String) == "My Tool Label")
        #expect((out[0]["icon"] as? String) == "custom_x")
        #expect((out[1]["agent_id"] as? String) == "custom:brand-new")
    }

    @Test func menusBundleIdClearConfirmAndDeterministicClock() throws {
        let target = NSObject()
        let built = AppMenuBuilder.buildMainMenu(
            target: target,
            openSettingsAction: #selector(NSObject.description),
            showMainWindowAction: #selector(NSObject.description),
            toggleSidebarAction: #selector(NSObject.description)
        )
        let titles = built.mainMenu.items.compactMap { $0.submenu?.title }
        #expect(titles.contains("Token Plan Monitor"))
        #expect(titles.contains("文件"))
        #expect(titles.contains("编辑"))
        #expect(titles.contains("显示"))
        #expect(titles.contains("窗口"))

        let macosAppDir = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        let buildScript = try String(contentsOf: macosAppDir.appendingPathComponent("scripts/build_dev_app.sh"), encoding: .utf8)
        #expect(buildScript.contains("com.zzcx2002.tokenplanmonitor"))
        #expect(!buildScript.contains("com.tokenplanmonitor.macos"))

        let vaultSrc = try String(contentsOf: macosAppDir.appendingPathComponent("Sources/TokenPlanMonitorApp/SettingsVaultComponents.swift"), encoding: .utf8)
        #expect(vaultSrc.contains(".accessibilityElement(children: .contain)"))
        #expect(!vaultSrc.contains("ClearConfirmBar") || !vaultSrc.contains(".accessibilityElement(children: .combine)"))
        #expect(vaultSrc.contains("Button(role: .cancel"))
        #expect(vaultSrc.contains("Button(role: .destructive"))

        let settingsSrc = try String(contentsOf: macosAppDir.appendingPathComponent("Sources/TokenPlanMonitorApp/SettingsView.swift"), encoding: .utf8)
        for forbidden in ["3.42 / 5.00", "2026-12-30 09:30", "¥ 48.60", "¥ 1.28"] {
            #expect(!settingsSrc.contains(forbidden))
        }

        let tokensSrc = try String(contentsOf: macosAppDir.appendingPathComponent("Sources/TokenPlanMonitorApp/BentoTokensViews.swift"), encoding: .utf8)
        #expect(!tokensSrc.contains("0.16"))
        #expect(!tokensSrc.contains("0.06"))
        #expect(!tokensSrc.contains("0.78"))

        let compactSrc = try String(contentsOf: macosAppDir.appendingPathComponent("Sources/TokenPlanMonitorApp/CompactDetailsView.swift"), encoding: .utf8)
        #expect(compactSrc.contains("showResetPending: window.resetPending"))

        let isoA = PreviewDeterministicClock.withFixedClock { PreviewDeterministicClock.iso8601String() }
        let isoB = PreviewDeterministicClock.withFixedClock { PreviewDeterministicClock.iso8601String() }
        #expect(isoA == isoB)
        #expect(PreviewExporterH1.expectedFileNames.count == 6)
    }

    @Test func commit5PlanScopeHydrationEnvKeyResetRollbackAndPreviewHonesty() throws {
        // P1-MAC-01 / HIGH-1: all 3 provider scope matrices.
        #expect(HookupTargets.availablePlanScopes(for: "volcengine").map(\.slug) == [
            "coding_plan", "coding_plan_team", "agent_plan", "agent_plan_team"
        ])
        #expect(HookupTargets.availablePlanScopes(for: "bailian").map(\.slug) == [
            "coding_plan", "token_plan"
        ])
        #expect(HookupTargets.availablePlanScopes(for: "xiaomi_mimo").map(\.slug) == [
            "token_plan"
        ])

        let cfg = ConfigSettingsModel(
            provider: "bailian",
            region: "cn-beijing",
            refreshMinutes: 15,
            alert: AlertSettingsModel(enabled: true, thresholdPercent: 10, notifyOnReset: false),
            accounts: [
                PlanAccountConfigModel(
                    accountId: "bailian_tp_1",
                    provider: "bailian",
                    region: "cn-beijing",
                    label: "百炼 Token",
                    enabled: true,
                    planScope: "token_plan",
                    planTierOverride: nil
                )
            ],
            activeTargetId: "claude",
            overviewMode: "all",
            rawDictionaryData: nil
        )
        let snap = DashboardSnapshot(
            planName: "百炼",
            provider: "bailian",
            offline: false,
            updatedAt: "",
            quotaUsed: 0,
            quotaTotal: 0,
            tokens: .zero,
            history: [],
            agents: [],
            models: [],
            configSettings: cfg
        )
        let store = HookupStore(runtime: nil)
        store.hydrateFromSnapshot(snap)
        #expect(store.provider == "bailian")
        #expect(store.accountId == "bailian_tp_1")
        #expect(store.planScope == "token_plan")
        #expect(store.accountPlanScope == "token_plan")

        // Atomic updatePlanScope reset.
        store.planId = "stale-plan"
        store.diffLines = [HookupDiffLineModel(id: 0, kind: .added, text: "+ stale")]
        store.updatePlanScope("coding_plan")
        #expect(store.planScope == "coding_plan")
        #expect(store.planId == nil)
        #expect(store.diffLines.isEmpty)
        #expect(store.keyPlaceholder == "sk-sp-...")

        // P2-03: updateProvider clears envKey.
        store.envKey = "DASHSCOPE_API_KEY"
        store.updateProvider("volcengine")
        #expect(store.envKey.isEmpty)
        store.updatePlanScope("agent_plan_team")
        #expect(store.isTeam)
        #expect(store.baseUrl.contains("/api/plan"))

        // P2-02: rollback disclosure carries concrete count and redacted paths.
        store.lastAppliedTargets = ["claude", "openclaw"]
        store.lastAppliedPaths = ["~/.claude/settings.json", "~/.openclaw/agents/main/agent/models.json"]
        let rollback = store.confirmationSummary(for: .rollback)
        #expect(rollback.message.contains("2 个"))
        #expect(rollback.message.contains("~/.claude/settings.json"))
        #expect(rollback.message.contains("~/.openclaw/agents/main/agent/models.json"))

        // HIGH-2 & MEDIUM-2: preview honesty & OpenClaw main agent paths.
        #expect(PreviewExporterH1.sampleSettingsSnapshot().updatedAt.isEmpty)
        let diffText = PreviewExporterH1.sampleHookupDiffLines().map(\.text).joined(separator: "\n")
        #expect(diffText.contains("agents/main/agent/auth-profiles.json"))
        #expect(diffText.contains("agents/main/agent/models.json"))
        #expect(!diffText.contains("openclaw.json"))
        let confirmText = PreviewExporterH1.sampleConfirmDisclosure().message
        #expect(confirmText.contains("agents/main/agent/{auth-profiles.json,models.json}"))
        #expect(!confirmText.contains("openclaw.json"))

        // P2-01 & LOW-2 source contracts.
        let macosAppDir = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        let compSrc = try String(contentsOf: macosAppDir.appendingPathComponent("Sources/TokenPlanMonitorApp/Components.swift"), encoding: .utf8)
        #expect(compSrc.components(separatedBy: "@Environment(\\.isEnabled)").count - 1 >= 2)
        let vaultSrc = try String(contentsOf: macosAppDir.appendingPathComponent("Sources/TokenPlanMonitorApp/SettingsVaultComponents.swift"), encoding: .utf8)
        #expect(vaultSrc.contains("tokens.hasBorder ? tokens.text.color : Color.clear"))
        #expect(!vaultSrc.contains("opacity(0.65)"))
        let settingsSrc = try String(contentsOf: macosAppDir.appendingPathComponent("Sources/TokenPlanMonitorApp/SettingsView.swift"), encoding: .utf8)
        #expect(!settingsSrc.contains("isOn: .constant(true)"))
        #expect(settingsSrc.contains("已启用（系统策略）"))
        let expSrc = try String(contentsOf: macosAppDir.appendingPathComponent("Sources/TokenPlanMonitorApp/PreviewExporterH1.swift"), encoding: .utf8)
        #expect(!expSrc.contains("2026-12-30 09:30"))
    }
}
