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
            subtitle: "自定义供应商配置", supportsRestoreDefault: true,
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
        "套餐安全保护：禁止 /api/v3 按量计费端点或套餐专属域名转发，防止误扣费与凭据错投。"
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
