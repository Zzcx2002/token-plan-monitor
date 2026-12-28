#![forbid(unsafe_code)]

//! Honest 3-state top batch banner (`Success` / `RolledBack` / `Error`) split from
//! `page_hookup_batch.rs` to keep every file well under `600 LOC`.

use tiny_skia::PixmapMut;
use tpm_core::presentation::brand::canonical_brand_icon_id;
use tpm_core::presentation::{mix_rgb, parse_hex_rgb, SemanticPalette};

use crate::main_window::controls::{
    draw_action_button, estimate_text_width_dp, fit_dp, push_text, HitAction, HitRegion,
    TextBufItem,
};
use crate::main_window::settings::components::{draw_badge_pill, BadgeTone};
use crate::main_window::settings::hookup_batch_state::{BatchBannerKind, BatchRowOutcomeKind};
use crate::main_window::settings::page_hookup_confirm_draw::wrap_zh_lines_dp;
use crate::main_window::settings::page_hookup_targets::brand_key_for_cli;
use crate::main_window::settings::surface_chrome::draw_inset_hairline;
use crate::main_window::settings::SettingsState;
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{fill_rounded_rect, hex_color, rgb_color, stroke_rounded_rect};
use crate::render::layout_kit::{draw_resolved_icon_dp, IconRef};
use crate::win32_sys::dwrite::TextRole;

/// Draw the honest 3-state batch result banner in the `hookup_feedback` slot (zero auto-dismiss).
#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn draw_hookup_batch_banner(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    st: &SettingsState,
    icons: Option<&BrandIconPool>,
    is_dark: bool,
    x: f32,
    y: f32,
    w: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let Some(banner) = st.hookup_batch.banner.as_ref() else {
        return 0.0;
    };
    let can_undo = st.hookup_batch.can_undo();
    let (bg, border, fg, headline, show_undo, show_repreview, pulse_ok) = match &banner.kind {
        BatchBannerKind::Success { written_count } => (
            palette.status_ok_tint,
            palette.success,
            palette.status_ok_text,
            format!("已安全写入 {written_count} 项官方套餐配置。"),
            can_undo && *written_count > 0,
            false,
            st.success_pulse_t(),
        ),
        BatchBannerKind::RolledBack {
            failed_cli_label,
            reason,
            reverted_count,
        } => (
            palette.status_warning_tint,
            palette.warning,
            palette.status_warning_text,
            format!("写入 {failed_cli_label} 失败（{reason}），已自动回滚前序 {reverted_count} 项，配置未改动"),
            false,
            true,
            0.0,
        ),
        BatchBannerKind::Error { message } => (
            palette.danger_bg,
            palette.danger_border,
            palette.danger_text,
            message.clone(),
            false,
            true,
            0.0,
        ),
    };

    let close_w = 48.0;
    let action_lbl = if show_undo {
        match &banner.kind {
            BatchBannerKind::Success { written_count } => {
                format!("撤销本次已写入的 {written_count} 项")
            }
            _ => String::new(),
        }
    } else if show_repreview {
        "重新预览".to_string()
    } else {
        String::new()
    };
    let action_w = if action_lbl.is_empty() {
        0.0
    } else {
        (estimate_text_width_dp(&action_lbl, 11.0) + 20.0).clamp(68.0, 196.0)
    };
    let btns_w = close_w + if action_w > 0.0 { action_w + 6.0 } else { 0.0 };
    let text_w = (w - 24.0 - btns_w - 10.0).max(120.0);
    let head_lines = wrap_zh_lines_dp(&headline, text_w, 11.0);
    let show_rows =
        !matches!(banner.kind, BatchBannerKind::Success { .. }) && !banner.rows.is_empty();
    let head_h = (head_lines.len().max(1) as f32 * 16.0).max(26.0);
    let rows_h = if show_rows {
        6.0 + banner.rows.len() as f32 * 28.0
    } else {
        0.0
    };
    let h = 10.0 + head_h + rows_h + 10.0;

    fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        8.0 * scale,
        hex_color(bg, 255),
    );
    let soft = crate::render::surface_tokens::SoftMainTokens::resolve(is_dark);
    let stroke_col = if pulse_ok > 0.01 {
        let base_rgb = parse_hex_rgb(border).unwrap_or((16, 185, 129));
        let acc_rgb = parse_hex_rgb(palette.accent).unwrap_or(base_rgb);
        rgb_color(mix_rgb(base_rgb, acc_rgb, pulse_ok * 0.35), 255)
    } else {
        match &banner.kind {
            BatchBannerKind::Success { .. } => {
                crate::render::surface_tokens::rgba_color(soft.border)
            }
            BatchBannerKind::RolledBack { .. } => {
                crate::render::surface_tokens::rgba_color(soft.warning_border)
            }
            BatchBannerKind::Error { .. } => {
                crate::render::surface_tokens::rgba_color(soft.error_border)
            }
        }
    };
    stroke_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        8.0 * scale,
        if pulse_ok > 0.01 { 2.0 } else { 1.0 },
        stroke_col,
    );

    let ty = y + 10.0 + if head_lines.len() == 1 { 5.0 } else { 0.0 };
    for (i, line) in head_lines.iter().enumerate() {
        push_text(
            texts,
            line.clone(),
            x + 12.0,
            ty + i as f32 * 16.0,
            text_w,
            16.0,
            TextRole::BodyBold,
            11.0,
            fg,
        );
    }
    if head_lines.len() > 1 {
        hits.push(HitRegion {
            x: x + 12.0,
            y: y + 10.0,
            w: text_w,
            h: head_h,
            action: HitAction::None,
            tooltip: Some(vec![headline]),
        });
    }

    let mut rx = x + w - 12.0;
    rx -= close_w;
    draw_action_button(
        pm,
        texts,
        hits,
        rx,
        y + 10.0,
        close_w,
        26.0,
        scale,
        "关闭",
        false,
        HitAction::SettingsDismissBatchBanner,
        palette,
    );
    if !action_lbl.is_empty() {
        rx -= action_w + 6.0;
        let act = if show_undo {
            HitAction::SettingsUndoBatchHookup
        } else {
            HitAction::SettingsPreviewBatchHookup
        };
        draw_action_button(
            pm,
            texts,
            hits,
            rx,
            y + 10.0,
            action_w,
            26.0,
            scale,
            &action_lbl,
            false,
            act,
            palette,
        );
    }

    if show_rows {
        let mut ry = y + 10.0 + head_h + 4.0;
        draw_inset_hairline(pm, x, ry, w, 12.0, scale, palette);
        ry += 6.0;
        for row in &banner.rows {
            let mut lx = x + 12.0;
            if let Some(pool) = icons {
                let bkey = brand_key_for_cli(row.cli_target);
                let icon_id = canonical_brand_icon_id(bkey).unwrap_or(bkey);
                draw_resolved_icon_dp(
                    pm,
                    pool,
                    IconRef::resolve(icon_id),
                    lx,
                    ry + 4.0,
                    14.0,
                    scale,
                    is_dark,
                );
                lx += 20.0;
            }
            push_text(
                texts,
                row.cli_label,
                lx,
                ry + 3.0,
                84.0,
                16.0,
                TextRole::BodyBold,
                11.0,
                palette.text,
            );
            lx += 88.0;
            let (pill_txt, pill_tone) = match row.kind {
                BatchRowOutcomeKind::Written => ("已写入", BadgeTone::Success),
                BatchRowOutcomeKind::RolledBack => ("已回滚", BadgeTone::Warning),
                BatchRowOutcomeKind::Failed => ("写入失败", BadgeTone::Error),
            };
            let pw = draw_badge_pill(pm, texts, lx, ry + 1.0, pill_txt, pill_tone, scale, palette);
            lx += pw + 8.0;
            let detail_w = (x + w - 12.0 - lx).max(60.0);
            let shown = fit_dp(&row.detail, detail_w, 11.0);
            push_text(
                texts,
                shown.clone(),
                lx,
                ry + 4.0,
                detail_w,
                15.0,
                TextRole::Body,
                11.0,
                if matches!(row.kind, BatchRowOutcomeKind::Failed) {
                    palette.danger_text
                } else {
                    palette.text_secondary
                },
            );
            if shown != row.detail {
                hits.push(HitRegion {
                    x: lx,
                    y: ry,
                    w: detail_w,
                    h: 22.0,
                    action: HitAction::None,
                    tooltip: Some(vec![row.detail.clone()]),
                });
            }
            ry += 28.0;
        }
    }
    h
}
