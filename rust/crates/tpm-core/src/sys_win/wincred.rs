use std::ffi::c_void;
use std::ptr;

use windows_sys::Win32::Foundation::{GetLastError, ERROR_NOT_FOUND, FILETIME};
use windows_sys::Win32::Security::Credentials::{
    CredDeleteW, CredFree, CredReadW, CredWriteW, CREDENTIALW, CRED_PERSIST_ENTERPRISE,
    CRED_TYPE_GENERIC,
};

use super::to_wide_nul;
use crate::error::{CoreError, CoreResult};

/// Maximum Windows Credential Manager blob length in bytes (2560 B; no chunking).
pub const MAX_CREDENTIAL_BLOB_BYTES: usize = 2560;

/// Exact comment string written by Python's `WinVaultKeyring`.
pub const PYTHON_KEYRING_COMMENT: &str = "Stored using python-keyring";

/// Raw record read from Windows Credential Manager.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RawWinCredential {
    pub username: String,
    pub blob: Vec<u8>,
}

/// Read a single generic credential by exact `TargetName`.
/// Returns `Ok(None)` when Win32 reports `ERROR_NOT_FOUND (1168)`.
pub fn cred_read_raw(target_name: &str) -> CoreResult<Option<RawWinCredential>> {
    let wide_target = to_wide_nul(target_name);
    let mut cred_ptr: *mut CREDENTIALW = ptr::null_mut();

    // SAFETY: `wide_target` is a valid NUL-terminated UTF-16 string and `cred_ptr` is a valid
    // out-pointer; on success `CredFree` is invoked below before returning.
    let ok = unsafe { CredReadW(wide_target.as_ptr(), CRED_TYPE_GENERIC, 0, &mut cred_ptr) };
    if ok == 0 {
        // SAFETY: `GetLastError` reads the thread-local Win32 error set by `CredReadW`.
        let code = unsafe { GetLastError() };
        if code == ERROR_NOT_FOUND {
            return Ok(None);
        }
        return Err(CoreError::Vault(format!(
            "CredReadW failed for target (win32 error {code})"
        )));
    }
    if cred_ptr.is_null() {
        return Ok(None);
    }

    // SAFETY: `cred_ptr` is a non-null pointer allocated by `CredReadW` and valid until `CredFree`.
    let result = unsafe {
        let cred = &*cred_ptr;
        let username = wide_ptr_to_string(cred.UserName);
        let blob = if cred.CredentialBlob.is_null() || cred.CredentialBlobSize == 0 {
            Vec::new()
        } else {
            let len = cred.CredentialBlobSize as usize;
            std::slice::from_raw_parts(cred.CredentialBlob, len).to_vec()
        };
        CredFree(cred_ptr as *const c_void);
        RawWinCredential { username, blob }
    };

    Ok(Some(result))
}

/// Write a single generic credential with `CRED_TYPE_GENERIC`, `CRED_PERSIST_ENTERPRISE`,
/// and `Comment = "Stored using python-keyring"`.
pub fn cred_write_raw(target_name: &str, username: &str, blob: &[u8]) -> CoreResult<()> {
    if blob.len() > MAX_CREDENTIAL_BLOB_BYTES {
        return Err(CoreError::CredentialTooLarge {
            len: blob.len(),
            max: MAX_CREDENTIAL_BLOB_BYTES,
        });
    }

    let mut wide_target = to_wide_nul(target_name);
    let mut wide_user = to_wide_nul(username);
    let mut wide_comment = to_wide_nul(PYTHON_KEYRING_COMMENT);
    let mut blob_buf = blob.to_vec();

    let cred = CREDENTIALW {
        Flags: 0,
        Type: CRED_TYPE_GENERIC,
        TargetName: wide_target.as_mut_ptr(),
        Comment: wide_comment.as_mut_ptr(),
        LastWritten: FILETIME {
            dwLowDateTime: 0,
            dwHighDateTime: 0,
        },
        CredentialBlobSize: blob_buf.len() as u32,
        CredentialBlob: if blob_buf.is_empty() {
            ptr::null_mut()
        } else {
            blob_buf.as_mut_ptr()
        },
        Persist: CRED_PERSIST_ENTERPRISE,
        AttributeCount: 0,
        Attributes: ptr::null_mut(),
        TargetAlias: ptr::null_mut(),
        UserName: wide_user.as_mut_ptr(),
    };

    // SAFETY: All pointers in `cred` reference live local buffers (`wide_target`, `wide_user`,
    // `wide_comment`, `blob_buf`) for the entire duration of `CredWriteW`.
    let ok = unsafe { CredWriteW(&cred, 0) };
    if ok == 0 {
        // SAFETY: `GetLastError` reads the thread-local Win32 error set by `CredWriteW`.
        let code = unsafe { GetLastError() };
        return Err(CoreError::Vault(format!(
            "CredWriteW failed (win32 error {code})"
        )));
    }
    Ok(())
}

/// Delete a single generic credential by exact `TargetName`.
/// Returns `Ok(false)` on `ERROR_NOT_FOUND (1168)`.
pub fn cred_delete_raw(target_name: &str) -> CoreResult<bool> {
    let wide_target = to_wide_nul(target_name);
    // SAFETY: `wide_target` is a valid NUL-terminated UTF-16 string.
    let ok = unsafe { CredDeleteW(wide_target.as_ptr(), CRED_TYPE_GENERIC, 0) };
    if ok == 0 {
        // SAFETY: `GetLastError` reads the thread-local Win32 error set by `CredDeleteW`.
        let code = unsafe { GetLastError() };
        if code == ERROR_NOT_FOUND {
            return Ok(false);
        }
        return Err(CoreError::Vault(format!(
            "CredDeleteW failed (win32 error {code})"
        )));
    }
    Ok(true)
}

/// Convert a NUL-terminated `PWSTR` returned by Win32 into a Rust `String`.
///
/// # Safety
/// Caller must ensure `ptr` is either null or points to a valid NUL-terminated UTF-16 buffer.
unsafe fn wide_ptr_to_string(ptr: *const u16) -> String {
    if ptr.is_null() {
        return String::new();
    }
    // SAFETY: Caller guarantees `ptr` is a valid NUL-terminated UTF-16 string.
    let slice = unsafe {
        let mut len = 0usize;
        while *ptr.add(len) != 0 {
            len += 1;
        }
        std::slice::from_raw_parts(ptr, len)
    };
    String::from_utf16_lossy(slice)
}
