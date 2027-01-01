#![forbid(unsafe_code)]

//! macOS Sequoia (`v1.1-frozen` `D-37`) Inset Grouped cards, `1px` inset hairlines,
//! capsule model chips, and `D-35` high-contrast cyan `"Bot"` badge pill for Settings.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{push_text_centered, HitAction, HitRegion, TextBufItem};
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::render::canvas_chrome::stroke_soft_top_rim;
use crate::render::gradients::draw_soft_card;
use crate::render::icons::draw_bot_glyph;
use crate::render::surface_tokens::{rgba_color, BotBadgeTokens, SoftMainTokens};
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
    let soft = SoftMainTokens::resolve(is_dark);
    let fill = if selected {
        [
            rgba_color(soft.selected_acc_bg),
            rgba_color(soft.selected_acc_bg),
        ]
    } else {
        [
            hex_color(palette.card_top, 255),
            hex_color(palette.card_bottom, 255),
        ]
    };
    let border = if selected {
        [
            rgba_color(soft.selected_acc_border),
            rgba_color(soft.selected_acc_border),
        ]
    } else {
        [
            rgba_color(soft.card_border_top),
            rgba_color(soft.card_border_bottom),
        ]
    };
    draw_soft_card(
        pm,
        [x * scale, y * scale, w * scale, h * scale, rad],
        fill,
        border,
        is_dark,
    );
    stroke_soft_top_rim(
        pm,
        x * scale,
        y * scale + 1.0,
        w * scale,
        rad,
        rgba_color(soft.card_top_rim),
    );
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
    let soft = SoftMainTokens::resolve(palette.name == "dark");
    crate::render::layout_kit::draw_hairline(
        pm,
        x + inset_dp,
        x + w - inset_dp,
        y,
        scale,
        rgba_color(soft.hairline_card),
    );
}

/// Draw the `D-35` cyan high-contrast `"Bot"` capsule badge (`draw_bot_glyph` + `"Bot"`).
/// Uses pure integer font/glyph sizes `>= 10dp` (`gate_r6_2`) and borderless tonal fill (`v1.4-frozen`).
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
    let bt = BotBadgeTokens::resolve(is_dark);
    let (bg, fg_hex, fg_col) = (rgba_color(bt.bg), bt.fg_hex, rgba_color(bt.fg));
    let w = 48.0;
    let h = 22.0;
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
    if crate::render::palette_presets::active_frame_palette()
        == crate::state_dashboard::PaletteId::Hc
    {
        stroke_rounded_rect(
            pm,
            x * scale,
            y * scale,
            w * scale,
            h * scale,
            r * scale,
            1.0,
            fg_col,
        );
    }
    draw_bot_glyph(
        pm,
        (x + 12.0) * scale,
        (y + 11.0) * scale,
        11.0 * scale,
        fg_col,
    );
    push_text_centered(
        texts,
        "Bot",
        x + 18.0,
        y + 4.0,
        26.0,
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
