#![forbid(unsafe_code)]

//! Comprehensive offline tests for Wave R8-1 (`tpm-win` 4-CLI MVP UI, live catalog,
//! compliance disclosure slots, TOCTOU guard, Claude 3-way restore, IDE copy & zero-leak).

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use tiny_skia::Pixmap;
use tpm_core::hookup::catalog::CatalogFetchRequest;
use tpm_core::hookup::catalog_parse::CatalogModelEntry;
use tpm_core::presentation::resolve_palette;
use tpm_core::schema::config::PlanAccountConfig;

use crate::main_window::actions::MainWindowAction;
use crate::main_window::controls::HitAction;
use crate::main_window::settings::apply_hookup::{
    execute_hookup_confirm_with, prepare_hookup_apply_confirm_with, prepare_hookup_restore_confirm,
};
use crate::main_window::settings::dispatch::SettingsEffect;
use crate::main_window::settings::hookup_drafts::{
    build_catalog_fetch_request, persist_hookup_prefs, save_current_hookup_draft,
    seed_hookup_fields_for_context,
};
use crate::main_window::settings::page_account_adv::render_account_advanced_section;
use crate::main_window::settings::page_hookup::render_hookup_page;
use crate::main_window::settings::page_hookup_confirm::{
    can_confirm_hookup_apply, HookupConfirmState,
};
use crate::main_window::settings::SettingsState;

const SENTINEL_SECRET: &str = "ark-SENTINEL-SECRET-9999";

pub(super) struct TempGuard(PathBuf);
impl TempGuard {
    pub(super) fn new(tag: &str) -> Result<Self, String> {
        let dir =
            std::env::temp_dir().join(format!("tpm-r8-{tag}-{}", uuid::Uuid::new_v4().simple()));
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

pub(super) fn mk_plan(
    id: &str,
    provider: &str,
    region: &str,
    scope: &str,
    is_team: bool,
) -> PlanAccountConfig {
    let mut extra = BTreeMap::new();
    if is_team {
        extra.insert("is_team".to_string(), serde_json::Value::Bool(true));
    }
    PlanAccountConfig {
        account_id: id.to_string(),
        provider: provider.to_string(),
        region: region.to_string(),
        label: id.to_string(),
        enabled: true,
        plan_scope: scope.to_string(),
        extra,
    }
}

pub(super) fn render_hookup_texts(
    st: &SettingsState,
) -> Result<(Vec<String>, Vec<HitAction>), String> {
    let mut pm = Pixmap::new(800, 960).ok_or("pixmap")?;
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
        720.0,
        0.0,
        960.0,
        1.0,
        resolve_palette(false),
    );
    Ok((
        texts.into_iter().map(|t| t.text).collect(),
        hits.into_iter().map(|h| h.action).collect(),
    ))
}

#[test]
fn page1_provider_aware_plan_scope_segments() -> Result<(), String> {
    let mut pm = Pixmap::new(800, 500).ok_or("pixmap")?;
    for (prov, expected, forbidden) in [
        (
            "volcengine",
            vec!["全部", "Agent Plan", "Coding Plan"],
            vec!["Token Plan"],
        ),
        (
            "bailian",
            vec!["全部", "Coding Plan", "Token Plan"],
            vec!["Agent Plan"],
        ),
        (
            "xiaomi_mimo",
            vec!["全部", "Token Plan"],
            vec!["Coding Plan", "Agent Plan"],
        ),
    ] {
        let mut st = SettingsState {
            acc_provider: prov.to_string(),
            ..SettingsState::default()
        };
        st.expanded_sections.insert("account:advanced".to_string());
        let (mut texts, mut hits, mut edits) = (Vec::new(), Vec::new(), Vec::new());
        let _ = render_account_advanced_section(
            &mut pm.as_mut(),
            &mut texts,
            &mut hits,
            &mut edits,
            &st,
            16.0,
            0.0,
            640.0,
            0.0,
            500.0,
            1.0,
            resolve_palette(false),
        );
        for want in expected {
            assert!(
                texts.iter().any(|t| t.text == want),
                "{prov} missing {want}"
            );
        }
        for bad in forbidden {
            assert!(texts.iter().all(|t| t.text != bad), "{prov} leaked {bad}");
        }
        assert!(
            texts.iter().all(|t| !t.text.contains('_')),
            "{prov} bare underscore"
        );
    }
    Ok(())
}

#[test]
fn four_cli_independent_drafts_and_prefs_roundtrip_zero_plaintext() -> Result<(), String> {
    let tmp = TempGuard::new("drafts")?;
    let data = tmp.path().join("data");
    let home = tmp.path().join("home");
    std::fs::create_dir_all(&data).map_err(|e| e.to_string())?;
    std::fs::create_dir_all(&home).map_err(|e| e.to_string())?;

    let mut st = SettingsState {
        plan_accounts: vec![mk_plan(
            "volc_1",
            "volcengine",
            "cn-beijing",
            "coding_plan",
            false,
        )],
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_plan_account_id: Some("volc_1".to_string()),
        hookup_api_key: SENTINEL_SECRET.to_string(),
        ..SettingsState::default()
    };

    let pairs = [
        (
            "claude",
            "kimi-k2.5",
            "https://ark.cn-beijing.volces.com/api/coding",
        ),
        (
            "codex",
            "glm-5.3",
            "https://ark.cn-beijing.volces.com/api/coding/v3",
        ),
        (
            "hermes",
            "minimax-m2.5",
            "https://ark.cn-beijing.volces.com/api/coding/v3",
        ),
        (
            "openclaw",
            "doubao-seed-code",
            "https://ark.cn-beijing.volces.com/api/coding/v3",
        ),
    ];
    for (cli, model, url) in pairs {
        st.hookup_cli = cli.to_string();
        seed_hookup_fields_for_context(&mut st, Some(&home), Some(&data));
        st.hookup_model = model.to_string();
        st.hookup_base_url = url.to_string();
        save_current_hookup_draft(&mut st);
        persist_hookup_prefs(&mut st, &data)?;
    }

    // Re-switch across all 4 CLIs and verify independent drafts never overwrite each other.
    for (cli, model, url) in pairs {
        st.hookup_cli = cli.to_string();
        seed_hookup_fields_for_context(&mut st, Some(&home), Some(&data));
        assert_eq!(st.hookup_model, model, "draft mismatch for {cli}");
        assert_eq!(st.hookup_base_url, url, "url mismatch for {cli}");
    }

    // Restart hydration from disk (fresh SettingsState, empty drafts).
    let mut fresh = SettingsState {
        plan_accounts: st.plan_accounts.clone(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_plan_account_id: Some("volc_1".to_string()),
        ..SettingsState::default()
    };
    fresh.hydrate_from_data_dir(&data);
    for (cli, model, url) in pairs {
        fresh.hookup_cli = cli.to_string();
        seed_hookup_fields_for_context(&mut fresh, Some(&home), Some(&data));
        assert_eq!(fresh.hookup_model, model, "prefs mismatch for {cli}");
        assert_eq!(fresh.hookup_base_url, url, "prefs url mismatch for {cli}");
    }

    // Verify ZERO plaintext secret in persisted prefs files.
    for name in ["claude.json", "codex.json", "hookup_prefs.json"] {
        let raw = std::fs::read_to_string(data.join(name)).map_err(|e| e.to_string())?;
        assert!(!raw.contains(SENTINEL_SECRET), "secret leaked in {name}");
    }
    Ok(())
}

#[test]
fn sentinel_secret_zero_leak_across_debug_and_ui() -> Result<(), String> {
    let tmp = TempGuard::new("redact")?;
    let mut st = SettingsState {
        plan_accounts: vec![mk_plan(
            "v1",
            "volcengine",
            "cn-beijing",
            "agent_plan",
            false,
        )],
        hookup_cli: "claude".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_plan_account_id: Some("v1".to_string()),
        hookup_model: "kimi-k2.5".to_string(),
        hookup_base_url: "https://ark.cn-beijing.volces.com/api/plan".to_string(),
        hookup_api_key: SENTINEL_SECRET.to_string(),
        ..SettingsState::default()
    };
    let req: CatalogFetchRequest = build_catalog_fetch_request(&st, false);
    let eff = SettingsEffect::FetchModelsAsync {
        gen: 1,
        req: Box::new(req.clone()),
    };
    let act = MainWindowAction::FetchModelsAsync {
        gen: 1,
        req: Box::new(req),
    };
    assert!(!format!("{eff:?}").contains(SENTINEL_SECRET));
    assert!(!format!("{act:?}").contains(SENTINEL_SECRET));

    let confirm = prepare_hookup_apply_confirm_with(&mut st, Some(tmp.path()), |_, _| Ok(None))
        .ok_or("expected confirm state")?;
    assert!(!format!("{confirm:?}").contains(SENTINEL_SECRET));
    st.hookup_confirm = Some(confirm);
    let (texts, _) = render_hookup_texts(&st)?;
    for t in &texts {
        assert!(
            !t.contains(SENTINEL_SECRET),
            "secret leaked into UI text: {t}"
        );
    }
    Ok(())
}

#[test]
fn payg_hard_block_unbypassable_and_out_of_allowlist_secondary_gate() -> Result<(), String> {
    let tmp = TempGuard::new("guards")?;
    let home = tmp.path();

    // 1. Volcengine /api/v3 & /api/compatible, Bailian generic, MiMo PAYG, local proxy, Bailian Coding + responses.
    let blocked_cases = [
        (
            "volcengine",
            "coding_plan",
            "claude",
            "",
            "https://ark.cn-beijing.volces.com/api/v3",
        ),
        (
            "volcengine",
            "coding_plan",
            "claude",
            "",
            "https://ark.cn-beijing.volces.com/api/compatible",
        ),
        (
            "bailian",
            "coding_plan",
            "codex",
            "responses",
            "https://coding.dashscope.aliyuncs.com/v1",
        ),
        (
            "bailian",
            "coding_plan",
            "codex",
            "chat",
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
        ),
        (
            "xiaomi_mimo",
            "token_plan",
            "claude",
            "",
            "https://api.xiaomimimo.com/anthropic",
        ),
        (
            "volcengine",
            "coding_plan",
            "claude",
            "",
            "http://127.0.0.1:8787/p/acc1/anthropic",
        ),
    ];
    for (prov, scope, cli, mode, url) in blocked_cases {
        let mut st = SettingsState {
            plan_accounts: vec![mk_plan("a1", prov, "cn-beijing", scope, false)],
            hookup_cli: cli.to_string(),
            hookup_provider: prov.to_string(),
            hookup_source_kind: "plan".to_string(),
            hookup_plan_account_id: Some("a1".to_string()),
            hookup_plan_scope_override: scope.to_string(),
            hookup_api_mode: mode.to_string(),
            hookup_model: "kimi-k2.5".to_string(),
            hookup_base_url: url.to_string(),
            hookup_api_key: if prov == "bailian" {
                "sk-sp-1234567890"
            } else {
                "tp-1234567890"
            }
            .to_string(),
            ..SettingsState::default()
        };
        let Some(HookupConfirmState::Apply(mut c)) =
            prepare_hookup_apply_confirm_with(&mut st, Some(home), |_, _| Ok(None))
        else {
            return Err(format!("missing confirm for {prov} {url}"));
        };
        assert!(
            c.hard_blocked_reason.is_some(),
            "expected hard block for {prov} {url}"
        );
        c.interactive_checked = true;
        c.out_of_allowlist_checked = true;
        c.unofficial_domain_checked = true;
        assert!(
            !can_confirm_hookup_apply(&c),
            "hard block bypassed for {prov} {url}"
        );
        st.hookup_confirm = Some(HookupConfirmState::Apply(c));
        let (_, hits) = render_hookup_texts(&st)?;
        assert!(
            hits.iter()
                .all(|h| !matches!(h, HitAction::SettingsConfirmHookup)),
            "confirm button must stay disabled for {prov} {url}"
        );
    }

    // 2. Out-of-allowlist model on official Plan endpoint requires BOTH checkboxes.
    let mut st = SettingsState {
        plan_accounts: vec![mk_plan(
            "v1",
            "volcengine",
            "cn-beijing",
            "coding_plan",
            false,
        )],
        hookup_cli: "claude".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_plan_account_id: Some("v1".to_string()),
        hookup_model: "custom-new-model".to_string(),
        hookup_base_url: "https://ark.cn-beijing.volces.com/api/coding".to_string(),
        hookup_api_key: "sk-valid123456789".to_string(),
        hookup_catalog_models: vec![CatalogModelEntry {
            id: "kimi-k2.5".to_string(),
            label: "Kimi K2.5".to_string(),
            lightweight: false,
            multiplier: None,
        }],
        ..SettingsState::default()
    };
    let Some(HookupConfirmState::Apply(mut c)) =
        prepare_hookup_apply_confirm_with(&mut st, Some(home), |_, _| Ok(None))
    else {
        return Err("missing out-of-allowlist confirm".to_string());
    };
    assert!(c.hard_blocked_reason.is_none());
    assert!(c.out_of_allowlist);
    assert!(!can_confirm_hookup_apply(&c));
    c.interactive_checked = true;
    assert!(!can_confirm_hookup_apply(&c));
    c.out_of_allowlist_checked = true;
    assert!(can_confirm_hookup_apply(&c));
    Ok(())
}

#[test]
fn toctou_guard_and_claude_three_way_restore_preserve_hooks() -> Result<(), String> {
    let tmp = TempGuard::new("toctou")?;
    let data = tmp.path().join("data");
    let home = tmp.path().join("home");
    let claude_dir = home.join(".claude");
    std::fs::create_dir_all(&data).map_err(|e| e.to_string())?;
    std::fs::create_dir_all(&claude_dir).map_err(|e| e.to_string())?;
    let settings_path = claude_dir.join("settings.json");
    std::fs::write(
        &settings_path,
        r#"{"hooks":{"Stop":[{"matcher":"","hooks":[{"type":"command","command":"echo user"}]}]},"permissions":{"allow":["Read"]},"env":{"ANTHROPIC_MODEL":"claude-orig"}}"#,
    )
    .map_err(|e| e.to_string())?;

    let mut st = SettingsState {
        plan_accounts: vec![mk_plan(
            "v1",
            "volcengine",
            "cn-beijing",
            "coding_plan",
            false,
        )],
        hookup_cli: "claude".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_plan_account_id: Some("v1".to_string()),
        hookup_model: "kimi-k2.5".to_string(),
        hookup_base_url: "https://ark.cn-beijing.volces.com/api/coding".to_string(),
        hookup_api_key: "sk-valid123456789".to_string(),
        ..SettingsState::default()
    };

    // Simulate TOCTOU race between preview and confirm.
    let Some(HookupConfirmState::Apply(mut c)) =
        prepare_hookup_apply_confirm_with(&mut st, Some(&home), |_, _| Ok(None))
    else {
        return Err("missing confirm".to_string());
    };
    c.interactive_checked = true;
    st.hookup_confirm = Some(HookupConfirmState::Apply(c));
    let racing = r#"{"hooks":{},"env":{"OTHER":"keep"}}"#;
    std::fs::write(&settings_path, racing).map_err(|e| e.to_string())?;
    assert!(!execute_hookup_confirm_with(
        &mut st,
        &data,
        Some(&home),
        |_, _| Ok(None),
        |_, _, _| Ok(())
    ));
    assert_eq!(
        std::fs::read_to_string(&settings_path).map_err(|e| e.to_string())?,
        racing
    );

    // Clean apply + 3-way restore preserving user hooks & permissions.
    std::fs::write(
        &settings_path,
        r#"{"hooks":{"Stop":[{"matcher":"","hooks":[{"type":"command","command":"echo user"}]}]},"permissions":{"allow":["Read"]},"env":{"ANTHROPIC_MODEL":"claude-orig"}}"#,
    )
    .map_err(|e| e.to_string())?;
    let Some(HookupConfirmState::Apply(mut c2)) =
        prepare_hookup_apply_confirm_with(&mut st, Some(&home), |_, _| Ok(None))
    else {
        return Err("missing confirm 2".to_string());
    };
    c2.interactive_checked = true;
    st.hookup_confirm = Some(HookupConfirmState::Apply(c2));
    assert!(execute_hookup_confirm_with(
        &mut st,
        &data,
        Some(&home),
        |_, _| Ok(None),
        |_, _, _| Ok(())
    ));
    assert!(st.hookup_status_badge == "TPM 已接管");

    st.hookup_confirm = prepare_hookup_restore_confirm(&mut st, Some(&home));
    assert!(execute_hookup_confirm_with(
        &mut st,
        &data,
        Some(&home),
        |_, _| Ok(None),
        |_, _, _| Ok(())
    ));
    let after = std::fs::read_to_string(&settings_path).map_err(|e| e.to_string())?;
    assert!(after.contains("echo user"));
    assert!(after.contains("claude-orig"));
    assert!(!after.contains("ark.cn-beijing.volces.com"));
    Ok(())
}
