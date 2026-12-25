#![forbid(unsafe_code)]

//! macOS Sequoia (`v1.1-frozen` `D-37`) Inset Grouped cards, `1px` inset hairlines,
//! capsule model chips, and `D-35` high-contrast cyan `"Bot"` badge pill for Settings.

use tiny_skia::{Color, PixmapMut};
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{fit_dp, push_text, HitAction, HitRegion, TextBufItem};
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::render::gradients::{draw_soft_card, stroke_top_rim};
use crate::render::icons::{draw_bot_glyph, stroke_line};
use crate::win32_sys::dwrite::TextRole;

/// Draw an Inset Grouped `12dp` Settings card with 2-stop fill/border and `1px` top specular rim.
/// Strictly zero shadow in Dark mode (`D-14`).
#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn draw_settings_group_card(
    pm: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    selected: bool,
    scale: f32,
    is_dark: bool,
    palette: &SemanticPalette,
) {
    let rad = 12.0 * scale;
    let fill = [
        hex_color(palette.card_top, 255),
        hex_color(palette.card_bottom, 255),
    ];
    let border = if selected {
        [
            hex_color(palette.accent, 255),
            hex_color(palette.accent_active, 255),
        ]
    } else if is_dark {
        [
            Color::from_rgba8(255, 255, 255, 28),
            Color::from_rgba8(255, 255, 255, 10),
        ]
    } else {
        [
            Color::from_rgba8(15, 23, 42, 15),
            Color::from_rgba8(15, 23, 42, 33),
        ]
    };
    draw_soft_card(
        pm,
        [x * scale, y * scale, w * scale, h * scale, rad],
        fill,
        border,
        is_dark,
    );
    let rim_col = if is_dark {
        Color::from_rgba8(255, 255, 255, 26)
    } else {
        Color::from_rgba8(255, 255, 255, 220)
    };
    stroke_top_rim(pm, x * scale, y * scale, w * scale, rad, rim_col);
}

/// Draw a `1px` inset hairline separator inside a grouped Settings card.
#[inline(never)]
pub(super) fn draw_inset_hairline(
    pm: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    inset_dp: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    let x0 = (x + inset_dp) * scale;
    let x1 = (x + w - inset_dp) * scale;
    if x1 <= x0 + 1.0 {
        return;
    }
    let py = (y * scale).round() + 0.5;
    stroke_line(pm, &[(x0, py), (x1, py)], 1.0, hex_color(palette.seam, 255));
}

/// Draw the `D-35` cyan high-contrast `"Bot"` capsule badge (`draw_bot_glyph` + `"Bot"`).
/// Uses pure integer font/glyph sizes `>= 10dp` (`gate_r6_2`).
#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn draw_bot_badge_pill(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    x: f32,
    y: f32,
    scale: f32,
    is_dark: bool,
) -> f32 {
    let (bg, border, fg_hex, fg_col) = if is_dark {
        (
            hex_color("#153438", 255),
            Color::from_rgba8(45, 212, 191, 140),
            "#67E8F9",
            hex_color("#67E8F9", 255),
        )
    } else {
        (
            hex_color("#E0F2F1", 255),
            hex_color("#0F766E", 255),
            "#0D5C56",
            hex_color("#0D5C56", 255),
        )
    };
    let w = 46.0;
    let h = 20.0;
    let r = h * 0.5;
    fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        r * scale,
        bg,
    );
    stroke_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        r * scale,
        1.0,
        border,
    );
    draw_bot_glyph(
        pm,
        (x + 11.0) * scale,
        (y + 10.0) * scale,
        11.0 * scale,
        fg_col,
    );
    push_text(
        texts,
        "Bot",
        x + 20.0,
        y + 3.0,
        24.0,
        14.0,
        TextRole::BodyBold,
        10.0,
        fg_hex,
    );
    hits.push(HitRegion {
        x,
        y,
        w,
        h,
        action: HitAction::None,
        tooltip: Some(vec!["Orca 机器人".to_string()]),
    });
    w
}

/// Draw a true `r = h/2` capsule chip for fetched model suggestions (`D-37`).
#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn draw_model_pill_chip(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    label: &str,
    active: bool,
    action: HitAction,
    scale: f32,
    palette: &SemanticPalette,
) {
    let r = h * 0.5;
    let (bg, border, fg) = if active {
        (palette.button_top, palette.button_top, palette.button_text)
    } else {
        (palette.well_inset, palette.border, palette.text_secondary)
    };
    fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        r * scale,
        hex_color(bg, 255),
    );
    stroke_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        r * scale,
        1.0,
        hex_color(border, 255),
    );
    push_text(
        texts,
        fit_dp(label, (w - 14.0).max(20.0), 10.0),
        x + 7.0,
        y + ((h - 14.0) * 0.5).max(1.0),
        (w - 14.0).max(20.0),
        14.0,
        if active {
            TextRole::BodyBold
        } else {
            TextRole::Body
        },
        10.0,
        fg,
    );
    hits.push(HitRegion {
        x,
        y,
        w,
        h,
        action,
        tooltip: None,
    });
}
