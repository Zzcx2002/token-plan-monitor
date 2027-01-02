#![forbid(unsafe_code)]

//! Native borderless `EDIT` field frame renderer extracted from `components.rs`.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    estimate_text_width_dp, fit_dp, push_text, push_text_centered, HitAction, HitRegion,
    TextBufItem,
};
use crate::main_window::settings::vault_status::{
    masked_hint_if_wide, saved_secret_cue_banner, CLEAR_SECRET_BUTTON_LABEL, SAVED_BADGE_LABEL,
};
#[path = "edit_field_clear.rs"]
mod clear_bar;
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::render::surface_tokens::{rgba_color, SoftMainTokens};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::edit_host::EditFieldSpec;

/// Metadata controlling zero-prefill `D-51` Vault status pill, masked tail, and
/// pure-software inline 2-step `"清除密钥"` confirmation bar (`+0 HWND`, `+0 GDI`).
#[derive(Debug, Clone, Copy, Default)]
pub struct VaultEditMeta<'a> {
    pub saved: bool,
    pub masked_hint: Option<&'a str>,
    pub clear_slot_kind: Option<u8>,
    pub clear_armed: bool,
    pub vault_error_zh: Option<&'a str>,
}

/// Extra vertical height required by `draw_vault_edit_field` beyond `draw_edit_field`.
/// Strictly `0.0` when `!saved && !clear_armed` so unsaved rows preserve exact height.
pub const fn vault_edit_extra_h(saved: bool, clear_armed: bool) -> f32 {
    (if saved { 10.0 } else { 0.0 }) + (if clear_armed { 50.0 } else { 0.0 })
}

#[allow(clippy::too_many_arguments)]
fn draw_vault_pill(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    x: f32,
    y: f32,
    w: f32,
    label: &str,
    bg: [u8; 4],
    fg: &'static str,
    bd: Option<[u8; 4]>,
    s: f32,
) {
    fill_rounded_rect(pm, x * s, y * s, w * s, 22.0 * s, 11.0 * s, rgba_color(bg));
    if let Some(c) = bd {
        stroke_rounded_rect(
            pm,
            x * s,
            y * s,
            w * s,
            22.0 * s,
            11.0 * s,
            1.0,
            rgba_color(c),
        );
    }
    push_text_centered(
        texts,
        label,
        x,
        y + 3.0,
        w,
        16.0,
        TextRole::BodyBold,
        11.0,
        fg,
    );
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
    draw_edit_field_with_label_w(
        pm,
        texts,
        hits,
        edits,
        id,
        label,
        value,
        placeholder,
        x,
        y,
        w,
        w,
        password,
        revealed,
        error_msg,
        shake_dx_dp,
        viewport_top_dp,
        viewport_bot_dp,
        scale,
        palette,
    )
}

/// Variant of `draw_edit_field` allowing an explicit `label_max_w` for single-row narrow numeric
/// inputs without widening labels on multi-column budget fields.
#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub fn draw_edit_field_with_label_w(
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
    label_max_w: f32,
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
    if !label.is_empty() {
        let lw = label_max_w.max(w);
        push_text(
            texts,
            fit_dp(label, lw, 11.0),
            sx,
            y,
            lw,
            16.0,
            TextRole::Body,
            11.0,
            palette.muted,
        );
    }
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
        let can_reveal = !value.is_empty();
        if visual_visible {
            let ex = sx + w - 28.0;
            let ey = fy + 5.0;
            push_text(
                texts,
                if can_reveal && revealed {
                    "隐藏"
                } else {
                    "显示"
                },
                ex - 4.0,
                ey + 2.0,
                28.0,
                15.0,
                TextRole::Body,
                10.0,
                if can_reveal {
                    palette.accent_link
                } else {
                    palette.sec_btn_disabled_fg
                },
            );
            hits.push(HitRegion {
                x: ex - 4.0,
                y: fy,
                w: 30.0,
                h: fh,
                action: if can_reveal {
                    HitAction::SettingsToggleReveal(id)
                } else {
                    HitAction::None
                },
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
        revealed: password && !value.is_empty() && revealed,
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

/// Sensitive Vault-backed `EDIT` renderer (`D-51`): zero prefill, borderless emerald
/// `"已保存"` badge (`22dp`), optional masked tail (`>= 180dp`), dynamic cue banner
/// (`>= 320dp` / `< 320dp`), compact `"清除密钥"` trigger, and inline 2-step confirmation bar.
#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub fn draw_vault_edit_field(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    edits: &mut Vec<EditFieldSpec>,
    id: u16,
    label: &str,
    value: &str,
    default_placeholder: &str,
    meta: VaultEditMeta<'_>,
    x: f32,
    y: f32,
    w: f32,
    revealed: bool,
    error_msg: Option<&str>,
    shake_dx_dp: f32,
    viewport_top_dp: f32,
    viewport_bot_dp: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let show_saved = meta.saved && value.is_empty();
    let show_err = !show_saved && meta.vault_error_zh.is_some();
    let placeholder = if show_saved {
        saved_secret_cue_banner(w)
    } else if let Some(err) = meta.vault_error_zh.filter(|_| show_err) {
        err
    } else {
        default_placeholder
    };
    let is_dark = palette.name == "dark";
    let sx = x + shake_dx_dp;

    // Label row with optional `"已保存"` emerald pill, masked tail, and `"清除密钥"`.
    let clear_w = if show_saved && meta.clear_slot_kind.is_some() && !meta.clear_armed {
        60.0
    } else {
        0.0
    };
    let pill_w = if show_saved {
        (estimate_text_width_dp(SAVED_BADGE_LABEL, 11.0) + 16.0).max(48.0)
    } else {
        0.0
    };
    let reserved_right = if show_saved {
        pill_w + 8.0 + if clear_w > 0.0 { clear_w + 8.0 } else { 0.0 }
    } else {
        0.0
    };
    let lbl_max_w = (w - reserved_right).max(60.0);
    let lbl_fit = fit_dp(label, lbl_max_w, 11.0);
    let lbl_used_w = estimate_text_width_dp(&lbl_fit, 11.0).min(lbl_max_w);

    // Place 22dp label/pill/button row at y..y+22 and input top border at y+28 (6dp clean gap, H-4).
    let y_field = if show_saved || show_err { y + 10.0 } else { y };
    let eff_err = error_msg.or(if show_err { meta.vault_error_zh } else { None });
    let base_h = draw_edit_field(
        pm,
        texts,
        hits,
        edits,
        id,
        if show_saved || show_err { "" } else { label },
        value,
        placeholder,
        x,
        y_field,
        w,
        true,
        !value.is_empty() && revealed,
        eff_err,
        shake_dx_dp,
        viewport_top_dp,
        viewport_bot_dp,
        scale,
        palette,
    );
    let total_base_h = base_h + if show_saved || show_err { 10.0 } else { 0.0 };
    if show_err && y >= viewport_top_dp - 2.0 && y + 22.0 <= viewport_bot_dp + 2.0 {
        let epw = (estimate_text_width_dp("凭据读取失败", 11.0) + 16.0).max(76.0);
        let elw = (w - epw - 8.0).max(60.0);
        let elf = fit_dp(label, elw, 11.0);
        let epx = sx + estimate_text_width_dp(&elf, 11.0).min(elw) + 8.0;
        let (ebg, efg, ebd) =
            crate::main_window::settings::vault_status::vault_badge_style(is_dark, true);
        push_text(
            texts,
            &elf,
            sx,
            y + 3.0,
            elw,
            16.0,
            TextRole::Body,
            11.0,
            palette.muted,
        );
        draw_vault_pill(pm, texts, epx, y, epw, "凭据读取失败", ebg, efg, ebd, scale);
    }

    if show_saved {
        let py = y;
        let label_row_vis = py >= viewport_top_dp - 2.0 && py + 22.0 <= viewport_bot_dp + 2.0;
        if label_row_vis {
            let soft = SoftMainTokens::resolve(is_dark);
            push_text(
                texts,
                &lbl_fit,
                sx,
                py + 3.0,
                lbl_max_w,
                16.0,
                TextRole::Body,
                11.0,
                palette.muted,
            );
            let px = sx + lbl_used_w + 8.0;
            let (pill_bg, pill_fg, pill_bd) =
                crate::main_window::settings::vault_status::vault_badge_style(is_dark, false);
            draw_vault_pill(
                pm,
                texts,
                px,
                py,
                pill_w,
                SAVED_BADGE_LABEL,
                pill_bg,
                pill_fg,
                pill_bd,
                scale,
            );

            let clear_x = sx + w - clear_w;
            let rem_w = (clear_x - (px + pill_w + 8.0)).max(0.0);
            let hint_slot = crate::main_window::settings::vault_status::SlotPresence {
                saved: true,
                masked_hint: meta.masked_hint.map(ToString::to_string),
                error_zh: None,
            };
            if let Some(hint) = masked_hint_if_wide(&hint_slot, rem_w) {
                push_text(
                    texts,
                    fit_dp(hint, rem_w, 11.0),
                    px + pill_w + 8.0,
                    py + 3.0,
                    rem_w,
                    16.0,
                    TextRole::Numeric,
                    11.0,
                    palette.muted,
                );
            }

            if let Some(kind) = meta.clear_slot_kind.filter(|_| !meta.clear_armed) {
                let clear_act = HitAction::SettingsArmClearSecret(kind);
                let (ht, pt) = crate::main_window::anim::frame_hover_press(&clear_act);
                let base_bg = if is_dark {
                    tpm_core::presentation::parse_hex_rgb(palette.card_elevated)
                        .unwrap_or((42, 46, 56))
                } else {
                    tpm_core::presentation::parse_hex_rgb(palette.well_inset)
                        .unwrap_or((234, 238, 245))
                };
                let hov_rgb =
                    tpm_core::presentation::parse_hex_rgb(palette.hover).unwrap_or((229, 231, 235));
                let prs_rgb = tpm_core::presentation::parse_hex_rgb(palette.pressed)
                    .unwrap_or((216, 220, 227));
                let bg_rgb = if pt > 0.05 {
                    tpm_core::presentation::mix_rgb(base_bg, prs_rgb, pt.min(1.0))
                } else if ht > 0.01 {
                    tpm_core::presentation::mix_rgb(base_bg, hov_rgb, ht)
                } else {
                    base_bg
                };
                let ins = crate::main_window::anim::press_inset_px(pt, scale);
                fill_rounded_rect(
                    pm,
                    clear_x * scale + ins,
                    py * scale + ins,
                    (clear_w * scale - ins * 2.0).max(2.0),
                    (22.0 * scale - ins * 2.0).max(2.0),
                    (6.0 * scale - ins).max(2.0),
                    crate::render::canvas::rgb_color(bg_rgb, 255),
                );
                stroke_rounded_rect(
                    pm,
                    clear_x * scale + ins,
                    py * scale + ins,
                    (clear_w * scale - ins * 2.0).max(2.0),
                    (22.0 * scale - ins * 2.0).max(2.0),
                    (6.0 * scale - ins).max(2.0),
                    1.0,
                    rgba_color(soft.sec_btn_border),
                );
                push_text_centered(
                    texts,
                    CLEAR_SECRET_BUTTON_LABEL,
                    clear_x,
                    py + 3.0,
                    clear_w,
                    16.0,
                    TextRole::Body,
                    11.0,
                    palette.danger_text,
                );
                hits.push(HitRegion {
                    x: clear_x,
                    y: py,
                    w: clear_w,
                    h: 22.0,
                    action: clear_act,
                    tooltip: None,
                });
            }
        }
    }

    if !meta.clear_armed {
        return total_base_h;
    }

    // Pure-software inline 2-step confirmation bar (`+0 HWND`, `+0 GDI`).
    let bar_y = y + total_base_h;
    if bar_y >= viewport_top_dp - 2.0 && bar_y + 44.0 <= viewport_bot_dp + 2.0 {
        clear_bar::draw_vault_clear_confirm_bar(
            pm, texts, hits, sx, bar_y, w, scale, is_dark, palette,
        );
    }
    total_base_h + 50.0
}
