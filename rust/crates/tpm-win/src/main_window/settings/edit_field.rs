#![forbid(unsafe_code)]

//! Native borderless `EDIT` field frame renderer extracted from `components.rs`.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{fit_dp, push_text, HitAction, HitRegion, TextBufItem};
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::edit_host::EditFieldSpec;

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
    let soft = crate::render::surface_tokens::SoftMainTokens::resolve(palette.name == "dark");
    let border_col = if error_msg.is_some() {
        hex_color(palette.danger_border, 255)
    } else {
        crate::render::surface_tokens::rgba_color(soft.field_outline)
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
            border_col,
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
            fy + fh + 6.0,
            w,
            14.0,
            TextRole::Body,
            11.0,
            palette.danger_text,
        );
        fh + 18.0 + 26.0
    } else {
        fh + 18.0 + 6.0
    }
}
