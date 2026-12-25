#![forbid(unsafe_code)]

//! Body rendering helpers for `DesktopCardSurface` (split to keep `card.rs <= 600 LOC`).

#[path = "card_render_metered.rs"]
mod card_render_metered;
pub(super) use card_render_metered::compute_resize_step;

use std::borrow::Cow;
use tiny_skia::PixmapMut;
use tpm_core::presentation::layout::{compute_card_layout_spec, CardDensity, CardLayoutMode};
use tpm_core::presentation::{display_remaining, headroom_level, SemanticPalette, CARD_BAR_HEIGHT};

use super::card::card_anim::{CardAnimPose, CardControlId};
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CardHitAction {
    None,
    ThemeToggle,
    Refresh,
    ModePlans,
    ModeMetered,
    ToggleStyle,
    PrevPlan,
    NextPlan,
    PlanRow(usize),
    MeteredRow(usize),
    /// `R7-2` contract: open Main Window Overview Agent section (do NOT toggle Dynamic Island).
    AgentFooter,
}
use super::card_chips::{
    card_has_agents, draw_agent_chips_footer, draw_bordered_box, draw_l0_canvas_gradient,
    draw_l1_active_slot, draw_l1_interactive, put_c, CardCx,
};
use super::card_chrome::{
    card_chrome_layout, draw_card_header_chrome_animated, draw_ring_card_body,
};
use super::{
    dp_to_px, fill_top_band, flush_text_rows, hex_rgb, hex_rgba, trailing_text_x, SharedRenderer,
    TextRow,
};
use crate::main_window::controls::{estimate_text_width_dp, fit_dp};
use crate::render::layout_kit::{
    draw_resolved_icon_dp, format_pct_rounded, format_plus_count, push_u64_dec, IconRef, TypeTier,
};
use crate::state::{CardPlanMode, CardStyle, CardTabMode, PlanAccountView, ViewState};
use crate::win32_sys::dib::DibSurface;
use crate::win32_sys::dwrite::TextRole;
use card_render_metered::draw_card_progress_bar;
use tiny_skia::Pixmap;

const HERO_BAR_KPI_H_DP: f32 = 20.0;

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_card_account_subheader(
    v: &mut PixmapMut<'_>,
    items: &mut Vec<TextRow>,
    mask: &mut u64,
    acc: &PlanAccountView,
    icons: &crate::render::brand_icons::BrandIconPool,
    cx: CardCx<'_>,
    w_dp: f64,
    pad_dp: f32,
    extra_win: usize,
) {
    let hdr_y = 34.0;
    let iref = IconRef::resolve(&acc.brand_id);
    draw_resolved_icon_dp(v, icons, iref, pad_dp, hdr_y + 2.0, 14.0, cx.s, cx.is_dark);
    let (meta_dp, title_dp) = (TypeTier::Meta.font_dp(), TypeTier::Title.font_dp());
    let hdr_name = if acc.is_stale {
        format!("{} (旧)", acc.name)
    } else {
        acc.name.clone()
    };
    let res = if extra_win > 0 { 54.0 } else { 0.0 };
    let nw = (w_dp as f32 - pad_dp * 2.0 - 20.0 - res).max(40.0);
    let nc = hex_rgb(if acc.is_stale {
        cx.pal.warning
    } else {
        cx.pal.text
    });
    items.push((
        fit_dp(&hdr_name, nw, title_dp),
        pad_dp + 18.0,
        hdr_y + 1.0,
        nw,
        TextRole::BodyBold,
        title_dp,
        nc,
    ));
    if extra_win > 0 {
        let ptxt = format_plus_count(extra_win, " 窗口");
        let pw = (estimate_text_width_dp(&ptxt, meta_dp) + 12.0).clamp(40.0, 56.0);
        let px = w_dp as f32 - pad_dp - pw;
        let (bg, bd) = (hex_rgba(cx.pal.well_inset, 255), hex_rgba(cx.pal.seam, 255));
        draw_bordered_box(v, [px, hdr_y + 1.5, pw, 15.0], 7.5, bg, bd, cx.s);
        let sc = hex_rgb(cx.pal.text_secondary);
        put_c(
            items,
            mask,
            ptxt,
            [px, hdr_y + 2.0, pw],
            TextRole::Body,
            meta_dp,
            sc,
        );
    }
}

pub(super) fn hit_test_card(
    geom: [f64; 5],
    flags: [bool; 3],
    row_hits: &[(f64, f64, CardHitAction, CardControlId)],
) -> (CardHitAction, CardControlId) {
    let [x_dp, y_dp, w_dp, h_dp, scale] = geom;
    let [can_toggle_style, has_live_pager, has_agent_footer] = flags;
    let g = card_chrome_layout(w_dp, h_dp, scale);
    if (2.0..=28.0).contains(&y_dp) && x_dp >= g.theme_left && x_dp < g.theme_right {
        return (CardHitAction::ThemeToggle, CardControlId::ThemeToggle);
    }
    if (5.0..=27.0).contains(&y_dp) && (g.refresh_left..=g.refresh_right).contains(&x_dp) {
        return (CardHitAction::Refresh, CardControlId::Refresh);
    }
    if (g.pill_y..=g.pill_y + g.pill_h).contains(&y_dp) {
        if x_dp >= g.pill_x && x_dp < g.pill_x + g.pill_w * 0.5 {
            return (CardHitAction::ModePlans, CardControlId::ModePlans);
        }
        if x_dp >= g.pill_x + g.pill_w * 0.5 && x_dp < g.pill_x + g.pill_w {
            return (CardHitAction::ModeMetered, CardControlId::ModeMetered);
        }
        if can_toggle_style && x_dp >= g.style_x && x_dp < g.style_x + g.style_w {
            return (CardHitAction::ToggleStyle, CardControlId::ToggleStyle);
        }
        if has_live_pager && x_dp >= g.pager_x && x_dp < g.pager_x + g.pager_w {
            return if x_dp < g.pager_x + g.pager_w * 0.5 {
                (CardHitAction::PrevPlan, CardControlId::PrevPlan)
            } else {
                (CardHitAction::NextPlan, CardControlId::NextPlan)
            };
        }
    }
    if has_agent_footer && y_dp >= g.footer_top {
        return (CardHitAction::AgentFooter, CardControlId::AgentFooter);
    }
    row_hits
        .iter()
        .find(|&&(t, b, _, _)| y_dp >= t && y_dp < b)
        .map_or(
            (CardHitAction::None, CardControlId::None),
            |&(_, _, a, c)| (a, c),
        )
}

#[allow(clippy::too_many_arguments)]
pub(super) fn paint_card_frame(
    dib: &mut DibSurface,
    pm: &mut Pixmap,
    px: [u32; 2],
    dp: [f64; 2],
    cx: CardCx<'_>,
    state: &ViewState,
    renderer: &SharedRenderer,
    reduce: bool,
    row_hits: &mut Vec<(f64, f64, CardHitAction, CardControlId)>,
) -> bool {
    let ([w, h], [w_dp, h_dp]) = (px, dp);
    let (mut items, mut mask) = (Vec::<TextRow>::new(), 0u64);
    let g = card_chrome_layout(w_dp, h_dp, f64::from(cx.s));
    fill_top_band(pm, w, h, cx.s, hex_rgb(cx.pal.surface));
    let mut v = pm.as_mut();
    draw_card_header_chrome_animated(&mut v, &mut items, &mut mask, &g, state, cx, w, reduce);
    row_hits.clear();
    let footer = card_has_agents(state);
    draw_card_body_animated(
        &mut v, &mut items, &mut mask, row_hits, state, renderer, cx, px, dp,
    );
    dib.copy_from_rgba_premul_strided(pm.data(), pm.width(), w, h);
    flush_text_rows(dib, renderer.dwrite.as_ref(), &items, mask, cx.s);
    footer
}

pub(crate) fn normalize_reset_label(raw: &str) -> &str {
    let s = raw.trim();
    let s = s.strip_prefix("重置").map_or(s, str::trim_start);
    let s = s.strip_suffix("后重置").map_or(s, str::trim_end);
    s.trim()
}

pub(crate) fn format_reset_after(raw: &str) -> String {
    let clean = normalize_reset_label(raw);
    if clean.is_empty() {
        String::new()
    } else {
        let mut out = clean.to_string();
        out.push_str(" 后重置");
        out
    }
}

pub(crate) fn short_window_label(label: &str) -> Cow<'_, str> {
    let s = label.trim();
    if s.contains('周') || s.contains("7d") || s.contains("7D") {
        Cow::Borrowed("周")
    } else if s.contains('月') || s.contains("30d") {
        Cow::Borrowed("月")
    } else if let Some(rest) = s.strip_suffix("窗口") {
        Cow::Borrowed(rest.trim())
    } else {
        Cow::Borrowed(s)
    }
}

pub(crate) fn display_window_label(label: &str, compact: bool) -> String {
    if compact {
        return short_window_label(label).into_owned();
    }
    let s = label.trim();
    if s.contains('周') || s.eq_ignore_ascii_case("7d") {
        "本周窗口".to_string()
    } else if s.contains('月') || s.eq_ignore_ascii_case("30d") {
        "本月窗口".to_string()
    } else if s.contains("窗口") {
        s.to_string()
    } else {
        let mut out = s.to_string();
        out.push_str(" 窗口");
        out
    }
}

pub(crate) fn lowest_headroom_index(windows: &[crate::state::WindowQuotaView]) -> usize {
    let (mut best_idx, mut best_key) = (0usize, (2u8, f64::INFINITY));
    for (i, w) in windows.iter().enumerate() {
        let rank = match w.tone.as_str() {
            "error" => 0u8,
            "warning" => 1u8,
            _ => 2u8,
        };
        let key = (rank, display_remaining(w.used_percent));
        if key < best_key {
            best_key = key;
            best_idx = i;
        }
    }
    best_idx
}

pub(crate) fn bar_slot_vertical_geom(slot_top: f32, slot_h: f32) -> (f32, f32, f32, bool) {
    let tall = slot_h >= 82.0;
    let label_y = if tall { slot_top + 8.0 } else { slot_top + 5.0 };
    let pct_y = if tall {
        slot_top + 28.0
    } else {
        slot_top + 19.0
    };
    let bar_y = if tall {
        slot_top + slot_h - 18.0
    } else {
        slot_top + slot_h - 14.0
    };
    (
        label_y,
        pct_y,
        bar_y,
        bar_y - (pct_y + HERO_BAR_KPI_H_DP) >= 15.0,
    )
}

#[inline(never)]
pub(crate) fn format_plan_summary(acc: &PlanAccountView, with_labels: bool) -> String {
    if let Some(err) = acc.last_error.as_deref() {
        let mut s = String::from("异常 · ");
        s.extend(err.chars().take(if with_labels { 5 } else { 6 }));
        return s;
    }
    let wq = acc.windows.first();
    let rem = display_remaining(wq.map_or(0.0, |x| x.used_percent))
        .round()
        .max(0.0) as u64;
    let mut out = String::with_capacity(28);
    if let Some(w1) = wq.filter(|_| with_labels) {
        if acc.windows.get(1).is_some() || !normalize_reset_label(&w1.reset_label).is_empty() {
            out.push_str(&short_window_label(&w1.label));
            out.push(' ');
        }
    }
    push_u64_dec(&mut out, rem);
    out.push('%');
    if !with_labels && acc.is_stale {
        out.push_str(" · 旧");
        return out;
    }
    if let Some(w2) = acc.windows.get(1) {
        out.push_str(if with_labels { " · " } else { " / " });
        if with_labels {
            out.push_str(&short_window_label(&w2.label));
            out.push(' ');
        }
        push_u64_dec(
            &mut out,
            display_remaining(w2.used_percent).round().max(0.0) as u64,
        );
        out.push('%');
    } else if let Some(w1) = wq {
        let clean_r = normalize_reset_label(&w1.reset_label);
        if !clean_r.is_empty() {
            out.push_str(" · ");
            out.push_str(clean_r);
        }
    }
    if with_labels && acc.is_stale {
        out.push_str(" (旧)");
    }
    out
}

/// Exact legacy 11-arg entry point preserved for `surfaces/snapshot_hooks.rs`.
#[inline(never)]
#[allow(clippy::too_many_arguments)]
#[cfg_attr(not(feature = "ui-snapshot"), allow(dead_code))]
pub(super) fn draw_card_body_centered(
    v: &mut PixmapMut<'_>,
    items: &mut Vec<TextRow>,
    mask: &mut u64,
    row_hits: &mut Vec<(f64, f64, CardHitAction)>,
    state: &ViewState,
    renderer: &SharedRenderer,
    pal: &SemanticPalette,
    is_dark: bool,
    w_dp: f64,
    h_dp: f64,
    s: f32,
) {
    let pose = CardAnimPose::settled(state);
    let mut hits = Vec::new();
    let (w_px, h_px) = (
        dp_to_px(w_dp, f64::from(s)) as u32,
        dp_to_px(h_dp, f64::from(s)) as u32,
    );
    let cx = CardCx {
        pal,
        is_dark,
        s,
        pose: &pose,
    };
    draw_card_body_animated(
        v,
        items,
        mask,
        &mut hits,
        state,
        renderer,
        cx,
        [w_px, h_px],
        [w_dp, h_dp],
    );
    row_hits.extend(hits.into_iter().map(|(t, b, a, _)| (t, b, a)));
}

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_card_body_animated(
    v: &mut PixmapMut<'_>,
    items: &mut Vec<TextRow>,
    mask: &mut u64,
    hits: &mut Vec<(f64, f64, CardHitAction, CardControlId)>,
    st: &ViewState,
    ren: &SharedRenderer,
    cx: CardCx<'_>,
    px: [u32; 2],
    dp: [f64; 2],
) {
    let ([w_px, h_px], [w_dp, h_dp]) = (px, dp);
    draw_l0_canvas_gradient(v, w_px, h_px, cx);
    let ag = card_has_agents(st);
    let (ft, top, pad) = (if ag { 30.0_f32 } else { 8.0_f32 }, 34.0_f32, 12.0_f32);
    let bh = (h_dp as f32 - top - ft).max(40.0);

    match st.card_tab_mode {
        CardTabMode::Plans if st.accounts.is_empty() => {
            let msg = if st.is_refreshing {
                "正在拉取套餐配额…"
            } else {
                "暂未配置套餐账号，点击绿点刷新或打开设置添加"
            };
            let (mw, fdp) = (
                (w_dp as f32 - pad * 2.0).max(40.0),
                TypeTier::Body.font_dp(),
            );
            let (y, mc) = (top + (bh - 16.0).max(0.0) * 0.5, hex_rgb(cx.pal.muted));
            put_c(
                items,
                mask,
                fit_dp(msg, mw, fdp),
                [pad, y, mw],
                TextRole::Body,
                fdp,
                mc,
            );
        }
        CardTabMode::Plans
            if st.card_plan_mode == CardPlanMode::Stacked && st.accounts.len() > 1 =>
        {
            card_render_metered::draw_stacked_plans_body(
                v,
                items,
                mask,
                hits,
                st,
                ren,
                cx,
                dp,
                [pad, top, bh],
                ag,
            );
        }
        CardTabMode::Plans => {
            if let Some(acc) = st.active_plan() {
                if st.card_style == CardStyle::Ring {
                    draw_ring_card_body(v, items, mask, acc, ren.icons, cx, w_dp, h_dp, pad, ag);
                    let act = CardHitAction::PlanRow(st.active_plan_index);
                    hits.push((top as f64, (top + bh) as f64, act, CardControlId::PlanRow0));
                } else {
                    draw_bar_card_body(
                        v,
                        items,
                        mask,
                        hits,
                        acc,
                        st.active_plan_index,
                        ren,
                        cx,
                        dp,
                        [pad, ft],
                        ag,
                    );
                }
            }
        }
        CardTabMode::Metered => {
            card_render_metered::draw_metered_card_body(
                v,
                items,
                mask,
                hits,
                st,
                ren,
                cx,
                dp,
                [pad, top, ft],
                ag,
            );
        }
    }
    if ag {
        draw_agent_chips_footer(v, items, mask, st, cx, w_dp, h_dp, pad);
    }
}

#[inline(never)]
#[allow(clippy::too_many_arguments)]
fn draw_bar_card_body(
    v: &mut PixmapMut<'_>,
    items: &mut Vec<TextRow>,
    mask: &mut u64,
    hits: &mut Vec<(f64, f64, CardHitAction, CardControlId)>,
    acc: &PlanAccountView,
    idx: usize,
    ren: &SharedRenderer,
    cx: CardCx<'_>,
    dp: [f64; 2],
    pf: [f32; 2],
    ag: bool,
) {
    let ([w_dp, h_dp], [pad, ft], s) = (dp, pf, cx.s);
    let (txt_c, sec_c, mut_c) = (
        hex_rgb(cx.pal.text),
        hex_rgb(cx.pal.text_secondary),
        hex_rgb(cx.pal.muted),
    );
    let mode = CardLayoutMode::Bar {
        windows: acc.windows.len(),
    };
    let spec = compute_card_layout_spec(mode, ag, w_dp, h_dp);
    let compact = spec.density == CardDensity::Compact;
    draw_card_account_subheader(
        v,
        items,
        mask,
        acc,
        ren.icons,
        cx,
        w_dp,
        pad,
        spec.overflow_count,
    );
    let top = 52.0_f32;
    let sh = (h_dp as f32 - ft - top).clamp(54.0, 96.0);
    hits.push((
        34.0,
        (top + sh) as f64,
        CardHitAction::PlanRow(idx),
        CardControlId::PlanRow0,
    ));
    if acc.windows.is_empty() {
        let msg = acc.last_error.as_deref().unwrap_or("暂无窗口配额数据");
        let (mw, fdp) = (
            (w_dp as f32 - pad * 2.0 - 8.0).max(40.0),
            TypeTier::Body.font_dp(),
        );
        let col = if acc.last_error.is_some() {
            hex_rgb(cx.pal.error)
        } else {
            mut_c
        };
        put_c(
            items,
            mask,
            fit_dp(msg, mw, fdp),
            [pad + 4.0, top + (sh - 16.0) * 0.5, mw],
            TextRole::Body,
            fdp,
            col,
        );
        return;
    }

    let mut pt = |t: String, xyw: [f32; 3], role, fdp, rgb| {
        items.push((t, xyw[0], xyw[1], xyw[2], role, fdp, rgb))
    };
    let (n, gutter) = (acc.windows.len().clamp(1, 2), 8.0_f32);
    let sw = (w_dp as f32 - pad * 2.0 - gutter * (n as f32 - 1.0)) / n as f32;
    let active_slot = lowest_headroom_index(&acc.windows);
    let (hdp, bdp, mdp) = (
        TypeTier::HeroBar.font_dp(),
        TypeTier::Body.font_dp(),
        TypeTier::Meta.font_dp(),
    );
    let (ly, py, by, show_rst) = bar_slot_vertical_geom(top, sh);
    let iw = (sw - 20.0).max(20.0);

    for (i, wq) in acc.windows.iter().take(2).enumerate() {
        let sx = pad + i as f32 * (sw + gutter);
        let rem = cx.pose.quota_rem(i, display_remaining(wq.used_percent));
        let lvl = headroom_level(wq.used_percent, &wq.tone, &wq.risk, wq.threshold_percent);
        let rect = [sx, top, sw, sh];
        if i == active_slot {
            draw_l1_active_slot(v, rect, lvl, CardControlId::PlanRow0, cx);
        } else {
            let cs = (cx.pal.card_top, cx.pal.card_bottom);
            draw_l1_interactive(v, rect, cs, CardControlId::PlanRow0, cx);
        }
        pt(
            fit_dp(&display_window_label(&wq.label, compact), iw, bdp),
            [sx + 10.0, ly, iw],
            TextRole::Body,
            bdp,
            sec_c,
        );
        let ptxt = format_pct_rounded(rem);
        let pw = estimate_text_width_dp(&ptxt, hdp);
        pt(
            ptxt,
            [sx + 10.0, py, iw.max(24.0)],
            TextRole::NumericBold,
            hdp,
            txt_c,
        );
        let br = [(sx + 10.0) * s, by * s, iw * s, CARD_BAR_HEIGHT as f32 * s];
        draw_card_progress_bar(v, br, rem, wq.threshold_percent, lvl, cx);
        let rmeta = format_reset_after(&wq.reset_label);
        if !rmeta.is_empty() {
            if sw < 156.0 {
                if show_rst {
                    let row = [sx + 10.0, py + HERO_BAR_KPI_H_DP, iw];
                    pt(fit_dp(&rmeta, iw, mdp), row, TextRole::Body, mdp, mut_c);
                }
            } else {
                let raw_mrw = (sw - 26.0 - pw).max(36.0);
                let mrw = if raw_mrw >= 48.0 {
                    (raw_mrw / 16.0).floor() * 16.0
                } else {
                    36.0
                };
                let fr = fit_dp(&rmeta, mrw, mdp);
                let (rx, rmw) = trailing_text_x(
                    ren.dwrite.as_ref(),
                    &fr,
                    TextRole::Body,
                    mdp,
                    mrw,
                    20.0,
                    s,
                    sx + sw - 10.0,
                );
                pt(fr, [rx, py + 6.0, rmw], TextRole::Body, mdp, mut_c);
            }
        }
    }
}
