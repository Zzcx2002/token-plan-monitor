#![forbid(unsafe_code)]

//! Wave R10E-1 (`D-54`) monotonic-phase vector agent status icons (`R-A`, `W-A`, `W-C`, `ErrorCross`).
//! Slot metadata and `48×48` micro-buffer dirty-rect engine live in `agent_phase_slots.rs`.
//! Pure `tiny-skia` vector paths — zero `RadialGradient`, zero `unsafe`.

#[path = "agent_phase_slots.rs"]
mod slots;
pub use self::slots::*;

use std::f32::consts::{PI, TAU};
use std::sync::OnceLock;
use std::time::Instant;

use tiny_skia::{Color, LineCap, Paint, PathBuilder, PixmapMut, Stroke, Transform};
use tpm_core::presentation::SemanticPalette;

use crate::render::canvas::{arc_path, fill_circle};
use crate::render::icons::{draw_phase_icon, stroke_line};
use crate::render::layout_kit::phase_visual;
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

const LIGHT_RUN: [u8; 3] = [0x00, 0x7A, 0xFF];
const DARK_RUN: [u8; 3] = [0x60, 0xA5, 0xFA];
const LIGHT_WAIT: [u8; 3] = [0xC2, 0x60, 0x0A];
const DARK_WAIT: [u8; 3] = [0xFB, 0xBF, 0x24];
const LIGHT_ERR: [u8; 3] = [0xDC, 0x26, 0x26];
const DARK_ERR: [u8; 3] = [0xF8, 0x71, 0x71];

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

fn stroke_ring(pm: &mut PixmapMut<'_>, cx: f32, cy: f32, r: f32, width: f32, color: Color) {
    let Some(path) = PathBuilder::from_circle(cx, cy, r) else {
        return;
    };
    let mut paint = Paint {
        anti_alias: true,
        ..Paint::default()
    };
    paint.set_color(color);
    let stroke = Stroke {
        width,
        ..Stroke::default()
    };
    pm.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
}

fn draw_exclamation_cutout(pm: &mut PixmapMut<'_>, cx: f32, cy: f32, r0: f32, fg: Color) {
    let lw = (r0 * 0.34).max(1.0);
    stroke_line(pm, &[(cx, cy - r0 * 0.50), (cx, cy + r0 * 0.10)], lw, fg);
    fill_circle(pm, cx, cy + r0 * 0.44, (r0 * 0.21).max(0.75), fg);
}

/// `R-A` (`Running`, `T=1200ms`): track ring + 3-segment comet arc + `>=10dp` breathing core.
#[allow(clippy::too_many_arguments)]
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
    let s = size_dp * scale;
    let color = if is_dark { DARK_RUN } else { LIGHT_RUN };
    let r = 0.40 * s;
    let lw = (1.25 * scale).max(0.145 * s);
    stroke_ring(pm, cx, cy, r, lw, with_alpha(color, 0.18));
    let use_u = if reduced {
        SNAP_U_RA
    } else {
        u.rem_euclid(1.0)
    };
    let s2 = (PI * use_u).sin().powi(2);
    let head = (360.0 * use_u
        + if reduced {
            0.0
        } else {
            40.0 * (TAU * use_u).sin()
        })
    .rem_euclid(360.0);
    let sweep = if reduced { 240.0 } else { 210.0 + 55.0 * s2 };
    let ratios = [0.45_f32, 0.30, 0.25];
    let alphas = [0.30_f32, 0.62, 1.00];
    let mut start = head - sweep;
    for (ratio, alpha) in ratios.into_iter().zip(alphas) {
        let seg = sweep * ratio;
        stroke_arc_round(pm, cx, cy, r, start, seg, lw, with_alpha(color, alpha));
        start += seg;
    }
    if size_dp >= 10.0 - 0.01 {
        let core_a = if reduced { 0.85 } else { 0.70 + 0.30 * s2 };
        fill_circle(pm, cx, cy, 0.14 * s, with_alpha(color, core_a));
    }
}

/// `W-A` (`WaitingApproval` main carriers, `T=1800ms`): steady `!` + one-way dual sonar (`u<0.65`).
#[allow(clippy::too_many_arguments)]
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
    let s = size_dp * scale;
    let color = if is_dark { DARK_WAIT } else { LIGHT_WAIT };
    let fg = if is_dark {
        Color::from_rgba8(0x14, 0x16, 0x1B, 255)
    } else {
        Color::WHITE
    };
    let lw = (1.25 * scale).max(0.11 * s);
    if reduced {
        stroke_ring(pm, cx, cy, 0.56 * s, lw, with_alpha(color, 0.35));
    } else {
        let u1 = u.rem_euclid(1.0);
        if u1 < 0.65 {
            let q = u1 / 0.65;
            let e = 1.0 - (1.0 - q).powi(3);
            let r = s * (0.38 + 0.30 * e);
            let a = 0.62 * (1.0 - q).powi(2);
            stroke_ring(pm, cx, cy, r, lw, with_alpha(color, a));
        }
        if size_dp >= 10.0 - 0.01 {
            let u2 = (u1 - 0.16).rem_euclid(1.0);
            if u2 < 0.65 {
                let q2 = u2 / 0.65;
                let e2 = 1.0 - (1.0 - q2).powi(3);
                let r2 = s * (0.38 + 0.28 * e2);
                let a2 = 0.38 * (1.0 - q2).powi(2);
                stroke_ring(pm, cx, cy, r2, lw, with_alpha(color, a2));
            }
        }
    }
    let r0 = 0.36 * s;
    fill_circle(pm, cx, cy, r0, rgb(color));
    draw_exclamation_cutout(pm, cx, cy, r0, fg);
}

/// `W-C` (`WaitingApproval` Overview sub-row `8.5dp` & Card chip `8.0dp`, `T=1500ms`): twin arcs.
#[allow(clippy::too_many_arguments)]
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
    let s = size_dp * scale;
    let color = if is_dark { DARK_WAIT } else { LIGHT_WAIT };
    let fg = if is_dark {
        Color::from_rgba8(0x14, 0x16, 0x1B, 255)
    } else {
        Color::WHITE
    };
    let use_u = if reduced {
        SNAP_U_WC
    } else {
        u.rem_euclid(1.0)
    };
    let b = (PI * use_u).sin().powi(2);
    let lw = (1.1 * scale).max(0.12 * s);
    let sweep = if reduced { 96.0 } else { 80.0 + 38.0 * b };
    let alpha = if reduced { 0.65 } else { 0.32 + 0.68 * b };
    let wobble = if reduced {
        0.0
    } else {
        12.0 * (TAU * use_u).sin()
    };
    let r_arc = 0.45 * s;
    let half = sweep * 0.5;
    let arc_col = with_alpha(color, alpha);
    stroke_arc_round(pm, cx, cy, r_arc, wobble - half, sweep, lw, arc_col);
    stroke_arc_round(pm, cx, cy, r_arc, 180.0 + wobble - half, sweep, lw, arc_col);
    let r0 = 0.32 * s;
    fill_circle(pm, cx, cy, r0, rgb(color));
    draw_exclamation_cutout(pm, cx, cy, r0, fg);
}

/// Distinct cross-ring glyph for `Error` (100% shape-distinguishable in grayscale).
pub fn draw_error_cross(
    pm: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    size_dp: f32,
    scale: f32,
    is_dark: bool,
) {
    let s = size_dp * scale;
    let color = if is_dark { DARK_ERR } else { LIGHT_ERR };
    fill_circle(pm, cx, cy, 0.44 * s, with_alpha(color, 0.16));
    let lw = (1.1 * scale).max(0.11 * s);
    stroke_ring(pm, cx, cy, 0.40 * s, lw, rgb(color));
    let arm = 0.17 * s;
    stroke_line(
        pm,
        &[(cx - arm, cy - arm), (cx + arm, cy + arm)],
        lw,
        rgb(color),
    );
    stroke_line(
        pm,
        &[(cx + arm, cy - arm), (cx - arm, cy + arm)],
        lw,
        rgb(color),
    );
}

#[allow(clippy::too_many_arguments)]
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
    let u = if snapshot {
        kind.snap_u()
    } else {
        monotonic_phase(t_ms, kind.period_ms())
    };
    let use_reduced = reduced && !snapshot;
    match kind {
        PhaseAnimKind::RunningRa => draw_ra(pm, cx, cy, size_dp, scale, u, is_dark, use_reduced),
        PhaseAnimKind::WaitingWa => draw_wa(pm, cx, cy, size_dp, scale, u, is_dark, use_reduced),
        PhaseAnimKind::WaitingWc => draw_wc(pm, cx, cy, size_dp, scale, u, is_dark, use_reduced),
        PhaseAnimKind::ErrorCross => draw_error_cross(pm, cx, cy, size_dp, scale, is_dark),
    }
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
    cutout_bg: Color,
    pal: &SemanticPalette,
) {
    let is_dark = pal.name == "dark";
    if let Some(kind) = phase_anim_kind_for(phase, use_compact_wc) {
        let t_ms = if snapshot || reduced {
            0
        } else {
            now_phase_ms()
        };
        draw_phase_anim_kind(
            pm, kind, cx_px, cy_px, size_dp, scale, t_ms, is_dark, reduced, snapshot,
        );
    } else {
        let pv = phase_visual(phase, pal);
        draw_phase_icon(
            pm,
            cx_px,
            cy_px,
            size_dp * scale,
            pv.icon,
            crate::render::canvas::hex_color(pv.color_hex, 255),
            cutout_bg,
        );
    }
}
