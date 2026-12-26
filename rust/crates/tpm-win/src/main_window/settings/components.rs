#![forbid(unsafe_code)]

//! Reusable `tiny-skia` form primitives for the 5-tab hybrid Settings Center:
//! - `CollapsibleSection` (`HairlineSeam` + `>=32dp` header + `2dp` left `border_subtle` guide)
//! - Native borderless `EDIT` field frame (`7dp` `1px` `field_outline`/`focus`/`error` + eye toggle)
//! - `ToggleSwitch`, `Checkbox`, `BadgePill`, `FeedbackBanner`, `WellBlock`

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_seam, estimate_text_width_dp, fit_dp, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::render::canvas::{draw_card, fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::render::icons::stroke_line;
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::edit_host::EditFieldSpec;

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
    let (bg, border, fg) = match tone {
        BadgeTone::Info => (
            palette.status_info_tint,
            palette.accent,
            palette.status_info_text,
        ),
        BadgeTone::Warning => (
            palette.status_warning_tint,
            palette.warning,
            palette.status_warning_text,
        ),
        BadgeTone::Error => (
            palette.danger_bg,
            palette.danger_border,
            palette.danger_text,
        ),
        BadgeTone::Success => (
            palette.status_ok_tint,
            palette.success,
            palette.status_ok_text,
        ),
        BadgeTone::Muted => (palette.well_inset, palette.border_subtle, palette.muted),
    };
    let w = badge_pill_width(label);
    let h = 20.0;
    fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        10.0 * scale,
        hex_color(bg, 255),
    );
    stroke_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        10.0 * scale,
        1.0,
        hex_color(border, 255),
    );
    let text_fit = fit_dp(label, w - 12.0, 11.0);
    let text_w = (estimate_text_width_dp(&text_fit, 11.0) / 1.06).min(w - 10.0);
    let tx = x + ((w - text_w) * 0.5).max(4.0);
    push_text(
        texts,
        text_fit,
        tx,
        y + 3.0,
        (w - (tx - x)).max(12.0),
        14.0,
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
    let (bg, border, fg) = if is_error {
        (
            palette.danger_bg,
            palette.danger_border,
            palette.danger_text,
        )
    } else {
        (palette.well_inset, palette.accent, palette.accent_link)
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
        hex_color(border, 255),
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
    draw_seam(pm, x, y, w, scale, palette);
    let hy = y + 2.0;
    let hh = 34.0;
    let open_t = crate::main_window::tokens_share::frame_section_open_t(section_key, expanded);
    if open_t > 0.01 {
        let a = (110.0 * open_t).round().clamp(0.0, 255.0) as u8;
        fill_rounded_rect(
            pm,
            x * scale,
            hy * scale,
            w * scale,
            hh * scale,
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
    push_text(
        texts,
        title,
        x + 26.0,
        hy + 8.0,
        w * 0.55,
        18.0,
        TextRole::BodyBold,
        13.0,
        palette.text,
    );
    let mut right_edge = x + w - 8.0;
    if let Some((b_label, b_tone)) = badge {
        let est_w = badge_pill_width(b_label);
        let bx = right_edge - est_w;
        draw_badge_pill(pm, texts, bx, hy + 7.0, b_label, b_tone, scale, palette);
        right_edge = bx - 8.0;
    }
    if !expanded {
        if let Some(sum) = summary.filter(|s| !s.is_empty()) {
            let sw = (right_edge - (x + w * 0.45)).max(40.0);
            push_text(
                texts,
                fit_dp(sum, sw, 11.0),
                right_edge - sw,
                hy + 10.0,
                sw,
                16.0,
                TextRole::Body,
                11.0,
                palette.muted,
            );
        }
    }
    hits.push(HitRegion {
        x,
        y: hy,
        w,
        h: hh,
        action: HitAction::SettingsToggleSection(section_key.to_string()),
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
    stroke_line(
        pm,
        &[(gx, y_top * scale), (gx, y_bottom * scale)],
        2.0 * scale,
        hex_color(palette.border_subtle, 255),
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
    let sx = x + w - sw;
    let sy = y + 4.0;
    let t = crate::main_window::anim::frame_toggle_t(
        crate::main_window::anim::hit_action_key(&action),
        checked,
    );
    crate::render::layout_kit::draw_switch_pill_t(
        pm,
        sx * scale,
        sy * scale,
        sw * scale,
        sh * scale,
        3.0 * scale,
        t,
        hex_color(palette.field_outline, 255),
        hex_color(palette.button_top, 255),
        hex_color(palette.button_text, 255),
        None,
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
    let bx = x;
    let by = y + 4.0;
    let bs = 16.0;
    let fill = if checked {
        palette.button_top
    } else {
        palette.field
    };
    let border = if checked {
        palette.accent
    } else {
        palette.field_outline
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
        hex_color(border, 255),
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

/// Draw a `7dp` `1px` `field_outline`/`focus`/`error` rounded frame for a native borderless `EDIT`
/// control, optional password eye toggle (narrowing `EDIT` right edge), and `FieldError` label.
/// Returns total row height consumed (in `dp`).
#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub fn draw_edit_field(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    edits: &mut Vec<EditFieldSpec>,
    id: u16,
    label: &str,
    value: &str,
    placeholder: &str,
    x: f32,
    y: f32,
    w: f32,
    password: bool,
    revealed: bool,
    error_msg: Option<&str>,
    shake_dx_dp: f32,
    viewport_top_dp: f32,
    viewport_bot_dp: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let sx = x + shake_dx_dp;
    push_text(
        texts,
        label,
        sx,
        y,
        w,
        16.0,
        TextRole::Body,
        11.0,
        palette.muted,
    );
    let fy = y + 18.0;
    let fh = 29.0;
    let (sidebar_w_dp, w_dp, edits_deferred) =
        crate::main_window::body_clip::current_edit_x_bounds();
    let section_deferred = crate::main_window::tokens_share::frame_section_edits_deferred();
    let visual_visible = crate::main_window::body_clip::is_edit_visual_visible(
        sx,
        w,
        fy,
        fh,
        sidebar_w_dp,
        w_dp,
        viewport_top_dp,
        viewport_bot_dp,
        edits_deferred,
    );
    let border_hex = if error_msg.is_some() {
        palette.danger_border
    } else {
        palette.field_outline
    };
    if visual_visible {
        fill_rounded_rect(
            pm,
            sx * scale,
            fy * scale,
            w * scale,
            fh * scale,
            8.0 * scale,
            hex_color(palette.field, 255),
        );
        stroke_rounded_rect(
            pm,
            sx * scale,
            fy * scale,
            w * scale,
            fh * scale,
            8.0 * scale,
            1.0,
            hex_color(border_hex, 255),
        );
    }

    let eye_reserve = if password {
        if visual_visible {
            let ex = sx + w - 28.0;
            let ey = fy + 5.0;
            push_text(
                texts,
                if revealed { "隐藏" } else { "显示" },
                ex - 4.0,
                ey + 2.0,
                28.0,
                15.0,
                TextRole::Body,
                10.0,
                palette.accent_link,
            );
            hits.push(HitRegion {
                x: ex - 4.0,
                y: fy,
                w: 30.0,
                h: fh,
                action: HitAction::SettingsToggleReveal(id),
                tooltip: None,
            });
        }
        30.0
    } else {
        0.0
    };

    if visual_visible && section_deferred {
        let (preview, color) = if !value.is_empty() {
            let txt = if password && !revealed {
                "••••••"
            } else {
                value
            };
            (txt, palette.text)
        } else {
            (placeholder, palette.muted)
        };
        if !preview.is_empty() {
            let pw = (w - 16.0 - eye_reserve).max(8.0);
            push_text(
                texts,
                fit_dp(preview, pw, 12.0),
                sx + 9.0,
                fy + 6.0,
                pw,
                16.0,
                TextRole::Body,
                12.0,
                color,
            );
        }
    }

    let edit_x = ((sx + 8.0) * scale).round() as i32;
    let edit_y = ((fy + 5.0) * scale).round() as i32;
    let edit_w = ((w - 16.0 - eye_reserve).max(20.0) * scale).round() as i32;
    let edit_h = ((fh - 10.0).max(14.0) * scale).round() as i32;
    let frame_w_px = (w * scale).round().max(4.0) as i32;
    edits.push(EditFieldSpec {
        id,
        x_px: edit_x,
        y_px: edit_y,
        w_px: edit_w,
        h_px: edit_h,
        frame_w_px,
        value: value.to_string(),
        placeholder: placeholder.to_string(),
        password,
        revealed,
        visible: visual_visible && !section_deferred,
    });

    if let Some(err) = error_msg {
        push_text(
            texts,
            fit_dp(err, w, 11.0),
            sx + 2.0,
            fy + fh + 3.0,
            w,
            14.0,
            TextRole::Body,
            11.0,
            palette.danger_text,
        );
        fh + 18.0 + 18.0
    } else {
        fh + 18.0 + 6.0
    }
}
