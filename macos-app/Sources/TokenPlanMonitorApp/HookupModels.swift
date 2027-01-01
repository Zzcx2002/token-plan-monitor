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

struct ResolvedHookupTargetModel: Equatable, Identifiable {
    let cliTarget: String
    let configPath: String
    let authProfilesPath: String?
    let modelsPath: String?
    let apiMode: String
    let baseUrl: String
    let envOverrideUsed: String?
    let supportsRestoreDefault: Bool

    var id: String { cliTarget }
}

struct HookupResolvedContextModel: Equatable {
    let canonicalScopeSlug: String
    let keyPoolHint: String
    let keyPlaceholder: String
    let vaultSaved: Bool
    let vaultMaskedSuffix: String?
    let vaultReadError: String?
    let vaultErrorZh: String?
    let prefsWarningZh: String?
    let bailianCodingEndpoint: String?
    let quotaRegionHintZh: String?
    let defaultModel: String
    let knownAllowlist: [String]
    let resolvedTargets: [ResolvedHookupTargetModel]
}

struct HookupProbeAuthResult: Equatable {
    let status: String
    let httpStatus: Int?
    let endpointProbed: String?
    let latencyMs: Int?
    let errorKind: String?
    let vaultErrorZh: String?
    let messageZh: String

    var isVerifiedOrSkipped: Bool {
        status == "verified" || status == "skipped_env_key"
    }

    var isBlockingFailure: Bool {
        switch status {
        case "auth_failed", "wrong_key_pool", "blocked_url", "network_error":
            return true
        default:
            return false
        }
    }
}

struct HookupDiffLineModel: Equatable, Identifiable {
    enum Kind: Equatable {
        case neutral
        case added
    }

    let id: Int
    let kind: Kind
    let text: String
}

enum HookupConfirmAction: Equatable, Identifiable {
    case apply
    case rollback
    case restoreClaude

    var id: String {
        switch self {
        case .apply: return "apply"
        case .rollback: return "rollback"
        case .restoreClaude: return "restoreClaude"
        }
    }
}

enum HookupRedactor {
    static func redactKey(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "****" }
        if trimmed.contains("•••") || trimmed.hasPrefix("****") {
            let tail = String(trimmed.suffix(4))
            return "****\(tail)"
        }
        if trimmed.count <= 4 { return "****" }
        return "****\(trimmed.suffix(4))"
    }

    static func redactPath(_ path: String, home: URL) -> String {
        let homePath = home.path
        if !homePath.isEmpty && path.hasPrefix(homePath) {
            return "~" + String(path.dropFirst(homePath.count))
        }
        return path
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

    static func availablePlanScopes(for provider: String) -> [(slug: String, title: String)] {
        switch provider {
        case "volcengine":
            return [
                ("coding_plan", "Coding Plan"),
                ("coding_plan_team", "Coding 企业席位"),
                ("agent_plan", "Agent Plan"),
                ("agent_plan_team", "Agent 企业席位")
            ]
        case "bailian":
            return [
                ("coding_plan", "Coding Plan"),
                ("token_plan", "Token Plan")
            ]
        case "xiaomi_mimo":
            return [("token_plan", "Token Plan")]
        default:
            return [("coding_plan", "Coding Plan")]
        }
    }

    static func defaultContext(
        for provider: String,
        scope: String? = nil
    ) -> (accountId: String, scope: String, region: String, model: String, baseUrl: String, keyPoolHint: String, keyPlaceholder: String) {
        switch provider {
        case "bailian":
            let effScope = (scope == "token_plan") ? "token_plan" : "coding_plan"
            if effScope == "token_plan" {
                return (
                    "default_bailian",
                    "token_plan",
                    "cn-beijing",
                    "qwen3-coder-plus",
                    "https://token-plan.dashscope.aliyuncs.com/apps/anthropic",
                    "请填入阿里云百炼 Token Plan 专属密钥，避免混用 Coding Plan 或按量 Key。",
                    "阿里云百炼 Token Plan 专属密钥"
                )
            }
            return (
                "default_bailian",
                "coding_plan",
                "cn-beijing",
                "qwen3-coder-plus",
                "https://coding.dashscope.aliyuncs.com/apps/anthropic",
                "请使用百炼 Coding Plan 专属密钥（sk-sp-...），禁止混用按量或 Token Plan 密钥。",
                "sk-sp-..."
            )
        case "xiaomi_mimo":
            return (
                "default_xiaomi_mimo",
                "token_plan",
                "cn",
                "mimo-v2.6-pro",
                "https://token-plan-cn.xiaomimimo.com/anthropic",
                "小米 MiMo Token Plan 专属密钥池（tp- / ttp- / tpp-...），禁止混用监控 Key。",
                "tp- / ttp- / tpp-..."
            )
        default:
            let effScope: String = {
                switch scope {
                case "agent_plan", "agent_plan_team", "coding_plan_team": return scope!
                default: return "coding_plan"
                }
            }()
            let isAgent = effScope.hasPrefix("agent_plan")
            let isTeam = effScope.hasSuffix("_team")
            let base = isAgent
                ? "https://ark.cn-beijing.volces.com/api/plan"
                : "https://ark.cn-beijing.volces.com/api/coding"
            let hint: String = {
                if isAgent && isTeam { return "请填入火山方舟 Agent Plan 企业席位专属密钥，避免混用个人或按量 Key。" }
                if isAgent { return "请填入火山方舟 Agent Plan 专属密钥，避免混用 Coding Plan 或按量 Key。" }
                if isTeam { return "请填入火山方舟 Coding Plan 企业席位专属密钥，避免混用个人或按量 Key。" }
                return "请填入对应套餐（Coding Plan）专属密钥，避免混用按量 Key。"
            }()
            let placeholder: String = {
                if isAgent && isTeam { return "UUID / ARK Key（Agent Plan 企业席位专属密钥）" }
                if isAgent { return "UUID / ARK Key（Agent Plan 专属密钥）" }
                if isTeam { return "UUID / ARK Key（企业席位专属密钥）" }
                return "UUID / ARK Key（方舟 API Key）"
            }()
            return ("default_volcengine", effScope, "cn-beijing", "ark-code-latest", base, hint, placeholder)
        }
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
    static func parseResolvedContext(_ dict: [String: Any]) -> HookupResolvedContextModel? {
        guard (dict["ok"] as? Bool) == true else { return nil }
        let rawTargets = dict["resolved_targets"] as? [[String: Any]] ?? []
        let targets = rawTargets.compactMap { t -> ResolvedHookupTargetModel? in
            guard let id = t["cli_target"] as? String,
                  let cfg = t["config_path"] as? String
            else { return nil }
            return ResolvedHookupTargetModel(
                cliTarget: id,
                configPath: cfg,
                authProfilesPath: t["auth_profiles_path"] as? String,
                modelsPath: t["models_path"] as? String,
                apiMode: (t["api_mode"] as? String) ?? "",
                baseUrl: (t["base_url"] as? String) ?? "",
                envOverrideUsed: t["env_override_used"] as? String,
                supportsRestoreDefault: (t["supports_restore_default"] as? Bool) ?? false
            )
        }
        let vaultErr = HookupErrorText.clean(dict["vault_error_zh"] as? String)
            ?? HookupErrorText.clean(dict["vault_read_error"] as? String)
        return HookupResolvedContextModel(
            canonicalScopeSlug: (dict["canonical_scope_slug"] as? String) ?? "",
            keyPoolHint: (dict["key_pool_hint"] as? String) ?? "",
            keyPlaceholder: (dict["key_placeholder"] as? String) ?? "请输入 API Key",
            vaultSaved: (dict["vault_saved"] as? Bool) ?? false,
            vaultMaskedSuffix: dict["vault_masked_suffix"] as? String,
            vaultReadError: vaultErr,
            vaultErrorZh: vaultErr,
            prefsWarningZh: HookupErrorText.clean(dict["prefs_warning_zh"] as? String),
            bailianCodingEndpoint: dict["bailian_coding_endpoint"] as? String,
            quotaRegionHintZh: HookupErrorText.clean(dict["quota_region_hint_zh"] as? String),
            defaultModel: (dict["default_model"] as? String) ?? "",
            knownAllowlist: (dict["known_allowlist"] as? [String]) ?? [],
            resolvedTargets: targets
        )
    }

    static func parseProbeAuthResult(_ dict: [String: Any]) -> HookupProbeAuthResult {
        let status = (dict["status"] as? String) ?? "network_error"
        let msg = HookupErrorText.clean(dict["message_zh"] as? String)
            ?? HookupErrorText.clean(dict["error_zh"] as? String)
            ?? "鉴权探活未完成，已阻止写入。"
        return HookupProbeAuthResult(
            status: status,
            httpStatus: dict["http_status"] as? Int,
            endpointProbed: dict["endpoint_probed"] as? String,
            latencyMs: (dict["latency_ms"] as? NSNumber)?.intValue,
            errorKind: dict["error_kind"] as? String,
            vaultErrorZh: HookupErrorText.clean(dict["vault_error_zh"] as? String),
            messageZh: msg
        )
    }

    static func resolveContextCommand(
        provider: String,
        planScope: String,
        accountId: String? = nil,
        accountPlanScope: String? = nil,
        region: String? = nil,
        isTeam: Bool? = nil,
        cliTargets: [String] = [],
        homeOverride: String? = nil,
        bailianCodingEndpoint: String? = nil
    ) -> [String: Any] {
        var payload: [String: Any] = [
            "provider": provider,
            "plan_scope": planScope
        ]
        if let accountId, !accountId.isEmpty { payload["account_id"] = accountId }
        if let accountPlanScope, !accountPlanScope.isEmpty {
            payload["account_plan_scope"] = accountPlanScope
        }
        if let region, !region.isEmpty { payload["region"] = region }
        if let isTeam { payload["is_team"] = isTeam }
        if !cliTargets.isEmpty { payload["cli_targets"] = cliTargets }
        if let homeOverride, !homeOverride.isEmpty { payload["home_override"] = homeOverride }
        if let bailianCodingEndpoint, !bailianCodingEndpoint.isEmpty {
            payload["bailian_coding_endpoint"] = bailianCodingEndpoint
        }
        return ["cmd": "hookup_resolve_context", "payload": payload]
    }

    static func probeAuthCommand(
        provider: String,
        planScope: String,
        accountId: String? = nil,
        accountPlanScope: String? = nil,
        apiMode: String,
        baseUrl: String,
        apiKey: String = "",
        envKey: String = "",
        model: String = ""
    ) -> [String: Any] {
        var payload: [String: Any] = [
            "provider": provider,
            "plan_scope": planScope,
            "api_mode": apiMode,
            "base_url": baseUrl
        ]
        if let accountId, !accountId.isEmpty { payload["account_id"] = accountId }
        if let accountPlanScope, !accountPlanScope.isEmpty {
            payload["account_plan_scope"] = accountPlanScope
        }
        let trimmedKey = apiKey.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedKey.isEmpty { payload["api_key"] = trimmedKey }
        let trimmedEnv = envKey.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedEnv.isEmpty { payload["env_key"] = trimmedEnv }
        let trimmedModel = model.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedModel.isEmpty { payload["model"] = trimmedModel }
        return ["cmd": "hookup_probe_auth", "payload": payload]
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
        resolvedTargets: [String: ResolvedHookupTargetModel],
        provider: String,
        accountId: String,
        planScope: String,
        region: String,
        model: String,
        apiKey: String,
        baseUrlOverride: String = "",
        envKey: String,
        apiModeOverride: String = "",
        authStyle: String = ""
    ) -> [String: Any] {
        let ordered = HookupTargets.ordered.map(\.id).filter { targetIds.contains($0) }
        let targets: [[String: Any]] = ordered.compactMap { targetId in
            guard let resolved = resolvedTargets[targetId] else { return nil }
            var input: [String: Any] = [
                "cli_target": targetId,
                "config_path": resolved.configPath,
                "model": model,
                "provider": provider,
                "account_id": accountId,
                "account_plan_scope": planScope
            ]
            let trimmedKey = apiKey.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmedKey.isEmpty { input["api_key"] = trimmedKey }
            let trimmedBase = baseUrlOverride.trimmingCharacters(in: .whitespacesAndNewlines)
            input["base_url"] = trimmedBase.isEmpty ? resolved.baseUrl : trimmedBase
            if !envKey.isEmpty { input["env_key"] = envKey }
            let effMode = apiModeOverride.trimmingCharacters(in: .whitespacesAndNewlines)
            input["api_mode"] = effMode.isEmpty ? resolved.apiMode : effMode
            if !authStyle.isEmpty { input["auth_style"] = authStyle }
            if targetId == "openclaw" {
                if let authPath = resolved.authProfilesPath { input["auth_profiles_path"] = authPath }
                if let modelsPath = resolved.modelsPath { input["models_path"] = modelsPath }
                input["agent_id"] = "main"
            }
            return input
        }
        return [
            "provider": provider,
            "plan_scope": planScope,
            "region": region,
            "targets": targets,
            "confirm_out_of_allowlist": false
        ]
    }

    static func buildDiffLines(from entries: [[String: Any]], home: URL) -> [HookupDiffLineModel] {
        var lines: [HookupDiffLineModel] = []
        var nextId = 0
        for entry in entries {
            let cli = (entry["cli_target"] as? String) ?? "cli"
            let rawPath = (entry["resolved_path"] as? String) ?? ""
            let path = HookupRedactor.redactPath(rawPath, home: home)
            let willCreate = (entry["will_create"] as? Bool) ?? false
            lines.append(HookupDiffLineModel(
                id: nextId, kind: .neutral,
                text: "[\(cli)] \(willCreate ? "新建" : "更新") \(path)"
            ))
            nextId += 1
            if let oldModel = entry["old_model"] as? String, !oldModel.isEmpty {
                lines.append(HookupDiffLineModel(id: nextId, kind: .neutral, text: "  - model = \(oldModel)"))
                nextId += 1
            }
            if let newModel = entry["new_model"] as? String, !newModel.isEmpty {
                lines.append(HookupDiffLineModel(id: nextId, kind: .added, text: "  + model = \(newModel)"))
                nextId += 1
            }
            if let url = entry["normalized_base_url"] as? String, !url.isEmpty {
                lines.append(HookupDiffLineModel(id: nextId, kind: .added, text: "  + base_url = \(url)"))
                nextId += 1
            }
            if let rawKey = entry["masked_key"] as? String, !rawKey.isEmpty {
                let redacted = HookupRedactor.redactKey(rawKey)
                lines.append(HookupDiffLineModel(id: nextId, kind: .added, text: "  + api_key = \(redacted)"))
                nextId += 1
            }
        }
        return lines
    }

    static func confirmationSummary(
        for action: HookupConfirmAction,
        writableSelectedCount: Int,
        previewEntries: [[String: Any]],
        lastAppliedTargets: [String],
        lastAppliedPaths: [String],
        resolvedTargets: [String: ResolvedHookupTargetModel],
        home: URL
    ) -> (title: String, message: String, confirmLabel: String) {
        switch action {
        case .apply:
            let paths = previewEntries.compactMap { $0["resolved_path"] as? String }
                .map { HookupRedactor.redactPath($0, home: home) }
            let joined = paths.isEmpty ? "（未解析目标路径）" : paths.joined(separator: "\n")
            return (
                "确认写入 \(writableSelectedCount) 个 CLI 配置",
                "1. 受影响 CLI 数量：\(writableSelectedCount) 个\n2. 目标路径（已脱敏）：\n\(joined)\n3. 备份策略：写入前自动生成 .bak.<时间戳> 备份（保留最近 5 份）",
                "确认执行写入"
            )
        case .rollback:
            let countLabel = lastAppliedTargets.isEmpty
                ? "最近一次写入日志中的全部目标"
                : "\(lastAppliedTargets.count) 个（\(lastAppliedTargets.joined(separator: "、"))）"
            let pathsLabel = lastAppliedPaths.isEmpty
                ? "按回滚日志逐项恢复"
                : "\n" + lastAppliedPaths.joined(separator: "\n")
            return (
                "确认回滚上次批量写入",
                "1. 受影响 CLI 数量：\(countLabel)\n2. 目标路径（已脱敏）：\(pathsLabel)\n3. 备份策略：保留现有自动备份副本，可再次复核",
                "确认回滚"
            )
        case .restoreClaude:
            let path = resolvedTargets["claude"]?.configPath ?? "~/.claude/settings.json"
            let redacted = HookupRedactor.redactPath(path, home: home)
            return (
                "确认恢复 Claude Code 默认配置",
                "1. 受影响 CLI 数量：1 个（Claude Code）\n2. 目标路径（已脱敏）：\(redacted)\n3. 备份策略：恢复前自动备份当前配置",
                "确认恢复默认"
            )
        }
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
