import Foundation

@MainActor
extension HookupStore {
    @discardableResult
    func previewBatch() -> Bool {
        lastError = nil
        resultBannerText = nil
        if isFullBatchBlockedByZCode {
            lastError = HookupNotices.zcodeBlockMessage
            resultBannerText = HookupNotices.zcodeBlockMessage
            resultBannerTone = "blocked"
            planId = nil
            return false
        }
        guard !writableSelectedIds.isEmpty else {
            lastError = "请至少选择一个可写入的 CLI 目标"
            return false
        }
        guard let runtime = runtime else {
            lastError = "隔离运行时不可用"
            return false
        }
        if resolvedTargets.isEmpty {
            _ = resolveContext()
        }
        guard persistInferenceKeyIfNeeded() else { return false }
        let command = HookupPayloadBuilder.previewCommand(payloadForSelection())
        let response = runtime.dispatchJSON(command)
        if (response["ok"] as? Bool) == true {
            planId = response["plan_id"] as? String
            previewEntries = (response["entries"] as? [[String: Any]]) ?? []
            previewDisclosures = (response["disclosures"] as? [String]) ?? []
            diffLines = Self.buildDiffLines(from: previewEntries, home: homeDirectory)
            return true
        }
        lastError = HookupErrorText.clean(response["error_zh"] as? String) ?? "预览失败"
        previewEntries = []
        previewDisclosures = []
        diffLines = []
        planId = nil
        return false
    }

    @discardableResult
    func applyBatch() -> Bool {
        lastError = nil
        if isFullBatchBlockedByZCode {
            lastError = HookupNotices.zcodeBlockMessage
            resultBannerText = HookupNotices.zcodeBlockMessage
            resultBannerTone = "blocked"
            return false
        }
        guard let planId = planId, !planId.isEmpty else {
            lastError = "请先执行配置预览并核对变更后再写入"
            return false
        }
        guard !writableSelectedIds.isEmpty else {
            lastError = "请至少选择一个可写入的 CLI 目标"
            return false
        }
        guard let runtime = runtime else {
            lastError = "隔离运行时不可用"
            return false
        }
        if envKey.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && !skipProbeAuth {
            guard runProbeAuth() else { return false }
        }
        guard persistInferenceKeyIfNeeded() else { return false }
        isApplying = true
        defer { isApplying = false }
        let response = runtime.dispatchJSON(HookupPayloadBuilder.applyCommand(planId: planId))
        journalId = response["journal_id"] as? String
        if (response["ok"] as? Bool) == true {
            let appliedClis = (response["applied_clis"] as? [String])
                ?? previewEntries.compactMap { $0["cli_target"] as? String }
            lastAppliedTargets = appliedClis
            var paths: [String] = []
            for entry in previewEntries {
                if let p = entry["resolved_path"] as? String, !p.isEmpty {
                    let red = HookupRedactor.redactPath(p, home: homeDirectory)
                    if !paths.contains(red) { paths.append(red) }
                }
            }
            if appliedClis.contains("openclaw"), let oc = resolvedTargets["openclaw"] {
                for extra in [oc.authProfilesPath, oc.modelsPath].compactMap({ $0 }) {
                    let red = HookupRedactor.redactPath(extra, home: homeDirectory)
                    if !paths.contains(red) { paths.append(red) }
                }
            }
            lastAppliedPaths = paths
            _ = savePrefs(cliTargets: appliedClis)
            resultBannerText = "已按安全顺序写入所选 CLI 配置"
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
        guard canRollback, let runtime = runtime else { return false }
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
        if resolvedTargets["claude"] == nil {
            _ = resolveContext()
        }
        guard let settingsPath = resolvedTargets["claude"]?.configPath, !settingsPath.isEmpty else {
            lastError = "未能解析 Claude 配置路径"
            return false
        }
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
