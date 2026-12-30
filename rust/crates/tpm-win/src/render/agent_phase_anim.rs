#![forbid(unsafe_code)]

//! Wave R12A (`D-62` Option B) monotonic-phase vector agent status icons and 4-mode HC color table.
//! Slot metadata and `48x48` micro-buffer dirty-rect engine live in `agent_phase_slots.rs`.
//! Pure `tiny-skia` vector paths -- zero `RadialGradient`, zero `unsafe`.

#[path = "agent_phase_colors.rs"]
mod colors;
#[path = "agent_phase_slots.rs"]
mod slots;
pub use self::colors::*;
pub use self::slots::*;

use std::f32::consts::PI;
use std::sync::OnceLock;
use std::time::Instant;

use tiny_skia::{Color, FillRule, LineCap, Paint, Path, PathBuilder, PixmapMut, Stroke, Transform};
use tpm_core::presentation::SemanticPalette;

use crate::render::canvas::{arc_path, fill_circle};
use crate::render::icons::{draw_checkmark, stroke_line};
use crate::state::AgentPhase;

pub const PHASE_ANIM_TICK_MS: u32 = 30;
pub const PERIOD_RA_MS: u64 = 1200;
pub const PERIOD_WA_MS: u64 = 1800;
pub const PERIOD_WC_MS: u64 = 1500;
pub const SNAP_U_RA: f32 = 0.25;
pub const SNAP_U_WA: f32 = 0.22;
pub const SNAP_U_WC: f32 = 0.45;
pub const MICRO_BUF_SIDE: u32 = 48;
pub const MICRO_BUF_BYTES: usize = (MICRO_BUF_SIDE as usize) * (MICRO_BUF_SIDE as usize) * 4;
pub const MAX_MAIN_PHASE_SLOTS: usize = 16;
pub const MAX_ISLAND_PHASE_SLOTS: usize = 8;
pub const MAX_CARD_PHASE_SLOTS: usize = 5;

#[inline]
fn rgb(c: [u8; 3]) -> Color {
    Color::from_rgba8(c[0], c[1], c[2], 255)
}

#[inline]
fn with_alpha(c: [u8; 3], alpha: f32) -> Color {
    let a = (alpha.clamp(0.0, 1.0) * 255.0).round() as u8;
    Color::from_rgba8(c[0], c[1], c[2], a)
}

static PHASE_EPOCH: OnceLock<Instant> = OnceLock::new();

pub fn now_phase_ms() -> u64 {
    PHASE_EPOCH
        .get_or_init(Instant::now)
        .elapsed()
        .as_millis()
        .min(u64::MAX as u128) as u64
}

#[inline]
pub fn monotonic_phase(t_ms: u64, period_ms: u64) -> f32 {
    let p = period_ms.max(1);
    (t_ms % p) as f32 / p as f32
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum PhaseAnimKind {
    RunningRa = 0,
    WaitingWa = 1,
    WaitingWc = 2,
    ErrorCross = 3,
}

impl PhaseAnimKind {
    pub const fn period_ms(self) -> u64 {
        match self {
            Self::RunningRa => PERIOD_RA_MS,
            Self::WaitingWa => PERIOD_WA_MS,
            Self::WaitingWc => PERIOD_WC_MS,
            Self::ErrorCross => PERIOD_RA_MS,
        }
    }

    pub const fn snap_u(self) -> f32 {
        match self {
            Self::RunningRa => SNAP_U_RA,
            Self::WaitingWa => SNAP_U_WA,
            Self::WaitingWc => SNAP_U_WC,
            Self::ErrorCross => 0.0,
        }
    }
}

#[allow(clippy::too_many_arguments)]
fn stroke_arc_round(
    pm: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    r: f32,
    start_deg: f32,
    sweep_deg: f32,
    width: f32,
    color: Color,
) {
    let Some(path) = arc_path(cx, cy, r, start_deg, sweep_deg) else {
        return;
    };
    let mut paint = Paint {
        anti_alias: true,
        ..Paint::default()
    };
    paint.set_color(color);
    let stroke = Stroke {
        width,
        line_cap: LineCap::Round,
        ..Stroke::default()
    };
    pm.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
}

fn lerp_pt(a: (f32, f32), b: (f32, f32), dist: f32) -> (f32, f32) {
    let dx = b.0 - a.0;
    let dy = b.1 - a.1;
    let len = (dx * dx + dy * dy).sqrt().max(1e-4);
    let t = (dist / len).clamp(0.0, 0.45);
    (a.0 + dx * t, a.1 + dy * t)
}

fn rounded_triangle_path(cx: f32, cy_opt: f32, k: f32, cut: f32) -> Option<Path> {
    let v = [
        (cx, cy_opt - 0.44 * k),
        (cx + 0.44 * k, cy_opt + 0.34 * k),
        (cx - 0.44 * k, cy_opt + 0.34 * k),
    ];
    let mut pb = PathBuilder::new();
    for i in 0..3 {
        let prev = v[(i + 2) % 3];
        let curr = v[i];
        let next = v[(i + 1) % 3];
        let p_in = lerp_pt(curr, prev, cut);
        let p_out = lerp_pt(curr, next, cut);
        if i == 0 {
            pb.move_to(p_in.0, p_in.1);
        } else {
            pb.line_to(p_in.0, p_in.1);
        }
        pb.quad_to(curr.0, curr.1, p_out.0, p_out.1);
    }
    pb.close();
    pb.finish()
}

fn draw_triangle_exclamation(pm: &mut PixmapMut<'_>, cx: f32, cy_opt: f32, k: f32, fg: Color) {
    let lw = (0.115 * k).max(1.0);
    stroke_line(
        pm,
        &[(cx, cy_opt - 0.17 * k), (cx, cy_opt + 0.06 * k)],
        lw,
        fg,
    );
    fill_circle(pm, cx, cy_opt + 0.21 * k, (0.068 * k).max(0.75), fg);
}

/// Option B `Running (R-B)` (`T=1200ms`): 6-spoke rounded chrysanthemum (`u=0.25` static frame).
#[allow(clippy::too_many_arguments)]
pub fn draw_ra_mode(
    pm: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    size_dp: f32,
    scale: f32,
    u: f32,
    mode: PhaseColorMode,
    reduced: bool,
) {
    let s = size_dp * scale;
    let color = phase_icon_rgb(AgentPhase::Running, mode);
    let r_in = 0.18 * s;
    let lw = (1.20 * scale).max(0.135 * s);
    let r_out = (0.47 * s - 0.5 * lw).max(r_in + 0.5);
    let use_u = if reduced {
        SNAP_U_RA
    } else {
        u.rem_euclid(1.0)
    };
    for k in 0..6u8 {
        let angle = (f32::from(k) * 60.0 - 90.0).to_radians();
        let (sin_a, cos_a) = angle.sin_cos();
        let t = (f32::from(k) / 6.0 - use_u).rem_euclid(1.0);
        let alpha_floor = match mode {
            PhaseColorMode::HcLight | PhaseColorMode::HcDark => 0.78,
            PhaseColorMode::StdLight | PhaseColorMode::StdDark => 0.30,
        };
        let alpha = alpha_floor + (1.0 - alpha_floor) * t * t;
        stroke_line(
            pm,
            &[
                (cx + cos_a * r_in, cy + sin_a * r_in),
                (cx + cos_a * r_out, cy + sin_a * r_out),
            ],
            lw,
            with_alpha(color, alpha),
        );
    }
}

#[allow(clippy::too_many_arguments)]
#[cfg_attr(not(test), allow(dead_code))]
pub fn draw_ra(
    pm: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    size_dp: f32,
    scale: f32,
    u: f32,
    is_dark: bool,
    reduced: bool,
) {
    draw_ra_mode(
        pm,
        cx,
        cy,
        size_dp,
        scale,
        u,
        resolve_phase_color_mode(is_dark, false),
        reduced,
    );
}

/// Option B `Waiting (W-B)` / `Idle`: static horizontal three dots (`0.00%` CPU).
pub fn draw_waiting_dots(
    pm: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    size_dp: f32,
    scale: f32,
    phase: AgentPhase,
    mode: PhaseColorMode,
) {
    let s = size_dp * scale;
    let dx = 0.33 * s;
    let hi = 0.125 * s;
    let lo = (0.95 * scale).min(hi);
    let r_dot = (0.115 * s).clamp(lo, hi);
    let color = rgb(phase_icon_rgb(phase, mode));
    fill_circle(pm, cx - dx, cy, r_dot, color);
    fill_circle(pm, cx, cy, r_dot, color);
    fill_circle(pm, cx + dx, cy, r_dot, color);
}

/// Option B `WaitingApproval (W-A_B)` (`T=1800ms`): rounded triangle `!` + one-way sonar (`u<0.65`).
#[allow(clippy::too_many_arguments)]
pub fn draw_wa_mode(
    pm: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    size_dp: f32,
    scale: f32,
    u: f32,
    mode: PhaseColorMode,
    reduced: bool,
) {
    let s = size_dp * scale;
    let cy_opt = cy + 0.04 * s;
    let color = phase_icon_rgb(AgentPhase::WaitingApproval, mode);
    let fg = rgb(phase_cutout_rgb(mode));
    let lw_sonar = (1.15 * scale).max(0.10 * s);
    let stroke = Stroke {
        width: lw_sonar,
        ..Stroke::default()
    };
    let mut paint = Paint {
        anti_alias: true,
        ..Paint::default()
    };
    if reduced {
        let k_s = 1.24 * s;
        if let Some(p) = rounded_triangle_path(cx, cy_opt, k_s, 0.11 * k_s) {
            paint.set_color(with_alpha(color, 0.34));
            pm.stroke_path(&p, &paint, &stroke, Transform::identity(), None);
        }
    } else {
        let u1 = u.rem_euclid(1.0);
        if u1 < 0.65 {
            let q = u1 / 0.65;
            let e = 1.0 - (1.0 - q).powi(3);
            let k_s = s * (1.0 + 0.36 * e);
            let a1 = 0.62 * (1.0 - q).powi(2);
            if let Some(p) = rounded_triangle_path(cx, cy_opt, k_s, 0.11 * k_s) {
                paint.set_color(with_alpha(color, a1));
                pm.stroke_path(&p, &paint, &stroke, Transform::identity(), None);
            }
        }
    }
    if let Some(tri) = rounded_triangle_path(cx, cy_opt, s, 0.11 * s) {
        paint.set_color(rgb(color));
        pm.fill_path(&tri, &paint, FillRule::Winding, Transform::identity(), None);
    }
    draw_triangle_exclamation(pm, cx, cy_opt, s, fg);
}

#[allow(clippy::too_many_arguments)]
#[cfg_attr(not(test), allow(dead_code))]
pub fn draw_wa(
    pm: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    size_dp: f32,
    scale: f32,
    u: f32,
    is_dark: bool,
    reduced: bool,
) {
    draw_wa_mode(
        pm,
        cx,
        cy,
        size_dp,
        scale,
        u,
        resolve_phase_color_mode(is_dark, false),
        reduced,
    );
}

/// Option B `WaitingApproval (W-C_B)` (`T=1500ms`): compact triangle `!` + top twin arcs.
#[allow(clippy::too_many_arguments)]
pub fn draw_wc_mode(
    pm: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    size_dp: f32,
    scale: f32,
    u: f32,
    mode: PhaseColorMode,
    reduced: bool,
) {
    let s = size_dp * scale;
    let color = phase_icon_rgb(AgentPhase::WaitingApproval, mode);
    let fg = rgb(phase_cutout_rgb(mode));
    if s <= 10.5 {
        let cy_opt = cy + 0.05 * s;
        let k = 0.96 * s;
        if let Some(tri) = rounded_triangle_path(cx, cy_opt, k, 0.11 * k) {
            let mut paint = Paint {
                anti_alias: true,
                ..Paint::default()
            };
            paint.set_color(rgb(color));
            pm.fill_path(&tri, &paint, FillRule::Winding, Transform::identity(), None);
        }
        draw_triangle_exclamation(pm, cx, cy_opt, k, fg);
        return;
    }
    let cy_opt = cy + 0.08 * s;
    let k = 0.80 * s;
    let use_u = if reduced {
        SNAP_U_WC
    } else {
        u.rem_euclid(1.0)
    };
    let b = (PI * use_u).sin().powi(2);
    let alpha = if reduced { 0.50 } else { 0.25 + 0.62 * b };
    let lw = (0.95 * scale).max(0.095 * s);
    let r_arc = 0.47 * s;
    let arc_col = with_alpha(color, alpha);
    stroke_arc_round(pm, cx, cy, r_arc, -146.0, 32.0, lw, arc_col);
    stroke_arc_round(pm, cx, cy, r_arc, -66.0, 32.0, lw, arc_col);
    if let Some(tri) = rounded_triangle_path(cx, cy_opt, k, 0.11 * k) {
        let mut paint = Paint {
            anti_alias: true,
            ..Paint::default()
        };
        paint.set_color(rgb(color));
        pm.fill_path(&tri, &paint, FillRule::Winding, Transform::identity(), None);
    }
    draw_triangle_exclamation(pm, cx, cy_opt, k, fg);
}

#[allow(clippy::too_many_arguments)]
#[cfg_attr(not(test), allow(dead_code))]
pub fn draw_wc(
    pm: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    size_dp: f32,
    scale: f32,
    u: f32,
    is_dark: bool,
    reduced: bool,
) {
    draw_wc_mode(
        pm,
        cx,
        cy,
        size_dp,
        scale,
        u,
        resolve_phase_color_mode(is_dark, false),
        reduced,
    );
}

/// Option B `Completed`: solid circle with cutout checkmark (`0.00%` CPU).
pub fn draw_completed_check(
    pm: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    size_dp: f32,
    scale: f32,
    mode: PhaseColorMode,
) {
    let s = size_dp * scale;
    fill_circle(
        pm,
        cx,
        cy,
        0.43 * s,
        rgb(phase_icon_rgb(AgentPhase::Completed, mode)),
    );
    draw_checkmark(pm, cx, cy, 0.56 * s, rgb(phase_cutout_rgb(mode)));
}

/// Option B `Error`: borderless bold diagonal cross (`arm=0.33*s`, `lw=max(1.65*scale, 0.20*s)`).
pub fn draw_error_cross_mode(
    pm: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    size_dp: f32,
    scale: f32,
    mode: PhaseColorMode,
) {
    let s = size_dp * scale;
    let arm = 0.33 * s;
    let lw = (1.65 * scale).max(0.20 * s);
    let color = rgb(phase_icon_rgb(AgentPhase::Error, mode));
    stroke_line(pm, &[(cx - arm, cy - arm), (cx + arm, cy + arm)], lw, color);
    stroke_line(pm, &[(cx + arm, cy - arm), (cx - arm, cy + arm)], lw, color);
}

#[cfg_attr(not(test), allow(dead_code))]
pub fn draw_error_cross(
    pm: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    size_dp: f32,
    scale: f32,
    is_dark: bool,
) {
    draw_error_cross_mode(
        pm,
        cx,
        cy,
        size_dp,
        scale,
        resolve_phase_color_mode(is_dark, false),
    );
}

#[allow(clippy::too_many_arguments)]
pub fn draw_phase_anim_kind_mode(
    pm: &mut PixmapMut<'_>,
    kind: PhaseAnimKind,
    cx: f32,
    cy: f32,
    size_dp: f32,
    scale: f32,
    t_ms: u64,
    mode: PhaseColorMode,
    reduced: bool,
    snapshot: bool,
) {
    let u = if snapshot {
        kind.snap_u()
    } else {
        monotonic_phase(t_ms, kind.period_ms())
    };
    let use_reduced = reduced && !snapshot;
    match kind {
        PhaseAnimKind::RunningRa => draw_ra_mode(pm, cx, cy, size_dp, scale, u, mode, use_reduced),
        PhaseAnimKind::WaitingWa => draw_wa_mode(pm, cx, cy, size_dp, scale, u, mode, use_reduced),
        PhaseAnimKind::WaitingWc => draw_wc_mode(pm, cx, cy, size_dp, scale, u, mode, use_reduced),
        PhaseAnimKind::ErrorCross => draw_error_cross_mode(pm, cx, cy, size_dp, scale, mode),
    }
}

#[allow(clippy::too_many_arguments)]
#[allow(dead_code)]
pub fn draw_phase_anim_kind(
    pm: &mut PixmapMut<'_>,
    kind: PhaseAnimKind,
    cx: f32,
    cy: f32,
    size_dp: f32,
    scale: f32,
    t_ms: u64,
    is_dark: bool,
    reduced: bool,
    snapshot: bool,
) {
    draw_phase_anim_kind_mode(
        pm,
        kind,
        cx,
        cy,
        size_dp,
        scale,
        t_ms,
        resolve_phase_color_mode(is_dark, false),
        reduced,
        snapshot,
    );
}

pub const fn phase_anim_kind_for(phase: AgentPhase, use_compact_wc: bool) -> Option<PhaseAnimKind> {
    match phase {
        AgentPhase::Running => Some(PhaseAnimKind::RunningRa),
        AgentPhase::WaitingApproval if use_compact_wc => Some(PhaseAnimKind::WaitingWc),
        AgentPhase::WaitingApproval => Some(PhaseAnimKind::WaitingWa),
        AgentPhase::Error => Some(PhaseAnimKind::ErrorCross),
        AgentPhase::Completed | AgentPhase::Waiting | AgentPhase::Idle => None,
    }
}

#[allow(clippy::too_many_arguments)]
pub fn draw_agent_phase_icon_mode(
    pm: &mut PixmapMut<'_>,
    phase: AgentPhase,
    cx_px: f32,
    cy_px: f32,
    size_dp: f32,
    scale: f32,
    use_compact_wc: bool,
    reduced: bool,
    snapshot: bool,
    mode: PhaseColorMode,
) {
    if let Some(kind) = phase_anim_kind_for(phase, use_compact_wc) {
        let t_ms = if snapshot || reduced {
            0
        } else {
            now_phase_ms()
        };
        draw_phase_anim_kind_mode(
            pm, kind, cx_px, cy_px, size_dp, scale, t_ms, mode, reduced, snapshot,
        );
    } else if phase == AgentPhase::Completed {
        draw_completed_check(pm, cx_px, cy_px, size_dp, scale, mode);
    } else {
        draw_waiting_dots(pm, cx_px, cy_px, size_dp, scale, phase, mode);
    }
}

#[allow(clippy::too_many_arguments)]
pub fn draw_agent_phase_icon(
    pm: &mut PixmapMut<'_>,
    phase: AgentPhase,
    cx_px: f32,
    cy_px: f32,
    size_dp: f32,
    scale: f32,
    use_compact_wc: bool,
    reduced: bool,
    snapshot: bool,
    _cutout_bg: Color,
    pal: &SemanticPalette,
) {
    draw_agent_phase_icon_mode(
        pm,
        phase,
        cx_px,
        cy_px,
        size_dp,
        scale,
        use_compact_wc,
        reduced,
        snapshot,
        phase_color_mode_for_palette(pal),
    );
}
