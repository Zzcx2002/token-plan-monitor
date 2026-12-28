#![forbid(unsafe_code)]

//! Adversarial regression tests for Wave R8-1 blind-review fixes (`H-1..H-3`, `M-1..M-2`).

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use tpm_core::hookup::claude_code::resolve_settings_path;
use tpm_core::hookup::openclaw_cli::resolve_openclaw_paths;
use tpm_core::schema::config::PlanAccountConfig;

use crate::main_window::settings::apply::confirm_fetch_models_action;
use crate::main_window::settings::apply_hookup::{
    execute_hookup_confirm_with, prepare_hookup_apply_confirm_with, prepare_hookup_restore_confirm,
};
use crate::main_window::settings::hookup_drafts::{
    hydrate_hookup_prefs, persist_hookup_prefs, seed_hookup_fields_for_context,
};
use crate::main_window::settings::page_hookup_confirm::{
    can_confirm_hookup_apply, HookupConfirmState,
};
use crate::main_window::settings::security::is_forbidden_ssrf_host;
use crate::main_window::settings::SettingsState;

pub(super) struct TempGuard(PathBuf);
impl TempGuard {
    pub(super) fn new(tag: &str) -> Result<Self, String> {
        let dir =
            std::env::temp_dir().join(format!("tpm-r8br-{tag}-{}", uuid::Uuid::new_v4().simple()));
        std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
        Ok(Self(dir))
    }
    pub(super) fn path(&self) -> &Path {
        &self.0
    }
}
impl Drop for TempGuard {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

pub(super) fn mk_plan(id: &str, provider: &str, region: &str, scope: &str) -> PlanAccountConfig {
    PlanAccountConfig {
        account_id: id.to_string(),
        provider: provider.to_string(),
        region: region.to_string(),
        label: id.to_string(),
        enabled: true,
        plan_scope: scope.to_string(),
        extra: BTreeMap::new(),
    }
}

pub(super) fn approve_apply(st: &mut SettingsState) {
    if let Some(HookupConfirmState::Apply(ref mut c)) = st.hookup_confirm {
        c.interactive_checked = true;
        c.out_of_allowlist_checked = true;
        c.unofficial_domain_checked = true;
    }
}

fn write_file(path: &Path, body: &str) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    std::fs::write(path, body).map_err(|e| e.to_string())
}

#[test]
fn h1_openclaw_three_file_toctou_and_corrupted_sidecar_preview() -> Result<(), String> {
    let data = TempGuard::new("h1d")?;
    let home = TempGuard::new("h1h")?;
    let paths = resolve_openclaw_paths(None, None, None, home.path(), "default")
        .map_err(|e| e.to_string())?;
    write_file(&paths.config_path, "{}\n")?;
    write_file(&paths.auth_profiles_path, "{\"profiles\":{}}\n")?;
    write_file(&paths.models_path, "{\"providers\":{}}\n")?;

    let mut st = SettingsState {
        plan_accounts: vec![mk_plan("volc", "volcengine", "cn-beijing", "coding_plan")],
        hookup_cli: "openclaw".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_plan_account_id: Some("volc".to_string()),
        hookup_plan_scope_override: "coding_plan".to_string(),
        hookup_base_url: "https://ark.cn-beijing.volces.com/api/coding/v3".to_string(),
        hookup_model: "ark-code-latest".to_string(),
        hookup_api_mode: "openai-completions".to_string(),
        hookup_auth_style: "api_key".to_string(),
        hookup_api_key: "sk-test-openclaw-1234".to_string(),
        hookup_openclaw_agent_id: "default".to_string(),
        ..SettingsState::default()
    };

    // Apply preview captures all 3 digests; mutating auth-profiles.json blocks confirm.
    st.hookup_confirm =
        prepare_hookup_apply_confirm_with(&mut st, Some(home.path()), |_, _| Ok(None));
    let Some(HookupConfirmState::Apply(ref c)) = st.hookup_confirm else {
        return Err("expected openclaw apply confirm".to_string());
    };
    assert!(c.expected_auth_digest.is_some());
    assert!(c.expected_models_digest.is_some());
    approve_apply(&mut st);
    write_file(
        &paths.auth_profiles_path,
        "{\"profiles\":{\"x\":{\"type\":\"api_key\"}}}\n",
    )?;
    assert!(!execute_hookup_confirm_with(
        &mut st,
        data.path(),
        Some(home.path()),
        |_, _| Ok(None),
        |_, _, _| Ok(()),
    ));

    // Re-preview; mutating models.json blocks confirm.
    st.hookup_confirm =
        prepare_hookup_apply_confirm_with(&mut st, Some(home.path()), |_, _| Ok(None));
    approve_apply(&mut st);
    write_file(&paths.models_path, "{\"providers\":{\"other\":{}}}\n")?;
    assert!(!execute_hookup_confirm_with(
        &mut st,
        data.path(),
        Some(home.path()),
        |_, _| Ok(None),
        |_, _, _| Ok(()),
    ));

    // Corrupted models.json hard-blocks preview.
    write_file(&paths.models_path, "{broken-json")?;
    st.hookup_confirm =
        prepare_hookup_apply_confirm_with(&mut st, Some(home.path()), |_, _| Ok(None));
    let Some(HookupConfirmState::Apply(ref c_bad)) = st.hookup_confirm else {
        return Err("expected blocked openclaw apply confirm".to_string());
    };
    assert!(c_bad.hard_blocked_reason.is_some());
    assert!(!can_confirm_hookup_apply(c_bad));

    // Fix models.json, apply cleanly, then mutate auth-profiles.json before restore confirm.
    write_file(&paths.models_path, "{\"providers\":{}}\n")?;
    st.hookup_confirm =
        prepare_hookup_apply_confirm_with(&mut st, Some(home.path()), |_, _| Ok(None));
    approve_apply(&mut st);
    assert!(execute_hookup_confirm_with(
        &mut st,
        data.path(),
        Some(home.path()),
        |_, _| Ok(None),
        |_, _, _| Ok(()),
    ));
    st.hookup_confirm = prepare_hookup_restore_confirm(&mut st, Some(home.path()));
    write_file(&paths.auth_profiles_path, "{\"profiles\":{\"race\":{}}}\n")?;
    assert!(!execute_hookup_confirm_with(
        &mut st,
        data.path(),
        Some(home.path()),
        |_, _| Ok(None),
        |_, _, _| Ok(()),
    ));
    Ok(())
}

#[test]
fn h2_same_provider_multi_account_switching() {
    let volc_coding = mk_plan("volc_c", "volcengine", "cn-beijing", "coding_plan");
    let volc_agent = mk_plan("volc_a", "volcengine", "cn-beijing", "agent_plan");
    let mimo_cn = mk_plan("mimo_cn", "xiaomi_mimo", "cn", "token_plan");
    let mimo_sgp = mk_plan("mimo_sgp", "xiaomi_mimo", "sgp", "token_plan");
    let mut st = SettingsState {
        plan_accounts: vec![
            volc_coding.clone(),
            volc_agent.clone(),
            mimo_cn.clone(),
            mimo_sgp.clone(),
        ],
        hookup_cli: "claude".to_string(),
        hookup_source_kind: "plan".to_string(),
        ..SettingsState::default()
    };

    st.apply_plan_account_to_hookup(&volc_coding, Some("claude"), None);
    assert_eq!(st.hookup_plan_account_id.as_deref(), Some("volc_c"));
    assert_eq!(st.hookup_plan_scope_override, "coding_plan");
    assert!(st.hookup_base_url.contains("/api/coding"));

    st.apply_plan_account_to_hookup(&volc_agent, Some("claude"), None);
    assert_eq!(st.hookup_plan_account_id.as_deref(), Some("volc_a"));
    assert_eq!(st.hookup_plan_scope_override, "agent_plan");
    assert!(st.hookup_base_url.contains("/api/plan"));

    st.apply_plan_account_to_hookup(&mimo_cn, Some("claude"), None);
    assert_eq!(st.hookup_plan_account_id.as_deref(), Some("mimo_cn"));
    assert!(st.hookup_region_override.is_empty());
    assert!(st.hookup_base_url.contains("token-plan-cn"));

    st.apply_plan_account_to_hookup(&mimo_sgp, Some("claude"), None);
    assert_eq!(st.hookup_plan_account_id.as_deref(), Some("mimo_sgp"));
    assert_eq!(st.hookup_region_override, "sgp");
    assert!(st.hookup_base_url.contains("token-plan-sgp"));
}

#[test]
fn h3_ssrf_production_path_blocks_zone_id_and_internal() {
    for host in [
        "fe80::1%25eth0",
        "metadata.google.internal",
        "8.8.8.8%25foo",
        "metadata.google.internal%25x",
    ] {
        assert!(is_forbidden_ssrf_host(host), "expected block for {host}");
    }
    for url in [
        "https://[fe80::1%25eth0]/v1",
        "https://metadata.google.internal/v1",
        "https://8.8.8.8%25foo/v1",
        "https://metadata.google.internal%25x/v1",
    ] {
        let mut st = SettingsState {
            hookup_source_kind: "manual".to_string(),
            hookup_base_url: url.to_string(),
            ..SettingsState::default()
        };
        assert!(
            !confirm_fetch_models_action(&mut st, std::ptr::null_mut()),
            "expected fetch block for {url}"
        );
        let msg = st.hookup_feedback.map(|(m, _)| m).unwrap_or_default();
        assert!(
            msg.contains("已拦截"),
            "unexpected feedback for {url}: {msg}"
        );
    }
}

#[test]
fn m1_restart_prefs_preserve_codex_wire_api_and_hermes_api_mode() -> Result<(), String> {
    let data = TempGuard::new("m1")?;
    let mut writer = SettingsState {
        hookup_cli: "codex".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_model: "ark-code-latest".to_string(),
        hookup_base_url: "https://ark.cn-beijing.volces.com/api/coding/v3".to_string(),
        hookup_api_mode: "chat".to_string(),
        hookup_auth_style: "env_key".to_string(),
        hookup_env_key: "TPM_TEST_KEY".to_string(),
        ..SettingsState::default()
    };
    persist_hookup_prefs(&mut writer, data.path())?;

    writer.hookup_cli = "hermes".to_string();
    writer.hookup_provider = "bailian".to_string();
    writer.hookup_model = "qwen3.7-plus".to_string();
    writer.hookup_base_url = "https://coding.dashscope.aliyuncs.com/apps/anthropic".to_string();
    writer.hookup_api_mode = "anthropic_messages".to_string();
    writer.hookup_auth_style = "api_key".to_string();
    persist_hookup_prefs(&mut writer, data.path())?;

    let mut restarted = SettingsState::default();
    hydrate_hookup_prefs(&mut restarted, data.path());
    restarted.hookup_cli = "codex".to_string();
    restarted.hookup_provider = "volcengine".to_string();
    seed_hookup_fields_for_context(&mut restarted, None, Some(data.path()));
    assert_eq!(restarted.hookup_api_mode, "chat");
    assert_eq!(restarted.hookup_auth_style, "env_key");

    restarted.hookup_cli = "hermes".to_string();
    restarted.hookup_provider = "bailian".to_string();
    seed_hookup_fields_for_context(&mut restarted, None, Some(data.path()));
    assert_eq!(restarted.hookup_api_mode, "anthropic_messages");
    Ok(())
}

#[test]
fn m2_claude_baseline_preserved_across_second_apply_and_failed_toctou() -> Result<(), String> {
    let data = TempGuard::new("m2d")?;
    let home = TempGuard::new("m2h")?;
    let settings_path = resolve_settings_path(None, home.path());
    write_file(
        &settings_path,
        "{\n  \"env\": { \"ANTHROPIC_MODEL\": \"claude-user-orig\" },\n  \"hooks\": { \"Stop\": [] }\n}\n",
    )?;
    let mut st = SettingsState {
        plan_accounts: vec![mk_plan("volc", "volcengine", "cn-beijing", "coding_plan")],
        hookup_cli: "claude".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_plan_account_id: Some("volc".to_string()),
        hookup_plan_scope_override: "coding_plan".to_string(),
        hookup_base_url: "https://ark.cn-beijing.volces.com/api/coding".to_string(),
        hookup_model: "ark-code-latest".to_string(),
        hookup_auth_style: "api_key".to_string(),
        hookup_api_key: "sk-claude-test-1234".to_string(),
        ..SettingsState::default()
    };

    // 1st apply succeeds and records original baseline.
    st.hookup_confirm =
        prepare_hookup_apply_confirm_with(&mut st, Some(home.path()), |_, _| Ok(None));
    approve_apply(&mut st);
    assert!(execute_hookup_confirm_with(
        &mut st,
        data.path(),
        Some(home.path()),
        |_, _| Ok(None),
        |_, _, _| Ok(()),
    ));
    let orig_baseline = st.hookup_claude_baseline.clone();
    assert!(orig_baseline.is_some());

    // Stale 2nd apply fails TOCTOU; baseline remains original.
    st.hookup_model = "kimi-k2.5".to_string();
    st.hookup_confirm =
        prepare_hookup_apply_confirm_with(&mut st, Some(home.path()), |_, _| Ok(None));
    approve_apply(&mut st);
    if let Some(HookupConfirmState::Apply(ref mut c)) = st.hookup_confirm {
        c.expected_digest = "stale-digest".to_string();
    }
    assert!(!execute_hookup_confirm_with(
        &mut st,
        data.path(),
        Some(home.path()),
        |_, _| Ok(None),
        |_, _, _| Ok(()),
    ));
    assert_eq!(st.hookup_claude_baseline, orig_baseline);

    // 2nd apply succeeds; baseline still stays original (NOT overwritten with 1st apply).
    // D-51 clears hookup_api_key after apply success; re-supply key for 2nd apply.
    st.hookup_api_key = "sk-claude-test-1234".to_string();
    st.hookup_confirm =
        prepare_hookup_apply_confirm_with(&mut st, Some(home.path()), |_, _| Ok(None));
    approve_apply(&mut st);
    assert!(execute_hookup_confirm_with(
        &mut st,
        data.path(),
        Some(home.path()),
        |_, _| Ok(None),
        |_, _, _| Ok(()),
    ));
    assert_eq!(st.hookup_claude_baseline, orig_baseline);

    // Restore reverts original model, keeps hooks, clears baseline.
    st.hookup_confirm = prepare_hookup_restore_confirm(&mut st, Some(home.path()));
    assert!(execute_hookup_confirm_with(
        &mut st,
        data.path(),
        Some(home.path()),
        |_, _| Ok(None),
        |_, _, _| Ok(()),
    ));
    assert!(st.hookup_claude_baseline.is_none());
    let restored = std::fs::read_to_string(&settings_path).map_err(|e| e.to_string())?;
    assert!(restored.contains("claude-user-orig"));
    assert!(restored.contains("\"hooks\""));

    // Fresh state on already TPM-managed file must NOT capture TPM URL as baseline.
    let mut fresh = SettingsState {
        plan_accounts: vec![mk_plan("volc", "volcengine", "cn-beijing", "coding_plan")],
        hookup_cli: "claude".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_plan_account_id: Some("volc".to_string()),
        hookup_plan_scope_override: "coding_plan".to_string(),
        hookup_base_url: "https://ark.cn-beijing.volces.com/api/coding".to_string(),
        hookup_model: "ark-code-latest".to_string(),
        hookup_auth_style: "api_key".to_string(),
        hookup_api_key: "sk-claude-test-5678".to_string(),
        ..SettingsState::default()
    };
    write_file(
        &settings_path,
        "{\"env\":{\"ANTHROPIC_BASE_URL\":\"https://ark.cn-beijing.volces.com/api/coding\"}}\n",
    )?;
    fresh.hookup_confirm =
        prepare_hookup_apply_confirm_with(&mut fresh, Some(home.path()), |_, _| Ok(None));
    approve_apply(&mut fresh);
    assert!(execute_hookup_confirm_with(
        &mut fresh,
        data.path(),
        Some(home.path()),
        |_, _| Ok(None),
        |_, _, _| Ok(()),
    ));
    assert!(fresh.hookup_claude_baseline.is_none());
    Ok(())
}
