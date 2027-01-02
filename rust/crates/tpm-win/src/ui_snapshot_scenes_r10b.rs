#![forbid(unsafe_code)]

//! Wave R10B-2 8 isolated Mock-Vault / Mock-Env UI snapshot scenes (`104 -> 112`):
//! - `hookup_r10b_plan_first_9cli` (Dark + Light, `920×640`)
//! - `hookup_r10b_plan_first_9cli_rail` (Dark, `640×340`)
//! - `hookup_r10b_zcode_running_block` (Dark, `920×640`)
//! - `hookup_r10b_drawer_override` (Light, `920×640`)
//! - `settings_r10b_vault_saved_mask` (Light + Dark, `920×640`)
//! - `hookup_r10b_vault_clear_confirm` (Dark, `920×640`)

use std::collections::BTreeMap;
use std::path::PathBuf;

use tpm_core::hookup::catalog_parse::{CatalogModelEntry, ModelListSource};
use tpm_core::schema::config::PlanAccountConfig;

use crate::main_window::settings::hookup_batch_state::{BatchCliProbe, CliDrawerOverride};
use crate::main_window::settings::vault_status::{ClearSecretTarget, SlotPresence};
use crate::main_window::settings::SettingsState;
use crate::main_window::snapshot_hooks::{
    render_main_window_snapshot_with_opts, MainSnapshotParams, SidebarSnapshotOpts,
};
use crate::main_window::tab_history::HistoryTabState;
use crate::main_window::tab_overview::OverviewTabState;
use crate::main_window::tab_tokens::TokensTabState;
use crate::state::ViewState;
use crate::state_m3::MainTab;
use crate::ui_snapshot_scenes::SnapshotScene;

pub(crate) fn synthetic_nine_probes() -> Vec<BatchCliProbe> {
    let rows = [
        (
            "claude",
            "Claude Code",
            true,
            r"C:\Users\demo\.claude\settings.json",
            "TPM 已接管",
        ),
        (
            "codex",
            "Codex",
            true,
            r"C:\Users\demo\.codex\config.toml",
            "原生默认",
        ),
        (
            "hermes",
            "Hermes",
            true,
            r"C:\Users\demo\AppData\Local\hermes\config.yaml",
            "TPM 已接管",
        ),
        (
            "openclaw",
            "OpenClaw",
            false,
            r"C:\Users\demo\.openclaw\openclaw.json",
            "未安装",
        ),
        (
            "opencode",
            "OpenCode",
            true,
            r"C:\Users\demo\.config\opencode\opencode.json",
            "自定义端点",
        ),
        (
            "kimi_code",
            "Kimi Code",
            true,
            r"C:\Users\demo\.kimi-code\config.toml",
            "原生默认",
        ),
        (
            "zcode",
            "ZCode",
            true,
            r"C:\Users\demo\.zcode\v2\provider_config.json",
            "原生默认",
        ),
        (
            "minimax_code",
            "MiniMax Code",
            false,
            r"C:\Users\demo\.minimax\config.yaml",
            "未安装",
        ),
        (
            "qwen_code",
            "Qwen Code",
            true,
            r"C:\Users\demo\.qwen\settings.json",
            "TPM 已接管",
        ),
    ];
    rows.into_iter()
        .map(
            |(cli_id, cli_label, installed, path, badge)| BatchCliProbe {
                cli_id,
                cli_label,
                installed,
                resolved_path: PathBuf::from(path),
                status_badge: badge.to_string(),
            },
        )
        .collect()
}

pub(crate) fn base_r10b_hookup_settings() -> SettingsState {
    let mut st = SettingsState {
        prefers_reduced_motion: true,
        plan_accounts: vec![PlanAccountConfig {
            account_id: "volc-demo".to_string(),
            provider: "volcengine".to_string(),
            region: "cn-beijing".to_string(),
            label: "火山方舟主力".to_string(),
            enabled: true,
            plan_scope: "coding_plan".to_string(),
            extra: BTreeMap::new(),
        }],
        hookup_cli: "claude".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_plan_account_id: Some("volc-demo".to_string()),
        hookup_plan_scope_override: "coding_plan".to_string(),
        hookup_api_mode: "anthropic_messages".to_string(),
        hookup_model: "ark-code-latest".to_string(),
        hookup_base_url: "https://ark.cn-beijing.volces.com/api/coding".to_string(),
        hookup_save_inference_key: true,
        hookup_key_row_collapsed: false,
        hookup_status_badge: "TPM 已接管".to_string(),
        ..SettingsState::default()
    };
    st.hookup_models_source = ModelListSource::LiveOnline;
    st.hookup_models_source_badge = ModelListSource::LiveOnline.badge_label();
    st.hookup_catalog_models = vec![CatalogModelEntry {
        id: "ark-code-latest".to_string(),
        label: "ark-code-latest".to_string(),
        lightweight: false,
        multiplier: Some(1.0),
    }];
    st.hookup_batch.apply_probes(synthetic_nine_probes());
    st.vault_status.hookup_key = SlotPresence {
        saved: true,
        masked_hint: Some("sk-a•••f2c".to_string()),
        error_zh: None,
    };
    st
}

pub(crate) fn showcase_r10b_hookup_settings() -> SettingsState {
    let mut st = base_r10b_hookup_settings();
    st.hookup_key_row_collapsed = true;
    st
}

pub(crate) fn base_r10b_account_settings() -> SettingsState {
    let mut st = SettingsState {
        prefers_reduced_motion: true,
        active_subtab: 0,
        plan_accounts: vec![PlanAccountConfig {
            account_id: "volc-demo".to_string(),
            provider: "volcengine".to_string(),
            region: "cn-beijing".to_string(),
            label: "火山方舟主力".to_string(),
            enabled: true,
            plan_scope: "coding_plan".to_string(),
            extra: BTreeMap::new(),
        }],
        selected_plan_idx: 0,
        acc_provider: "volcengine".to_string(),
        acc_region: "cn-beijing".to_string(),
        acc_plan_scope: "coding_plan".to_string(),
        acc_remark: "火山方舟主力".to_string(),
        ..SettingsState::default()
    };
    st.vault_status.plan_account = SlotPresence {
        saved: true,
        masked_hint: Some("sk-v•••8a9".to_string()),
        error_zh: None,
    };
    st.vault_status.plan_ak_hint = Some("AKLT•••4d1".to_string());
    st
}

#[allow(clippy::too_many_arguments)]
fn push_r10b_main(
    out: &mut Vec<SnapshotScene>,
    variant: &'static str,
    is_dark: bool,
    base: ViewState,
    tab: MainTab,
    w_dp: f64,
    h_dp: f64,
    scroll_y: f32,
    collapsed: bool,
    show_edit_placeholders: bool,
    make_settings: impl Fn() -> SettingsState + 'static,
) {
    let theme = if is_dark { "dark" } else { "light" };
    let id = format!("main/{variant}/{theme}/100pct");
    out.push(SnapshotScene {
        id,
        surface: "main",
        variant,
        theme,
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let mut st = base.clone();
            st.theme_pref = theme.to_string();
            let ov = OverviewTabState::default();
            let tk = TokensTabState::default();
            let mut hs = HistoryTabState::default();
            let se = make_settings();
            let sb = SidebarSnapshotOpts {
                user_collapsed: collapsed,
                rail_tooltip_item: None,
                focus_slot: None,
                hover_tooltip: None,
                show_edit_placeholders,
                ..SidebarSnapshotOpts::default()
            };
            let frame = render_main_window_snapshot_with_opts(
                MainSnapshotParams {
                    state: &st,
                    tab,
                    w_dp,
                    h_dp,
                    dpi_pct: 100,
                    scroll_y,
                    overview: &ov,
                    tokens: &tk,
                    history: &mut hs,
                    settings: &se,
                },
                sb,
                renderer,
            )?;
            Ok((w_dp, h_dp, frame))
        }),
    });
}

pub(crate) fn push_r10b_scenes(
    out: &mut Vec<SnapshotScene>,
    dark_base: ViewState,
    light_base: ViewState,
) {
    // 1-2: Plan-First 3-Zone 9-CLI grid (Dark + Light, 920×640, showcase preset).
    for (is_dark, base) in [(true, dark_base.clone()), (false, light_base.clone())] {
        push_r10b_main(
            out,
            "hookup_r10b_plan_first_9cli",
            is_dark,
            base,
            MainTab::Hookup,
            920.0,
            640.0,
            92.0,
            false,
            false,
            showcase_r10b_hookup_settings,
        );
    }

    // 3: Narrow Rail 1-column breakpoint (`640×340`, `content_w < 580dp`).
    push_r10b_main(
        out,
        "hookup_r10b_plan_first_9cli_rail",
        true,
        dark_base.clone(),
        MainTab::Hookup,
        640.0,
        340.0,
        320.0,
        true,
        true,
        base_r10b_hookup_settings,
    );

    // 4: `D-49` ZCode running hard-block banner + soft amber card border (Dark).
    push_r10b_main(
        out,
        "hookup_r10b_zcode_running_block",
        true,
        dark_base.clone(),
        MainTab::Hookup,
        920.0,
        640.0,
        290.0,
        false,
        true,
        || {
            let mut st = base_r10b_hookup_settings();
            st.hookup_batch.zcode_running = true;
            st
        },
    );

    // 5: Inline `"微调/还原"` drawer expanded on `zcode` (Light, verifies no `env_key`).
    push_r10b_main(
        out,
        "hookup_r10b_drawer_override",
        false,
        light_base.clone(),
        MainTab::Hookup,
        920.0,
        640.0,
        310.0,
        false,
        true,
        || {
            let mut st = base_r10b_hookup_settings();
            st.hookup_cli = "zcode".to_string();
            st.hookup_batch.expanded_drawer_cli = Some("zcode".to_string());
            st.hookup_batch.cli_overrides.insert(
                "zcode".to_string(),
                CliDrawerOverride {
                    model_override: Some("doubao-seed-code".to_string()),
                    api_mode: Some("openai-chat-completions".to_string()),
                    ..CliDrawerOverride::default()
                },
            );
            st
        },
    );

    // 6-7: `D-51` Account subtab zero-prefill Vault `"已保存"` badge + masked tail + `"清除密钥"`.
    for (is_dark, base) in [(false, light_base), (true, dark_base.clone())] {
        push_r10b_main(
            out,
            "settings_r10b_vault_saved_mask",
            is_dark,
            base,
            MainTab::Settings,
            920.0,
            640.0,
            0.0,
            false,
            true,
            base_r10b_account_settings,
        );
    }

    // 8: `D-51` Hookup Zone 1 default-ON save checkbox + MiMo hint + inline 2-step clear confirm.
    push_r10b_main(
        out,
        "hookup_r10b_vault_clear_confirm",
        true,
        dark_base,
        MainTab::Hookup,
        920.0,
        640.0,
        0.0,
        false,
        true,
        || {
            let mut st = base_r10b_hookup_settings();
            st.plan_accounts = vec![PlanAccountConfig {
                account_id: "mimo-demo".to_string(),
                provider: "xiaomi_mimo".to_string(),
                region: "cn".to_string(),
                label: "小米 MiMo 套餐".to_string(),
                enabled: true,
                plan_scope: "token_plan".to_string(),
                extra: BTreeMap::new(),
            }];
            st.hookup_plan_account_id = Some("mimo-demo".to_string());
            st.hookup_provider = "xiaomi_mimo".to_string();
            st.hookup_plan_scope_override = "token_plan".to_string();
            st.hookup_model = "mimo-v2-flash".to_string();
            st.hookup_base_url = "https://token-plan-cn.xiaomimimo.com/anthropic".to_string();
            st.hookup_catalog_models = vec![CatalogModelEntry {
                id: "mimo-v2-flash".to_string(),
                label: "mimo-v2-flash".to_string(),
                lightweight: false,
                multiplier: Some(1.0),
            }];
            st.vault_status.hookup_key = SlotPresence {
                saved: true,
                masked_hint: Some("tp-m•••9e2".to_string()),
                error_zh: None,
            };
            st.vault_status
                .arm_clear(ClearSecretTarget::HookupPlanInference {
                    provider: "xiaomi_mimo".to_string(),
                    account_id: Some("mimo-demo".to_string()),
                    scope_slug: "token_plan".to_string(),
                    account_plan_scope: "token_plan".to_string(),
                });
            st
        },
    );
}
