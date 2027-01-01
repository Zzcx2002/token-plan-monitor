#![forbid(unsafe_code)]

//! Inline 2-step `"清除密钥"` confirmation bar extracted from `edit_field.rs` (`<= 600 LOC`).

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    push_text, push_text_centered, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::settings::vault_status::{
    CLEAR_CONFIRM_CANCEL_LABEL, CLEAR_CONFIRM_PROMPT, CLEAR_CONFIRM_YES_LABEL,
};
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::render::surface_tokens::{rgba_color, SoftMainTokens};
use crate::win32_sys::dwrite::TextRole;

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_vault_clear_confirm_bar(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    sx: f32,
    bar_y: f32,
    w: f32,
    scale: f32,
    is_dark: bool,
    palette: &SemanticPalette,
) {
    let bar_h = 44.0;
    let soft = SoftMainTokens::resolve(is_dark);
    fill_rounded_rect(
        pm,
        sx * scale,
        bar_y * scale,
        w * scale,
        bar_h * scale,
        8.0 * scale,
        hex_color(palette.status_warning_tint, 255),
    );
    stroke_rounded_rect(
        pm,
        sx * scale,
        bar_y * scale,
        w * scale,
        bar_h * scale,
        8.0 * scale,
        1.0,
        rgba_color(soft.warning_border),
    );
    let btn_y = bar_y + 11.0;
    let yes_w = 64.0;
    let cancel_w = 46.0;
    let yes_x = sx + w - yes_w - 8.0;
    let cancel_x = yes_x - cancel_w - 6.0;
    let prompt_w = (cancel_x - (sx + 10.0) - 8.0).max(80.0);
    let wrapped = crate::main_window::settings::page_hookup_confirm_draw::wrap_zh_lines_dp(
        CLEAR_CONFIRM_PROMPT,
        prompt_w,
        11.0,
    );
    let p_y = if wrapped.len() <= 1 {
        bar_y + 14.0
    } else {
        bar_y + 7.0
    };
    for (i, line) in wrapped.iter().take(2).enumerate() {
        push_text(
            texts,
            line.as_str(),
            sx + 10.0,
            p_y + i as f32 * 15.0,
            prompt_w,
            15.0,
            TextRole::Body,
            11.0,
            palette.text,
        );
    }
    fill_rounded_rect(
        pm,
        cancel_x * scale,
        btn_y * scale,
        cancel_w * scale,
        22.0 * scale,
        6.0 * scale,
        hex_color(palette.well_inset, 255),
    );
    push_text_centered(
        texts,
        CLEAR_CONFIRM_CANCEL_LABEL,
        cancel_x,
        btn_y + 3.0,
        cancel_w,
        16.0,
        TextRole::Body,
        11.0,
        palette.text,
    );
    hits.push(HitRegion {
        x: cancel_x,
        y: btn_y,
        w: cancel_w,
        h: 22.0,
        action: HitAction::SettingsCancelClearSecret,
        tooltip: None,
    });
    fill_rounded_rect(
        pm,
        yes_x * scale,
        btn_y * scale,
        yes_w * scale,
        22.0 * scale,
        6.0 * scale,
        hex_color(palette.danger_bg, 255),
    );
    push_text_centered(
        texts,
        CLEAR_CONFIRM_YES_LABEL,
        yes_x,
        btn_y + 3.0,
        yes_w,
        16.0,
        TextRole::BodyBold,
        11.0,
        palette.danger_text,
    );
    hits.push(HitRegion {
        x: yes_x,
        y: btn_y,
        w: yes_w,
        h: 22.0,
        action: HitAction::SettingsConfirmClearSecret,
        tooltip: None,
    });
}
