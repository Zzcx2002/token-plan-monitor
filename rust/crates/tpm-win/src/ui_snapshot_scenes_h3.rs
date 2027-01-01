#![forbid(unsafe_code)]

//! Wave H3 Stage 2 diff-only Windows preview PNG exporter (5 PNGs, zero real credentials).

use std::fs;
use std::path::PathBuf;

use rust_decimal::Decimal;

use crate::main_window::chrome;
use crate::main_window::controls::{format_tokens_compact, push_text, HitAction};
use crate::main_window::render_ctx::RenderCtx;
use crate::main_window::settings::components::{
    draw_collapsible_header, draw_vault_edit_field, BadgeTone, VaultEditMeta,
};
use crate::main_window::settings::{
    page_hookup_banners::metered_key_placeholder, SettingsState, EDIT_ACC_INTERVAL,
};
use crate::main_window::snapshot_hooks::{
    draw_edit_placeholders, render_main_window_snapshot, render_main_window_snapshot_with_opts,
    MainSnapshotParams, SidebarSnapshotOpts,
};
use crate::main_window::tab_history::HistoryTabState;
use crate::main_window::tab_overview::OverviewTabState;
use crate::main_window::tab_tokens::TokensTabState;
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::render::palette_presets::{resolve_palette_preset, PaletteFrameGuard};
use crate::render::surface_tokens::{rgba_color, SoftMainTokens};
use crate::state::{PlanAccountView, ViewState, WindowQuotaView};
use crate::state_dashboard::{DashboardDensity, PaletteId};
use crate::state_m3::MainTab;
use crate::surfaces::snapshot_hooks::{render_card_snapshot, RawSurfaceFrame};
use crate::surfaces::{dib_pixmap_mut, fill_active_rect, hex_rgb, SharedRenderer, SurfaceBacking};
use crate::ui_snapshot::{bgra_to_rgba, ensure_outside_git_repo, resolve_abs_path, write_png};
use crate::ui_snapshot_scenes_h3_strips::{
    render_empty_hero_strip, render_narrow_sort_and_heatmap_strip,
    render_settings_button_states_strip, stack_frames_vertically,
};
use crate::ui_snapshot_scenes_r11::r11_rich_state;
use crate::win32_sys::dwrite::TextRole;

/// Export the 5 mandatory Wave H3 C2 diff-only Windows PNG previews into `out_dir`.
pub(crate) fn run_export_h3_previews(out_dir: PathBuf) -> Result<(), String> {
    let resolved = resolve_abs_path(&out_dir)?;
    ensure_outside_git_repo(&resolved)?;
    fs::create_dir_all(&resolved)
        .map_err(|e| format!("failed to create {}: {e}", resolved.display()))?;
    let renderer = SharedRenderer::new();
    let dark_base = crate::ui_snapshot_scenes::synthetic_state(true);
    let light_base = crate::ui_snapshot_scenes::synthetic_state(false);
    let jobs = build_h3_jobs(&dark_base, &light_base, &renderer)?;
    for (name, frame) in jobs {
        let rgba = bgra_to_rgba(&frame);
        let path = resolved.join(name);
        let bytes = write_png(&path, frame.width, frame.height, &rgba)?;
        println!(
            "h3-preview exported {} ({}x{}, {} B)",
            path.display(),
            frame.width,
            frame.height,
            bytes
        );
    }
    Ok(())
}

fn build_h3_jobs(
    dark_base: &ViewState,
    light_base: &ViewState,
    renderer: &SharedRenderer,
) -> Result<Vec<(&'static str, RawSurfaceFrame)>, String> {
    Ok(vec![
        (
            "h3_win_overview_plan_critical_and_status_ok_dark.png",
            scene_overview_plan_critical_and_status_ok_dark(dark_base, renderer)?,
        ),
        (
            "h3_win_desktop_card_unconfigured_and_hover_light.png",
            scene_desktop_card_unconfigured_and_hover_light(light_base, renderer)?,
        ),
        (
            "h3_win_hc_light_well_and_placeholders.png",
            scene_hc_light_well_and_placeholders(renderer)?,
        ),
        (
            "h3_win_tokens_heatmap_tooltip_narrow_light.png",
            scene_tokens_heatmap_tooltip_narrow_light(light_base, renderer)?,
        ),
        (
            "h3_win_settings_dpi_focus_and_fit_dark.png",
            scene_settings_dpi_focus_and_fit_dark(dark_base, renderer)?,
        ),
    ])
}

fn scene_overview_plan_critical_and_status_ok_dark(
    dark_base: &ViewState,
    renderer: &SharedRenderer,
) -> Result<RawSurfaceFrame, String> {
    let mut st = r11_rich_state(dark_base, true, PaletteId::Blue, DashboardDensity::Bento);
    st.accounts = vec![
        PlanAccountView {
            id: "h3-ok-plan".to_string(),
            name: "Volcengine Coding".to_string(),
            brand_id: "volcengine".to_string(),
            tone: "normal".to_string(),
            windows: vec![WindowQuotaView {
                label: "5h".to_string(),
                used_percent: 24.0,
                threshold_percent: 20.0,
                tone: "normal".to_string(),
                reset_label: "03:15 后重置".to_string(),
                risk: String::new(),
                quota: None,
                used: None,
                burn_rate_pct_per_hour: None,
                eta_seconds: None,
                time_progress: Some(0.35),
            }],
            last_error: None,
            is_stale: false,
            stale_hint: None,
            updated_hint: Some("12-30 14:32".to_string()),
            plan_name: Some("Coding Plan".to_string()),
            plan_tier: Some("Pro".to_string()),
            plan_tier_source: None,
        },
        PlanAccountView {
            id: "h3-crit-plan".to_string(),
            name: "Bailian Coding".to_string(),
            brand_id: "bailian".to_string(),
            tone: "warning".to_string(),
            windows: vec![WindowQuotaView {
                label: "5h".to_string(),
                used_percent: 95.0,
                threshold_percent: 20.0,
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
    if let Some(m3) = st.m3.as_mut() {
        std::sync::Arc::make_mut(m3)
            .dashboard
            .hero
            .nearest_reset_label = "00:42 后重置".to_string();
    }
    let ov = OverviewTabState::default();
    let tk = TokensTabState::default();
    let mut hs = HistoryTabState::default();
    let set = SettingsState {
        prefers_reduced_motion: true,
        ..SettingsState::default()
    };
    let main_frame = render_main_window_snapshot(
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
    )?;
    let empty_strip = render_empty_hero_strip(dark_base, main_frame.width, renderer)?;
    stack_frames_vertically(main_frame, empty_strip)
}

fn scene_desktop_card_unconfigured_and_hover_light(
    light_base: &ViewState,
    renderer: &SharedRenderer,
) -> Result<RawSurfaceFrame, String> {
    let mut empty = r11_rich_state(light_base, false, PaletteId::Blue, DashboardDensity::Bento);
    empty.theme_pref = "light".to_string();
    empty.accounts.clear();
    empty.agents.clear();
    empty.is_refreshing = false;
    render_card_snapshot(&empty, renderer, 340.0, 148.0, 100)
}

fn scene_hc_light_well_and_placeholders(
    renderer: &SharedRenderer,
) -> Result<RawSurfaceFrame, String> {
    let (w, h, scale) = (960u32, 640u32, 1.0f32);
    let _guard = PaletteFrameGuard::enter(PaletteId::Hc);
    let pal = resolve_palette_preset(false, PaletteId::Hc);
    let soft = SoftMainTokens::resolve(false);
    let mut backing = SurfaceBacking::new();
    let dib = backing.ensure_dib(w, h)?;
    let mut pm = dib_pixmap_mut(dib)?;
    fill_active_rect(&mut pm, w, h, hex_rgb(pal.surface));
    let (mut texts, mut hits, mut edits) = (Vec::new(), Vec::new(), Vec::new());

    push_text(
        &mut texts,
        "HC_LIGHT 凹槽层级 #E2E4EB · 占位符 · 危险按钮（HIG-33/44 · C-WIN-04b/c）",
        24.0,
        18.0,
        900.0,
        24.0,
        TextRole::BodyBold,
        15.0,
        pal.text,
    );
    fill_rounded_rect(
        &mut pm,
        24.0,
        52.0,
        912.0,
        556.0,
        12.0,
        hex_color(pal.card, 255),
    );
    stroke_rounded_rect(
        &mut pm,
        24.0,
        52.0,
        912.0,
        556.0,
        12.0,
        1.0,
        rgba_color(soft.border),
    );
    fill_rounded_rect(
        &mut pm,
        36.0,
        68.0,
        584.0,
        42.0,
        8.0,
        hex_color(pal.surface, 255),
    );
    stroke_rounded_rect(
        &mut pm,
        36.0,
        68.0,
        584.0,
        42.0,
        8.0,
        1.0,
        rgba_color(soft.border),
    );
    let _ = draw_collapsible_header(
        &mut pm,
        &mut texts,
        &mut hits,
        "h3_hc_hdr",
        48.0,
        68.0,
        560.0,
        "对齐顶线的高对比折叠标题（无孤立内缩线）",
        Some("12 项已启用"),
        Some(("已启用", BadgeTone::Success)),
        false,
        scale,
        pal,
    );
    let _ = draw_vault_edit_field(
        &mut pm,
        &mut texts,
        &mut hits,
        &mut edits,
        201,
        "火山方舟 Secret Key（HC_LIGHT 凹槽 #E2E4EB）",
        "",
        "请输入对应服务商 Secret Key",
        VaultEditMeta::default(),
        44.0,
        136.0,
        540.0,
        true,
        None,
        0.0,
        0.0,
        h as f32,
        scale,
        pal,
    );
    let _ = draw_vault_edit_field(
        &mut pm,
        &mut texts,
        &mut hits,
        &mut edits,
        202,
        "DeepSeek 按量 API Key 占位符",
        "",
        metered_key_placeholder("deepseek"),
        VaultEditMeta::default(),
        44.0,
        240.0,
        540.0,
        true,
        None,
        0.0,
        0.0,
        h as f32,
        scale,
        pal,
    );
    {
        let mut rctx = RenderCtx::new(&mut pm, &mut texts, &mut hits, scale, pal);
        rctx.draw_disabled_button([44.0, 340.0, 112.0, 30.0], "刷新中…");
        rctx.draw_danger_button([172.0, 340.0, 112.0, 30.0], "删除账号", HitAction::None);
    }
    let empty_settings = SettingsState::default();
    draw_edit_placeholders(
        &mut pm,
        &mut texts,
        &edits,
        &empty_settings,
        0.0,
        0.0,
        h as f32,
        scale,
        pal,
    );
    let _ = pm;
    dib.swizzle_rgba_to_bgra_in_place();
    chrome::draw_main_texts(dib, &texts, renderer.dwrite.as_ref(), scale);
    crate::surfaces::snapshot_hooks::extract_frame(&backing, true)
}

fn scene_tokens_heatmap_tooltip_narrow_light(
    light_base: &ViewState,
    renderer: &SharedRenderer,
) -> Result<RawSurfaceFrame, String> {
    let mut st = r11_rich_state(light_base, false, PaletteId::Blue, DashboardDensity::Bento);
    st.metered.currency_symbol = "¥".to_string();
    st.metered.usd_to_cny_rate = Some(Decimal::from(7));
    let (hm_idx, hm_lines) = st
        .m3
        .as_ref()
        .and_then(|m| {
            let found = m
                .dashboard
                .heatmap
                .iter()
                .enumerate()
                .find(|(_, c)| c.total_tokens > 0 && c.ymd == (2026, 12, 29))
                .or_else(|| {
                    m.dashboard
                        .heatmap
                        .iter()
                        .enumerate()
                        .rev()
                        .find(|(_, c)| c.total_tokens > 0 && c.ymd.0 > 0)
                })?;
            let (i, cell) = found;
            let lines = vec![
                format!("{:04}-{:02}-{:02}", cell.ymd.0, cell.ymd.1, cell.ymd.2),
                format!("Token {}", format_tokens_compact(cell.total_tokens)),
                format!("请求数 {} 次", cell.requests),
            ];
            Some((i, lines))
        })
        .unwrap_or((0, vec!["2026-12-29".to_string()]));
    let ov = OverviewTabState::default();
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
    let main_frame = render_main_window_snapshot_with_opts(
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
            settings: &set,
        },
        SidebarSnapshotOpts {
            hover_heatmap_tooltip: Some(hm_lines),
            ..SidebarSnapshotOpts::default()
        },
        renderer,
    )?;
    let narrow_strip =
        render_narrow_sort_and_heatmap_strip(light_base, main_frame.width, renderer)?;
    stack_frames_vertically(main_frame, narrow_strip)
}

fn scene_settings_dpi_focus_and_fit_dark(
    dark_base: &ViewState,
    renderer: &SharedRenderer,
) -> Result<RawSurfaceFrame, String> {
    let st = r11_rich_state(dark_base, true, PaletteId::Blue, DashboardDensity::Bento);
    let ov = OverviewTabState::default();
    let tk = TokensTabState::default();
    let mut hs = HistoryTabState::default();
    let mut set = SettingsState {
        prefers_reduced_motion: true,
        active_subtab: 0,
        plan_accounts: vec![tpm_core::schema::config::PlanAccountConfig {
            account_id: "h3-acc-1".to_string(),
            provider: "volcengine".to_string(),
            region: "cn-beijing".to_string(),
            label: "Volcengine Coding".to_string(),
            enabled: true,
            plan_scope: "coding_plan".to_string(),
            extra: Default::default(),
        }],
        acc_provider: "volcengine".to_string(),
        acc_base_url: "https://ark.cn-beijing.volces.com/api/coding/v3/very-long-endpoint-path"
            .to_string(),
        acc_poll_interval: "60".to_string(),
        acc_alert_threshold: "20".to_string(),
        ..SettingsState::default()
    };
    set.expanded_sections.insert("account:advanced".to_string());
    set.pending_focus_field = Some(EDIT_ACC_INTERVAL);
    let main_frame = render_main_window_snapshot_with_opts(
        MainSnapshotParams {
            state: &st,
            tab: MainTab::Settings,
            w_dp: 920.0,
            h_dp: 780.0,
            dpi_pct: 150,
            scroll_y: 260.0,
            overview: &ov,
            tokens: &tk,
            history: &mut hs,
            settings: &set,
        },
        SidebarSnapshotOpts {
            focus_slot: None,
            focus_content_idx: None,
            focused_edit_id: Some(EDIT_ACC_INTERVAL),
            ..SidebarSnapshotOpts::default()
        },
        renderer,
    )?;
    let btn_strip = render_settings_button_states_strip(920.0, 150, renderer)?;
    stack_frames_vertically(main_frame, btn_strip)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn all_five_h3_preview_scenes_render_non_empty() -> Result<(), String> {
        let _guard = crate::win32_sys::metrics::lock_gui_metrics_test();
        let renderer = SharedRenderer::new();
        let dark = crate::ui_snapshot_scenes::synthetic_state(true);
        let light = crate::ui_snapshot_scenes::synthetic_state(false);
        let jobs = build_h3_jobs(&dark, &light, &renderer)?;
        assert_eq!(jobs.len(), 5);
        for (name, frame) in jobs {
            assert!(
                frame.width > 100 && frame.height > 100 && !frame.bgra.is_empty(),
                "{name}"
            );
        }
        Ok(())
    }
}
