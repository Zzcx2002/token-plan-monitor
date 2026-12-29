import CTpmFfi
import Foundation

enum FFIBridgeError: Error, CustomStringConvertible {
    case invalidDataDir
    case runtimeAllocationFailed
    case unexpectedABIVersion(UInt32)
    case invalidOwnedString
    case nonZeroOutstandingAllocations(Int64)

    var description: String {
        switch self {
        case .invalidDataDir: return "invalid data directory"
        case .runtimeAllocationFailed: return "tpm_runtime_new returned nil"
        case .unexpectedABIVersion(let v): return "unexpected FFI ABI version \(v)"
        case .invalidOwnedString: return "invalid TpmOwnedStr buffer"
        case .nonZeroOutstandingAllocations(let n): return "non-zero FFI allocations: \(n)"
        }
    }
}

struct FFISnapshot: Equatable {
    let abiVersion: UInt32
    let scopeHash: String
    let snapshotJSON: String
    let refreshCount: Int
    let callbackHits: Int
    let ownedStringsOutstanding: Int
    let activeAllocations: Int64
}

/// Safe Swift bridge to the frozen `libtpm_ffi.a` v1 C ABI.
/// Every `TpmOwnedStr` is released with `defer { tpm_str_free(...) }`.
enum FFIBridge {
    static let expectedABIVersion: UInt32 = 1

    static func defaultDataDirectory() -> String {
        if let env = ProcessInfo.processInfo.environment["TOKEN_PLAN_MONITOR_DATA_DIR"],
           !env.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        {
            return env
        }
        return NSHomeDirectory() + "/Library/Application Support/TokenPlanMonitor"
    }

    private final class CallbackBox {
        var hits = 0
    }

    /// Exercise the v1 bridge end to end: ABI version, runtime allocation, scope hash,
    /// JSON snapshot, callback registration/refresh, and leak-free string release.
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

        let runtime = resolvedDir.withCString { tpm_runtime_new($0) }
        guard let runtime = runtime else {
            throw FFIBridgeError.runtimeAllocationFailed
        }
        defer { tpm_runtime_free(runtime) }

        var outstanding = 0
        var scopeHash = ""
        var snapshotJSON = ""
        var callbackHits = 0
        var registerStatus: Int32 = -1
        var refreshCount = 0

        let box = CallbackBox()
        let context = Unmanaged.passUnretained(box).toOpaque()
        let callback: TpmEventCallback = { ctx, kind, revision in
            guard let ctx = ctx else { return }
            let target = Unmanaged<CallbackBox>.fromOpaque(ctx).takeUnretainedValue()
            // TPM_EVENT_SNAPSHOT_UPDATED == 1 from include/tpm_ffi.h.
            if kind == 1 && revision >= 2 {
                target.hits += 1
            }
        }
        registerStatus = tpm_runtime_register_callback(runtime, callback, context)
        if registerStatus == 0 {
            if tpm_runtime_refresh(runtime) == 0 {
                refreshCount += 1
            }
            callbackHits = box.hits
            _ = tpm_runtime_register_callback(runtime, nil, nil)
        }

        var scopeOwned = tpm_runtime_scope_hash(runtime)
        scopeHash = consumeOwnedStringInPlace(
            &scopeOwned,
            outstanding: &outstanding
        )
        var snapshotOwned = tpm_runtime_snapshot_json(runtime)
        snapshotJSON = consumeOwnedStringInPlace(
            &snapshotOwned,
            outstanding: &outstanding
        )

        let probe = tpm_active_allocations_optional()
        if probe >= 0 && probe != 0 {
            throw FFIBridgeError.nonZeroOutstandingAllocations(probe)
        }
        guard outstanding == 0 else {
            throw FFIBridgeError.nonZeroOutstandingAllocations(Int64(outstanding))
        }
        guard !scopeHash.isEmpty, !snapshotJSON.isEmpty else {
            throw FFIBridgeError.invalidOwnedString
        }
        return FFISnapshot(
            abiVersion: abi,
            scopeHash: scopeHash,
            snapshotJSON: snapshotJSON,
            refreshCount: refreshCount,
            callbackHits: callbackHits,
            ownedStringsOutstanding: outstanding,
            activeAllocations: probe
        )
    }

    private static func consumeOwnedStringInPlace(
        _ owned: inout TpmOwnedStr,
        outstanding: inout Int
    ) -> String {
        let hasAllocation = owned.ptr != nil
        if hasAllocation { outstanding += 1 }
        defer { tpm_str_free(owned); if hasAllocation { outstanding -= 1 } }
        guard let ptr = owned.ptr, owned.len > 0 else {
            return ""
        }
        let buffer = UnsafeRawBufferPointer(start: UnsafeRawPointer(ptr), count: owned.len)
        return String(bytes: buffer, encoding: .utf8) ?? ""
    }
}
