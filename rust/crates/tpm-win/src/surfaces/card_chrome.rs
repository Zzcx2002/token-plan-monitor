#![forbid(unsafe_code)]

//! Chrome layout & header rendering for `DesktopCardSurface` (no min/max/close buttons).

use std::f32::consts::PI;
use tiny_skia::{Color, LineCap, Paint, Path, PathBuilder, PixmapMut, Stroke, Transform};
use tpm_core::presentation::{
    adaptive_ring_card_layout, chrome_button_size, display_remaining, headroom_level,
    headroom_palette, headroom_threshold_color, parse_hex_rgb, HeadroomLevel, SemanticPalette,
};

use super::card::card_anim::{CardAnimPose, CardControlId};
use super::card_chips::{
    blend_color, card_shows_style_toggle, clamped_radius_dp, draw_l1_active_slot_uniform,
    draw_l1_interactive, ink_a, inset_rect_px, put_c, stroke_top_specular_rim, tint_for,
    window_has_real_risk, CardCx,
};
use super::card_render::draw_card_account_subheader;
pub(super) use super::surface_chrome::create_card_window;
use super::{hex_rgb, hex_rgba, TextRow};
use crate::main_window::controls::fit_dp;
use crate::render::app_icon::{draw_app_icon_dp, AppIconStatus};
use crate::render::canvas::{arc_path, fill_circle, fill_rounded_rect, stroke_rounded_rect};
use crate::render::gradients::{draw_chord_ring_grad, fill_v_grad_rrect};
use crate::render::icons::{
    draw_chevron_horizontal, draw_refresh_icon, draw_theme_icon, ThemeIconKind,
};
use crate::render::layout_kit::{format_pct_rounded, format_ratio_pair, TypeTier};
use crate::state::{CardPlanMode, CardStyle, CardTabMode, ViewState};
use crate::win32_sys::dwrite::TextRole;

#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) struct CardChromeLayout {
    pub dot_cx: f64,
    pub dot_cy: f64,
    pub refresh_left: f64,
    pub refresh_right: f64,
    pub pill_x: f64,
    pub pill_y: f64,
    pub pill_w: f64,
    pub pill_h: f64,
    pub style_x: f64,
    pub style_w: f64,
    pub pager_x: f64,
    pub pager_w: f64,
    pub theme_left: f64,
    pub theme_right: f64,
    pub footer_top: f64,
}

pub(crate) fn card_chrome_layout(w_dp: f64, h_dp: f64, _scale: f64) -> CardChromeLayout {
    let m = chrome_button_size(w_dp);
    let pill_w = if w_dp <= 336.0 { 70.0 } else { 82.0 };
    let (pill_x, style_w) = (50.0, 24.0);
    let style_x = pill_x + pill_w + 6.0;
    let pager_x = style_x + style_w + 6.0;
    let theme_right = w_dp - 4.0;
    let theme_left = theme_right - m.theme_width_dp as f64;
    let pager_w = if w_dp < 292.0 || pager_x + 56.0 >= theme_left - 4.0 {
        36.0
    } else {
        56.0
    };
    CardChromeLayout {
        dot_cx: 38.0,
        dot_cy: 16.0,
        refresh_left: 28.0,
        refresh_right: 48.0,
        pill_x,
        pill_y: 6.0,
        pill_w,
        pill_h: 20.0,
        style_x,
        style_w,
        pager_x,
        pager_w,
        theme_left,
        theme_right,
        footer_top: (h_dp - 26.0).max(34.0),
    }
}

pub(crate) const fn ring_max_count(w_dp: f64) -> usize {
    if w_dp < 360.0 {
        2
    } else if w_dp < 460.0 {
        3
    } else {
        4
    }
}

pub(crate) use super::card_render::format_reset_after;

fn rgb8(hex: u32) -> Color {
    Color::from_rgba8((hex >> 16) as u8, (hex >> 8) as u8, hex as u8, 255)
}

fn fill_rr(v: &mut PixmapMut<'_>, r_dp: [f32; 4], rad_dp: f32, s: f32, c: Color) {
    fill_rounded_rect(
        v,
        r_dp[0] * s,
        r_dp[1] * s,
        r_dp[2] * s,
        r_dp[3] * s,
        rad_dp * s,
        c,
    );
}

fn stroke_s(v: &mut PixmapMut<'_>, path: &Path, c: Color, w: f32, cap: LineCap) {
    let mut p = Paint {
        anti_alias: true,
        ..Paint::default()
    };
    p.set_color(c);
    v.stroke_path(
        path,
        &p,
        &Stroke {
            width: w,
            line_cap: cap,
            ..Stroke::default()
        },
        Transform::identity(),
        None,
    );
}

fn draw_soft_pill(v: &mut PixmapMut<'_>, r_dp: [f32; 4], cx: CardCx<'_>, ids: &[CardControlId]) {
    let (mut ht, mut pt, mut ins) = (0.0_f32, 0.0_f32, 0.0_f32);
    for &id in ids {
        ht = ht.max(cx.pose.hover_t(id));
        pt = pt.max(cx.pose.press_t(id));
        ins = ins.max(cx.pose.press_inset_px(id, cx.s));
    }
    let [x, y, w, h] = inset_rect_px(r_dp, ins, cx.s);
    let r = clamped_radius_dp(8.0, w / cx.s.max(0.5), h / cx.s.max(0.5)) * cx.s;
    let base = if cx.is_dark { 14.0 } else { 10.0 };
    let fa = (base + ht * 16.0 + pt * 18.0).clamp(0.0, 64.0) as u8;
    fill_rounded_rect(v, x, y, w, h, r, ink_a(cx.is_dark, fa));
    let m = ht.max(pt);
    if m > 0.02 {
        let ba = (m * if cx.is_dark { 34.0 } else { 28.0 }) as u8;
        stroke_rounded_rect(v, x, y, w, h, r, 1.0, ink_a(cx.is_dark, ba));
    }
}

fn draw_btn_bg(
    v: &mut PixmapMut<'_>,
    r_dp: [f32; 4],
    id: CardControlId,
    cx: CardCx<'_>,
    force: bool,
) {
    let (ht, pt) = (cx.pose.hover_t(id), cx.pose.press_t(id));
    if !force && ht <= 0.01 && pt <= 0.01 {
        return;
    }
    let [x, y, w, h] = inset_rect_px(r_dp, cx.pose.press_inset_px(id, cx.s), cx.s);
    let hov = hex_rgba(cx.pal.hover, 255);
    let fill = if force {
        hov
    } else {
        let t = tint_for(hov, ht, pt, cx.is_dark);
        blend_color(hex_rgba(cx.pal.hover, 0), t, ht.max(pt))
    };
    let r = clamped_radius_dp(8.0, w / cx.s.max(0.5), h / cx.s.max(0.5)) * cx.s;
    fill_rounded_rect(v, x, y, w, h, r, fill);
}

#[inline(never)]
#[allow(clippy::too_many_arguments)]
#[cfg_attr(not(feature = "ui-snapshot"), allow(dead_code))]
pub(super) fn draw_card_header_chrome_centered(
    v: &mut PixmapMut<'_>,
    items: &mut Vec<TextRow>,
    mask: &mut u64,
    g: &CardChromeLayout,
    state: &ViewState,
    pal: &SemanticPalette,
    is_dark: bool,
    w_px: u32,
    s: f32,
    hov_r: bool,
    hov_t: bool,
    spin: usize,
    reduce: bool,
) -> bool {
    let mut pose = CardAnimPose::settled(state);
    if hov_r {
        pose.hover.set_target(CardControlId::Refresh, true);
    }
    if hov_t {
        pose.hover.set_target(CardControlId::ThemeToggle, true);
    }
    pose.spinner_deg = (spin % 15) as f32 * 24.0;
    let cx = CardCx {
        pal,
        is_dark,
        s,
        pose: &pose,
    };
    draw_card_header_chrome_animated(v, items, mask, g, state, cx, w_px, reduce)
}

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_card_header_chrome_animated(
    v: &mut PixmapMut<'_>,
    items: &mut Vec<TextRow>,
    mask: &mut u64,
    g: &CardChromeLayout,
    state: &ViewState,
    cx: CardCx<'_>,
    w_px: u32,
    reduce: bool,
) -> bool {
    let (s, pal, pose, is_dark) = (cx.s, cx.pal, cx.pose, cx.is_dark);
    let text_rgb = hex_rgb(pal.text);
    let status_hex = match state.worst_quota_tone() {
        "error" => pal.error,
        "warning" => pal.warning,
        _ => pal.success,
    };
    let (r_ht, r_pt) = (
        pose.hover_t(CardControlId::Refresh),
        pose.press_t(CardControlId::Refresh),
    );
    draw_app_icon_dp(v, 10.0, 8.0, 16.0, s, AppIconStatus::Ok);
    let (dcx, dcy) = (g.dot_cx as f32 * s, g.dot_cy as f32 * s);
    if r_ht > 0.01 || r_pt > 0.01 || state.is_refreshing {
        let rw = (g.refresh_right - g.refresh_left) as f32;
        draw_btn_bg(
            v,
            [g.refresh_left as f32, 5.0, rw, 22.0],
            CardControlId::Refresh,
            cx,
            state.is_refreshing,
        );
        if state.is_refreshing && !reduce {
            if let Some(p) = arc_path(dcx, dcy, 12.5 * s * 0.38, pose.spinner_deg, 210.0) {
                let sw = (12.5 * s * 0.13).max(1.3);
                stroke_s(v, &p, hex_rgba(pal.accent, 255), sw, LineCap::Round);
            }
        } else {
            let ic = hex_rgba(
                if state.is_refreshing {
                    pal.accent
                } else {
                    pal.text
                },
                255,
            );
            draw_refresh_icon(v, dcx, dcy, 12.5 * s, ic);
        }
    } else {
        fill_circle(v, dcx, dcy, 3.8 * s, hex_rgba(status_hex, 255));
        if pose.confirm_t > 0.01 {
            let rad = (3.8 + (1.0 - pose.confirm_t) * 5.0) * s;
            let pa = (pose.confirm_t * 165.0).round() as u8;
            stroke_rounded_rect(
                v,
                dcx - rad,
                dcy - rad,
                rad * 2.0,
                rad * 2.0,
                rad,
                1.3 * s,
                hex_rgba(status_hex, pa),
            );
        }
    }

    let (px, py, pw, ph) = (
        g.pill_x as f32,
        g.pill_y as f32,
        g.pill_w as f32,
        g.pill_h as f32,
    );
    let track = if is_dark {
        Color::from_rgba8(0, 0, 0, 71)
    } else {
        ink_a(false, 14)
    };
    fill_rr(v, [px, py, pw, ph], ph * 0.5, s, track);
    let (seg_w, seg_h) = (pw * 0.5 - 3.0, ph - 4.0);
    for (ctrl, sx, active) in [
        (CardControlId::ModePlans, px + 2.0, pose.thumb_frac < 0.5),
        (
            CardControlId::ModeMetered,
            px + pw * 0.5 + 1.0,
            pose.thumb_frac >= 0.5,
        ),
    ] {
        let ht = pose.hover_t(ctrl);
        if !active && ht > 0.01 {
            let a = (ht * if is_dark { 22.0 } else { 16.0 }) as u8;
            fill_rr(
                v,
                [sx, py + 2.0, seg_w, seg_h],
                seg_h * 0.5,
                s,
                ink_a(is_dark, a),
            );
        }
    }
    let act = if pose.thumb_frac < 0.5 {
        CardControlId::ModePlans
    } else {
        CardControlId::ModeMetered
    };
    let trect = [
        (px + 2.0) + (pw * 0.5 - 1.0) * pose.thumb_frac,
        py + 2.0,
        seg_w,
        seg_h,
    ];
    let [tx, ty, tw, th] = inset_rect_px(trect, pose.press_inset_px(act, s), s);
    let (t0, t1) = if is_dark {
        (hex_rgba(pal.card_elevated, 255), hex_rgba(pal.card, 255))
    } else {
        (rgb8(0xFFFFFF), rgb8(0xF6F7FA))
    };
    let (tht, tpt) = (pose.hover_t(act), pose.press_t(act));
    fill_v_grad_rrect(
        v,
        [tx, ty, tw, th, th * 0.5],
        tint_for(t0, tht, tpt, is_dark),
        tint_for(t1, tht, tpt, is_dark),
    );
    stroke_top_specular_rim(v, tx, ty, tw, th * 0.5, is_dark);

    let (body_dp, meta_dp) = (TypeTier::Body.font_dp(), TypeTier::Meta.font_dp());
    let mut tc = |t: &str, xyw: [f32; 3], role, dp, c| {
        put_c(items, mask, t.to_string(), xyw, role, dp, c);
    };
    tc(
        "套餐",
        [px + 2.0, py + 2.5, seg_w],
        TextRole::Body,
        body_dp,
        text_rgb,
    );
    tc(
        "按量",
        [px + pw * 0.5 + 1.0, py + 2.5, seg_w],
        TextRole::Body,
        body_dp,
        text_rgb,
    );
    if card_shows_style_toggle(state) {
        draw_soft_pill(
            v,
            [g.style_x as f32, py, g.style_w as f32, ph],
            cx,
            &[CardControlId::ToggleStyle],
        );
        let lbl = if state.card_style == CardStyle::Ring {
            "环"
        } else {
            "条"
        };
        tc(
            lbl,
            [g.style_x as f32, py + 2.5, g.style_w as f32],
            TextRole::Body,
            body_dp,
            text_rgb,
        );
    }
    let can_page = state.card_tab_mode == CardTabMode::Plans
        && state.card_plan_mode == CardPlanMode::Single
        && state.accounts.len() > 1;
    let has_pager = can_page && g.pager_x + g.pager_w <= g.theme_left - 2.0;
    if has_pager {
        let p_ids = [CardControlId::PrevPlan, CardControlId::NextPlan];
        draw_soft_pill(v, [g.pager_x as f32, py, g.pager_w as f32, ph], cx, &p_ids);
        let hw = g.pager_w as f32 * 0.5;
        for (i, &ctrl) in p_ids.iter().enumerate() {
            let ht = pose.hover_t(ctrl);
            if ht > 0.01 {
                let a = (ht * if is_dark { 22.0 } else { 18.0 }) as u8;
                fill_rr(
                    v,
                    [g.pager_x as f32 + hw * i as f32, py, hw, ph],
                    8.0,
                    s,
                    ink_a(is_dark, a),
                );
            }
        }
        let idx = state.active_plan_index.min(state.accounts.len() - 1) + 1;
        let (ptx, ptw) = if g.pager_w < 50.0 {
            (g.pager_x as f32, g.pager_w as f32)
        } else {
            let (my, cc) = ((py + ph * 0.5) * s, hex_rgba(pal.text_secondary, 255));
            draw_chevron_horizontal(v, (g.pager_x as f32 + 9.0) * s, my, 7.0 * s, false, cc);
            let rx = (g.pager_x as f32 + g.pager_w as f32 - 9.0) * s;
            draw_chevron_horizontal(v, rx, my, 7.0 * s, true, cc);
            (g.pager_x as f32 + 13.0, (g.pager_w as f32 - 26.0).max(16.0))
        };
        let ratio = format_ratio_pair(idx, state.accounts.len());
        tc(
            &ratio,
            [ptx, py + 3.0, ptw],
            TextRole::Numeric,
            meta_dp,
            hex_rgb(pal.text_secondary),
        );
    }

    let m = chrome_button_size((w_px as f32 / s.max(0.5)) as f64);
    let (tw_dp, th_dp) = (m.theme_width_dp as f32, m.theme_height_dp as f32);
    let (tx_dp, ty_dp) = (w_px as f32 / s.max(0.5) - tw_dp - 4.0, (32.0 - th_dp) * 0.5);
    draw_btn_bg(
        v,
        [tx_dp, ty_dp, tw_dp, th_dp],
        CardControlId::ThemeToggle,
        cx,
        false,
    );
    let kind = if is_dark {
        ThemeIconKind::Dark
    } else {
        ThemeIconKind::Light
    };
    draw_theme_icon(
        v,
        (tx_dp + tw_dp * 0.5) * s,
        (ty_dp + th_dp * 0.5) * s,
        14.0 * s,
        kind,
        hex_rgba(pal.text, 255),
    );
    has_pager
}

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_ring_card_body(
    v: &mut PixmapMut<'_>,
    items: &mut Vec<TextRow>,
    mask: &mut u64,
    acc: &crate::state::PlanAccountView,
    icons: &crate::render::brand_icons::BrandIconPool,
    cx: CardCx<'_>,
    w_dp: f64,
    h_dp: f64,
    pad_dp: f32,
    show_agents: bool,
) {
    let (text_rgb, muted_rgb, s) = (hex_rgb(cx.pal.text), hex_rgb(cx.pal.muted), cx.s);
    let vis_rings = acc.windows.len().min(ring_max_count(w_dp));
    let has_risk = acc.windows.iter().take(vis_rings).any(window_has_real_risk);
    let layout =
        adaptive_ring_card_layout(w_dp, h_dp, vis_rings.max(1), false, show_agents, has_risk);
    let extra = acc.windows.len().saturating_sub(vis_rings);
    draw_card_account_subheader(v, items, mask, acc, icons, cx, w_dp, pad_dp, extra);
    let (cy0, cw) = (52.0_f32, (w_dp as f32 - pad_dp * 2.0).max(80.0));
    let ch = (h_dp as f32 - if show_agents { 34.0 } else { 8.0 } - cy0).max(60.0);
    let mut worst_lvl: Option<HeadroomLevel> = None;
    for wq in acc.windows.iter().take(vis_rings) {
        let lvl = headroom_level(wq.used_percent, &wq.tone, &wq.risk, wq.threshold_percent);
        if matches!(lvl, HeadroomLevel::Critical) {
            worst_lvl = Some(lvl);
            break;
        } else if matches!(lvl, HeadroomLevel::Tight) {
            worst_lvl = Some(lvl);
        }
    }
    if let Some(wl) = worst_lvl {
        draw_l1_active_slot_uniform(v, [pad_dp, cy0, cw, ch], wl, CardControlId::PlanRow0, cx);
    } else {
        let cs = (cx.pal.card_top, cx.pal.card_bottom);
        draw_l1_interactive(v, [pad_dp, cy0, cw, ch], cs, CardControlId::PlanRow0, cx);
    }
    let mut tc = |t: String, xyw: [f32; 3], role, dp, c| put_c(items, mask, t, xyw, role, dp, c);
    if acc.windows.is_empty() {
        let msg = acc.last_error.as_deref().unwrap_or("暂无窗口配额数据");
        let col = if acc.last_error.is_some() {
            hex_rgb(cx.pal.error)
        } else {
            muted_rgb
        };
        let bdp = TypeTier::Body.font_dp();
        tc(
            fit_dp(msg, cw - 16.0, bdp),
            [pad_dp + 8.0, cy0 + (ch - 16.0) * 0.5, cw - 16.0],
            TextRole::Body,
            bdp,
            col,
        );
        return;
    }

    let total = vis_rings.max(1);
    let diam_dp = (ch - 32.0).clamp(52.0, 74.0).min(layout.diameter as f32);
    let stroke_px = layout.stroke as f32 * s;
    let kpi_dp = if diam_dp < 56.0 {
        TypeTier::HeroRingCompact.font_dp()
    } else {
        TypeTier::HeroRing.font_dp()
    };
    let (meta_dp, cy_dp, col_w) = (
        TypeTier::Meta.font_dp(),
        cy0 + ((ch - 18.0 - diam_dp) * 0.5).max(6.0) + diam_dp * 0.5,
        (cw - 8.0) / total as f32,
    );
    for (i, wq) in acc.windows.iter().take(vis_rings).enumerate() {
        let cx_dp = if total == 1 {
            (w_dp * 0.5) as f32
        } else {
            layout.centers.get(i).copied().unwrap_or(w_dp * 0.5) as f32
        };
        let rem = cx.pose.quota_rem(i, display_remaining(wq.used_percent));
        let lvl = headroom_level(wq.used_percent, &wq.tone, &wq.risk, wq.threshold_percent);
        let (rcx, rcy, r) = (
            cx_dp * s,
            cy_dp * s,
            ((diam_dp * s - stroke_px) * 0.5).max(4.0),
        );
        if let Some(bg) = PathBuilder::from_circle(rcx, rcy, r) {
            let bg_c = hex_rgba(
                if rem <= 0.0 {
                    cx.pal.depleted_trough
                } else {
                    cx.pal.trough
                },
                255,
            );
            stroke_s(v, &bg, bg_c, stroke_px, LineCap::Butt);
        }
        let pct = rem.clamp(0.0, 100.0) as f32;
        if pct > 0.2 {
            let (sh, eh) = headroom_palette(cx.pal, lvl);
            let cols = [
                parse_hex_rgb(sh).unwrap_or((0, 122, 255)),
                parse_hex_rgb(eh).unwrap_or((64, 156, 255)),
            ];
            draw_chord_ring_grad(v, [rcx, rcy, r, -90.0, pct * 3.6, stroke_px], cols);
        }
        if wq.threshold_percent > 0.0 && wq.threshold_percent < 100.0 {
            let (sy, sx) = ((-90.0 + wq.threshold_percent as f32 * 3.6) * PI / 180.0).sin_cos();
            let (r0, r1) = (r - stroke_px * 0.52, r + stroke_px * 0.52);
            let mut pb = PathBuilder::new();
            pb.move_to(rcx + r0 * sx, rcy + r0 * sy);
            pb.line_to(rcx + r1 * sx, rcy + r1 * sy);
            if let Some(tick) = pb.finish() {
                let tc_hex = headroom_threshold_color(cx.pal, rem, wq.threshold_percent);
                stroke_s(v, &tick, hex_rgba(tc_hex, 255), 1.3, LineCap::Round);
            }
        }
        put_c(
            items,
            mask,
            format_pct_rounded(rem),
            [cx_dp - diam_dp * 0.5, cy_dp - kpi_dp * 0.66, diam_dp],
            TextRole::NumericBold,
            kpi_dp,
            text_rgb,
        );
        if super::card_render::card_offline::is_reset_pending(wq) {
            let max_w = (col_w - 4.0).max(58.0);
            super::card_render::card_offline::draw_card_reset_pending_pill(
                v,
                items,
                mask,
                cx_dp,
                cy_dp + diam_dp * 0.5 + 3.0,
                max_w,
                1,
                cx,
            );
        } else {
            let reset_after = format_reset_after(&wq.reset_label);
            let reset_txt = if reset_after.is_empty() {
                wq.label.clone()
            } else {
                format!("{} · {}", wq.label, reset_after)
            };
            let rst_w = (col_w - 4.0).max(48.0);
            let rx = (cx_dp - rst_w * 0.5).clamp(pad_dp + 2.0, pad_dp + cw - rst_w - 2.0);
            put_c(
                items,
                mask,
                fit_dp(&reset_txt, rst_w, meta_dp),
                [rx, cy_dp + diam_dp * 0.5 + 4.0, rst_w],
                TextRole::Body,
                meta_dp,
                muted_rgb,
            );
        }
    }
}
