#![forbid(unsafe_code)]

use serde::{Deserialize, Serialize};

use crate::error::{CoreError, CoreResult};
use crate::vault::SecretBackend;

#[path = "slots_hookup.rs"]
pub mod hookup;
pub use hookup::*;

/// Control-plane credential pair stored in OS keyring.
#[derive(Clone, PartialEq, Eq)]
pub struct Credentials {
    pub access_key_id: String,
    pub secret_access_key: String,
}

impl std::fmt::Debug for Credentials {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("Credentials")
            .field("access_key_id", &"<redacted>")
            .field("secret_access_key", &"<redacted>")
            .finish()
    }
}

impl Credentials {
    pub fn new(
        access_key_id: impl Into<String>,
        secret_access_key: impl Into<String>,
    ) -> CoreResult<Self> {
        let ak = access_key_id.into().trim().to_string();
        let sk = secret_access_key.into().trim().to_string();
        if ak.is_empty() || sk.is_empty() {
            return Err(CoreError::Validation(
                "access_key_id and secret_access_key must be non-empty".to_string(),
            ));
        }
        Ok(Self {
            access_key_id: ak,
            secret_access_key: sk,
        })
    }
}

#[derive(Serialize, Deserialize)]
struct CredentialPairJson {
    ak: String,
    sk: String,
}

/// Validate a plan `account_id`: `[A-Za-z0-9][A-Za-z0-9._-]{0,63}`.
pub fn validate_plan_account_id(account_id: &str) -> CoreResult<String> {
    let cleaned = account_id.trim();
    let bytes = cleaned.as_bytes();
    if bytes.is_empty() || bytes.len() > 64 || !bytes[0].is_ascii_alphanumeric() {
        return Err(CoreError::Validation(format!(
            "invalid plan account_id: {account_id:?}"
        )));
    }
    if !bytes[1..]
        .iter()
        .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
    {
        return Err(CoreError::Validation(format!(
            "invalid plan account_id: {account_id:?}"
        )));
    }
    Ok(cleaned.to_string())
}

/// Validate a metered `account_id`: `[a-z0-9][a-z0-9._-]{0,39}`.
pub fn validate_metered_account_id(account_id: &str) -> CoreResult<String> {
    let cleaned = account_id.trim();
    let bytes = cleaned.as_bytes();
    if bytes.is_empty()
        || bytes.len() > 40
        || !(bytes[0].is_ascii_lowercase() || bytes[0].is_ascii_digit())
    {
        return Err(CoreError::Validation(format!(
            "invalid metered account_id: {account_id:?}"
        )));
    }
    if !bytes[1..]
        .iter()
        .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || matches!(b, b'.' | b'_' | b'-'))
    {
        return Err(CoreError::Validation(format!(
            "invalid metered account_id: {account_id:?}"
        )));
    }
    Ok(cleaned.to_string())
}

/// Return deterministic default account id `default_{provider}`.
pub fn default_plan_account_id(provider: &str) -> CoreResult<String> {
    match provider.trim() {
        "volcengine" | "bailian" | "antigravity" | "xiaomi_mimo" | "codex" => {
            Ok(crate::error::join2("default_", provider.trim()))
        }
        other => Err(CoreError::Validation(crate::error::join2(
            "unknown provider: ",
            other,
        ))),
    }
}

/// Return `(legacy_ak_slot, legacy_sk_slot)` for a plan provider.
/// Note Xiaomi MiMo's non-uniform legacy SK slot: `xiaomi_mimo_token_plan_api_key`.
pub fn legacy_plan_credential_slots(
    provider: &str,
) -> CoreResult<Option<(&'static str, &'static str)>> {
    match provider.trim() {
        "volcengine" => Ok(Some((
            "volcengine_access_key_id",
            "volcengine_secret_access_key",
        ))),
        "bailian" => Ok(Some(("bailian_access_key_id", "bailian_secret_access_key"))),
        "xiaomi_mimo" => Ok(Some((
            "xiaomi_mimo_access_key_id",
            "xiaomi_mimo_token_plan_api_key",
        ))),
        "antigravity" | "codex" => Ok(None),
        other => Err(CoreError::Validation(crate::error::join2(
            "unknown provider: ",
            other,
        ))),
    }
}

/// Return legacy inference key slot for a plan provider.
pub fn legacy_inference_key_slot(provider: &str) -> CoreResult<Option<&'static str>> {
    match provider.trim() {
        "volcengine" => Ok(Some("volcengine_inference_api_key")),
        "bailian" => Ok(Some("bailian_inference_api_key")),
        "xiaomi_mimo" => Ok(Some("xiaomi_mimo_inference_api_key")),
        "antigravity" | "codex" => Ok(None),
        other => Err(CoreError::Validation(crate::error::join2(
            "unknown provider: ",
            other,
        ))),
    }
}

/// Allowed Xiaomi MiMo Token Plan key prefixes shared across vault, hookup matrix, and auth probe.
pub const MIMO_PLAN_KEY_PREFIXES: &[&str] = &["tp-", "ttp-", "tpp-"];

/// Guard against mixing Xiaomi MiMo Token Plan (`tp-`/`ttp-`/`tpp-`) and metered (`sk-`) keys.
pub fn guard_mimo_plan_key(key: &str) -> CoreResult<()> {
    let lower = key.trim().to_ascii_lowercase();
    if !MIMO_PLAN_KEY_PREFIXES
        .iter()
        .any(|prefix| lower.starts_with(prefix))
    {
        return Err(CoreError::Validation(
            "Xiaomi MiMo Token Plan requires tp-/ttp-/tpp- key, not metered sk- key".to_string(),
        ));
    }
    Ok(())
}

/// Guard against using Xiaomi MiMo Token Plan (`tp-`/`ttp-`/`tpp-`) key in a metered `api_key` slot.
pub fn guard_mimo_metered_key(key: &str) -> CoreResult<()> {
    let lower = key.trim().to_ascii_lowercase();
    if MIMO_PLAN_KEY_PREFIXES
        .iter()
        .any(|prefix| lower.starts_with(prefix))
    {
        return Err(CoreError::Validation(
            "Xiaomi MiMo metered API requires sk- key, not Token Plan tp-/ttp-/tpp- key"
                .to_string(),
        ));
    }
    Ok(())
}

/// Full slot-level credential vault over an OS keyring backend (zero plaintext fallback).
pub struct CredentialVault<B> {
    backend: B,
}

impl<B: SecretBackend> CredentialVault<B> {
    pub fn new(backend: B) -> Self {
        Self { backend }
    }

    pub fn backend(&self) -> &B {
        &self.backend
    }

    /// Load subscription-plan credentials with exact Python fallback precedence:
    /// 1. `plan:{safe_id}:credentials` (JSON `{"ak","sk"}`)
    /// 2. `plan:{safe_id}:ak` + `plan:{safe_id}:sk` (read-only fallback)
    /// 3. Legacy provider slots when `account_id.is_none()` or `safe_id == default_{provider}`
    pub fn load_plan_credentials(
        &self,
        provider: &str,
        account_id: Option<&str>,
    ) -> CoreResult<Option<Credentials>> {
        let provider = provider.trim();
        let Some((legacy_ak, legacy_sk)) = legacy_plan_credential_slots(provider)? else {
            return Ok(None);
        };
        if let Some(raw_id) = account_id {
            let safe_id = validate_plan_account_id(raw_id)?;
            if let Some(scoped) = self.load_scoped_plan_credentials(&safe_id)? {
                return Ok(Some(scoped));
            }
            if safe_id != default_plan_account_id(provider)? {
                return Ok(None);
            }
        }
        let ak = self.backend.get_password(legacy_ak)?;
        let sk = self.backend.get_password(legacy_sk)?;
        match (ak, sk) {
            (Some(a), Some(s)) if !a.trim().is_empty() && !s.trim().is_empty() => {
                Credentials::new(a, s).map(Some)
            }
            _ => Ok(None),
        }
    }

    /// Save subscription-plan credentials.
    /// - Enforces MiMo `tp-`/`sk-` key separation.
    /// - Writes `plan:{safe_id}:credentials` JSON `{"ak","sk"}`.
    /// - Dual-writes legacy slots (`sk` first, then `ak`) when `safe_id == default_{provider}`.
    pub fn save_plan_credentials(
        &self,
        provider: &str,
        credentials: &Credentials,
        account_id: Option<&str>,
    ) -> CoreResult<()> {
        let provider = provider.trim();
        let Some((legacy_ak, legacy_sk)) = legacy_plan_credential_slots(provider)? else {
            return Ok(());
        };
        if provider == "xiaomi_mimo" {
            guard_mimo_plan_key(&credentials.secret_access_key)?;
        }
        let default_id = default_plan_account_id(provider)?;
        if let Some(raw_id) = account_id {
            let safe_id = validate_plan_account_id(raw_id)?;
            self.save_scoped_plan_credentials(&safe_id, credentials)?;
            if safe_id == default_id {
                self.save_legacy_plan_credentials(legacy_ak, legacy_sk, credentials)?;
            }
            return Ok(());
        }
        self.save_legacy_plan_credentials(legacy_ak, legacy_sk, credentials)?;
        if self.load_scoped_plan_credentials(&default_id)?.is_some() {
            self.save_scoped_plan_credentials(&default_id, credentials)?;
        }
        Ok(())
    }

    #[inline(never)]
    fn slot_key(prefix: &str, id: &str, suffix: &str) -> String {
        let mut s = String::with_capacity(prefix.len() + id.len() + suffix.len());
        s.push_str(prefix);
        s.push_str(id);
        s.push_str(suffix);
        s
    }

    #[inline(never)]
    fn metered_slot_key(safe_id: &str, kind: &str) -> String {
        let mut s = String::with_capacity(9 + safe_id.len() + kind.len());
        s.push_str("metered:");
        s.push_str(safe_id);
        s.push(':');
        s.push_str(kind);
        s
    }

    /// Delete scoped (and optionally legacy) plan credential slots.
    pub fn delete_plan_credentials(
        &self,
        provider: &str,
        account_id: &str,
        include_legacy: bool,
    ) -> CoreResult<()> {
        let provider = provider.trim();
        let slots = legacy_plan_credential_slots(provider)?;
        let safe_id = validate_plan_account_id(account_id)?;
        let _ = self
            .backend
            .delete_password(&Self::slot_key("plan:", &safe_id, ":credentials"))?;
        let _ = self
            .backend
            .delete_password(&Self::slot_key("plan:", &safe_id, ":ak"))?;
        let _ = self
            .backend
            .delete_password(&Self::slot_key("plan:", &safe_id, ":sk"))?;
        if include_legacy && safe_id == default_plan_account_id(provider)? {
            if let Some((legacy_ak, legacy_sk)) = slots {
                let _ = self.backend.delete_password(legacy_ak)?;
                let _ = self.backend.delete_password(legacy_sk)?;
            }
        }
        Ok(())
    }

    /// Load plan inference key (`plan_inference:{safe_id}` with legacy fallback).
    pub fn load_inference_key(
        &self,
        provider: &str,
        account_id: Option<&str>,
    ) -> CoreResult<Option<String>> {
        let provider = provider.trim();
        let Some(legacy_slot) = legacy_inference_key_slot(provider)? else {
            return Err(CoreError::Validation(crate::error::join3(
                "provider ",
                provider,
                " does not support inference API keys",
            )));
        };
        if let Some(raw_id) = account_id {
            let safe_id = validate_plan_account_id(raw_id)?;
            if let Some(val) = self
                .backend
                .get_password(&Self::slot_key("plan_inference:", &safe_id, ""))?
                .map(|s| s.trim().to_string())
                .filter(|s| !s.is_empty())
            {
                return Ok(Some(val));
            }
            if safe_id != default_plan_account_id(provider)? {
                return Ok(None);
            }
        }
        Ok(self
            .backend
            .get_password(legacy_slot)?
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty()))
    }

    /// Save plan inference key.
    pub fn save_inference_key(
        &self,
        provider: &str,
        api_key: &str,
        account_id: Option<&str>,
    ) -> CoreResult<()> {
        let provider = provider.trim();
        let Some(legacy_slot) = legacy_inference_key_slot(provider)? else {
            return Err(CoreError::Validation(crate::error::join3(
                "provider ",
                provider,
                " does not support inference API keys",
            )));
        };
        let secret = api_key.trim();
        if secret.is_empty() {
            return Err(CoreError::Validation(
                "inference API key must be non-empty".to_string(),
            ));
        }
        if provider == "xiaomi_mimo" {
            guard_mimo_plan_key(secret)?;
        }
        let slot = match account_id {
            Some(raw_id) => {
                Self::slot_key("plan_inference:", &validate_plan_account_id(raw_id)?, "")
            }
            None => legacy_slot.to_string(),
        };
        self.backend.set_password(&slot, secret)
    }

    /// Load a metered account secret (`metered:{safe_id}:{kind}`).
    pub fn load_metered_secret(&self, account_id: &str, kind: &str) -> CoreResult<Option<String>> {
        let safe_id = validate_metered_account_id(account_id)?;
        validate_metered_secret_kind(kind)?;
        let slot = Self::metered_slot_key(&safe_id, kind);
        Ok(self
            .backend
            .get_password(&slot)?
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty()))
    }

    /// Save a metered account secret. Rejects `tp-`/`ttp-` Token Plan keys for `xiaomi_mimo`.
    pub fn save_metered_secret(
        &self,
        account_id: &str,
        kind: &str,
        value: &str,
        provider: Option<&str>,
    ) -> CoreResult<()> {
        let provider = provider.map(str::trim);
        let safe_id = validate_metered_account_id(account_id)?;
        validate_metered_secret_kind(kind)?;
        let secret = value.trim();
        if secret.is_empty() {
            return Err(CoreError::Validation(
                "metered secret must be non-empty".to_string(),
            ));
        }
        if provider == Some("xiaomi_mimo") && kind == "api_key" {
            guard_mimo_metered_key(secret)?;
        }
        let slot = Self::metered_slot_key(&safe_id, kind);
        self.backend.set_password(&slot, secret)
    }

    /// Delete all 3 metered credential kinds for `account_id`.
    pub fn delete_metered_secrets(&self, account_id: &str) -> CoreResult<()> {
        let safe_id = validate_metered_account_id(account_id)?;
        for kind in ["api_key", "access_key_id", "secret_access_key"] {
            let slot = Self::metered_slot_key(&safe_id, kind);
            let _ = self.backend.delete_password(&slot)?;
        }
        Ok(())
    }

    /// Load local metered proxy bearer token (`metered:__proxy__:token`).
    pub fn load_metered_proxy_token(&self) -> CoreResult<Option<String>> {
        Ok(self
            .backend
            .get_password("metered:__proxy__:token")?
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty()))
    }

    /// Save local metered proxy bearer token (`metered:__proxy__:token`).
    pub fn save_metered_proxy_token(&self, token: &str) -> CoreResult<()> {
        let secret = token.trim();
        if secret.is_empty() {
            return Err(CoreError::Validation(
                "proxy token must be non-empty".to_string(),
            ));
        }
        self.backend.set_password("metered:__proxy__:token", secret)
    }

    fn load_scoped_plan_credentials(&self, safe_id: &str) -> CoreResult<Option<Credentials>> {
        if let Some(raw_json) =
            self.backend
                .get_password(&Self::slot_key("plan:", safe_id, ":credentials"))?
        {
            let parsed: CredentialPairJson = serde_json::from_str(&raw_json).map_err(|err| {
                CoreError::Vault(crate::error::join2(
                    "corrupt credential JSON payload: ",
                    &err.to_string(),
                ))
            })?;
            if parsed.ak.trim().is_empty() || parsed.sk.trim().is_empty() {
                return Ok(None);
            }
            return Credentials::new(parsed.ak, parsed.sk).map(Some);
        }
        let ak = self
            .backend
            .get_password(&Self::slot_key("plan:", safe_id, ":ak"))?;
        let sk = self
            .backend
            .get_password(&Self::slot_key("plan:", safe_id, ":sk"))?;
        match (ak, sk) {
            (Some(a), Some(s)) if !a.trim().is_empty() && !s.trim().is_empty() => {
                Credentials::new(a, s).map(Some)
            }
            _ => Ok(None),
        }
    }

    fn save_scoped_plan_credentials(
        &self,
        safe_id: &str,
        credentials: &Credentials,
    ) -> CoreResult<()> {
        let pair = CredentialPairJson {
            ak: credentials.access_key_id.clone(),
            sk: credentials.secret_access_key.clone(),
        };
        let encoded = serde_json::to_string(&pair)?;
        self.backend
            .set_password(&Self::slot_key("plan:", safe_id, ":credentials"), &encoded)
    }

    fn save_legacy_plan_credentials(
        &self,
        legacy_ak: &str,
        legacy_sk: &str,
        credentials: &Credentials,
    ) -> CoreResult<()> {
        self.backend
            .set_password(legacy_sk, &credentials.secret_access_key)?;
        self.backend
            .set_password(legacy_ak, &credentials.access_key_id)?;
        Ok(())
    }
}

fn validate_metered_secret_kind(kind: &str) -> CoreResult<()> {
    match kind {
        "api_key" | "access_key_id" | "secret_access_key" => Ok(()),
        other => Err(CoreError::Validation(crate::error::join2(
            "unknown metered secret kind: ",
            other,
        ))),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::vault::tests::MockRawStore;
    use crate::vault::WinVaultKeyring;

    #[test]
    fn vault_mimo_legacy_slot_and_key_separation_guard() -> CoreResult<()> {
        let vault = CredentialVault::new(WinVaultKeyring::with_service(
            "TestSvc",
            MockRawStore::default(),
        ));
        let bad_plan = Credentials::new("key:abc", "sk-metered-key")?;
        assert!(vault
            .save_plan_credentials("xiaomi_mimo", &bad_plan, Some("default_xiaomi_mimo"))
            .is_err());

        let good_plan = Credentials::new("key:abc", "tp-plan-key")?;
        vault.save_plan_credentials("xiaomi_mimo", &good_plan, Some("default_xiaomi_mimo"))?;
        assert_eq!(
            vault
                .backend()
                .get_password("xiaomi_mimo_token_plan_api_key")?
                .as_deref(),
            Some("tp-plan-key")
        );
        assert_eq!(
            vault.load_plan_credentials("xiaomi_mimo", Some("default_xiaomi_mimo"))?,
            Some(good_plan)
        );

        assert!(vault
            .save_metered_secret("mimo_acct", "api_key", "tp-wrong", Some("xiaomi_mimo"))
            .is_err());
        // Leading/trailing whitespace around provider must NOT bypass MiMo key guards.
        assert!(vault
            .save_plan_credentials(" xiaomi_mimo ", &bad_plan, Some("default_xiaomi_mimo"))
            .is_err());
        assert!(vault
            .save_inference_key(
                " xiaomi_mimo ",
                "sk-metered-inf",
                Some("default_xiaomi_mimo")
            )
            .is_err());
        assert!(vault
            .save_metered_secret("mimo_acct", "api_key", "tp-wrong", Some(" xiaomi_mimo "))
            .is_err());
        vault.save_metered_secret("mimo_acct", "api_key", "sk-right", Some("xiaomi_mimo"))?;
        assert_eq!(
            vault
                .load_metered_secret("mimo_acct", "api_key")?
                .as_deref(),
            Some("sk-right")
        );
        Ok(())
    }

    #[test]
    fn mimo_plan_key_prefixes_enforce_unified_allowlist() {
        for valid in ["tp-123", "TTP-456", "  tpp-789  "] {
            assert!(guard_mimo_plan_key(valid).is_ok(), "plan reject: {valid}");
            assert!(
                guard_mimo_metered_key(valid).is_err(),
                "metered accept: {valid}"
            );
        }
        for invalid_plan in ["sk-payg", "SK-PAYG", "arbitrary-key", ""] {
            assert!(
                guard_mimo_plan_key(invalid_plan).is_err(),
                "plan accept: {invalid_plan}"
            );
        }
        assert!(guard_mimo_metered_key("sk-payg").is_ok());
    }

    #[test]
    fn credentials_debug_redacts_ak_and_sk() -> CoreResult<()> {
        let creds = Credentials::new("AKIA-SENTINEL-1234", "SK-SENTINEL-9876")?;
        let compact = format!("{creds:?}");
        let pretty = format!("{creds:#?}");
        for out in [compact, pretty] {
            assert!(out.contains("<redacted>"));
            assert!(!out.contains("AKIA-SENTINEL-1234"));
            assert!(!out.contains("SK-SENTINEL-9876"));
        }
        Ok(())
    }
}
