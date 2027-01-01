#![forbid(unsafe_code)]

//! Cohesive main-window drawing context (`DC-7`) reducing `too_many_arguments`
//! and centralizing semantic disabled/danger action buttons (`HIG-44`).

use tiny_skia::PixmapMut;
use tpm_core::presentation::{mix_rgb, parse_hex_rgb, SemanticPalette};

use crate::main_window::anim;
use crate::main_window::controls::{fit_dp, push_text_centered, HitAction, HitRegion, TextBufItem};
use crate::render::canvas::{draw_card, hex_color, rgb_color};
use crate::win32_sys::dwrite::TextRole;

/// Borrowed render context passed across main-window widgets and views.
pub(crate) struct RenderCtx<'a, 'p> {
    pub(crate) pm: &'a mut PixmapMut<'p>,
    pub(crate) texts: &'a mut Vec<TextBufItem>,
    pub(crate) hits: &'a mut Vec<HitRegion>,
    pub(crate) scale: f32,
    pub(crate) palette: &'a SemanticPalette,
}

/// Exact danger-button colors for `"删除账号"` across all 4 contrast modes (`HIG-44`).
pub(crate) fn danger_button_colors(
    palette: &SemanticPalette,
) -> (&'static str, &'static str, &'static str) {
    let is_dark = palette.name == "dark";
    let is_hc = crate::render::palette_presets::active_frame_palette()
        == crate::state_dashboard::PaletteId::Hc;
    match (is_dark, is_hc) {
        (false, false) => ("#B91C1C", "#FEF2F2", "#FECACA"),
        (true, false) => ("#FCA5A5", "#2D1719", "#7F1D1D"),
        (false, true) => ("#7F1D1D", "#FEF2F2", "#7F1D1D"),
        (true, true) => ("#FECACA", "#2A1214", "#FECACA"),
    }
}

impl<'a, 'p> RenderCtx<'a, 'p> {
    pub(crate) fn new(
        pm: &'a mut PixmapMut<'p>,
        texts: &'a mut Vec<TextBufItem>,
        hits: &'a mut Vec<HitRegion>,
        scale: f32,
        palette: &'a SemanticPalette,
    ) -> Self {
        Self {
            pm,
            texts,
            hits,
            scale,
            palette,
        }
    }

    /// Non-interactive disabled secondary button (e.g. `"刷新中…"` in `HIG-44`).
    pub(crate) fn draw_disabled_button(&mut self, rect: [f32; 4], label: &str) {
        let [x, y, w, h] = rect;
        let s = self.scale;
        draw_card(
            self.pm,
            x * s,
            y * s,
            w * s,
            h * s,
            8.0 * s,
            hex_color(self.palette.card_top, 255),
            hex_color(self.palette.sec_btn_border, 255),
        );
        let clipped = fit_dp(label, (w - 10.0).max(4.0), 11.0);
        push_text_centered(
            self.texts,
            clipped,
            x + 3.0,
            y + ((h - 15.0) * 0.5).max(1.0),
            (w - 6.0).max(4.0),
            16.0,
            TextRole::Body,
            11.0,
            self.palette.sec_btn_disabled_fg,
        );
    }

    /// Semantic danger button (`"删除账号"`, `HIG-44`) with hover/press feedback.
    pub(crate) fn draw_danger_button(&mut self, rect: [f32; 4], label: &str, action: HitAction) {
        let [x, y, w, h] = rect;
        let s = self.scale;
        let (fg_hex, bg_hex, bd_hex) = danger_button_colors(self.palette);
        let (hover_t, press_t) = anim::frame_hover_press(&action);
        let base_bg = parse_hex_rgb(bg_hex).unwrap_or((254, 242, 242));
        let bd_rgb = parse_hex_rgb(bd_hex).unwrap_or((254, 202, 202));
        let bg_rgb = if press_t > 0.05 {
            mix_rgb(base_bg, bd_rgb, 0.45 * press_t.min(1.0))
        } else if hover_t > 0.01 {
            mix_rgb(base_bg, bd_rgb, 0.22 * hover_t)
        } else {
            base_bg
        };
        let inset = anim::press_inset_px(press_t, s);
        draw_card(
            self.pm,
            x * s + inset,
            y * s + inset,
            (w * s - inset * 2.0).max(2.0),
            (h * s - inset * 2.0).max(2.0),
            (8.0 * s - inset).max(3.0),
            rgb_color(bg_rgb, 255),
            rgb_color(bd_rgb, 255),
        );
        let clipped = fit_dp(label, (w - 10.0).max(4.0), 11.0);
        push_text_centered(
            self.texts,
            clipped,
            x + 3.0,
            y + ((h - 15.0) * 0.5).max(1.0),
            (w - 6.0).max(4.0),
            16.0,
            TextRole::Body,
            11.0,
            fg_hex,
        );
        self.hits.push(HitRegion {
            x,
            y,
            w,
            h,
            action,
            tooltip: None,
        });
    }
}
