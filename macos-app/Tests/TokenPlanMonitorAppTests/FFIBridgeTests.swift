import Foundation
import Testing
@testable import TokenPlanMonitorApp

@Suite struct FFIBridgeTests {
    @Test func ffiV1BridgeExerciseFreesAllOwnedStrings() throws {
        let base = FileManager.default.temporaryDirectory
        let dataDir = base.appendingPathComponent(
            "tpm-ffi-test-\(UUID().uuidString)",
            isDirectory: true
        )
        defer { try? FileManager.default.removeItem(at: dataDir) }

        let snapshot = try FFIBridge.exercise(dataDir: dataDir.path)
        #expect(snapshot.abiVersion == 1)
        #expect(snapshot.abiVersion == FFIBridge.expectedABIVersion)
        #expect(snapshot.scopeHash.count == 16)
        #expect(snapshot.scopeHash.allSatisfy { $0.isHexDigit })
        #expect(snapshot.snapshotJSON.contains("\"abi_version\":1"))
        #expect(snapshot.snapshotJSON.contains("\"scope_hash\""))
        #expect(snapshot.refreshCount >= 1)
        #expect(snapshot.callbackHits == 1)
        #expect(snapshot.ownedStringsOutstanding == 0)
        #expect(snapshot.activeAllocations == -1 || snapshot.activeAllocations == 0)
        #expect(FileManager.default.fileExists(atPath: dataDir.path))
    }

    @Test func emptyDataDirIsRejected() {
        do {
            _ = try FFIBridge.exercise(dataDir: "   ")
            Issue.record("expected invalid data dir error")
        } catch {
            #expect(error is FFIBridgeError)
        }
    }
}
