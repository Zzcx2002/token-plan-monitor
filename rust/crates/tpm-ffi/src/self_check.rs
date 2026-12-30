#![forbid(unsafe_code)]

//! Core self-check JSON wrapper for `tpm_runtime_self_check_json`.

use serde_json::{json, Value};
use tpm_core::runtime::self_check_core;

use crate::{TpmRuntime, TPM_FFI_ABI_VERSION};

pub(crate) fn run_self_check_json(rt: &TpmRuntime, skip_vault: bool) -> String {
    let scope = tpm_core::paths::scope_hash(&rt.data_dir).unwrap_or_default();
    let custom_vault: Option<&dyn tpm_core::vault::SecretBackend> = if rt.uses_mock_vault {
        Some(&rt.vault)
    } else {
        None
    };
    match self_check_core(&rt.data_dir, skip_vault, custom_vault) {
        Ok(mut val) => {
            if let Some(obj) = val.as_object_mut() {
                obj.insert("abi_version".to_string(), json!(TPM_FFI_ABI_VERSION));
                obj.insert("scope_hash".to_string(), Value::String(scope));
                obj.insert("mock_vault".to_string(), json!(rt.uses_mock_vault));
            }
            val.to_string()
        }
        Err(err) => json!({
            "ok": false,
            "abi_version": TPM_FFI_ABI_VERSION,
            "scope_hash": scope,
            "error": err.to_string(),
        })
        .to_string(),
    }
}
