#![forbid(unsafe_code)]

//! Pure zero-GDI opaque Pass-2 hover tooltip overlay for Desktop Card remote chips (`D-63b`).

use tiny_skia::PixmapMut;
use tpm_core::presentation::DARK_PALETTE;

use super::{hex_rgb, TextRow};
use crate::main_window::chrome::layout_hover_tooltip;
use crate::main_window::controls::fit_dp;
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::win32_sys::dwrite::TextRole;

#[derive(Debug, Default, Clone)]
pub(crate) struct CardTooltipState {
    pub(crate) hover_pos_dp: Option<(f32, f32)>,
    pub(crate) hits: Vec<([f32; 4], String)>,
}

impl CardTooltipState {
    pub(crate) fn clear_hits(&mut self) {
        self.hits.clear();
    }

    pub(crate) fn active_tooltip_at(&self, x_dp: f32, y_dp: f32) -> Option<&str> {
        self.hits.iter().rev().find_map(|(r, line)| {
            if x_dp >= r[0] && x_dp <= r[0] + r[2] && y_dp >= r[1] && y_dp <= r[1] + r[3] {
                Some(line.as_str())
            } else {
                None
            }
        })
    }

    pub(crate) fn active_tooltip(&self) -> Option<((f32, f32), &str)> {
        let (hx, hy) = self.hover_pos_dp?;
        let line = self.active_tooltip_at(hx, hy)?;
        Some(((hx, hy), line))
    }
}

/// Draw an opaque (`alpha == 255`) Pass-2 tooltip directly onto a surface `PixmapMut` + text rows.
#[allow(clippy::too_many_arguments)]
pub(crate) fn paint_surface_hover_tooltip(
    pm: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    line: &str,
    ax_dp: f32,
    ay_dp: f32,
    surf_w_dp: f32,
    surf_h_dp: f32,
    pad_dp: f32,
    scale: f32,
    is_dark: bool,
) {
    let lines = [line.to_string()];
    let Some(spec) = layout_hover_tooltip(&lines, ax_dp, ay_dp, surf_w_dp, surf_h_dp) else {
        return;
    };
    let [tx, ty, tw, th] = spec.rect;
    let (bg_hex, bd_hex, fg_hex) = if crate::render::palette_presets::active_frame_palette()
        == crate::state_dashboard::PaletteId::Hc
    {
        if is_dark {
            ("#1D1E24", "#8E94A4", "#FFFFFF")
        } else {
            ("#FFFFFF", "#5E626E", "#000000")
        }
    } else if is_dark {
        (
            DARK_PALETTE.card_elevated,
            DARK_PALETTE.border,
            DARK_PALETTE.text,
        )
    } else {
        ("#FFFFFF", "#CBD5E1", "#0F172A")
    };
    fill_rounded_rect(
        pm,
        (pad_dp + tx) * scale,
        (pad_dp + ty) * scale,
        tw * scale,
        th * scale,
        6.0 * scale,
        hex_color(bg_hex, 255),
    );
    stroke_rounded_rect(
        pm,
        (pad_dp + tx) * scale,
        (pad_dp + ty) * scale,
        tw * scale,
        th * scale,
        6.0 * scale,
        1.0,
        hex_color(bd_hex, 255),
    );
    let fitted = fit_dp(line, (tw - 16.0).max(24.0), 11.0);
    text_items.push((
        fitted,
        tx + 8.0,
        ty + 6.0,
        (tw - 16.0).max(24.0),
        TextRole::BodyBold,
        11.0,
        hex_rgb(fg_hex),
    ));
}
