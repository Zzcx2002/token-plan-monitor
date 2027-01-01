#![forbid(unsafe_code)]

//! Wave H1 Stage 2 (`tpm-win`) unit tests covering 2A, 2B, 2C, 2D, 2E, and 2F.

use std::collections::BTreeMap;
use std::fs;
use std::path::PathBuf;
use std::sync::Mutex;

use tpm_core::error::CoreResult;
use tpm_core::hookup::matrix::PlanScopeKind;
use tpm_core::hookup::openclaw_cli::DEFAULT_OPENCLAW_AGENT_ID;
use tpm_core::hookup::probe_auth::HookupProbeAuthStatus;
use tpm_core::http::{HttpResponse, MockTransport};
use tpm_core::schema::agents::{AgentsFile, CustomAgentSpec};
use tpm_core::schema::hookup::{GenericHookupPrefs, HookupPrefsFile};
use tpm_core::vault::SecretBackend;

use crate::main_window::controls::{HitAction, HitRegion};
use crate::main_window::input::{
    content_focusable_hit_indices, handle_key_down, FocusZone, VK_DOWN, VK_ESCAPE, VK_RETURN,
    VK_SPACE, VK_TAB, VK_UP,
};
use crate::main_window::settings::apply_hookup::resolve_openclaw_agent_id;
use crate::main_window::settings::apply_hookup_probe_gate::execute_hookup_confirm_with_probe_transport;
use crate::main_window::settings::hookup_prefs_io::{
    apply_cli_or_mode_reset, apply_prefs_fallback, apply_provider_switch_reset,
    persist_batch_target_pref,
};
use crate::main_window::settings::page_hookup_banners::{
    account_key_placeholder, hookup_key_placeholder, hookup_key_pool_hint, key_pool_hint_colors,
    metered_key_placeholder, probe_auth_block_colors,
};
use crate::main_window::settings::page_hookup_confirm::{
    HookupApplyConfirmState, HookupConfirmState,
};
use crate::main_window::settings::vault_status::ClearSecretTarget;
use crate::main_window::settings::SettingsState;
use crate::main_window::tokens_kpi::export_tokens_csv;
use crate::main_window::MainWindowSurface;
use crate::state_m3::{MainTab, TokenDims, TokenModelRow};
use crate::surfaces::card::card_input::{handle_card_key, CardKeyAction};
use crate::surfaces::island::{handle_island_key, IslandKeyAction};

#[derive(Default)]
struct MemVault {
    data: Mutex<BTreeMap<String, Vec<u8>>>,
}

impl SecretBackend for MemVault {
    fn get_password(&self, username: &str) -> CoreResult<Option<String>> {
        let map = self.data.lock().unwrap_or_else(|e| e.into_inner());
        Ok(map
            .get(username)
            .and_then(|b| String::from_utf8(b.clone()).ok()))
    }
    fn set_password(&self, username: &str, secret: &str) -> CoreResult<()> {
        let mut map = self.data.lock().unwrap_or_else(|e| e.into_inner());
        map.insert(username.to_string(), secret.as_bytes().to_vec());
        Ok(())
    }
    fn delete_password(&self, username: &str) -> CoreResult<bool> {
        let mut map = self.data.lock().unwrap_or_else(|e| e.into_inner());
        Ok(map.remove(username).is_some())
    }
}

fn tmp_dir(tag: &str) -> PathBuf {
    let p = std::env::temp_dir().join(format!(
        "tpm-h1-win-{tag}-{}",
        uuid::Uuid::new_v4().simple()
    ));
    let _ = fs::create_dir_all(&p);
    p
}

fn mk_apply_confirm(
    target_path: PathBuf,
    provider: &str,
    base_url: &str,
    auth_style: &str,
) -> HookupConfirmState {
    HookupConfirmState::Apply(Box::new(HookupApplyConfirmState {
        cli_target: "claude",
        cli_label: "Claude Code",
        resolved_path: target_path,
        will_create: true,
        expected_digest: String::new(),
        expected_auth_digest: None,
        expected_models_digest: None,
        protocol_label: "Anthropic",
        canonical_base_url: base_url.to_string(),
        billing_attribution: "套餐抵扣",
        old_model: None,
        new_model: "ark-code-latest".to_string(),
        masked_key: "sk-•••".to_string(),
        key_source_note: "手动填写",
        backup_policy: "备份",
        is_personal_data_auth: true,
        out_of_allowlist: false,
        base_url_verified: true,
        hard_blocked_reason: None,
        interactive_checked: true,
        out_of_allowlist_checked: false,
        unofficial_domain_checked: false,
        in_progress: false,
        eff_provider: provider.to_string(),
        eff_api_mode: "anthropic_messages".to_string(),
        eff_auth_style: auth_style.to_string(),
        eff_env_key: if auth_style == "env_key" {
            "TPM_TEST_KEY".to_string()
        } else {
            String::new()
        },
        eff_reasoning_effort: String::new(),
        eff_subagent_model: String::new(),
        eff_auto_mode_model: String::new(),
        eff_openclaw_agent_id: DEFAULT_OPENCLAW_AGENT_ID.to_string(),
        save_inference_key: false,
    }))
}

#[test]
fn h1_2a_placeholders_and_banner_colors() {
    let mut st = SettingsState {
        hookup_source_kind: "plan".to_string(),
        hookup_provider: "bailian".to_string(),
        hookup_plan_scope_override: "coding_plan".to_string(),
        ..SettingsState::default()
    };
    assert_eq!(hookup_key_placeholder(&st), "sk-sp-...");
    assert!(hookup_key_pool_hint(&st).contains("sk-sp"));

    st.hookup_provider = "xiaomi_mimo".to_string();
    st.hookup_plan_scope_override = "token_plan".to_string();
    assert_eq!(hookup_key_placeholder(&st), "tp- / ttp- / tpp-...");
    assert_ne!(hookup_key_placeholder(&st), "sk-...");

    st.hookup_provider = "volcengine".to_string();
    st.hookup_plan_scope_override = "agent_plan".to_string();
    assert!(hookup_key_placeholder(&st).contains("UUID"));
    assert_ne!(hookup_key_placeholder(&st), "sk-...");

    assert_eq!(
        account_key_placeholder("xiaomi_mimo", false),
        "tp- / ttp- / tpp-..."
    );
    assert_ne!(metered_key_placeholder("DeepSeek"), "sk-...");

    assert_eq!(key_pool_hint_colors(false, false).fg, "#1E3A8A");
    assert_eq!(key_pool_hint_colors(true, false).bg, "#1A2438");
    assert_eq!(key_pool_hint_colors(false, true).border, Some("#083EA0"));
    assert_eq!(key_pool_hint_colors(true, true).border, Some("#B8E0FF"));
    assert_eq!(probe_auth_block_colors(false, false).fg, "#B91C1C");
    assert_eq!(probe_auth_block_colors(true, false).bg, "#2D1719");
    assert_eq!(probe_auth_block_colors(false, true).border, Some("#7F1D1D"));
    assert_eq!(probe_auth_block_colors(true, true).border, Some("#FECACA"));
}

#[test]
fn h1_2b_probe_auth_blocks_401_403_and_d39_while_200_and_env_key_proceed() -> Result<(), String> {
    for code in [401u16, 403u16] {
        let dir = tmp_dir(&format!("block-{code}"));
        let target = dir.join("claude_settings.json");
        let mut st = SettingsState {
            hookup_source_kind: "plan".to_string(),
            hookup_provider: "volcengine".to_string(),
            hookup_plan_scope_override: "coding_plan".to_string(),
            hookup_api_key: "secret-bad-key-999".to_string(),
            hookup_confirm: Some(mk_apply_confirm(
                target.clone(),
                "volcengine",
                "https://ark.cn-beijing.volces.com/api/coding",
                "api_key",
            )),
            ..SettingsState::default()
        };
        let transport = MockTransport::from_responses(vec![Ok(HttpResponse {
            status: code,
            headers: Vec::new(),
            body: b"unauthorized".to_vec(),
        })]);
        let vault = MemVault::default();
        let ok = execute_hookup_confirm_with_probe_transport(
            &mut st,
            &dir,
            Some(&dir),
            &vault,
            &transport,
            |_, _| Ok(None),
            |_, _, _| Ok(()),
        );
        assert!(!ok, "HTTP {code} must block write");
        assert!(!target.exists(), "HTTP {code} must write 0 B on disk");
        let res = st
            .hookup_probe_auth_result
            .as_ref()
            .ok_or("probe result stored")?;
        assert_eq!(res.status, HookupProbeAuthStatus::AuthFailed);
        assert!(!res.message_zh.contains("secret-bad-key-999"));
        let _ = fs::remove_dir_all(&dir);
    }

    // D-39 /api/v3 block -> 0 B written
    {
        let dir = tmp_dir("d39");
        let target = dir.join("claude_settings.json");
        let mut st = SettingsState {
            hookup_source_kind: "plan".to_string(),
            hookup_provider: "volcengine".to_string(),
            hookup_plan_scope_override: "coding_plan".to_string(),
            hookup_api_key: "ark-valid-looking-key".to_string(),
            hookup_confirm: Some(mk_apply_confirm(
                target.clone(),
                "volcengine",
                "https://ark.cn-beijing.volces.com/api/v3",
                "api_key",
            )),
            ..SettingsState::default()
        };
        let transport = MockTransport::new();
        let vault = MemVault::default();
        assert!(!execute_hookup_confirm_with_probe_transport(
            &mut st,
            &dir,
            Some(&dir),
            &vault,
            &transport,
            |_, _| Ok(None),
            |_, _, _| Ok(()),
        ));
        assert!(!target.exists());
        assert!(transport.recorded_requests().is_empty());
        assert_eq!(
            st.hookup_probe_auth_result.as_ref().map(|r| r.status),
            Some(HookupProbeAuthStatus::BlockedUrl)
        );
        let _ = fs::remove_dir_all(&dir);
    }

    // HTTP 200 proceeds & writes config
    {
        let dir = tmp_dir("ok-200");
        let target = dir.join("claude_settings.json");
        let mut st = SettingsState {
            hookup_source_kind: "plan".to_string(),
            hookup_provider: "volcengine".to_string(),
            hookup_plan_scope_override: "coding_plan".to_string(),
            hookup_api_key: "ark-good-key-123".to_string(),
            hookup_confirm: Some(mk_apply_confirm(
                target.clone(),
                "volcengine",
                "https://ark.cn-beijing.volces.com/api/coding",
                "api_key",
            )),
            ..SettingsState::default()
        };
        let transport = MockTransport::from_responses(vec![Ok(HttpResponse {
            status: 200,
            headers: Vec::new(),
            body: br#"{"data":[{"id":"ark-code-latest"}]}"#.to_vec(),
        })]);
        let vault = MemVault::default();
        let ok = execute_hookup_confirm_with_probe_transport(
            &mut st,
            &dir,
            Some(&dir),
            &vault,
            &transport,
            |_, _| Ok(None),
            |_, _, _| Ok(()),
        );
        assert!(ok, "HTTP 200 must proceed: {:?}", st.hookup_feedback);
        assert!(target.exists());
        let _ = fs::remove_dir_all(&dir);
    }

    // env_key mode skips network traffic and proceeds
    {
        let dir = tmp_dir("env-key");
        let target = dir.join("config.toml");
        let mut confirm = mk_apply_confirm(
            target.clone(),
            "volcengine",
            "https://ark.cn-beijing.volces.com/api/coding/v3",
            "env_key",
        );
        if let HookupConfirmState::Apply(ref mut c) = confirm {
            c.cli_target = "codex";
            c.cli_label = "Codex";
            c.protocol_label = "OpenAI";
            c.eff_api_mode = "responses".to_string();
        }
        let mut st = SettingsState {
            hookup_source_kind: "plan".to_string(),
            hookup_provider: "volcengine".to_string(),
            hookup_plan_scope_override: "coding_plan".to_string(),
            hookup_confirm: Some(confirm),
            ..SettingsState::default()
        };
        let transport = MockTransport::new();
        let vault = MemVault::default();
        let ok = execute_hookup_confirm_with_probe_transport(
            &mut st,
            &dir,
            Some(&dir),
            &vault,
            &transport,
            |_, _| Ok(None),
            |_, _, _| Ok(()),
        );
        assert!(ok, "env_key must proceed: {:?}", st.hookup_feedback);
        assert!(transport.recorded_requests().is_empty());
        assert!(target.exists());
        let _ = fs::remove_dir_all(&dir);
    }
    Ok(())
}

#[test]
fn h1_2c_scoped_prefs_atomic_reset_and_openclaw_main_default() -> Result<(), String> {
    let mut st = SettingsState::default();
    assert_eq!(st.hookup_openclaw_agent_id, DEFAULT_OPENCLAW_AGENT_ID);
    assert_eq!(resolve_openclaw_agent_id(&st), "main");

    // Provider switch clears is_team and avoids anthropic_messages + /api/plan poisoning
    st.hookup_source_kind = "plan".to_string();
    st.hookup_provider = "volcengine".to_string();
    st.hookup_plan_scope_override = "agent_plan".to_string();
    st.hookup_plan_is_team = true;
    st.hookup_cli = "hermes".to_string();
    st.hookup_api_mode = "anthropic_messages".to_string();
    st.hookup_base_url = "https://ark.cn-beijing.volces.com/api/plan".to_string();
    apply_provider_switch_reset(&mut st, "bailian");
    assert!(!st.hookup_plan_is_team);
    assert!(!st.hookup_base_url.contains("/api/plan"));

    apply_cli_or_mode_reset(&mut st, "codex", None);
    assert!(
        st.hookup_api_mode != "anthropic_messages" || !st.hookup_base_url.contains("/api/plan")
    );

    // Batch target prefs stay isolated per CLI
    let dir = tmp_dir("prefs-iso");
    let p_hermes = GenericHookupPrefs {
        model: "ark-code-latest".to_string(),
        base_url: "https://ark.cn-beijing.volces.com/api/coding/v3".to_string(),
        api_mode: "chat_completions".to_string(),
        ..GenericHookupPrefs::default()
    };
    assert!(persist_batch_target_pref(
        &mut st,
        &dir,
        "hermes",
        "volcengine",
        PlanScopeKind::VolcCodingPersonal,
        "cn-beijing",
        &p_hermes,
    )
    .is_ok());
    let file: HookupPrefsFile =
        serde_json::from_value(serde_json::Value::Object(st.hookup_prefs_generic.clone()))
            .map_err(|e| format!("parse prefs: {e}"))?;
    assert!(file.scoped_targets.contains_key("hermes"));
    assert!(!file.scoped_targets.contains_key("opencode"));
    st.hookup_provider = "volcengine".to_string();
    st.hookup_plan_scope_override = "coding_plan".to_string();
    assert!(apply_prefs_fallback(&mut st, "hermes", "volcengine"));
    assert_eq!(
        st.hookup_base_url,
        "https://ark.cn-beijing.volces.com/api/coding/v3"
    );
    let _ = fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn h1_2e_focus_zone_content_layered_esc_and_surface_keys() -> Result<(), String> {
    let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let mut mw = MainWindowSurface::new(40, 40, None, true)?;
    mw.active_tab = MainTab::Overview;
    mw.hits = vec![
        HitRegion {
            x: 0.0,
            y: 0.0,
            w: 180.0,
            h: 32.0,
            action: HitAction::SwitchTab(MainTab::Overview),
            tooltip: None,
        },
        HitRegion {
            x: 220.0,
            y: 60.0,
            w: 100.0,
            h: 28.0,
            action: HitAction::RefreshNow,
            tooltip: None,
        },
        HitRegion {
            x: 340.0,
            y: 60.0,
            w: 100.0,
            h: 28.0,
            action: HitAction::ToggleOverviewSort,
            tooltip: None,
        },
    ];
    assert_eq!(content_focusable_hit_indices(&mw.hits), vec![1, 2]);
    mw.focus_zone = FocusZone::Sidebar;
    mw.sidebar.focus_slot = 8;
    assert!(handle_key_down(&mut mw, VK_TAB));
    assert_eq!(mw.focus_zone, FocusZone::Content(0));
    // Up/Down must NOT hijack Content focus back to Sidebar when no EDIT is focused.
    assert!(!handle_key_down(&mut mw, VK_UP));
    assert!(!handle_key_down(&mut mw, VK_DOWN));
    assert_eq!(mw.focus_zone, FocusZone::Content(0));
    assert!(handle_key_down(&mut mw, VK_TAB));
    assert_eq!(mw.focus_zone, FocusZone::Content(1));
    assert!(handle_key_down(&mut mw, VK_RETURN));
    assert_eq!(
        mw.take_pending_key_action(),
        Some(HitAction::ToggleOverviewSort)
    );
    assert!(handle_key_down(&mut mw, VK_SPACE));
    assert_eq!(
        mw.take_pending_key_action(),
        Some(HitAction::ToggleOverviewSort)
    );

    // Layered Esc: Vault confirm bar -> Hookup confirm -> Hookup drawer -> dropdown -> hide
    mw.settings.vault_status.pending_clear_slot = Some(ClearSecretTarget::PlanAccount {
        provider: "volcengine".to_string(),
        account_id: "acc1".to_string(),
    });
    mw.settings.hookup_confirm = Some(mk_apply_confirm(
        PathBuf::from("C:\\demo\\settings.json"),
        "volcengine",
        "https://ark.cn-beijing.volces.com/api/coding",
        "api_key",
    ));
    mw.settings.hookup_batch.expanded_drawer_cli = Some("hermes".to_string());
    mw.settings.hookup_model_dropdown_open = true;
    assert!(handle_key_down(&mut mw, VK_ESCAPE));
    assert!(mw.settings.vault_status.pending_clear_slot.is_none());
    assert!(mw.settings.hookup_confirm.is_some());
    assert!(handle_key_down(&mut mw, VK_ESCAPE));
    assert!(mw.settings.hookup_confirm.is_none());
    assert!(mw.settings.hookup_batch.expanded_drawer_cli.is_some());
    assert!(handle_key_down(&mut mw, VK_ESCAPE));
    assert!(mw.settings.hookup_batch.expanded_drawer_cli.is_none());
    assert!(mw.settings.hookup_model_dropdown_open);
    assert!(handle_key_down(&mut mw, VK_ESCAPE));
    assert!(!mw.settings.hookup_model_dropdown_open);
    assert!(!handle_key_down(&mut mw, VK_ESCAPE));

    assert_eq!(handle_card_key(0x1B, false), CardKeyAction::Hide);
    assert_eq!(handle_card_key(0x0D, false), CardKeyAction::OpenMainWindow);
    assert_eq!(handle_card_key(0x4D, true), CardKeyAction::OpenMainWindow);
    assert_eq!(
        handle_island_key(0x1B, true, false),
        IslandKeyAction::Collapse
    );
    assert_eq!(handle_island_key(0x1B, false, false), IslandKeyAction::Hide);
    assert_eq!(
        handle_island_key(0x20, true, false),
        IslandKeyAction::OpenMainWindow
    );
    Ok(())
}

#[test]
fn h1_2f_csv_dedup_custom_agent_ids_and_cache_caps() -> Result<(), String> {
    let row = TokenModelRow {
        model_key: "m1".to_string(),
        display_name: "Demo".to_string(),
        brand_id: "claude".to_string(),
        source_id: "claude_code".to_string(),
        source_label: "Claude".to_string(),
        requests: 2,
        dims: TokenDims {
            input: 100,
            cache_write: 20,
            pure_output: 30,
            reasoning: 10,
            cache_read: 40,
        },
        recent_epoch: 0,
        active_live: false,
    };
    let csv = export_tokens_csv(&[&row]);
    let header = csv.lines().next().unwrap_or("");
    assert!(
        !header.contains(",推理,"),
        "duplicate 推理 column must be removed: {header}"
    );
    assert!(header.contains("输出（含推理）"));
    let data = csv.lines().nth(1).unwrap_or("");
    let cols: Vec<&str> = data.split(',').collect();
    assert_eq!(cols.len(), 7);
    let (d_in, d_out, d_cr, total): (u64, u64, u64, u64) = (
        cols[3].parse().map_err(|e| format!("in: {e}"))?,
        cols[4].parse().map_err(|e| format!("out: {e}"))?,
        cols[5].parse().map_err(|e| format!("cr: {e}"))?,
        cols[6].parse().map_err(|e| format!("tot: {e}"))?,
    );
    assert_eq!(d_in + d_out + d_cr, total);

    // Custom agent ID preservation via reconcile_custom_agents_csv
    let mut af = AgentsFile::default();
    let mut extra = BTreeMap::new();
    extra.insert("owner".to_string(), serde_json::json!("team"));
    af.agents.custom_agents = vec![CustomAgentSpec {
        agent_id: "custom:my-bot".to_string(),
        label: "My Bot".to_string(),
        pattern: "mybot".to_string(),
        extra,
    }];
    let reconciled =
        tpm_core::agent::reconcile_custom_agents_csv(&af.agents.custom_agents, "newpat, mybot");
    let kept = reconciled
        .iter()
        .find(|c| c.pattern == "mybot")
        .ok_or("kept")?;
    assert_eq!(kept.agent_id, "custom:my-bot");
    assert_eq!(kept.label, "My Bot");
    assert!(kept.extra.contains_key("owner"));

    // Cache bounds fallback must not panic for huge radii/sizes/coords
    if let Some(mut pm) = tiny_skia::Pixmap::new(32, 32) {
        crate::main_window::bento_heatmap_fast::fill_cached_rrect_exact(
            &mut pm.as_mut(),
            70_000.0,
            10.0,
            200.0,
            200.0,
            16.0,
            tiny_skia::Color::from_rgba8(10, 20, 30, 255),
            crate::main_window::bento_heatmap_fast::TinySolid::from_color(
                tiny_skia::Color::from_rgba8(10, 20, 30, 255),
            ),
        );
        let _ = crate::render::canvas_card_fast::try_fill_card_fast(
            &mut pm.as_mut(),
            0.0,
            0.0,
            32.0,
            32.0,
            140.0,
            tiny_skia::Color::from_rgba8(10, 20, 30, 255),
        );
    }
    Ok(())
}
