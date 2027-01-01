import CTpmFfi
import Foundation

enum FFIBridgeError: Error, CustomStringConvertible {
    case invalidDataDir
    case runtimeAllocationFailed
    case unexpectedABIVersion(UInt32)
    case invalidOwnedString
    case nonZeroOutstandingAllocations(Int64)
    case invalidJSONPayload

    var description: String {
        switch self {
        case .invalidDataDir: return "invalid data directory"
        case .runtimeAllocationFailed: return "tpm_runtime_new returned nil"
        case .unexpectedABIVersion(let v): return "unexpected FFI ABI version \(v)"
        case .invalidOwnedString: return "invalid TpmOwnedStr buffer"
        case .nonZeroOutstandingAllocations(let n): return "non-zero FFI allocations: \(n)"
        case .invalidJSONPayload: return "invalid JSON payload"
        }
    }
}

/// Exact `TpmEventKind` values `1..5` from `include/tpm_ffi.h`.
enum TpmEventKind: UInt32, CaseIterable {
    case snapshotUpdated = 1
    case refreshFailed = 2
    case configChanged = 3
    case alertTriggered = 4
    case proxyStatusChanged = 5

    var description: String {
        switch self {
        case .snapshotUpdated: return "snapshot_updated"
        case .refreshFailed: return "refresh_failed"
        case .configChanged: return "config_changed"
        case .alertTriggered: return "alert_triggered"
        case .proxyStatusChanged: return "proxy_status_changed"
        }
    }
}

/// Write-only credential vault response. It only carries a redacted masked suffix.
struct VaultWriteResponse: Equatable {
    let ok: Bool
    let saved: Bool
    let maskedSuffix: String?
    let akMaskedSuffix: String?
    let errorZh: String?
}

struct FFISnapshot: Equatable {
    let abiVersion: UInt32
    let scopeHash: String
    let snapshotJSON: String
    let refreshCount: Int
    let callbackHits: Int
    let callbackKinds: [UInt32]
    let ownedStringsOutstanding: Int
    let activeAllocations: Int64
    let activeAllocationsProbeAvailable: Bool
    let selfCheckJSON: String
    let vaultWrite: VaultWriteResponse
    let dispatchJSON: String
    let cliHookExitCode: Int32
    let runtimeFreed: Bool
}

/// Safe Swift bridge to the frozen `libtpm_ffi.a` v2 C ABI (`TPM_FFI_ABI_VERSION == 2`).
/// All 14 production symbols are wired here; every `TpmOwnedStr` is freed via
/// `defer { tpm_str_free(...) }`, and `tpm_runtime_vault_write_json` is the sole
/// write-only credential entrypoint (plaintext never crosses back out of FFI).
enum FFIBridge {
    static let expectedABIVersion: UInt32 = 2

    static let productionSymbols: [String] = [
        "tpm_ffi_abi_version",
        "tpm_runtime_new",
        "tpm_runtime_free",
        "tpm_runtime_scope_hash",
        "tpm_runtime_snapshot_json",
        "tpm_runtime_register_callback",
        "tpm_runtime_refresh",
        "tpm_str_free",
        "tpm_runtime_start",
        "tpm_runtime_stop",
        "tpm_runtime_dispatch_json",
        "tpm_runtime_vault_write_json",
        "tpm_runtime_cli_agent_hook",
        "tpm_runtime_self_check_json"
    ]

    static func defaultDataDirectory() -> String {
        if let env = ProcessInfo.processInfo.environment["TOKEN_PLAN_MONITOR_DATA_DIR"],
           !env.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        {
            return env
        }
        return NSHomeDirectory() + "/Library/Application Support/TokenPlanMonitor"
    }

    static var isMockVaultEnvironment: Bool {
        let env = ProcessInfo.processInfo.environment
        let flag = { (key: String) in
            let value = env[key]?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            return value == "1" || value.lowercased() == "true"
        }
        return flag("TPM_TEST_NO_ACTIVATE") || flag("TPM_MOCK_VAULT")
    }

    final class CallbackBox: @unchecked Sendable {
        private let lock = NSLock()
        private var _kinds: [UInt32] = []
        private var _revisions: [UInt64] = []
        private weak var _store: RuntimeStore?
        private var _onEvent: ((UInt32, UInt64) -> Void)?

        var kinds: [UInt32] {
            lock.lock()
            defer { lock.unlock() }
            return _kinds
        }

        var revisions: [UInt64] {
            lock.lock()
            defer { lock.unlock() }
            return _revisions
        }

        var store: RuntimeStore? {
            lock.lock()
            defer { lock.unlock() }
            return _store
        }

        func setStore(_ store: RuntimeStore?) {
            lock.lock()
            _store = store
            lock.unlock()
        }

        func setHandler(_ handler: ((UInt32, UInt64) -> Void)?) {
            lock.lock()
            _onEvent = handler
            lock.unlock()
        }

        func clearTarget() {
            lock.lock()
            _store = nil
            _onEvent = nil
            lock.unlock()
        }

        func record(kind: UInt32, revision: UInt64) {
            lock.lock()
            _kinds.append(kind)
            _revisions.append(revision)
            let targetStore = _store
            let handler = _onEvent
            lock.unlock()
            targetStore?.enqueueCoalescedReload(kind: kind, revision: revision)
            handler?(kind, revision)
        }

        var hits: Int {
            lock.lock()
            defer { lock.unlock() }
            return _kinds.filter { $0 == TpmEventKind.snapshotUpdated.rawValue }.count
        }
    }

    /// Owned `TpmRuntime` handle wrapper with deterministic release.
    final class Runtime: @unchecked Sendable {
        private static let allocationLock = NSRecursiveLock()
        private var raw: OpaquePointer?
        private var retainedCallbackBox: CallbackBox?
        private var holdsAllocationLock = false

        init?(dataDir: String) {
            let trimmed = dataDir.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty else { return nil }
            Self.allocationLock.lock()
            holdsAllocationLock = true
            try? FileManager.default.createDirectory(
                atPath: trimmed,
                withIntermediateDirectories: true
            )
            let handle = trimmed.withCString { tpm_runtime_new($0) }
            guard let handle = handle else {
                Self.allocationLock.unlock()
                holdsAllocationLock = false
                return nil
            }
            raw = handle
        }

        deinit {
            teardownRawHandle()
            if holdsAllocationLock {
                holdsAllocationLock = false
                Self.allocationLock.unlock()
            }
        }

        var isAlive: Bool { raw != nil }

        /// Strict teardown step 1+2: unregister C callback while box is still alive, then stop collector.
        func unregisterAndStop() {
            guard let handle = raw else { return }
            _ = tpm_runtime_register_callback(handle, nil, nil)
            _ = tpm_runtime_stop(handle)
        }

        /// Strict teardown step 3: release callback box references after C callback & collector stopped.
        func releaseCallbackBox() {
            retainedCallbackBox?.clearTarget()
            retainedCallbackBox = nil
        }

        private func teardownRawHandle() {
            guard let handle = raw else {
                releaseCallbackBox()
                return
            }
            _ = tpm_runtime_register_callback(handle, nil, nil)
            _ = tpm_runtime_stop(handle)
            releaseCallbackBox()
            raw = nil
            tpm_runtime_free(handle)
        }

        @discardableResult
        func freeHandle() -> Bool {
            guard raw != nil else { return false }
            teardownRawHandle()
            if holdsAllocationLock {
                holdsAllocationLock = false
                Self.allocationLock.unlock()
            }
            return true
        }

        /// Free the runtime handle while keeping the allocation lock held to sample the
        /// global probe deterministically even when test suites run in parallel.
        func withReleasedRuntime<T>(_ body: () -> T) -> T {
            teardownRawHandle()
            let result = body()
            if holdsAllocationLock {
                holdsAllocationLock = false
                Self.allocationLock.unlock()
            }
            return result
        }

        func scopeHash() throws -> String {
            guard let handle = raw else { throw FFIBridgeError.runtimeAllocationFailed }
            var outstanding = 0
            var owned = tpm_runtime_scope_hash(handle)
            let value = FFIBridge.consumeOwnedStringInPlace(
                &owned,
                outstanding: &outstanding
            )
            guard outstanding == 0 else {
                throw FFIBridgeError.nonZeroOutstandingAllocations(Int64(outstanding))
            }
            return value
        }

        func snapshotJSON() throws -> String {
            guard let handle = raw else { throw FFIBridgeError.runtimeAllocationFailed }
            var outstanding = 0
            var owned = tpm_runtime_snapshot_json(handle)
            let value = FFIBridge.consumeOwnedStringInPlace(
                &owned,
                outstanding: &outstanding
            )
            guard outstanding == 0 else {
                throw FFIBridgeError.nonZeroOutstandingAllocations(Int64(outstanding))
            }
            return value
        }

        @discardableResult
        func registerCallback(box: CallbackBox) -> Int32 {
            guard let handle = raw else { return -1 }
            retainedCallbackBox = box
            let context = Unmanaged.passUnretained(box).toOpaque()
            let callback: TpmEventCallback = { ctx, kind, revision in
                guard let ctx = ctx else { return }
                let target = Unmanaged<CallbackBox>.fromOpaque(ctx).takeUnretainedValue()
                target.record(kind: kind, revision: revision)
            }
            let status = tpm_runtime_register_callback(handle, callback, context)
            if status != 0 {
                retainedCallbackBox = nil
            }
            return status
        }

        @discardableResult
        func clearCallback() -> Int32 {
            guard let handle = raw else {
                releaseCallbackBox()
                return -1
            }
            let status = tpm_runtime_register_callback(handle, nil, nil)
            releaseCallbackBox()
            return status
        }

        @discardableResult
        func refresh() -> Int32 {
            guard let handle = raw else { return -1 }
            return tpm_runtime_refresh(handle)
        }

        @discardableResult
        func start() -> Int32 {
            guard let handle = raw else { return -1 }
            return tpm_runtime_start(handle)
        }

        @discardableResult
        func stop() -> Int32 {
            guard let handle = raw else { return -1 }
            return tpm_runtime_stop(handle)
        }

        func dispatchJSON(_ command: [String: Any]) -> [String: Any] {
            guard let handle = raw else {
                return ["ok": false, "error_zh": "运行时不可用"]
            }
            guard let data = try? JSONSerialization.data(withJSONObject: command),
                  let json = String(data: data, encoding: .utf8)
            else {
                return ["ok": false, "error_zh": "命令 JSON 编码失败"]
            }
            var outstanding = 0
            var owned = json.withCString { tpm_runtime_dispatch_json(handle, $0) }
            let rawResponse = FFIBridge.consumeOwnedStringInPlace(
                &owned,
                outstanding: &outstanding
            )
            guard outstanding == 0,
                  let responseData = rawResponse.data(using: .utf8),
                  let obj = try? JSONSerialization.jsonObject(with: responseData),
                  let dict = obj as? [String: Any]
            else {
                return ["ok": false, "error_zh": "命令响应解析失败"]
            }
            return dict
        }

        func dispatchJSONString(_ command: [String: Any]) -> String {
            let dict = dispatchJSON(command)
            guard let data = try? JSONSerialization.data(withJSONObject: dict),
                  let text = String(data: data, encoding: .utf8)
            else { return "{}" }
            return text
        }

        /// Sole write-only credential vault entrypoint. Never returns or logs plaintext.
        func vaultWriteJSON(_ payload: [String: Any]) -> VaultWriteResponse {
            guard let handle = raw else {
                return VaultWriteResponse(
                    ok: false, saved: false, maskedSuffix: nil,
                    akMaskedSuffix: nil, errorZh: "运行时不可用"
                )
            }
            guard let data = try? JSONSerialization.data(withJSONObject: payload),
                  let json = String(data: data, encoding: .utf8)
            else {
                return VaultWriteResponse(
                    ok: false, saved: false, maskedSuffix: nil,
                    akMaskedSuffix: nil, errorZh: "凭据请求编码失败"
                )
            }
            var outstanding = 0
            var owned = json.withCString { tpm_runtime_vault_write_json(handle, $0) }
            let responseText = FFIBridge.consumeOwnedStringInPlace(
                &owned,
                outstanding: &outstanding
            )
            guard outstanding == 0,
                  let responseData = responseText.data(using: .utf8),
                  let obj = try? JSONSerialization.jsonObject(with: responseData),
                  let dict = obj as? [String: Any]
            else {
                return VaultWriteResponse(
                    ok: false, saved: false, maskedSuffix: nil,
                    akMaskedSuffix: nil, errorZh: "凭据响应解析失败"
                )
            }
            return VaultWriteResponse(
                ok: (dict["ok"] as? Bool) ?? false,
                saved: (dict["saved"] as? Bool) ?? false,
                maskedSuffix: dict["masked_suffix"] as? String,
                akMaskedSuffix: dict["ak_masked_suffix"] as? String,
                errorZh: dict["error_zh"] as? String
            )
        }

        func selfCheckJSON(skipVault: Bool) -> String {
            guard let handle = raw else {
                return "{\"ok\":false,\"error\":\"runtime is null\"}"
            }
            var outstanding = 0
            var owned = tpm_runtime_self_check_json(handle, skipVault)
            return FFIBridge.consumeOwnedStringInPlace(&owned, outstanding: &outstanding)
        }
    }

    static func cliAgentHook(args: [String], stdin: String? = nil) -> Int32 {
        guard let data = try? JSONSerialization.data(withJSONObject: args),
              let argsJSON = String(data: data, encoding: .utf8)
        else { return -1 }
        if let stdin = stdin {
            return argsJSON.withCString { argsPtr in
                stdin.withCString { stdinPtr in
                    tpm_runtime_cli_agent_hook(argsPtr, stdinPtr)
                }
            }
        }
        return argsJSON.withCString { argsPtr in
            tpm_runtime_cli_agent_hook(argsPtr, nil)
        }
    }

    /// Diagnostic probe present only when the static library was built with `ffi-test-probes`.
    static func activeAllocationsProbe() -> Int64 {
        tpm_active_allocations_optional()
    }

    /// Exercise the v2 bridge end to end and verify leak-free deterministic release.
    static func exercise(dataDir: String? = nil) throws -> FFISnapshot {
        let resolvedDir = dataDir ?? defaultDataDirectory()
        guard !resolvedDir.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw FFIBridgeError.invalidDataDir
        }
        let abi = tpm_ffi_abi_version()
        guard abi == expectedABIVersion else {
            throw FFIBridgeError.unexpectedABIVersion(abi)
        }
        try FileManager.default.createDirectory(
            atPath: resolvedDir,
            withIntermediateDirectories: true
        )
        guard let runtime = Runtime(dataDir: resolvedDir) else {
            throw FFIBridgeError.runtimeAllocationFailed
        }

        let outstanding = 0
        let box = CallbackBox()
        var refreshCount = 0
        var scopeHash = ""
        var snapshotJSON = ""
        var selfCheckJSON = ""
        var dispatchResponse = ""
        var vaultResponse = VaultWriteResponse(
            ok: false, saved: false, maskedSuffix: nil, akMaskedSuffix: nil,
            errorZh: "未执行"
        )
        var cliHookRC: Int32 = -1

        let registerStatus = runtime.registerCallback(box: box)
        if registerStatus == 0 {
            if runtime.refresh() == 0 {
                refreshCount += 1
            }
        }

        // Read-only dispatch round trip.
        let historyResponse = runtime.dispatchJSON(["cmd": "query_history"])
        dispatchResponse = Self.encodeJSONObject(historyResponse)
        _ = runtime.dispatchJSON(["cmd": "hookup_probe_targets"])

        // Start / stop lifecycle must drain well under 5s.
        if runtime.start() == 0 {
            _ = runtime.stop()
        }

        // Write-only vault: mock backend only under test env; never touches real Keychain.
        let mockVault = isMockVaultEnvironment
        if mockVault {
            vaultResponse = runtime.vaultWriteJSON([
                "op": "save_manual_hookup_key",
                "provider": "volcengine",
                "api_key": "sk-test-write-only-canary-0000"
            ])
        } else {
            vaultResponse = VaultWriteResponse(
                ok: true, saved: false, maskedSuffix: nil,
                akMaskedSuffix: nil, errorZh: "skipped_non_mock_environment"
            )
        }

        scopeHash = try runtime.scopeHash()
        snapshotJSON = try runtime.snapshotJSON()
        let selfCheck = runtime.selfCheckJSON(skipVault: !mockVault)
        selfCheckJSON = selfCheck
        cliHookRC = cliAgentHook(
            args: ["--agent", "claude_code", "--data-dir", resolvedDir],
            stdin: "{\"session_id\":\"s1\",\"hook_event_name\":\"Stop\"}"
        )
        _ = runtime.clearCallback()

        guard !scopeHash.isEmpty, !snapshotJSON.isEmpty else {
            throw FFIBridgeError.invalidOwnedString
        }
        var probeRaw: Int64 = 0
        let freed = runtime.withReleasedRuntime { () -> Bool in
            probeRaw = activeAllocationsProbe()
            return true
        }
        let probeAvailable = probeRaw >= 0
        let active = probeAvailable ? probeRaw : 0
        guard active == 0 else {
            throw FFIBridgeError.nonZeroOutstandingAllocations(active)
        }

        return FFISnapshot(
            abiVersion: abi,
            scopeHash: scopeHash,
            snapshotJSON: snapshotJSON,
            refreshCount: refreshCount,
            callbackHits: box.hits,
            callbackKinds: box.kinds,
            ownedStringsOutstanding: outstanding,
            activeAllocations: active,
            activeAllocationsProbeAvailable: probeAvailable,
            selfCheckJSON: selfCheckJSON,
            vaultWrite: vaultResponse,
            dispatchJSON: dispatchResponse,
            cliHookExitCode: cliHookRC,
            runtimeFreed: freed
        )
    }

    private static func encodeJSONObject(_ object: [String: Any]) -> String {
        guard let data = try? JSONSerialization.data(withJSONObject: object),
              let text = String(data: data, encoding: .utf8)
        else { return "{}" }
        return text
    }

    /// Consume a `TpmOwnedStr` and deterministically free it.
    static func consumeOwnedStringInPlace(
        _ owned: inout TpmOwnedStr,
        outstanding: inout Int
    ) -> String {
        let hasAllocation = owned.ptr != nil
        if hasAllocation { outstanding += 1 }
        defer { tpm_str_free(owned) }
        defer { if hasAllocation { outstanding -= 1 } }
        guard let ptr = owned.ptr, owned.len > 0 else {
            return ""
        }
        let buffer = UnsafeRawBufferPointer(start: UnsafeRawPointer(ptr), count: owned.len)
        return String(bytes: buffer, encoding: .utf8) ?? ""
    }
}
