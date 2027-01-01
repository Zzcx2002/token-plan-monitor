#![forbid(unsafe_code)]

//! Wave H2 Stage 2 diff-only Windows preview PNG exporter (`#2..#6`, zero real credentials).
//! Preview `#1` (`h2_eglass_icon_tray_surface.png`) is generated separately in C2.

use std::fs;
use std::path::PathBuf;

use rust_decimal::Decimal;

use crate::main_window::settings::SettingsState;
use crate::main_window::snapshot_hooks::{
    render_main_window_snapshot, render_main_window_snapshot_with_opts, MainSnapshotParams,
    SidebarSnapshotOpts,
};
use crate::main_window::tab_history::HistoryTabState;
use crate::main_window::tab_overview::OverviewTabState;
use crate::main_window::tab_tokens::TokensTabState;
use crate::state::{PlanAccountView, ViewState, WindowQuotaView};
use crate::state_dashboard::{DashboardDensity, PaletteId};
use crate::state_m3::MainTab;
use crate::surfaces::snapshot_hooks::RawSurfaceFrame;
use crate::surfaces::SharedRenderer;
use crate::ui_snapshot::{bgra_to_rgba, ensure_outside_git_repo, resolve_abs_path, write_png};
use crate::ui_snapshot_scenes_r11::r11_rich_state;

#[path = "ui_snapshot_scenes_h2_hc.rs"]
mod hc;

/// Export the 5 Wave H2 C3 diff-only Windows PNG previews (`#2..#6`) into `out_dir`.
pub(crate) fn run_export_h2_previews(out_dir: PathBuf) -> Result<(), String> {
    let resolved = resolve_abs_path(&out_dir)?;
    ensure_outside_git_repo(&resolved)?;
    fs::create_dir_all(&resolved)
        .map_err(|e| format!("failed to create {}: {e}", resolved.display()))?;

    let renderer = SharedRenderer::new();
    let dark_base = crate::ui_snapshot_scenes::synthetic_state(true);
    let light_base = crate::ui_snapshot_scenes::synthetic_state(false);

    let jobs: Vec<(&str, RawSurfaceFrame)> = vec![
        (
            "h2_overview_metered_plan_error_dark.png",
            scene_overview_metered_plan_error_dark(&dark_base, &renderer)?,
        ),
        (
            "h2_tokens_bento_usd_light.png",
            scene_tokens_bento_usd_light(&light_base, &renderer)?,
        ),
        (
            "h2_settings_narrow_640_prefs_light.png",
            scene_settings_narrow_640_prefs_light(&light_base, &renderer)?,
        ),
        (
            "h2_hc_light_controls_and_pills.png",
            hc::scene_hc_light_controls_and_pills(&renderer)?,
        ),
        (
            "h2_hc_dark_nonmain_surfaces.png",
            hc::scene_hc_dark_nonmain_surfaces(&dark_base, &renderer)?,
        ),
    ];

    for (name, frame) in jobs {
        let rgba = bgra_to_rgba(&frame);
        let path: PathBuf = resolved.join(name);
        let bytes = write_png(&path, frame.width, frame.height, &rgba)?;
        println!(
            "h2-preview exported {} ({}x{}, {} B)",
            path.display(),
            frame.width,
            frame.height,
            bytes
        );
    }
    Ok(())
}

fn scene_overview_metered_plan_error_dark(
    dark_base: &ViewState,
    renderer: &SharedRenderer,
) -> Result<RawSurfaceFrame, String> {
    let mut st = r11_rich_state(dark_base, true, PaletteId::Blue, DashboardDensity::Bento);
    st.accounts = vec![
        PlanAccountView {
            id: "h2-err-plan".to_string(),
            name: "Volcengine Coding".to_string(),
            brand_id: "volcengine".to_string(),
            tone: "error".to_string(),
            windows: vec![WindowQuotaView {
                label: "5h".to_string(),
                used_percent: 62.0,
                threshold_percent: 90.0,
                tone: "normal".to_string(),
                reset_label: "02:18 后重置".to_string(),
                risk: String::new(),
                quota: None,
                used: None,
                burn_rate_pct_per_hour: None,
                eta_seconds: None,
                time_progress: Some(0.45),
            }],
            last_error: Some("鉴权失败：密钥已过期（HTTP 401）".to_string()),
            is_stale: false,
            stale_hint: None,
            updated_hint: Some("12-30 14:32".to_string()),
            plan_name: Some("Coding Plan".to_string()),
            plan_tier: Some("Pro".to_string()),
            plan_tier_source: None,
        },
        PlanAccountView {
            id: "h2-tight-plan".to_string(),
            name: "Bailian Coding".to_string(),
            brand_id: "bailian".to_string(),
            tone: "warning".to_string(),
            windows: vec![WindowQuotaView {
                label: "5h".to_string(),
                used_percent: 95.0,
                threshold_percent: 90.0,
                tone: "warning".to_string(),
                reset_label: "00:42 后重置".to_string(),
                risk: "余量偏紧".to_string(),
                quota: None,
                used: None,
                burn_rate_pct_per_hour: None,
                eta_seconds: None,
                time_progress: Some(0.86),
            }],
            last_error: None,
            is_stale: false,
            stale_hint: None,
            updated_hint: Some("12-30 14:32".to_string()),
            plan_name: Some("Coding Plan".to_string()),
            plan_tier: Some("Plus".to_string()),
            plan_tier_source: None,
        },
    ];
    let ov = OverviewTabState {
        metered_expanded: true,
        ..OverviewTabState::default()
    };
    let tk = TokensTabState::default();
    let mut hs = HistoryTabState::default();
    let set = SettingsState {
        prefers_reduced_motion: true,
        ..SettingsState::default()
    };
    render_main_window_snapshot(
        MainSnapshotParams {
            state: &st,
            tab: MainTab::Overview,
            w_dp: 960.0,
            h_dp: 720.0,
            dpi_pct: 100,
            scroll_y: 0.0,
            overview: &ov,
            tokens: &tk,
            history: &mut hs,
            settings: &set,
        },
        renderer,
    )
}

fn scene_tokens_bento_usd_light(
    light_base: &ViewState,
    renderer: &SharedRenderer,
) -> Result<RawSurfaceFrame, String> {
    let mut st = r11_rich_state(light_base, false, PaletteId::Blue, DashboardDensity::Bento);
    st.metered.currency_symbol = "¥".to_string();
    st.metered.usd_to_cny_rate = Some(Decimal::from(7));
    let ov = OverviewTabState::default();
    let tk_default = TokensTabState::default();
    let (hm_lines, header_bottom) = st
        .m3
        .as_ref()
        .and_then(|m| {
            let shown = tk_default
                .filtered_models_for_stats(&m.token_stats)
                .len()
                .min(4);
            let cell = m
                .dashboard
                .heatmap
                .iter()
                .rev()
                .find(|c| c.total_tokens > 0 && c.ymd.0 > 0)?;
            let date_lbl = format!("{:04}-{:02}-{:02}", cell.ymd.0, cell.ymd.1, cell.ymd.2);
            let cost_v = if cell.cost_f64.is_finite() {
                cell.cost_f64
            } else {
                0.0
            };
            let cost_str =
                crate::main_window::tab_tokens::chart_axis::format_display_cost_with_rate(
                    Decimal::from_f64_retain(cost_v).unwrap_or_default(),
                    "¥",
                    true,
                    false,
                    st.metered.usd_to_cny_rate,
                );
            let lines = vec![
                date_lbl,
                format!(
                    "Token {} · 花费 {cost_str}",
                    crate::main_window::controls::format_tokens_compact(cell.total_tokens)
                ),
                format!("请求数 {} 次", cell.requests),
            ];
            Some((lines, 662.0 + 27.0 * shown as f32))
        })
        .unwrap_or_else(|| (vec!["2026-12-30".to_string()], 770.0));
    let hm_idx = st
        .m3
        .as_ref()
        .and_then(|m| {
            m.dashboard
                .heatmap
                .iter()
                .enumerate()
                .rev()
                .find(|(_, c)| c.total_tokens > 0 && c.ymd.0 > 0)
                .map(|(i, _)| i)
        })
        .unwrap_or(0);
    let tk = TokensTabState {
        currency_usd: true,
        heatmap_expanded: true,
        hover_heatmap_idx: Some(hm_idx),
        ..TokensTabState::default()
    };
    let mut hs = HistoryTabState::default();
    let set = SettingsState {
        prefers_reduced_motion: true,
        ..SettingsState::default()
    };
    let (ax, ay) =
        crate::main_window::bento_heatmap::heatmap_tooltip_anchor_above(228.0, header_bottom);
    let opts = SidebarSnapshotOpts {
        hover_tooltip: Some((hm_lines, ax, ay)),
        ..SidebarSnapshotOpts::default()
    };
    render_main_window_snapshot_with_opts(
        MainSnapshotParams {
            state: &st,
            tab: MainTab::Tokens,
            w_dp: 1120.0,
            h_dp: 1080.0,
            dpi_pct: 100,
            scroll_y: 0.0,
            overview: &ov,
            tokens: &tk,
            history: &mut hs,
            settings: &set,
        },
        opts,
        renderer,
    )
}

fn scene_settings_narrow_640_prefs_light(
    light_base: &ViewState,
    renderer: &SharedRenderer,
) -> Result<RawSurfaceFrame, String> {
    let st = r11_rich_state(light_base, false, PaletteId::Blue, DashboardDensity::Bento);
    let ov = OverviewTabState::default();
    let tk = TokensTabState::default();
    let mut hs = HistoryTabState::default();
    let set = SettingsState {
        prefers_reduced_motion: true,
        active_subtab: 2,
        ..SettingsState::default()
    };
    render_main_window_snapshot(
        MainSnapshotParams {
            state: &st,
            tab: MainTab::Settings,
            w_dp: 640.0,
            h_dp: 720.0,
            dpi_pct: 100,
            scroll_y: 0.0,
            overview: &ov,
            tokens: &tk,
            history: &mut hs,
            settings: &set,
        },
        renderer,
    )
}
