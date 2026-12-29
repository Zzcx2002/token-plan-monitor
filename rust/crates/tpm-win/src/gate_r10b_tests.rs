#![forbid(unsafe_code)]

//! Wave R10B-2 acceptance tests covering `AC-R10-10..17`, `D-48`, `D-49`, and `D-51`.
//! Strictly isolated: in-memory `MockBackend`, temp dirs, and `HookupEnv::empty()`.

use std::cell::RefCell;
use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};

use tiny_skia::Pixmap;
use tpm_core::error::{CoreError, CoreResult};
use tpm_core::hookup::batch::BATCH_CLI_ORDER;
use tpm_core::hookup::targets::HOOKUP_TARGETS;
use tpm_core::hookup::zcode_probe::{ZCodeProbeResult, ZCODE_RUNNING_BLOCK_MSG};
use tpm_core::presentation::{DARK_PALETTE, LIGHT_PALETTE};
use tpm_core::schema::config::PlanAccountConfig;
use tpm_core::vault::{CredentialVault, Credentials, SecretBackend};

use crate::main_window::controls::{HitAction, HitRegion, TextBufItem};
use crate::main_window::settings::apply::delete_plan_account_with_vault;
use crate::main_window::settings::apply_hookup::{
    execute_hookup_batch_undo_with_zcode_probe, execute_hookup_confirm_with_vault,
    prepare_hookup_batch_confirm_with,
};
use crate::main_window::settings::dispatch::dispatch_settings_hit;
use crate::main_window::settings::hookup_batch_state::{BatchCliProbe, CliDrawerOverride};
use crate::main_window::settings::hookup_drafts::HookupDraft;
use crate::main_window::settings::hookup_paths::HookupEnv;
use crate::main_window::settings::hookup_prefs_io::{
    hydrate_hookup_prefs, persist_batch_selection,
};
use crate::main_window::settings::page_hookup::render_hookup_page;
use crate::main_window::settings::page_hookup_confirm::HookupConfirmState;
use crate::main_window::settings::vault_status::ClearSecretTarget;
use crate::main_window::settings::{SettingsState, EDIT_HOOK_ENV_KEY, EDIT_HOOK_KEY};
use crate::render::brand_icons::{BrandIconPool, DARK_PAIR_IDS};
use crate::win32_sys::edit_host::EditFieldSpec;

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

fn plan_acc(id: &str, prov: &str, label: &str, scope: &str) -> PlanAccountConfig {
    PlanAccountConfig {
        account_id: id.to_string(),
        provider: prov.to_string(),
        region: String::new(),
        label: label.to_string(),
        enabled: true,
        plan_scope: scope.to_string(),
        extra: BTreeMap::new(),
    }
}

fn temp_dir(tag: &str) -> PathBuf {
    let p = std::env::temp_dir().join(format!(
        "tpm-r10b-test-{}-{}-{}",
        tag,
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0)
    ));
    let _ = std::fs::create_dir_all(&p);
    p
}

fn render_hookup(
    st: &SettingsState,
    w: f32,
    is_dark: bool,
) -> (Vec<TextBufItem>, Vec<HitRegion>, Vec<EditFieldSpec>) {
    let mut pm = Pixmap::new((w as u32 + 120).max(400), 1600)
        .or_else(|| Pixmap::new(1, 1))
        .unwrap_or_else(|| unreachable!("static pixmap"));
    let (mut texts, mut hits, mut edits) = (Vec::new(), Vec::new(), Vec::new());
    let palette = if is_dark {
        &DARK_PALETTE
    } else {
        &LIGHT_PALETTE
    };
    let mut pm_mut = pm.as_mut();
    let _ = render_hookup_page(
        &mut pm_mut,
        &mut texts,
        &mut hits,
        &mut edits,
        st,
        None,
        is_dark,
        16.0,
        16.0,
        w,
        0.0,
        2400.0,
        1.0,
        palette,
    );
    (texts, hits, edits)
}

fn sample_probes() -> Vec<BatchCliProbe> {
    BATCH_CLI_ORDER
        .iter()
        .map(|&id| BatchCliProbe {
            cli_id: id,
            cli_label: HOOKUP_TARGETS
                .iter()
                .find(|t| t.id == id)
                .map_or(id, |t| t.display_name),
            installed: !matches!(id, "openclaw" | "qwen_code"),
            resolved_path: PathBuf::from(format!(r"C:\mock-home\{id}\config.json")),
            status_badge: if matches!(id, "openclaw" | "qwen_code") {
                "未安装".to_string()
            } else {
                "原生默认".to_string()
            },
        })
        .collect()
}

fn base_plan_hookup_state(home: &Path) -> SettingsState {
    let mut st = SettingsState {
        hookup_source_kind: "plan".to_string(),
        hookup_provider: "bailian".to_string(),
        hookup_plan_scope_override: "coding_plan".to_string(),
        hookup_plan_account_id: Some("bl-1".to_string()),
        hookup_model: "qwen3-coder-plus".to_string(),
        hookup_base_url: "https://coding.dashscope.aliyuncs.com/apps/anthropic".to_string(),
        hookup_api_key: "sk-sp-test-key-1234567890".to_string(),
        plan_accounts: vec![plan_acc("bl-1", "bailian", "百炼测试", "coding_plan")],
        ..SettingsState::default()
    };
    let env = HookupEnv::empty();
    for (p, body) in [
        (
            env.claude_settings_path(home),
            r#"{"env":{"ANTHROPIC_MODEL":"old-model"}}"#,
        ),
        (env.codex_config_path(home), "model = \"old-codex\"\n"),
    ] {
        if let Some(parent) = p.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        let _ = std::fs::write(&p, body);
    }
    st.hookup_batch.cli_probes = Some(sample_probes());
    st
}

#[test]
fn nine_cli_order_env_isolation_and_prefs_persistence() {
    assert_eq!(BATCH_CLI_ORDER.len(), 9);
    assert_eq!(
        &BATCH_CLI_ORDER[..5],
        &["claude", "codex", "hermes", "openclaw", "opencode"]
    );
    assert_eq!(
        &BATCH_CLI_ORDER[5..],
        &["kimi_code", "zcode", "minimax_code", "qwen_code"]
    );

    let tmp = temp_dir("env");
    assert_eq!(HookupEnv::for_home(Some(&tmp)), HookupEnv::empty());

    let mut st = SettingsState::default();
    hydrate_hookup_prefs(&mut st, &tmp);
    assert!(!st.hookup_batch.selection_initialized);

    st.hookup_batch.selection_initialized = true;
    st.hookup_batch.selected_clis.insert("claude".to_string());
    st.hookup_batch.selected_clis.insert("zcode".to_string());
    assert!(persist_batch_selection(&mut st, &tmp).is_ok());

    let mut st2 = SettingsState::default();
    hydrate_hookup_prefs(&mut st2, &tmp);
    assert!(st2.hookup_batch.selection_initialized);
    assert_eq!(st2.hookup_batch.selected_ordered(), vec!["claude", "zcode"]);

    st2.hookup_batch.selected_clis.clear();
    assert!(persist_batch_selection(&mut st2, &tmp).is_ok());
    let mut st3 = SettingsState::default();
    hydrate_hookup_prefs(&mut st3, &tmp);
    assert!(st3.hookup_batch.selection_initialized);
    assert!(st3.hookup_batch.selected_clis.is_empty());

    let _ = std::fs::remove_dir_all(&tmp);
}

#[test]
fn responsive_grid_dynamic_counts_cta_and_env_key_hiding() {
    let tmp = temp_dir("ui");
    let mut st = base_plan_hookup_state(&tmp);
    st.hookup_batch.selection_initialized = true;

    let (texts0, _, _) = render_hookup(&st, 704.0, true);
    assert!(texts0.iter().any(|t| t.text.contains("已选 0 / 9 项")));
    assert!(!texts0.iter().any(|t| t.text.contains("/ 5")));
    assert!(texts0.iter().any(|t| t.text.contains("预览并一键接入 (0)")));

    st.hookup_batch.selected_clis.insert("claude".to_string());
    let (texts1, _, _) = render_hookup(&st, 704.0, true);
    assert!(texts1.iter().any(|t| t.text.contains("已选 1 / 9 项")));
    assert!(texts1
        .iter()
        .any(|t| t.text.contains("预览并接入 Claude Code")));

    st.hookup_batch.selected_clis.insert("codex".to_string());
    let (t2, hw, _) = render_hookup(&st, 704.0, true);
    assert!(t2.iter().any(|t| t.text.contains("预览并一键接入 (2)")));
    let xs = |hs: &[HitRegion]| -> BTreeSet<i32> {
        hs.iter()
            .filter(|h| matches!(h.action, HitAction::SettingsToggleBatchCli(_)))
            .map(|h| h.x.round() as i32)
            .collect()
    };
    assert_eq!(xs(&hw).len(), 2, "expected 2 columns at 704dp");
    let (_, hr, _) = render_hookup(&st, 552.0, true);
    assert_eq!(xs(&hr).len(), 1, "expected 1 column at 552dp Rail");
    for h in hr
        .iter()
        .filter(|h| matches!(h.action, HitAction::SettingsToggleBatchCli(_)))
    {
        assert!(h.x + h.w <= 16.0 + 552.0 + 1.0, "Rail card overflow");
    }

    for hidden_cli in ["zcode", "minimax_code"] {
        st.hookup_batch.expanded_drawer_cli = Some(hidden_cli.to_string());
        let (_, hits, edits) = render_hookup(&st, 704.0, false);
        assert!(!edits.iter().any(|e| e.id == EDIT_HOOK_ENV_KEY));
        assert!(!hits.iter().any(|h| matches!(
            &h.action,
            HitAction::SettingsSelectHookupAuthStyle(s) if s == "env_key"
        )));
    }
    for env_cli in ["kimi_code", "qwen_code"] {
        st.hookup_batch.expanded_drawer_cli = Some(env_cli.to_string());
        let (_, hits, _) = render_hookup(&st, 704.0, false);
        assert!(hits.iter().any(|h| matches!(
            &h.action,
            HitAction::SettingsSelectHookupAuthStyle(s) if s == "env_key"
        )));
    }

    let _ = std::fs::remove_dir_all(&tmp);
}

#[test]
fn stale_draft_immunity_and_explicit_drawer_override() {
    let backend = MockBackend::default();
    let tmp = temp_dir("stale");
    let (data, home) = (tmp.join("data"), tmp.join("home"));
    let _ = std::fs::create_dir_all(&data);
    let _ = std::fs::create_dir_all(&home);

    let mut st = base_plan_hookup_state(&home);
    st.hookup_batch.selection_initialized = true;
    st.hookup_batch.selected_clis.insert("claude".to_string());
    st.hookup_batch.selected_clis.insert("codex".to_string());
    st.hookup_drafts.push(HookupDraft {
        cli: "claude".to_string(),
        provider: "bailian".to_string(),
        model: "stale-old-model-never-use".to_string(),
        base_url: "https://stale.example/v1".to_string(),
        ..Default::default()
    });
    let untouched_hermes = HookupEnv::empty().hermes_config_path(&home);
    if let Some(p) = untouched_hermes.parent() {
        let _ = std::fs::create_dir_all(p);
    }
    let _ = std::fs::write(&untouched_hermes, "model: keep-me-exact\n");

    let Some(HookupConfirmState::Batch(b)) =
        prepare_hookup_batch_confirm_with(&mut st, Some(&home), |_, _| Ok(None))
    else {
        panic!("expected batch confirm");
    };
    let row_model =
        |rows: &[crate::main_window::settings::page_hookup_confirm::HookupBatchConfirmRow],
         target: &str|
         -> Option<String> {
            rows.iter()
                .find(|r| r.cli_target == target)
                .map(|r| r.new_model.clone())
        };
    assert_eq!(
        row_model(&b.rows, "claude").as_deref(),
        Some("qwen3-coder-plus")
    );
    st.hookup_batch.cli_overrides.insert(
        "claude".into(),
        CliDrawerOverride {
            model_override: Some("glm-4.7-override".into()),
            ..CliDrawerOverride::default()
        },
    );
    let Some(HookupConfirmState::Batch(mut b2)) =
        prepare_hookup_batch_confirm_with(&mut st, Some(&home), |_, _| Ok(None))
    else {
        panic!("expected override batch confirm");
    };
    assert_eq!(
        row_model(&b2.rows, "claude").as_deref(),
        Some("glm-4.7-override")
    );
    assert_eq!(
        row_model(&b2.rows, "codex").as_deref(),
        Some("qwen3-coder-plus")
    );
    b2.interactive_checked = true;
    b2.out_of_allowlist_checked = true;
    b2.unofficial_domain_checked = true;
    st.hookup_confirm = Some(HookupConfirmState::Batch(b2));
    assert!(execute_hookup_confirm_with_vault(
        &mut st,
        &data,
        Some(&home),
        &backend
    ));
    assert_eq!(
        std::fs::read_to_string(&untouched_hermes).unwrap_or_default(),
        "model: keep-me-exact\n"
    );

    let _ = std::fs::remove_dir_all(&tmp);
}

#[test]
fn d49_zcode_running_blocks_apply_and_undo_with_verbatim_message() {
    let backend = MockBackend::default();
    let tmp = temp_dir("zcode");
    let (data, home) = (tmp.join("data"), tmp.join("home"));
    let _ = std::fs::create_dir_all(&data);
    let _ = std::fs::create_dir_all(&home);

    let zh = CoreError::Validation(ZCODE_RUNNING_BLOCK_MSG.to_string()).to_user_zh();
    assert_eq!(zh, ZCODE_RUNNING_BLOCK_MSG);
    assert!(crate::gate9_display_text_tests::find_underscore_leak(&zh).is_none());
    assert!(crate::gate9_display_text_tests::find_underscore_leak("bad foo_bar leak").is_some());

    let mut st = base_plan_hookup_state(&home);
    st.hookup_provider = "xiaomi_mimo".to_string();
    st.hookup_plan_scope_override = "token_plan".to_string();
    st.hookup_base_url = "https://token-plan-cn.xiaomimimo.com/anthropic".to_string();
    st.hookup_model = "mimo-v2-flash".to_string();
    st.hookup_api_key = "tp-mock-zcode-key-123456".to_string();
    st.hookup_batch.selection_initialized = true;
    st.hookup_batch.selected_clis.insert("zcode".to_string());
    let zcode_path = HookupEnv::empty().zcode_config_path(&home);
    if let Some(p) = zcode_path.parent() {
        let _ = std::fs::create_dir_all(p);
    }
    let orig = r#"{"schemaVersion":1,"config":{}}"#;
    let _ = std::fs::write(&zcode_path, orig);

    st.hookup_batch.zcode_running = true;
    assert!(prepare_hookup_batch_confirm_with(&mut st, Some(&home), |_, _| Ok(None)).is_none());
    assert_eq!(
        st.hookup_feedback.as_ref().map(|(m, _)| m.as_str()),
        Some(ZCODE_RUNNING_BLOCK_MSG)
    );
    assert_eq!(
        std::fs::read_to_string(&zcode_path).unwrap_or_default(),
        orig
    );

    st.hookup_batch.zcode_running = false;
    let Some(HookupConfirmState::Batch(mut b)) =
        prepare_hookup_batch_confirm_with(&mut st, Some(&home), |_, _| Ok(None))
    else {
        panic!("expected zcode confirm when stopped");
    };
    b.interactive_checked = true;
    b.out_of_allowlist_checked = true;
    b.unofficial_domain_checked = true;
    st.hookup_confirm = Some(HookupConfirmState::Batch(b));
    assert!(execute_hookup_confirm_with_vault(
        &mut st,
        &data,
        Some(&home),
        &backend
    ));
    let after_apply = std::fs::read_to_string(&zcode_path).unwrap_or_default();
    assert_ne!(after_apply, orig);
    assert!(st.hookup_batch.journal.is_some());

    let zcode_res = |running: bool| {
        Ok(ZCodeProbeResult {
            running,
            matched_pids: if running { vec![1234] } else { vec![] },
            matched_labels: if running {
                vec!["zcode.exe".into()]
            } else {
                vec![]
            },
            lock_dir_present: false,
        })
    };
    assert!(!execute_hookup_batch_undo_with_zcode_probe(
        &mut st,
        &data,
        Some(&home),
        |_| zcode_res(true)
    ));
    assert_eq!(
        st.hookup_feedback.as_ref().map(|(m, _)| m.as_str()),
        Some(ZCODE_RUNNING_BLOCK_MSG)
    );
    assert_eq!(
        std::fs::read_to_string(&zcode_path).unwrap_or_default(),
        after_apply
    );
    assert!(st.hookup_batch.journal.is_some());
    assert!(execute_hookup_batch_undo_with_zcode_probe(
        &mut st,
        &data,
        Some(&home),
        |_| zcode_res(false)
    ));
    assert_eq!(
        std::fs::read_to_string(&zcode_path).unwrap_or_default(),
        orig
    );
    let _ = std::fs::remove_dir_all(&tmp);
}

#[test]
fn overview_batch_menu_preselect_preserves_hookup_cli() {
    let acc = plan_acc("b1", "bailian", "百炼", "coding_plan");
    let mut st = SettingsState {
        plan_accounts: vec![acc.clone()],
        hookup_cli: "claude".to_string(),
        ..SettingsState::default()
    };
    st.apply_plan_account_to_hookup(&acc, Some("batch"), None);
    assert_eq!(st.hookup_cli, "claude");
    assert_eq!(st.hookup_provider, "bailian");
}

#[cfg(feature = "ui-snapshot")]
#[test]
fn overview_hookup_menu_renders_batch_entry_and_all_nine_targets() {
    use crate::main_window::tab_overview::{render_overview_tab, OverviewTabState};
    let vs = crate::state::fixture_m3_view_state(true);
    let ov = OverviewTabState {
        hookup_menu_for: Some(0),
        ..OverviewTabState::default()
    };
    let mut pm = Pixmap::new(920, 640).unwrap_or_else(|| unreachable!("pixmap"));
    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    let mut pm_mut = pm.as_mut();
    let _ = render_overview_tab(
        &mut pm_mut,
        &mut texts,
        &mut hits,
        &vs,
        &ov,
        BrandIconPool::global(),
        16.0,
        16.0,
        700.0,
        640.0,
        0.0,
        1.0,
        &DARK_PALETTE,
    );
    assert!(texts.iter().any(|t| t.text == "批量接入多个 Agent…"));
    assert!(hits
        .iter()
        .any(|h| matches!(&h.action, HitAction::HookupMenuTarget(0, s) if s == "batch")));
    let visible_targets = HOOKUP_TARGETS
        .iter()
        .filter(|spec| {
            hits.iter()
                .any(|h| matches!(&h.action, HitAction::HookupMenuTarget(0, s) if s == spec.id))
        })
        .count();
    assert_eq!(visible_targets, 6, "batch + 6 targets at max_h=224dp");
    let (rect, _, vis, max_s, _) = crate::main_window::body_clip::layout_select_popup(
        100.0,
        100.0,
        126.0,
        176.0,
        1 + HOOKUP_TARGETS.len(),
        0.0,
        640.0,
        920.0,
        0.0,
        56.0,
    );
    assert_eq!(
        rect[3],
        crate::main_window::body_clip::SELECT_POPUP_MAX_H_DP
    );
    assert!(vis == 7 && max_s > 0.0 && HOOKUP_TARGETS.len() == 9);
}

#[test]
fn d51_vault_masking_auto_relock_clear_cascade_and_zcode_icons() -> CoreResult<()> {
    let hit = |st: &mut SettingsState, act: HitAction| {
        let _ = dispatch_settings_hit(st, &act, None, std::ptr::null_mut());
    };
    let backend = MockBackend::default();
    let cv = CredentialVault::new(&backend);
    let tmp = temp_dir("d51");
    let mut st = SettingsState::default();
    assert!(st.hookup_save_inference_key);

    st.hookup_api_key.clear();
    hit(&mut st, HitAction::SettingsToggleReveal(EDIT_HOOK_KEY));
    assert!(!st.revealed_fields.contains(&EDIT_HOOK_KEY));
    st.hookup_api_key = "tp-entered-secret".to_string();
    hit(&mut st, HitAction::SettingsToggleReveal(EDIT_HOOK_KEY));
    assert!(st.revealed_fields.contains(&EDIT_HOOK_KEY));

    st.vault_status.arm_clear(ClearSecretTarget::PlanAccount {
        provider: "bailian".to_string(),
        account_id: "b1".to_string(),
    });
    st.on_window_hide();
    assert!(st.revealed_fields.is_empty());
    assert!(st.vault_status.pending_clear_slot.is_none());

    cv.save_plan_credentials("bailian", &Credentials::new("ak-1", "sk-1")?, Some("b1"))?;
    cv.save_inference_key_scoped("bailian", "sk-sp-inf-9999", Some("b1"), "coding_plan")?;
    let mut st_del = SettingsState {
        plan_accounts: vec![plan_acc("b1", "bailian", "百炼", "coding_plan")],
        ..SettingsState::default()
    };
    let _ = std::fs::write(
        tmp.join("config.json"),
        r#"{"schema_version":2,"settings":{"accounts":[{"account_id":"b1","provider":"bailian","label":"百炼","plan_scope":"coding_plan"}]}}"#,
    );
    assert!(delete_plan_account_with_vault(&mut st_del, &tmp, &backend));
    assert!(cv
        .load_inference_key_scoped("bailian", Some("b1"), "coding_plan", "coding_plan")?
        .is_none());

    cv.save_manual_hookup_key("custom", Some("https://a.example/v1"), "sk-man-8888")?;
    st.hookup_source_kind = "manual".to_string();
    st.hookup_provider = "custom".to_string();
    st.hookup_base_url = "https://a.example/v1".to_string();
    st.refresh_hookup_vault_status_with(&backend);
    assert!(st.vault_status.hookup_key.saved);
    assert!(!format!("{:?}", st.vault_status).contains("sk-man-8888"));
    hit(&mut st, HitAction::SettingsArmClearSecret(2));
    assert!(st.confirm_clear_secret_with(&backend)?);
    assert!(!st.vault_status.hookup_key.saved);

    let mut v = SettingsState {
        acc_provider: "bailian".into(),
        acc_plan_scope: "coding_plan".into(),
        acc_poll_interval: "60".into(),
        acc_alert_threshold: "10".into(),
        ..SettingsState::default()
    };
    assert!(!v.validate_account_for_save());
    v.acc_provider = "antigravity".into();
    v.acc_plan_scope = "antigravity_plan".into();
    assert!(v.validate_account_for_save());
    v.acc_provider = "bailian".into();
    v.acc_plan_scope = "coding_plan".into();
    v.plan_accounts = vec![plan_acc("b2", "bailian", "百炼2", "coding_plan")];
    assert!(v.validate_account_for_save());

    let pool = BrandIconPool::global();
    assert!(pool.len() == 42 && DARK_PAIR_IDS.len() == 16);
    assert!(pool.get("zcode", false).is_some() && pool.get("zcode", true).is_some());
    let _ = std::fs::remove_dir_all(&tmp);
    Ok(())
}
