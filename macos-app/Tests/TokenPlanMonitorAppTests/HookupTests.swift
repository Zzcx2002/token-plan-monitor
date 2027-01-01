import Foundation
import Testing
@testable import TokenPlanMonitorApp

@MainActor
@Suite(.serialized) struct HookupTests {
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
        let sentinel = Data("{\"schemaVersion\":1,\"config\":{},\"sentinel\":true}\n".utf8)
        try sentinel.write(to: zcodeConfig)

        // Compile a native host-arch helper whose image name is `zcode`
        // (covers running-app detection; no symlink or `#!` script so
        // proc_pidpath resolves to basename `zcode`).
        let zcodeSource = home.appendingPathComponent("zcode.c")
        let fakeZCode = home.appendingPathComponent("zcode")
        let zcodeSourceText = "#include <unistd.h>\nint main(void) { char r = 'R'; (void)write(1, &r, 1); sleep(30); return 0; }\n"
        try Data(zcodeSourceText.utf8).write(to: zcodeSource)
        let compiler = Process()
        compiler.executableURL = URL(fileURLWithPath: "/usr/bin/cc")
        compiler.arguments = [zcodeSource.path, "-o", fakeZCode.path]
        try compiler.run()
        compiler.waitUntilExit()
        #expect(compiler.terminationStatus == 0, "cc failed to compile zcode helper")
        let readyPipe = Pipe()
        let process = Process()
        process.executableURL = fakeZCode
        process.arguments = []
        process.standardOutput = readyPipe
        try process.run()
        let readyByte = readyPipe.fileHandleForReading.readData(ofLength: 1)
        #expect(readyByte == Data("R".utf8), "zcode helper must emit readiness byte 'R' before probing")
        #expect(process.isRunning, "compiled zcode helper must stay running")
        // Registered after the top-level cleanup defer: LIFO ordering terminates
        // and reaps the child before `home` (holding the binary) is removed.
        defer {
            if process.isRunning { process.terminate() }
            process.waitUntilExit()
        }

        guard let runtime = FFIBridge.Runtime(dataDir: dataDir.path) else {
            Issue.record("runtime allocation failed")
            return
        }
        var probe: [String: Any] = [:]
        let probeDeadline = Date().addingTimeInterval(2.0)
        while true {
            probe = runtime.dispatchJSON([
                "cmd": "hookup_probe_targets",
                "payload": ["zcode_config_path": zcodeConfig.path]
            ])
            let pids = probe["zcode_pids"] as? [Int] ?? []
            if (probe["zcode_running"] as? Bool) == true && !pids.isEmpty { break }
            if Date() >= probeDeadline { break }
            Thread.sleep(forTimeInterval: 0.05)
        }
        #expect((probe["ok"] as? Bool) == true)
        #expect((probe["zcode_probe_error"] as? Bool) != true, "unexpected probe error fallback: \(probe)")
        #expect((probe["zcode_lock_present"] as? Bool) == false, "process test should not trigger via .lock: \(probe)")
        let matchedPids = probe["zcode_pids"] as? [Int] ?? []
        #expect(
            (probe["zcode_running"] as? Bool) == true,
            "zcode_running not detected within 2.0s: isRunning=\(process.isRunning) terminationReason=\(String(describing: process.terminationReason)) terminationStatus=\(process.terminationStatus) probe=\(probe)"
        )
        #expect(!matchedPids.isEmpty, "\(probe)")
        #expect(matchedPids.contains(Int(process.processIdentifier)), "expected fake zcode pid \(process.processIdentifier) in \(matchedPids)")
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
        #expect(((apply["error_zh"] as? String) ?? "").contains(HookupNotices.zcodeBlockMessage))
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

    @Test func zcodeLockDirBlocksWriteWithoutLiveProcess() throws {
        enableMockEnvironment()
        let dataDir = makeTempDir("zcode-lock-data")
        let home = makeTempDir("zcode-lock-home")
        defer {
            try? FileManager.default.removeItem(at: dataDir)
            try? FileManager.default.removeItem(at: home)
        }
        let zcodeConfig = home.appendingPathComponent(".zcode/v2/provider_config.json")
        let lockDir = home.appendingPathComponent(".zcode/v2/provider_config.json.lock")
        try FileManager.default.createDirectory(at: lockDir, withIntermediateDirectories: true)
        let sentinel = Data("{\"schemaVersion\":1,\"lockTest\":true}\n".utf8)
        try sentinel.write(to: zcodeConfig)

        guard let runtime = FFIBridge.Runtime(dataDir: dataDir.path) else {
            Issue.record("runtime allocation failed")
            return
        }
        let probe = runtime.dispatchJSON([
            "cmd": "hookup_probe_targets",
            "payload": ["zcode_config_path": zcodeConfig.path]
        ])
        #expect((probe["ok"] as? Bool) == true)
        #expect((probe["zcode_probe_error"] as? Bool) != true, "\(probe)")
        #expect((probe["zcode_running"] as? Bool) == true)
        #expect((probe["zcode_lock_present"] as? Bool) == true)
        #expect((probe["zcode_block_message"] as? String) == HookupNotices.zcodeBlockMessage)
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
        let configPath = home.appendingPathComponent(".claude/settings.json").path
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
        let configPath = home.appendingPathComponent(".claude/settings.json").path
        let claudeTarget = ResolvedHookupTargetModel(
            cliTarget: "claude",
            configPath: configPath,
            authProfilesPath: nil,
            modelsPath: nil,
            apiMode: "anthropic_messages",
            baseUrl: "https://ark.cn-beijing.volces.com/api/coding",
            envOverrideUsed: nil,
            supportsRestoreDefault: true
        )
        let payload = HookupPayloadBuilder.batchPayload(
            targetIds: ["claude"],
            resolvedTargets: ["claude": claudeTarget],
            provider: "volcengine",
            accountId: "default_volcengine",
            planScope: "coding_plan",
            region: "cn-beijing",
            model: "ark-code-latest",
            apiKey: "sk-test-batch-key",
            envKey: ""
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

    @Test func resolveContextReturnsNineConfigPathsFromRust() throws {
        enableMockEnvironment()
        let dataDir = makeTempDir("ctx-data")
        let home = makeTempDir("ctx-home")
        defer {
            try? FileManager.default.removeItem(at: dataDir)
            try? FileManager.default.removeItem(at: home)
        }
        guard let runtime = FFIBridge.Runtime(dataDir: dataDir.path) else {
            Issue.record("runtime allocation failed")
            return
        }
        let store = HookupStore(runtime: runtime, homeDirectory: home)
        #expect(store.resolveContext())
        let paths = HookupTargets.ordered.map { store.resolvedTargets[$0.id]?.configPath ?? "" }
        #expect(paths[0].hasSuffix("/.claude/settings.json"))
        #expect(paths[1].hasSuffix("/.codex/config.toml"))
        #expect(paths[2].hasSuffix("/.hermes/config.yaml"))
        #expect(paths[3].hasSuffix("/.openclaw/openclaw.json"))
        #expect(paths[4].hasSuffix("/.config/opencode/opencode.json"))
        #expect(paths[5].hasSuffix("/.kimi-code/config.toml"))
        #expect(paths[6].hasSuffix("/.zcode/v2/provider_config.json"))
        #expect(paths[7].hasSuffix("/.minimax/config.yaml"))
        #expect(paths[8].hasSuffix("/.qwen/settings.json"))
        #expect(store.resolvedTargets["openclaw"]?.modelsPath?.contains("/agents/main/") == true)
        runtime.freeHandle()
    }
}
