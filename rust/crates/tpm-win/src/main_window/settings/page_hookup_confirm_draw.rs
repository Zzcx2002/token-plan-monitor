#![forbid(unsafe_code)]

//! Drawing primitives for `page_hookup_confirm.rs` (keeps both modules well under `600 LOC`).

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    fit_dp, push_text, push_text_centered, HitAction, HitRegion, TextBufItem,
};
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::win32_sys::dwrite::TextRole;

#[inline(never)]
pub(super) fn wrap_zh_lines(text: &str, max_chars: usize) -> Vec<String> {
    let limit = max_chars.max(16);
    let mut lines = Vec::new();
    let mut cur = String::new();
    for ch in text.chars() {
        cur.push(ch);
        if cur.chars().count() >= limit {
            lines.push(std::mem::take(&mut cur));
        }
    }
    if !cur.is_empty() {
        lines.push(cur);
    }
    lines
}

#[inline(never)]
pub(super) fn alert_strip_height(w: f32, msg: &str) -> f32 {
    let chars_per_line = ((w - 24.0) / 11.0).floor().max(18.0) as usize;
    let lines = wrap_zh_lines(msg, chars_per_line);
    14.0 + lines.len() as f32 * 15.0
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn draw_alert_strip(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    x: f32,
    y: f32,
    w: f32,
    msg: &str,
    is_red: bool,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let chars_per_line = ((w - 24.0) / 11.0).floor().max(18.0) as usize;
    let lines = wrap_zh_lines(msg, chars_per_line);
    let h = alert_strip_height(w, msg);
    let (bg, border, fg) = if is_red {
        (
            palette.danger_bg,
            palette.danger_border,
            palette.danger_text,
        )
    } else {
        (
            palette.status_warning_tint,
            palette.warning,
            palette.status_warning_text,
        )
    };
    fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        8.0 * scale,
        hex_color(bg, 255),
    );
    stroke_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        8.0 * scale,
        1.0,
        hex_color(border, 255),
    );
    for (i, line) in lines.iter().enumerate() {
        push_text(
            texts,
            line.clone(),
            x + 12.0,
            y + 7.0 + i as f32 * 15.0,
            w - 24.0,
            15.0,
            TextRole::BodyBold,
            10.5,
            fg,
        );
    }
    h
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn draw_kv_row(
    texts: &mut Vec<TextBufItem>,
    x: f32,
    y: f32,
    w: f32,
    key: &str,
    value: &str,
    val_role: TextRole,
    val_color: &str,
    palette: &SemanticPalette,
) -> f32 {
    push_text(
        texts,
        key,
        x,
        y,
        78.0,
        16.0,
        TextRole::Body,
        11.0,
        palette.muted,
    );
    let vw = (w - 82.0).max(80.0);
    let text = if value.starts_with("http://") || value.starts_with("https://") {
        value.to_string()
    } else {
        fit_dp(value, vw, 11.0)
    };
    push_text(
        texts,
        text,
        x + 82.0,
        y,
        vw,
        16.0,
        val_role,
        11.0,
        val_color,
    );
    22.0
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn draw_cancel_default_focused(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        8.0 * scale,
        hex_color(palette.sec_btn_bg, 255),
    );
    stroke_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        8.0 * scale,
        1.5,
        hex_color(palette.focus, 255),
    );
    push_text_centered(
        texts,
        "取消",
        x + 4.0,
        y + 7.0,
        w - 8.0,
        16.0,
        TextRole::BodyBold,
        11.5,
        palette.text,
    );
    hits.push(HitRegion {
        x,
        y,
        w,
        h,
        action: HitAction::SettingsCancelHookupConfirm,
        tooltip: None,
    });
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn draw_disabled_confirm_btn(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    label: &str,
    scale: f32,
    palette: &SemanticPalette,
) {
    fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        8.0 * scale,
        hex_color(palette.button_disabled, 255),
    );
    let fg = if palette.name == "dark" {
        palette.text_tertiary
    } else {
        palette.text_secondary
    };
    push_text_centered(
        texts,
        label,
        x + 4.0,
        y + 7.0,
        w - 8.0,
        16.0,
        TextRole::BodyBold,
        11.5,
        fg,
    );
}
