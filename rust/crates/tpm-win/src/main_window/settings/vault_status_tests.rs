#![forbid(unsafe_code)]

use std::cell::RefCell;
use std::collections::BTreeMap;

use tpm_core::error::CoreResult;
use tpm_core::vault::{CredentialVault, Credentials, SecretBackend};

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
        error_zh: None,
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
