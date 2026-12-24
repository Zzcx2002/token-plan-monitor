#![forbid(unsafe_code)]
#![allow(dead_code)]

//! Design System 2.0 text-sink trait and composite drawing primitives
//! (re-exported by `render::layout_kit` so both modules stay compact).

use tiny_skia::PixmapMut;
use tpm_core::presentation::labels::sanitize_display_label;
use tpm_core::presentation::{parse_hex_rgb, SemanticPalette};

use super::brand_icons::BrandIconPool;
use super::canvas::{draw_card, fill_rounded_rect, hex_color};
use super::layout_kit::{draw_resolved_icon_dp, IconRef, Space};
use crate::main_window::controls::TextBufItem;
use crate::win32_sys::dwrite::TextRole;

/// Generic text sink shared by Main Window (`Vec<TextBufItem>`) and micro-surfaces (`Vec<TextRow>`).
pub trait TextPush {
    fn push_entry(
        &mut self,
        text: String,
        rect_dp: [f32; 4],
        role: TextRole,
        font_dp: f32,
        hex: &str,
    );
}

impl TextPush for Vec<TextBufItem> {
    fn push_entry(
        &mut self,
        text: String,
        [x, y, max_w, max_h]: [f32; 4],
        role: TextRole,
        font_dp: f32,
        hex: &str,
    ) {
        if max_w <= 1.0 || max_h <= 1.0 {
            return;
        }
        let rgb = parse_hex_rgb(hex).unwrap_or((200, 200, 200));
        self.push(TextBufItem {
            text,
            x,
            y,
            max_w,
            max_h,
            role,
            font_dp,
            rgb,
        });
    }
}

impl TextPush for Vec<(String, f32, f32, f32, TextRole, f32, (u8, u8, u8))> {
    fn push_entry(
        &mut self,
        text: String,
        [x, y, max_w, _]: [f32; 4],
        role: TextRole,
        font_dp: f32,
        hex: &str,
    ) {
        if max_w <= 1.0 {
            return;
        }
        let rgb = parse_hex_rgb(hex).unwrap_or((200, 200, 200));
        self.push((text, x, y, max_w, role, font_dp, rgb));
    }
}

/// Draw an icon paired with a sanitized zero-underscore entity label.
#[allow(clippy::too_many_arguments)]
pub fn draw_entity_label(
    pm: &mut PixmapMut<'_>,
    icons: &BrandIconPool,
    texts: &mut impl TextPush,
    icon: IconRef<'_>,
    label: &str,
    rect_dp: [f32; 4],
    icon_dp: f32,
    role: TextRole,
    font_dp: f32,
    hex: &str,
    scale: f32,
    is_dark: bool,
) {
    let [x, y, w, h] = rect_dp;
    draw_resolved_icon_dp(
        pm,
        icons,
        icon,
        x,
        y + (h - icon_dp) * 0.5,
        icon_dp,
        scale,
        is_dark,
    );
    let gap = 6.0;
    let tx = x + icon_dp + gap;
    texts.push_entry(
        sanitize_display_label(label),
        [tx, y, (w - icon_dp - gap).max(0.0), h],
        role,
        font_dp,
        hex,
    );
}

pub fn draw_surface_card(
    pm: &mut PixmapMut<'_>,
    [x, y, w, h]: [f32; 4],
    scale: f32,
    pal: &SemanticPalette,
) {
    draw_card(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        Space::CARD_R * scale,
        hex_color(pal.card, 255),
        hex_color(pal.border, 255),
    );
}

#[allow(clippy::too_many_arguments)]
pub fn draw_pill_badge(
    pm: &mut PixmapMut<'_>,
    texts: &mut impl TextPush,
    [x, y, w, h]: [f32; 4],
    bg_hex: &str,
    fg_hex: &str,
    label: &str,
    scale: f32,
) {
    fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        h * 0.5 * scale,
        hex_color(bg_hex, 255),
    );
    texts.push_entry(
        sanitize_display_label(label),
        [x + 6.0, y + 1.0, (w - 12.0).max(0.0), (h - 2.0).max(0.0)],
        TextRole::Body,
        10.0,
        fg_hex,
    );
}

pub fn draw_section_header(
    texts: &mut impl TextPush,
    title: &str,
    rect_dp: [f32; 4],
    pal: &SemanticPalette,
) {
    texts.push_entry(
        sanitize_display_label(title),
        rect_dp,
        TextRole::SubheadLatin,
        13.0,
        pal.text,
    );
}

pub fn draw_kv_row(
    texts: &mut impl TextPush,
    key: &str,
    val: &str,
    [x, y, w, h]: [f32; 4],
    pal: &SemanticPalette,
) {
    let kw = (w * 0.42).max(40.0);
    texts.push_entry(
        sanitize_display_label(key),
        [x, y, kw, h],
        TextRole::Body,
        12.0,
        pal.muted,
    );
    texts.push_entry(
        sanitize_display_label(val),
        [x + kw, y, (w - kw).max(0.0), h],
        TextRole::Body,
        12.0,
        pal.text,
    );
}
