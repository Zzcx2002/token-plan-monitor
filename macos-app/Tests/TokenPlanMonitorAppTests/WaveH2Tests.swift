import AppKit
import CryptoKit
import SwiftUI
import Testing
@testable import TokenPlanMonitorApp

@MainActor
@Suite struct WaveH2Tests {
    @Test func eGlassAppIconAssetsLoadAll14AndMenuBarIsCleanTemplate() {
        #expect(AppIconAssets.allPNGFileNames.count == 14)
        for name in AppIconAssets.allPNGFileNames {
            let img = AppIconAssets.image(named: name)
            #expect(img != nil, "missing app_icons/\(name)")
        }
        let icon18 = AppIconAssets.menuBarTemplateIcon18()
        #expect(icon18.isTemplate)
        #expect(abs(icon18.size.width - 18) < 0.01)
        #expect(abs(icon18.size.height - 18) < 0.01)
        let rep18 = icon18.representations.compactMap { $0 as? NSBitmapImageRep }.first
        #expect(rep18?.pixelsWide == 36)
        #expect(rep18?.pixelsHigh == 36)

        let icon16 = AppIconAssets.menuBarTemplateIcon16()
        #expect(icon16.isTemplate)
        #expect(AppIconAssets.menuBarMonoDarkImage() != nil)
        #expect(AppIconAssets.appIconImage(dark: false, small16: true) != nil)
        #expect(AppIconAssets.appIconImage(dark: true, small16: true) != nil)
        #expect(AppIconAssets.appIconImage(dark: false, small16: false) != nil)
        #expect(AppIconAssets.appIconImage(dark: true, small16: false) != nil)
    }

    @Test func hig12MenuBarDualSurfaceColorsAndMenuLabels() {
        let lightBg = RGBA(hex: "#F5F5F7")
        let darkBg = RGBA(hex: "#1C1C1E")
        let states: [MenuBarStatusState] = [.ok, .warning, .error, .active, .muted]
        for st in states {
            let lCol = MenuBarStatusColor.color(for: st, isDark: false)
            let dCol = MenuBarStatusColor.color(for: st, isDark: true)
            let lRgba = RGBA(red: Double(lCol.redComponent), green: Double(lCol.greenComponent), blue: Double(lCol.blueComponent))
            let dRgba = RGBA(red: Double(dCol.redComponent), green: Double(dCol.greenComponent), blue: Double(dCol.blueComponent))
            #expect(lRgba.contrastRatio(against: lightBg) >= 3.0, "light \(st)")
            #expect(dRgba.contrastRatio(against: darkBg) >= 3.0, "dark \(st)")
        }
        #expect(MenuBarStatusColor.color(for: .error, isDark: false) == NSColor(srgbRed: 0xC8 / 255.0, green: 0x1E / 255.0, blue: 0x1E / 255.0, alpha: 1))
        #expect(MenuBarStatusColor.color(for: .error, isDark: true) == NSColor(srgbRed: 0xFF / 255.0, green: 0x69 / 255.0, blue: 0x61 / 255.0, alpha: 1))

        let tray = MenuBarStatusItemController(snapshot: .empty, noTray: true)
        let menu = tray.buildMenu()
        #expect(menu.items.contains(where: { $0.title == "设置…" && $0.keyEquivalent == "," }))
        #expect(menu.items.contains(where: { $0.title == "退出" && $0.keyEquivalent == "q" }))

        let emptySummary = MenuBarStatusItemController.statusSummary(for: .empty)
        #expect(emptySummary.contains("Token Plan Monitor"))
        #expect(emptySummary.contains("离线（无缓存）"))
        let onlineSnap = DashboardSnapshot(
            planName: "Agent Plan", provider: "volcengine", offline: false, updatedAt: "2026-12-30 09:30",
            quotaUsed: 1, quotaTotal: 5, tokens: .zero, history: [], agents: [], models: []
        )
        let okSummary = MenuBarStatusItemController.statusSummary(for: onlineSnap)
        #expect(okSummary.contains("正常"))
    }

    @Test func hig08PinnedExpandedStaysPinnedOnMouseExit() async throws {
        let mba = ScreenNotchMetrics(hasNotch: true, notchWidth: 179, notchHeight: 32, screenFrame: CGRect(x: 0, y: 0, width: 1470, height: 956))
        let machine = IslandStateMachine(snapshot: .empty, notchMetrics: mba, expandDelay: 0.02, collapseDelay: 0.04)
        machine.handleClickToggle()
        #expect(machine.visualState == .expanded)
        #expect(machine.isPinnedExpanded)

        machine.handleMouseExited()
        try await Task.sleep(nanoseconds: 100_000_000)
        #expect(machine.visualState == .expanded, "pinned expanded must NOT collapse on mouse exit")
        #expect(machine.isPinnedExpanded)

        machine.handleClickToggle()
        #expect(machine.visualState == .dormant)
        #expect(!machine.isPinnedExpanded)

        machine.handleClickToggle()
        #expect(machine.isPinnedExpanded)
        machine.collapseImmediately()
        #expect(!machine.isPinnedExpanded)
        #expect(machine.visualState == .dormant)
    }

    @Test func hig11AndHig18ExactTokensAndContrast() {
        #expect(SemanticTokens.toolbarSlashColor(for: .standardLight) == RGBA(hex: "#525D70"))
        #expect(SemanticTokens.toolbarSlashColor(for: .standardDark) == RGBA(hex: "#ABB6C9"))
        #expect(SemanticTokens.toolbarSlashColor(for: .hcLight) == RGBA(hex: "#353840"))
        #expect(SemanticTokens.toolbarSlashColor(for: .hcDark) == RGBA(hex: "#CFD6E4"))

        #expect(DesignTokens.tokens(for: .hcLight).cardBorder == RGBA(hex: "#5E626E"))
        #expect(DesignTokens.tokens(for: .hcDark).cardBorder == RGBA(hex: "#8E94A4"))
        #expect(DesignTokens.tokens(for: .standardLight).progressTrack == RGBA(hex: "#8A92A3"))
        #expect(DesignTokens.tokens(for: .standardDark).progressTrack == RGBA(hex: "#6E7687"))
        #expect(DesignTokens.tokens(for: .hcLight).progressTrack == RGBA(hex: "#5E626E"))
        #expect(DesignTokens.tokens(for: .hcDark).progressTrack == RGBA(hex: "#8E94A4"))

        #expect(ResolvedTheme.fixed(.hcLight).botBadge.foreground == RGBA(hex: "#064E49"))
        #expect(ResolvedTheme.fixed(.hcLight).botBadge.effectiveBackground == RGBA(hex: "#DDF3F1"))
        #expect(ResolvedTheme.fixed(.hcDark).botBadge.foreground == RGBA(hex: "#7CF4FF"))
        #expect(ResolvedTheme.fixed(.hcDark).botBadge.effectiveBackground == RGBA(hex: "#0F2A2E"))
        #expect(ResolvedTheme.fixed(.hcLight).offlinePill.foreground == RGBA(hex: "#6B2F04"))
        #expect(ResolvedTheme.fixed(.hcLight).offlinePill.effectiveBackground == RGBA(hex: "#FEF3C7"))
        #expect(ResolvedTheme.fixed(.hcDark).offlinePill.foreground == RGBA(hex: "#FFD27D"))
        #expect(ResolvedTheme.fixed(.hcDark).offlinePill.effectiveBackground == RGBA(hex: "#2A1E08"))

        #expect(SchemeAPalette.hcLight.error == RGBA(hex: "#8C101E"))
        #expect(BentoHeatmapStats.uncollectedStroke(isDark: false, isHighContrast: false) == RGBA(hex: "#8A92A3"))
        #expect(BentoHeatmapStats.uncollectedStroke(isDark: true, isHighContrast: false) == RGBA(hex: "#6E7687"))
        #expect(BentoHeatmapStats.uncollectedStroke(isDark: false, isHighContrast: true) == RGBA(hex: "#5E626E"))
        #expect(BentoHeatmapStats.uncollectedStroke(isDark: true, isHighContrast: true) == RGBA(hex: "#9AA0B0"))

        #expect(R10DTokens.islandElapsedInactive(highContrast: true) == RGBA(hex: "#B8C0CE"))
        #expect(R10DTokens.islandStatusError(highContrast: true) == RGBA(hex: "#FF9B95"))
        #expect(R10DTokens.islandFooterHairline(highContrast: true) == RGBA(hex: "#8E94A4"))
        #expect(OpenClawBackingTokens.backingColor(highContrast: true) == RGBA(hex: "#858A96"))

        let darkTokens = DesignTokens.tokens(for: .standardDark)
        let hcDarkTokens = DesignTokens.tokens(for: .hcDark)
        #expect(darkTokens.hudSlot == RGBA(hex: "#1A1D24"))
        #expect(darkTokens.hudSlot.relativeLuminance() < darkTokens.card.relativeLuminance())
        #expect(hcDarkTokens.hudSlot == RGBA(hex: "#15161B"))
        #expect(hcDarkTokens.hudSlot.relativeLuminance() < hcDarkTokens.card.relativeLuminance())
        #expect(DesktopCardMetrics.height >= 116)
    }

    @Test func hig17HonestOfflineLabelWithoutCache() {
        let emptyOffline = DashboardSnapshot(
            planName: "Agent Plan", provider: "volcengine", offline: true, updatedAt: "",
            quotaUsed: 0, quotaTotal: 0, tokens: .zero, history: [], agents: [], models: []
        )
        #expect(!emptyOffline.hasCachedQuotaData)
        #expect(emptyOffline.cachePillLabel == "离线（无缓存）")
        #expect(emptyOffline.desktopCacheLabel == "离线（无缓存）")
        #expect(emptyOffline.staleDetail.contains("无可用缓存"))

        let cachedOffline = DashboardSnapshot(
            planName: "Agent Plan", provider: "volcengine", offline: true, updatedAt: "2026-12-30 09:30",
            quotaUsed: 2.0, quotaTotal: 5.0, tokens: TokenTotals(input: 10, output: 5, cacheRead: 2),
            history: [], agents: [], models: []
        )
        #expect(cachedOffline.hasCachedQuotaData)
        #expect(cachedOffline.cachePillLabel == "缓存")
        #expect(cachedOffline.desktopCacheLabel.hasPrefix("缓存 · "))
    }

    @Test func h1CarryOversAndClosedIDECatalog() {
        let blocked = PreviewM2Fixtures.hookupBlockedSnapshot()
        #expect(!(blocked.configSettings?.accounts.isEmpty ?? true))

        let store = HookupStore(runtime: nil, previewMode: false)
        store.hydrateFromSnapshot(blocked)
        #expect(store.provider == "bailian")
        // Switch to unconfigured provider (xiaomi_mimo) and ensure background snapshot does not overwrite it.
        store.updateProvider("xiaomi_mimo")
        #expect(store.provider == "xiaomi_mimo")
        store.hydrateFromSnapshot(blocked)
        #expect(store.provider == "xiaomi_mimo", "P2-MAC-02 must preserve manual unconfigured provider")

        store.updateProvider("bailian")
        store.envKey = "CUSTOM_API_KEY"
        store.updatePlanScope("token_plan")
        #expect(store.envKey.isEmpty, "P2-MAC-03 must clear envKey on planScope change")

        #expect(HookupClosedIDECatalog.displayName(for: "cursor") == "Cursor")
        let guidance = HookupClosedIDECatalog.guidanceText(
            for: "cursor", provider: "bailian", planScope: "coding_plan",
            baseUrl: "https://coding.dashscope.aliyuncs.com/apps/anthropic",
            model: "qwen3-coder-plus", keyPlaceholder: "sk-sp-..."
        )
        #expect(guidance.contains("Cursor"))
        #expect(guidance.contains("coding.dashscope.aliyuncs.com"))
    }

    @Test func m7BailianPrefsAndD4P113HonestErrorsOverFFI() throws {
        let tmp = FileManager.default.temporaryDirectory
            .appendingPathComponent("tpm-h2-m7-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: tmp) }
        setenv("TPM_MOCK_VAULT", "1", 1)

        guard let runtime = FFIBridge.Runtime(dataDir: tmp.path) else {
            Issue.record("runtime allocation failed")
            return
        }
        defer { runtime.freeHandle() }

        let getResp = HookupPayloadBuilder.parseHookupPrefs(
            runtime.dispatchJSON(HookupPayloadBuilder.hookupPrefsGetCommand())
        )
        #expect(getResp.ok)
        #expect(getResp.bailianCodingEndpoint == "cn")
        #expect(getResp.quotaRegionHintZh.contains("北京"))

        let setResp = HookupPayloadBuilder.parseHookupPrefs(
            runtime.dispatchJSON(HookupPayloadBuilder.hookupPrefsSetCommand(bailianCodingEndpoint: "intl"))
        )
        #expect(setResp.ok)
        #expect(setResp.bailianCodingEndpoint == "intl")

        let ctxResp = runtime.dispatchJSON(HookupPayloadBuilder.resolveContextCommand(
            provider: "bailian", planScope: "coding_plan", cliTargets: ["claude"],
            homeOverride: tmp.path, bailianCodingEndpoint: "intl"
        ))
        let ctx = HookupPayloadBuilder.parseResolvedContext(ctxResp)
        #expect(ctx != nil)
        #expect(ctx?.bailianCodingEndpoint == "intl")
        #expect(ctx?.quotaRegionHintZh?.contains("北京") == true)
        #expect(ctx?.resolvedTargets.first?.baseUrl.contains("coding-intl.dashscope.aliyuncs.com") == true)

        // D4-P1-13 decoding on FFIModelAdapter.
        let sampleJSON = """
        {
          "abi_version": 2,
          "vault_error_zh": "钥匙串锁定",
          "prefs_warning_zh": "config.json 已损坏",
          "accounts": [{
            "id": "a1", "name": "Test", "brand_id": "bailian",
            "windows": [], "vault_saved": false, "vault_error_zh": "读取失败"
          }],
          "metered": {
            "enabled": true, "today_cost": "0", "month_cost": "0",
            "currency_symbol": "¥", "currency_code": "CNY", "today_tokens": 0,
            "vault_status": [{
              "account_id": "m1", "provider": "openai_compatible", "label": "按量1",
              "enabled": true, "vault_saved": false, "vault_error_zh": "按量凭据不可读"
            }]
          }
        }
        """
        let snap = FFIModelAdapter.snapshot(fromJSON: sampleJSON)
        #expect(snap?.vaultErrorZh == "钥匙串锁定")
        #expect(snap?.prefsWarningZh == "config.json 已损坏")
        #expect(snap?.accounts.first?.vaultErrorZh == "读取失败")
        #expect(snap?.metered?.vaultStatuses.first?.vaultErrorZh == "按量凭据不可读")
    }

    @Test func hig19SettingsTabCoordinatorSwitchesExistingWindow() {
        let controller = SettingsWindowController(selectedTab: .plan, runtime: nil, snapshot: .empty)
        #expect(controller.tabCoordinator.selectedTab == .plan)
        #expect(controller.window?.title == "设置 - 套餐")
        controller.selectTab(.agentMonitor)
        #expect(controller.tabCoordinator.selectedTab == .agentMonitor)
        #expect(controller.window?.title == "设置 - Agent 监控")
    }

    @Test func higHigh1PreviewAccountIdAndPickerFallback() {
        let blocked = PreviewM2Fixtures.hookupBlockedSnapshot()
        let store = HookupPage.makeInitialStore(
            snapshot: blocked,
            previewMode: true,
            previewForceZCodeRunning: true,
            previewProvider: "bailian",
            previewPlanScope: "coding_plan"
        )
        #expect(store.accountId == "bailian_coding_1")
        #expect(store.accountId != "default_bailian")

        let accounts = blocked.configSettings?.accounts ?? []
        let matchedOpts = HookupSourceSelectorsView.accountPickerOptions(
            configuredAccounts: accounts,
            selectedAccountId: "bailian_coding_1"
        )
        #expect(matchedOpts.contains(where: { $0.id == "bailian_coding_1" && $0.label == "百炼 Coding 个人 (bailian_coding_1)" }))
        #expect(!matchedOpts.contains(where: { $0.label == "未配置（默认模板）" }))

        let fallbackOpts = HookupSourceSelectorsView.accountPickerOptions(
            configuredAccounts: accounts,
            selectedAccountId: "default_xiaomi_mimo"
        )
        #expect(fallbackOpts.contains(where: { $0.id == "default_xiaomi_mimo" && $0.label == "未配置（默认模板）" }))
    }

    @Test func unixLockFileModeIs0600() throws {
        let tmp = FileManager.default.temporaryDirectory
            .appendingPathComponent("tpm-h2-lock-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: tmp) }
        setenv("TPM_MOCK_VAULT", "1", 1)

        guard let runtime = FFIBridge.Runtime(dataDir: tmp.path) else {
            Issue.record("runtime allocation failed")
            return
        }
        defer { runtime.freeHandle() }

        let lockResp = runtime.dispatchJSON(["cmd": "acquire_instance_lock"])
        #expect((lockResp["ok"] as? Bool) == true)
        let locksDir = tmp.appendingPathComponent("locks", isDirectory: true)
        let files = (try? FileManager.default.contentsOfDirectory(at: locksDir, includingPropertiesForKeys: nil)) ?? []
        let instanceLocks = files.filter { $0.lastPathComponent.hasPrefix("instance-") && $0.pathExtension == "lock" }
        #expect(!instanceLocks.isEmpty, "expected instance-*.lock file in \(locksDir.path)")
        for lockURL in instanceLocks {
            let attrs = try FileManager.default.attributesOfItem(atPath: lockURL.path)
            let perms = (attrs[.posixPermissions] as? NSNumber)?.intValue ?? 0
            #expect(perms & 0o777 == 0o600, "expected 0600 on \(lockURL.lastPathComponent), got \(String(perms, radix: 8))")
        }
    }
}
