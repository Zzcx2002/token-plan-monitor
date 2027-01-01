#![forbid(unsafe_code)]

//! Inline multi-CLI summary diff confirmation card with clipped scroll well (`D-29`).
//! Emits ZERO native `EDIT` controls so `WS_CLIPCHILDREN` never bleeds through.

use tiny_skia::{Pixmap, PixmapMut, PixmapPaint, Transform};
use tpm_core::hookup::matrix::{
    ENTERPRISE_DATA_PRIVACY_NOTICE, GENERAL_INTERACTIVE_NOTICE, PERSONAL_DATA_PRIVACY_NOTICE,
};
use tpm_core::presentation::labels::plan_scope_display_name;
use tpm_core::presentation::{mix_rgb, parse_hex_rgb, SemanticPalette};

use crate::main_window::controls::{
    draw_action_button, fit_dp, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::settings::components::{
    badge_pill_width, draw_badge_pill, draw_checkbox, BadgeTone,
};
use crate::main_window::settings::page_hookup_banners::{
    draw_probe_auth_block_banner, inline_banner_height, is_current_palette_hc,
};
use crate::main_window::settings::page_hookup_confirm_draw::{
    alert_strip_height, draw_alert_strip, draw_cancel_button, draw_disabled_confirm_btn,
    wrap_zh_lines, wrap_zh_lines_dp,
};
use crate::main_window::settings::page_hookup_confirm_state::{
    can_confirm_hookup_batch, HookupBatchConfirmState,
};
use crate::main_window::settings::surface_chrome::{draw_inset_hairline, draw_settings_group_card};
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{fill_rounded_rect, hex_color, rgb_color, stroke_rounded_rect};
use crate::render::layout_kit::{draw_resolved_icon_dp, IconRef};
use crate::win32_sys::dwrite::TextRole;

const OUT_OF_ALLOWLIST_BATCH_WARN: &str =
    "部分所选模型不在当前实时或内置套餐目录中，可能返回 403 或触发异常扣费。";
const UNSELECTED_ZERO_CHANGE_NOTICE: &str = "未勾选的 Agent 配置文件逐字节零修改（SHA-256 不变）";
const ROW_H_DP: f32 = 48.0;
const ROW_GAP_DP: f32 = 6.0;
const WELL_PAD_DP: f32 = 6.0;

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn render_batch_confirm_card(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    b: &HookupBatchConfirmState,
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
    let ix = x + 16.0;
    let iw = (w - 32.0).max(200.0);
    let n = b.rows.len();
    let well_content_h = if n == 0 {
        0.0
    } else {
        WELL_PAD_DP * 2.0 + n as f32 * ROW_H_DP + (n - 1) as f32 * ROW_GAP_DP
    };
    let is_compact = w <= 590.0 || viewport_h.is_some_and(|vh| vh <= 380.0);
    let well_h = if is_compact {
        well_content_h.min(102.0)
    } else if n <= 3 {
        well_content_h
    } else {
        well_content_h.min(168.0)
    };
    let max_scroll = (well_content_h - well_h).max(0.0);
    let scroll_y = b.scroll_y.clamp(0.0, max_scroll);
    b.well_max_scroll_dp.set(max_scroll);

    let foot_chars = (iw / 11.6).floor().max(22.0) as usize;
    let privacy_line = if b.is_personal_data_auth {
        PERSONAL_DATA_PRIVACY_NOTICE
    } else {
        ENTERPRISE_DATA_PRIVACY_NOTICE
    };
    let footer_lines: Vec<String> = wrap_zh_lines(privacy_line, foot_chars)
        .into_iter()
        .chain(wrap_zh_lines(GENERAL_INTERACTIVE_NOTICE, foot_chars))
        .collect();

    let zero_change_lines = wrap_zh_lines_dp(UNSELECTED_ZERO_CHANGE_NOTICE, iw, 11.0);
    let zero_change_h = zero_change_lines.len() as f32 * 15.0 + 4.0;
    let mut est_h = 46.0 + 36.0 + 4.0 + well_h + 8.0 + zero_change_h;
    if let Some(ref reason) = b.hard_blocked_reason {
        est_h += alert_strip_height(iw, reason) + 8.0;
    }
    if let Some(msg) = probe_block_msg {
        est_h += inline_banner_height(iw, msg) + 8.0;
    }
    if b.any_out_of_allowlist {
        est_h += alert_strip_height(iw, OUT_OF_ALLOWLIST_BATCH_WARN) + 4.0 + 24.0 + 4.0;
    }
    if !b.base_url_verified && b.hard_blocked_reason.is_none() {
        est_h += 24.0 + 4.0;
    }
    est_h += 24.0 + 6.0 + 32.0 + 8.0 + footer_lines.len() as f32 * 14.5 + 8.0;
    draw_settings_group_card(pm, x, y, w, est_h, false, scale, is_dark, palette);

    let mut cy = y + 12.0;
    push_text(
        texts,
        format!("确认批量写入 {n} 项配置"),
        ix,
        cy,
        (iw * 0.62).max(160.0),
        20.0,
        TextRole::BodyBold,
        13.0,
        palette.text,
    );
    let scope_lbl = plan_scope_display_name(b.plan_scope.plan_type_str());
    let sw = badge_pill_width(&scope_lbl);
    draw_badge_pill(
        pm,
        texts,
        ix + iw - sw,
        cy,
        &scope_lbl,
        BadgeTone::Info,
        scale,
        palette,
    );
    cy += 26.0;
    draw_inset_hairline(pm, x, cy, w, 16.0, scale, palette);
    cy += 8.0;

    if let Some(ref reason) = b.hard_blocked_reason {
        cy += draw_alert_strip(pm, texts, ix, cy, iw, reason, true, scale, palette) + 8.0;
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
        ) + 8.0;
    }

    // Shared redacted summary strip.
    fill_rounded_rect(
        pm,
        ix * scale,
        cy * scale,
        iw * scale,
        34.0 * scale,
        8.0 * scale,
        hex_color(palette.well_inset, 255),
    );
    let soft = crate::render::surface_tokens::SoftMainTokens::resolve(is_dark);
    stroke_rounded_rect(
        pm,
        ix * scale,
        cy * scale,
        iw * scale,
        34.0 * scale,
        8.0 * scale,
        1.0,
        crate::render::surface_tokens::rgba_color(soft.border),
    );
    let key_part = if !b.masked_key.is_empty() {
        format!("{}（{}）", b.masked_key, b.key_source_note)
    } else {
        b.key_source_note.to_string()
    };
    let summary = format!("凭据：{key_part}  ·  {}", b.backup_policy);
    push_text(
        texts,
        fit_dp(&summary, iw - 20.0, 11.0),
        ix + 10.0,
        cy + 9.0,
        iw - 20.0,
        16.0,
        TextRole::Numeric,
        11.0,
        palette.text_secondary,
    );
    cy += 38.0;

    // Inline summary Diff scroll well (offscreen pixel clip + strict text bounds).
    b.well_rect_dp.set(Some([ix, cy, iw, well_h]));
    fill_rounded_rect(
        pm,
        ix * scale,
        cy * scale,
        iw * scale,
        well_h * scale,
        8.0 * scale,
        hex_color(palette.well_inset, 255),
    );
    hits.push(HitRegion {
        x: ix,
        y: cy,
        w: iw,
        h: well_h,
        action: HitAction::SettingsBatchConfirmScrollWell,
        tooltip: None,
    });
    let sb_pad = if max_scroll > 0.5 { 10.0 } else { 0.0 };
    let well_w_px = (iw * scale).round().max(1.0) as u32;
    let well_h_px = (well_h * scale).round().max(1.0) as u32;
    if let Some(mut well_pm) = Pixmap::new(well_w_px, well_h_px) {
        let mut wpm = well_pm.as_mut();
        for (idx, row) in b.rows.iter().enumerate() {
            let local_y = WELL_PAD_DP + idx as f32 * (ROW_H_DP + ROW_GAP_DP) - scroll_y;
            let row_top_abs = cy + local_y;
            if local_y + ROW_H_DP < -2.0 || local_y > well_h + 2.0 {
                continue;
            }
            let rx = 6.0;
            let rw = (iw - 12.0 - sb_pad).max(120.0);
            fill_rounded_rect(
                &mut wpm,
                rx * scale,
                local_y * scale,
                rw * scale,
                ROW_H_DP * scale,
                6.0 * scale,
                hex_color(palette.card, 255),
            );
            stroke_rounded_rect(
                &mut wpm,
                rx * scale,
                local_y * scale,
                rw * scale,
                ROW_H_DP * scale,
                6.0 * scale,
                1.0,
                crate::render::surface_tokens::rgba_color(soft.border),
            );
            let mut lx = rx + 8.0;
            if let Some(pool) = icons {
                let icon_id = tpm_core::hookup::targets::CliTarget::from_id(row.cli_target)
                    .map(|t| t.spec().brand_icon)
                    .unwrap_or(row.cli_target);
                draw_resolved_icon_dp(
                    &mut wpm,
                    pool,
                    IconRef::resolve(icon_id),
                    lx,
                    local_y + 7.0,
                    14.0,
                    scale,
                    is_dark,
                );
                lx += 20.0;
            }
            let l1_abs = row_top_abs + 6.0;
            let l2_abs = row_top_abs + 27.0;
            let l1_vis = l1_abs >= cy + 1.0 && l1_abs + 16.0 <= cy + well_h - 1.0;
            let l2_vis = l2_abs >= cy + 1.0 && l2_abs + 14.0 <= cy + well_h - 1.0;
            if l1_vis {
                let abs_lx = ix + lx;
                push_text(
                    texts,
                    row.cli_label,
                    abs_lx,
                    l1_abs,
                    82.0,
                    16.0,
                    TextRole::BodyBold,
                    11.0,
                    palette.text,
                );
                let mut px_x = abs_lx + 84.0;
                let pw = draw_badge_pill(
                    &mut wpm,
                    texts,
                    px_x - ix,
                    local_y + 4.0,
                    row.protocol_label,
                    BadgeTone::Muted,
                    scale,
                    palette,
                );
                for t in texts.iter_mut().rev().take(1) {
                    t.x += ix;
                    t.y += cy;
                }
                px_x += pw + 5.0;
                let (st_lbl, st_tone) = if row.hard_blocked_reason.is_some() {
                    ("阻断", BadgeTone::Error)
                } else if row.will_create {
                    ("新建", BadgeTone::Info)
                } else {
                    ("更新", BadgeTone::Success)
                };
                let sw = draw_badge_pill(
                    &mut wpm,
                    texts,
                    px_x - ix,
                    local_y + 4.0,
                    st_lbl,
                    st_tone,
                    scale,
                    palette,
                );
                for t in texts.iter_mut().rev().take(1) {
                    t.x += ix;
                    t.y += cy;
                }
                px_x += sw + 8.0;
                let old_s = row
                    .old_model
                    .as_deref()
                    .map(|m| m.replace('_', "-"))
                    .unwrap_or_else(|| "未设置".to_string());
                let new_s = row.new_model.replace('_', "-");
                let diff_txt = format!("{old_s} 改为 {new_s}");
                let diff_w = (ix + rx + rw - 8.0 - px_x).max(60.0);
                push_text(
                    texts,
                    fit_dp(&diff_txt, diff_w, 11.0),
                    px_x,
                    l1_abs + 1.0,
                    diff_w,
                    15.0,
                    TextRole::Body,
                    11.0,
                    palette.text_secondary,
                );
            }
            if l2_vis {
                let mono_w = |s: &str| -> f32 {
                    s.chars()
                        .map(|c| if (c as u32) >= 0x2100 { 10.0 } else { 5.86 })
                        .sum()
                };
                let l2_w = (rw - 16.0).max(80.0);
                let path_s = row.resolved_path.display().to_string();
                let path_cap_w = (l2_w * 0.54).max(60.0);
                let path_fit =
                    crate::main_window::controls::fit_label_text(&path_s, path_cap_w, &mono_w);
                let prefix = format!("{path_fit} · ");
                let prefix_w = mono_w(&prefix).min(l2_w - 40.0).max(24.0);
                let url_w = (l2_w - prefix_w).max(40.0);
                let url_fit = crate::main_window::controls::fit_label_text(
                    &row.canonical_base_url,
                    url_w,
                    &mono_w,
                );
                push_text(
                    texts,
                    format!("{prefix}{url_fit}"),
                    ix + rx + 8.0,
                    l2_abs,
                    l2_w,
                    14.0,
                    TextRole::Mono,
                    10.0,
                    palette.muted,
                );
                hits.push(HitRegion {
                    x: ix + rx,
                    y: row_top_abs.max(cy),
                    w: rw,
                    h: (row_top_abs + ROW_H_DP).min(cy + well_h) - row_top_abs.max(cy),
                    action: HitAction::SettingsBatchConfirmScrollWell,
                    tooltip: Some(vec![path_s, row.canonical_base_url.clone()]),
                });
            }
        }
        pm.draw_pixmap(
            (ix * scale).round() as i32,
            (cy * scale).round() as i32,
            well_pm.as_ref(),
            &PixmapPaint::default(),
            Transform::identity(),
            None,
        );
    }
    if max_scroll > 0.5 {
        let track_h = (well_h - 10.0).max(16.0);
        let thumb_h = (track_h * (well_h / well_content_h).clamp(0.18, 1.0)).max(22.0);
        let thumb_y = cy + 5.0 + (scroll_y / max_scroll).clamp(0.0, 1.0) * (track_h - thumb_h);
        let bg_rgb = parse_hex_rgb(palette.well_inset).unwrap_or((30, 32, 38));
        let muted_rgb = parse_hex_rgb(palette.muted).unwrap_or((147, 155, 169));
        fill_rounded_rect(
            pm,
            (ix + iw - 7.5) * scale,
            thumb_y * scale,
            5.0 * scale,
            thumb_h * scale,
            2.5 * scale,
            rgb_color(mix_rgb(bg_rgb, muted_rgb, 0.7), 255),
        );
    }
    cy += well_h + 8.0;
    for line in zero_change_lines {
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
    cy += 4.0;

    if b.any_out_of_allowlist {
        cy += draw_alert_strip(
            pm,
            texts,
            ix,
            cy,
            iw,
            OUT_OF_ALLOWLIST_BATCH_WARN,
            false,
            scale,
            palette,
        ) + 4.0;
        cy += draw_checkbox(
            pm,
            texts,
            hits,
            ix,
            cy,
            iw,
            "我了解部分自定义模型不在当前目录中，仍确认批量写入",
            b.out_of_allowlist_checked,
            HitAction::SettingsToggleConfirmOutOfAllowlist,
            scale,
            palette,
        ) + 4.0;
    }
    if !b.base_url_verified && b.hard_blocked_reason.is_none() {
        cy += draw_checkbox(
            pm,
            texts,
            hits,
            ix,
            cy,
            iw,
            "我确认这些非官方接口地址安全可信",
            b.unofficial_domain_checked,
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
        b.interactive_checked,
        HitAction::SettingsToggleConfirmInteractive,
        scale,
        palette,
    ) + 6.0;

    draw_cancel_button(pm, texts, hits, ix, cy, 96.0, 30.0, scale, palette);
    let btn_lbl = if b.in_progress {
        "写入中…".to_string()
    } else {
        format!("确认写入 {n} 项")
    };
    if can_confirm_hookup_batch(b) {
        draw_action_button(
            pm,
            texts,
            hits,
            ix + 108.0,
            cy,
            138.0,
            30.0,
            scale,
            &btn_lbl,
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
            138.0,
            30.0,
            &btn_lbl,
            scale,
            palette,
        );
    }
    cy += 38.0;

    draw_inset_hairline(pm, x, cy, w, 16.0, scale, palette);
    cy += 6.0;
    for line in footer_lines {
        push_text(
            texts,
            line,
            ix,
            cy,
            iw,
            14.5,
            TextRole::Body,
            11.0,
            palette.text_secondary,
        );
        cy += 14.5;
    }
    est_h.max(cy - y + 8.0)
}
