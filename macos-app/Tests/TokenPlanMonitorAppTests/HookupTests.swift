import Foundation
import Testing
@testable import TokenPlanMonitorApp

@MainActor
@Suite struct HookupTests {
    private func enableMockEnvironment() {
        setenv("TPM_TEST_NO_ACTIVATE", "1", 1)
        setenv("TPM_MOCK_VAULT", "1", 1)
    }

    private func makeTempDir(_ tag: String) -> URL {
        let url = FileManager.default.temporaryDirectory
            .appendingPathComponent("tpm-hookup-\(tag)-\(UUID().uuidString)", isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    @Test func nineCliTargetsAndGridContract() {
        #expect(HookupTargets.ordered.count == 9)
        #expect(HookupTargets.ordered.map(\.id) == [
            "claude", "codex", "hermes", "openclaw", "opencode",
            "kimi_code", "zcode", "minimax_code", "qwen_code"
        ])
        #expect(HookupTargets.ordered.map(\.displayName) == [
            "Claude Code", "Codex", "Hermes", "OpenClaw", "OpenCode",
            "Kimi Code", "ZCode", "MiniMax Code", "Qwen Code"
        ])
        let zcode = HookupTargets.target(id: "zcode")
        #expect(zcode?.requiresProcessStopped == true)
        #expect(zcode?.subtitle.contains("v4.0.0 provider_config.json") == true)
        #expect(zcode?.showsEnvKeyField == false)
        #expect(HookupTargets.target(id: "minimax_code")?.showsEnvKeyField == false)
        #expect(HookupTargets.target(id: "codex")?.showsEnvKeyField == true)
        #expect(HookupTargets.closedIDEIDs == ["cursor", "windsurf", "kiro", "qoder", "trae"])

        #expect(HookupGridMetrics.twoColumnThreshold == 580)
        #expect(HookupGridMetrics.columnCount(forWidth: 580) == 2)
        #expect(HookupGridMetrics.columnCount(forWidth: 700) == 2)
        #expect(HookupGridMetrics.columnCount(forWidth: 579.9) == 1)
        #expect(HookupGridMetrics.cardHeight == 52)
        #expect(HookupGridMetrics.cardCornerRadius == 10)

        #expect(HookupNotices.zcodeBlockMessage == "检测到 ZCode 正在运行（退出或轮询锁可能覆写 provider_config.json），已阻止写入")
        #expect(HookupNotices.recheckLabel == "重新检测")
        #expect(HookupNotices.d39HardBlock.contains("/api/v3"))
        #expect(HookupNotices.d39HardBlock.contains("套餐专属域名转发"))
        #expect(!HookupNotices.d39HardBlock.contains("D-39"))
        #expect(HookupTargets.target(id: "minimax_code")?.subtitle == "自定义供应商配置")
        #expect(HookupNotices.mimoDHM3SingleLine.contains("小米 MiMo"))
        #expect(HookupNotices.mimoDHM3SingleLine.contains("独立"))
        #expect(!HookupNotices.mimoDHM3SingleLine.contains("\n"))
    }

    @MainActor
    @Test func hookupStoreDefaults() {
        let store = HookupStore(runtime: nil)
        #expect(store.saveInferenceKey == true, "save_inference_key default true")
        #expect(store.selectedCount == 9)
        #expect(store.provider == "volcengine")
        #expect(!store.mimoProviderSelected)
        store.updateProvider("xiaomi_mimo")
        #expect(store.mimoProviderSelected)
        store.keyVault.setDraft("sk-draft")
        store.keyVault.toggleReveal()
        #expect(store.keyVault.revealed)
        store.updateProvider("bailian")
        #expect(!store.keyVault.revealed)
        #expect(store.keyVault.draft.isEmpty)
    }

    @Test func probeTargetsReturnsNineOrderedTargets() throws {
        enableMockEnvironment()
        let dataDir = makeTempDir("probe-data")
        defer { try? FileManager.default.removeItem(at: dataDir) }
        guard let runtime = FFIBridge.Runtime(dataDir: dataDir.path) else {
            Issue.record("runtime allocation failed")
            return
        }
        let response = runtime.dispatchJSON(["cmd": "hookup_probe_targets"])
        #expect((response["ok"] as? Bool) == true)
        let targets = response["targets"] as? [[String: Any]] ?? []
        #expect(targets.count == 9)
        let ids = targets.compactMap { $0["id"] as? String }
        #expect(ids == [
            "claude", "codex", "hermes", "openclaw", "opencode",
            "kimi_code", "zcode", "minimax_code", "qwen_code"
        ])
        let zcode = targets.first { ($0["id"] as? String) == "zcode" }
        #expect(zcode?["requires_process_stopped"] as? Bool == true)
        #expect(response["zcode_block_message"] is NSNull || response["zcode_block_message"] == nil)
        runtime.freeHandle()
    }

    @Test func zcodeRunningBlocksWriteWithZeroBytesChanged() throws {
        enableMockEnvironment()
        let dataDir = makeTempDir("zcode-data")
        let home = makeTempDir("zcode-home")
        defer {
            try? FileManager.default.removeItem(at: dataDir)
            try? FileManager.default.removeItem(at: home)
        }
        let zcodeConfig = home.appendingPathComponent(".zcode/v2/provider_config.json")
        try FileManager.default.createDirectory(
            at: zcodeConfig.deletingLastPathComponent(),
            withIntermediateDirectories: true
        )
        let sentinel = Data("{\"sentinel\":true}\n".utf8)
        try sentinel.write(to: zcodeConfig)

        // Spawn a real process whose image name is `zcode` (covers running-app detection).
        let fakeZCode = home.appendingPathComponent("zcode")
        try FileManager.default.copyItem(atPath: "/bin/sleep", toPath: fakeZCode.path)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: fakeZCode.path)
        let signer = Process()
        signer.executableURL = URL(fileURLWithPath: "/usr/bin/codesign")
        signer.arguments = ["--force", "--sign", "-", fakeZCode.path]
        try signer.run()
        signer.waitUntilExit()
        let process = Process()
        process.executableURL = fakeZCode
        process.arguments = ["30"]
        try process.run()
        defer {
            if process.isRunning { process.terminate() }
            process.waitUntilExit()
        }
        Thread.sleep(forTimeInterval: 0.5)

        guard let runtime = FFIBridge.Runtime(dataDir: dataDir.path) else {
            Issue.record("runtime allocation failed")
            return
        }
        let probe = runtime.dispatchJSON([
            "cmd": "hookup_probe_targets",
            "payload": ["zcode_config_path": zcodeConfig.path]
        ])
        #expect((probe["ok"] as? Bool) == true)
        #expect((probe["zcode_running"] as? Bool) == true, "\(probe)")
        #expect((probe["zcode_block_message"] as? String) == HookupNotices.zcodeBlockMessage)

        let preview = runtime.dispatchJSON([
            "cmd": "hookup_preview_batch",
            "payload": [
                "provider": "volcengine",
                "plan_scope": "coding_plan",
                "region": "cn-beijing",
                "targets": [[
                    "cli_target": "zcode",
                    "config_path": zcodeConfig.path,
                    "model": "ark-code-latest",
                    "api_key": "sk-test-zcode-block",
                    "base_url": "https://ark.cn-beijing.volces.com/api/coding/v3"
                ]]
            ]
        ])
        #expect((preview["ok"] as? Bool) == false)
        #expect(((preview["error_zh"] as? String) ?? "").contains(HookupNotices.zcodeBlockMessage))

        let apply = runtime.dispatchJSON([
            "cmd": "hookup_apply_batch",
            "payload": [
                "provider": "volcengine",
                "plan_scope": "coding_plan",
                "targets": [[
                    "cli_target": "zcode",
                    "config_path": zcodeConfig.path,
                    "model": "ark-code-latest",
                    "api_key": "sk-test-zcode-block",
                    "base_url": "https://ark.cn-beijing.volces.com/api/coding/v3"
                ]]
            ]
        ])
        #expect((apply["ok"] as? Bool) == false)
        let after = try Data(contentsOf: zcodeConfig)
        #expect(after == sentinel, "ZCode running block must write 0 bytes")

        // A store guard also refuses before dispatch when ZCode is running.
        let store = HookupStore(runtime: runtime, homeDirectory: home)
        store.zcodeRunning = true
        store.selectedIds = ["zcode"]
        #expect(store.applyBatch() == false)
        #expect(store.lastError == HookupNotices.zcodeBlockMessage)
        #expect(try Data(contentsOf: zcodeConfig) == sentinel)
        runtime.freeHandle()
    }

    @Test func d39BlocksApiV3PaygEndpoint() throws {
        enableMockEnvironment()
        let dataDir = makeTempDir("d39-data")
        let home = makeTempDir("d39-home")
        defer {
            try? FileManager.default.removeItem(at: dataDir)
            try? FileManager.default.removeItem(at: home)
        }
        guard let runtime = FFIBridge.Runtime(dataDir: dataDir.path) else {
            Issue.record("runtime allocation failed")
            return
        }
        let configPath = HookupPayloadBuilder.configPath(for: "claude", home: home).path
        let preview = runtime.dispatchJSON([
            "cmd": "hookup_preview_batch",
            "payload": [
                "provider": "volcengine",
                "plan_scope": "coding_plan",
                "region": "cn-beijing",
                "targets": [[
                    "cli_target": "claude",
                    "config_path": configPath,
                    "model": "ark-code-latest",
                    "api_key": "sk-test-d39-block",
                    "base_url": "https://ark.cn-beijing.volces.com/api/v3"
                ]]
            ]
        ])
        #expect((preview["ok"] as? Bool) == false)
        let error = (preview["error_zh"] as? String) ?? ""
        #expect(error.contains("/api/v3") || error.contains("按量计费端点"), "\(error)")
        #expect(!FileManager.default.fileExists(atPath: configPath))
        runtime.freeHandle()
    }

    @Test func batchPreviewApplyRollbackAndClaudeRestoreUseDispatch() throws {
        enableMockEnvironment()
        let dataDir = makeTempDir("batch-data")
        let home = makeTempDir("batch-home")
        defer {
            try? FileManager.default.removeItem(at: dataDir)
            try? FileManager.default.removeItem(at: home)
        }
        let configPath = HookupPayloadBuilder.configPath(for: "claude", home: home).path
        let payload = HookupPayloadBuilder.batchPayload(
            targetIds: ["claude"],
            home: home,
            provider: "volcengine",
            accountId: "default_volcengine",
            planScope: "coding_plan",
            region: "cn-beijing",
            model: "ark-code-latest",
            apiKey: "sk-test-batch-key",
            baseUrl: "https://ark.cn-beijing.volces.com/api/coding",
            envKey: "",
            apiMode: "",
            authStyle: ""
        )
        guard let runtime = FFIBridge.Runtime(dataDir: dataDir.path) else {
            Issue.record("runtime allocation failed")
            return
        }
        let preview = runtime.dispatchJSON([
            "cmd": "hookup_preview_batch",
            "payload": payload
        ])
        #expect((preview["ok"] as? Bool) == true, "\(preview)")
        let planId = (preview["plan_id"] as? String) ?? ""
        #expect(!planId.isEmpty)
        let entries = preview["entries"] as? [[String: Any]] ?? []
        #expect(entries.count == 1)
        #expect((entries.first?["cli_target"] as? String) == "claude")
        let disclosures = preview["disclosures"] as? [String] ?? []
        #expect(!disclosures.isEmpty)
        #expect(!String(describing: preview).contains("sk-test-batch-key"))

        let apply = runtime.dispatchJSON([
            "cmd": "hookup_apply_batch",
            "payload": ["plan_id": planId]
        ])
        #expect((apply["ok"] as? Bool) == true, "\(apply)")
        let applied = apply["applied_clis"] as? [String] ?? []
        #expect(applied.contains("claude"))
        let journalId = apply["journal_id"] as? String
        #expect(journalId?.isEmpty == false)
        #expect(FileManager.default.fileExists(atPath: configPath))

        let rollback = runtime.dispatchJSON([
            "cmd": "hookup_rollback",
            "payload": ["journal_id": journalId ?? ""]
        ])
        #expect((rollback["ok"] as? Bool) == true, "\(rollback)")

        let restore = runtime.dispatchJSON([
            "cmd": "hookup_claude_restore",
            "payload": ["settings_path": configPath]
        ])
        #expect((restore["ok"] as? Bool) == true, "\(restore)")
        runtime.freeHandle()
    }


    @Test func hookupInferenceKeyUsesWriteOnlyVault() throws {
        enableMockEnvironment()
        let dataDir = makeTempDir("vault-key")
        defer { try? FileManager.default.removeItem(at: dataDir) }
        guard let runtime = FFIBridge.Runtime(dataDir: dataDir.path) else {
            Issue.record("runtime allocation failed")
            return
        }
        let store = HookupStore(runtime: runtime, homeDirectory: dataDir)
        #expect(store.saveInferenceKey)
        store.keyVault.setDraft("sk-inference-vault-key-4321")
        store.keyVault.toggleReveal()
        #expect(store.keyVault.revealed)
        #expect(store.persistInferenceKeyIfNeeded())
        #expect(store.keyVault.saved)
        #expect(store.keyVault.draft.isEmpty, "vault persistence never backfills plaintext")
        #expect(store.keyVault.revealed == false)
        #expect(store.keyVault.maskedSuffix?.contains("•••") == true)
        #expect(store.vaultSaved)
        #expect(store.clearSavedInferenceKey())
        #expect(!store.vaultSaved)
        #expect(!store.keyVault.saved)
        runtime.freeHandle()
    }

    @Test func payloadBuilderResolvesNineConfigPaths() {
        let home = URL(fileURLWithPath: "/tmp/tpm-home", isDirectory: true)
        let paths = HookupTargets.ordered.map {
            HookupPayloadBuilder.configPath(for: $0.id, home: home).path
        }
        #expect(paths[0].hasSuffix("/.claude/settings.json"))
        #expect(paths[1].hasSuffix("/.codex/config.toml"))
        #expect(paths[2].hasSuffix("/.hermes/config.yaml"))
        #expect(paths[3].hasSuffix("/.openclaw/openclaw.json"))
        #expect(paths[4].hasSuffix("/.config/opencode/opencode.json"))
        #expect(paths[5].hasSuffix("/.kimi-code/config.toml"))
        #expect(paths[6].hasSuffix("/.zcode/v2/provider_config.json"))
        #expect(paths[7].hasSuffix("/.minimax/config.yaml"))
        #expect(paths[8].hasSuffix("/.qwen/settings.json"))
    }
}
