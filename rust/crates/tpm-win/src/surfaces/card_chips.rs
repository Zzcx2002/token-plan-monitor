#![forbid(unsafe_code)]

//! Footer Agent chips, shared card layout/mode helpers, and `L0`/`L1` Sequoia gradients.

use tiny_skia::{Color, PixmapMut};
use tpm_core::presentation::layout::{card_min_size_dp, CardLayoutMode, CardLayoutSpec};
use tpm_core::presentation::{HeadroomLevel, SemanticPalette};

use super::card::card_anim::{CardAnimPose, CardControlId, HoverTracker, PressTracker};
use super::{hex_rgb, hex_rgba, TextRow};
use crate::main_window::controls::{estimate_text_width_dp, fit_dp};
use crate::render::agent_phase_anim::{
    build_phase_slot_mode, draw_agent_phase_icon, phase_anim_kind_for,
    phase_color_mode_for_palette, SlotBgSpec,
};
use crate::render::canvas::{fill_rounded_rect, rgb_color};
use crate::render::gradients::{draw_soft_card, fill_diag_grad_rrect, fill_v_grad_rrect};
use crate::render::icons::draw_bot_glyph;
use crate::render::layout_kit::{draw_resolved_icon_dp, format_plus_count, IconRef, TypeTier};
#[cfg(test)]
use crate::state::{AgentPhase, AgentRowView};
use crate::state::{
    CardMeteredMode, CardPlanMode, CardStyle, CardTabMode, ViewState, WindowQuotaView,
};
use crate::win32_sys::dwrite::TextRole;

/// Shared immutable draw context for `DesktopCard` renderers (`Copy`).
#[derive(Clone, Copy)]
pub(super) struct CardCx<'a> {
    pub pal: &'a SemanticPalette,
    pub is_dark: bool,
    pub s: f32,
    pub pose: &'a CardAnimPose,
}

/// Inner module radius strictly `<= 8dp` Win11 outer frame (`D-31` / `D-37`).
pub(super) const CARD_INNER_RADIUS_DP: f32 = 6.0;

#[path = "card_chips_helpers.rs"]
pub(in crate::surfaces) mod helpers;
#[allow(unused_imports)]
pub(in crate::surfaces) use self::helpers::{blend_color, draw_h_fading_line};
pub(in crate::surfaces) use self::helpers::{
    card_frame_reduce_motion, card_frame_snapshot_mode, clamped_radius_dp, draw_l0_canvas_gradient,
    ink_a, inset_rect_px, put_c, record_card_phase_slot, stroke_top_specular_rim, tint_for,
    CardPhaseFrameGuard,
};

/// Strict real quota risk check (`QA-R7-1`: only `warning`/`error` tone or `warn`/`crit` risk).
#[inline]
pub(crate) fn window_has_real_risk(w: &WindowQuotaView) -> bool {
    w.tone == "warning"
        || w.tone == "error"
        || w.risk.eq_ignore_ascii_case("warn")
        || w.risk.eq_ignore_ascii_case("crit")
}

/// Dormant Orca Bots are completely hidden (`D-27`).
#[cfg(test)]
#[inline]
pub(crate) const fn is_visible_card_agent(a: &AgentRowView) -> bool {
    !(a.is_bot && matches!(a.phase, AgentPhase::Idle))
}

#[inline(never)]
pub(crate) fn card_has_agents(state: &ViewState) -> bool {
    !crate::state_m3::visible_card_agent_rows(state).is_empty()
}

pub(crate) fn card_layout_mode_for(state: &ViewState) -> CardLayoutMode {
    match state.card_tab_mode {
        CardTabMode::Plans if state.accounts.is_empty() => CardLayoutMode::Empty,
        CardTabMode::Plans
            if state.card_plan_mode == CardPlanMode::Stacked && state.accounts.len() > 1 =>
        {
            CardLayoutMode::StackedPlans {
                count: state.accounts.len(),
            }
        }
        CardTabMode::Plans => match state.active_plan() {
            Some(acc) if state.card_style == CardStyle::Ring => CardLayoutMode::Ring {
                windows: acc.windows.len(),
                has_risk: acc.windows.iter().any(window_has_real_risk),
            },
            Some(acc) => CardLayoutMode::Bar {
                windows: acc.windows.len(),
            },
            None => CardLayoutMode::Empty,
        },
        CardTabMode::Metered if !state.metered.enabled => CardLayoutMode::Empty,
        CardTabMode::Metered if state.card_metered_mode == CardMeteredMode::Stacked => {
            CardLayoutMode::StackedMetered {
                count: state.metered.accounts.len(),
            }
        }
        CardTabMode::Metered => CardLayoutMode::MeteredSummary,
    }
}

#[inline]
pub(crate) fn card_shows_style_toggle(state: &ViewState) -> bool {
    matches!(
        card_layout_mode_for(state),
        CardLayoutMode::Bar { .. } | CardLayoutMode::Ring { .. }
    )
}

pub(crate) fn card_min_size_for(state: &ViewState) -> CardLayoutSpec {
    card_min_size_dp(card_layout_mode_for(state), card_has_agents(state))
}

#[inline]
pub(crate) const fn is_single_card_mode(mode: CardLayoutMode) -> bool {
    !matches!(
        mode,
        CardLayoutMode::StackedPlans { .. } | CardLayoutMode::StackedMetered { .. }
    )
}

pub(crate) fn resolve_mode_transition_height(
    cur_h_dp: f64,
    req_min_h_dp: f64,
    prev_single: bool,
    now_single: bool,
    single_saved: &mut Option<f64>,
) -> f64 {
    if prev_single && !now_single {
        *single_saved = Some(cur_h_dp);
        cur_h_dp.max(req_min_h_dp)
    } else if !prev_single && now_single {
        single_saved.take().unwrap_or(cur_h_dp).max(req_min_h_dp)
    } else {
        cur_h_dp.max(req_min_h_dp)
    }
}

pub(super) fn draw_l1_interactive(
    v: &mut PixmapMut<'_>,
    r_dp: [f32; 4],
    fills: (&str, &str),
    id: CardControlId,
    cx: CardCx<'_>,
) {
    let (ht, pt) = (cx.pose.hover_t(id), cx.pose.press_t(id));
    let [x, y, w, h] = inset_rect_px(r_dp, cx.pose.press_inset_px(id, cx.s), cx.s);
    let r = clamped_radius_dp(CARD_INNER_RADIUS_DP, w / cx.s.max(0.5), h / cx.s.max(0.5)) * cx.s;
    let fill = [
        tint_for(hex_rgba(fills.0, 255), ht, pt, cx.is_dark),
        tint_for(hex_rgba(fills.1, 255), ht, pt, cx.is_dark),
    ];
    let boost = (ht.clamp(0.0, 1.0) * 10.0).round() as u8;
    let border = if cx.is_dark {
        [
            ink_a(true, 18u8.saturating_add(boost)),
            ink_a(true, 8u8.saturating_add(boost / 2)),
        ]
    } else {
        [
            ink_a(false, 10u8.saturating_add(boost / 2)),
            ink_a(false, 18u8.saturating_add(boost / 2)),
        ]
    };
    draw_soft_card(v, [x, y, w, h, r], fill, border, cx.is_dark);
    stroke_top_specular_rim(v, x, y, w, r, cx.is_dark);
}

pub(super) fn draw_l1_module(v: &mut PixmapMut<'_>, r_dp: [f32; 4], cx: CardCx<'_>) {
    let zero = CardAnimPose {
        thumb_frac: 0.0,
        quota_pcts: [0.0; 4],
        hover: HoverTracker::new(),
        press: PressTracker::new(),
        spinner_deg: 0.0,
        spin_tail_t: 0.0,
        plan_fade_t: 1.0,
        confirm_t: 0.0,
    };
    let zcx = CardCx { pose: &zero, ..cx };
    draw_l1_interactive(
        v,
        r_dp,
        (cx.pal.card_top, cx.pal.card_bottom),
        CardControlId::None,
        zcx,
    );
}

pub(super) fn draw_l1_active_slot(
    v: &mut PixmapMut<'_>,
    r_dp: [f32; 4],
    lvl: HeadroomLevel,
    id: CardControlId,
    cx: CardCx<'_>,
) {
    draw_l1_active_slot_inner(v, r_dp, lvl, id, cx, false);
}

pub(super) fn draw_l1_active_slot_uniform(
    v: &mut PixmapMut<'_>,
    r_dp: [f32; 4],
    lvl: HeadroomLevel,
    id: CardControlId,
    cx: CardCx<'_>,
) {
    draw_l1_active_slot_inner(v, r_dp, lvl, id, cx, true);
}

fn draw_l1_active_slot_inner(
    v: &mut PixmapMut<'_>,
    r_dp: [f32; 4],
    lvl: HeadroomLevel,
    id: CardControlId,
    cx: CardCx<'_>,
    uniform_wash: bool,
) {
    let is_warn = matches!(lvl, HeadroomLevel::Critical | HeadroomLevel::Tight);
    let (tone_hex, wash_rgb, wash_a) = match (lvl, cx.is_dark) {
        (HeadroomLevel::Critical, true) => (cx.pal.status_error_dot, (248, 113, 113), 22u8),
        (HeadroomLevel::Critical, false) => (cx.pal.status_error_dot, (239, 68, 68), 20u8),
        (HeadroomLevel::Tight, true) => (cx.pal.status_warning_dot, (245, 158, 11), 22u8),
        (HeadroomLevel::Tight, false) => (cx.pal.status_warning_dot, (245, 158, 11), 20u8),
        (_, true) => (cx.pal.status_info_dot, (64, 156, 255), 16u8),
        (_, false) => (cx.pal.status_info_dot, (0, 122, 255), 14u8),
    };
    let (ht, pt) = (cx.pose.hover_t(id), cx.pose.press_t(id));
    let [x, y, w, h] = inset_rect_px(r_dp, cx.pose.press_inset_px(id, cx.s), cx.s);
    let r = clamped_radius_dp(CARD_INNER_RADIUS_DP, w / cx.s.max(0.5), h / cx.s.max(0.5)) * cx.s;
    let fill = [
        tint_for(hex_rgba(cx.pal.card_top, 255), ht, pt, cx.is_dark),
        tint_for(hex_rgba(cx.pal.card_bottom, 255), ht, pt, cx.is_dark),
    ];
    let tone = hex_rgb(tone_hex);
    let border = if cx.is_dark {
        let base_a = if is_warn { 77u8 } else { 48u8 };
        [
            rgb_color(tone, base_a.saturating_add((ht * 14.0) as u8)),
            ink_a(true, 8),
        ]
    } else {
        let base_a = if is_warn { 71u8 } else { 42u8 };
        [
            rgb_color(tone, base_a.saturating_add((ht * 12.0) as u8)),
            ink_a(false, 18),
        ]
    };
    draw_soft_card(v, [x, y, w, h, r], fill, border, cx.is_dark);
    if w > 2.0 && h > 2.0 {
        let rect = [x + 1.0, y + 1.0, w - 2.0, h - 2.0, (r - 1.0).max(0.0)];
        if uniform_wash {
            let ua =
                ((wash_a as f32 * 0.65).round() as u8).saturating_add((ht * 5.0).round() as u8);
            fill_rounded_rect(
                v,
                rect[0],
                rect[1],
                rect[2],
                rect[3],
                rect[4],
                rgb_color(wash_rgb, ua),
            );
        } else {
            let top_a = wash_a.saturating_add((ht * 6.0).round() as u8);
            fill_diag_grad_rrect(v, rect, rgb_color(wash_rgb, top_a), rgb_color(wash_rgb, 0));
        }
    }
    stroke_top_specular_rim(v, x, y, w, r, cx.is_dark);
}

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_agent_chips_footer(
    v: &mut PixmapMut<'_>,
    items: &mut Vec<TextRow>,
    mask: &mut u64,
    state: &ViewState,
    cx: CardCx<'_>,
    w_dp: f64,
    h_dp: f64,
    pad_dp: f32,
    mut tooltip_hits: Option<&mut Vec<([f32; 4], String)>>,
) {
    let fy = (h_dp as f32 - 26.0).max(34.0);
    if fy >= 38.0 {
        super::surface_chrome::draw_inset_hairline(
            v,
            pad_dp,
            fy - 5.0,
            w_dp as f32 - pad_dp * 2.0,
            0.0,
            cx.s,
            cx.is_dark,
        );
    }
    let visible = crate::state_m3::visible_card_agent_rows(state);
    if visible.is_empty() {
        return;
    }
    let (avail_w, gap) = ((w_dp as f32 - pad_dp * 2.0).max(60.0), 5.0_f32);
    let min_chip_w = if w_dp < 348.0 { 76.0 } else { 92.0 };
    let max_fit = ((avail_w + gap) / (min_chip_w + gap))
        .floor()
        .clamp(1.0, 5.0) as usize;
    let has_ov = state.agent_overflow > 0 || visible.len() > max_fit;
    let chip_count = if has_ov {
        max_fit.saturating_sub(1).max(1).min(visible.len())
    } else {
        visible.len().min(max_fit)
    };
    let overflow = (visible.len() + state.agent_overflow).saturating_sub(chip_count);
    let meta_dp = TypeTier::Meta.font_dp();
    let plus_w = if overflow > 0 {
        (estimate_text_width_dp(&format_plus_count(overflow, ""), meta_dp) + 12.0).clamp(28.0, 40.0)
    } else {
        0.0
    };
    let chip_row_w = (avail_w - if overflow > 0 { plus_w + gap } else { 0.0 }).max(48.0);
    let chip_w =
        (chip_row_w - gap * chip_count.saturating_sub(1) as f32) / chip_count.max(1) as f32;
    let chip_h = 20.0;
    let (ht, pt) = (
        cx.pose.hover_t(CardControlId::AgentFooter),
        cx.pose.press_t(CardControlId::AgentFooter),
    );
    let inset = cx.pose.press_inset_px(CardControlId::AgentFooter, cx.s);
    let (c0, c1) = if cx.is_dark {
        (
            Color::from_rgba8(0x20, 0x22, 0x2A, 255),
            Color::from_rgba8(0x1C, 0x1E, 0x25, 255),
        )
    } else {
        (
            Color::from_rgba8(0xEC, 0xEE, 0xF3, 255),
            Color::from_rgba8(0xE6, 0xE9, 0xF0, 255),
        )
    };
    let (top_fill, bot_fill) = (
        tint_for(c0, ht, pt, cx.is_dark),
        tint_for(c1, ht, pt, cx.is_dark),
    );
    let draw_chip = |pm: &mut PixmapMut<'_>, x_dp: f32, w_c: f32| {
        let [x, y, w, h] = inset_rect_px([x_dp, fy, w_c, chip_h], inset, cx.s);
        fill_v_grad_rrect(pm, [x, y, w, h, h * 0.5], top_fill, bot_fill);
    };
    let (muted_rgb, icons) = (
        hex_rgb(cx.pal.muted),
        crate::render::brand_icons::BrandIconPool::global(),
    );
    let (reduced, snap) = (card_frame_reduce_motion(), card_frame_snapshot_mode());
    let surf_px = [v.width(), v.height()];
    let c_to_rgb = |c: Color| {
        [
            (c.red() * 255.0).round() as u8,
            (c.green() * 255.0).round() as u8,
            (c.blue() * 255.0).round() as u8,
        ]
    };
    for (i, &(ag, eff_phase)) in visible.iter().take(chip_count).enumerate() {
        let cx_dp = pad_dp + i as f32 * (chip_w + gap);
        draw_chip(v, cx_dp, chip_w);
        let [px_x, px_y, px_w, px_h] = inset_rect_px([cx_dp, fy, chip_w, chip_h], inset, cx.s);
        let icon_cx = (cx_dp + 9.0) * cx.s;
        let icon_cy = (fy + chip_h * 0.5) * cx.s;
        // DesktopCard compact chip upgraded 6.0dp -> 8.0dp using `R-A` / `W-C` / `ErrorCross`.
        draw_agent_phase_icon(
            v, eff_phase, icon_cx, icon_cy, 8.0, cx.s, true, reduced, snap, top_fill, cx.pal,
        );
        if !reduced && !snap && eff_phase.is_pulsing() {
            if let Some(k) = phase_anim_kind_for(eff_phase, true) {
                let bg = SlotBgSpec::VerticalGrad {
                    top_rgb: c_to_rgb(top_fill),
                    bot_rgb: c_to_rgb(bot_fill),
                    y0_px: px_y.round().clamp(i16::MIN as f32, i16::MAX as f32) as i16,
                    y1_px: (px_y + px_h)
                        .round()
                        .clamp(i16::MIN as f32, i16::MAX as f32) as i16,
                    clip_x0: px_x.round().clamp(0.0, f32::from(u16::MAX)) as u16,
                    clip_w: px_w.round().clamp(1.0, f32::from(u16::MAX)) as u16,
                    clip_rad_q4: (px_h * 0.5 * 16.0).round().clamp(0.0, f32::from(u16::MAX)) as u16,
                };
                let clamp = [
                    px_x.ceil() as i32,
                    px_y.ceil() as i32,
                    ((cx_dp + 16.5) * cx.s).floor() as i32,
                    (px_y + px_h).floor() as i32,
                ];
                record_card_phase_slot(build_phase_slot_mode(
                    k,
                    icon_cx,
                    icon_cy,
                    8.0,
                    cx.s,
                    phase_color_mode_for_palette(cx.pal),
                    bg,
                    clamp,
                    surf_px,
                ));
            }
        }
        draw_resolved_icon_dp(
            v,
            icons,
            IconRef::resolve(&ag.brand_id),
            cx_dp + 16.5,
            fy + (chip_h - 12.0) * 0.5,
            12.0,
            cx.s,
            cx.is_dark,
        );
        let tail = if ag.is_bot {
            18.0
        } else if ag.is_orca {
            14.0
        } else {
            0.0
        };
        let mut inner_w = (chip_w - 36.5 - tail).max(12.0);
        let mut title_x = cx_dp + 32.5;
        if let Some(host) =
            crate::render::remote_pill::normalized_remote_host(ag.remote_host.as_deref())
        {
            if let Some(hits_vec) = tooltip_hits.as_deref_mut() {
                hits_vec.push((
                    [cx_dp, fy, chip_w, chip_h],
                    crate::render::remote_pill::remote_host_tooltip_line(host),
                ));
            }
            if inner_w >= 68.0 {
                let is_hc = crate::render::palette_presets::active_frame_palette()
                    == crate::state_dashboard::PaletteId::Hc;
                let colors = crate::render::remote_pill::RemotePillColors::for_island_row_or_card(
                    cx.is_dark, is_hc,
                );
                let py = fy + (chip_h - crate::render::remote_pill::REMOTE_PILL_SURFACE_H_DP) * 0.5;
                crate::render::remote_pill::draw_remote_pill_shape(
                    v,
                    title_x,
                    py,
                    crate::render::remote_pill::REMOTE_PILL_SURFACE_W_DP,
                    crate::render::remote_pill::REMOTE_PILL_SURFACE_H_DP,
                    colors,
                    cx.s,
                );
                put_c(
                    items,
                    mask,
                    crate::render::remote_pill::REMOTE_PILL_LABEL.to_string(),
                    [
                        title_x,
                        py + 1.0,
                        crate::render::remote_pill::REMOTE_PILL_SURFACE_W_DP,
                    ],
                    TextRole::BodyBold,
                    10.0,
                    hex_rgb(colors.fg_hex),
                );
                let adv = crate::render::remote_pill::REMOTE_PILL_SURFACE_W_DP + 3.0;
                title_x += adv;
                inner_w = (inner_w - adv).max(12.0);
            }
        }
        let has_png = crate::surfaces::island_title::island_has_brand_png(&ag.brand_id, icons);
        let chip_title = crate::surfaces::island_title::island_display_title(
            ag,
            crate::surfaces::island_title::IslandTitleSurface::Expanded,
            has_png,
        );
        items.push((
            fit_dp(&chip_title, inner_w, meta_dp),
            title_x,
            fy + 3.0,
            inner_w,
            TextRole::Body,
            meta_dp,
            muted_rgb,
        ));
        if ag.is_bot {
            let (bg, fg) = if cx.is_dark {
                (
                    Color::from_rgba8(0x15, 0x34, 0x38, 255),
                    Color::from_rgba8(0x67, 0xE8, 0xF9, 255),
                )
            } else {
                (
                    Color::from_rgba8(0xE0, 0xF2, 0xF1, 255),
                    Color::from_rgba8(0x0D, 0x5C, 0x56, 255),
                )
            };
            let (bx, by) = (cx_dp + chip_w - 18.0, fy + 3.0);
            fill_rounded_rect(
                v,
                bx * cx.s,
                by * cx.s,
                14.0 * cx.s,
                14.0 * cx.s,
                7.0 * cx.s,
                bg,
            );
            draw_bot_glyph(v, (bx + 7.0) * cx.s, (by + 7.0) * cx.s, 10.0 * cx.s, fg);
        } else if ag.is_orca {
            draw_resolved_icon_dp(
                v,
                icons,
                IconRef::Brand("orca"),
                cx_dp + chip_w - 14.0,
                fy + (chip_h - 10.0) * 0.5,
                10.0,
                cx.s,
                cx.is_dark,
            );
        }
    }
    if overflow > 0 {
        let ox = pad_dp + chip_count as f32 * (chip_w + gap);
        draw_chip(v, ox, plus_w);
        put_c(
            items,
            mask,
            format_plus_count(overflow, ""),
            [ox + 2.0, fy + 3.0, (plus_w - 4.0).max(16.0)],
            TextRole::Body,
            meta_dp,
            hex_rgb(cx.pal.accent_link),
        );
    }
}
