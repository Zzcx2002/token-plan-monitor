#![forbid(unsafe_code)]

//! Wave R8-1 6 new UI snapshot scenes (Light + Dark, expanding baseline `67 -> 73`; R8-2B adds `#74..#81` -> `81`):
//! - `settings_r8_hookup_dropdown`: Volcengine Agent Plan + Slot 1 overage + inline live dropdown
//! - `settings_r8_hookup_confirm`: inline diff/compliance confirm card + Slot 2 privacy footer
//! - `settings_r8_hookup_ide`: Slot 3 `plan_agreement_required` + collapsed/expanded closed-source IDE copy

use std::collections::BTreeMap;
use std::path::PathBuf;

use tpm_core::hookup::catalog_parse::{CatalogModelEntry, ModelListSource};
use tpm_core::schema::config::PlanAccountConfig;

use crate::main_window::settings::page_hookup_confirm::{
    HookupApplyConfirmState, HookupConfirmState,
};
use crate::main_window::settings::SettingsState;
use crate::main_window::snapshot_hooks::{render_main_window_snapshot, MainSnapshotParams};
use crate::main_window::tab_history::HistoryTabState;
use crate::main_window::tab_overview::OverviewTabState;
use crate::main_window::tab_tokens::TokensTabState;
use crate::state::ViewState;
use crate::state_m3::MainTab;
use crate::ui_snapshot_scenes::SnapshotScene;

fn base_volc_agent_settings() -> SettingsState {
    let mut st = SettingsState {
        active_subtab: 4,
        prefers_reduced_motion: true,
        plan_accounts: vec![
            PlanAccountConfig {
                account_id: "volc_agent_demo".to_string(),
                provider: "volcengine".to_string(),
                region: "cn-beijing".to_string(),
                label: "火山方舟 · Agent".to_string(),
                enabled: true,
                plan_scope: "agent_plan".to_string(),
                extra: BTreeMap::new(),
            },
            PlanAccountConfig {
                account_id: "bailian_demo".to_string(),
                provider: "bailian".to_string(),
                region: "cn-beijing".to_string(),
                label: "阿里云百炼".to_string(),
                enabled: true,
                plan_scope: "coding_plan".to_string(),
                extra: BTreeMap::new(),
            },
        ],
        hookup_cli: "claude".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_plan_account_id: Some("volc_agent_demo".to_string()),
        hookup_plan_scope_override: "agent_plan".to_string(),
        hookup_model: "kimi-k2.5".to_string(),
        hookup_base_url: "https://ark.cn-beijing.volces.com/api/plan".to_string(),
        hookup_status_badge: "TPM 已接管".to_string(),
        ..SettingsState::default()
    };
    st.hookup_models_source = ModelListSource::LiveOnline;
    st.hookup_models_source_badge = ModelListSource::LiveOnline.badge_label();
    st.hookup_catalog_models = vec![
        ("ark-code-latest", Some(1.0)),
        ("kimi-k2.5", Some(1.5)),
        ("glm-5.3", Some(1.2)),
        ("minimax-m2.5", None),
        ("deepseek-v4-pro", Some(2.0)),
        ("doubao-seed-code", Some(0.8)),
        ("qwen3.7-plus", None),
        ("glm-4.7", None),
        ("deepseek-v4-flash", Some(0.5)),
    ]
    .into_iter()
    .map(|(id, mult)| CatalogModelEntry {
        id: id.to_string(),
        label: id.to_string(),
        lightweight: false,
        multiplier: mult,
    })
    .collect();
    st
}

fn push_r8_main_scene(
    out: &mut Vec<SnapshotScene>,
    variant: &'static str,
    is_dark: bool,
    base: ViewState,
    h_dp: f64,
    scroll_y: f32,
    build_settings: impl FnOnce() -> SettingsState + 'static,
) {
    let theme = if is_dark { "dark" } else { "light" };
    let w_dp = 760.0;
    out.push(SnapshotScene {
        id: format!("main/{variant}/{theme}/100pct"),
        surface: "main",
        variant,
        theme,
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let ov = OverviewTabState::default();
            let tk = TokensTabState::default();
            let mut ht = HistoryTabState::default();
            let cfg = build_settings();
            let frame = render_main_window_snapshot(
                MainSnapshotParams {
                    state: &base,
                    tab: MainTab::Settings,
                    w_dp,
                    h_dp,
                    dpi_pct: 100,
                    scroll_y,
                    overview: &ov,
                    tokens: &tk,
                    history: &mut ht,
                    settings: &cfg,
                },
                renderer,
            )?;
            Ok((w_dp, h_dp, frame))
        }),
    });
}

/// Register the 6 Wave R8-1 scenes (`67 -> 73`) and delegate 8 Wave R8-2B scenes (`73 -> 81`).
pub(crate) fn push_r8_scenes(
    out: &mut Vec<SnapshotScene>,
    dark_base: ViewState,
    light_base: ViewState,
) {
    for (base, is_dark) in [(light_base.clone(), false), (dark_base.clone(), true)] {
        // #68/#69: inline live model dropdown + 3-state badge + Slot 1 overage warning.
        push_r8_main_scene(
            out,
            "settings_r8_hookup_dropdown",
            is_dark,
            base.clone(),
            680.0,
            0.0,
            || {
                let mut st = base_volc_agent_settings();
                st.hookup_model_dropdown_open = true;
                st
            },
        );
        // #70/#71: inline replacement diff/compliance confirm card + Slot 2 privacy footer.
        push_r8_main_scene(
            out,
            "settings_r8_hookup_confirm",
            is_dark,
            base.clone(),
            680.0,
            0.0,
            || {
                let mut st = base_volc_agent_settings();
                st.hookup_confirm = Some(HookupConfirmState::Apply(Box::new(
                    HookupApplyConfirmState {
                        cli_target: "claude",
                        cli_label: "Claude Code",
                        resolved_path: PathBuf::from("C:\\Users\\demo\\.claude\\settings.json"),
                        will_create: false,
                        expected_digest: "deadbeef".to_string(),
                        expected_auth_digest: None,
                        expected_models_digest: None,
                        protocol_label: "Anthropic",
                        canonical_base_url: "https://ark.cn-beijing.volces.com/api/plan"
                            .to_string(),
                        billing_attribution: "套餐抵扣",
                        old_model: Some("doubao-seed-code".to_string()),
                        new_model: "custom-next-model".to_string(),
                        masked_key: "sk-a3•••9f2c".to_string(),
                        key_source_note: "当前输入密钥",
                        backup_policy: "写入前生成 .bak.<时间戳> 备份（保留最近 5 份）",
                        is_personal_data_auth: true,
                        out_of_allowlist: true,
                        base_url_verified: true,
                        hard_blocked_reason: None,
                        interactive_checked: false,
                        out_of_allowlist_checked: false,
                        unofficial_domain_checked: false,
                        in_progress: false,
                        eff_provider: "volcengine".to_string(),
                        eff_api_mode: String::new(),
                        eff_auth_style: "api_key".to_string(),
                        eff_env_key: String::new(),
                        eff_reasoning_effort: String::new(),
                        eff_subagent_model: String::new(),
                        eff_auto_mode_model: String::new(),
                        eff_openclaw_agent_id: "default".to_string(),
                        save_inference_key: false,
                    },
                )));
                st
            },
        );
        // #72/#73: Slot 3 agreement guidance + expanded closed-source IDE read-only copy section.
        push_r8_main_scene(
            out,
            "settings_r8_hookup_ide",
            is_dark,
            base,
            900.0,
            0.0,
            || {
                let mut st = base_volc_agent_settings();
                st.hookup_plan_scope_override = "coding_plan".to_string();
                st.hookup_base_url = "https://ark.cn-beijing.volces.com/api/coding".to_string();
                st.hookup_plan_agreement_required = true;
                st.expanded_sections.insert("hookup:closed_ide".to_string());
                st
            },
        );
    }
    crate::ui_snapshot_scenes_r8_2::push_r8_2_scenes(out, dark_base, light_base);
}
