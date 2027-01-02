#![forbid(unsafe_code)]

//! Reusable `tiny-skia` form primitives for the 5-tab hybrid Settings Center:
//! - `CollapsibleSection` (`HairlineSeam` + `>=32dp` header + `2dp` left `border_subtle` guide)
//! - Native borderless `EDIT` field frame (`7dp` `1px` `field_outline`/`focus`/`error` + eye toggle)
//! - `ToggleSwitch`, `Checkbox`, `BadgePill`, `FeedbackBanner`, `WellBlock`

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_seam, estimate_text_width_dp, fit_dp, push_text, push_text_centered, HitAction, HitRegion,
    TextBufItem,
};
use crate::render::canvas::{draw_card, fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::render::icons::stroke_line;
use crate::render::surface_tokens::{rgba_color, SoftMainTokens};
use crate::win32_sys::dwrite::TextRole;

#[allow(dead_code)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BadgeTone {
    Info,
    Warning,
    Error,
    Success,
    Muted,
}

/// Shared width calculation for `draw_badge_pill` so right-aligned callers match 100%.
pub fn badge_pill_width(label: &str) -> f32 {
    (estimate_text_width_dp(label, 11.0) + 20.0).clamp(48.0, 180.0)
}

#[allow(clippy::too_many_arguments)]
pub fn draw_badge_pill(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    x: f32,
    y: f32,
    label: &str,
    tone: BadgeTone,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let soft = SoftMainTokens::resolve(palette.name == "dark");
    let is_hc = crate::render::palette_presets::active_frame_palette()
        == crate::state_dashboard::PaletteId::Hc;
    let (bg, mut border, fg) = match tone {
        BadgeTone::Info => (palette.status_info_tint, None, palette.status_info_text),
        BadgeTone::Warning => (
            palette.status_warning_tint,
            Some(rgba_color(soft.warning_border)),
            palette.status_warning_text,
        ),
        BadgeTone::Error => (
            palette.danger_bg,
            Some(rgba_color(soft.error_border)),
            palette.danger_text,
        ),
        BadgeTone::Success => (
            palette.status_ok_tint,
            (palette.name == "dark").then(|| hex_color("#34A86B", 255)),
            palette.status_ok_text,
        ),
        BadgeTone::Muted => (palette.well_inset, None, palette.muted),
    };
    if is_hc {
        border = Some(hex_color(palette.border, 255));
    }
    let w = badge_pill_width(label);
    let h = 22.0;
    fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        11.0 * scale,
        hex_color(bg, 255),
    );
    if let Some(bd) = border {
        stroke_rounded_rect(
            pm,
            x * scale,
            y * scale,
            w * scale,
            h * scale,
            11.0 * scale,
            1.0,
            bd,
        );
    }
    let text_fit = fit_dp(label, w - 12.0, 11.0);
    push_text_centered(
        texts,
        text_fit,
        x,
        y + 3.0,
        w,
        16.0,
        TextRole::BodyBold,
        11.0,
        fg,
    );
    w
}

#[allow(clippy::too_many_arguments)]
pub fn draw_feedback_banner(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    x: f32,
    y: f32,
    w: f32,
    message: &str,
    is_error: bool,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let soft = SoftMainTokens::resolve(palette.name == "dark");
    let (bg, border, fg) = if is_error {
        (
            palette.danger_bg,
            rgba_color(soft.error_border),
            palette.danger_text,
        )
    } else {
        (
            palette.well_inset,
            rgba_color(soft.border),
            palette.accent_link,
        )
    };
    let h = 36.0;
    draw_card(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        8.0 * scale,
        hex_color(bg, 255),
        border,
    );
    push_text(
        texts,
        fit_dp(message, w - 24.0, 11.0),
        x + 12.0,
        y + 10.0,
        w - 24.0,
        16.0,
        TextRole::BodyBold,
        11.0,
        fg,
    );
    h
}

/// Draw a `CollapsibleSection` header (`HairlineSeam` + `>=32dp` clickable row + badge).
/// Returns `(content_start_y, guide_x)`. Call [`draw_collapsible_guide`] after drawing body.
#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub fn draw_collapsible_header(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    section_key: &'static str,
    x: f32,
    y: f32,
    w: f32,
    title: &str,
    summary: Option<&str>,
    badge: Option<(&str, BadgeTone)>,
    expanded: bool,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    draw_collapsible_header_with_vp(
        pm,
        texts,
        hits,
        section_key,
        x,
        y,
        w,
        title,
        summary,
        badge,
        expanded,
        f32::INFINITY,
        scale,
        palette,
    )
}

/// Variant of [`draw_collapsible_header`] that atomically skips drawing and hit registration
/// when the header bottom exceeds `viewport_bot + 1.0`, while returning full layout height.
#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub fn draw_collapsible_header_with_vp(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    section_key: &'static str,
    x: f32,
    y: f32,
    w: f32,
    title: &str,
    summary: Option<&str>,
    badge: Option<(&str, BadgeTone)>,
    expanded: bool,
    viewport_bot: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let hy = y + 2.0;
    let hh = 34.0;
    let next_y = hy + hh + 6.0;
    if hy + hh > viewport_bot + 1.0 {
        return next_y;
    }
    draw_seam(pm, x, y, w, scale, palette);
    let sec_act = HitAction::SettingsToggleSection(section_key.to_string());
    let (ht, pt) = crate::main_window::anim::frame_hover_press(&sec_act);
    let ins = crate::main_window::anim::press_inset_px(pt, scale) / scale.max(0.5);
    let open_t = crate::main_window::tokens_share::frame_section_open_t(section_key, expanded);
    if open_t > 0.01 || ht > 0.01 || pt > 0.01 {
        let a = (110.0 * open_t + 55.0 * ht + 40.0 * pt)
            .round()
            .clamp(0.0, 255.0) as u8;
        fill_rounded_rect(
            pm,
            (x + ins) * scale,
            (hy + ins) * scale,
            (w - ins * 2.0) * scale,
            (hh - ins * 2.0) * scale,
            8.0 * scale,
            hex_color(palette.well_inset, a),
        );
    }
    crate::render::icons::draw_chevron_rotated(
        pm,
        (x + 14.0) * scale,
        (hy + hh * 0.5) * scale,
        11.0 * scale,
        open_t * 90.0,
        hex_color(palette.muted, 255),
    );
    let mut right_edge = x + w - 8.0;
    if let Some((b_label, b_tone)) = badge {
        let est_w = badge_pill_width(b_label);
        let bx = right_edge - est_w;
        draw_badge_pill(pm, texts, bx, hy + 7.0, b_label, b_tone, scale, palette);
        right_edge = bx - 8.0;
    }
    let mut title_right = right_edge;
    if !expanded {
        if let Some(sum) = summary.filter(|s| !s.is_empty()) {
            let max_sw = (w * 0.38).min((right_edge - (x + 26.0 + 68.0)).max(0.0));
            if max_sw >= 36.0 {
                let sum_fit = fit_dp(sum, max_sw, 11.0);
                let sw = estimate_text_width_dp(&sum_fit, 11.0).min(max_sw);
                let sum_x = right_edge - sw;
                push_text(
                    texts,
                    sum_fit,
                    sum_x,
                    hy + 10.0,
                    sw,
                    16.0,
                    TextRole::Body,
                    11.0,
                    palette.muted,
                );
                title_right = sum_x - 8.0;
            }
        }
    }
    let title_w = (title_right - (x + 26.0)).max(60.0);
    push_text(
        texts,
        fit_dp(title, title_w, 13.0),
        x + 26.0,
        hy + 8.0,
        title_w,
        18.0,
        TextRole::BodyBold,
        13.0,
        palette.text,
    );
    hits.push(HitRegion {
        x,
        y: hy,
        w,
        h: hh,
        action: sec_act,
        tooltip: None,
    });
    hy + hh + 6.0
}

/// Draw the `2dp` left `border_subtle` vertical guide line alongside an expanded section body.
pub fn draw_collapsible_guide(
    pm: &mut PixmapMut<'_>,
    x: f32,
    y_top: f32,
    y_bottom: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    if y_bottom <= y_top + 2.0 {
        return;
    }
    let gx = (x + 12.0) * scale;
    let soft = SoftMainTokens::resolve(palette.name == "dark");
    stroke_line(
        pm,
        &[(gx, y_top * scale), (gx, y_bottom * scale)],
        2.0 * scale,
        rgba_color(soft.border),
    );
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub fn draw_toggle_switch(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    x: f32,
    y: f32,
    w: f32,
    label: &str,
    checked: bool,
    action: HitAction,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let h = 28.0;
    let (ht, pt) = crate::main_window::anim::frame_hover_press(&action);
    if ht > 0.01 || pt > 0.01 {
        let a = (48.0 * ht + 36.0 * pt).round().clamp(1.0, 120.0) as u8;
        fill_rounded_rect(
            pm,
            (x - 4.0) * scale,
            y * scale,
            (w + 8.0) * scale,
            h * scale,
            6.0 * scale,
            hex_color(palette.well_inset, a),
        );
    }
    let ins = crate::main_window::anim::press_inset_px(pt, scale) / scale.max(0.5);
    push_text(
        texts,
        fit_dp(label, w - 50.0, 12.0),
        x,
        y + 5.0,
        (w - 50.0).max(40.0),
        18.0,
        TextRole::Body,
        12.0,
        palette.text,
    );
    let sw = 38.0;
    let sh = 20.0;
    let sx = x + w - sw + ins;
    let sy = y + 4.0 + ins;
    let t = crate::main_window::anim::frame_toggle_t(
        crate::main_window::anim::hit_action_key(&action),
        checked,
    );
    let soft = SoftMainTokens::resolve(palette.name == "dark");
    crate::render::layout_kit::draw_switch_pill_t(
        pm,
        sx * scale,
        sy * scale,
        (sw - ins * 2.0) * scale,
        (sh - ins * 2.0) * scale,
        3.0 * scale,
        t,
        rgba_color(soft.toggle_off_track),
        hex_color(palette.button_top, 255),
        hex_color(palette.button_text, 255),
    );
    hits.push(HitRegion {
        x,
        y,
        w,
        h,
        action,
        tooltip: None,
    });
    h
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub fn draw_checkbox(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    x: f32,
    y: f32,
    w: f32,
    label: &str,
    checked: bool,
    action: HitAction,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let h = 24.0;
    let (ht, pt) = crate::main_window::anim::frame_hover_press(&action);
    let ins = crate::main_window::anim::press_inset_px(pt, scale) / scale.max(0.5);
    if ht > 0.01 || pt > 0.01 {
        let a = (44.0 * ht + 32.0 * pt).round().clamp(1.0, 110.0) as u8;
        fill_rounded_rect(
            pm,
            (x - 4.0) * scale,
            y * scale,
            (w + 8.0) * scale,
            h * scale,
            6.0 * scale,
            hex_color(palette.well_inset, a),
        );
    }
    let bx = x + ins;
    let by = y + 4.0 + ins;
    let bs = (16.0 - ins * 2.0).max(10.0);
    let fill = if checked {
        palette.button_top
    } else {
        palette.field
    };
    let soft = SoftMainTokens::resolve(palette.name == "dark");
    let border = if checked {
        hex_color(palette.accent, 255)
    } else {
        rgba_color(soft.field_outline)
    };
    fill_rounded_rect(
        pm,
        bx * scale,
        by * scale,
        bs * scale,
        bs * scale,
        4.0 * scale,
        hex_color(fill, 255),
    );
    stroke_rounded_rect(
        pm,
        bx * scale,
        by * scale,
        bs * scale,
        bs * scale,
        4.0 * scale,
        1.0,
        border,
    );
    if checked {
        crate::render::icons::draw_checkmark(
            pm,
            (bx + bs * 0.5) * scale,
            (by + bs * 0.5) * scale,
            9.5 * scale,
            hex_color(palette.button_text, 255),
        );
    }
    push_text(
        texts,
        fit_dp(label, w - 24.0, 11.0),
        x + 22.0,
        y + 4.0,
        (w - 24.0).max(24.0),
        16.0,
        TextRole::Body,
        11.0,
        palette.text,
    );
    hits.push(HitRegion {
        x,
        y,
        w,
        h,
        action,
        tooltip: None,
    });
    h
}

#[path = "edit_field.rs"]
mod edit_field;
pub use self::edit_field::{
    draw_edit_field, draw_edit_field_with_label_w, draw_vault_edit_field, vault_edit_extra_h,
    VaultEditMeta,
};
