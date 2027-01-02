import Foundation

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

extension HookupPayloadBuilder {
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
}
