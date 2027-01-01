#![forbid(unsafe_code)]

//! Wave R10C MainWindow Overview offline cache pill, `"上次更新 MM-DD HH:MM"`,
//! Pass 2 `stale_hint` tooltip hit region, and borderless soft amber `"重置待确认"` pill.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::collector_plan_view::RESET_PENDING_LABEL;
use crate::main_window::controls::{
    estimate_text_width_dp, push_text, push_text_centered, HitAction, HitRegion, TextBufItem,
};
use crate::render::canvas::{fill_rounded_rect, hex_color};
use crate::render::surface_tokens::{
    rgba_color, AMBER_PILL_BG_DARK, AMBER_PILL_BG_LIGHT, AMBER_PILL_FG_DARK, AMBER_PILL_FG_LIGHT,
};
use crate::state::{PlanAccountView, WindowQuotaView};
use crate::win32_sys::dwrite::TextRole;

pub(crate) fn is_window_reset_pending(w: &WindowQuotaView) -> bool {
    w.risk == RESET_PENDING_LABEL
        || w.reset_label.trim() == RESET_PENDING_LABEL
        || w.reset_label.trim() == crate::collector_plan_view::RESET_PENDING_LONG
}

fn tight_numeric_w_dp(text: &str, font_dp: f32) -> f32 {
    estimate_text_width_dp(text, font_dp)
}

pub(crate) fn window_row_extra_h(w: &WindowQuotaView) -> f32 {
    if is_window_reset_pending(w) {
        4.0
    } else {
        0.0
    }
}

pub(crate) fn bar_rows_height(windows: &[WindowQuotaView]) -> f32 {
    if windows.is_empty() {
        36.0
    } else {
        windows.iter().map(|w| 36.0 + window_row_extra_h(w)).sum()
    }
}

pub(crate) fn amber_pill_colors(is_dark: bool) -> (tiny_skia::Color, &'static str) {
    let hc = crate::render::palette_presets::active_frame_palette()
        == crate::state_dashboard::PaletteId::Hc;
    match (is_dark, hc) {
        (true, true) => (rgba_color([0x2A, 0x1E, 0x08, 255]), "#FFD27D"),
        (false, true) => (rgba_color([0xFE, 0xF3, 0xC7, 255]), "#6B2F04"),
        (true, false) => (rgba_color(AMBER_PILL_BG_DARK), AMBER_PILL_FG_DARK),
        (false, false) => (rgba_color(AMBER_PILL_BG_LIGHT), AMBER_PILL_FG_LIGHT),
    }
}

/// Draw the borderless tonal `"缓存"` pill (`22dp`) and muted monospace `"上次更新 MM-DD HH:MM"`
/// right-aligned before `right_edge_x`. Registers a Pass 2 `HoverTooltip` hit for `acc.stale_hint`.
/// Returns total horizontal width consumed (0 when `!acc.is_stale` or insufficient space).
#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_overview_stale_header_meta(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    acc: &PlanAccountView,
    right_edge_x: f32,
    card_y: f32,
    max_w: f32,
    scale: f32,
    _is_dark: bool,
    palette: &SemanticPalette,
) -> f32 {
    if !acc.is_stale || max_w < 44.0 {
        return 0.0;
    }
    let pill_label = "缓存";
    let pill_w = (estimate_text_width_dp(pill_label, 11.0) + 16.0).max(40.0);
    let pill_h = 22.0;
    let pill_y = card_y + 9.0;

    let upd_text = acc.updated_hint.as_deref().unwrap_or("");
    let upd_w = if upd_text.is_empty() {
        0.0
    } else {
        tight_numeric_w_dp(upd_text, 11.0)
    };
    let show_upd = !upd_text.is_empty() && pill_w + 6.0 + upd_w <= max_w;
    let total_w = if show_upd {
        pill_w + 6.0 + upd_w
    } else {
        pill_w
    };
    let start_x = right_edge_x - total_w;

    fill_rounded_rect(
        pm,
        start_x * scale,
        pill_y * scale,
        pill_w * scale,
        pill_h * scale,
        11.0 * scale,
        hex_color(palette.well_inset, 255),
    );
    push_text_centered(
        texts,
        pill_label,
        start_x,
        pill_y + 3.0,
        pill_w,
        16.0,
        TextRole::BodyBold,
        11.0,
        palette.text_secondary,
    );
    if show_upd {
        push_text(
            texts,
            upd_text,
            start_x + pill_w + 6.0,
            card_y + 12.0,
            upd_w + 16.0,
            16.0,
            TextRole::Numeric,
            11.0,
            palette.text_tertiary,
        );
    }
    if let Some(hint) = acc.stale_hint.clone().filter(|s| !s.trim().is_empty()) {
        hits.push(HitRegion {
            x: start_x,
            y: pill_y,
            w: total_w,
            h: pill_h,
            action: HitAction::None,
            tooltip: Some(vec![hint]),
        });
    }
    total_w
}

/// Draw a borderless soft amber `"重置待确认"` pill (`22dp` high) right-aligned at `right_edge_x`.
/// Returns the rendered pill width.
pub(crate) fn draw_reset_pending_pill(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    right_edge_x: f32,
    row_y: f32,
    scale: f32,
    is_dark: bool,
) -> f32 {
    let pill_w = (estimate_text_width_dp(RESET_PENDING_LABEL, 11.0) + 16.0).max(72.0);
    let pill_h = 22.0;
    let x = right_edge_x - pill_w;
    let y = row_y - 3.0;
    let (bg, fg) = amber_pill_colors(is_dark);
    fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        pill_w * scale,
        pill_h * scale,
        11.0 * scale,
        bg,
    );
    if crate::render::palette_presets::active_frame_palette()
        == crate::state_dashboard::PaletteId::Hc
    {
        crate::render::canvas::stroke_rounded_rect(
            pm,
            x * scale,
            y * scale,
            pill_w * scale,
            pill_h * scale,
            11.0 * scale,
            1.0,
            crate::render::canvas::hex_color(fg, 255),
        );
    }
    push_text_centered(
        texts,
        RESET_PENDING_LABEL,
        x,
        y + 4.0,
        pill_w,
        16.0,
        TextRole::BodyBold,
        11.0,
        fg,
    );
    pill_w
}

/// Draw the right-side remaining percent and either `"重置待确认"` amber pill or normalized countdown.
#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_overview_window_meta(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    w: &WindowQuotaView,
    rem: f64,
    right_edge_x: f32,
    wy: f32,
    scale: f32,
    is_dark: bool,
    palette: &SemanticPalette,
) {
    if is_window_reset_pending(w) {
        let pw = draw_reset_pending_pill(pm, texts, right_edge_x, wy, scale, is_dark);
        let meta = format!("剩余 {:.0}%", rem);
        let mw = tight_numeric_w_dp(&meta, 11.0);
        push_text(
            texts,
            meta,
            right_edge_x - pw - 6.0 - mw,
            wy,
            mw + 16.0,
            16.0,
            TextRole::Numeric,
            11.0,
            palette.muted,
        );
    } else {
        let r_after = crate::collector_plan_view::format_reset_after(&w.reset_label);
        let meta = if r_after.is_empty() {
            format!("剩余 {:.0}%", rem)
        } else {
            format!("剩余 {:.0}% · {r_after}", rem)
        };
        let mw = tight_numeric_w_dp(&meta, 11.0);
        let fitted = crate::main_window::controls::fit_dp(&meta, right_edge_x.max(40.0), 11.0);
        push_text(
            texts,
            fitted,
            (right_edge_x - mw).max(0.0),
            wy,
            mw + 16.0,
            16.0,
            TextRole::Numeric,
            11.0,
            palette.muted,
        );
    }
}
