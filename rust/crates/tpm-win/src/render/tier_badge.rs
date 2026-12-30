#![forbid(unsafe_code)]

//! `D-60c` Plan 3-level borderless tonal tier badge pills (`Entry / Standard / Top`).
//! Zero hardcoded neon hexes; HC adds a crisp `1px` border (`>= 4.5:1`).
//! Strictly hidden (returns `0.0`) when `plan_tier` is `None` or blank (Gate 0 honesty).

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;
use tpm_core::providers::models::{classify_plan_tier_bucket, PlanTierBucket};

use crate::main_window::controls::{estimate_text_width_dp, push_text_centered, TextBufItem};
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::render::palette_presets::resolve_tier_badge_colors;
use crate::state_dashboard::PaletteId;
use crate::surfaces::{hex_rgb, TextRow};
use crate::win32_sys::dwrite::TextRole;

/// Compute `(bg_hex, fg_hex, optional_hc_border_hex)` for a canonical tier label.
pub(crate) fn tier_pill_colors(
    tier: &str,
    is_dark: bool,
    pid: PaletteId,
    palette: &SemanticPalette,
) -> (&'static str, &'static str, Option<&'static str>) {
    let hc_border = (pid == PaletteId::Hc).then_some(palette.border);
    match classify_plan_tier_bucket(tier) {
        PlanTierBucket::Entry => (palette.well_inset, palette.text_secondary, hc_border),
        PlanTierBucket::Standard => resolve_tier_badge_colors(is_dark, pid),
        PlanTierBucket::Top => (palette.button_top, palette.button_text, hc_border),
    }
}

/// Normalize optional `plan_tier` value; returns `None` when absent/blank (zero placeholder).
pub(crate) fn visible_plan_tier(plan_tier: Option<&str>) -> Option<&str> {
    plan_tier.map(str::trim).filter(|s| !s.is_empty())
}

/// Width (dp) of a tier pill rendered at `font_dp`.
pub(crate) fn tier_badge_width_dp(tier: &str, font_dp: f32) -> f32 {
    let pad = if font_dp >= 11.0 { 12.0 } else { 10.0 };
    (estimate_text_width_dp(tier, font_dp) + pad).clamp(32.0, 96.0)
}

/// Draw an `18dp`-high Main Window tier pill right of `acc.name`. Returns consumed width (`0.0` if hidden).
#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_tier_badge_main(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    plan_tier: Option<&str>,
    x: f32,
    y: f32,
    max_w: f32,
    scale: f32,
    is_dark: bool,
    pid: PaletteId,
    palette: &SemanticPalette,
) -> f32 {
    let Some(tier) = visible_plan_tier(plan_tier) else {
        return 0.0;
    };
    let pw = tier_badge_width_dp(tier, 11.0);
    if pw > max_w {
        return 0.0;
    }
    let h = 18.0_f32;
    let (bg, fg, border) = tier_pill_colors(tier, is_dark, pid, palette);
    fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        pw * scale,
        h * scale,
        9.0 * scale,
        hex_color(bg, 255),
    );
    if let Some(bhex) = border {
        stroke_rounded_rect(
            pm,
            x * scale,
            y * scale,
            pw * scale,
            h * scale,
            9.0 * scale,
            1.0,
            hex_color(bhex, 255),
        );
    }
    push_text_centered(
        texts,
        tier,
        x,
        y + 1.0,
        pw,
        16.0,
        TextRole::BodyMedium,
        11.0,
        fg,
    );
    pw
}

/// Draw a compact `15dp`-high Desktop Card tier pill. Returns consumed width (`0.0` if hidden).
#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_tier_badge_card(
    pm: &mut PixmapMut<'_>,
    items: &mut Vec<TextRow>,
    mask: &mut u64,
    plan_tier: Option<&str>,
    x: f32,
    y: f32,
    max_w: f32,
    scale: f32,
    is_dark: bool,
    pid: PaletteId,
    palette: &SemanticPalette,
) -> f32 {
    let Some(tier) = visible_plan_tier(plan_tier) else {
        return 0.0;
    };
    let pw = tier_badge_width_dp(tier, 10.0);
    if pw > max_w {
        return 0.0;
    }
    let h = 15.0_f32;
    let (bg, fg, border) = tier_pill_colors(tier, is_dark, pid, palette);
    fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        pw * scale,
        h * scale,
        7.5 * scale,
        hex_color(bg, 255),
    );
    if let Some(bhex) = border {
        stroke_rounded_rect(
            pm,
            x * scale,
            y * scale,
            pw * scale,
            h * scale,
            7.5 * scale,
            1.0,
            hex_color(bhex, 255),
        );
    }
    let idx = items.len();
    if idx < 64 {
        *mask |= 1u64 << idx;
    }
    items.push((
        tier.to_string(),
        x,
        y + 0.5,
        pw,
        TextRole::BodyMedium,
        10.0,
        hex_rgb(fg),
    ));
    pw
}
