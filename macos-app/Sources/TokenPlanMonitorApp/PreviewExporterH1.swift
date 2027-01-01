import AppKit
import CryptoKit
import SwiftUI

/// Exports the 6 Wave H1 diff-only verification PNGs with deterministic fixed clock (`D1-P1-07`).
@MainActor
enum PreviewExporterH1 {
    nonisolated static let expectedFileNames: [String] = [
        "h1_settings_live_plan_metered_light.png",
        "h1_settings_live_plan_metered_dark.png",
        "h1_tokens_empty_honest_dark.png",
        "h1_hookup_diff_confirm_zcode_light.png",
        "h1_hookup_diff_confirm_zcode_dark.png",
        "h1_clear_confirm_bar_hc_dark.png"
    ]

    static func sampleSettingsSnapshot() -> DashboardSnapshot {
        let cfg = ConfigSettingsModel(
            provider: "bailian",
            region: "cn-beijing",
            refreshMinutes: 15,
            alert: AlertSettingsModel(enabled: true, thresholdPercent: 10, notifyOnReset: false),
            accounts: [
                PlanAccountConfigModel(
                    accountId: "bailian_coding_1",
                    provider: "bailian",
                    region: "cn-beijing",
                    label: "百炼 Coding 个人",
                    enabled: true,
                    planScope: "coding_plan",
                    planTierOverride: "Pro"
                )
            ],
            activeTargetId: "claude",
            overviewMode: "all",
            rawDictionaryData: nil
        )
        let meteredPrefs = MeteredPrefsModel(
            schemaVersion: 1,
            accounts: [
                MeteredAccountConfigModel(
                    accountId: "volc_payg_1",
                    provider: "openai_compatible",
                    label: "方舟按量",
                    enabled: true,
                    region: "cn-beijing",
                    baseUrl: "https://ark.cn-beijing.volces.com/api/v3",
                    reusePlanCredentials: false,
                    currency: "CNY",
                    dailyBudget: "20",
                    monthlyBudget: "300",
                    balanceAlertThreshold: "10",
                    spike10mThreshold: nil,
                    proxyInjectKey: false,
                    refreshMinutes: 15,
                    allowUnauthenticatedPassthrough: true
                )
            ],
            proxy: MeteredProxyConfigModel(enabled: false, port: 18765, injectStreamUsage: true),
            logReader: MeteredLogReaderConfigModel(
                enabled: true, claudeEnabled: true, codexEnabled: true,
                antigravityEnabled: true, mimocodeEnabled: true, opencodeEnabled: true,
                hermesEnabled: true, openclawEnabled: true, orcaEnabled: true
            ),
            fx: FxConversionConfigModel(enabled: false, targetCurrency: "CNY", rates: [:]),
            alertEnabled: true,
            proxyRespectEnvProxy: true,
            rawDictionaryData: nil
        )
        let updatedAtOverride: String? = nil
        return DashboardSnapshot(
            planName: "百炼 Coding",
            provider: "bailian",
            offline: false,
            updatedAt: updatedAtOverride ?? "",
            quotaUsed: 0,
            quotaTotal: 0,
            tokens: .zero,
            history: [],
            agents: [],
            models: [],
            accounts: [],
            agentGroups: [],
            staleHint: nil,
            resetPending: false,
            metered: MeteredSummary(
                enabled: true,
                todayCost: "",
                monthCost: "",
                currencySymbol: "¥",
                currencyCode: "CNY",
                todayTokens: 0,
                liveTokS: 0,
                accounts: ["方舟按量"],
                accountDetails: [],
                vaultStatuses: []
            ),
            appearanceTheme: "system",
            abiVersion: FFIBridge.expectedABIVersion,
            configSettings: cfg,
            meteredPrefs: meteredPrefs
        )
    }

    static func sampleHookupDiffLines() -> [HookupDiffLineModel] {
        [
            HookupDiffLineModel(id: 0, kind: .neutral, text: "[claude] 更新 ~/.claude/settings.json"),
            HookupDiffLineModel(id: 1, kind: .neutral, text: "  - model = qwen3-coder-prev"),
            HookupDiffLineModel(id: 2, kind: .added, text: "  + model = qwen3-coder-plus"),
            HookupDiffLineModel(id: 3, kind: .added, text: "  + base_url = https://coding.dashscope.aliyuncs.com/apps/anthropic"),
            HookupDiffLineModel(id: 4, kind: .added, text: "  + api_key = ****9f0e"),
            HookupDiffLineModel(id: 5, kind: .neutral, text: "[openclaw] 更新 ~/.openclaw/agents/main/agent/auth-profiles.json"),
            HookupDiffLineModel(id: 6, kind: .added, text: "  + api_key = ****9f0e"),
            HookupDiffLineModel(id: 7, kind: .neutral, text: "[openclaw] 更新 ~/.openclaw/agents/main/agent/models.json"),
            HookupDiffLineModel(id: 8, kind: .added, text: "  + base_url = https://coding.dashscope.aliyuncs.com/v1"),
            HookupDiffLineModel(id: 9, kind: .added, text: "  + model = qwen3-coder-plus")
        ]
    }

    static func sampleConfirmDisclosure() -> (title: String, message: String) {
        (
            "确认写入 2 个 CLI 配置（3 项披露）",
            "1. 受影响 CLI 数量：2 个（Claude Code、OpenClaw）\n2. 目标路径（已脱敏）：~/.claude/settings.json、~/.openclaw/agents/main/agent/{auth-profiles.json,models.json}\n3. 备份策略：写入前自动生成 .bak.<时间戳> 备份（保留最近 5 份）"
        )
    }

    static let sampleProbeBlockMessage =
        "鉴权失败（HTTP 401）：已阻止写入，本地配置未修改（0 B）。请核对当前套餐密钥池前缀（sk-sp-...）。"

    static func exportAll(
        to directory: URL,
        shouldRender: (String) -> Bool,
        into entries: inout [String: [String: Any]]
    ) throws {
        let settingsSnap = sampleSettingsSnapshot()
        let settingsSpecs: [(String, TPMThemeMode, ColorScheme)] = [
            ("h1_settings_live_plan_metered_light.png", .standardLight, .light),
            ("h1_settings_live_plan_metered_dark.png", .standardDark, .dark)
        ]
        for (fileName, mode, scheme) in settingsSpecs where shouldRender(fileName) {
            let view = VStack(spacing: 8) {
                SettingsWindowView(initialTab: .plan, previewMode: true, snapshot: settingsSnap)
                    .frame(height: 610)
                Divider()
                SettingsWindowView(initialTab: .metered, previewMode: true, snapshot: settingsSnap)
                    .frame(height: 390)
            }
            .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: mode))
            .environment(\.colorScheme, scheme)
            .environment(\.tpmPreviewRendering, true)
            try append(
                directory: directory,
                fileName: fileName,
                view: view,
                size: CGSize(width: 820, height: 1020),
                scale: 2,
                opaque: true,
                mode: mode.displayName,
                into: &entries
            )
        }

        if shouldRender("h1_tokens_empty_honest_dark.png") {
            let emptySnap = DashboardSnapshot.empty
            let view = MainWindowView(
                snapshot: emptySnap,
                abiVersion: FFIBridge.expectedABIVersion,
                previewMode: true,
                initialPage: .tokens
            )
            .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .standardDark))
            .environment(\.colorScheme, .dark)
            .environment(\.tpmPreviewRendering, true)
            try append(
                directory: directory,
                fileName: "h1_tokens_empty_honest_dark.png",
                view: view,
                size: CGSize(width: 1120, height: 780),
                scale: 2,
                opaque: true,
                mode: "standardDark",
                into: &entries
            )
        }

        let hookupSpecs: [(String, TPMThemeMode, ColorScheme)] = [
            ("h1_hookup_diff_confirm_zcode_light.png", .standardLight, .light),
            ("h1_hookup_diff_confirm_zcode_dark.png", .standardDark, .dark)
        ]
        let hookupSnap = PreviewM2Fixtures.hookupBlockedSnapshot()
        let diffLines = sampleHookupDiffLines()
        let confirm = sampleConfirmDisclosure()
        for (fileName, mode, scheme) in hookupSpecs where shouldRender(fileName) {
            let view = VStack(alignment: .leading, spacing: 0) {
                HookupPage(
                    snapshot: hookupSnap,
                    previewMode: true,
                    previewForceZCodeRunning: true,
                    preselectedTargetIds: ["claude", "openclaw", "zcode"],
                    previewDiffLines: diffLines,
                    previewConfirmDisclosure: confirm,
                    previewProbeBlockMessage: sampleProbeBlockMessage,
                    previewProvider: "bailian",
                    previewPlanScope: "coding_plan",
                    previewModel: "qwen3-coder-plus",
                    previewBaseUrl: "https://coding.dashscope.aliyuncs.com/apps/anthropic",
                    previewKeyPoolHint: "请使用百炼 Coding Plan 专属密钥（sk-sp-...），禁止混用按量或 Token Plan 密钥。",
                    previewKeyPlaceholder: "sk-sp-...",
                    previewVaultSaved: false
                )
                Spacer(minLength: 0)
            }
            .padding(18)
            .frame(width: 960, height: 1240, alignment: .topLeading)
            .background(ResolvedTheme.fixed(mode).tokens.page.color)
            .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: mode))
            .environment(\.colorScheme, scheme)
            .environment(\.tpmPreviewRendering, true)
            try append(
                directory: directory,
                fileName: fileName,
                view: view,
                size: CGSize(width: 960, height: 1240),
                scale: 2,
                opaque: true,
                mode: mode.displayName,
                into: &entries
            )
        }

        if shouldRender("h1_clear_confirm_bar_hc_dark.png") {
            let hcTheme = ResolvedTheme.fixed(.hcDark)
            let unsavedModel = VaultKeyFieldModel()
            let savedModel = VaultKeyFieldModel()
            savedModel.saved = true
            savedModel.maskedSuffix = "••••••••8f3c"
            savedModel.confirmClearVisible = true
            let view = VStack(alignment: .leading, spacing: 18) {
                Text("未保存占位与内联密钥池提示（高对比度深色）")
                    .font(.system(size: 14, weight: .bold))
                    .foregroundStyle(hcTheme.tokens.text.color)
                VaultKeyFieldView(
                    model: unsavedModel,
                    theme: hcTheme,
                    label: "百炼 Coding Plan API Key（未保存）",
                    unsavedPlaceholder: "sk-sp-...",
                    keyPoolHint: "请使用百炼 Coding Plan 专属密钥（sk-sp-...），禁止混用按量或 Token Plan 密钥。"
                )
                Divider().overlay(hcTheme.tokens.cardBorder.color)
                Text("清除确认条（独立 VoiceOver 按钮）")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(hcTheme.tokens.text.color)
                VaultKeyFieldView(
                    model: savedModel,
                    theme: hcTheme,
                    label: "推理 API Key（已保存待清除）",
                    unsavedPlaceholder: "sk-sp-...",
                    keyPoolHint: "清除后仅删除凭据库中的密钥，保留账号与配置。"
                )
                HookupProbeBlockBanner(message: sampleProbeBlockMessage, theme: hcTheme)
            }
            .padding(20)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .background(hcTheme.tokens.page.color)
            .environment(\.tpmOverrides, TPMEnvironmentOverrides(mode: .hcDark))
            .environment(\.colorScheme, .dark)
            .environment(\.tpmPreviewRendering, true)
            try append(
                directory: directory,
                fileName: "h1_clear_confirm_bar_hc_dark.png",
                view: view,
                size: CGSize(width: 720, height: 420),
                scale: 2,
                opaque: true,
                mode: "hcDark",
                into: &entries
            )
        }
    }

    private static func append<V: View>(
        directory: URL,
        fileName: String,
        view: V,
        size: CGSize,
        scale: CGFloat,
        opaque: Bool,
        mode: String,
        into entries: inout [String: [String: Any]]
    ) throws {
        let (cgImage, data) = try PreviewExporter.renderPNG(
            view, size: size, scale: scale, opaque: opaque, fileName: fileName
        )
        try data.write(to: directory.appendingPathComponent(fileName))
        let digest = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
        entries[fileName] = [
            "file": fileName,
            "bytes": data.count,
            "sha256": digest,
            "width": cgImage.width,
            "height": cgImage.height,
            "scale": Int(scale),
            "mode": mode
        ]
    }
}
