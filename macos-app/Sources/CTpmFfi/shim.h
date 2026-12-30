#ifndef TPM_CTPM_FFI_SHIM_H
#define TPM_CTPM_FFI_SHIM_H

#include <stdint.h>
#include <dlfcn.h>

/* Single source of truth: the frozen FFI v2 contract header (0 diff). */
#include "../../../rust/crates/tpm-ffi/include/tpm_ffi.h"

/*
 * Optional diagnostic probe: present only when libtpm_ffi.a was built with
 * the `ffi-test-probes` feature. Resolved dynamically so default release
 * builds link cleanly and report -1 when the probe symbol is absent.
 */
static inline int64_t tpm_active_allocations_optional(void) {
    void *symbol = dlsym(RTLD_DEFAULT, "tpm_ffi_active_allocations");
    if (symbol == 0) {
        return -1;
    }
    typedef uint64_t (*tpm_active_allocations_fn)(void);
    tpm_active_allocations_fn fn = (tpm_active_allocations_fn)symbol;
    return (int64_t)fn();
}

#endif /* TPM_CTPM_FFI_SHIM_H */
