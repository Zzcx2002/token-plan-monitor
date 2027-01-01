#![forbid(unsafe_code)]

//! Expanded Dynamic Island header renderer extracted from `island_morph.rs`.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{estimate_text_width_dp, fit_dp};
use crate::render::app_icon::{draw_app_icon_variant, AppIconVariant};
use crate::render::canvas::fill_rounded_rect;
use crate::render::menu_icons::{draw_menu_icon, MenuIconKind};
use crate::state::ViewState;
use crate::surfaces::island_geom::{
    island_summary_pill, rgb_color, rgb_tuple, ISLAND_DARK, ISLAND_HEADER_H_DP, ISLAND_PAD_DP,
    ISLAND_ROW_GAP_DP,
};
use crate::surfaces::island_render::push_centered_text;
use crate::surfaces::island_snap::tone_colors;
use crate::surfaces::{hex_rgb, hex_rgba, TextRow};
use crate::win32_sys::dwrite::TextRole;

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(in crate::surfaces) fn draw_expanded_header(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    centered_mask: &mut u64,
    pin_hit: &mut (f64, f64, f64, f64),
    state: &ViewState,
    pal: &SemanticPalette,
    wf: f32,
    pad_f: f32,
    _pad_dp: f32,
    s: f32,
    pinned: bool,
    draw_divider: bool,
) -> f32 {
    let outer_pad = ISLAND_PAD_DP as f32;
    let cy_dp = outer_pad;
    let pin_x = wf - outer_pad - 20.0;
    *pin_hit = (
        pin_x as f64,
        cy_dp as f64,
        (wf - outer_pad) as f64,
        (cy_dp + ISLAND_HEADER_H_DP as f32) as f64,
    );
    if pinned {
        fill_rounded_rect(
            view,
            pad_f + pin_x * s,
            pad_f + (cy_dp + 1.0) * s,
            20.0 * s,
            20.0 * s,
            6.0 * s,
            hex_rgba(pal.accent, 52),
        );
    }
    let pin_col = hex_rgba(if pinned { pal.accent } else { pal.muted }, 255);
    draw_menu_icon(
        view,
        pad_f + (pin_x + 10.0) * s,
        pad_f + (cy_dp + 11.0) * s,
        12.0 * s,
        MenuIconKind::Pin,
        pin_col,
    );
    let (pill_txt, pill_tone) = island_summary_pill(&state.agents);
    let (pt_bg, pt_fg) = if pill_tone == "warning" {
        (
            rgb_color(ISLAND_DARK.approval_pill, 255),
            rgb_tuple(ISLAND_DARK.approval_pill_text),
        )
    } else if pill_tone == "waiting" {
        (
            rgb_color(crate::surfaces::island_title::ISLAND_WAITING_SHELL_BG, 255),
            rgb_tuple(crate::surfaces::island_title::ISLAND_WAITING_FG),
        )
    } else {
        let (bg, fg) = tone_colors(pill_tone, pal);
        (hex_rgba(bg, 255), hex_rgb(fg))
    };
    let pill_role = if pill_tone == "warning" {
        TextRole::BodyBold
    } else {
        TextRole::Body
    };
    draw_app_icon_variant(
        view,
        pad_f + outer_pad * s,
        pad_f + (cy_dp + 4.0) * s,
        14.0 * s,
        AppIconVariant::Deep,
    );
    let pill_x = outer_pad + 20.0;
    let sp_w = (estimate_text_width_dp(&pill_txt, 10.0) + 16.0).min((wf - 84.0).max(24.0));
    fill_rounded_rect(
        view,
        pad_f + pill_x * s,
        pad_f + (cy_dp + 1.0) * s,
        sp_w * s,
        20.0 * s,
        10.0 * s,
        pt_bg,
    );
    push_centered_text(
        text_items,
        centered_mask,
        (
            fit_dp(&pill_txt, (sp_w - 12.0).max(12.0), 10.0),
            pill_x,
            cy_dp + 3.5,
            sp_w,
            pill_role,
            10.0,
            pt_fg,
        ),
    );
    if draw_divider {
        crate::surfaces::surface_chrome::draw_inset_hairline_px(
            view,
            pad_f + outer_pad * s,
            pad_f + (cy_dp + ISLAND_HEADER_H_DP as f32 + 3.0) * s,
            (wf - outer_pad * 2.0) * s,
            true,
            true,
        );
    }
    cy_dp + ISLAND_HEADER_H_DP as f32 + ISLAND_ROW_GAP_DP as f32
}
