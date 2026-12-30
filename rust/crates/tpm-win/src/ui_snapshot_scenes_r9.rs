#![forbid(unsafe_code)]

//! Wave R9 10 new UI snapshot scenes (Light + Dark, expanding baseline `81 -> 91`):
//! - `#82/#83` `r9_sidebar_expanded_overview` (`920x640dp @ 100%`)
//! - `#84/#85` `r9_sidebar_rail_tokens` (`760x620dp @ 100%`)
//! - `#86/#87` `r9_sidebar_hookup_minw` (`640x620dp @ 100%`)
//! - `#88/#89` `r9_sidebar_expanded_hookup_150pct` (`920x640dp @ 150%`)
//! - `#90/#91` `r9_sidebar_focus_ring_settled` (`920x640dp @ 100%`)

use std::collections::BTreeMap;
use std::path::PathBuf;

use tpm_core::hookup::catalog_parse::{CatalogModelEntry, ModelListSource};
use tpm_core::schema::config::PlanAccountConfig;

use crate::main_window::settings::hookup_batch_state::BatchCliProbe;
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

fn synthetic_r9_probes() -> Vec<BatchCliProbe> {
    vec![
        BatchCliProbe {
            cli_id: "claude",
            cli_label: "Claude Code",
            installed: true,
            resolved_path: PathBuf::from("C:\\Users\\demo\\.claude\\settings.json"),
            status_badge: "TPM 已接管".to_string(),
        },
        BatchCliProbe {
            cli_id: "codex",
            cli_label: "Codex",
            installed: true,
            resolved_path: PathBuf::from("C:\\Users\\demo\\.codex\\config.toml"),
            status_badge: "原生默认".to_string(),
        },
        BatchCliProbe {
            cli_id: "hermes",
            cli_label: "Hermes",
            installed: true,
            resolved_path: PathBuf::from("C:\\Users\\demo\\AppData\\Local\\hermes\\config.yaml"),
            status_badge: "已检测到配置".to_string(),
        },
        BatchCliProbe {
            cli_id: "openclaw",
            cli_label: "OpenClaw",
            installed: false,
            resolved_path: PathBuf::from("C:\\Users\\demo\\.openclaw\\openclaw.json"),
            status_badge: "未安装".to_string(),
        },
        BatchCliProbe {
            cli_id: "opencode",
            cli_label: "OpenCode",
            installed: false,
            resolved_path: PathBuf::from("C:\\Users\\demo\\.config\\opencode\\opencode.json"),
            status_badge: "未安装".to_string(),
        },
    ]
}

fn base_r9_hookup_settings() -> SettingsState {
    let mut st = SettingsState {
        prefers_reduced_motion: true,
        plan_accounts: vec![PlanAccountConfig {
            account_id: "volc-demo".to_string(),
            provider: "volcengine".to_string(),
            region: "cn-beijing".to_string(),
            label: "火山方舟".to_string(),
            enabled: true,
            plan_scope: "coding_plan".to_string(),
            extra: BTreeMap::new(),
        }],
        hookup_cli: "claude".to_string(),
        hookup_provider: "volcengine".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_plan_account_id: Some("volc-demo".to_string()),
        hookup_plan_scope_override: "coding_plan".to_string(),
        hookup_model: "ark-code-latest".to_string(),
        hookup_base_url: "https://ark.cn-beijing.volces.com/api/coding/v3".to_string(),
        hookup_status_badge: "TPM 已接管".to_string(),
        hookup_save_inference_key: true,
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
    st.hookup_batch.apply_probes(synthetic_r9_probes());
    st
}

#[allow(clippy::too_many_arguments)]
fn push_r9_scene(
    out: &mut Vec<SnapshotScene>,
    variant: &'static str,
    is_dark: bool,
    base: ViewState,
    tab: MainTab,
    w_dp: f64,
    h_dp: f64,
    dpi_pct: u32,
    scroll_y: f32,
    opts: SidebarSnapshotOpts,
    build_settings: impl FnOnce() -> SettingsState + 'static,
) {
    let theme = if is_dark { "dark" } else { "light" };
    out.push(SnapshotScene {
        id: format!("main/{variant}/{theme}/{dpi_pct}pct"),
        surface: "main",
        variant,
        theme,
        dpi_pct,
        render: Box::new(move |renderer| {
            let ov = OverviewTabState::default();
            let tk = TokensTabState::default();
            let mut ht = HistoryTabState::default();
            let cfg = build_settings();
            let frame = render_main_window_snapshot_with_opts(
                MainSnapshotParams {
                    state: &base,
                    tab,
                    w_dp,
                    h_dp,
                    dpi_pct,
                    scroll_y,
                    overview: &ov,
                    tokens: &tk,
                    history: &mut ht,
                    settings: &cfg,
                },
                opts,
                renderer,
            )?;
            Ok((w_dp, h_dp, frame))
        }),
    });
}

/// Register the 10 Wave R9 scenes (`81 -> 91`).
pub(crate) fn push_r9_scenes(
    out: &mut Vec<SnapshotScene>,
    dark_base: ViewState,
    light_base: ViewState,
) {
    for (base, is_dark) in [(light_base.clone(), false), (dark_base.clone(), true)] {
        // #82/#83: expanded 184dp sidebar + 24px optical-16 Obsidian Gauge + footer controls.
        push_r9_scene(
            out,
            "r9_sidebar_expanded_overview",
            is_dark,
            base.clone(),
            MainTab::Overview,
            920.0,
            640.0,
            100,
            0.0,
            SidebarSnapshotOpts::default(),
            SettingsState::default,
        );
        // #84/#85: auto-collapsed 56dp Rail (<800dp) + settled Rail Tooltip + 4-col Tokens KPI.
        push_r9_scene(
            out,
            "r9_sidebar_rail_tokens",
            is_dark,
            base.clone(),
            MainTab::Tokens,
            760.0,
            620.0,
            100,
            0.0,
            SidebarSnapshotOpts {
                user_collapsed: false,
                rail_tooltip_item: Some(3),
                focus_slot: None,
                hover_tooltip: None,
                ..SidebarSnapshotOpts::default()
            },
            SettingsState::default,
        );
        // #86/#87: min-width MainTab::Hookup + 56dp Rail + unclipped 5-CLI bar + clip_top=32dp.
        push_r9_scene(
            out,
            "r9_sidebar_hookup_minw",
            is_dark,
            base.clone(),
            MainTab::Hookup,
            640.0,
            620.0,
            100,
            0.0,
            SidebarSnapshotOpts::default(),
            base_r9_hookup_settings,
        );
        // #88/#89: expanded 184dp + 150% DPI master 36px Obsidian Gauge + 5-CLI + 16dp checkboxes.
        push_r9_scene(
            out,
            "r9_sidebar_expanded_hookup_150pct",
            is_dark,
            base.clone(),
            MainTab::Hookup,
            920.0,
            640.0,
            150,
            0.0,
            SidebarSnapshotOpts::default(),
            base_r9_hookup_settings,
        );
        // #90/#91: 2px keyboard focus ring on slot 3 ("Agent 接入") + 0ms settled state.
        push_r9_scene(
            out,
            "r9_sidebar_focus_ring_settled",
            is_dark,
            base,
            MainTab::Overview,
            920.0,
            640.0,
            100,
            0.0,
            SidebarSnapshotOpts {
                user_collapsed: false,
                rail_tooltip_item: None,
                focus_slot: Some(3),
                hover_tooltip: None,
                ..SidebarSnapshotOpts::default()
            },
            SettingsState::default,
        );
    }
    crate::ui_snapshot_scenes_r10::push_r10_scenes(out, dark_base, light_base);
}
