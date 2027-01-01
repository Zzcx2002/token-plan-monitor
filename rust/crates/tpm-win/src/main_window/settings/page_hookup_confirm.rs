#![forbid(unsafe_code)]

//! Inline replacement diff & compliance confirmation card for Settings Page 5 (`Agent 接入`).
//! Emits ZERO native `EDIT` controls so `WS_CLIPCHILDREN` never bleeds through.

use tiny_skia::PixmapMut;
use tpm_core::hookup::matrix::{
    ENTERPRISE_DATA_PRIVACY_NOTICE, GENERAL_INTERACTIVE_NOTICE, PERSONAL_DATA_PRIVACY_NOTICE,
};
use tpm_core::presentation::brand::{canonical_brand_icon_id, format_model_display_name};
use tpm_core::presentation::SemanticPalette;

pub use crate::main_window::settings::page_hookup_confirm_state::{
    can_confirm_hookup_apply, can_confirm_hookup_batch, from_preview_entry,
    HookupApplyConfirmState, HookupBatchConfirmRow, HookupBatchConfirmState, HookupConfirmState,
    HookupRestoreConfirmState,
};

use crate::main_window::controls::{
    draw_action_button, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::settings::components::{
    badge_pill_width, draw_badge_pill, draw_checkbox, BadgeTone,
};
use crate::main_window::settings::page_hookup_banners::{
    draw_probe_auth_block_banner, inline_banner_height, is_current_palette_hc,
};
use crate::main_window::settings::page_hookup_confirm_draw::{
    alert_strip_height, draw_alert_strip, draw_cancel_button, draw_disabled_confirm_btn,
    draw_kv_row, wrap_zh_lines,
};
use crate::main_window::settings::surface_chrome::{draw_inset_hairline, draw_settings_group_card};
use crate::render::brand_icons::BrandIconPool;
use crate::render::layout_kit::{draw_resolved_icon_dp, IconRef};
use crate::win32_sys::dwrite::TextRole;

const OUT_OF_ALLOWLIST_WARN: &str =
    "检测到模型不在当前实时或内置套餐目录中，可能返回 403 或触发异常扣费。";

#[cfg(test)]
#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub fn render_hookup_confirm_card(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    confirm: &HookupConfirmState,
    icons: Option<&BrandIconPool>,
    is_dark: bool,
    x: f32,
    y: f32,
    w: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    render_hookup_confirm_card_with_vp(
        pm, texts, hits, confirm, None, icons, is_dark, x, y, w, None, scale, palette,
    )
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn render_hookup_confirm_card_with_vp(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    confirm: &HookupConfirmState,
    probe_block_msg: Option<&str>,
    icons: Option<&BrandIconPool>,
    is_dark: bool,
    x: f32,
    y: f32,
    w: f32,
    viewport_h: Option<f32>,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    if let HookupConfirmState::Batch(b) = confirm {
        return crate::main_window::settings::page_hookup_confirm_batch::render_batch_confirm_card(
            pm,
            texts,
            hits,
            b,
            probe_block_msg,
            icons,
            is_dark,
            x,
            y,
            w,
            viewport_h,
            scale,
            palette,
        );
    }
    let ix = x + 16.0;
    let iw = (w - 32.0).max(200.0);
    let foot_chars = (iw / 11.6).floor().max(22.0) as usize;
    // Pre-compute exact wrapped Slot 2 footer lines & card height before painting background (M-3).
    let (footer_lines, est_h) = match confirm {
        HookupConfirmState::Apply(c) => {
            let privacy_line = if c.is_personal_data_auth {
                PERSONAL_DATA_PRIVACY_NOTICE
            } else {
                ENTERPRISE_DATA_PRIVACY_NOTICE
            };
            let lines: Vec<String> = wrap_zh_lines(privacy_line, foot_chars)
                .into_iter()
                .chain(wrap_zh_lines(GENERAL_INTERACTIVE_NOTICE, foot_chars))
                .collect();
            let mut h = 52.0; // header + hairline
            if let Some(ref reason) = c.hard_blocked_reason {
                h += alert_strip_height(iw, reason) + 10.0;
            }
            if let Some(msg) = probe_block_msg {
                h += inline_banner_height(iw, msg) + 10.0;
            }
            h += 6.0 * 22.0 + 6.0; // 6 kv rows + gap
            if c.out_of_allowlist {
                h += alert_strip_height(iw, OUT_OF_ALLOWLIST_WARN) + 6.0 + 24.0 + 4.0;
            }
            if !c.base_url_verified && c.hard_blocked_reason.is_none() {
                h += 24.0 + 4.0;
            }
            h += 24.0 + 8.0 + 40.0; // interactive checkbox + buttons
            h += 8.0 + lines.len() as f32 * 15.0 + 10.0; // Slot 2 footer + padding
            (lines, h)
        }
        HookupConfirmState::Restore(r) => {
            let mut h = 52.0 + 3.0 * 22.0 + 14.0 + 38.0 + 10.0;
            if let Some(ref reason) = r.hard_blocked_reason {
                h += alert_strip_height(iw, reason) + 10.0;
            }
            (Vec::new(), h)
        }
        HookupConfirmState::Batch(_) => return 0.0,
    };
    draw_settings_group_card(pm, x, y, w, est_h, false, scale, is_dark, palette);

    let mut cy = y + 14.0;
    let (cli_target, cli_label, action_title, pill_text, pill_tone, proto_opt) = match confirm {
        HookupConfirmState::Apply(c) => (
            c.cli_target,
            c.cli_label,
            "确认写入",
            if c.will_create {
                "新建配置"
            } else {
                "更新配置"
            },
            if c.will_create {
                BadgeTone::Info
            } else {
                BadgeTone::Success
            },
            Some(c.protocol_label),
        ),
        HookupConfirmState::Restore(r) => (
            r.cli_target,
            r.cli_label,
            "确认恢复默认",
            "安全还原",
            BadgeTone::Warning,
            None,
        ),
        HookupConfirmState::Batch(_) => return 0.0,
    };
    let brand_key = if cli_target == "claude" {
        "claude_code"
    } else {
        cli_target
    };
    let icon_id = canonical_brand_icon_id(brand_key).unwrap_or(brand_key);
    let mut tx = ix;
    if let Some(pool) = icons {
        draw_resolved_icon_dp(
            pm,
            pool,
            IconRef::resolve(icon_id),
            ix,
            cy + 1.0,
            18.0,
            scale,
            is_dark,
        );
        tx += 24.0;
    }
    push_text(
        texts,
        format!("{action_title} {cli_label} 配置"),
        tx,
        cy,
        (iw * 0.52).max(140.0),
        20.0,
        TextRole::BodyBold,
        13.0,
        palette.text,
    );
    let mut rx = ix + iw;
    let pw = badge_pill_width(pill_text);
    rx -= pw;
    draw_badge_pill(pm, texts, rx, cy, pill_text, pill_tone, scale, palette);
    if let Some(proto) = proto_opt {
        let prow = badge_pill_width(proto);
        rx -= prow + 6.0;
        draw_badge_pill(pm, texts, rx, cy, proto, BadgeTone::Muted, scale, palette);
    }
    cy += 28.0;
    draw_inset_hairline(pm, x, cy, w, 16.0, scale, palette);
    cy += 10.0;

    match confirm {
        HookupConfirmState::Apply(c) => {
            if let Some(ref reason) = c.hard_blocked_reason {
                cy += draw_alert_strip(pm, texts, ix, cy, iw, reason, true, scale, palette) + 10.0;
            }
            if let Some(msg) = probe_block_msg {
                cy += draw_probe_auth_block_banner(
                    pm,
                    texts,
                    ix,
                    cy,
                    iw,
                    msg,
                    is_dark,
                    is_current_palette_hc(),
                    scale,
                ) + 10.0;
            }
            let path_s = c.resolved_path.display().to_string();
            let path_val = if c.will_create {
                format!("{path_s}（将新建）")
            } else {
                path_s
            };
            cy += draw_kv_row(
                texts,
                ix,
                cy,
                iw,
                "目标文件",
                &path_val,
                TextRole::Numeric,
                palette.text_secondary,
                palette,
            );
            cy += draw_kv_row(
                texts,
                ix,
                cy,
                iw,
                "专属端点",
                &c.canonical_base_url,
                TextRole::Numeric,
                palette.text,
                palette,
            );
            let bill_col = if c.hard_blocked_reason.is_some() {
                palette.danger_text
            } else {
                palette.status_ok_text
            };
            cy += draw_kv_row(
                texts,
                ix,
                cy,
                iw,
                "计费归属",
                c.billing_attribution,
                TextRole::BodyBold,
                bill_col,
                palette,
            );
            let old_s = c
                .old_model
                .as_deref()
                .map(|m| m.replace('_', "-"))
                .unwrap_or_else(|| "未设置".to_string());
            let readable = format_model_display_name(&c.new_model).replace('_', "-");
            let display_new = c.new_model.replace('_', "-");
            let model_diff = format!("{old_s} 改为 {readable} ({display_new})");
            cy += draw_kv_row(
                texts,
                ix,
                cy,
                iw,
                "模型变更",
                &model_diff,
                TextRole::Body,
                palette.text,
                palette,
            );
            let key_disp = if !c.masked_key.is_empty() {
                format!("{}（{}）", c.masked_key, c.key_source_note)
            } else {
                c.key_source_note.to_string()
            };
            cy += draw_kv_row(
                texts,
                ix,
                cy,
                iw,
                "凭据来源",
                &key_disp,
                TextRole::Numeric,
                palette.text_secondary,
                palette,
            );
            cy += draw_kv_row(
                texts,
                ix,
                cy,
                iw,
                "备份策略",
                c.backup_policy,
                TextRole::Body,
                palette.muted,
                palette,
            );
            cy += 6.0;

            if c.out_of_allowlist {
                cy += draw_alert_strip(
                    pm,
                    texts,
                    ix,
                    cy,
                    iw,
                    OUT_OF_ALLOWLIST_WARN,
                    false,
                    scale,
                    palette,
                ) + 6.0;
                cy += draw_checkbox(
                    pm,
                    texts,
                    hits,
                    ix,
                    cy,
                    iw,
                    "我了解该自定义模型不在当前目录中，仍确认写入",
                    c.out_of_allowlist_checked,
                    HitAction::SettingsToggleConfirmOutOfAllowlist,
                    scale,
                    palette,
                ) + 4.0;
            }
            if !c.base_url_verified && c.hard_blocked_reason.is_none() {
                cy += draw_checkbox(
                    pm,
                    texts,
                    hits,
                    ix,
                    cy,
                    iw,
                    "我确认该自定义非官方接口地址安全可信",
                    c.unofficial_domain_checked,
                    HitAction::SettingsToggleConfirmUnofficialDomain,
                    scale,
                    palette,
                ) + 4.0;
            }
            cy += draw_checkbox(
                pm,
                texts,
                hits,
                ix,
                cy,
                iw,
                "我确认仅在个人交互式编程或智能体场景使用（禁共享/后端）",
                c.interactive_checked,
                HitAction::SettingsToggleConfirmInteractive,
                scale,
                palette,
            ) + 8.0;

            draw_cancel_button(pm, texts, hits, ix, cy, 96.0, 30.0, scale, palette);
            let btn_lbl = if c.in_progress {
                "写入中…"
            } else {
                "确认写入"
            };
            if can_confirm_hookup_apply(c) {
                draw_action_button(
                    pm,
                    texts,
                    hits,
                    ix + 108.0,
                    cy,
                    124.0,
                    30.0,
                    scale,
                    btn_lbl,
                    true,
                    HitAction::SettingsConfirmHookup,
                    palette,
                );
            } else {
                draw_disabled_confirm_btn(
                    pm,
                    texts,
                    ix + 108.0,
                    cy,
                    124.0,
                    30.0,
                    btn_lbl,
                    scale,
                    palette,
                );
            }
            cy += 40.0;

            // Compliance Slot 2 footer (>= 10dp, high contrast G-R7-8c >= 5.5:1, zero truncation).
            draw_inset_hairline(pm, x, cy, w, 16.0, scale, palette);
            cy += 8.0;
            for line in footer_lines {
                push_text(
                    texts,
                    line,
                    ix,
                    cy,
                    iw,
                    15.0,
                    TextRole::Body,
                    11.0,
                    palette.text_secondary,
                );
                cy += 15.0;
            }
        }
        HookupConfirmState::Restore(r) => {
            if let Some(ref reason) = r.hard_blocked_reason {
                cy += draw_alert_strip(pm, texts, ix, cy, iw, reason, true, scale, palette) + 10.0;
            }
            let path_s = r.resolved_path.display().to_string();
            cy += draw_kv_row(
                texts,
                ix,
                cy,
                iw,
                "目标文件",
                &path_s,
                TextRole::Numeric,
                palette.text_secondary,
                palette,
            );
            cy += draw_kv_row(
                texts,
                ix,
                cy,
                iw,
                "还原范围",
                r.summary,
                TextRole::Body,
                palette.text,
                palette,
            );
            cy += draw_kv_row(
                texts,
                ix,
                cy,
                iw,
                "备份策略",
                r.backup_policy,
                TextRole::Body,
                palette.muted,
                palette,
            );
            cy += 14.0;
            draw_cancel_button(pm, texts, hits, ix, cy, 96.0, 30.0, scale, palette);
            let lbl = if r.in_progress {
                "还原中…"
            } else {
                "确认恢复默认"
            };
            if r.hard_blocked_reason.is_none() && !r.in_progress {
                draw_action_button(
                    pm,
                    texts,
                    hits,
                    ix + 108.0,
                    cy,
                    136.0,
                    30.0,
                    scale,
                    lbl,
                    true,
                    HitAction::SettingsConfirmHookup,
                    palette,
                );
            } else {
                draw_disabled_confirm_btn(
                    pm,
                    texts,
                    ix + 108.0,
                    cy,
                    136.0,
                    30.0,
                    lbl,
                    scale,
                    palette,
                );
            }
            cy += 38.0;
        }
        HookupConfirmState::Batch(_) => return 0.0,
    }
    est_h.max(cy - y + 10.0)
}
