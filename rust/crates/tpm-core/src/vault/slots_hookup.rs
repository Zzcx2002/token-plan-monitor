#![forbid(unsafe_code)]

//! Scoped Plan inference slots, origin-isolated manual/custom hookup slots,
//! `D-38` / `D-HM-3` key-pool guards, anti-resurrection single-slot deletion,
//! and cascade deletion on account removal (`D-51`).

use crate::error::{CoreError, CoreResult};
use crate::hookup::url_util::{normalize_single_trailing_dot, split_url};
use crate::providers::signing::sha256_hex;
use crate::vault::slots::{
    default_plan_account_id, guard_mimo_plan_key, legacy_inference_key_slot,
    validate_plan_account_id, CredentialVault,
};
use crate::vault::SecretBackend;

/// Canonical whitelist of Plan inference scope slugs.
pub const SCOPE_SLUGS: [&str; 5] = [
    "coding_plan",
    "coding_plan_team",
    "agent_plan",
    "agent_plan_team",
    "token_plan",
];

pub fn is_valid_scope_slug(slug: &str) -> bool {
    SCOPE_SLUGS.contains(&slug.trim())
}

pub fn validate_scope_slug(slug: &str) -> CoreResult<&'static str> {
    match slug.trim() {
        "coding_plan" => Ok("coding_plan"),
        "coding_plan_team" => Ok("coding_plan_team"),
        "agent_plan" => Ok("agent_plan"),
        "agent_plan_team" => Ok("agent_plan_team"),
        "token_plan" => Ok("token_plan"),
        other => Err(CoreError::Validation(format!(
            "invalid scope slug: {other:?}"
        ))),
    }
}

fn resolve_inf_target(
    provider: &str,
    account_id: Option<&str>,
    scope_slug: &str,
) -> CoreResult<(&'static str, String, &'static str, &'static str)> {
    let prov = provider.trim();
    let legacy = legacy_inference_key_slot(prov)?.ok_or_else(|| {
        CoreError::Validation(format!("provider {prov} lacks inference API keys"))
    })?;
    let slug = validate_scope_slug(scope_slug)?;
    let pair_ok = match prov {
        "volcengine" => matches!(
            slug,
            "coding_plan" | "coding_plan_team" | "agent_plan" | "agent_plan_team"
        ),
        "bailian" => matches!(slug, "coding_plan" | "token_plan"),
        "xiaomi_mimo" => slug == "token_plan",
        _ => false,
    };
    if !pair_ok {
        return Err(CoreError::Validation(format!(
            "invalid scope {slug:?} for {prov:?}"
        )));
    }
    let safe_id = match account_id {
        Some(raw) => validate_plan_account_id(raw)?,
        None => default_plan_account_id(prov)?,
    };
    let canonical = match prov {
        "volcengine" => "volcengine",
        "bailian" => "bailian",
        "xiaomi_mimo" => "xiaomi_mimo",
        _ => {
            return Err(CoreError::Validation(format!(
                "unsupported provider: {prov}"
            )))
        }
    };
    Ok((canonical, safe_id, slug, legacy))
}

/// Build `plan_inference:{safe_id}:{scope_slug}`.
pub fn scoped_inference_slot(account_id: &str, scope_slug: &str) -> CoreResult<String> {
    let safe_id = validate_plan_account_id(account_id)?;
    let slug = validate_scope_slug(scope_slug)?;
    Ok(format!("plan_inference:{safe_id}:{slug}"))
}

/// Strictly normalize custom endpoint URL to `scheme://host[:port]` (never empty).
pub fn normalize_custom_origin(raw_url: &str) -> CoreResult<String> {
    let trimmed = raw_url.trim();
    let bad_ch = |c: char| c.is_whitespace() || (c as u32) < 32 || (c as u32) == 127;
    if trimmed.is_empty() || trimmed.chars().any(bad_ch) {
        return Err(CoreError::Validation(
            "custom URL empty or has bad chars".into(),
        ));
    }
    let parsed = split_url(trimmed).map_err(CoreError::Validation)?;
    if (parsed.scheme != "https" && parsed.scheme != "http")
        || parsed.has_userinfo
        || parsed.netloc.contains('\\')
        || parsed.port == Some(0)
    {
        return Err(CoreError::Validation(
            "invalid custom URL components".into(),
        ));
    }
    let raw_host = parsed
        .hostname
        .as_deref()
        .filter(|h| !h.is_empty())
        .ok_or_else(|| CoreError::Validation("custom URL missing host".into()))?;
    let host_part = if raw_host.contains(':') {
        if !raw_host
            .chars()
            .all(|c| c.is_ascii_hexdigit() || matches!(c, ':' | '.'))
        {
            return Err(CoreError::Validation("invalid IPv6 host".into()));
        }
        format!("[{raw_host}]")
    } else {
        let host = normalize_single_trailing_dot(raw_host)
            .ok_or_else(|| CoreError::Validation("invalid host suffix".into()))?;
        let ok_chars = host
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'.'));
        let ok_labels = host
            .split('.')
            .all(|l| !l.is_empty() && !l.starts_with('-') && !l.ends_with('-'));
        if !ok_chars || !ok_labels {
            return Err(CoreError::Validation("invalid host characters".into()));
        }
        host
    };
    let default_port = if parsed.scheme == "https" { 443 } else { 80 };
    Ok(match parsed.port {
        Some(p) if p != default_port => format!("{}://{host_part}:{p}", parsed.scheme),
        _ => format!("{}://{host_part}", parsed.scheme),
    })
}

/// Build `hookup_manual:custom:{origin_sha256_16}` using `signing::sha256_hex`.
pub fn custom_origin_slot(raw_url: &str) -> CoreResult<String> {
    let origin = normalize_custom_origin(raw_url)?;
    let digest = sha256_hex(origin.as_bytes());
    let hash16 = digest
        .get(..16)
        .ok_or_else(|| CoreError::Vault("sha256 digest too short".into()))?;
    Ok(format!("hookup_manual:custom:{hash16}"))
}

/// Build a `hookup_manual:*` slot (never touches `plan_inference:*` or `metered:*`).
pub fn manual_hookup_slot(provider: &str, custom_url: Option<&str>) -> CoreResult<String> {
    let prov = provider.trim().to_ascii_lowercase();
    if prov == "custom" {
        let url = custom_url.ok_or_else(|| CoreError::Validation("custom URL required".into()))?;
        return custom_origin_slot(url);
    }
    let b = prov.as_bytes();
    let ok = !b.is_empty()
        && b.len() <= 32
        && (b[0].is_ascii_lowercase() || b[0].is_ascii_digit())
        && b[1..]
            .iter()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || matches!(c, b'_' | b'-'));
    if !ok {
        return Err(CoreError::Validation(format!(
            "invalid manual provider: {provider:?}"
        )));
    }
    Ok(format!("hookup_manual:{prov}"))
}

fn guard_scoped_inference_value(provider: &str, slug: &str, secret: &str) -> CoreResult<()> {
    if secret.trim().is_empty() {
        return Err(CoreError::Validation(
            "inference API key must be non-empty".into(),
        ));
    }
    match (provider, slug) {
        ("xiaomi_mimo", _) => guard_mimo_plan_key(secret),
        ("bailian", "coding_plan") if !secret.starts_with("sk-sp-") => Err(CoreError::Validation(
            "Bailian coding_plan requires sk-sp-".into(),
        )),
        ("bailian", "token_plan") if secret.starts_with("sk-sp-") => Err(CoreError::Validation(
            "Bailian token_plan rejects sk-sp-".into(),
        )),
        _ => Ok(()),
    }
}

fn legacy_fallback_allowed(provider: &str, account_plan_scope: &str) -> bool {
    provider != "volcengine" || account_plan_scope.trim() != "all"
}

fn read_non_empty<B: SecretBackend>(
    vault: &CredentialVault<B>,
    slot: &str,
) -> CoreResult<Option<String>> {
    Ok(vault
        .backend()
        .get_password(slot)?
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty()))
}

impl<B: SecretBackend> CredentialVault<B> {
    pub fn save_inference_key_scoped(
        &self,
        provider: &str,
        api_key: &str,
        account_id: Option<&str>,
        scope_slug: &str,
    ) -> CoreResult<()> {
        let (prov, safe_id, slug, _) = resolve_inf_target(provider, account_id, scope_slug)?;
        let secret = api_key.trim();
        guard_scoped_inference_value(prov, slug, secret)?;
        self.backend()
            .set_password(&format!("plan_inference:{safe_id}:{slug}"), secret)
    }

    /// Load `scoped -> legacy plan_inference:{safe_id} -> legacy {provider}_inference_api_key`.
    /// Never reads `plan:{safe_id}:credentials` or `xiaomi_mimo_token_plan_api_key` (`D-HM-3`).
    pub fn load_inference_key_scoped(
        &self,
        provider: &str,
        account_id: Option<&str>,
        scope_slug: &str,
        account_plan_scope: &str,
    ) -> CoreResult<Option<String>> {
        let (prov, safe_id, slug, legacy_slot) =
            resolve_inf_target(provider, account_id, scope_slug)?;
        let mut slots = vec![format!("plan_inference:{safe_id}:{slug}")];
        if legacy_fallback_allowed(prov, account_plan_scope) {
            slots.push(format!("plan_inference:{safe_id}"));
            if safe_id == default_plan_account_id(prov)? {
                slots.push(legacy_slot.to_string());
            }
        }
        for slot in slots {
            if let Some(val) = read_non_empty(self, &slot)? {
                if guard_scoped_inference_value(prov, slug, &val).is_ok() {
                    return Ok(Some(val));
                }
            }
        }
        Ok(None)
    }

    /// Anti-resurrection delete: removes target scoped slot plus any legacy slot
    /// that would satisfy this scope's fallback guard.
    pub fn delete_inference_key(
        &self,
        provider: &str,
        account_id: Option<&str>,
        scope_slug: &str,
        account_plan_scope: &str,
    ) -> CoreResult<()> {
        let (prov, safe_id, slug, legacy_slot) =
            resolve_inf_target(provider, account_id, scope_slug)?;
        let _ = self
            .backend()
            .delete_password(&format!("plan_inference:{safe_id}:{slug}"))?;
        if legacy_fallback_allowed(prov, account_plan_scope) {
            let mut leg = vec![format!("plan_inference:{safe_id}")];
            if safe_id == default_plan_account_id(prov)? {
                leg.push(legacy_slot.to_string());
            }
            for slot in leg {
                if read_non_empty(self, &slot)?
                    .is_some_and(|v| guard_scoped_inference_value(prov, slug, &v).is_ok())
                {
                    let _ = self.backend().delete_password(&slot)?;
                }
            }
        }
        Ok(())
    }

    /// Cascade-delete all 5 canonical scoped slots, legacy `plan_inference:{safe_id}`,
    /// and (for `default_{provider}`) `{provider}_inference_api_key`.
    pub fn delete_plan_inference_keys(&self, provider: &str, account_id: &str) -> CoreResult<()> {
        let prov = provider.trim();
        let legacy_slot = legacy_inference_key_slot(prov)?;
        let safe_id = validate_plan_account_id(account_id)?;
        for slug in SCOPE_SLUGS {
            let _ = self
                .backend()
                .delete_password(&format!("plan_inference:{safe_id}:{slug}"))?;
        }
        let _ = self
            .backend()
            .delete_password(&format!("plan_inference:{safe_id}"))?;
        if safe_id == default_plan_account_id(prov)? {
            if let Some(slot) = legacy_slot {
                let _ = self.backend().delete_password(slot)?;
            }
        }
        Ok(())
    }

    pub fn save_manual_hookup_key(
        &self,
        provider: &str,
        custom_url: Option<&str>,
        api_key: &str,
    ) -> CoreResult<()> {
        let secret = api_key.trim();
        if secret.is_empty() {
            return Err(CoreError::Validation(
                "manual hookup API key must be non-empty".into(),
            ));
        }
        self.backend()
            .set_password(&manual_hookup_slot(provider, custom_url)?, secret)
    }

    pub fn load_manual_hookup_key(
        &self,
        provider: &str,
        custom_url: Option<&str>,
    ) -> CoreResult<Option<String>> {
        read_non_empty(self, &manual_hookup_slot(provider, custom_url)?)
    }

    pub fn delete_manual_hookup_key(
        &self,
        provider: &str,
        custom_url: Option<&str>,
    ) -> CoreResult<()> {
        let _ = self
            .backend()
            .delete_password(&manual_hookup_slot(provider, custom_url)?)?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::vault::slots::Credentials;
    use crate::vault::tests::MockRawStore;
    use crate::vault::WinVaultKeyring;

    fn mock_vault() -> CredentialVault<WinVaultKeyring<MockRawStore>> {
        CredentialVault::new(WinVaultKeyring::with_service(
            "TestSvc",
            MockRawStore::default(),
        ))
    }

    #[test]
    fn scope_slug_whitelist_and_provider_pairing() -> CoreResult<()> {
        for slug in SCOPE_SLUGS {
            assert!(is_valid_scope_slug(slug) && validate_scope_slug(slug)? == slug);
        }
        for bad in ["", "  ", "all", "unknown_plan", "coding_plan:x"] {
            assert!(!is_valid_scope_slug(bad) && scoped_inference_slot("a1", bad).is_err());
        }
        let v = mock_vault();
        for (p, s) in [
            ("xiaomi_mimo", "coding_plan"),
            ("bailian", "agent_plan"),
            ("volcengine", "token_plan"),
            ("codex", "coding_plan"),
        ] {
            assert!(v
                .save_inference_key_scoped(p, "tp-k", Some("a1"), s)
                .is_err());
        }
        Ok(())
    }

    #[test]
    fn origin_normalization_and_slot_isolation() -> CoreResult<()> {
        let a = normalize_custom_origin("  HTTPS://API.Example.COM:443/v1/chat?foo=1#bar  ")?;
        let b = normalize_custom_origin("https://api.example.com.")?;
        assert_eq!(a, "https://api.example.com");
        assert_eq!(custom_origin_slot(&a)?, custom_origin_slot(&b)?);
        assert_eq!(
            normalize_custom_origin("HTTP://LOCALHOST:80/p/t")?,
            "http://localhost"
        );
        assert_eq!(
            normalize_custom_origin("https://x.com:8443/v1")?,
            "https://x.com:8443"
        );
        assert_eq!(
            normalize_custom_origin("http://[::1]:8080/v1")?,
            "http://[::1]:8080"
        );
        assert_ne!(
            custom_origin_slot("https://a.example")?,
            custom_origin_slot("https://b.example")?
        );
        assert_ne!(
            custom_origin_slot("https://x.com:443")?,
            custom_origin_slot("https://x.com:8443")?
        );
        let hex = custom_origin_slot("https://a.example")?
            .strip_prefix("hookup_manual:custom:")
            .ok_or_else(|| CoreError::Validation("missing prefix".into()))?
            .to_string();
        assert!(hex.len() == 16 && hex.bytes().all(|x| x.is_ascii_hexdigit()));
        for bad in [
            "",
            "  ",
            "bad",
            "ftp://x.com",
            "https://u:p@x.com",
            "https://x.com\\e",
            "https://x.com:0/v1",
            "https://x..com",
            "https://bad host.com",
            "https://-bad.com",
        ] {
            assert!(normalize_custom_origin(bad).is_err() && custom_origin_slot(bad).is_err());
            assert!(manual_hookup_slot("custom", Some(bad)).is_err());
        }
        assert!(manual_hookup_slot("custom", None).is_err());
        assert_eq!(
            manual_hookup_slot("deepseek", None)?,
            "hookup_manual:deepseek"
        );
        Ok(())
    }

    fn get_slot(
        v: &CredentialVault<WinVaultKeyring<MockRawStore>>,
        slot: &str,
    ) -> CoreResult<Option<String>> {
        v.backend().get_password(slot)
    }

    #[test]
    fn write_guards_and_manual_isolation() -> CoreResult<()> {
        let v = mock_vault();
        for bad in ["sk-metered", "SK-UPPER"] {
            assert!(v
                .save_inference_key_scoped("xiaomi_mimo", bad, Some("m1"), "token_plan")
                .is_err());
        }
        v.save_inference_key_scoped("xiaomi_mimo", "tp-ok", Some("m1"), "token_plan")?;
        let got =
            v.load_inference_key_scoped("xiaomi_mimo", Some("m1"), "token_plan", "token_plan")?;
        assert_eq!(got.as_deref(), Some("tp-ok"));
        assert!(v
            .save_inference_key_scoped("bailian", "sk-bad", Some("b1"), "coding_plan")
            .is_err());
        assert!(v
            .save_inference_key_scoped("bailian", "sk-sp-bad", Some("b1"), "token_plan")
            .is_err());
        v.save_inference_key_scoped("bailian", "sk-sp-c", Some("b1"), "coding_plan")?;
        v.save_inference_key_scoped("bailian", "sk-tok", Some("b1"), "token_plan")?;
        v.save_manual_hookup_key("deepseek", None, "sk-ds")?;
        v.save_manual_hookup_key("custom", Some("https://a.example/v1"), "sk-ca")?;
        assert_eq!(
            v.load_manual_hookup_key("deepseek", None)?.as_deref(),
            Some("sk-ds")
        );
        assert_eq!(
            v.load_manual_hookup_key("custom", Some("https://a.example:443/x"))?
                .as_deref(),
            Some("sk-ca")
        );
        assert_eq!(
            v.load_manual_hookup_key("custom", Some("https://b.example"))?,
            None
        );
        assert!(get_slot(&v, "plan_inference:default_deepseek")?.is_none());
        assert!(get_slot(&v, "metered:deepseek:api_key")?.is_none());
        v.delete_manual_hookup_key("custom", Some("https://a.example"))?;
        assert!(v
            .load_manual_hookup_key("custom", Some("https://a.example"))?
            .is_none());
        Ok(())
    }

    #[test]
    fn fallback_cross_scope_isolation_and_mimo_d_hm_3() -> CoreResult<()> {
        let v = mock_vault();
        let b = v.backend();
        b.set_password("bailian_inference_api_key", "sk-sp-leg")?;
        assert_eq!(
            v.load_inference_key_scoped("bailian", None, "coding_plan", "all")?
                .as_deref(),
            Some("sk-sp-leg")
        );
        assert_eq!(
            v.load_inference_key_scoped("bailian", None, "token_plan", "all")?,
            None
        );
        b.set_password("plan_inference:b2", "sk-leg-tok")?;
        assert_eq!(
            v.load_inference_key_scoped("bailian", Some("b2"), "coding_plan", "all")?,
            None
        );
        assert_eq!(
            v.load_inference_key_scoped("bailian", Some("b2"), "token_plan", "all")?
                .as_deref(),
            Some("sk-leg-tok")
        );
        v.save_plan_credentials(
            "xiaomi_mimo",
            &Credentials::new("token_plan", "tp-mon")?,
            Some("default_xiaomi_mimo"),
        )?;
        let d_mimo = Some("default_xiaomi_mimo");
        assert!(v
            .load_inference_key_scoped("xiaomi_mimo", d_mimo, "token_plan", "token_plan")?
            .is_none());
        b.set_password("xiaomi_mimo_inference_api_key", "sk-bad")?;
        assert!(v
            .load_inference_key_scoped("xiaomi_mimo", d_mimo, "token_plan", "token_plan")?
            .is_none());
        b.set_password("plan_inference:v1", "vk-leg")?;
        assert!(v
            .load_inference_key_scoped("volcengine", Some("v1"), "coding_plan", "all")?
            .is_none());
        assert_eq!(
            v.load_inference_key_scoped("volcengine", Some("v1"), "coding_plan", "coding_plan")?
                .as_deref(),
            Some("vk-leg")
        );
        v.save_inference_key_scoped("volcengine", "vk-sc", Some("v1"), "coding_plan")?;
        assert_eq!(
            v.load_inference_key_scoped("volcengine", Some("v1"), "coding_plan", "all")?
                .as_deref(),
            Some("vk-sc")
        );
        assert!(v
            .load_inference_key_scoped("volcengine", Some("v1"), "agent_plan", "all")?
            .is_none());
        Ok(())
    }

    #[test]
    fn anti_resurrection_delete_and_cascade_delete() -> CoreResult<()> {
        let v = mock_vault();
        let b = v.backend();
        v.save_inference_key_scoped("bailian", "sk-sp-s", None, "coding_plan")?;
        b.set_password("plan_inference:default_bailian", "sk-sp-l1")?;
        b.set_password("bailian_inference_api_key", "sk-sp-l2")?;
        v.delete_inference_key("bailian", None, "coding_plan", "coding_plan")?;
        assert!(v
            .load_inference_key_scoped("bailian", None, "coding_plan", "coding_plan")?
            .is_none());
        assert!(get_slot(&v, "plan_inference:default_bailian")?.is_none());
        assert!(get_slot(&v, "bailian_inference_api_key")?.is_none());
        b.set_password("plan_inference:default_bailian", "sk-tok-keep")?;
        v.delete_inference_key("bailian", None, "coding_plan", "all")?;
        assert_eq!(
            get_slot(&v, "plan_inference:default_bailian")?.as_deref(),
            Some("sk-tok-keep")
        );
        b.set_password("plan_inference:v1", "vk-keep")?;
        v.save_inference_key_scoped("volcengine", "vk-exp", Some("v1"), "coding_plan")?;
        v.delete_inference_key("volcengine", Some("v1"), "coding_plan", "all")?;
        assert_eq!(
            get_slot(&v, "plan_inference:v1")?.as_deref(),
            Some("vk-keep")
        );
        v.save_plan_credentials(
            "xiaomi_mimo",
            &Credentials::new("token_plan", "tp-mon")?,
            Some("default_xiaomi_mimo"),
        )?;
        v.save_inference_key_scoped("xiaomi_mimo", "tp-inf", None, "token_plan")?;
        v.delete_inference_key("xiaomi_mimo", None, "token_plan", "token_plan")?;
        assert_eq!(
            get_slot(&v, "xiaomi_mimo_token_plan_api_key")?.as_deref(),
            Some("tp-mon")
        );
        b.set_password("volcengine_inference_api_key", "vk-prov")?;
        for slug in SCOPE_SLUGS {
            b.set_password(&scoped_inference_slot("v_sub", slug)?, "vk-x")?;
        }
        b.set_password("plan_inference:v_sub", "vk-leg")?;
        v.delete_plan_inference_keys("volcengine", "v_sub")?;
        for slug in SCOPE_SLUGS {
            assert!(get_slot(&v, &scoped_inference_slot("v_sub", slug)?)?.is_none());
        }
        assert!(get_slot(&v, "plan_inference:v_sub")?.is_none());
        assert_eq!(
            get_slot(&v, "volcengine_inference_api_key")?.as_deref(),
            Some("vk-prov")
        );
        v.delete_plan_inference_keys("volcengine", "default_volcengine")?;
        assert!(get_slot(&v, "volcengine_inference_api_key")?.is_none());
        v.delete_plan_inference_keys("volcengine", "default_volcengine")
    }
}
