#![forbid(unsafe_code)]

//! Wave R8-2B offline unit tests (`<= 600 LOC`, zero host config touches, zero `%TEMP%\tpm-*` leaks).

use std::collections::BTreeMap;
use std::path::Path;

use tiny_skia::Pixmap;
use tpm_core::hookup::batch::{
    BatchRollbackEntry, BatchRollbackJournal, MultiCliApplyReport, BATCH_CLI_ORDER,
};
use tpm_core::hookup::matrix::PlanScopeKind;
use tpm_core::presentation::resolve_palette;
use tpm_core::schema::config::PlanAccountConfig;

use crate::main_window::controls::HitAction;
use crate::main_window::settings::apply::delete_plan_account_with;
use crate::main_window::settings::apply_hookup::{
    execute_hookup_batch_undo_with, execute_hookup_confirm_with, prepare_hookup_apply_confirm_with,
    prepare_hookup_batch_confirm_with, prepare_hookup_restore_confirm,
};
use crate::main_window::settings::apply_hookup_batch::build_batch_banner_from_report;
use crate::main_window::settings::dispatch::dispatch_settings_hit;
use crate::main_window::settings::hookup_batch_state::{
    BatchBannerKind, BatchBannerRow, BatchRowOutcomeKind, HookupBatchBanner,
};
use crate::main_window::settings::hookup_paths::HookupEnv;
use crate::main_window::settings::hookup_probe::{
    cli_capabilities, probe_cli_hookup_badge_with_env, HOOKUP_CLIS,
};
use crate::main_window::settings::page_hookup::render_hookup_page;
use crate::main_window::settings::page_hookup_confirm::{
    can_confirm_hookup_batch, render_hookup_confirm_card, HookupConfirmState,
};
use crate::main_window::settings::r8_blind_review_tests::{approve_apply, TempGuard};
use crate::main_window::settings::SettingsState;

const SENTINEL: &str = "ark-SENTINEL-SECRET-9999";

fn mk_plan_acc(id: &str) -> PlanAccountConfig {
    PlanAccountConfig {
        account_id: id.to_string(),
        provider: "volcengine".to_string(),
        region: "cn-beijing".to_string(),
        label: "火山方舟".to_string(),
        enabled: true,
        plan_scope: "coding_plan".to_string(),
        extra: BTreeMap::new(),
    }
}

fn mk_journal(home: &Path, clis: &[&str]) -> BatchRollbackJournal {
    BatchRollbackJournal {
        plan_scope: PlanScopeKind::VolcCodingPersonal,
        applied_at_secs: 1_700_000_000.0,
        entries: clis
            .iter()
            .map(|c| {
                let p = HookupEnv::empty().cli_primary_path(c, home);
                BatchRollbackEntry {
                    cli_target: (*c).to_string(),
                    lock_path: p.clone(),
                    file_path: p,
                    backup_path: None,
                    existed_before: false,
                    pre_write_digest: String::new(),
                    post_write_digest: "deadbeef".to_string(),
                }
            })
            .collect(),
    }
}

fn mk_batch_state(home: &Path) -> SettingsState {
    let mut st = SettingsState {
        prefers_reduced_motion: true,
        plan_accounts: vec![mk_plan_acc("acc-1")],
        hookup_cli: "opencode".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_plan_account_id: Some("acc-1".to_string()),
        hookup_plan_scope_override: "coding_plan".to_string(),
        hookup_api_mode: "openai-completions".to_string(),
        hookup_model: "ark-code-latest".to_string(),
        hookup_api_key: SENTINEL.to_string(),
        hookup_base_url: "https://ark.cn-beijing.volces.com/api/coding/v3".to_string(),
        ..SettingsState::default()
    };
    st.refresh_batch_cli_probes(Some(home));
    st
}

fn render_page(st: &SettingsState, w: f32) -> Result<(Vec<String>, Vec<HitAction>, usize), String> {
    let mut pm = Pixmap::new(820, 1200).ok_or("pixmap")?;
    let (mut texts, mut hits, mut edits) = (Vec::new(), Vec::new(), Vec::new());
    let _ = render_hookup_page(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &mut edits,
        st,
        None,
        false,
        16.0,
        0.0,
        w,
        0.0,
        1200.0,
        1.0,
        resolve_palette(false),
    );
    Ok((
        texts.into_iter().map(|t| t.text).collect(),
        hits.into_iter().map(|h| h.action).collect(),
        edits.len(),
    ))
}

fn approve_batch(st: &mut SettingsState) {
    if let Some(HookupConfirmState::Batch(ref mut b)) = st.hookup_confirm {
        b.interactive_checked = true;
        if b.any_out_of_allowlist {
            b.out_of_allowlist_checked = true;
        }
        if !b.base_url_verified {
            b.unofficial_domain_checked = true;
        }
    }
}

#[test]
fn hookup_env_isolation_and_precedence() -> Result<(), String> {
    let home = TempGuard::new("r82-env")?;
    assert_eq!(HookupEnv::for_home(Some(home.path())), HookupEnv::empty());
    let alt = TempGuard::new("r82-alt")?;
    let env = HookupEnv {
        claude_config_dir: Some(alt.path().join("cc").display().to_string()),
        codex_home: Some(alt.path().join("cx").display().to_string()),
        hermes_home: Some(alt.path().join("hm").display().to_string()),
        local_appdata: Some(alt.path().join("la").display().to_string()),
        openclaw_state_dir: Some(alt.path().join("oc-state").display().to_string()),
        openclaw_home: Some(alt.path().join("oc-home").display().to_string()),
        openclaw_config_path: Some(alt.path().join("oc-custom.json").display().to_string()),
        opencode_config: None,
        xdg_config_home: Some(alt.path().join("xdg").display().to_string()),
        xdg_data_home: Some(alt.path().join("data").display().to_string()),
        opencode_data_dir: None,
        ..HookupEnv::default()
    };
    assert_eq!(
        env.claude_settings_path(home.path()),
        alt.path().join("cc").join("settings.json")
    );
    assert_eq!(
        env.codex_config_path(home.path()),
        alt.path().join("cx").join("config.toml")
    );
    assert_eq!(
        env.hermes_config_path(home.path()),
        alt.path().join("hm").join("config.yaml")
    );
    assert_eq!(
        env.openclaw_paths(home.path(), "default")
            .map(|p| p.config_path)?,
        alt.path().join("oc-custom.json")
    );
    assert_eq!(
        env.opencode_config_path(home.path()),
        alt.path()
            .join("xdg")
            .join("opencode")
            .join("opencode.json")
    );
    let oc_dir = alt.path().join("xdg").join("opencode");
    std::fs::create_dir_all(&oc_dir).map_err(|e| e.to_string())?;
    std::fs::write(oc_dir.join("opencode.jsonc"), "{}").map_err(|e| e.to_string())?;
    assert_eq!(
        env.opencode_config_path(home.path()),
        oc_dir.join("opencode.jsonc")
    );
    let db_dir = alt.path().join("data").join("opencode");
    std::fs::create_dir_all(&db_dir).map_err(|e| e.to_string())?;
    std::fs::write(db_dir.join("opencode.db"), b"sqlite").map_err(|e| e.to_string())?;
    assert!(env.is_cli_installed("opencode", home.path()));
    assert!(env
        .resolve_target_path("unknown", home.path(), "default")
        .is_err());

    let empty = HookupEnv::empty();
    assert_eq!(
        probe_cli_hookup_badge_with_env("opencode", home.path(), &empty),
        "未安装"
    );
    std::fs::create_dir_all(home.path().join(".config").join("opencode"))
        .map_err(|e| e.to_string())?;
    assert_eq!(
        probe_cli_hookup_badge_with_env("opencode", home.path(), &empty),
        "原生默认"
    );
    Ok(())
}

#[test]
fn opencode_single_apply_restore_and_p3_arrow() -> Result<(), String> {
    assert_eq!(HOOKUP_CLIS[4], ("opencode", "OpenCode"));
    let caps = cli_capabilities("opencode");
    assert!(caps.has_restore && !caps.has_reasoning_effort);
    assert_eq!(caps.api_modes, &["openai-completions", "openai-responses"]);

    let data = TempGuard::new("r82-oc-d")?;
    let home = TempGuard::new("r82-oc-h")?;
    let oc_dir = home.path().join(".config").join("opencode");
    std::fs::create_dir_all(&oc_dir).map_err(|e| e.to_string())?;
    let cfg_path = oc_dir.join("opencode.json");
    std::fs::write(
        &cfg_path,
        r#"{"mcp":{"keep":true},"provider":{"other":{"name":"Other"}}}"#,
    )
    .map_err(|e| e.to_string())?;

    let mut st = mk_batch_state(home.path());
    let confirm = prepare_hookup_apply_confirm_with(&mut st, Some(home.path()), |_, _| Ok(None))
        .ok_or("no opencode confirm")?;
    let mut pm = Pixmap::new(760, 700).ok_or("pixmap")?;
    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    let _ = render_hookup_confirm_card(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &confirm,
        None,
        false,
        16.0,
        0.0,
        680.0,
        1.0,
        resolve_palette(false),
    );
    let joined: String = texts.iter().map(|t| t.text.as_str()).collect();
    assert!(joined.contains("改为") && !joined.contains("->") && !joined.contains('→'));
    st.hookup_confirm = Some(confirm);
    approve_apply(&mut st);
    assert!(execute_hookup_confirm_with(
        &mut st,
        data.path(),
        Some(home.path()),
        |_, _| Ok(None),
        |_, _, _| Ok(()),
    ));
    let written: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(&cfg_path).map_err(|e| e.to_string())?)
            .map_err(|e| e.to_string())?;
    assert_eq!(written["mcp"]["keep"], true);
    assert!(written["provider"]["tpm-volcengine"].is_object());
    assert!(written["provider"]["other"].is_object());
    assert_eq!(st.hookup_status_badge, "TPM 已接管");

    let restore =
        prepare_hookup_restore_confirm(&mut st, Some(home.path())).ok_or("no restore confirm")?;
    st.hookup_confirm = Some(restore);
    assert!(execute_hookup_confirm_with(
        &mut st,
        data.path(),
        Some(home.path()),
        |_, _| Ok(None),
        |_, _, _| Ok(()),
    ));
    let after: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(&cfg_path).map_err(|e| e.to_string())?)
            .map_err(|e| e.to_string())?;
    assert_eq!(after["mcp"]["keep"], true);
    assert!(after["provider"].get("tpm-volcengine").is_none());
    assert!(after["provider"]["other"].is_object());
    assert!(after.get("model").is_none());

    st.hookup_cli = "bogus".to_string();
    assert!(
        prepare_hookup_apply_confirm_with(&mut st, Some(home.path()), |_, _| Ok(None)).is_none()
    );
    assert!(prepare_hookup_restore_confirm(&mut st, Some(home.path())).is_none());
    Ok(())
}

#[test]
fn batch_5cli_apply_undo_toctou_and_secret_hygiene() -> Result<(), String> {
    let data = TempGuard::new("r82-b-d")?;
    let home = TempGuard::new("r82-b-h")?;
    std::fs::create_dir_all(home.path().join(".claude")).map_err(|e| e.to_string())?;
    std::fs::create_dir_all(home.path().join(".codex")).map_err(|e| e.to_string())?;
    let codex_path = home.path().join(".codex").join("config.toml");
    std::fs::write(&codex_path, "model = \"gpt-4.1\"\n").map_err(|e| e.to_string())?;

    let mut st = mk_batch_state(home.path());
    assert!(st.hookup_batch.selected_clis.contains("claude"));
    assert!(st.hookup_batch.selected_clis.contains("codex"));
    assert!(!st.hookup_batch.selected_clis.contains("opencode"));
    for cli in BATCH_CLI_ORDER {
        st.hookup_batch.selected_clis.insert((*cli).to_string());
    }
    let confirm = prepare_hookup_batch_confirm_with(&mut st, Some(home.path()), |_, _| Ok(None))
        .ok_or("no batch confirm")?;
    assert!(!format!("{confirm:?}").contains(SENTINEL));
    let HookupConfirmState::Batch(ref b) = confirm else {
        return Err("expected batch confirm".into());
    };
    assert_eq!(b.rows.len(), BATCH_CLI_ORDER.len());
    assert!(!can_confirm_hookup_batch(b));
    st.hookup_confirm = Some(confirm);

    let (texts, _, edit_count) = render_page(&st, 728.0)?;
    assert_eq!(edit_count, 0, "batch confirm must hide all native EDITs");
    for t in &texts {
        assert!(!t.contains(SENTINEL), "sentinel leaked in UI: {t}");
        assert!(!t.contains('_'), "underscore leaked in UI: {t}");
    }
    assert!(texts
        .iter()
        .any(|t| t.contains("改为") && !t.contains("->") && !t.contains('→')));

    approve_batch(&mut st);
    assert!(execute_hookup_confirm_with(
        &mut st,
        data.path(),
        Some(home.path()),
        |_, _| Ok(None),
        |_, _, _| Ok(()),
    ));
    assert!(st.hookup_batch.can_undo());
    assert!(matches!(
        st.hookup_batch.banner.as_ref().map(|x| &x.kind),
        Some(BatchBannerKind::Success { written_count: 9 })
    ));
    let prefs_txt = std::fs::read_to_string(data.path().join("hookup_prefs.json"))
        .map_err(|e| e.to_string())?;
    assert!(!prefs_txt.contains(SENTINEL));

    assert!(execute_hookup_batch_undo_with(
        &mut st,
        data.path(),
        Some(home.path())
    ));
    assert!(!st.hookup_batch.can_undo());
    assert_eq!(
        std::fs::read_to_string(&codex_path).map_err(|e| e.to_string())?,
        "model = \"gpt-4.1\"\n"
    );
    assert!(!home
        .path()
        .join(".config")
        .join("opencode")
        .join("opencode.json")
        .exists());

    // Pre-flight TOCTOU rejection: external edit on Codex leaves Claude untouched.
    // D-51 clears hookup_api_key after apply success; re-supply key for 2nd batch apply.
    st.hookup_api_key = SENTINEL.to_string();
    let c2 = prepare_hookup_batch_confirm_with(&mut st, Some(home.path()), |_, _| Ok(None))
        .ok_or("no batch confirm 2")?;
    st.hookup_confirm = Some(c2);
    approve_batch(&mut st);
    assert!(execute_hookup_confirm_with(
        &mut st,
        data.path(),
        Some(home.path()),
        |_, _| Ok(None),
        |_, _, _| Ok(()),
    ));
    let claude_path = home.path().join(".claude").join("settings.json");
    let claude_after_batch = std::fs::read_to_string(&claude_path).map_err(|e| e.to_string())?;
    std::fs::write(&codex_path, "model = \"external-edit\"\n").map_err(|e| e.to_string())?;
    assert!(!execute_hookup_batch_undo_with(
        &mut st,
        data.path(),
        Some(home.path())
    ));
    assert!(!st.hookup_batch.can_undo());
    assert_eq!(
        std::fs::read_to_string(&claude_path).map_err(|e| e.to_string())?,
        claude_after_batch
    );
    Ok(())
}

#[test]
fn honest_rollback_banner_journal_lifecycle_scroll_and_cta() -> Result<(), String> {
    let data = TempGuard::new("r82-l-d")?;
    let home = TempGuard::new("r82-l-h")?;

    // Honest amber rolled-back banner (no undo button, has re-preview).
    let rb = MultiCliApplyReport {
        succeeded: false,
        applied_clis: vec!["claude".into(), "codex".into()],
        failed_cli: Some("hermes".into()),
        error_message: Some(format!("写入失败 {SENTINEL}")),
        rolled_back: true,
        rollback_errors: Vec::new(),
        journal: None,
    };
    let banner = build_batch_banner_from_report(&rb, SENTINEL);
    assert!(matches!(
        banner.kind,
        BatchBannerKind::RolledBack {
            reverted_count: 2,
            ..
        }
    ));
    let mut st = mk_batch_state(home.path());
    st.hookup_batch.banner = Some(banner);
    st.hookup_batch.journal = None;
    let (texts, _, _) = render_page(&st, 728.0)?;
    let joined = texts.join(" ");
    assert!(joined.contains("已自动回滚"));
    assert!(joined.contains("重新预览"));
    assert!(joined.contains("已回滚") && joined.contains("写入失败"));
    assert!(!joined.contains("撤销"));
    assert!(!joined.contains(SENTINEL));

    // Journal preservation across CLI/subtab switches + clearing on all required triggers.
    let reset = |s: &mut SettingsState| {
        s.hookup_batch.journal = Some(mk_journal(home.path(), &["claude"]));
        s.hookup_batch.banner = Some(HookupBatchBanner {
            kind: BatchBannerKind::Success { written_count: 1 },
            rows: vec![BatchBannerRow {
                cli_target: "claude",
                cli_label: "Claude Code",
                kind: BatchRowOutcomeKind::Written,
                detail: "ok".into(),
            }],
        });
    };
    reset(&mut st);
    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SettingsSelectHookupCli("codex".into()),
        Some(data.path()),
        std::ptr::null_mut(),
    );
    assert!(st.hookup_batch.can_undo());
    let _ = dispatch_settings_hit(
        &mut st,
        &HitAction::SelectSettingsSubtab(0),
        Some(data.path()),
        std::ptr::null_mut(),
    );
    assert!(st.hookup_batch.can_undo());

    for action in [
        HitAction::SettingsSelectHookupProvider("bailian".into()),
        HitAction::SettingsSelectHookupSource("manual".into()),
        HitAction::SettingsSelectHookupPlanScope("agent_plan".into()),
        HitAction::SettingsToggleHookupTeamPlan,
        HitAction::SettingsDismissBatchBanner,
    ] {
        reset(&mut st);
        let _ = dispatch_settings_hit(&mut st, &action, Some(data.path()), std::ptr::null_mut());
        assert!(!st.hookup_batch.can_undo(), "must clear on {action:?}");
    }
    reset(&mut st);
    st.on_window_hide();
    assert!(!st.hookup_batch.can_undo());

    reset(&mut st);
    st.plan_accounts = vec![mk_plan_acc("del-1")];
    st.selected_plan_idx = 0;
    assert!(delete_plan_account_with(
        &mut st,
        data.path(),
        |_, _| Ok(())
    ));
    assert!(!st.hookup_batch.can_undo());

    // Single CTA coexistence (`N = 0 / 1 / 2+`).
    st = mk_batch_state(home.path());
    st.hookup_batch.selected_clis.clear();
    let (t0, h0, _) = render_page(&st, 728.0)?;
    assert!(t0.iter().any(|t| t == "预览并一键接入 (0)"));
    assert!(!h0.contains(&HitAction::SettingsPreviewBatchHookup));
    st.hookup_batch.selected_clis.insert("claude".into());
    let (t1, h1, _) = render_page(&st, 728.0)?;
    assert!(t1.iter().any(|t| t == "预览并接入 Claude Code"));
    assert!(h1.contains(&HitAction::SettingsPreviewBatchHookup));
    st.hookup_batch.selected_clis.insert("codex".into());
    let (t2, _, _) = render_page(&st, 728.0)?;
    assert!(t2.iter().any(|t| t == "预览并一键接入 (2)"));

    // Scroll well clamping + D-29 wheel routing + P3-2 reduced motion.
    for cli in BATCH_CLI_ORDER {
        st.hookup_batch.selected_clis.insert((*cli).to_string());
    }
    st.hookup_confirm =
        prepare_hookup_batch_confirm_with(&mut st, Some(home.path()), |_, _| Ok(None));
    let _ = render_page(&st, 728.0)?;
    let (well_rect, max_s) = match st.hookup_confirm.as_ref() {
        Some(HookupConfirmState::Batch(b)) => (b.well_rect_dp.get(), b.well_max_scroll_dp.get()),
        _ => (None, 0.0),
    };
    let r = well_rect.ok_or("missing well rect")?;
    assert!(max_s > 0.0 && (r[3] - 168.0).abs() < 0.5);
    assert!(!st.try_scroll_batch_confirm(-120, Some((1.0, 1.0)), 120.0));
    assert!(st.try_scroll_batch_confirm(-120, Some((r[0] + 10.0, r[1] + 10.0)), 120.0));
    let cur_scroll = match st.hookup_confirm.as_ref() {
        Some(HookupConfirmState::Batch(b)) => b.scroll_y,
        _ => 0.0,
    };
    assert!(cur_scroll > 0.0 && cur_scroll <= max_s);
    // Compact 600x500dp viewport clamps scroll well to 102dp.
    let _ = render_page(&st, 560.0)?;
    let compact_h = match st.hookup_confirm.as_ref() {
        Some(HookupConfirmState::Batch(b)) => b.well_rect_dp.get().map(|x| x[3]),
        _ => None,
    };
    assert_eq!(compact_h, Some(102.0));

    let mut rm = SettingsState {
        prefers_reduced_motion: true,
        ..SettingsState::default()
    };
    rm.set_hookup_model_dropdown(true);
    rm.trigger_hookup_success_pulse();
    assert!(rm.hookup_dropdown_anim.is_none() && rm.hookup_success_pulse_at.is_none());
    assert!(!rm.has_active_hookup_anim());
    Ok(())
}

#[test]
fn batch_repreview_failure_surfaces_feedback_alongside_active_banner() -> Result<(), String> {
    let (data, home) = (TempGuard::new("r82-m1-d")?, TempGuard::new("r82-m1-h")?);
    let mut st = mk_batch_state(home.path());
    let rb = MultiCliApplyReport {
        succeeded: false,
        applied_clis: vec!["claude".into()],
        failed_cli: Some("hermes".into()),
        error_message: Some("语法错误".into()),
        rolled_back: true,
        rollback_errors: Vec::new(),
        journal: None,
    };
    st.hookup_batch.banner = Some(build_batch_banner_from_report(&rb, SENTINEL));
    st.hookup_source_kind = "proxy".into();
    let act = HitAction::SettingsPreviewBatchHookup;
    let _ = dispatch_settings_hit(&mut st, &act, Some(data.path()), std::ptr::null_mut());
    assert!(st.hookup_confirm.is_none());
    assert!(st.hookup_batch.banner.is_some() && st.hookup_feedback.is_some());
    let (texts, _, _) = render_page(&st, 728.0)?;
    let joined = texts.join(" ");
    assert!(joined.contains("已自动回滚") && joined.contains("批量同步仅支持官方套餐模式"));
    assert!(texts.iter().all(|t| !t.contains('_')));
    Ok(())
}

#[test]
fn batch_prepare_claude_ignores_stale_codex_opencode_mode_and_auth() -> Result<(), String> {
    use crate::main_window::settings::hookup_drafts::HookupDraft;
    use tpm_core::hookup::matrix::lookup_plan_cli_route;
    let home = TempGuard::new("r82-m2-h")?;
    let p = HookupEnv::empty().cli_primary_path("claude", home.path());
    if let Some(dir) = p.parent() {
        std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    }
    let body = r#"{"env":{"ANTHROPIC_BASE_URL":"https://ark.cn-beijing.volces.com/api/coding","ANTHROPIC_MODEL":"doubao-seed-code"}}"#;
    std::fs::write(&p, body).map_err(|e| e.to_string())?;
    let spec = lookup_plan_cli_route(PlanScopeKind::VolcCodingPersonal, "claude").ok_or("route")?;
    let mut st = mk_batch_state(home.path());
    (st.hookup_cli, st.hookup_api_mode, st.hookup_auth_style) =
        ("codex".into(), "responses".into(), "bearer".into());
    st.hookup_drafts.push(HookupDraft {
        cli: "claude".into(),
        provider: "volcengine".into(),
        api_mode: "openai-completions".into(),
        auth_style: "bearer".into(),
        ..HookupDraft::default()
    });
    st.hookup_batch.selected_clis = ["claude", "codex", "opencode"]
        .into_iter()
        .map(str::to_string)
        .collect();
    for cli in ["codex", "claude"] {
        (st.hookup_cli, st.hookup_api_mode, st.hookup_auth_style) =
            (cli.into(), "responses".into(), "bearer".into());
        let conf = prepare_hookup_batch_confirm_with(&mut st, Some(home.path()), |_, _| Ok(None))
            .ok_or_else(|| format!("batch failed: {:?}", st.hookup_feedback))?;
        let HookupConfirmState::Batch(b) = conf else {
            return Err("not batch".into());
        };
        let row = b
            .rows
            .iter()
            .find(|r| r.cli_target == "claude")
            .ok_or("claude")?;
        assert!(st.hookup_feedback.is_none());
        assert_eq!(
            (row.eff_api_mode.as_str(), row.eff_auth_style.as_str()),
            (spec.api_mode, spec.auth_style)
        );
    }
    Ok(())
}
