#![forbid(unsafe_code)]

//! Metered & Stacked-Plans rendering helpers for `DesktopCardSurface`
//! (extracted from `card_render.rs` to keep both files well under `600 LOC`).

use tiny_skia::PixmapMut;
use tpm_core::presentation::layout::{compute_card_layout_spec, CardLayoutMode};
use tpm_core::presentation::{display_remaining, headroom_level, SemanticPalette, CARD_BAR_HEIGHT};

use super::{normalize_reset_label, short_window_label};
use crate::main_window::controls::{estimate_text_width_dp, fit_dp, format_tokens_compact};
use crate::render::canvas::draw_progress_bar;
use crate::render::layout_kit::{draw_hairline, draw_resolved_icon_dp, IconRef, TypeTier};
use crate::state::{CardMeteredMode, ViewState};
use crate::surfaces::card::CardHitAction;
use crate::surfaces::card_chips::{draw_l1_module, push_centered};
use crate::surfaces::{format_cost, hex_rgb, hex_rgba, trailing_text_x, SharedRenderer, TextRow};
use crate::win32_sys::dwrite::TextRole;

/// Progressive sub-metric text for the Metered summary pill (`Token · tok/s` -> `Token` -> `""`).
pub(crate) fn metered_summary_subtext(tokens_str: &str, tok_s: f64, avail_w: f32) -> String {
    if avail_w < 36.0 {
        return String::new();
    }
    let meta_dp = TypeTier::Meta.font_dp();
    let full = format!("{tokens_str} Token · {tok_s:.1} tok/s");
    if estimate_text_width_dp(&full, meta_dp) <= avail_w {
        return full;
    }
    if let Some((mid, _)) = full.split_once(" · ") {
        if estimate_text_width_dp(mid, meta_dp) <= avail_w {
            return mid.to_string();
        }
    }
    String::new()
}

/// Pure horizontal layout helper for Stacked Plans row (guarantees zero overlap at `320dp`).
pub(crate) fn stacked_plan_row_geom(
    card_w: f32,
    pad_dp: f32,
    summary_w: f32,
) -> (f32, f32, Option<(f32, f32)>, f32) {
    let name_x = pad_dp + 28.0;
    let sum_x = pad_dp + card_w - 6.0 - summary_w;
    let base_name_w = (card_w * 0.27).clamp(72.0, 108.0);
    let bar_x = name_x + base_name_w + 6.0;
    let raw_bar_w = sum_x - 8.0 - bar_x;
    if raw_bar_w >= 36.0 {
        (name_x, base_name_w, Some((bar_x, raw_bar_w)), sum_x)
    } else {
        (name_x, (sum_x - 6.0 - name_x).max(40.0), None, sum_x)
    }
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_stacked_plans_body(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    centered_mask: &mut u64,
    row_hits: &mut Vec<(f64, f64, CardHitAction)>,
    state: &ViewState,
    renderer: &SharedRenderer,
    pal: &SemanticPalette,
    is_dark: bool,
    w_dp: f64,
    h_dp: f64,
    pad_dp: f32,
    body_top_dp: f32,
    body_h_dp: f32,
    show_agents: bool,
    s: f32,
) {
    let text_rgb = hex_rgb(pal.text);
    let muted_rgb = hex_rgb(pal.muted);
    let card_w = (w_dp as f32 - pad_dp * 2.0).max(80.0);
    let spec = compute_card_layout_spec(
        CardLayoutMode::StackedPlans {
            count: state.accounts.len(),
        },
        show_agents,
        w_dp,
        h_dp,
    );
    let (vis, overflow) = (spec.visible_rows, spec.overflow_count);
    let extra_h = if overflow > 0 { 16.0 } else { 0.0 };
    let gap = 6.0_f32;
    let row_h_dp = if vis > 0 {
        ((body_h_dp - extra_h - gap * vis.saturating_sub(1) as f32) / vis as f32).clamp(26.0, 36.0)
    } else {
        0.0
    };
    let (title_dp, body_dp, meta_dp) = (
        TypeTier::Title.font_dp(),
        TypeTier::Body.font_dp(),
        TypeTier::Meta.font_dp(),
    );
    for (i, acc) in state.accounts.iter().take(vis).enumerate() {
        let ry_dp = body_top_dp + i as f32 * (row_h_dp + gap);
        row_hits.push((
            ry_dp as f64,
            (ry_dp + row_h_dp) as f64,
            CardHitAction::PlanRow(i),
        ));
        draw_l1_module(view, pad_dp, ry_dp, card_w, row_h_dp, pal, is_dark, s);
        draw_resolved_icon_dp(
            view,
            renderer.icons,
            IconRef::resolve(&acc.brand_id),
            pad_dp + 8.0,
            ry_dp + (row_h_dp - 16.0) * 0.5,
            16.0,
            s,
            is_dark,
        );
        let wq = acc.windows.first();
        let used = wq.map(|x| x.used_percent).unwrap_or(0.0);
        let thresh = wq.map(|x| x.threshold_percent).unwrap_or(10.0);
        let rem = display_remaining(used);
        let lvl = headroom_level(
            used,
            &acc.tone,
            wq.map(|x| x.risk.as_str()).unwrap_or(""),
            thresh,
        );
        let stale = if acc.is_stale { " (旧)" } else { "" };
        let summary = if let Some(err) = acc.last_error.as_deref() {
            let mut s = String::from("异常 · ");
            for ch in err.chars().take(5) {
                s.push(ch);
            }
            s
        } else if let Some(w2) = acc.windows.get(1) {
            let w1_lbl = wq.map(|x| short_window_label(&x.label)).unwrap_or_default();
            format!(
                "{w1_lbl} {rem:.0}% · {} {:.0}%{stale}",
                short_window_label(&w2.label),
                display_remaining(w2.used_percent)
            )
        } else if let Some(w1) = wq {
            let clean_r = normalize_reset_label(&w1.reset_label);
            if clean_r.is_empty() {
                format!("{rem:.0}%{stale}")
            } else {
                format!(
                    "{} {rem:.0}% · {clean_r}{stale}",
                    short_window_label(&w1.label)
                )
            }
        } else {
            format!("{rem:.0}%{stale}")
        };
        let sum_w = (estimate_text_width_dp(&summary, body_dp) * 1.04 + 8.0).clamp(48.0, 148.0);
        let (name_x, name_w, bar_opt, _) = stacked_plan_row_geom(card_w, pad_dp, sum_w);
        if let Some((bar_x, bar_w)) = bar_opt {
            draw_progress_bar(
                view,
                bar_x * s,
                (ry_dp + row_h_dp * 0.5 - (CARD_BAR_HEIGHT as f32) * 0.5) * s,
                bar_w * s,
                (CARD_BAR_HEIGHT as f32) * s,
                rem,
                thresh,
                lvl,
                pal,
            );
        }
        text_items.push((
            fit_dp(&acc.name, name_w, title_dp),
            name_x,
            ry_dp + (row_h_dp - 17.0) * 0.5,
            name_w,
            TextRole::BodyBold,
            title_dp,
            text_rgb,
        ));
        let sc = if acc.last_error.is_some() {
            hex_rgb(pal.error)
        } else if acc.is_stale {
            hex_rgb(pal.warning)
        } else {
            hex_rgb(pal.text_secondary)
        };
        let sum_fit = fit_dp(&summary, sum_w, body_dp);
        let (sx, sw) = trailing_text_x(
            renderer.dwrite.as_ref(),
            &sum_fit,
            TextRole::Numeric,
            body_dp,
            sum_w,
            24.0,
            s,
            pad_dp + card_w - 6.0,
        );
        text_items.push((
            sum_fit,
            sx,
            ry_dp + (row_h_dp - 16.0) * 0.5,
            sw,
            TextRole::Numeric,
            body_dp,
            sc,
        ));
    }
    if overflow > 0 {
        let oy = body_top_dp + vis as f32 * (row_h_dp + gap) - if vis > 0 { 3.0 } else { 0.0 };
        push_centered(
            text_items,
            centered_mask,
            (
                format!("+{overflow} 个套餐账号"),
                pad_dp + 4.0,
                oy.min(body_top_dp + body_h_dp - 15.0),
                card_w - 8.0,
                TextRole::Body,
                meta_dp,
                muted_rgb,
            ),
        );
    }
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_metered_card_body(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    centered_mask: &mut u64,
    row_hits: &mut Vec<(f64, f64, CardHitAction)>,
    state: &ViewState,
    renderer: &SharedRenderer,
    pal: &SemanticPalette,
    is_dark: bool,
    w_dp: f64,
    h_dp: f64,
    pad_dp: f32,
    body_top_dp: f32,
    footer_dp: f32,
    show_agents: bool,
    s: f32,
) {
    let (text_rgb, muted_rgb, sec_rgb) = (
        hex_rgb(pal.text),
        hex_rgb(pal.muted),
        hex_rgb(pal.text_secondary),
    );
    let body_h_dp = (h_dp as f32 - body_top_dp - footer_dp).max(40.0);
    let m = &state.metered;
    let card_w = (w_dp as f32 - pad_dp * 2.0).max(60.0);
    if !m.enabled {
        let body_dp = TypeTier::Body.font_dp();
        push_centered(
            text_items,
            centered_mask,
            (
                fit_dp("按量计费未启用，可在设置 / 按量中开启", card_w, body_dp),
                pad_dp,
                body_top_dp + (body_h_dp - 16.0).max(0.0) * 0.5,
                card_w,
                TextRole::Body,
                body_dp,
                muted_rgb,
            ),
        );
        return;
    }

    draw_l1_module(view, pad_dp, body_top_dp, card_w, 30.0, pal, is_dark, s);
    let cost_str = format_cost(&m.currency_symbol, m.today_cost, m.is_estimated);
    let mut hero_txt = String::from("今日 ");
    hero_txt.push_str(&cost_str);
    let hero_dp = TypeTier::HeroMetered.font_dp();
    let hero_w = estimate_text_width_dp(&hero_txt, hero_dp).min(card_w - 20.0);
    text_items.push((
        fit_dp(&hero_txt, card_w - 20.0, hero_dp),
        pad_dp + 10.0,
        body_top_dp + 6.0,
        (card_w - 20.0).max(40.0),
        TextRole::NumericBold,
        hero_dp,
        text_rgb,
    ));

    let sub_avail = (card_w - 28.0 - hero_w).max(0.0);
    let sub_txt = metered_summary_subtext(
        &format_tokens_compact(m.today_tokens),
        m.live_tok_s,
        sub_avail,
    );
    let meta_dp = TypeTier::Meta.font_dp();
    if !sub_txt.is_empty() {
        let (sx, smw) = trailing_text_x(
            renderer.dwrite.as_ref(),
            &sub_txt,
            TextRole::Body,
            meta_dp,
            sub_avail,
            20.0,
            s,
            pad_dp + card_w - 10.0,
        );
        text_items.push((
            sub_txt,
            sx,
            body_top_dp + 9.0,
            smw,
            TextRole::Body,
            meta_dp,
            muted_rgb,
        ));
    }

    if state.card_metered_mode != CardMeteredMode::Stacked || m.accounts.is_empty() {
        return;
    }

    let list_top = body_top_dp + 32.0;
    let avail_h = (h_dp as f32 - footer_dp - list_top).max(0.0);
    let spec = compute_card_layout_spec(
        CardLayoutMode::StackedMetered {
            count: m.accounts.len(),
        },
        show_agents,
        w_dp,
        h_dp,
    );
    let (shown_n, hidden) = (spec.visible_rows, spec.overflow_count);
    let ov_h = if hidden > 0 { 16.0 } else { 0.0 };
    if shown_n == 0 && hidden == 0 {
        return;
    }
    let row_h = if shown_n > 0 {
        ((avail_h - ov_h) / shown_n as f32).clamp(24.0, 32.0)
    } else {
        0.0
    };
    let list_h = (shown_n as f32 * row_h + ov_h).min(avail_h.max(ov_h));
    if list_h < 12.0 {
        return;
    }
    draw_l1_module(view, pad_dp, list_top, card_w, list_h, pal, is_dark, s);
    let seam_col = hex_rgba(pal.seam, 255);
    let body_dp = TypeTier::Body.font_dp();
    for (i, ma) in m.accounts.iter().take(shown_n).enumerate() {
        let ry_dp = list_top + i as f32 * row_h;
        if i > 0 {
            draw_hairline(
                view,
                pad_dp + 8.0,
                pad_dp + card_w - 8.0,
                ry_dp,
                s,
                seam_col,
            );
        }
        row_hits.push((
            ry_dp as f64,
            (ry_dp + row_h) as f64,
            CardHitAction::MeteredRow(i),
        ));
        draw_resolved_icon_dp(
            view,
            renderer.icons,
            IconRef::resolve(&ma.brand_id),
            pad_dp + 8.0,
            ry_dp + (row_h - 14.0) * 0.5,
            14.0,
            s,
            is_dark,
        );
        let c_str = format_cost(&m.currency_symbol, ma.today_cost, ma.is_estimated);
        let detail = format!("{c_str} · {:.1} tok/s", ma.live_tok_s);
        let dw = (estimate_text_width_dp(&detail, body_dp) + 6.0).clamp(48.0, 148.0);
        let name_x = pad_dp + 26.0;
        let name_w = (pad_dp + card_w - 8.0 - dw - 8.0 - name_x).max(40.0);
        let ty_dp = ry_dp + (row_h - 15.0) * 0.5;
        text_items.push((
            fit_dp(&ma.name, name_w, body_dp),
            name_x,
            ty_dp,
            name_w,
            TextRole::Body,
            body_dp,
            sec_rgb,
        ));
        let det_fit = fit_dp(&detail, dw, body_dp);
        let (dx, dmw) = trailing_text_x(
            renderer.dwrite.as_ref(),
            &det_fit,
            TextRole::Numeric,
            body_dp,
            dw,
            24.0,
            s,
            pad_dp + card_w - 8.0,
        );
        text_items.push((
            det_fit,
            dx,
            ty_dp,
            dmw,
            TextRole::Numeric,
            body_dp,
            if ma.balance_alert {
                hex_rgb(pal.warning)
            } else {
                text_rgb
            },
        ));
    }

    if hidden > 0 {
        let oy = list_top + shown_n as f32 * row_h;
        if shown_n > 0 {
            draw_hairline(view, pad_dp + 8.0, pad_dp + card_w - 8.0, oy, s, seam_col);
        }
        push_centered(
            text_items,
            centered_mask,
            (
                format!("+{hidden} 个按量账号"),
                pad_dp + 4.0,
                oy + 1.5,
                card_w - 8.0,
                TextRole::Body,
                meta_dp,
                muted_rgb,
            ),
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn metered_summary_and_stacked_plan_geom_invariants() {
        assert_eq!(
            metered_summary_subtext("12.3M", 45.6, 200.0),
            "12.3M Token · 45.6 tok/s"
        );
        assert_eq!(metered_summary_subtext("12.3M", 45.6, 80.0), "12.3M Token");
        assert!(metered_summary_subtext("12.3M", 45.6, 24.0).is_empty());

        // Compact 320dp card (card_w = 296dp) with wide summary (140dp) hides mini bar (<36dp).
        let (nx, nw, bar, sx) = stacked_plan_row_geom(296.0, 12.0, 140.0);
        assert!(bar.is_none());
        assert!(nx + nw <= sx - 5.9);
        // Compact 320dp card with shorter summary (120dp) still guarantees bar_right + gap <= sum_x.
        let (_, _, bar_mid, sx_mid) = stacked_plan_row_geom(296.0, 12.0, 120.0);
        assert!(matches!(bar_mid, Some((bx, bw)) if bw >= 36.0 && bx + bw + 8.0 <= sx_mid + 1e-4));
        // Wide card shows bar with strict bar_right + gap <= sum_x.
        let (_, _, bar2, sx2) = stacked_plan_row_geom(416.0, 12.0, 110.0);
        assert!(matches!(bar2, Some((bx, bw)) if bw >= 36.0 && bx + bw + 8.0 <= sx2 + 1e-4));
        // Overflow reserved even at fit_rows == 1 && count > 1.
        let po = compute_card_layout_spec(
            CardLayoutMode::StackedPlans { count: 3 },
            false,
            320.0,
            124.0,
        );
        let mo = compute_card_layout_spec(
            CardLayoutMode::StackedMetered { count: 3 },
            false,
            320.0,
            124.0,
        );
        assert_eq!(
            (
                po.visible_rows,
                po.overflow_count,
                mo.visible_rows,
                mo.overflow_count
            ),
            (1, 2, 1, 2)
        );
    }
}
