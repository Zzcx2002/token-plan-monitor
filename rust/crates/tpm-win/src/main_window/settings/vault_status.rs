#![forbid(unsafe_code)]
#![allow(dead_code)] // Wired in R10B-2

//! Zero-plaintext secret presence cache, dynamic Gate #9 pure-Chinese cue banner,
//! and pure-software inline 2-step clear state helpers (`D-51`).
//!
//! Strictly holds ONLY `bool` presence + masked tail hints (`mask_secret_for_display`)
//! and `pending_clear_slot`. ZERO raw secrets retained; ZERO render-thread Vault I/O.

use tpm_core::error::CoreResult;
use tpm_core::hookup::diff_preview::mask_secret_for_display;
use tpm_core::vault::{default_plan_account_id, CredentialVault, SecretBackend};

pub const SAVED_BADGE_LABEL: &str = "已保存";
pub const CLEAR_SECRET_BUTTON_LABEL: &str = "清除密钥";
pub const CLEAR_CONFIRM_PROMPT: &str = "确认清除凭据库中已保存的密钥？（仅删密钥，保留账号与配置）";
pub const CLEAR_CONFIRM_YES_LABEL: &str = "确认清除";
pub const CLEAR_CONFIRM_CANCEL_LABEL: &str = "取消";
pub const HOOKUP_SAVE_KEY_CHECKBOX_LABEL: &str = "安全保存密钥至凭据库（下次免填）";
pub const HOOKUP_MIMO_ISOLATION_HINT: &str = "独立存至推理槽位，不与监控密钥混用";

/// Dynamic cue banner text for an already-saved secret field with empty draft input.
pub fn saved_secret_cue_banner(width_dp: f32) -> &'static str {
    if width_dp >= 320.0 {
        "已安全保存（留空保持不变，输入新密钥将覆盖）"
    } else {
        "已安全保存 · 留空保持不变"
    }
}

/// Return the masked tail hint only when saved and remaining label-row width is `>= 180dp`.
pub fn masked_hint_if_wide(presence: &SlotPresence, remaining_w_dp: f32) -> Option<&str> {
    if presence.saved && remaining_w_dp >= 180.0 {
        presence.masked_hint.as_deref()
    } else {
        None
    }
}

/// Target Vault slot selected for inline 2-step clear confirmation.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ClearSecretTarget {
    PlanAccount {
        provider: String,
        account_id: String,
    },
    MeteredAccount {
        account_id: String,
    },
    HookupPlanInference {
        provider: String,
        account_id: Option<String>,
        scope_slug: String,
        account_plan_scope: String,
    },
    HookupManual {
        provider: String,
        custom_url: Option<String>,
    },
}

/// Presence metadata for a single secret slot (ZERO raw secrets stored).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct SlotPresence {
    pub saved: bool,
    pub masked_hint: Option<String>,
}

impl SlotPresence {
    fn from_secret(secret: Option<String>) -> Self {
        match secret
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
        {
            Some(val) => {
                let masked = mask_secret_for_display(&val);
                let hint = (!masked.is_empty()).then_some(masked);
                Self {
                    saved: true,
                    masked_hint: hint,
                }
            }
            None => Self::default(),
        }
    }
}

/// In-memory cache refreshed only on discrete state transitions (NEVER in render loops).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct SecretPresenceCache {
    pub plan_account: SlotPresence,
    pub plan_ak_hint: Option<String>,
    pub metered_account: SlotPresence,
    pub hookup_key: SlotPresence,
    pub pending_clear_slot: Option<ClearSecretTarget>,
}

impl SecretPresenceCache {
    /// Refresh presence for the selected subscription plan account.
    pub fn refresh_plan_account(
        &mut self,
        vault: &dyn SecretBackend,
        provider: &str,
        account_id: Option<&str>,
    ) {
        if matches!(provider.trim(), "antigravity" | "codex") {
            self.plan_account = SlotPresence::default();
            self.plan_ak_hint = None;
            return;
        }
        let Some(id) = account_id.map(str::trim).filter(|s| !s.is_empty()) else {
            self.plan_account = SlotPresence::default();
            self.plan_ak_hint = None;
            return;
        };
        let cv = CredentialVault::new(vault);
        match cv.load_plan_credentials(provider, Some(id)) {
            Ok(Some(creds)) => {
                let is_mimo = provider.trim() == "xiaomi_mimo";
                self.plan_ak_hint = if is_mimo {
                    None
                } else {
                    let m = mask_secret_for_display(&creds.access_key_id);
                    (!m.is_empty()).then_some(m)
                };
                self.plan_account = SlotPresence::from_secret(Some(creds.secret_access_key));
            }
            _ => {
                self.plan_account = SlotPresence::default();
                self.plan_ak_hint = None;
            }
        }
    }

    /// Refresh presence for the selected metered account API key slot.
    pub fn refresh_metered_account(&mut self, vault: &dyn SecretBackend, account_id: Option<&str>) {
        let Some(id) = account_id.map(str::trim).filter(|s| !s.is_empty()) else {
            self.metered_account = SlotPresence::default();
            return;
        };
        let cv = CredentialVault::new(vault);
        self.metered_account = match cv.load_metered_secret(id, "api_key") {
            Ok(opt) => SlotPresence::from_secret(opt),
            Err(_) => SlotPresence::default(),
        };
    }

    /// Refresh presence for a scoped plan inference key (obeys `D-38` and `D-HM-3`).
    pub fn refresh_hookup_plan(
        &mut self,
        vault: &dyn SecretBackend,
        provider: &str,
        account_id: Option<&str>,
        scope_slug: &str,
        account_plan_scope: &str,
    ) {
        let cv = CredentialVault::new(vault);
        self.hookup_key = match cv.load_inference_key_scoped(
            provider,
            account_id,
            scope_slug,
            account_plan_scope,
        ) {
            Ok(opt) => SlotPresence::from_secret(opt),
            Err(_) => SlotPresence::default(),
        };
    }

    /// Refresh presence for a manual or custom-origin hookup key.
    pub fn refresh_hookup_manual(
        &mut self,
        vault: &dyn SecretBackend,
        provider: &str,
        custom_url: Option<&str>,
    ) {
        let cv = CredentialVault::new(vault);
        self.hookup_key = match cv.load_manual_hookup_key(provider, custom_url) {
            Ok(opt) => SlotPresence::from_secret(opt),
            Err(_) => SlotPresence::default(),
        };
    }

    /// Clear cached hookup presence (e.g. local proxy mode or unparseable custom URL).
    pub fn clear_hookup_presence(&mut self) {
        self.hookup_key = SlotPresence::default();
    }

    /// Step 1 of inline 2-step clear: arm confirmation banner for `target`.
    pub fn arm_clear(&mut self, target: ClearSecretTarget) {
        self.pending_clear_slot = Some(target);
    }

    /// Cancel any armed inline 2-step clear confirmation.
    pub fn cancel_clear(&mut self) {
        self.pending_clear_slot = None;
    }

    /// Check whether inline clear confirmation is currently armed for `target`.
    pub fn is_clear_armed_for(&self, target: &ClearSecretTarget) -> bool {
        self.pending_clear_slot.as_ref() == Some(target)
    }

    /// Step 2 of inline 2-step clear: delete the armed Vault slot and update cache.
    /// Returns `Ok(false)` when no clear confirmation was armed.
    pub fn confirm_clear(&mut self, vault: &dyn SecretBackend) -> CoreResult<bool> {
        let Some(target) = self.pending_clear_slot.take() else {
            return Ok(false);
        };
        let cv = CredentialVault::new(vault);
        match target {
            ClearSecretTarget::PlanAccount {
                provider,
                account_id,
            } => {
                let include_legacy =
                    default_plan_account_id(&provider).ok().as_deref() == Some(account_id.trim());
                cv.delete_plan_credentials(&provider, &account_id, include_legacy)?;
                self.plan_account = SlotPresence::default();
                self.plan_ak_hint = None;
            }
            ClearSecretTarget::MeteredAccount { account_id } => {
                cv.delete_metered_secrets(&account_id)?;
                self.metered_account = SlotPresence::default();
            }
            ClearSecretTarget::HookupPlanInference {
                provider,
                account_id,
                scope_slug,
                account_plan_scope,
            } => {
                cv.delete_inference_key(
                    &provider,
                    account_id.as_deref(),
                    &scope_slug,
                    &account_plan_scope,
                )?;
                self.refresh_hookup_plan(
                    vault,
                    &provider,
                    account_id.as_deref(),
                    &scope_slug,
                    &account_plan_scope,
                );
            }
            ClearSecretTarget::HookupManual {
                provider,
                custom_url,
            } => {
                cv.delete_manual_hookup_key(&provider, custom_url.as_deref())?;
                self.hookup_key = SlotPresence::default();
            }
        }
        Ok(true)
    }
}

#[cfg(test)]
mod tests {
    use std::cell::RefCell;
    use std::collections::BTreeMap;

    use tpm_core::vault::Credentials;

    use super::*;

    #[derive(Default)]
    struct MockBackend {
        map: RefCell<BTreeMap<String, String>>,
    }

    impl SecretBackend for MockBackend {
        fn get_password(&self, username: &str) -> CoreResult<Option<String>> {
            Ok(self.map.borrow().get(username).cloned())
        }

        fn set_password(&self, username: &str, secret: &str) -> CoreResult<()> {
            self.map
                .borrow_mut()
                .insert(username.to_string(), secret.to_string());
            Ok(())
        }

        fn delete_password(&self, username: &str) -> CoreResult<bool> {
            Ok(self.map.borrow_mut().remove(username).is_some())
        }
    }

    #[test]
    fn cue_banner_width_thresholds_and_gate9_chinese_copy() {
        assert_eq!(
            saved_secret_cue_banner(320.0),
            "已安全保存（留空保持不变，输入新密钥将覆盖）"
        );
        assert_eq!(saved_secret_cue_banner(319.9), "已安全保存 · 留空保持不变");
        for text in [
            SAVED_BADGE_LABEL,
            CLEAR_SECRET_BUTTON_LABEL,
            CLEAR_CONFIRM_PROMPT,
            CLEAR_CONFIRM_YES_LABEL,
            CLEAR_CONFIRM_CANCEL_LABEL,
            HOOKUP_SAVE_KEY_CHECKBOX_LABEL,
            HOOKUP_MIMO_ISOLATION_HINT,
            saved_secret_cue_banner(400.0),
            saved_secret_cue_banner(200.0),
        ] {
            assert!(!text.contains('_'), "underscore leak in {text}");
            assert!(!text.contains('\u{2192}'), "arrow tofu leak in {text}");
        }
        let p = SlotPresence {
            saved: true,
            masked_hint: Some("sk-a•••f2c".to_string()),
        };
        assert_eq!(masked_hint_if_wide(&p, 180.0), Some("sk-a•••f2c"));
        assert_eq!(masked_hint_if_wide(&p, 179.9), None);
        assert_eq!(masked_hint_if_wide(&SlotPresence::default(), 300.0), None);
    }

    #[test]
    fn cache_stores_zero_raw_secrets_and_enforces_mimo_d_hm_3() -> CoreResult<()> {
        let backend = MockBackend::default();
        let cv = CredentialVault::new(&backend);
        let ak = "AKIA-PLAN-SECRET-1111";
        let sk = "SK-PLAN-SECRET-2222";
        let met = "sk-METERED-SECRET-3333";
        let hk_plan = "sk-sp-HOOKPLAN-4444";
        let hk_man = "sk-CUSTOM-MANUAL-5555";
        let mimo_mon = "tp-MIMO-MON-6666";

        cv.save_plan_credentials("volcengine", &Credentials::new(ak, sk)?, Some("v1"))?;
        cv.save_metered_secret("m_acct", "api_key", met, Some("deepseek"))?;
        cv.save_inference_key_scoped("bailian", hk_plan, Some("b1"), "coding_plan")?;
        cv.save_manual_hookup_key("custom", Some("https://a.example/v1"), hk_man)?;
        cv.save_plan_credentials(
            "xiaomi_mimo",
            &Credentials::new("token_plan", mimo_mon)?,
            Some("default_xiaomi_mimo"),
        )?;

        let mut cache = SecretPresenceCache::default();
        cache.refresh_plan_account(&backend, "volcengine", Some("v1"));
        cache.refresh_metered_account(&backend, Some("m_acct"));
        cache.refresh_hookup_plan(&backend, "bailian", Some("b1"), "coding_plan", "all");
        assert!(cache.plan_account.saved && cache.plan_ak_hint.is_some());
        assert!(cache.metered_account.saved && cache.metered_account.masked_hint.is_some());
        assert!(cache.hookup_key.saved && cache.hookup_key.masked_hint.is_some());

        // M-2: None or blank account_id must NEVER leak legacy default credentials.
        cv.save_plan_credentials(
            "volcengine",
            &Credentials::new(ak, sk)?,
            Some("default_volcengine"),
        )?;
        for blank in [None, Some(""), Some("   ")] {
            cache.refresh_plan_account(&backend, "volcengine", blank);
            assert!(!cache.plan_account.saved);
            assert_eq!(cache.plan_account.masked_hint, None);
            assert_eq!(cache.plan_ak_hint, None);
        }
        cache.refresh_plan_account(&backend, "volcengine", Some("default_volcengine"));
        assert!(cache.plan_account.saved && cache.plan_ak_hint.is_some());

        let dbg = format!("{cache:?}");
        for raw in [ak, sk, met, hk_plan, hk_man, mimo_mon] {
            assert!(!dbg.contains(raw), "raw secret leaked in cache Debug");
        }

        // Custom origin isolation: b.example must read unsaved.
        cache.refresh_hookup_manual(&backend, "custom", Some("https://a.example:443/other"));
        assert!(cache.hookup_key.saved);
        assert!(!format!("{cache:?}").contains(hk_man));
        cache.refresh_hookup_manual(&backend, "custom", Some("https://b.example"));
        assert!(!cache.hookup_key.saved);
        cache.refresh_hookup_manual(&backend, "custom", Some(""));
        assert!(!cache.hookup_key.saved);

        // MiMo D-HM-3: monitoring slot does NOT mark hookup inference slot saved,
        // and plan_ak_hint never exposes internal `"token_plan"` marker.
        cache.refresh_plan_account(&backend, "xiaomi_mimo", Some("default_xiaomi_mimo"));
        assert!(cache.plan_account.saved);
        assert_eq!(cache.plan_ak_hint, None);
        cache.refresh_hookup_plan(
            &backend,
            "xiaomi_mimo",
            Some("default_xiaomi_mimo"),
            "token_plan",
            "token_plan",
        );
        assert!(!cache.hookup_key.saved);
        Ok(())
    }

    #[test]
    fn two_step_clear_state_machine_and_anti_resurrection() -> CoreResult<()> {
        let backend = MockBackend::default();
        let cv = CredentialVault::new(&backend);
        cv.save_plan_credentials(
            "volcengine",
            &Credentials::new("ak-del", "sk-del")?,
            Some("default_volcengine"),
        )?;
        cv.save_metered_secret("m1", "api_key", "sk-met-del", Some("deepseek"))?;
        cv.save_inference_key_scoped("bailian", "sk-sp-del", None, "coding_plan")?;
        backend.set_password("bailian_inference_api_key", "sk-sp-legacy-del")?;
        cv.save_manual_hookup_key("custom", Some("https://x.example"), "sk-man-del")?;

        let mut cache = SecretPresenceCache::default();
        cache.refresh_plan_account(&backend, "volcengine", Some("default_volcengine"));
        cache.refresh_metered_account(&backend, Some("m1"));
        cache.refresh_hookup_plan(&backend, "bailian", None, "coding_plan", "coding_plan");

        // Disarmed confirm is a no-op.
        assert!(!cache.confirm_clear(&backend)?);
        assert!(cache.plan_account.saved);

        // Cancel leaves slot intact.
        let plan_target = ClearSecretTarget::PlanAccount {
            provider: "volcengine".into(),
            account_id: "default_volcengine".into(),
        };
        cache.arm_clear(plan_target.clone());
        assert!(cache.is_clear_armed_for(&plan_target));
        cache.cancel_clear();
        assert!(!cache.is_clear_armed_for(&plan_target));
        assert!(!cache.confirm_clear(&backend)?);
        assert!(cv
            .load_plan_credentials("volcengine", Some("default_volcengine"))?
            .is_some());

        // L-2: padded account_id still clears legacy slots for default_volcengine.
        let padded_plan_target = ClearSecretTarget::PlanAccount {
            provider: "volcengine".into(),
            account_id: " default_volcengine ".into(),
        };
        cache.arm_clear(padded_plan_target);
        assert!(cache.confirm_clear(&backend)?);
        assert!(!cache.plan_account.saved);
        assert!(cv
            .load_plan_credentials("volcengine", Some("default_volcengine"))?
            .is_none());
        assert!(backend.get_password("volcengine_access_key_id")?.is_none());
        assert!(backend
            .get_password("volcengine_secret_access_key")?
            .is_none());

        cache.arm_clear(ClearSecretTarget::MeteredAccount {
            account_id: "m1".into(),
        });
        assert!(cache.confirm_clear(&backend)?);
        assert!(!cache.metered_account.saved);
        assert!(cv.load_metered_secret("m1", "api_key")?.is_none());

        cache.arm_clear(ClearSecretTarget::HookupPlanInference {
            provider: "bailian".into(),
            account_id: None,
            scope_slug: "coding_plan".into(),
            account_plan_scope: "coding_plan".into(),
        });
        assert!(cache.confirm_clear(&backend)?);
        assert!(!cache.hookup_key.saved);
        assert!(backend.get_password("bailian_inference_api_key")?.is_none());

        cache.refresh_hookup_manual(&backend, "custom", Some("https://x.example"));
        assert!(cache.hookup_key.saved);
        cache.arm_clear(ClearSecretTarget::HookupManual {
            provider: "custom".into(),
            custom_url: Some("https://x.example".into()),
        });
        assert!(cache.confirm_clear(&backend)?);
        assert!(!cache.hookup_key.saved);
        assert!(cv
            .load_manual_hookup_key("custom", Some("https://x.example"))?
            .is_none());
        Ok(())
    }
}
