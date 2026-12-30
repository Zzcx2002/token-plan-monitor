import Foundation
import SwiftUI

struct HookupTargetModel: Equatable, Identifiable {
    let id: String
    let displayName: String
    let brandIcon: String
    let subtitle: String
    let supportsRestoreDefault: Bool
    let requiresProcessStopped: Bool
    let primaryButtonLabel: String
    let restoreButtonLabel: String
    let envOverrideHint: String
    let supportsEnvKey: Bool

    /// `zcode` / `minimax_code` drawers hide the `env_key` field.
    var showsEnvKeyField: Bool {
        supportsEnvKey && id != "zcode" && id != "minimax_code"
    }
}

enum HookupTargets {
    static let ordered: [HookupTargetModel] = [
        HookupTargetModel(
            id: "claude", displayName: "Claude Code", brandIcon: "claude_code",
            subtitle: "官方套餐直连", supportsRestoreDefault: false,
            requiresProcessStopped: false, primaryButtonLabel: "写入 Claude 配置",
            restoreButtonLabel: "恢复 Claude 默认", envOverrideHint: "CLAUDE_CONFIG_DIR",
            supportsEnvKey: false
        ),
        HookupTargetModel(
            id: "codex", displayName: "Codex", brandIcon: "codex",
            subtitle: "多模型目录同步", supportsRestoreDefault: true,
            requiresProcessStopped: false, primaryButtonLabel: "写入 Codex 配置",
            restoreButtonLabel: "恢复 OpenAI 默认", envOverrideHint: "CODEX_HOME",
            supportsEnvKey: true
        ),
        HookupTargetModel(
            id: "hermes", displayName: "Hermes", brandIcon: "hermes",
            subtitle: "声明式 YAML 合并", supportsRestoreDefault: true,
            requiresProcessStopped: false, primaryButtonLabel: "写入 Hermes 配置",
            restoreButtonLabel: "恢复 Hermes 默认", envOverrideHint: "HERMES_HOME",
            supportsEnvKey: true
        ),
        HookupTargetModel(
            id: "openclaw", displayName: "OpenClaw", brandIcon: "openclaw",
            subtitle: "三文件托管合并", supportsRestoreDefault: true,
            requiresProcessStopped: false, primaryButtonLabel: "写入 OpenClaw 配置",
            restoreButtonLabel: "恢复 OpenClaw 默认", envOverrideHint: "OPENCLAW_CONFIG_PATH",
            supportsEnvKey: true
        ),
        HookupTargetModel(
            id: "opencode", displayName: "OpenCode", brandIcon: "opencode",
            subtitle: "JSON / JSONC 非破坏性合并", supportsRestoreDefault: true,
            requiresProcessStopped: false, primaryButtonLabel: "写入 OpenCode 配置",
            restoreButtonLabel: "恢复 OpenCode 默认", envOverrideHint: "OPENCODE_CONFIG",
            supportsEnvKey: true
        ),
        HookupTargetModel(
            id: "kimi_code", displayName: "Kimi Code", brandIcon: "kimi",
            subtitle: "TOML 最小合并", supportsRestoreDefault: true,
            requiresProcessStopped: false, primaryButtonLabel: "写入 Kimi Code 配置",
            restoreButtonLabel: "恢复 Kimi Code 默认", envOverrideHint: "KIMI_CODE_HOME",
            supportsEnvKey: true
        ),
        HookupTargetModel(
            id: "zcode", displayName: "ZCode", brandIcon: "zcode",
            subtitle: "v4.0.0 provider_config.json · 运行态硬阻断",
            supportsRestoreDefault: true, requiresProcessStopped: true,
            primaryButtonLabel: "写入 ZCode 配置", restoreButtonLabel: "恢复 ZCode 默认",
            envOverrideHint: "ZCODE_PERSONAL_PROVIDER_CONFIG_FILE", supportsEnvKey: false
        ),
        HookupTargetModel(
            id: "minimax_code", displayName: "MiniMax Code", brandIcon: "minimax",
            subtitle: "仅合并顶层 custom_provider", supportsRestoreDefault: true,
            requiresProcessStopped: false, primaryButtonLabel: "写入 MiniMax Code 配置",
            restoreButtonLabel: "恢复 MiniMax Code 默认", envOverrideHint: "MINIMAX_DATA_DIR",
            supportsEnvKey: false
        ),
        HookupTargetModel(
            id: "qwen_code", displayName: "Qwen Code", brandIcon: "qwen",
            subtitle: "settings.json 最小合并", supportsRestoreDefault: true,
            requiresProcessStopped: false, primaryButtonLabel: "写入 Qwen Code 配置",
            restoreButtonLabel: "恢复 Qwen Code 默认", envOverrideHint: "QWEN_HOME",
            supportsEnvKey: true
        )
    ]

    static let closedIDEIDs = ["cursor", "windsurf", "kiro", "qoder", "trae"]

    static func target(id: String) -> HookupTargetModel? {
        ordered.first { $0.id == id }
    }
}

enum HookupGridMetrics {
    static let twoColumnThreshold: CGFloat = 580
    static let cardHeight: CGFloat = 52
    static let cardCornerRadius: CGFloat = 10
    static let gridSpacing: CGFloat = 12
    static let subtitleFontSize: CGFloat = 10.0
    static let badgeFontSize: CGFloat = 10.0
    static let copyActionFontSize: CGFloat = 10.0

    static func columnCount(forWidth width: CGFloat) -> Int {
        width >= twoColumnThreshold ? 2 : 1
    }
}

enum HookupErrorText {
    static func clean(_ raw: String?) -> String? {
        guard let raw = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else {
            return nil
        }
        for prefix in ["validation error: ", "vault error: ", "config error: "] {
            if raw.hasPrefix(prefix) {
                return String(raw.dropFirst(prefix.count))
            }
        }
        return raw
    }
}

enum HookupNotices {
    static let zcodeBlockMessage =
        "检测到 ZCode 正在运行（退出或轮询锁可能覆写 provider_config.json），已阻止写入"
    static let recheckLabel = "重新检测"
    static let d39HardBlock =
        "安全硬阻断（D-39）：套餐模式禁止 /api/v3 按量计费端点与 Plan 域名转发，防止误扣费与凭据错投。"
    static let mimoDHM3SingleLine =
        "小米 MiMo 推理 Key 需独立填写，不复用 Token Plan 监控 Key。"
    static let d52StaleTooltipOnly = true
}

enum HookupPayloadBuilder {
    static func configPath(for targetId: String, home: URL) -> URL {
        switch targetId {
        case "claude": return home.appendingPathComponent(".claude/settings.json")
        case "codex": return home.appendingPathComponent(".codex/config.toml")
        case "hermes": return home.appendingPathComponent(".hermes/config.yaml")
        case "openclaw": return home.appendingPathComponent(".openclaw/openclaw.json")
        case "opencode": return home.appendingPathComponent(".config/opencode/opencode.json")
        case "kimi_code": return home.appendingPathComponent(".kimi-code/config.toml")
        case "zcode": return home.appendingPathComponent(".zcode/v2/provider_config.json")
        case "minimax_code": return home.appendingPathComponent(".minimax/config.yaml")
        case "qwen_code": return home.appendingPathComponent(".qwen/settings.json")
        default: return home.appendingPathComponent(".config/\(targetId).json")
        }
    }

    static func targetInput(
        targetId: String,
        home: URL,
        model: String,
        apiKey: String,
        baseUrl: String,
        provider: String,
        accountId: String,
        planScope: String,
        envKey: String,
        apiMode: String,
        authStyle: String
    ) -> [String: Any] {
        let path = configPath(for: targetId, home: home)
        var input: [String: Any] = [
            "cli_target": targetId,
            "config_path": path.path,
            "model": model,
            "provider": provider,
            "account_id": accountId,
            "account_plan_scope": planScope
        ]
        if !apiKey.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            input["api_key"] = apiKey
        }
        let trimmedBase = baseUrl.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedBase.isEmpty {
            input["base_url"] = trimmedBase
        }
        if !envKey.isEmpty { input["env_key"] = envKey }
        if !apiMode.isEmpty { input["api_mode"] = apiMode }
        if !authStyle.isEmpty { input["auth_style"] = authStyle }
        if targetId == "openclaw" {
            input["auth_profiles_path"] = home
                .appendingPathComponent(".openclaw/agents/main/agent/auth-profiles.json").path
            input["models_path"] = home.appendingPathComponent(".openclaw/models.json").path
            input["agent_id"] = "main"
        }
        return input
    }

    static func probeCommand(zcodeConfigPath: String? = nil) -> [String: Any] {
        var payload: [String: Any] = [:]
        if let zcodeConfigPath = zcodeConfigPath, !zcodeConfigPath.isEmpty {
            payload["zcode_config_path"] = zcodeConfigPath
        }
        return ["cmd": "hookup_probe_targets", "payload": payload]
    }

    static func batchPayload(
        targetIds: [String],
        home: URL,
        provider: String,
        accountId: String,
        planScope: String,
        region: String,
        model: String,
        apiKey: String,
        baseUrl: String,
        envKey: String,
        apiMode: String,
        authStyle: String
    ) -> [String: Any] {
        let ordered = HookupTargets.ordered.map(\.id).filter { targetIds.contains($0) }
        let targets = ordered.map { targetId in
            targetInput(
                targetId: targetId,
                home: home,
                model: model,
                apiKey: apiKey,
                baseUrl: routeAdjustedBaseUrl(baseUrl, targetId: targetId, provider: provider),
                provider: provider,
                accountId: accountId,
                planScope: planScope,
                envKey: envKey,
                apiMode: apiMode,
                authStyle: authStyle
            )
        }
        return [
            "provider": provider,
            "plan_scope": planScope,
            "region": region,
            "targets": targets,
            "confirm_out_of_allowlist": false
        ]
    }

    /// Keep the visible default Anthropic endpoint compatible with non-Anthropic targets.
    static func routeAdjustedBaseUrl(_ raw: String, targetId: String, provider: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "" }
        if targetId == "claude" { return trimmed }
        if trimmed.hasSuffix("/api/coding") { return trimmed + "/v3" }
        if trimmed.hasSuffix("/api/plan") { return trimmed + "/v3" }
        if trimmed.hasSuffix("/apps/anthropic") {
            if trimmed.contains("token-plan") || trimmed.contains("qianwenaiapi") {
                return trimmed.replacingOccurrences(of: "/apps/anthropic", with: "/compatible-mode/v1")
            }
            return trimmed.replacingOccurrences(of: "/apps/anthropic", with: "/v1")
        }
        if provider == "xiaomi_mimo" && trimmed.hasSuffix("/anthropic") {
            return trimmed.replacingOccurrences(of: "/anthropic", with: "/v1")
        }
        return trimmed
    }

    static func previewCommand(_ payload: [String: Any]) -> [String: Any] {
        ["cmd": "hookup_preview_batch", "payload": payload]
    }

    static func applyCommand(planId: String) -> [String: Any] {
        ["cmd": "hookup_apply_batch", "payload": ["plan_id": planId]]
    }

    static func rollbackCommand(journalId: String? = nil) -> [String: Any] {
        var payload: [String: Any] = [:]
        if let journalId = journalId, !journalId.isEmpty {
            payload["journal_id"] = journalId
        }
        return ["cmd": "hookup_rollback", "payload": payload]
    }

    static func claudeRestoreCommand(settingsPath: String, expectedVersion: String? = nil) -> [String: Any] {
        var payload: [String: Any] = ["settings_path": settingsPath]
        if let expectedVersion = expectedVersion, !expectedVersion.isEmpty {
            payload["expected_version"] = expectedVersion
        }
        return ["cmd": "hookup_claude_restore", "payload": payload]
    }
}

@MainActor
final class HookupStore: ObservableObject {
    @Published var targets: [HookupTargetModel] = HookupTargets.ordered
    @Published var selectedIds: Set<String> = Set(HookupTargets.ordered.map(\.id))
    @Published var zcodeRunning: Bool = false
    @Published var zcodePids: [Int] = []
    @Published var zcodeLockPresent: Bool = false
    @Published var probeCompleted: Bool = false
    @Published var provider: String = "volcengine"
    @Published var accountId: String = "default_volcengine"
    @Published var planScope: String = "coding_plan"
    @Published var region: String = "cn-beijing"
    @Published var model: String = "ark-code-latest"
    @Published var baseUrl: String = "https://ark.cn-beijing.volces.com/api/coding"
    @Published var envKey: String = ""
    let keyVault = VaultKeyFieldModel()
    @Published var saveInferenceKey: Bool = true
    @Published var expandedDrawerId: String? = nil
    @Published var previewEntries: [[String: Any]] = []
    @Published var previewDisclosures: [String] = []
    @Published var planId: String? = nil
    @Published var journalId: String? = nil
    @Published var resultBannerText: String? = nil
    @Published var resultBannerTone: String = "ok"
    @Published var lastError: String? = nil
    @Published var vaultSaved: Bool = false
    @Published var vaultMaskedSuffix: String? = nil
    @Published var isApplying: Bool = false

    let runtime: FFIBridge.Runtime?
    let homeDirectory: URL
    let previewMode: Bool

    init(
        runtime: FFIBridge.Runtime? = nil,
        homeDirectory: URL? = nil,
        previewMode: Bool = false,
        forceZCodeRunning: Bool = false
    ) {
        self.runtime = runtime
        self.homeDirectory = homeDirectory ?? URL(fileURLWithPath: NSHomeDirectory(), isDirectory: true)
        self.previewMode = previewMode
        if previewMode {
            zcodeRunning = forceZCodeRunning
            probeCompleted = true
            provider = "xiaomi_mimo"
            accountId = "default_xiaomi_mimo"
            planScope = "token_plan"
            region = "cn"
            model = "mimo-v2.6-pro"
            baseUrl = "https://token-plan-cn.xiaomimimo.com/anthropic"
            saveInferenceKey = true
            if forceZCodeRunning {
                zcodePids = [4242]
                zcodeLockPresent = true
            }
            keyVault.saved = true
            keyVault.maskedSuffix = "••••••••4f2a"
        }
    }

    func updateProvider(_ newValue: String) {
        if provider != newValue {
            provider = newValue
            keyVault.switchContext(to: "provider:\(newValue)")
        }
    }

    func updateAccount(_ newValue: String) {
        if accountId != newValue {
            accountId = newValue
            keyVault.switchContext(to: "account:\(newValue)")
        }
    }

    var selectedCount: Int { selectedIds.count }

    var mimoProviderSelected: Bool { provider == "xiaomi_mimo" }

    func isSelected(_ id: String) -> Bool { selectedIds.contains(id) }

    func toggleSelection(_ id: String) {
        if selectedIds.contains(id) {
            selectedIds.remove(id)
        } else {
            selectedIds.insert(id)
        }
    }

    func toggleDrawer(_ id: String) {
        expandedDrawerId = expandedDrawerId == id ? nil : id
    }

    func probeTargets() {
        guard let runtime = runtime else {
            probeCompleted = true
            return
        }
        let command = HookupPayloadBuilder.probeCommand(
            zcodeConfigPath: HookupPayloadBuilder.configPath(
                for: "zcode",
                home: homeDirectory
            ).path
        )
        let response = runtime.dispatchJSON(command)
        if let running = response["zcode_running"] as? Bool {
            zcodeRunning = running
        }
        if let lockPresent = response["zcode_lock_present"] as? Bool {
            zcodeLockPresent = lockPresent
        }
        if let pids = response["zcode_pids"] as? [Int] {
            zcodePids = pids
        }
        if let message = response["zcode_block_message"] as? String, !message.isEmpty {
            lastError = zcodeRunning ? message : nil
        } else if !zcodeRunning {
            lastError = nil
        }
        if let rawTargets = response["targets"] as? [[String: Any]] {
            let mapped: [HookupTargetModel] = rawTargets.compactMap { item in
                guard let id = item["id"] as? String,
                      let spec = HookupTargets.target(id: id)
                else { return nil }
                return HookupTargetModel(
                    id: spec.id,
                    displayName: (item["display_name"] as? String) ?? spec.displayName,
                    brandIcon: (item["brand_icon"] as? String) ?? spec.brandIcon,
                    subtitle: spec.subtitle,
                    supportsRestoreDefault: (item["supports_restore_default"] as? Bool)
                        ?? spec.supportsRestoreDefault,
                    requiresProcessStopped: (item["requires_process_stopped"] as? Bool)
                        ?? spec.requiresProcessStopped,
                    primaryButtonLabel: (item["primary_button_label"] as? String)
                        ?? spec.primaryButtonLabel,
                    restoreButtonLabel: (item["restore_button_label"] as? String)
                        ?? spec.restoreButtonLabel,
                    envOverrideHint: (item["env_override_hint"] as? String) ?? spec.envOverrideHint,
                    supportsEnvKey: spec.supportsEnvKey
                )
            }
            if !mapped.isEmpty {
                targets = mapped
            }
        }
        probeCompleted = true
    }

    func recheckZCode() {
        probeTargets()
    }

    func payloadForSelection() -> [String: Any] {
        let ids = Array(selectedIds)
        return HookupPayloadBuilder.batchPayload(
            targetIds: ids,
            home: homeDirectory,
            provider: provider,
            accountId: accountId,
            planScope: planScope,
            region: region,
            model: model,
            apiKey: keyVault.draft,
            baseUrl: baseUrl,
            envKey: envKey,
            apiMode: "",
            authStyle: ""
        )
    }

    /// Write-only vault persistence for the inference key (`D-51`).
    @discardableResult
    func persistInferenceKeyIfNeeded() -> Bool {
        guard saveInferenceKey else { return true }
        guard !keyVault.draft.isEmpty else { return true }
        guard let runtime = runtime else {
            keyVault.errorZh = "隔离运行时不可用"
            return false
        }
        let response = runtime.vaultWriteJSON([
            "op": "save_inference_key_scoped",
            "provider": provider,
            "account_id": accountId,
            "scope_slug": planScope,
            "api_key": keyVault.draft
        ])
        if response.ok && response.saved {
            keyVault.markSaved(
                maskedSuffix: response.maskedSuffix,
                akMaskedSuffix: response.akMaskedSuffix
            )
            vaultSaved = true
            vaultMaskedSuffix = response.maskedSuffix
            return true
        }
        keyVault.errorZh = HookupErrorText.clean(response.errorZh) ?? "保存推理密钥失败"
        return false
    }

    @discardableResult
    func clearSavedInferenceKey() -> Bool {
        guard let runtime = runtime else {
            keyVault.markDeleted()
            return true
        }
        let response = runtime.vaultWriteJSON([
            "op": "delete_inference_key",
            "provider": provider,
            "account_id": accountId,
            "scope_slug": planScope,
            "account_plan_scope": planScope
        ])
        if response.ok {
            keyVault.markDeleted()
            vaultSaved = false
            vaultMaskedSuffix = nil
            return true
        }
        keyVault.errorZh = HookupErrorText.clean(response.errorZh) ?? "清除推理密钥失败"
        return false
    }

    @discardableResult
    func previewBatch() -> Bool {
        lastError = nil
        resultBannerText = nil
        guard let runtime = runtime else {
            lastError = "隔离运行时不可用"
            return false
        }
        guard persistInferenceKeyIfNeeded() else { return false }
        let command = HookupPayloadBuilder.previewCommand(payloadForSelection())
        let response = runtime.dispatchJSON(command)
        if (response["ok"] as? Bool) == true {
            planId = response["plan_id"] as? String
            previewEntries = (response["entries"] as? [[String: Any]]) ?? []
            previewDisclosures = (response["disclosures"] as? [String]) ?? []
            return true
        }
        lastError = HookupErrorText.clean(response["error_zh"] as? String) ?? "预览失败"
        previewEntries = []
        previewDisclosures = []
        planId = nil
        return false
    }

    @discardableResult
    func applyBatch() -> Bool {
        lastError = nil
        if selectedIds.contains("zcode") && zcodeRunning {
            lastError = HookupNotices.zcodeBlockMessage
            resultBannerText = HookupNotices.zcodeBlockMessage
            resultBannerTone = "blocked"
            return false
        }
        guard let runtime = runtime else {
            lastError = "隔离运行时不可用"
            return false
        }
        guard persistInferenceKeyIfNeeded() else { return false }
        let command: [String: Any]
        if let planId = planId, !planId.isEmpty {
            command = HookupPayloadBuilder.applyCommand(planId: planId)
        } else {
            command = [
                "cmd": "hookup_apply_batch",
                "payload": payloadForSelection()
            ]
        }
        isApplying = true
        defer { isApplying = false }
        let response = runtime.dispatchJSON(command)
        journalId = response["journal_id"] as? String
        if (response["ok"] as? Bool) == true {
            resultBannerText = "已按固定锁序写入所选 CLI 配置"
            resultBannerTone = "ok"
            return true
        }
        if (response["rolled_back"] as? Bool) == true {
            resultBannerText = "写入失败，已自动逆序回滚"
            resultBannerTone = "rolled_back"
        } else {
            resultBannerText = "写入未完成"
            resultBannerTone = "error"
        }
        lastError = HookupErrorText.clean(response["error_zh"] as? String) ?? "写入失败"
        return false
    }

    @discardableResult
    func rollbackBatch() -> Bool {
        guard let runtime = runtime else { return false }
        let response = runtime.dispatchJSON(
            HookupPayloadBuilder.rollbackCommand(journalId: journalId)
        )
        if (response["ok"] as? Bool) == true {
            resultBannerText = "已逆序恢复批量写入前的配置"
            resultBannerTone = "ok"
            return true
        }
        lastError = HookupErrorText.clean(response["error_zh"] as? String) ?? "回滚失败"
        return false
    }

    @discardableResult
    func restoreClaude() -> Bool {
        guard let runtime = runtime else { return false }
        let settingsPath = HookupPayloadBuilder.configPath(
            for: "claude",
            home: homeDirectory
        ).path
        let response = runtime.dispatchJSON(
            HookupPayloadBuilder.claudeRestoreCommand(settingsPath: settingsPath)
        )
        if (response["ok"] as? Bool) == true {
            resultBannerText = "已恢复 Claude 默认配置"
            resultBannerTone = "ok"
            return true
        }
        lastError = HookupErrorText.clean(response["error_zh"] as? String) ?? "恢复默认失败"
        return false
    }
}
