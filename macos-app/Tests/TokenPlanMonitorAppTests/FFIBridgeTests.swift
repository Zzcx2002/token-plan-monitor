import Foundation
import Testing
@testable import TokenPlanMonitorApp

@Suite struct FFIBridgeTests {
    private func makeTempDir(_ tag: String) -> URL {
        let url = FileManager.default.temporaryDirectory
            .appendingPathComponent("tpm-ffi-test-\(tag)-\(UUID().uuidString)", isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func enableMockEnvironment() {
        setenv("TPM_TEST_NO_ACTIVATE", "1", 1)
        setenv("TPM_MOCK_VAULT", "1", 1)
    }

    @Test func ffiV2BridgeExercisesAllSymbolsAndFreesAllocations() throws {
        enableMockEnvironment()
        let dataDir = makeTempDir("exercise")
        defer { try? FileManager.default.removeItem(at: dataDir) }

        let snapshot = try FFIBridge.exercise(dataDir: dataDir.path)
        #expect(snapshot.abiVersion == 2)
        #expect(snapshot.abiVersion == FFIBridge.expectedABIVersion)
        #expect(snapshot.scopeHash.count == 16)
        #expect(snapshot.scopeHash.allSatisfy { $0.isHexDigit })
        #expect(snapshot.snapshotJSON.contains("\"abi_version\":2"))
        #expect(snapshot.snapshotJSON.contains("\"scope_hash\""))
        #expect(snapshot.refreshCount >= 1)
        #expect(snapshot.callbackHits >= 1)
        #expect(snapshot.callbackKinds.contains(TpmEventKind.snapshotUpdated.rawValue))
        #expect(snapshot.ownedStringsOutstanding == 0)
        #expect(snapshot.activeAllocations == 0)
        #expect(snapshot.runtimeFreed)
        #expect(snapshot.selfCheckJSON.contains("\"ok\":true"))
        #expect(snapshot.vaultWrite.ok)
        #expect(snapshot.vaultWrite.saved)
        #expect(snapshot.vaultWrite.maskedSuffix?.contains("•••") == true)
        #expect(!snapshot.snapshotJSON.contains("sk-test-write-only-canary-0000"))
        #expect(!snapshot.dispatchJSON.isEmpty)
        #expect(snapshot.cliHookExitCode >= 0)
        #expect(FileManager.default.fileExists(atPath: dataDir.path))
        #expect(FileManager.default.fileExists(atPath: dataDir.appendingPathComponent("agent-state").path))
        #expect(TpmEventKind.allCases.map(\.rawValue) == [1, 2, 3, 4, 5])
        #expect(FFIBridge.productionSymbols.count == 14)
    }

    @Test func writeOnlyVaultNeverLeaksPlaintextOrBackfills() throws {
        enableMockEnvironment()
        let dataDir = makeTempDir("vault")
        defer { try? FileManager.default.removeItem(at: dataDir) }
        guard let runtime = FFIBridge.Runtime(dataDir: dataDir.path) else {
            Issue.record("runtime allocation failed")
            return
        }
        let canary = "sk-canary-plan-secret-99887766"
        let response = runtime.vaultWriteJSON([
            "op": "save_manual_hookup_key",
            "provider": "volcengine",
            "api_key": canary
        ])
        #expect(response.ok)
        #expect(response.saved)
        #expect(response.maskedSuffix?.contains("•••") == true)
        #expect(response.errorZh == nil)
        #expect(response.maskedSuffix != canary)
        let snapshotJSON = try runtime.snapshotJSON()
        #expect(!snapshotJSON.contains(canary))
        let history = runtime.dispatchJSON(["cmd": "query_history"])
        #expect((history["ok"] as? Bool) == true)
        let encoded = String(describing: history)
        #expect(!encoded.contains(canary))
        let selfCheck = runtime.selfCheckJSON(skipVault: false)
        #expect(selfCheck.contains("\"ok\":true"))
        #expect(!selfCheck.contains(canary))
        #expect(runtime.vaultWriteJSON([
            "op": "delete_manual_hookup_key",
            "provider": "volcengine"
        ]).ok)
        let probe = runtime.withReleasedRuntime { FFIBridge.activeAllocationsProbe() }
        #expect(probe <= 0 || probe == 0)
    }

    @Test func appearanceExtraRoundTripsLosslesslyThroughDispatch() throws {
        enableMockEnvironment()
        let dataDir = makeTempDir("appearance")
        defer { try? FileManager.default.removeItem(at: dataDir) }
        guard let runtime = FFIBridge.Runtime(dataDir: dataDir.path) else {
            Issue.record("runtime allocation failed")
            return
        }
        let save1 = runtime.dispatchJSON([
            "cmd": "save_config",
            "payload": [
                "appearance": [
                    "theme": "light",
                    "dashboard_density": "bento",
                    "color_palette": "nord",
                    "card_tab_mode": "metered",
                    "future_m2_flag": ["nested": 42, "keep": true]
                ]
            ]
        ])
        #expect((save1["ok"] as? Bool) == true, "\(save1)")
        let save2 = runtime.dispatchJSON([
            "cmd": "save_config",
            "payload": ["appearance": ["theme": "dark"]]
        ])
        #expect((save2["ok"] as? Bool) == true, "\(save2)")

        let appearanceURL = dataDir.appendingPathComponent("appearance.json")
        let data = try Data(contentsOf: appearanceURL)
        let obj = try JSONSerialization.jsonObject(with: data) as? [String: Any] ?? [:]
        #expect((obj["theme"] as? String) == "dark")
        #expect((obj["dashboard_density"] as? String) == "bento")
        #expect((obj["color_palette"] as? String) == "nord")
        #expect((obj["card_tab_mode"] as? String) == "metered")
        let future = obj["future_m2_flag"] as? [String: Any]
        #expect((future?["nested"] as? Int) == 42)
        #expect((future?["keep"] as? Bool) == true)
        runtime.freeHandle()
    }

    @Test func emptyDataDirIsRejected() {
        do {
            _ = try FFIBridge.exercise(dataDir: "   ")
            Issue.record("expected invalid data dir error")
        } catch {
            #expect(error is FFIBridgeError)
        }
    }

    @Test func liveRuntimeSnapshotMatchesV2ContractAndDecodesCleanly() throws {
        enableMockEnvironment()
        let dataDir = makeTempDir("v2-contract")
        defer { try? FileManager.default.removeItem(at: dataDir) }
        guard let runtime = FFIBridge.Runtime(dataDir: dataDir.path) else {
            Issue.record("runtime allocation failed")
            return
        }
        let doc = try SnapshotV2ContractTests.loadContractDocument()
        let objects = try #require(doc["objects"] as? [String: Any])
        let rootSchema = try #require(objects["SnapshotRootDto"] as? [String: Any])
        let requiredKeys = try #require(rootSchema["required"] as? [String: Any])
        let bannedKeys = Set(try #require(doc["banned_display_keys"] as? [String]))

        let json = try runtime.snapshotJSON()
        let data = try #require(json.data(using: .utf8))
        let rawObj = try #require(try JSONSerialization.jsonObject(with: data) as? [String: Any])
        #expect((rawObj["abi_version"] as? Int) == 2)
        for key in requiredKeys.keys {
            #expect(rawObj.keys.contains(key), "live snapshot missing required key \(key)")
        }
        SnapshotV2ContractTests.assertNoBannedDisplayKeys(rawObj, banned: bannedKeys)

        let decoded = try #require(FFIModelAdapter.snapshot(fromJSON: json))
        #expect(decoded.abiVersion == 2)
        #expect(decoded.metered != nil)
        #expect(decoded.dashboard != nil)
        #expect(decoded.historyDetail != nil)
        #expect(decoded.configSettings != nil)
        #expect(decoded.meteredPrefs != nil)
        #expect(decoded.agentsConfig != nil)
        #expect(decoded.widgetRawData != nil)

        let probe = runtime.withReleasedRuntime { FFIBridge.activeAllocationsProbe() }
        #expect(probe == 0 || probe == -1)
    }
}
