#![forbid(unsafe_code)]

//! Wave R12A Overview Bento dashboard (`D-60b`): shared interactive card helpers,
//! density switcher, ultrawide 3-column plan grid (`content_w >= 1120dp && plan_count >= 3`,
//! `card_w <= 460dp`), and delegation to `bento_overview_hero` + `bento_plan_card`.

use tiny_skia::PixmapMut;
use tpm_core::presentation::{mix_rgb, parse_hex_rgb, SemanticPalette};

use crate::main_window::bento_plan_card::{bento_plan_card_height, render_bento_plan_card};
use crate::main_window::controls::{
    draw_segmented_bar, estimate_text_width_dp, push_text, push_text_centered, HitAction,
    HitRegion, TextBufItem,
};
use crate::main_window::tab_overview::{overview_offline, OverviewTabState};
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{draw_card, fill_rounded_rect, hex_color, rgb_color};
use crate::render::palette_presets::resolve_card_outer_border_rgb;
use crate::render::surface_tokens::{rgba_color, SoftMainTokens};
use crate::state::ViewState;
use crate::state_dashboard::{DashboardDensity, PaletteId};
use crate::win32_sys::dwrite::TextRole;

pub(crate) const BENTO_GAP_DP: f32 = 12.0;
pub(crate) const ULTRAWIDE_3COL_MIN_W_DP: f32 = 1120.0;
pub(crate) const ULTRAWIDE_CARD_MAX_W_DP: f32 = 460.0;

#[inline]
pub(crate) fn bento_grid_cols(content_w: f32) -> usize {
    if content_w >= 700.0 {
        2
    } else {
        1
    }
}

/// Ultrawide 3-column plan grid (`>= 1120dp` and `>= 3` plans), 2-col (`700..1119dp`), 1-col (`< 700dp`).
#[inline]
pub(crate) fn bento_plan_grid_cols(content_w: f32, plan_count: usize) -> usize {
    if content_w >= ULTRAWIDE_3COL_MIN_W_DP && plan_count >= 3 {
        3
    } else if content_w >= 700.0 {
        2
    } else {
        1
    }
}

/// Compute `(cols, col_w, grid_origin_x)` enforcing `col_w <= 460dp` in 3-column mode.
#[inline]
pub(crate) fn bento_plan_grid_geom(
    origin_x: f32,
    content_w: f32,
    plan_count: usize,
) -> (usize, f32, f32) {
    let cols = bento_plan_grid_cols(content_w, plan_count);
    if cols == 3 {
        let col_w = ((content_w - 2.0 * BENTO_GAP_DP) / 3.0).min(ULTRAWIDE_CARD_MAX_W_DP);
        let grid_w = col_w * 3.0 + 2.0 * BENTO_GAP_DP;
        (3, col_w, origin_x + ((content_w - grid_w) * 0.5).max(0.0))
    } else if cols == 2 {
        (2, (content_w - BENTO_GAP_DP) * 0.5, origin_x)
    } else {
        (1, content_w, origin_x)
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
    draw_bento_card_interactive(
        pm,
        x,
        y,
        w,
        h,
        scale,
        is_dark,
        palette_id,
        accent_border,
        None,
        palette,
    );
}

/// Bento card with restrained hover wash + `1px` bright edge + `card_top_rim` (zero hover shift)
/// and press micro-inset (`1dp` down, `PRESS_REBOUND` `900/60` spring release).
#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_bento_card_interactive(
    pm: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    scale: f32,
    is_dark: bool,
    palette_id: PaletteId,
    accent_border: bool,
    action: Option<&HitAction>,
    palette: &SemanticPalette,
) {
    let (ht, pt) = action
        .map(crate::main_window::anim::frame_hover_press)
        .unwrap_or((0.0, 0.0));
    let ins_dp = crate::main_window::anim::press_inset_px(pt, scale) / scale.max(0.5);
    let (dx, dy, dw, dh) = (
        x + ins_dp,
        y + ins_dp,
        (w - ins_dp * 2.0).max(4.0),
        (h - ins_dp * 2.0).max(4.0),
    );
    let card_rgb = parse_hex_rgb(palette.card).unwrap_or((255, 255, 255));
    let wash_rgb = parse_hex_rgb(palette.hover).unwrap_or(card_rgb);
    let fill = rgb_color(mix_rgb(card_rgb, wash_rgb, ht), 255);
    let base_border = if accent_border {
        parse_hex_rgb(palette.accent).unwrap_or((0, 96, 209))
    } else {
        resolve_card_outer_border_rgb(is_dark, palette_id)
    };
    let acc_rgb = parse_hex_rgb(palette.accent).unwrap_or(base_border);
    let border = if !accent_border && ht > 0.01 {
        rgb_color(mix_rgb(base_border, acc_rgb, ht * 0.65), 255)
    } else {
        rgb_color(base_border, 255)
    };
    draw_card(
        pm,
        dx * scale,
        dy * scale,
        dw * scale,
        dh * scale,
        12.0 * scale,
        fill,
        border,
    );
    if ht > 0.01 {
        let rim = rgba_color(SoftMainTokens::resolve(is_dark).card_top_rim);
        crate::render::gradients::stroke_top_rim(
            pm,
            (dx + 1.0) * scale,
            (dy + 1.0) * scale,
            (dw - 2.0).max(2.0) * scale,
            11.0 * scale,
            rim,
        );
    }
}

pub(crate) const DENSITY_SWITCH_W_DP: f32 = 184.0;
pub(crate) const DENSITY_SWITCH_COMPACT_W_DP: f32 = 96.0;

#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_density_switcher_compact(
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
            "Bento",
            HitAction::SelectDashboardDensity(DashboardDensity::Bento),
        ),
        (
            "经典",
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
        DENSITY_SWITCH_COMPACT_W_DP,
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
pub(super) fn draw_cache_pill(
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
        TextRole::BodyMedium,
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

pub(super) fn draw_reset_pill_18(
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
        TextRole::BodyMedium,
        11.0,
        fg,
    );
    pw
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
            12.0,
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

    let (cols, col_w, grid_x) = bento_plan_grid_geom(origin_x, content_w, order.len());
    for chunk in order.chunks(cols) {
        let row_h = chunk
            .iter()
            .map(|&i| bento_plan_card_height(&state.accounts[i]))
            .fold(0.0_f32, f32::max);
        for (ci, &idx) in chunk.iter().enumerate() {
            let acc = &state.accounts[idx];
            let cx = grid_x + ci as f32 * (col_w + BENTO_GAP_DP);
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
