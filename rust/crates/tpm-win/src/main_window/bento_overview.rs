#![forbid(unsafe_code)]

//! Wave R11 Overview Bento dashboard (`D-55a`): shared card / density-switcher helpers,
//! responsive 2-column plan grid with `R10C` borderless pills, and Hero delegation.

use tiny_skia::PixmapMut;
use tpm_core::presentation::{headroom_level, SemanticPalette};

use crate::main_window::controls::{
    draw_action_button, draw_seam, draw_segmented_bar, estimate_text_width_dp, fit_dp, push_text,
    push_text_centered, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::tab_overview::{overview_offline, OverviewTabState};
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{
    draw_card, draw_progress_bar, fill_rounded_rect, hex_color, rgb_color,
};
use crate::render::palette_presets::resolve_card_outer_border_rgb;
use crate::state::ViewState;
use crate::state_dashboard::{DashboardDensity, PaletteId};
use crate::win32_sys::dwrite::TextRole;

pub(crate) const BENTO_GAP_DP: f32 = 12.0;

#[inline]
pub(crate) fn bento_grid_cols(content_w: f32) -> usize {
    if content_w >= 700.0 {
        2
    } else {
        1
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_bento_card(
    pm: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    scale: f32,
    is_dark: bool,
    palette_id: PaletteId,
    accent_border: bool,
    palette: &SemanticPalette,
) {
    let fill = hex_color(palette.card, 255);
    let border = if accent_border {
        hex_color(palette.accent, 255)
    } else {
        let (r, g, b) = resolve_card_outer_border_rgb(is_dark, palette_id);
        rgb_color((r, g, b), 255)
    };
    draw_card(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        12.0 * scale,
        fill,
        border,
    );
}

pub(crate) const DENSITY_SWITCH_W_DP: f32 = 184.0;

#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_density_switcher(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    density: DashboardDensity,
    x: f32,
    y: f32,
    h: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    let items = [
        (
            DashboardDensity::Bento.label(),
            HitAction::SelectDashboardDensity(DashboardDensity::Bento),
        ),
        (
            DashboardDensity::Classic.label(),
            HitAction::SelectDashboardDensity(DashboardDensity::Classic),
        ),
    ];
    let active = usize::from(density == DashboardDensity::Classic);
    draw_segmented_bar(
        pm,
        texts,
        hits,
        x,
        y,
        DENSITY_SWITCH_W_DP,
        h,
        8.0,
        scale,
        &items,
        active,
        None,
        None,
        palette,
    );
}

#[allow(clippy::too_many_arguments)]
fn draw_cache_pill(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    acc: &crate::state::PlanAccountView,
    right_x: f32,
    top_y: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    if !acc.is_stale {
        return 0.0;
    }
    let pw = (estimate_text_width_dp("缓存", 11.0) + 16.0).max(40.0);
    let x = right_x - pw;
    fill_rounded_rect(
        pm,
        x * scale,
        (top_y + 8.0) * scale,
        pw * scale,
        22.0 * scale,
        11.0 * scale,
        hex_color(palette.well_inset, 255),
    );
    push_text_centered(
        texts,
        "缓存",
        x,
        top_y + 11.0,
        pw,
        16.0,
        TextRole::BodyBold,
        11.0,
        palette.text_secondary,
    );
    let tip = acc
        .stale_hint
        .clone()
        .filter(|s| !s.trim().is_empty())
        .map(|s| vec![s]);
    hits.push(HitRegion {
        x,
        y: top_y + 8.0,
        w: pw,
        h: 22.0,
        action: HitAction::None,
        tooltip: tip,
    });
    pw
}

fn draw_reset_pill_18(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    right_x: f32,
    row_y: f32,
    scale: f32,
    is_dark: bool,
) -> f32 {
    use crate::collector_plan_view::RESET_PENDING_LABEL;
    let pw = (estimate_text_width_dp(RESET_PENDING_LABEL, 11.0) + 14.0).max(66.0);
    let px = right_x - pw;
    let py = row_y - 1.0;
    let (bg, fg) = overview_offline::amber_pill_colors(is_dark);
    fill_rounded_rect(
        pm,
        px * scale,
        py * scale,
        pw * scale,
        18.0 * scale,
        9.0 * scale,
        bg,
    );
    push_text_centered(
        texts,
        RESET_PENDING_LABEL,
        px,
        py + 2.0,
        pw,
        14.0,
        TextRole::BodyBold,
        11.0,
        fg,
    );
    pw
}

#[allow(clippy::too_many_arguments)]
fn render_bento_plan_card(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    ov: &OverviewTabState,
    icons: &BrandIconPool,
    acc: &crate::state::PlanAccountView,
    idx: usize,
    is_dark: bool,
    pid: PaletteId,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    draw_bento_card(pm, x, y, w, h, scale, is_dark, pid, false, palette);
    crate::render::layout_kit::draw_resolved_icon_dp(
        pm,
        icons,
        crate::render::layout_kit::IconRef::resolve(&acc.brand_id),
        x + 12.0,
        y + 11.0,
        16.0,
        scale,
        is_dark,
    );
    let right_edge = x + w - 12.0;
    let pill_w = draw_cache_pill(pm, texts, hits, acc, right_edge, y, scale, palette);
    let title_w = (w - 58.0 - if pill_w > 0.0 { pill_w + 8.0 } else { 0.0 }).max(40.0);
    push_text(
        texts,
        fit_dp(&acc.name, title_w, 13.0),
        x + 34.0,
        y + 11.0,
        title_w,
        18.0,
        TextRole::BodyBold,
        13.0,
        palette.text,
    );
    draw_seam(pm, x + 12.0, y + 38.0, w - 24.0, scale, palette);

    if acc.windows.is_empty() {
        push_text(
            texts,
            "暂无配额窗口数据",
            x + 12.0,
            y + 52.0,
            w - 24.0,
            16.0,
            TextRole::Body,
            11.0,
            palette.muted,
        );
    }
    for (wi, win) in acc.windows.iter().enumerate() {
        let wy = y + 40.0 + wi as f32 * 31.0;
        let rem = (100.0 - win.used_percent).clamp(0.0, 100.0);
        let rem = crate::main_window::overview_quota_anim::frame_rem_for(
            idx,
            wi,
            &acc.brand_id,
            &win.label,
            rem,
        );
        let lvl = headroom_level(
            win.used_percent,
            &win.tone,
            &win.risk,
            win.threshold_percent,
        );
        push_text(
            texts,
            fit_dp(&win.label, 58.0, 11.0),
            x + 12.0,
            wy,
            58.0,
            16.0,
            TextRole::BodyBold,
            11.0,
            palette.text_secondary,
        );
        if overview_offline::is_window_reset_pending(win) {
            let pw = draw_reset_pill_18(pm, texts, right_edge, wy, scale, is_dark);
            let meta = format!("剩余 {:.0}%", rem);
            let mw = estimate_text_width_dp(&meta, 10.0) * 0.86;
            push_text(
                texts,
                meta,
                (right_edge - pw - 6.0 - mw).max(x + 72.0),
                wy + 1.0,
                mw + 16.0,
                15.0,
                TextRole::Numeric,
                10.0,
                palette.text_secondary,
            );
        } else {
            let meta = if win.reset_label.trim().is_empty() || win.reset_label.trim() == "—" {
                format!("剩余 {:.0}%", rem)
            } else {
                format!("剩余 {:.0}% · {}", rem, win.reset_label.trim())
            };
            let mw = estimate_text_width_dp(&meta, 10.0) * 0.86;
            push_text(
                texts,
                fit_dp(&meta, (right_edge - x - 72.0).max(40.0), 10.0),
                (right_edge - mw).max(x + 72.0),
                wy + 1.0,
                mw + 16.0,
                15.0,
                TextRole::Numeric,
                10.0,
                palette.text_secondary,
            );
        }
        draw_progress_bar(
            pm,
            (x + 12.0) * scale,
            (wy + 18.0) * scale,
            (w - 24.0) * scale,
            6.0 * scale,
            rem,
            win.threshold_percent,
            lvl,
            palette,
        );
    }

    let fy = y + h - 32.0;
    draw_seam(pm, x + 12.0, fy, w - 24.0, scale, palette);
    let upd = acc
        .updated_hint
        .clone()
        .unwrap_or_else(|| format!("上次更新 {}", state.updated_label));
    push_text(
        texts,
        fit_dp(&upd, (w - 132.0).max(60.0), 10.0),
        x + 12.0,
        fy + 8.0,
        (w - 132.0).max(60.0),
        15.0,
        TextRole::Numeric,
        10.0,
        palette.text_tertiary,
    );
    if !crate::main_window::settings::page_account::is_keyless_provider(&acc.brand_id) {
        draw_action_button(
            pm,
            texts,
            hits,
            right_edge - 88.0,
            fy + 4.0,
            88.0,
            24.0,
            scale,
            "接入 Agent",
            ov.hookup_menu_for == Some(idx),
            HitAction::HookupMenu(idx),
            palette,
        );
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn render_bento_overview(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    ov: &OverviewTabState,
    icons: &BrandIconPool,
    is_dark: bool,
    show_plans: bool,
    eff_selected: Option<usize>,
    origin_x: f32,
    mut y: f32,
    content_w: f32,
    start_y: f32,
    viewport_bottom: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> (f32, Option<f32>) {
    let pid = crate::render::palette_presets::palette_id_for_state(state);
    y += crate::main_window::bento_overview_hero::render_bento_hero(
        pm, texts, hits, state, is_dark, pid, origin_x, y, content_w, scale, palette,
    );
    let mut hookup_anchor_y: Option<f32> = None;
    if !show_plans {
        return (y, hookup_anchor_y);
    }
    if state.accounts.is_empty() {
        draw_bento_card(
            pm, origin_x, y, content_w, 64.0, scale, is_dark, pid, false, palette,
        );
        push_text(
            texts,
            "尚未配置套餐账号，可在“设置”中添加",
            origin_x + 14.0,
            y + 22.0,
            content_w - 28.0,
            20.0,
            TextRole::Body,
            13.0,
            palette.muted,
        );
        return (y + 76.0, hookup_anchor_y);
    }

    let mut order: Vec<usize> = (0..state.accounts.len()).collect();
    if ov.sort_by_headroom {
        tpm_core::small_sort::sort_by(&mut order, |&a, &b| {
            let min_rem = |i: usize| {
                state.accounts[i]
                    .windows
                    .iter()
                    .map(|w| (100.0 - w.used_percent).clamp(0.0, 100.0))
                    .fold(100.0_f64, f64::min)
            };
            min_rem(a).total_cmp(&min_rem(b)).then(a.cmp(&b))
        });
    }
    order.retain(|&i| eff_selected.is_none_or(|sel| sel == i));

    let cols = bento_grid_cols(content_w);
    let col_w = if cols == 2 {
        (content_w - BENTO_GAP_DP) * 0.5
    } else {
        content_w
    };
    let card_h_of =
        |idx: usize| -> f32 { 70.0 + state.accounts[idx].windows.len().max(1) as f32 * 31.0 };

    for chunk in order.chunks(cols) {
        let row_h = chunk.iter().map(|&i| card_h_of(i)).fold(0.0_f32, f32::max);
        for (ci, &idx) in chunk.iter().enumerate() {
            let acc = &state.accounts[idx];
            let cx = origin_x + ci as f32 * (col_w + BENTO_GAP_DP);
            if ov.hookup_menu_for == Some(idx) {
                hookup_anchor_y = Some(y + 34.0);
            }
            if y + row_h < start_y - 1.0 || y + 36.0 > viewport_bottom {
                continue;
            }
            render_bento_plan_card(
                pm, texts, hits, state, ov, icons, acc, idx, is_dark, pid, cx, y, col_w, row_h,
                scale, palette,
            );
        }
        y += row_h + BENTO_GAP_DP;
    }
    (y, hookup_anchor_y)
}
