#![forbid(unsafe_code)]

//! Footer Agent chips, shared card layout/mode helpers, and `L0`/`L1` Sequoia gradients.

use tiny_skia::{Color, PixmapMut};
use tpm_core::presentation::layout::{card_min_size_dp, CardLayoutMode, CardLayoutSpec};
use tpm_core::presentation::{HeadroomLevel, SemanticPalette};

use super::card::card_anim::{CardAnimPose, CardControlId, HoverTracker, PressTracker};
use super::{hex_rgb, hex_rgba, TextRow};
use crate::main_window::controls::{estimate_text_width_dp, fit_dp};
use crate::render::canvas::{rgb_color, stroke_rounded_rect};
use crate::render::gradients::{
    draw_soft_card, fill_diag_grad_rrect, fill_h_grad_rrect, fill_v_grad_rrect,
};
use crate::render::icons::{draw_bot_glyph, draw_phase_icon};
use crate::render::layout_kit::{
    draw_bordered_rounded_rect, draw_resolved_icon_dp, format_plus_count, phase_visual, IconRef,
    TypeTier,
};
use crate::state::{
    AgentPhase, AgentRowView, CardMeteredMode, CardPlanMode, CardStyle, CardTabMode, ViewState,
    WindowQuotaView,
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
const L0_BOT_DARK: (u8, u8, u8) = (0x16, 0x16, 0x18);
const L0_BOT_LIGHT: (u8, u8, u8) = (0xEC, 0xEE, 0xF2);

#[inline]
pub(super) fn clamped_radius_dp(r_dp: f32, w_dp: f32, h_dp: f32) -> f32 {
    r_dp.min(w_dp * 0.5).min(h_dp * 0.5).max(0.0)
}

#[inline]
pub(super) fn ink_a(is_dark: bool, alpha: u8) -> Color {
    if is_dark {
        Color::from_rgba8(255, 255, 255, alpha)
    } else {
        Color::from_rgba8(15, 23, 42, alpha)
    }
}

#[inline]
pub(super) fn blend_color(a: Color, b: Color, t: f32) -> Color {
    let k = t.clamp(0.0, 1.0);
    let ch = |ca: f32, cb: f32| ((ca + (cb - ca) * k) * 255.0).round().clamp(0.0, 255.0) as u8;
    Color::from_rgba8(
        ch(a.red(), b.red()),
        ch(a.green(), b.green()),
        ch(a.blue(), b.blue()),
        ch(a.alpha(), b.alpha()),
    )
}

pub(super) fn tint_for(base: Color, ht: f32, pt: f32, is_dark: bool) -> Color {
    let (hc, ha, pc, pa) = if is_dark {
        (
            Color::from_rgba8(255, 255, 255, 255),
            0.06,
            Color::from_rgba8(0, 0, 0, 255),
            0.14,
        )
    } else {
        let ink = Color::from_rgba8(15, 23, 42, 255);
        (ink, 0.025, ink, 0.065)
    };
    blend_color(blend_color(base, hc, ht * ha), pc, pt * pa)
}

#[inline]
pub(super) fn inset_rect_px(r: [f32; 4], inset: f32, s: f32) -> [f32; 4] {
    let ci = inset
        .min((r[2] * s - 4.0).max(0.0) * 0.5)
        .min((r[3] * s - 4.0).max(0.0) * 0.5);
    [
        r[0] * s + ci,
        r[1] * s + ci,
        r[2] * s - ci * 2.0,
        r[3] * s - ci * 2.0,
    ]
}

/// L0 vertical 2-stop gradient strictly across `y >= 32dp` (`y < 32dp` locked to `pal.surface`).
#[inline(never)]
pub(super) fn draw_l0_canvas_gradient(v: &mut PixmapMut<'_>, w_px: u32, h_px: u32, cx: CardCx<'_>) {
    let lock_y = (32.0 * cx.s).round().clamp(1.0, h_px as f32);
    let rem_h = h_px as f32 - lock_y;
    if rem_h > 0.0 && w_px > 0 {
        let bot = if cx.is_dark {
            L0_BOT_DARK
        } else {
            L0_BOT_LIGHT
        };
        crate::surfaces::fill_v_grad_rows(
            v,
            w_px,
            lock_y as u32,
            h_px,
            hex_rgb(cx.pal.surface),
            bot,
        );
    }
}

/// Mirrored double 2-stop horizontal fading line (`0 -> peak -> 0`).
#[inline(never)]
pub(super) fn draw_h_fading_line(
    v: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    rgb: (u8, u8, u8),
    peak: u8,
) {
    if w <= 2.0 {
        return;
    }
    let half = w * 0.5;
    let (clear, mid) = (rgb_color(rgb, 0), rgb_color(rgb, peak));
    fill_h_grad_rrect(v, [x, y, half, 1.0, 0.0], clear, mid);
    fill_h_grad_rrect(v, [x + half, y, w - half, 1.0, 0.0], mid, clear);
}

#[inline(never)]
pub(super) fn stroke_top_specular_rim(
    v: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    r: f32,
    is_dark: bool,
) {
    let span = w - r * 2.0;
    if span > 2.0 {
        draw_h_fading_line(
            v,
            x + r,
            y + 1.0,
            span,
            (255, 255, 255),
            if is_dark { 26 } else { 230 },
        );
    }
}

#[inline]
pub(super) fn push_centered(items: &mut Vec<TextRow>, mask: &mut u64, row: TextRow) {
    let idx = items.len();
    if idx < 64 {
        *mask |= 1u64 << idx;
    }
    items.push(row);
}

#[inline]
pub(super) fn put_c(
    items: &mut Vec<TextRow>,
    mask: &mut u64,
    txt: String,
    xyw: [f32; 3],
    role: TextRole,
    dp: f32,
    rgb: (u8, u8, u8),
) {
    push_centered(items, mask, (txt, xyw[0], xyw[1], xyw[2], role, dp, rgb));
}

/// Strict real quota risk check (`QA-R7-1`: only `warning`/`error` tone or `warn`/`crit` risk).
#[inline]
pub(crate) fn window_has_real_risk(w: &WindowQuotaView) -> bool {
    w.tone == "warning"
        || w.tone == "error"
        || w.risk.eq_ignore_ascii_case("warn")
        || w.risk.eq_ignore_ascii_case("crit")
}

/// Dormant Orca Bots are completely hidden (`D-27`).
#[inline]
pub(crate) const fn is_visible_card_agent(a: &AgentRowView) -> bool {
    !(a.is_bot && matches!(a.phase, AgentPhase::Idle))
}

#[inline]
pub(crate) fn card_has_agents(state: &ViewState) -> bool {
    state.agent_enabled
        && state.agent_show_on_card
        && state.agents.iter().any(is_visible_card_agent)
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

pub(super) fn draw_bordered_box(
    v: &mut PixmapMut<'_>,
    r_dp: [f32; 4],
    rad: f32,
    fill: Color,
    bd: Color,
    s: f32,
) {
    let rad = clamped_radius_dp(rad, r_dp[2], r_dp[3]);
    draw_bordered_rounded_rect(
        v,
        r_dp[0] * s,
        r_dp[1] * s,
        r_dp[2] * s,
        r_dp[3] * s,
        rad * s,
        1.0,
        fill,
        bd,
    );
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
    let boost = (ht.clamp(0.0, 1.0) * 14.0).round() as u8;
    let border = if cx.is_dark {
        [
            ink_a(true, 28u8.saturating_add(boost)),
            ink_a(true, 10u8.saturating_add(boost / 2)),
        ]
    } else {
        [
            ink_a(false, 15u8.saturating_add(boost / 2)),
            ink_a(false, 33u8.saturating_add(boost / 2)),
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
    let (tone_hex, wash_rgb, wash_a) = match (lvl, cx.is_dark) {
        (HeadroomLevel::Critical, true) => (cx.pal.status_error_dot, (248, 113, 113), 31u8),
        (HeadroomLevel::Critical, false) => (cx.pal.status_error_dot, (239, 68, 68), 33u8),
        (HeadroomLevel::Tight, true) => (cx.pal.status_warning_dot, (245, 158, 11), 28u8),
        (HeadroomLevel::Tight, false) => (cx.pal.status_warning_dot, (245, 158, 11), 33u8),
        (_, true) => (cx.pal.status_info_dot, (64, 156, 255), 28u8),
        (_, false) => (cx.pal.status_info_dot, (0, 122, 255), 26u8),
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
        [
            rgb_color(tone, 107u8.saturating_add((ht * 24.0) as u8)),
            ink_a(true, 13),
        ]
    } else {
        [
            rgb_color(tone, 87u8.saturating_add((ht * 20.0) as u8)),
            ink_a(false, 28),
        ]
    };
    draw_soft_card(v, [x, y, w, h, r], fill, border, cx.is_dark);
    if w > 2.0 && h > 2.0 {
        let top_a = wash_a.saturating_add((ht * 8.0).round() as u8);
        fill_diag_grad_rrect(
            v,
            [x + 1.0, y + 1.0, w - 2.0, h - 2.0, (r - 1.0).max(0.0)],
            rgb_color(wash_rgb, top_a),
            rgb_color(wash_rgb, 0),
        );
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
) {
    let fy = (h_dp as f32 - 24.0).max(34.0);
    if fy >= 38.0 {
        draw_h_fading_line(
            v,
            pad_dp * cx.s,
            (fy - 4.0) * cx.s,
            (w_dp as f32 - pad_dp * 2.0) * cx.s,
            if cx.is_dark {
                (255, 255, 255)
            } else {
                (15, 23, 42)
            },
            18,
        );
    }
    let visible: Vec<&AgentRowView> = state
        .agents
        .iter()
        .filter(|a| is_visible_card_agent(a))
        .collect();
    if visible.is_empty() {
        return;
    }
    let (avail_w, gap) = ((w_dp as f32 - pad_dp * 2.0).max(60.0), 5.0_f32);
    let min_chip_w = if w_dp < 348.0 { 72.0 } else { 88.0 };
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
    let (c0, c1, bd) = if cx.is_dark {
        (
            Color::from_rgba8(0x1F, 0x20, 0x24, 255),
            Color::from_rgba8(0x1B, 0x1C, 0x20, 255),
            ink_a(true, 17u8.saturating_add((ht * 16.0) as u8)),
        )
    } else {
        (
            Color::from_rgba8(0xF7, 0xF7, 0xFA, 255),
            Color::from_rgba8(0xEF, 0xEF, 0xF4, 255),
            ink_a(false, 18u8.saturating_add((ht * 14.0) as u8)),
        )
    };
    let (top_fill, bot_fill) = (
        tint_for(c0, ht, pt, cx.is_dark),
        tint_for(c1, ht, pt, cx.is_dark),
    );
    let draw_chip = |pm: &mut PixmapMut<'_>, x_dp: f32, w_c: f32| {
        let [x, y, w, h] = inset_rect_px([x_dp, fy, w_c, chip_h], inset, cx.s);
        fill_v_grad_rrect(pm, [x, y, w, h, h * 0.5], top_fill, bot_fill);
        stroke_rounded_rect(pm, x, y, w, h, h * 0.5, 1.0, bd);
    };
    let (muted_rgb, icons) = (
        hex_rgb(cx.pal.muted),
        crate::render::brand_icons::BrandIconPool::global(),
    );
    for (i, ag) in visible.iter().take(chip_count).enumerate() {
        let cx_dp = pad_dp + i as f32 * (chip_w + gap);
        draw_chip(v, cx_dp, chip_w);
        let pv = phase_visual(ag.phase, cx.pal);
        draw_phase_icon(
            v,
            (cx_dp + 8.0) * cx.s,
            (fy + chip_h * 0.5) * cx.s,
            7.0 * cx.s,
            pv.icon,
            hex_rgba(pv.color_hex, 255),
            top_fill,
        );
        draw_resolved_icon_dp(
            v,
            icons,
            IconRef::resolve(&ag.brand_id),
            cx_dp + 14.0,
            fy + (chip_h - 12.0) * 0.5,
            12.0,
            cx.s,
            cx.is_dark,
        );
        let tail = if ag.is_bot {
            17.0
        } else if ag.is_orca {
            13.0
        } else {
            0.0
        };
        let inner_w = (chip_w - 32.0 - tail).max(12.0);
        items.push((
            fit_dp(&ag.title, inner_w, meta_dp),
            cx_dp + 28.0,
            fy + 3.0,
            inner_w,
            TextRole::Body,
            meta_dp,
            muted_rgb,
        ));
        if ag.is_bot {
            let (bg, bdc, fg) = if cx.is_dark {
                (
                    Color::from_rgba8(0x15, 0x34, 0x38, 255),
                    Color::from_rgba8(45, 212, 191, 140),
                    Color::from_rgba8(0x67, 0xE8, 0xF9, 255),
                )
            } else {
                (
                    Color::from_rgba8(0xE0, 0xF2, 0xF1, 255),
                    Color::from_rgba8(0x0F, 0x76, 0x6E, 255),
                    Color::from_rgba8(0x0D, 0x5C, 0x56, 255),
                )
            };
            let (bx, by) = (cx_dp + chip_w - 17.0, fy + 3.0);
            draw_bordered_box(v, [bx, by, 14.0, 14.0], 7.0, bg, bdc, cx.s);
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

/// 2-slot FIFO distinguishing programmatic spring `WM_SIZE` echoes from external resizes.
#[derive(Debug, Clone, Copy, Default)]
pub(crate) struct ProgSizeEcho {
    slots: [(i32, i32); 2],
    len: u8,
}

impl ProgSizeEcho {
    pub(crate) const fn new() -> Self {
        Self {
            slots: [(0, 0); 2],
            len: 0,
        }
    }
    pub(crate) fn clear(&mut self) {
        self.len = 0;
    }
    pub(crate) fn push(&mut self, w_px: i32, h_px: i32) {
        if self.len < 2 {
            self.slots[self.len as usize] = (w_px, h_px);
            self.len += 1;
        } else {
            self.slots = [self.slots[1], (w_px, h_px)];
        }
    }
    pub(crate) fn take(&mut self, w_px: i32, h_px: i32) -> bool {
        let n = self.len as usize;
        if let Some(i) = (0..n).find(|&k| self.slots[k] == (w_px, h_px)) {
            if i == 0 && n == 2 {
                self.slots[0] = self.slots[1];
            }
            self.len -= 1;
            return true;
        }
        false
    }
}
