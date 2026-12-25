#![forbid(unsafe_code)]

//! Offline regression unit tests for Wave R7-1 Lane D (`main_window/settings/**`).

use std::collections::BTreeMap;
use std::path::PathBuf;

use chrono::Utc;
use serde_json::json;
use tpm_core::hookup::openclaw_io::{apply_openclaw_config, restore_openclaw_default};
use tpm_core::http::{HttpError, HttpRequest, HttpResponse, HttpTransport};
use tpm_core::schema::metered::{MeteredAccountConfig, MeteredPreferences};
use tpm_core::schema::write_schema_json;

use crate::main_window::controls::HitAction;
use crate::main_window::settings::apply_claude_hook::{
    remove_claude_hook_with, spec_confirm_claude_hook_remove,
};
use crate::main_window::settings::apply_hookup::{
    build_openclaw_apply_request, resolve_openclaw_agent_id, resolve_openclaw_paths_for_state,
};
use crate::main_window::settings::connectivity::{
    apply_connectivity_result, probe_plan_connectivity_via_transport,
    sanitize_connectivity_feedback, ConnectivityProbeRequest,
};
use crate::main_window::settings::dispatch::dispatch_settings_hit;
use crate::main_window::settings::page_metered_crud::{
    commit_metered_prefs_with, delete_metered_account_with, upsert_metered_account_with,
};
use crate::main_window::settings::security::{
    is_forbidden_ssrf_host, normalize_plan_scope, validate_plan_base_url,
};
use crate::main_window::settings::{SettingsState, EDIT_MET_LABEL};

fn temp_dir(tag: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("tpm-r7d-{tag}-{}", uuid::Uuid::new_v4().simple()));
    let _ = std::fs::create_dir_all(&dir);
    dir
}

fn mk_metered(id: &str, base_url: &str, extra_url: Option<&str>) -> MeteredAccountConfig {
    let mut extra = BTreeMap::new();
    if let Some(u) = extra_url {
        extra.insert("base_url".to_string(), json!(u));
    }
    MeteredAccountConfig {
        account_id: id.to_string(),
        provider: "deepseek".to_string(),
        label: id.to_string(),
        enabled: true,
        region: String::new(),
        base_url: base_url.to_string(),
        reuse_plan_credentials: false,
        currency: "USD".to_string(),
        daily_budget: None,
        monthly_budget: None,
        spike_10m_threshold: None,
        balance_alert_threshold: Some("25".to_string()),
        proxy_inject_key: false,
        refresh_minutes: 5,
        allow_unauthenticated_passthrough: true,
        extra,
    }
}

struct MockHttp {
    status: u16,
    body: Vec<u8>,
    fail_msg: Option<String>,
}

impl HttpTransport for MockHttp {
    fn send(&self, _req: &HttpRequest) -> Result<HttpResponse, HttpError> {
        if let Some(ref msg) = self.fail_msg {
            return Err(HttpError::Transport(msg.clone()));
        }
        Ok(HttpResponse {
            status: self.status,
            headers: Vec::new(),
            body: self.body.clone(),
        })
    }
}

#[test]
fn b04_openclaw_agent_id_honors_default_and_main() -> Result<(), String> {
    let dir = temp_dir("b04");
    let home = dir.join("home");
    let data = dir.join("data");
    std::fs::create_dir_all(&home).map_err(|e| e.to_string())?;
    std::fs::create_dir_all(&data).map_err(|e| e.to_string())?;

    for agent_id in ["default", "main"] {
        let st = SettingsState {
            hookup_cli: "openclaw".to_string(),
            hookup_provider: "xiaomi_mimo".to_string(),
            hookup_api_mode: "openai-completions".to_string(),
            hookup_model: "mimo-v2-pro".to_string(),
            hookup_openclaw_agent_id: agent_id.to_string(),
            ..SettingsState::default()
        };
        assert_eq!(resolve_openclaw_agent_id(&st), agent_id);
        let paths = resolve_openclaw_paths_for_state(&st, &home)?;
        assert_eq!(paths.agent_id, agent_id);
        assert!(paths
            .auth_profiles_path
            .to_string_lossy()
            .contains(&format!("agents{}", std::path::MAIN_SEPARATOR)));
        assert!(paths
            .auth_profiles_path
            .to_string_lossy()
            .contains(agent_id));
        let mut req = build_openclaw_apply_request(
            &st,
            "https://token-plan-cn.xiaomimimo.com/anthropic".to_string(),
            "tp-fake-key-1234".to_string(),
        );
        req.base_url_verified = true;
        assert_eq!(req.agent_id, agent_id);
        let applied = apply_openclaw_config(&data, &paths, &req, 1_700_000_000.0, None)
            .map_err(|e| e.to_string())?;
        assert_eq!(applied.paths.agent_id, agent_id);
        assert!(paths.auth_profiles_path.is_file());
        let restored = restore_openclaw_default(&data, &paths, 1_700_000_010.0, None)
            .map_err(|e| e.to_string())?;
        assert!(restored.restored_default);
    }
    let _ = std::fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn b05_metered_hydrate_switch_delete_clear_key_and_label_guard() -> Result<(), String> {
    let dir = temp_dir("b05");
    let mut prefs = MeteredPreferences::default();
    let both = mk_metered(
        "m0",
        "https://api.deepseek.com",
        Some("https://legacy.example"),
    );
    let mut direct_st = SettingsState::default();
    direct_st.sync_metered_account_fields(&both);
    assert_eq!(direct_st.met_edit_base_url, "https://api.deepseek.com");

    prefs
        .accounts
        .push(mk_metered("m0", "https://api.deepseek.com", None));
    prefs
        .accounts
        .push(mk_metered("m1", "", Some("https://extra-fallback.example")));
    write_schema_json(&dir.join("metered.json"), &prefs, true).map_err(|e| e.to_string())?;

    let mut st = SettingsState::default();
    st.hydrate_from_data_dir(&dir);
    assert_eq!(st.met_edit_label, "m0");
    assert_eq!(st.met_edit_base_url, "https://api.deepseek.com");
    assert_eq!(st.met_edit_currency, "USD");
    assert!(st.met_allow_unauth_passthrough);
    assert_eq!(st.met_balance_alert_threshold, "25");

    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsSelectMeteredAccount(1),
        None,
        std::ptr::null_mut(),
    );
    assert_eq!(st.met_edit_base_url, "https://extra-fallback.example");

    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsAddMeteredAccount,
        None,
        std::ptr::null_mut(),
    );
    assert!(!st.met_allow_unauth_passthrough);
    assert_eq!(st.met_edit_currency, "CNY");
    assert!(st.met_balance_alert_threshold.is_empty());

    // Empty label with URL/Key blocks validation & upsert.
    st.met_edit_base_url = "https://api.deepseek.com".to_string();
    st.met_edit_key = "sk-secret-value".to_string();
    assert!(!st.validate_metered());
    assert!(st.field_error(EDIT_MET_LABEL).is_some());
    assert!(
        upsert_metered_account_with(&mut st, &mut prefs, |_| Ok(None), |_, _, _| Ok(())).is_err()
    );

    // Save clears met_edit_key & syncs selected_metered_idx using pure in-memory mocks.
    st.met_edit_label = "新增按量".to_string();
    let mut saved_creds = Vec::new();
    assert!(commit_metered_prefs_with(
        &mut st,
        &mut prefs,
        &dir,
        |_| Ok(None),
        |id, prov, key| {
            saved_creds.push((id.to_string(), prov.to_string(), key.to_string()));
            Ok(())
        },
        |_| {},
    ));
    assert_eq!(saved_creds.len(), 1);
    assert_eq!(saved_creds[0].2, "sk-secret-value");
    assert!(st.met_edit_key.is_empty());
    assert_eq!(st.selected_metered_idx, st.metered_accounts.len() - 1);

    // Deleting all accounts resets dangerous fields.
    while !st.metered_accounts.is_empty() {
        st.selected_metered_idx = 0;
        assert!(delete_metered_account_with(&mut st, &dir, |_| Ok(())));
    }
    assert!(!st.met_allow_unauth_passthrough);
    assert_eq!(st.met_edit_currency, "CNY");
    assert!(st.met_balance_alert_threshold.is_empty());
    let _ = std::fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn b21_claude_hook_remove_requires_confirmation() {
    let spec = spec_confirm_claude_hook_remove("C:\\u\\.claude\\settings.json");
    assert!(spec.warning);
    assert!(spec.body.contains("settings.json"));

    let mut st = SettingsState {
        claude_hook_installed: true,
        ..SettingsState::default()
    };
    let mut called_rm = false;
    let ok = remove_claude_hook_with(
        &mut st,
        |_| false,
        |_| {
            called_rm = true;
            Ok(1)
        },
    );
    assert!(!ok && !called_rm && st.claude_hook_installed);

    let ok2 = remove_claude_hook_with(&mut st, |_| true, |_| Ok(3));
    assert!(ok2 && !st.claude_hook_installed);
}

#[test]
fn b07_b08_p07_url_ssrf_guard_ak_sk_pairing_and_mock_connectivity() -> Result<(), String> {
    for bad in [
        "http://ark.cn-beijing.volces.com/api/plan",
        "https://127.0.0.1/api",
        "https://localhost/api",
        "https://10.0.0.1/api",
        "https://172.16.0.1/api",
        "https://192.168.1.1/api",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/api",
        "https://[fe80::1]/api",
        "https://[fc00::1]/api",
        "https://[::ffff:127.0.0.1]/api",
        "https://0x7f000001/api",
        "https://2130706433/api",
        "https://evil.com/api",
        "https://volces.com@evil.com/api",
        "https://volces.com.evil.com/api",
    ] {
        assert!(
            validate_plan_base_url("volcengine", bad).is_err(),
            "expected SSRF/host rejection for {bad}"
        );
    }
    assert!(validate_plan_base_url("codex", "https://api.openai.com/v1").is_err());
    assert!(validate_plan_base_url("antigravity", "https://ark.cn-beijing.volces.com").is_err());
    assert!(validate_plan_base_url("volcengine", "   ")?.is_none());
    for bad in [
        "https://ark.cn-beijing.volces.com",
        "https://ark.cn-beijing.volces.com/api/plan",
        "https://open.volcengineapi.com:8443",
        "https://open.volcengineapi.com/v1",
    ] {
        assert!(validate_plan_base_url("volcengine", bad).is_err(), "{bad}");
    }
    assert_eq!(
        validate_plan_base_url("volcengine", "https://open.volcengineapi.com")?,
        Some("https://open.volcengineapi.com".to_string())
    );
    for bad in [
        "https://coding.dashscope.aliyuncs.com",
        "https://modelstudio.cn-beijing.aliyuncs.com:8443",
        "https://modelstudio.cn-beijing.aliyuncs.com/v1",
    ] {
        assert!(validate_plan_base_url("bailian", bad).is_err(), "{bad}");
    }
    for h in tpm_core::providers::signing::ALIYUN_OFFICIAL_HOSTS {
        let expected = format!("https://{h}");
        assert_eq!(
            validate_plan_base_url("bailian", &expected)?,
            Some(expected)
        );
    }
    for r in ["cn", "sgp", "ams"] {
        let expected = format!("https://token-plan-{r}.xiaomimimo.com");
        assert_eq!(
            validate_plan_base_url("xiaomi_mimo", &expected)?,
            Some(expected)
        );
    }
    for bad in [
        "https://token-plan-cn.xiaomimimo.com/anthropic",
        "https://token-plan-cn.xiaomimimo.com:8443",
        "https://evil.xiaomimimo.com",
    ] {
        assert!(validate_plan_base_url("xiaomi_mimo", bad).is_err(), "{bad}");
    }
    assert!(is_forbidden_ssrf_host("fe80::1%25eth0"));
    assert!(is_forbidden_ssrf_host("fe80::1%eth0"));
    assert_eq!(
        normalize_plan_scope("volcengine", "agent_plan")?,
        "agent_plan"
    );
    assert_eq!(
        normalize_plan_scope("antigravity", "antigravity_plan")?,
        "antigravity_plan"
    );
    assert_eq!(normalize_plan_scope("codex", "codex_plan")?, "codex_plan");
    assert_eq!(
        normalize_plan_scope("volcengine", "token_plan")?,
        "agent_plan"
    );
    assert_eq!(normalize_plan_scope("volcengine", "token")?, "agent_plan");
    assert_eq!(normalize_plan_scope("volcengine", "coding")?, "coding_plan");
    assert_eq!(normalize_plan_scope("bailian", "coding")?, "coding_plan");
    assert_eq!(normalize_plan_scope("bailian", "token")?, "token_plan");
    assert_eq!(normalize_plan_scope("xiaomi_mimo", "token")?, "token_plan");
    let mimo_err = normalize_plan_scope("xiaomi_mimo", "coding_plan")
        .err()
        .unwrap_or_default();
    assert!(!mimo_err.is_empty() && !mimo_err.contains('_'));
    let bad_err = normalize_plan_scope("bailian", "invalid_scope")
        .err()
        .unwrap_or_default();
    assert!(!bad_err.is_empty() && !bad_err.contains('_'));
    for (prov, legacy) in [
        ("volcengine", "agent_plan"),
        ("antigravity", "antigravity_plan"),
        ("codex", "codex_plan"),
    ] {
        let mut legacy_st = SettingsState {
            acc_provider: prov.to_string(),
            acc_plan_scope: legacy.to_string(),
            acc_poll_interval: "60".to_string(),
            acc_alert_threshold: "10".to_string(),
            ..SettingsState::default()
        };
        assert!(
            legacy_st.validate_account(),
            "expected {prov}/{legacy} valid"
        );
    }
    let mut mimo_st = SettingsState {
        acc_provider: "xiaomi_mimo".to_string(),
        acc_plan_scope: "coding_plan".to_string(),
        acc_key: "tp-secret-abcdef123456".to_string(),
        ..SettingsState::default()
    };
    let _ = dispatch_settings_hit(
        &mut mimo_st,
        &HitAction::SettingsTestAccountConnectivity,
        None,
        std::ptr::null_mut(),
    );
    assert_eq!(mimo_st.acc_connectivity_gen, 0);
    let mimo_fb = mimo_st
        .status_feedback
        .as_ref()
        .map(|(m, is_err)| (m.as_str(), *is_err));
    assert!(mimo_fb.is_some_and(|(m, is_err)| is_err && !m.contains('_')));
    let mimo_pre_err = probe_plan_connectivity_via_transport(
        &ConnectivityProbeRequest {
            provider: "xiaomi_mimo".to_string(),
            region: "cn".to_string(),
            plan_scope: "coding_plan".to_string(),
            base_url: String::new(),
            saved_account_id: None,
            draft_ak: "tp-secret-abcdef123456".to_string(),
            draft_sk: String::new(),
        },
        MockHttp {
            status: 500,
            body: Vec::new(),
            fail_msg: Some("TRANSPORT_CALLED".to_string()),
        },
        |_, _| Ok(None),
        Utc::now(),
    )
    .err()
    .unwrap_or_default();
    assert!(
        !mimo_pre_err.is_empty()
            && !mimo_pre_err.contains("TRANSPORT_CALLED")
            && !mimo_pre_err.contains('_')
    );

    // SK-only without AK fails validation.
    let mut st = SettingsState {
        acc_provider: "volcengine".to_string(),
        acc_key: String::new(),
        acc_sk: "sk-only-secret-123".to_string(),
        ..SettingsState::default()
    };
    assert!(!st.validate_account());
    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsTestAccountConnectivity,
        None,
        std::ptr::null_mut(),
    );
    assert!(st.acc_connectivity_gen == 0);

    // Mock connectivity rejects non-exact MiMo override URLs before transport.
    for bad_url in [
        "https://token-plan-cn.xiaomimimo.com/anthropic",
        "https://evil.xiaomimimo.com:8443",
    ] {
        let bad_req = ConnectivityProbeRequest {
            provider: "xiaomi_mimo".to_string(),
            region: "cn".to_string(),
            plan_scope: "all".to_string(),
            base_url: bad_url.to_string(),
            saved_account_id: None,
            draft_ak: "tp-secret-abcdef123456".to_string(),
            draft_sk: String::new(),
        };
        let err = probe_plan_connectivity_via_transport(
            &bad_req,
            MockHttp {
                status: 500,
                body: Vec::new(),
                fail_msg: Some("TRANSPORT_CALLED".to_string()),
            },
            |_, _| Ok(None),
            Utc::now(),
        )
        .err()
        .unwrap_or_default();
        assert!(
            !err.is_empty() && !err.contains("TRANSPORT_CALLED"),
            "expected pre-transport rejection for {bad_url}: {err}"
        );
    }

    // Mock connectivity success & secret redaction on error.
    let req = ConnectivityProbeRequest {
        provider: "xiaomi_mimo".to_string(),
        region: "cn".to_string(),
        plan_scope: "all".to_string(),
        base_url: "https://token-plan-cn.xiaomimimo.com".to_string(),
        saved_account_id: None,
        draft_ak: "tp-secret-abcdef123456".to_string(),
        draft_sk: String::new(),
    };
    assert!(!format!("{req:?}").contains("tp-secret-abcdef123456"));
    let ok_msg = probe_plan_connectivity_via_transport(
        &req,
        MockHttp {
            status: 200,
            body:
                br#"{"data":{"plan_code":"pro","quota":{"total_credits":100,"used_credits":10}}}"#
                    .to_vec(),
            fail_msg: None,
        },
        |_, _| Ok(None),
        Utc::now(),
    )?;
    assert!(ok_msg.contains("连通性正常"));
    let err_msg = probe_plan_connectivity_via_transport(
        &req,
        MockHttp {
            status: 0,
            body: Vec::new(),
            fail_msg: Some("boom tp-secret-abcdef123456".to_string()),
        },
        |_, _| Ok(None),
        Utc::now(),
    )
    .err()
    .unwrap_or_default();
    assert!(!err_msg.contains("tp-secret-abcdef123456"));
    let scrubbed = sanitize_connectivity_feedback("err sk-abcdef123456", &["AKLT99999999"]);
    assert!(!scrubbed.contains("sk-abcdef123456"));

    // Stale generation dropped.
    st.acc_connectivity_gen = 2;
    assert!(!apply_connectivity_result(
        &mut st,
        1,
        Ok("stale".to_string())
    ));
    assert!(apply_connectivity_result(
        &mut st,
        2,
        Ok("fresh".to_string())
    ));
    assert_eq!(
        st.status_feedback.as_ref().map(|(m, _)| m.as_str()),
        Some("fresh")
    );
    Ok(())
}
