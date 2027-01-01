//! macOS Keychain backend (`Security.framework` generic passwords) implementing
//! [`SecretBackend`]. Reuses the existing vault slot keys with zero plaintext fallback.
//!
//! Production writes always set `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`
//! and `kSecAttrSynchronizable = false` (zero iCloud Keychain sync).
//! Unit tests use [`MockKeychainBackend`] and never touch `login.keychain-db`.

use std::ffi::{c_char, c_void, CString};
use std::ptr;
use std::sync::atomic::{compiler_fence, Ordering};

use crate::error::{CoreError, CoreResult};
use crate::vault::{SecretBackend, KEYRING_SERVICE};

type OSStatus = i32;
type CFTypeRef = *const c_void;
type CFStringRef = *const c_void;
type CFDataRef = *const c_void;
type CFAllocatorRef = *const c_void;

const K_CF_STRING_ENCODING_UTF8: u32 = 0x0800_0100;
const ERR_SEC_SUCCESS: OSStatus = 0;
const ERR_SEC_ITEM_NOT_FOUND: OSStatus = -25300;
const ERR_SEC_DUPLICATE_ITEM: OSStatus = -25299;

/// Enforced Keychain accessibility class (never synced to iCloud Keychain).
pub const KEYCHAIN_ACCESSIBILITY: &str = "kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly";

#[repr(C)]
struct CFDictionaryKeyCallBacks {
    _private: [u8; 0],
}
#[repr(C)]
struct CFDictionaryValueCallBacks {
    _private: [u8; 0],
}

#[link(name = "CoreFoundation", kind = "framework")]
extern "C" {
    fn CFRelease(cf: CFTypeRef);
    fn CFStringCreateWithCString(
        alloc: CFAllocatorRef,
        c_str: *const c_char,
        encoding: u32,
    ) -> CFStringRef;
    fn CFDataCreate(alloc: CFAllocatorRef, bytes: *const u8, length: isize) -> CFDataRef;
    fn CFDataGetBytePtr(data: CFDataRef) -> *const u8;
    fn CFDataGetLength(data: CFDataRef) -> isize;
    fn CFDictionaryCreate(
        alloc: CFAllocatorRef,
        keys: *const *const c_void,
        values: *const *const c_void,
        num_values: isize,
        key_callbacks: *const CFDictionaryKeyCallBacks,
        value_callbacks: *const CFDictionaryValueCallBacks,
    ) -> *const c_void;
    fn CFGetTypeID(cf: CFTypeRef) -> usize;
    fn CFDataGetTypeID() -> usize;
    #[cfg(test)]
    fn CFDictionaryGetCount(dict: CFTypeRef) -> isize;
    #[cfg(test)]
    fn CFDictionaryContainsKey(dict: CFTypeRef, key: *const c_void) -> bool;
    static kCFBooleanTrue: CFTypeRef;
    static kCFBooleanFalse: CFTypeRef;
    static kCFTypeDictionaryKeyCallBacks: CFDictionaryKeyCallBacks;
    static kCFTypeDictionaryValueCallBacks: CFDictionaryValueCallBacks;
}

#[link(name = "Security", kind = "framework")]
extern "C" {
    fn SecItemCopyMatching(query: CFTypeRef, result: *mut CFTypeRef) -> OSStatus;
    fn SecItemAdd(attributes: CFTypeRef, result: *mut CFTypeRef) -> OSStatus;
    fn SecItemUpdate(query: CFTypeRef, attributes: CFTypeRef) -> OSStatus;
    fn SecItemDelete(query: CFTypeRef) -> OSStatus;
    static kSecClass: CFStringRef;
    static kSecClassGenericPassword: CFStringRef;
    static kSecAttrService: CFStringRef;
    static kSecAttrAccount: CFStringRef;
    static kSecAttrAccessible: CFStringRef;
    static kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly: CFStringRef;
    static kSecAttrSynchronizable: CFStringRef;
    static kSecValueData: CFStringRef;
    static kSecReturnData: CFStringRef;
    static kSecMatchLimit: CFStringRef;
    static kSecMatchLimitOne: CFStringRef;
}

/// RAII guard releasing a CoreFoundation object exactly once with `CFRelease`.
struct CfOwned(CFTypeRef);

impl CfOwned {
    fn from_non_null(raw: CFTypeRef) -> Option<Self> {
        if raw.is_null() {
            None
        } else {
            Some(Self(raw))
        }
    }

    fn as_ref(&self) -> CFTypeRef {
        self.0
    }
}

impl Drop for CfOwned {
    fn drop(&mut self) {
        if !self.0.is_null() {
            // SAFETY: `self.0` is a non-null CoreFoundation object owned uniquely by this
            // guard and released exactly once here.
            unsafe { CFRelease(self.0) };
            self.0 = ptr::null();
        }
    }
}

fn cf_string(value: &str) -> CoreResult<CfOwned> {
    let cstr = CString::new(value)
        .map_err(|_| CoreError::Vault("keychain string contains interior NUL".to_string()))?;
    // SAFETY: `cstr` is a valid NUL-terminated UTF-8 C string for the call duration and
    // the returned CFStringRef is owned by this module (released by `CfOwned`).
    let raw =
        unsafe { CFStringCreateWithCString(ptr::null(), cstr.as_ptr(), K_CF_STRING_ENCODING_UTF8) };
    CfOwned::from_non_null(raw)
        .ok_or_else(|| CoreError::Vault("CFStringCreateWithCString failed".to_string()))
}

fn cf_data(bytes: &[u8]) -> CoreResult<CfOwned> {
    let len = isize::try_from(bytes.len())
        .map_err(|_| CoreError::Vault("secret exceeds CFData length range".to_string()))?;
    let data_ptr = if bytes.is_empty() {
        ptr::null()
    } else {
        bytes.as_ptr()
    };
    // SAFETY: `data_ptr` points to `len` readable bytes (or is null when len == 0);
    // CFDataCreate copies the bytes into a new owned CFDataRef released by `CfOwned`.
    let raw = unsafe { CFDataCreate(ptr::null(), data_ptr, len) };
    CfOwned::from_non_null(raw).ok_or_else(|| CoreError::Vault("CFDataCreate failed".to_string()))
}

fn make_dictionary(keys: &[CFTypeRef], values: &[CFTypeRef]) -> CoreResult<CfOwned> {
    if keys.len() != values.len() {
        return Err(CoreError::Vault(
            "keychain query key/value count mismatch".to_string(),
        ));
    }
    let count = isize::try_from(keys.len())
        .map_err(|_| CoreError::Vault("keychain query too large".to_string()))?;
    // SAFETY: `keys` and `values` each contain `count` live CFTypeRef pointers for the
    // duration of the call; the type callbacks retain/release values correctly.
    let raw = unsafe {
        CFDictionaryCreate(
            ptr::null(),
            keys.as_ptr(),
            values.as_ptr(),
            count,
            &raw const kCFTypeDictionaryKeyCallBacks,
            &raw const kCFTypeDictionaryValueCallBacks,
        )
    };
    CfOwned::from_non_null(raw)
        .ok_or_else(|| CoreError::Vault("CFDictionaryCreate failed".to_string()))
}

/// Zeroize a temporary plaintext byte buffer using volatile writes before drop.
fn zeroize_bytes(buf: &mut [u8]) {
    for byte in buf.iter_mut() {
        // SAFETY: `byte` is a valid, uniquely borrowed writable byte; the volatile write
        // prevents the compiler from optimizing the wipe away.
        unsafe { ptr::write_volatile(byte, 0) };
    }
    compiler_fence(Ordering::SeqCst);
}

fn map_status(status: OSStatus, op: &str) -> CoreError {
    CoreError::Vault(format!("Keychain {op} failed (OSStatus {status})"))
}

fn decode_secret_result(result: CfOwned) -> CoreResult<String> {
    // SAFETY: `result` is a live owned CoreFoundation object returned by SecItemCopyMatching.
    let type_id = unsafe { CFGetTypeID(result.as_ref()) };
    // SAFETY: `CFDataGetTypeID` has no preconditions.
    let data_type_id = unsafe { CFDataGetTypeID() };
    if type_id != data_type_id {
        return Err(CoreError::Vault(
            "Keychain returned unexpected item type".to_string(),
        ));
    }
    let data = result.as_ref() as CFDataRef;
    // SAFETY: `data` is a live CFDataRef with valid byte storage for its reported length.
    let (bytes_ptr, len) = unsafe { (CFDataGetBytePtr(data), CFDataGetLength(data)) };
    if len < 0 || (bytes_ptr.is_null() && len > 0) {
        return Err(CoreError::Vault(
            "Keychain returned invalid data buffer".to_string(),
        ));
    }
    let len_usize = usize::try_from(len).map_err(|_| {
        CoreError::Vault("Keychain data length exceeds addressable range".to_string())
    })?;
    if len_usize == 0 {
        return Ok(String::new());
    }
    // SAFETY: `bytes_ptr` points to `len_usize` readable bytes owned by CFData for this call.
    let bytes = unsafe { std::slice::from_raw_parts(bytes_ptr, len_usize) };
    let mut copy = bytes.to_vec();
    let decoded = match std::str::from_utf8(&copy) {
        Ok(text) => Ok(text.to_string()),
        Err(err) => Err(CoreError::Vault(format!(
            "Keychain secret is not valid UTF-8: {err}"
        ))),
    };
    zeroize_bytes(&mut copy);
    decoded
}

fn create_query(service_cf: &CfOwned, account_cf: &CfOwned) -> CoreResult<CfOwned> {
    // SAFETY: static immutable Security.framework / CoreFoundation constants.
    let (class_k, service_k, account_k, sync_k, bool_false) = unsafe {
        (
            kSecClass,
            kSecAttrService,
            kSecAttrAccount,
            kSecAttrSynchronizable,
            kCFBooleanFalse,
        )
    };
    // SAFETY: static immutable Security.framework CFStringRef constant.
    let class_v = unsafe { kSecClassGenericPassword };
    // Query must include kSecAttrSynchronizable=false so only local non-synced items match.
    make_dictionary(
        &[class_k, service_k, account_k, sync_k],
        &[
            class_v,
            service_cf.as_ref(),
            account_cf.as_ref(),
            bool_false,
        ],
    )
}

fn create_update_attributes(data_cf: &CfOwned) -> CoreResult<CfOwned> {
    // SAFETY: static immutable Security.framework / CoreFoundation constants.
    let (value_data_k, accessible_k, accessible_v) = unsafe {
        (
            kSecValueData,
            kSecAttrAccessible,
            kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
        )
    };
    // attributesToUpdate must contain only mutable value/accessibility keys; including
    // kSecAttrSynchronizable here makes Security.framework return errSecParam (-50).
    make_dictionary(
        &[value_data_k, accessible_k],
        &[data_cf.as_ref(), accessible_v],
    )
}

fn get_password_impl(service: &str, username: &str) -> CoreResult<Option<String>> {
    let service_cf = cf_string(service)?;
    let account_cf = cf_string(username)?;
    // SAFETY: static immutable Security.framework / CoreFoundation constants.
    let (class_k, service_k, account_k, return_k, limit_k, limit_one, bool_true) = unsafe {
        (
            kSecClass,
            kSecAttrService,
            kSecAttrAccount,
            kSecReturnData,
            kSecMatchLimit,
            kSecMatchLimitOne,
            kCFBooleanTrue,
        )
    };
    // SAFETY: static immutable Security.framework CFStringRef constant.
    let class_v = unsafe { kSecClassGenericPassword };
    let query = make_dictionary(
        &[class_k, service_k, account_k, return_k, limit_k],
        &[
            class_v,
            service_cf.as_ref(),
            account_cf.as_ref(),
            bool_true,
            limit_one,
        ],
    )?;
    let mut raw_result: CFTypeRef = ptr::null();
    // SAFETY: `query` is a live CFDictionaryRef and `raw_result` is a valid out-pointer;
    // on success `SecItemCopyMatching` returns a +1 retained object wrapped in `CfOwned`.
    let status = unsafe { SecItemCopyMatching(query.as_ref(), &mut raw_result) };
    let result = CfOwned::from_non_null(raw_result);
    match status {
        ERR_SEC_SUCCESS => {
            let owned = result.ok_or_else(|| {
                CoreError::Vault("Keychain SecItemCopyMatching returned null data".to_string())
            })?;
            decode_secret_result(owned).map(Some)
        }
        ERR_SEC_ITEM_NOT_FOUND => Ok(None),
        other => Err(map_status(other, "SecItemCopyMatching")),
    }
}

fn update_password(service_cf: &CfOwned, account_cf: &CfOwned, data_cf: &CfOwned) -> OSStatus {
    let Ok(query) = create_query(service_cf, account_cf) else {
        return -1;
    };
    let Ok(attrs) = create_update_attributes(data_cf) else {
        return -1;
    };
    // SAFETY: Both arguments are live CFDictionaryRef values for the call duration.
    unsafe { SecItemUpdate(query.as_ref(), attrs.as_ref()) }
}

fn set_password_impl(service: &str, username: &str, secret: &str) -> CoreResult<()> {
    let service_cf = cf_string(service)?;
    let account_cf = cf_string(username)?;
    let mut secret_bytes = secret.as_bytes().to_vec();
    let outcome = (|| -> CoreResult<()> {
        let data_cf = cf_data(&secret_bytes)?;
        let update_status = update_password(&service_cf, &account_cf, &data_cf);
        if update_status == ERR_SEC_SUCCESS {
            return Ok(());
        }
        if update_status != ERR_SEC_ITEM_NOT_FOUND {
            return Err(map_status(update_status, "SecItemUpdate"));
        }
        // SAFETY: static immutable Security.framework / CoreFoundation constants.
        let (class_k, service_k, account_k, value_data_k, accessible_k, sync_k) = unsafe {
            (
                kSecClass,
                kSecAttrService,
                kSecAttrAccount,
                kSecValueData,
                kSecAttrAccessible,
                kSecAttrSynchronizable,
            )
        };
        // SAFETY: static immutable Security.framework / CoreFoundation constants.
        let (class_v, accessible_v, bool_false) = unsafe {
            (
                kSecClassGenericPassword,
                kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
                kCFBooleanFalse,
            )
        };
        let add_query = make_dictionary(
            &[
                class_k,
                service_k,
                account_k,
                value_data_k,
                accessible_k,
                sync_k,
            ],
            &[
                class_v,
                service_cf.as_ref(),
                account_cf.as_ref(),
                data_cf.as_ref(),
                accessible_v,
                bool_false,
            ],
        )?;
        // SAFETY: `add_query` is a live CFDictionaryRef; null result out-pointer is allowed.
        let add_status = unsafe { SecItemAdd(add_query.as_ref(), ptr::null_mut()) };
        if add_status == ERR_SEC_SUCCESS {
            Ok(())
        } else if add_status == ERR_SEC_DUPLICATE_ITEM {
            let retry = update_password(&service_cf, &account_cf, &data_cf);
            if retry == ERR_SEC_SUCCESS {
                Ok(())
            } else {
                Err(map_status(retry, "SecItemUpdate after duplicate"))
            }
        } else {
            Err(map_status(add_status, "SecItemAdd"))
        }
    })();
    zeroize_bytes(&mut secret_bytes);
    outcome
}

fn delete_password_impl(service: &str, username: &str) -> CoreResult<bool> {
    let service_cf = cf_string(service)?;
    let account_cf = cf_string(username)?;
    let query = create_query(&service_cf, &account_cf)?;
    // SAFETY: `query` is a live CFDictionaryRef identifying a generic-password item.
    let status = unsafe { SecItemDelete(query.as_ref()) };
    match status {
        ERR_SEC_SUCCESS => Ok(true),
        ERR_SEC_ITEM_NOT_FOUND => Ok(false),
        other => Err(map_status(other, "SecItemDelete")),
    }
}

/// Production Keychain backend bound to service `"TokenPlanMonitor"`.
#[derive(Debug, Clone)]
pub struct MacKeychainBackend {
    service: String,
}

impl Default for MacKeychainBackend {
    fn default() -> Self {
        Self::new()
    }
}

impl MacKeychainBackend {
    /// Service name of the production credential vault (`TokenPlanMonitor`).
    pub const SERVICE: &'static str = KEYRING_SERVICE;

    pub fn new() -> Self {
        Self::with_service(KEYRING_SERVICE)
    }

    pub fn with_service(service: impl Into<String>) -> Self {
        Self {
            service: service.into(),
        }
    }

    pub fn service(&self) -> &str {
        &self.service
    }
}

impl SecretBackend for MacKeychainBackend {
    fn get_password(&self, username: &str) -> CoreResult<Option<String>> {
        get_password_impl(&self.service, username)
    }

    fn set_password(&self, username: &str, secret: &str) -> CoreResult<()> {
        set_password_impl(&self.service, username, secret)?;
        crate::vault::bump_vault_revision();
        Ok(())
    }

    fn delete_password(&self, username: &str) -> CoreResult<bool> {
        let deleted = delete_password_impl(&self.service, username)?;
        if deleted {
            crate::vault::bump_vault_revision();
        }
        Ok(deleted)
    }
}

/// Pure status mapper used by tests and diagnostics (never touches Keychain).
pub fn classify_keychain_status(status: OSStatus, allow_not_found: bool) -> CoreResult<bool> {
    if status == ERR_SEC_SUCCESS {
        Ok(true)
    } else if status == ERR_SEC_ITEM_NOT_FOUND && allow_not_found {
        Ok(false)
    } else {
        Err(map_status(status, "status"))
    }
}

#[cfg(test)]
mod tests {
    use std::cell::RefCell;
    use std::collections::HashMap;

    use super::*;
    use crate::vault::{CredentialVault, Credentials};

    /// In-memory test backend — `cargo test` never contacts the real Keychain.
    #[derive(Default)]
    struct MockKeychainBackend {
        entries: RefCell<HashMap<String, String>>,
    }

    impl SecretBackend for MockKeychainBackend {
        fn get_password(&self, username: &str) -> CoreResult<Option<String>> {
            Ok(self.entries.borrow().get(username).cloned())
        }

        fn set_password(&self, username: &str, secret: &str) -> CoreResult<()> {
            self.entries
                .borrow_mut()
                .insert(username.to_string(), secret.to_string());
            Ok(())
        }

        fn delete_password(&self, username: &str) -> CoreResult<bool> {
            Ok(self.entries.borrow_mut().remove(username).is_some())
        }
    }

    #[test]
    fn production_backend_metadata_is_locked_without_keychain_calls() {
        let backend = MacKeychainBackend::new();
        assert_eq!(backend.service(), "TokenPlanMonitor");
        assert_eq!(MacKeychainBackend::SERVICE, KEYRING_SERVICE);
        assert_eq!(
            KEYCHAIN_ACCESSIBILITY,
            "kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly"
        );
        let default_backend = crate::vault::default_secret_backend();
        assert_eq!(default_backend.service(), KEYRING_SERVICE);
    }

    #[test]
    fn status_classification_fails_closed_except_item_not_found() -> CoreResult<()> {
        assert!(classify_keychain_status(0, false)?);
        assert!(!classify_keychain_status(ERR_SEC_ITEM_NOT_FOUND, true)?);
        assert!(classify_keychain_status(ERR_SEC_ITEM_NOT_FOUND, false).is_err());
        assert!(classify_keychain_status(-34018, true).is_err());
        Ok(())
    }

    #[test]
    fn mock_backend_reuses_vault_slots_and_roundtrips() -> CoreResult<()> {
        let vault = CredentialVault::new(MockKeychainBackend::default());
        let creds = Credentials::new("ak-demo", "sk-demo-secret")?;
        vault.save_plan_credentials("volcengine", &creds, None)?;
        let loaded = vault
            .load_plan_credentials("volcengine", None)?
            .ok_or_else(|| CoreError::Vault("expected saved credentials".to_string()))?;
        assert_eq!(loaded.access_key_id, "ak-demo");
        assert_eq!(loaded.secret_access_key, "sk-demo-secret");
        assert!(vault
            .backend()
            .get_password("volcengine_access_key_id")?
            .is_some());
        vault.save_inference_key("volcengine", "ark-inference-key", None)?;
        assert_eq!(
            vault.load_inference_key("volcengine", None)?.as_deref(),
            Some("ark-inference-key")
        );
        vault.delete_plan_credentials("volcengine", "default_volcengine", true)?;
        assert!(vault
            .backend()
            .get_password("volcengine_access_key_id")?
            .is_none());
        Ok(())
    }

    #[test]
    fn query_and_update_attributes_have_locked_key_sets() -> CoreResult<()> {
        let service = cf_string("TokenPlanMonitor")?;
        let account = cf_string("locked-key-probe")?;
        let data = cf_data(b"secret-probe")?;
        let query = create_query(&service, &account)?;
        let attrs = create_update_attributes(&data)?;
        // SAFETY: All dictionaries and static Security.framework key constants are valid
        // CoreFoundation objects for the duration of the assertions; no Keychain call occurs.
        unsafe {
            assert_eq!(CFDictionaryGetCount(query.as_ref()), 4);
            assert!(CFDictionaryContainsKey(query.as_ref(), kSecClass));
            assert!(CFDictionaryContainsKey(query.as_ref(), kSecAttrService));
            assert!(CFDictionaryContainsKey(query.as_ref(), kSecAttrAccount));
            assert!(CFDictionaryContainsKey(
                query.as_ref(),
                kSecAttrSynchronizable
            ));
            assert!(!CFDictionaryContainsKey(query.as_ref(), kSecValueData));

            assert_eq!(CFDictionaryGetCount(attrs.as_ref()), 2);
            assert!(CFDictionaryContainsKey(attrs.as_ref(), kSecValueData));
            assert!(CFDictionaryContainsKey(attrs.as_ref(), kSecAttrAccessible));
            assert!(!CFDictionaryContainsKey(
                attrs.as_ref(),
                kSecAttrSynchronizable
            ));
            assert!(!CFDictionaryContainsKey(attrs.as_ref(), kSecAttrService));
        }
        Ok(())
    }

    #[test]
    fn zeroize_bytes_clears_plaintext_buffer() {
        let mut buf = b"super-secret".to_vec();
        zeroize_bytes(&mut buf);
        assert!(buf.iter().all(|&b| b == 0));
    }
}
