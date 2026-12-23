/* Generated contract header matching rust/crates/tpm-ffi/src/lib.rs (ABI v1). */
#ifndef TPM_FFI_H
#define TPM_FFI_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/** Frozen C-ABI contract version. */
#define TPM_FFI_ABI_VERSION 1u

/** Event kind delivered to `TpmEventCallback`. */
enum TpmEventKind {
    TPM_EVENT_SNAPSHOT_UPDATED = 1,
    TPM_EVENT_REFRESH_FAILED = 2,
};
typedef uint32_t TpmEventKind;

/** Opaque runtime handle owned by foreign callers and freed via `tpm_runtime_free`. */
typedef struct TpmRuntime TpmRuntime;

/** Heap-allocated NUL-terminated UTF-8 string returned across FFI; free via `tpm_str_free`. */
typedef struct TpmOwnedStr {
    char *ptr;
    size_t len;
} TpmOwnedStr;

/** Callback invoked when runtime state revision changes. */
typedef void (*TpmEventCallback)(void *ctx, uint32_t kind, uint64_t revision);

/** Return the compiled C-ABI version (`TPM_FFI_ABI_VERSION = 1`). */
uint32_t tpm_ffi_abi_version(void);

/** Allocate a new `TpmRuntime` scoped to `data_dir_utf8` (or default when NULL). */
TpmRuntime *tpm_runtime_new(const char *data_dir_utf8);

/** Free a `TpmRuntime` handle previously allocated by `tpm_runtime_new`. NULL is a no-op. */
void tpm_runtime_free(TpmRuntime *runtime);

/** Compute the 16-hex scope hash for `runtime`'s data directory. */
TpmOwnedStr tpm_runtime_scope_hash(const TpmRuntime *runtime);

/** Serialize an immutable JSON snapshot of `runtime` state. Free with `tpm_str_free`. */
TpmOwnedStr tpm_runtime_snapshot_json(const TpmRuntime *runtime);

/** Register or clear (`callback = NULL`) the event notification callback. */
int32_t tpm_runtime_register_callback(TpmRuntime *runtime, TpmEventCallback callback, void *ctx);

/** Trigger a synchronous state refresh, bump revision, and notify registered callback. */
int32_t tpm_runtime_refresh(TpmRuntime *runtime);

/** Release a `TpmOwnedStr` returned by `tpm-ffi`. NULL `ptr` is a safe no-op. */
void tpm_str_free(TpmOwnedStr owned);

#ifdef TPM_FFI_TEST_PROBES
/** Deterministic FFI panic-containment probe: returns `0` normally, `-1` if panicked. */
int32_t tpm_ffi_catch_unwind_probe(bool should_panic);

/** Panic-injection stress helper: optionally panics inside runtime boundary, returns `-1` if caught. */
int32_t tpm_runtime_inject_panic(TpmRuntime *runtime, bool should_panic);

/** Return active (unfreed) allocations tracked by `tpm-ffi` (`TpmRuntime` + `TpmOwnedStr`). */
uint64_t tpm_ffi_active_allocations(void);
#endif /* TPM_FFI_TEST_PROBES */

#ifdef __cplusplus
}  /* extern "C" */
#endif

#endif /* TPM_FFI_H */
