#![forbid(unsafe_code)]

pub mod slots;

use std::sync::atomic::{AtomicU64, Ordering};

use crate::error::{CoreError, CoreResult};

pub use slots::{
    default_plan_account_id, guard_mimo_metered_key, guard_mimo_plan_key,
    legacy_inference_key_slot, legacy_plan_credential_slots, validate_metered_account_id,
    validate_plan_account_id, CredentialVault, Credentials, MIMO_PLAN_KEY_PREFIXES,
};

static VAULT_REVISION: AtomicU64 = AtomicU64::new(1);

/// Monotonic process-wide revision bumped on credential vault mutations for cache invalidation.
pub fn vault_revision() -> u64 {
    VAULT_REVISION.load(Ordering::Acquire)
}

/// Bump and return the process-wide credential vault revision.
pub fn bump_vault_revision() -> u64 {
    VAULT_REVISION
        .fetch_add(1, Ordering::AcqRel)
        .saturating_add(1)
}

/// Default production keyring service name (never mutated by tests).
pub const KEYRING_SERVICE: &str = "TokenPlanMonitor";

/// Isolated service name used by `--self-check` probe roundtrip.
pub const SELF_CHECK_SERVICE: &str = "TokenPlanMonitor.SelfCheck";
pub const SELF_CHECK_USERNAME: &str = "probe";

/// Maximum Windows Credential Manager blob size in bytes (no chunking).
pub const MAX_CREDENTIAL_BLOB_BYTES: usize = 2560;

/// Encode a secret as UTF-16LE without BOM and without trailing NUL, enforcing the 2560 B limit.
pub fn encode_credential_blob(secret: &str) -> CoreResult<Vec<u8>> {
    let mut bytes = Vec::with_capacity(secret.len() * 2);
    for unit in secret.encode_utf16() {
        bytes.extend_from_slice(&unit.to_le_bytes());
    }
    if bytes.len() > MAX_CREDENTIAL_BLOB_BYTES {
        return Err(CoreError::CredentialTooLarge {
            len: bytes.len(),
            max: MAX_CREDENTIAL_BLOB_BYTES,
        });
    }
    Ok(bytes)
}

/// Decode a Windows Credential Manager blob matching Python `DecodingCredential.value`:
/// even-length blobs are decoded as UTF-16LE first (stripping optional `0xFEFF` BOM),
/// falling back to UTF-8 if UTF-16 decoding fails or length is odd.
pub fn decode_credential_blob(bytes: &[u8]) -> CoreResult<String> {
    if bytes.len().is_multiple_of(2) {
        let mut units = Vec::with_capacity(bytes.len() / 2);
        let (chunks, _) = bytes.as_chunks::<2>();
        for &chunk in chunks {
            units.push(u16::from_le_bytes(chunk));
        }
        let slice = if units.first() == Some(&0xFEFF) {
            &units[1..]
        } else {
            &units[..]
        };
        if let Ok(decoded) = String::from_utf16(slice) {
            return Ok(decoded);
        }
    }
    String::from_utf8(bytes.to_vec()).map_err(|err| {
        CoreError::Vault(format!(
            "credential blob is neither valid UTF-16LE nor UTF-8: {err}"
        ))
    })
}

/// Low-level target-indexed raw store abstraction (implemented by WinCred on Windows
/// and by in-memory mocks in unit tests). Never falls back to plaintext files.
pub trait RawCredentialStore {
    fn read_raw(&self, target: &str) -> CoreResult<Option<(String, Vec<u8>)>>;
    fn write_raw(&self, target: &str, username: &str, blob: &[u8]) -> CoreResult<()>;
    fn delete_raw(&self, target: &str) -> CoreResult<bool>;
}

/// Production Windows Credential Manager raw store.
#[cfg(windows)]
#[derive(Debug, Default, Clone, Copy)]
pub struct Win32RawStore;

#[cfg(windows)]
impl RawCredentialStore for Win32RawStore {
    fn read_raw(&self, target: &str) -> CoreResult<Option<(String, Vec<u8>)>> {
        let maybe = crate::sys_win::wincred::cred_read_raw(target)?;
        Ok(maybe.map(|c| (c.username, c.blob)))
    }

    fn write_raw(&self, target: &str, username: &str, blob: &[u8]) -> CoreResult<()> {
        crate::sys_win::wincred::cred_write_raw(target, username, blob)
    }

    fn delete_raw(&self, target: &str) -> CoreResult<bool> {
        crate::sys_win::wincred::cred_delete_raw(target)
    }
}

/// Exact Rust port of Python `.venv` `WinVaultKeyring` dual-target collision-migration protocol.
#[derive(Debug, Clone)]
pub struct WinVaultKeyring<S> {
    service: String,
    store: S,
}

#[cfg(windows)]
impl WinVaultKeyring<Win32RawStore> {
    /// Production vault bound to service `"TokenPlanMonitor"`.
    pub fn production() -> Self {
        Self::with_service(KEYRING_SERVICE, Win32RawStore)
    }

    /// Windows Credential Manager vault bound to an explicit service name (e.g. isolated test).
    pub fn windows(service: impl Into<String>) -> Self {
        Self::with_service(service, Win32RawStore)
    }
}

impl<S: RawCredentialStore> WinVaultKeyring<S> {
    pub fn with_service(service: impl Into<String>, store: S) -> Self {
        Self {
            service: service.into(),
            store,
        }
    }

    pub fn service(&self) -> &str {
        &self.service
    }

    fn compound_target(&self, username: &str) -> String {
        format!("{username}@{}", self.service)
    }

    /// Read `(service, username)`:
    /// 1. Check bare `service`; hit only when `UserName == username`.
    /// 2. Fallback to `{username}@{service}`.
    pub fn get_password(&self, username: &str) -> CoreResult<Option<String>> {
        if let Some((stored_user, blob)) = self.store.read_raw(&self.service)? {
            if stored_user == username {
                return decode_credential_blob(&blob).map(Some);
            }
        }
        let compound = self.compound_target(username);
        if let Some((_stored_user, blob)) = self.store.read_raw(&compound)? {
            return decode_credential_blob(&blob).map(Some);
        }
        Ok(None)
    }

    /// Write `(service, username, secret)`:
    /// 1. Validate UTF-16LE blob length <= 2560 B before mutating anything.
    /// 2. If bare `service` holds another user's entry, migrate it to `{existing_user}@{service}`.
    /// 3. Write `(username, secret)` to bare `service`.
    pub fn set_password(&self, username: &str, secret: &str) -> CoreResult<()> {
        let new_blob = encode_credential_blob(secret)?;
        if let Some((existing_user, existing_blob)) = self.store.read_raw(&self.service)? {
            if !existing_user.is_empty() && existing_user != username {
                let existing_secret = decode_credential_blob(&existing_blob)?;
                let migrated_blob = encode_credential_blob(&existing_secret)?;
                let migrated_target = self.compound_target(&existing_user);
                self.store
                    .write_raw(&migrated_target, &existing_user, &migrated_blob)?;
            }
        }
        self.store.write_raw(&self.service, username, &new_blob)?;
        bump_vault_revision();
        Ok(())
    }

    /// Delete `(service, username)` from both bare `service` and `{username}@{service}`,
    /// only removing targets whose `UserName == username`.
    pub fn delete_password(&self, username: &str) -> CoreResult<bool> {
        let compound = self.compound_target(username);
        let mut deleted = false;
        for target in [self.service.as_str(), compound.as_str()] {
            if let Some((stored_user, _)) = self.store.read_raw(target)? {
                if stored_user == username && self.store.delete_raw(target)? {
                    deleted = true;
                }
            }
        }
        if deleted {
            bump_vault_revision();
        }
        Ok(deleted)
    }
}

/// High-level password backend trait used by [`CredentialVault`].
pub trait SecretBackend {
    fn get_password(&self, username: &str) -> CoreResult<Option<String>>;
    fn set_password(&self, username: &str, secret: &str) -> CoreResult<()>;
    fn delete_password(&self, username: &str) -> CoreResult<bool>;
}

impl<S: RawCredentialStore> SecretBackend for WinVaultKeyring<S> {
    fn get_password(&self, username: &str) -> CoreResult<Option<String>> {
        WinVaultKeyring::get_password(self, username)
    }

    fn set_password(&self, username: &str, secret: &str) -> CoreResult<()> {
        WinVaultKeyring::set_password(self, username, secret)
    }

    fn delete_password(&self, username: &str) -> CoreResult<bool> {
        WinVaultKeyring::delete_password(self, username)
    }
}

impl<B: SecretBackend + ?Sized> SecretBackend for &B {
    fn get_password(&self, username: &str) -> CoreResult<Option<String>> {
        (**self).get_password(username)
    }

    fn set_password(&self, username: &str, secret: &str) -> CoreResult<()> {
        (**self).set_password(username, secret)
    }

    fn delete_password(&self, username: &str) -> CoreResult<bool> {
        (**self).delete_password(username)
    }
}

impl<B: SecretBackend + ?Sized> SecretBackend for std::sync::Arc<B> {
    fn get_password(&self, username: &str) -> CoreResult<Option<String>> {
        (**self).get_password(username)
    }

    fn set_password(&self, username: &str, secret: &str) -> CoreResult<()> {
        (**self).set_password(username, secret)
    }

    fn delete_password(&self, username: &str) -> CoreResult<bool> {
        (**self).delete_password(username)
    }
}

/// Platform default production secret backend type alias.
#[cfg(windows)]
pub type DefaultSecretBackend = WinVaultKeyring<Win32RawStore>;

/// Platform default production secret backend type alias.
#[cfg(target_os = "macos")]
pub type DefaultSecretBackend = crate::sys_mac::keychain::MacKeychainBackend;

/// Return the platform default production [`SecretBackend`] (`WinVaultKeyring` on Windows,
/// `MacKeychainBackend` on macOS).
#[cfg(windows)]
pub fn default_secret_backend() -> DefaultSecretBackend {
    WinVaultKeyring::production()
}

/// Return the platform default production [`SecretBackend`] (`WinVaultKeyring` on Windows,
/// `MacKeychainBackend` on macOS).
#[cfg(target_os = "macos")]
pub fn default_secret_backend() -> DefaultSecretBackend {
    crate::sys_mac::keychain::MacKeychainBackend::new()
}

/// Execute the `--self-check` probe write/read/delete cycle on `TokenPlanMonitor.SelfCheck / probe`.
#[cfg(windows)]
pub fn run_self_check_probe() -> CoreResult<()> {
    let ring = WinVaultKeyring::windows(SELF_CHECK_SERVICE);
    let token = format!("self-check-{}", uuid::Uuid::new_v4().simple());
    ring.set_password(SELF_CHECK_USERNAME, &token)?;
    let read_res = ring.get_password(SELF_CHECK_USERNAME);
    let _ = ring.delete_password(SELF_CHECK_USERNAME);
    let got = read_res?;
    if got.as_deref() != Some(token.as_str()) {
        return Err(CoreError::Vault(
            "self-check probe readback mismatch".to_string(),
        ));
    }
    if ring.get_password(SELF_CHECK_USERNAME)?.is_some() {
        return Err(CoreError::Vault(
            "self-check probe credential was not deleted".to_string(),
        ));
    }
    Ok(())
}

/// Execute the `--self-check` probe write/read/delete cycle on `TokenPlanMonitor.SelfCheck / probe`
/// using the macOS Keychain backend (never invoked by `cargo test`).
#[cfg(target_os = "macos")]
pub fn run_self_check_probe() -> CoreResult<()> {
    use crate::sys_mac::keychain::MacKeychainBackend;

    let ring = MacKeychainBackend::with_service(SELF_CHECK_SERVICE);
    let token = format!("self-check-{}", uuid::Uuid::new_v4().simple());
    ring.set_password(SELF_CHECK_USERNAME, &token)?;
    let read_res = ring.get_password(SELF_CHECK_USERNAME);
    let _ = ring.delete_password(SELF_CHECK_USERNAME);
    let got = read_res?;
    if got.as_deref() != Some(token.as_str()) {
        return Err(CoreError::Vault(
            "self-check probe readback mismatch".to_string(),
        ));
    }
    if ring.get_password(SELF_CHECK_USERNAME)?.is_some() {
        return Err(CoreError::Vault(
            "self-check probe credential was not deleted".to_string(),
        ));
    }
    Ok(())
}

#[cfg(test)]
pub(crate) mod tests {
    use std::cell::RefCell;
    use std::collections::BTreeMap;

    use super::*;

    #[derive(Default)]
    pub(crate) struct MockRawStore {
        entries: RefCell<BTreeMap<String, (String, Vec<u8>)>>,
    }

    impl RawCredentialStore for MockRawStore {
        fn read_raw(&self, target: &str) -> CoreResult<Option<(String, Vec<u8>)>> {
            Ok(self.entries.borrow().get(target).cloned())
        }

        fn write_raw(&self, target: &str, username: &str, blob: &[u8]) -> CoreResult<()> {
            self.entries
                .borrow_mut()
                .insert(target.to_string(), (username.to_string(), blob.to_vec()));
            Ok(())
        }

        fn delete_raw(&self, target: &str) -> CoreResult<bool> {
            Ok(self.entries.borrow_mut().remove(target).is_some())
        }
    }

    #[test]
    fn blob_codec_utf16le_bom_and_utf8_fallback() -> CoreResult<()> {
        let secret = "你好🚀-ak/sk-123";
        let blob = encode_credential_blob(secret)?;
        assert_eq!(blob.len() % 2, 0);
        assert!(!blob.starts_with(&[0xFF, 0xFE]));
        assert!(!blob.ends_with(&[0x00, 0x00]));
        assert_eq!(decode_credential_blob(&blob)?, secret);

        let mut with_bom = vec![0xFF, 0xFE];
        with_bom.extend_from_slice(&blob);
        assert_eq!(decode_credential_blob(&with_bom)?, secret);

        assert_eq!(decode_credential_blob(b"abc")?, "abc");

        let max_ascii = "a".repeat(1280);
        assert_eq!(encode_credential_blob(&max_ascii)?.len(), 2560);
        let too_large = "a".repeat(1281);
        assert!(matches!(
            encode_credential_blob(&too_large),
            Err(CoreError::CredentialTooLarge {
                len: 2562,
                max: 2560
            })
        ));
        Ok(())
    }

    #[test]
    fn dual_target_migration_and_delete() -> CoreResult<()> {
        let store = MockRawStore::default();
        let ring = WinVaultKeyring::with_service("TestSvc", store);
        ring.set_password("slot_a", "val_a")?;
        ring.set_password("slot_b", "val_b")?;
        assert_eq!(ring.get_password("slot_a")?.as_deref(), Some("val_a"));
        assert_eq!(ring.get_password("slot_b")?.as_deref(), Some("val_b"));
        assert!(ring.delete_password("slot_a")?);
        assert_eq!(ring.get_password("slot_a")?, None);
        assert_eq!(ring.get_password("slot_b")?.as_deref(), Some("val_b"));
        assert!(ring.delete_password("slot_b")?);
        assert_eq!(ring.get_password("slot_b")?, None);
        Ok(())
    }

    #[test]
    fn legacy_fallback_allowed_strict_scope_matrix() {
        use crate::vault::slots::hookup::legacy_fallback_allowed;

        let scopes = [
            "coding_plan",
            "coding_plan_team",
            "agent_plan",
            "agent_plan_team",
            "token_plan",
            "metered",
            "all",
            "",
        ];
        for slug in scopes {
            for acct in scopes {
                let want = slug == "coding_plan" && acct == "coding_plan";
                assert_eq!(
                    legacy_fallback_allowed("volcengine", slug, acct),
                    want,
                    "volcengine slug={slug} acct={acct}"
                );
            }
        }
        for slug in scopes {
            for acct in scopes {
                let want = (slug == "coding_plan" && acct == "coding_plan")
                    || (slug == "token_plan" && acct == "token_plan");
                assert_eq!(
                    legacy_fallback_allowed("bailian", slug, acct),
                    want,
                    "bailian slug={slug} acct={acct}"
                );
            }
        }
        for slug in scopes {
            for acct in scopes {
                let want = slug == "token_plan" && acct == "token_plan";
                assert_eq!(
                    legacy_fallback_allowed("xiaomi_mimo", slug, acct),
                    want,
                    "xiaomi_mimo slug={slug} acct={acct}"
                );
            }
        }
        assert!(!legacy_fallback_allowed(
            "unknown",
            "coding_plan",
            "coding_plan"
        ));
    }

    #[test]
    fn fallback_cross_scope_isolation_and_mimo_d_hm_3() -> CoreResult<()> {
        let v = CredentialVault::new(WinVaultKeyring::with_service(
            "TestSvc",
            MockRawStore::default(),
        ));
        let b = v.backend();
        let chk = |p, a, s, ps, want: Option<&str>| -> CoreResult<()> {
            assert_eq!(
                v.load_inference_key_scoped(p, a, s, ps)?.as_deref(),
                want,
                "{p}/{a:?}/{s}/{ps}"
            );
            Ok(())
        };
        b.set_password("bailian_inference_api_key", "sk-sp-leg")?;
        chk("bailian", None, "coding_plan", "all", None)?;
        chk(
            "bailian",
            None,
            "coding_plan",
            "coding_plan",
            Some("sk-sp-leg"),
        )?;
        chk("bailian", None, "token_plan", "token_plan", None)?;
        chk("bailian", None, "token_plan", "all", None)?;
        b.set_password("plan_inference:b2", "sk-leg-tok")?;
        chk("bailian", Some("b2"), "coding_plan", "coding_plan", None)?;
        chk("bailian", Some("b2"), "token_plan", "all", None)?;
        chk(
            "bailian",
            Some("b2"),
            "token_plan",
            "token_plan",
            Some("sk-leg-tok"),
        )?;
        let d_mimo = Some("default_xiaomi_mimo");
        let mon = Credentials::new("token_plan", "tp-mon")?;
        v.save_plan_credentials("xiaomi_mimo", &mon, d_mimo)?;
        chk("xiaomi_mimo", d_mimo, "token_plan", "token_plan", None)?;
        b.set_password("xiaomi_mimo_inference_api_key", "sk-bad")?;
        chk("xiaomi_mimo", d_mimo, "token_plan", "token_plan", None)?;
        b.set_password("plan_inference:v1", "vk-leg")?;
        for (s, ps) in [
            ("coding_plan", ""),
            ("coding_plan", "all"),
            ("coding_plan", "ALL"),
            ("coding_plan", "unknown"),
            ("agent_plan", "coding_plan"),
            ("agent_plan", "agent_plan"),
            ("coding_plan", "agent_plan"),
            ("coding_plan_team", "coding_plan"),
            ("coding_plan_team", "coding_plan_team"),
            ("agent_plan_team", "agent_plan"),
            ("agent_plan_team", "agent_plan_team"),
        ] {
            chk("volcengine", Some("v1"), s, ps, None)?;
        }
        chk(
            "volcengine",
            Some("v1"),
            "coding_plan",
            "coding_plan",
            Some("vk-leg"),
        )?;
        v.save_inference_key_scoped("volcengine", "vk-sc", Some("v1"), "coding_plan")?;
        chk(
            "volcengine",
            Some("v1"),
            "coding_plan",
            "all",
            Some("vk-sc"),
        )?;
        chk("volcengine", Some("v1"), "agent_plan", "all", None)
    }
}
