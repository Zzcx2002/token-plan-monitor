#![forbid(unsafe_code)]

//! Wave R12A Dashboard v2 Bento plan card renderer:
//! - Interactive hover/press card frame (`hover_wash` + bright rim + `card_top_rim`, 0 shift on hover)
//! - `D-60c` `18dp` tier badge right of `acc.name` (strictly hidden when `plan_tier` is `None`)
//! - 3-step monochromatic quota bars (`Tone-1/2/3`), cycle `time_progress` tick, `Tiny-Projection`
//!   `QuotaWindow.quota/used` & `%/h` burn rate / ETA, single-window summary footer, whole-card drill-down.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::bento_overview::{
    draw_bento_card_interactive, draw_cache_pill, draw_reset_pill_18,
};
use crate::main_window::bento_overview_hero::reset_countdown_secs;
use crate::main_window::controls::{
    draw_action_button, draw_seam, estimate_text_width_dp, fit_dp, push_text, HitAction, HitRegion,
    TextBufItem,
};
use crate::main_window::tab_overview::{overview_offline, OverviewTabState};
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{draw_progress_bar_toned, fill_rounded_rect, hex_color};
use crate::render::palette_presets::resolve_quota_window_color;
use crate::render::tier_badge::draw_tier_badge_main;
use crate::state::{PlanAccountView, ViewState, WindowQuotaView};
use crate::state_dashboard::PaletteId;
use crate::win32_sys::dwrite::TextRole;

fn fallback_time_progress(win: &WindowQuotaView) -> Option<f64> {
    if let Some(tp) = win.time_progress.filter(|v| v.is_finite()) {
        return Some(tp.clamp(0.0, 1.0));
    }
    let rem_secs = reset_countdown_secs(&win.reset_label)?;
    let lbl = win.label.trim();
    let dur_secs = if lbl.contains('月') || lbl.contains("30d") {
        2_592_000_i64
    } else if lbl.contains('周') || lbl.contains("7d") {
        604_800_i64
    } else if lbl.contains("5h") || lbl.contains("5H") || lbl.contains("5小时") {
        18_000_i64
    } else {
        return None;
    };
    if rem_secs > 0 && rem_secs <= dur_secs {
        Some(((dur_secs - rem_secs) as f64 / dur_secs as f64).clamp(0.0, 1.0))
    } else {
        None
    }
}

fn format_eta_compact(secs: u64) -> String {
    if secs < 60 {
        "不足1m".to_string()
    } else if secs < 3_600 {
        format!("{}m", secs / 60)
    } else if secs < 86_400 {
        let h = secs / 3_600;
        let m = (secs % 3_600) / 60;
        if m > 0 {
            format!("{h}h{m}m")
        } else {
            format!("{h}h")
        }
    } else {
        let d = secs / 86_400;
        let h = (secs % 86_400) / 3_600;
        if h > 0 {
            format!("{d}d{h}h")
        } else {
            format!("{d}d")
        }
    }
}

fn format_projection_note(win: &WindowQuotaView) -> Option<String> {
    let mut parts: Vec<String> = Vec::with_capacity(2);
    if let (Some(used), Some(quota)) = (win.used, win.quota) {
        if used.is_finite() && quota.is_finite() && quota > 0.0 {
            parts.push(format!("{used:.0}/{quota:.0}"));
        }
    }
    if let Some(rate) = win
        .burn_rate_pct_per_hour
        .filter(|r| r.is_finite() && *r > 0.0)
    {
        if let Some(eta) = win.eta_seconds {
            parts.push(format!("{rate:.1}%/h · 预计 {}", format_eta_compact(eta)));
        } else {
            parts.push(format!("{rate:.1}%/h"));
        }
    }
    (!parts.is_empty()).then(|| parts.join(" · "))
}

fn window_row_step(win: &WindowQuotaView) -> f32 {
    if format_projection_note(win).is_some() {
        40.0
    } else {
        30.0
    }
}

pub(crate) fn bento_plan_card_height(acc: &PlanAccountView) -> f32 {
    let rows_h: f32 = if acc.windows.is_empty() {
        30.0
    } else {
        acc.windows.iter().map(window_row_step).sum()
    };
    let err_h = if acc
        .last_error
        .as_deref()
        .is_some_and(|s| !s.trim().is_empty())
    {
        24.0
    } else {
        0.0
    };
    let extra_single = if acc.windows.len() == 1 { 24.0 } else { 0.0 };
    72.0 + err_h + rows_h + extra_single
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn render_bento_plan_card(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    ov: &OverviewTabState,
    icons: &BrandIconPool,
    acc: &PlanAccountView,
    idx: usize,
    is_dark: bool,
    pid: PaletteId,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    let drill_action = HitAction::DrillDownPlanHistory(acc.id.clone());
    draw_bento_card_interactive(
        pm,
        x,
        y,
        w,
        h,
        scale,
        is_dark,
        pid,
        false,
        Some(&drill_action),
        palette,
    );
    // Push whole-card hit region BEFORE inner pills/buttons so inner controls win in reverse lookup.
    hits.push(HitRegion {
        x,
        y,
        w,
        h,
        action: drill_action,
        tooltip: Some(vec![format!("{} · 点击查看用量历史", acc.name)]),
    });

    crate::render::layout_kit::draw_resolved_icon_dp(
        pm,
        icons,
        crate::render::layout_kit::IconRef::resolve(&acc.brand_id),
        x + 12.0,
        y + 11.0,
        16.0,
        scale,
        is_dark,
    );
    let right_edge = x + w - 12.0;
    let cache_w = draw_cache_pill(pm, texts, hits, acc, right_edge, y, scale, palette);
    let title_area_w = (w - 58.0 - if cache_w > 0.0 { cache_w + 8.0 } else { 0.0 }).max(40.0);
    let fitted_name = fit_dp(&acc.name, title_area_w, 14.0);
    let est_nw = estimate_text_width_dp(&fitted_name, 14.0).min(title_area_w);
    push_text(
        texts,
        fitted_name,
        x + 34.0,
        y + 10.0,
        title_area_w,
        19.0,
        TextRole::TitleSemiBold,
        14.0,
        palette.text,
    );
    let badge_x = x + 34.0 + est_nw + 6.0;
    let badge_max_w = (x + 34.0 + title_area_w - badge_x).max(0.0);
    draw_tier_badge_main(
        pm,
        texts,
        acc.plan_tier.as_deref(),
        badge_x,
        y + 11.0,
        badge_max_w,
        scale,
        is_dark,
        pid,
        palette,
    );
    draw_seam(pm, x + 12.0, y + 38.0, w - 24.0, scale, palette);

    if acc.windows.is_empty() {
        push_text(
            texts,
            "暂无配额窗口数据",
            x + 12.0,
            y + 52.0,
            w - 24.0,
            16.0,
            TextRole::Body,
            12.0,
            palette.muted,
        );
    }
    let mut wy = y + 42.0;
    if let Some(err_msg) = acc
        .last_error
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
    {
        let ew = (w - 24.0).max(40.0);
        fill_rounded_rect(
            pm,
            (x + 12.0) * scale,
            wy * scale,
            ew * scale,
            20.0 * scale,
            6.0 * scale,
            hex_color(palette.status_error_tint, 255),
        );
        if pid == PaletteId::Hc {
            crate::render::canvas::stroke_rounded_rect(
                pm,
                (x + 12.0) * scale,
                wy * scale,
                ew * scale,
                20.0 * scale,
                6.0 * scale,
                1.0,
                hex_color(palette.danger_border, 255),
            );
        }
        push_text(
            texts,
            fit_dp(err_msg, (ew - 16.0).max(24.0), 10.0),
            x + 20.0,
            wy + 3.0,
            (ew - 16.0).max(24.0),
            14.0,
            TextRole::BodyMedium,
            10.0,
            palette.status_error_text,
        );
        hits.push(HitRegion {
            x: x + 12.0,
            y: wy,
            w: ew,
            h: 20.0,
            action: HitAction::None,
            tooltip: Some(vec![err_msg.to_string()]),
        });
        wy += 24.0;
    }
    for (wi, win) in acc.windows.iter().enumerate() {
        let step = window_row_step(win);
        let rem = (100.0 - win.used_percent).clamp(0.0, 100.0);
        let rem = crate::main_window::overview_quota_anim::frame_rem_for(
            idx,
            wi,
            &acc.brand_id,
            &win.label,
            rem,
        );
        let bar_hex = resolve_quota_window_color(
            is_dark, pid, &win.label, wi, rem, &win.tone, &win.risk, palette,
        );
        let time_prog = fallback_time_progress(win);
        push_text(
            texts,
            fit_dp(&win.label, 68.0, 11.0),
            x + 12.0,
            wy,
            68.0,
            16.0,
            TextRole::BodyMedium,
            11.0,
            palette.text_secondary,
        );
        if overview_offline::is_window_reset_pending(win) {
            let pw = draw_reset_pill_18(pm, texts, right_edge, wy, scale, is_dark);
            let meta = format!("剩余 {:.0}%", rem);
            let mw = estimate_text_width_dp(&meta, 11.0);
            let max_mw = (right_edge - pw - 6.0 - (x + 80.0)).max(36.0);
            push_text(
                texts,
                fit_dp(&meta, max_mw, 11.0),
                (right_edge - pw - 6.0 - mw).max(x + 80.0),
                wy,
                mw.min(max_mw) + 8.0,
                15.0,
                TextRole::Numeric,
                11.0,
                palette.text_secondary,
            );
        } else {
            let meta = if win.reset_label.trim().is_empty() || win.reset_label.trim() == "—" {
                format!("剩余 {:.0}%", rem)
            } else {
                format!("剩余 {:.0}% · {}", rem, win.reset_label.trim())
            };
            let mw = estimate_text_width_dp(&meta, 11.0);
            let max_mw = (right_edge - x - 80.0).max(40.0);
            push_text(
                texts,
                fit_dp(&meta, max_mw, 11.0),
                (right_edge - mw).max(x + 80.0),
                wy,
                mw.min(max_mw) + 8.0,
                15.0,
                TextRole::Numeric,
                11.0,
                palette.text_secondary,
            );
        }
        draw_progress_bar_toned(
            pm,
            (x + 12.0) * scale,
            (wy + 18.0) * scale,
            (w - 24.0) * scale,
            6.0 * scale,
            rem,
            win.threshold_percent,
            bar_hex,
            time_prog,
            palette,
        );
        if let Some(note) = format_projection_note(win) {
            push_text(
                texts,
                fit_dp(&note, (w - 24.0).max(40.0), 10.0),
                x + 12.0,
                wy + 26.0,
                (w - 24.0).max(40.0),
                13.0,
                TextRole::Numeric,
                10.0,
                palette.muted,
            );
        }
        wy += step;
    }

    // Single-window summary footer avoids empty gap when paired beside multi-window cards.
    if acc.windows.len() == 1 {
        let win = &acc.windows[0];
        let rem = (100.0 - win.used_percent).clamp(0.0, 100.0);
        let sy = y + h - 54.0;
        fill_rounded_rect(
            pm,
            (x + 12.0) * scale,
            sy * scale,
            (w - 24.0).max(40.0) * scale,
            20.0 * scale,
            6.0 * scale,
            hex_color(palette.well_inset, 255),
        );
        let summary = if let Some(proj) = format_projection_note(win) {
            format!("单窗口摘要 · {proj}")
        } else if rem <= 0.5 || win.tone == "error" {
            "单窗口摘要 · 已耗尽".to_string()
        } else if rem < 15.0 || win.tone == "warning" {
            "单窗口摘要 · 余量偏紧".to_string()
        } else if !win.reset_label.trim().is_empty() && win.reset_label.trim() != "—" {
            format!("单窗口摘要 · 周期重置 {}", win.reset_label.trim())
        } else if rem < 30.0 {
            "单窗口摘要 · 需关注余量".to_string()
        } else {
            "单窗口摘要 · 余量充沛".to_string()
        };
        push_text(
            texts,
            fit_dp(&summary, (w - 40.0).max(40.0), 10.0),
            x + 20.0,
            sy + 3.0,
            (w - 40.0).max(40.0),
            14.0,
            TextRole::BodyMedium,
            10.0,
            palette.muted,
        );
    }

    let fy = y + h - 30.0;
    draw_seam(pm, x + 12.0, fy, w - 24.0, scale, palette);
    let upd = acc
        .updated_hint
        .clone()
        .unwrap_or_else(|| format!("上次更新 {}", state.updated_label));
    push_text(
        texts,
        fit_dp(&upd, (w - 132.0).max(60.0), 10.0),
        x + 12.0,
        fy + 7.0,
        (w - 132.0).max(60.0),
        15.0,
        TextRole::Numeric,
        10.0,
        palette.text_tertiary,
    );
    if !crate::main_window::settings::page_account::is_keyless_provider(&acc.brand_id) {
        draw_action_button(
            pm,
            texts,
            hits,
            right_edge - 88.0,
            fy + 3.0,
            88.0,
            24.0,
            scale,
            "接入 Agent",
            ov.hookup_menu_for == Some(idx),
            HitAction::HookupMenu(idx),
            palette,
        );
    }
}
