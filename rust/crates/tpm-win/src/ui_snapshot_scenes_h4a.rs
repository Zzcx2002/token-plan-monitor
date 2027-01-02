#![forbid(unsafe_code)]

//! Wave H4-A Commit 4a diff-only Windows preview PNG exporter (exact 2 PNGs, zero real credentials).

use std::fs;
use std::path::PathBuf;

use rust_decimal::Decimal;

use crate::main_window::chrome;
use crate::main_window::controls::{format_tokens_compact, push_text};
use crate::main_window::settings::components::{draw_badge_pill, BadgeTone};
use crate::main_window::settings::SettingsState;
use crate::main_window::snapshot_hooks::{
    render_main_window_snapshot, render_main_window_snapshot_with_opts, MainSnapshotParams,
    SidebarSnapshotOpts,
};
use crate::main_window::tab_history::HistoryTabState;
use crate::main_window::tab_overview::OverviewTabState;
use crate::main_window::tab_tokens::TokensTabState;
use crate::render::canvas::{fill_rounded_rect, stroke_rounded_rect};
use crate::render::palette_presets::{resolve_palette_preset, PaletteFrameGuard};
use crate::render::surface_tokens::{rgba_color, SoftMainTokens};
use crate::state::ViewState;
use crate::state_dashboard::{DashboardDensity, PaletteId};
use crate::state_m3::MainTab;
use crate::surfaces::snapshot_hooks::{extract_frame, RawSurfaceFrame};
use crate::surfaces::{dib_pixmap_mut, fill_active_rect, hex_rgb, SharedRenderer, SurfaceBacking};
use crate::ui_snapshot::{bgra_to_rgba, ensure_outside_git_repo, resolve_abs_path, write_png};
use crate::ui_snapshot_scenes_h3::scene_overview_plan_critical_and_status_ok_dark;
use crate::ui_snapshot_scenes_h3_strips::stack_frames_vertically;
use crate::ui_snapshot_scenes_r11::r11_rich_state;
use crate::win32_sys::dwrite::TextRole;

/// Export the exact 2 Wave H4-A C4a diff-only Windows PNG previews into `out_dir`.
pub(crate) fn run_export_h4a_previews(out_dir: PathBuf) -> Result<(), String> {
    let resolved = resolve_abs_path(&out_dir)?;
    ensure_outside_git_repo(&resolved)?;
    fs::create_dir_all(&resolved)
        .map_err(|e| format!("failed to create {}: {e}", resolved.display()))?;
    let renderer = SharedRenderer::new();
    let dark_base = crate::ui_snapshot_scenes::synthetic_state(true);
    let jobs = build_h4a_jobs(&dark_base, &renderer)?;
    for (name, frame) in jobs {
        let rgba = bgra_to_rgba(&frame);
        let path = resolved.join(name);
        let bytes = write_png(&path, frame.width, frame.height, &rgba)?;
        println!(
            "h4a-preview exported {} ({}x{}, {} B)",
            path.display(),
            frame.width,
            frame.height,
            bytes
        );
    }
    Ok(())
}

fn build_h4a_jobs(
    dark_base: &ViewState,
    renderer: &SharedRenderer,
) -> Result<Vec<(&'static str, RawSurfaceFrame)>, String> {
    Ok(vec![
        (
            "h4a_win_overview_r01_fixture_and_polish_dark.png",
            scene_h4a_overview_and_status_ok_dark(dark_base, renderer)?,
        ),
        (
            "h4a_win_tokens_settings_polish_dark.png",
            scene_h4a_tokens_and_settings_dark(dark_base, renderer)?,
        ),
    ])
}

fn render_selected_row_status_ok_strip(
    width_px: u32,
    renderer: &SharedRenderer,
) -> Result<RawSurfaceFrame, String> {
    let (h, scale) = (92u32, 1.0f32);
    let _g = PaletteFrameGuard::enter(PaletteId::Blue);
    let pal = resolve_palette_preset(true, PaletteId::Blue);
    let soft = SoftMainTokens::resolve(true);
    let mut backing = SurfaceBacking::new();
    let dib = backing.ensure_dib(width_px, h)?;
    let mut pm = dib_pixmap_mut(dib)?;
    fill_active_rect(&mut pm, width_px, h, hex_rgb(pal.surface));
    let mut texts = Vec::new();
    push_text(
        &mut texts,
        "选中账号行 status_ok 徽标对照（深海军蓝 #1E2C3F 上的 #183B28 底 + #34A86B 描边 · F-07）",
        20.0,
        10.0,
        width_px as f32 - 40.0,
        16.0,
        TextRole::BodyBold,
        12.0,
        pal.text_secondary,
    );
    let row_x = 20.0_f32;
    let row_y = 34.0_f32;
    let row_w = width_px as f32 - 40.0;
    let row_h = 46.0_f32;
    fill_rounded_rect(
        &mut pm,
        row_x,
        row_y,
        row_w,
        row_h,
        12.0,
        rgba_color(soft.selected_acc_bg),
    );
    stroke_rounded_rect(
        &mut pm,
        row_x,
        row_y,
        row_w,
        row_h,
        12.0,
        1.0,
        rgba_color(soft.selected_acc_border),
    );
    push_text(
        &mut texts,
        "Volcengine Coding",
        row_x + 16.0,
        row_y + 7.0,
        320.0,
        18.0,
        TextRole::BodyBold,
        13.0,
        pal.text,
    );
    push_text(
        &mut texts,
        "火山方舟 · 北京",
        row_x + 16.0,
        row_y + 25.0,
        320.0,
        14.0,
        TextRole::Body,
        11.0,
        pal.muted,
    );
    let _ = draw_badge_pill(
        &mut pm,
        &mut texts,
        row_x + row_w - 80.0,
        row_y + 12.0,
        "已启用",
        BadgeTone::Success,
        scale,
        pal,
    );
    let _ = pm;
    dib.swizzle_rgba_to_bgra_in_place();
    chrome::draw_main_texts(dib, &texts, renderer.dwrite.as_ref(), scale);
    extract_frame(&backing, true)
}

fn scene_h4a_overview_and_status_ok_dark(
    dark_base: &ViewState,
    renderer: &SharedRenderer,
) -> Result<RawSurfaceFrame, String> {
    let top = scene_overview_plan_critical_and_status_ok_dark(dark_base, renderer)?;
    let strip = render_selected_row_status_ok_strip(top.width, renderer)?;
    stack_frames_vertically(top, strip)
}

fn scene_h4a_tokens_and_settings_dark(
    dark_base: &ViewState,
    renderer: &SharedRenderer,
) -> Result<RawSurfaceFrame, String> {
    let mut st = r11_rich_state(dark_base, true, PaletteId::Blue, DashboardDensity::Bento);
    st.metered.currency_symbol = "¥".to_string();
    st.metered.usd_to_cny_rate = Some(Decimal::from(7));
    let (hm_idx, hm_lines) = st
        .m3
        .as_ref()
        .and_then(|m| {
            let (i, cell) = m
                .dashboard
                .heatmap
                .iter()
                .enumerate()
                .rev()
                .find(|(_, c)| c.total_tokens > 0 && c.ymd.0 > 0)?;
            let lines = vec![
                format!("{:04}-{:02}-{:02}", cell.ymd.0, cell.ymd.1, cell.ymd.2),
                format!("Token {}", format_tokens_compact(cell.total_tokens)),
                format!("请求数 {} 次", cell.requests),
            ];
            Some((i, lines))
        })
        .unwrap_or((77, vec!["2026-12-29".to_string()]));
    let ov = OverviewTabState::default();
    let tk = TokensTabState {
        currency_usd: true,
        heatmap_expanded: true,
        hover_heatmap_idx: Some(hm_idx),
        ..TokensTabState::default()
    };
    let mut hs = HistoryTabState::default();
    let set_empty = SettingsState {
        prefers_reduced_motion: true,
        ..SettingsState::default()
    };
    let tokens_frame = render_main_window_snapshot_with_opts(
        MainSnapshotParams {
            state: &st,
            tab: MainTab::Tokens,
            w_dp: 960.0,
            h_dp: 1080.0,
            dpi_pct: 100,
            scroll_y: 0.0,
            overview: &ov,
            tokens: &tk,
            history: &mut hs,
            settings: &set_empty,
        },
        SidebarSnapshotOpts {
            hover_heatmap_tooltip: Some(hm_lines),
            ..SidebarSnapshotOpts::default()
        },
        renderer,
    )?;

    let mut set_adv = SettingsState {
        prefers_reduced_motion: true,
        active_subtab: 0,
        plan_accounts: vec![tpm_core::schema::config::PlanAccountConfig {
            account_id: "h4a-acc-1".to_string(),
            provider: "volcengine".to_string(),
            region: "cn-beijing".to_string(),
            label: "Volcengine Coding".to_string(),
            enabled: true,
            plan_scope: "coding_plan".to_string(),
            extra: Default::default(),
        }],
        acc_provider: "volcengine".to_string(),
        acc_base_url: String::new(),
        acc_plan_scope: "coding_plan".to_string(),
        acc_poll_interval: "60".to_string(),
        acc_alert_threshold: "20".to_string(),
        ..SettingsState::default()
    };
    set_adv
        .expanded_sections
        .insert("account:advanced".to_string());
    let settings_frame = render_main_window_snapshot(
        MainSnapshotParams {
            state: &st,
            tab: MainTab::Settings,
            w_dp: 960.0,
            h_dp: 420.0,
            dpi_pct: 100,
            scroll_y: 250.0,
            overview: &ov,
            tokens: &tk,
            history: &mut hs,
            settings: &set_adv,
        },
        renderer,
    )?;
    stack_frames_vertically(tokens_frame, settings_frame)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn both_h4a_preview_scenes_render_opaque_non_empty() -> Result<(), String> {
        let _guard = crate::win32_sys::metrics::lock_gui_metrics_test();
        let renderer = SharedRenderer::new();
        let dark = crate::ui_snapshot_scenes::synthetic_state(true);
        let jobs = build_h4a_jobs(&dark, &renderer)?;
        assert_eq!(jobs.len(), 2);
        for (name, frame) in jobs {
            assert!(
                frame.width > 100 && frame.height > 100 && frame.opaque && !frame.bgra.is_empty(),
                "{name}"
            );
            assert!(
                frame.bgra.as_chunks::<4>().0.iter().all(|px| px[3] == 255),
                "{name} has non-opaque pixel"
            );
        }
        Ok(())
    }
}
