#![forbid(unsafe_code)]
#![allow(dead_code)]

//! Design System 2.0 shared layout tokens, bidirectional viewport culling cursor,
//! unified icon + label primitives, and canonical agent-phase visual mapping.

use tiny_skia::{Color, Paint, PathBuilder, PixmapMut, Stroke, Transform};
use tpm_core::presentation::brand::canonical_brand_icon_id;
use tpm_core::presentation::{mix_rgb as mix_rgb_tuple, SemanticPalette};

use super::brand_icons::BrandIconPool;
use super::icons::{stroke_line, PhaseIconKind};
use crate::state::AgentPhase;

/// Shared spacing grid and control-height tokens for Design System 2.0.
pub struct Space;

impl Space {
    /// Single source of truth for Main Window horizontal content inset (`QA-L3`).
    pub const CONTENT_PAD_X_DP: f32 = 16.0;
    pub const XXS: f32 = 4.0;
    pub const XS: f32 = 8.0;
    pub const SM: f32 = 12.0;
    pub const MD: f32 = 16.0;
    pub const LG: f32 = 24.0;
    pub const NAV_H: f32 = 32.0;
    pub const CONTROL_H: f32 = 28.0;
    pub const FILTER_H: f32 = 24.0;
    pub const PILL_H: f32 = 18.0;
    pub const CARD_R: f32 = 12.0;
    pub const ICON_COMPACT_DP: f32 = 12.0;
    pub const ICON_STD_DP: f32 = 14.0;
    pub const ICON_PROMINENT_DP: f32 = 16.0;
}

/// Vertical flow cursor with bidirectional `(body_y, viewport_bottom)` culling.
#[derive(Debug, Clone, Copy)]
pub struct VFlow {
    pub y: f32,
    pub body_y: f32,
    pub viewport_bottom: f32,
}

impl VFlow {
    pub const fn new(start_y: f32, body_y: f32, viewport_bottom: f32) -> Self {
        Self {
            y: start_y,
            body_y,
            viewport_bottom,
        }
    }

    /// Allocate `h` and advance by `h + gap`. Returns `Some(top)` iff overlapping `[body_y, viewport_bottom)`.
    pub fn alloc(&mut self, h: f32, gap: f32) -> Option<f32> {
        let (top, bottom) = (self.y, self.y + h);
        self.y = bottom + gap;
        if bottom <= self.body_y || top >= self.viewport_bottom {
            None
        } else {
            Some(top)
        }
    }

    pub fn elapsed_from(&self, origin_y: f32) -> f32 {
        (self.y - origin_y).max(0.0)
    }
}

/// Visual surface layering tier shared by Desktop Card and Dynamic Island (`D-31`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SurfaceTier {
    Canvas,
    Module,
    Inset,
    Pill,
}

/// Pure-integer 4-tier typographic scale in DIPs (`D-32`; zero `.5dp` steps).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TypeTier {
    HeroBar,
    HeroRing,
    HeroRingCompact,
    HeroMetered,
    Title,
    Body,
    Meta,
}

impl TypeTier {
    pub const fn font_dp(self) -> f32 {
        match self {
            Self::HeroBar => 18.0,
            Self::HeroRing => 15.0,
            Self::HeroRingCompact | Self::HeroMetered => 14.0,
            Self::Title => 12.0,
            Self::Body => 11.0,
            Self::Meta => 10.0,
        }
    }
}

/// Concentric nested corner radius clamped to `>= 4.0dp`.
pub const fn nested_radius_dp(outer_r: f32, pad: f32) -> f32 {
    let r = outer_r - pad;
    if r < 4.0 {
        4.0
    } else {
        r
    }
}

/// Linear RGB interpolation between `[u8; 3]` colors clamped to `t` in `[0.0, 1.0]`.
pub fn mix_rgb(a: [u8; 3], b: [u8; 3], t: f32) -> [u8; 3] {
    let (r, g, bl) = mix_rgb_tuple((a[0], a[1], a[2]), (b[0], b[1], b[2]), t);
    [r, g, bl]
}

#[cfg(test)]
use super::canvas::hex_color as hex_rgba;

/// Shared non-generic toggle switch pill renderer used by Settings and Fluent Menu.
#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub fn draw_switch_pill(
    pm: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    knob_inset: f32,
    on: bool,
    track: Color,
    knob: Color,
    outline: Option<Color>,
) {
    super::canvas::fill_rounded_rect(pm, x, y, w, h, h * 0.5, track);
    if let Some(oc) = outline {
        super::canvas::stroke_rounded_rect(
            pm,
            x + 0.5,
            y + 0.5,
            w - 1.0,
            h - 1.0,
            (h - 1.0) * 0.5,
            1.0,
            oc,
        );
    }
    let kd = (h - knob_inset * 2.0).max(2.0);
    let kx = if on {
        x + w - knob_inset - kd
    } else {
        x + knob_inset
    };
    let ky = y + knob_inset;
    super::canvas::fill_rounded_rect(pm, kx, ky, kd, kd, kd * 0.5, knob);
    if let Some(oc) = outline {
        super::canvas::stroke_rounded_rect(pm, kx, ky, kd, kd, kd * 0.5, 1.0, oc);
    }
}

/// Smoothly interpolated toggle switch pill (`t` in `0.0..=1.0`, `mix_rgb` track lerp).
/// Wired in R9-1a; keeps [`draw_switch_pill`] pixel-identical for `surfaces/menu_render.rs`.
#[inline(never)]
#[allow(dead_code, clippy::too_many_arguments)] // Wired in R9-1a
pub fn draw_switch_pill_t(
    pm: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    knob_inset: f32,
    t: f32,
    track_off: Color,
    track_on: Color,
    knob: Color,
    outline: Option<Color>,
) {
    let k = t.clamp(0.0, 1.0);
    let to_rgb = |c: Color| {
        [
            (c.red() * 255.0).round() as u8,
            (c.green() * 255.0).round() as u8,
            (c.blue() * 255.0).round() as u8,
        ]
    };
    let [r, g, b] = mix_rgb(to_rgb(track_off), to_rgb(track_on), k);
    let a = ((track_off.alpha() + (track_on.alpha() - track_off.alpha()) * k) * 255.0)
        .round()
        .clamp(0.0, 255.0) as u8;
    let track = Color::from_rgba8(r, g, b, a);
    super::canvas::fill_rounded_rect(pm, x, y, w, h, h * 0.5, track);
    if let Some(oc) = outline {
        super::canvas::stroke_rounded_rect(
            pm,
            x + 0.5,
            y + 0.5,
            w - 1.0,
            h - 1.0,
            (h - 1.0) * 0.5,
            1.0,
            oc,
        );
    }
    let kd = (h - knob_inset * 2.0).max(2.0);
    let kx_off = x + knob_inset;
    let kx_on = x + w - knob_inset - kd;
    let kx = if k <= 0.0 {
        kx_off
    } else if k >= 1.0 {
        kx_on
    } else {
        kx_off + (kx_on - kx_off) * k
    };
    let ky = y + knob_inset;
    super::canvas::fill_rounded_rect(pm, kx, ky, kd, kd, kd * 0.5, knob);
    if let Some(oc) = outline {
        super::canvas::stroke_rounded_rect(pm, kx, ky, kd, kd, kd * 0.5, 1.0, oc);
    }
}

/// Concatenate two string slices without pulling in `core::fmt`.
#[inline(never)]
pub fn concat2(a: &str, b: &str) -> String {
    let mut s = String::with_capacity(a.len() + b.len());
    s.push_str(a);
    s.push_str(b);
    s
}

/// Concatenate three string slices without pulling in `core::fmt`.
#[inline(never)]
pub fn concat3(a: &str, b: &str, c: &str) -> String {
    let mut s = String::with_capacity(a.len() + b.len() + c.len());
    s.push_str(a);
    s.push_str(b);
    s.push_str(c);
    s
}

/// Draw a crisp 1px horizontal hairline divider (`pal.seam`) between `x1_dp` and `x2_dp`.
pub fn draw_hairline(
    pm: &mut PixmapMut<'_>,
    x1_dp: f32,
    x2_dp: f32,
    y_dp: f32,
    scale: f32,
    color: Color,
) {
    let x1 = (x1_dp * scale).round();
    let x2 = (x2_dp * scale).round();
    if x2 <= x1 {
        return;
    }
    let y = (y_dp * scale).round();
    let Some(rect) = tiny_skia::Rect::from_xywh(x1, y, x2 - x1, 1.0) else {
        return;
    };
    let mut paint = Paint {
        anti_alias: false,
        ..Paint::default()
    };
    paint.set_color(color);
    pm.fill_rect(rect, &paint, Transform::identity(), None);
}

/// Fill and stroke a rounded rectangle with a single non-inlined concrete helper.
#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub fn draw_bordered_rounded_rect(
    pm: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    r: f32,
    stroke_w: f32,
    fill: Color,
    border: Color,
) {
    super::canvas::fill_rounded_rect(pm, x, y, w, h, r, fill);
    super::canvas::stroke_rounded_rect(pm, x, y, w, h, r, stroke_w, border);
}

/// Append an unsigned integer in base 10 without pulling in `core::fmt` landing pads.
#[inline(never)]
pub fn push_u64_dec(out: &mut String, mut n: u64) {
    let mut buf = [0u8; 20];
    let mut i = buf.len();
    loop {
        i -= 1;
        buf[i] = b'0' + (n % 10) as u8;
        n /= 10;
        if n == 0 {
            break;
        }
    }
    for &b in &buf[i..] {
        out.push(b as char);
    }
}

/// Append a zero-padded 2-digit decimal (`00..99`).
#[inline(never)]
pub fn push_u64_dec2(out: &mut String, n: u64) {
    let v = n % 100;
    out.push((b'0' + (v / 10) as u8) as char);
    out.push((b'0' + (v % 10) as u8) as char);
}

/// Format rounded percentage (`{rem:.0}%`) without `core::fmt`.
#[inline(never)]
pub fn format_pct_rounded(rem: f64) -> String {
    let mut out = String::with_capacity(5);
    let r = if rem.is_finite() { rem.round() } else { 0.0 };
    if r < 0.0 {
        out.push('-');
        push_u64_dec(&mut out, (-r) as u64);
    } else {
        push_u64_dec(&mut out, r as u64);
    }
    out.push('%');
    out
}

/// Format `+{n}{suffix}` without `core::fmt`.
#[inline(never)]
pub fn format_plus_count(n: usize, suffix: &str) -> String {
    let mut out = String::with_capacity(6 + suffix.len());
    out.push('+');
    push_u64_dec(&mut out, n as u64);
    out.push_str(suffix);
    out
}

/// Format `{a}/{b}` without `core::fmt`.
#[inline(never)]
pub fn format_ratio_pair(a: usize, b: usize) -> String {
    let mut out = String::with_capacity(8);
    push_u64_dec(&mut out, a as u64);
    out.push('/');
    push_u64_dec(&mut out, b as u64);
    out
}

/// Format elapsed duration (`XhYYm`, `XmYYs`, or `Xs`) without `core::fmt`.
#[inline(never)]
pub fn format_elapsed_compact(total: u64) -> String {
    let mut out = String::with_capacity(8);
    if total >= 3600 {
        push_u64_dec(&mut out, total / 3600);
        out.push('h');
        push_u64_dec2(&mut out, (total % 3600) / 60);
        out.push('m');
    } else if total >= 60 {
        push_u64_dec(&mut out, total / 60);
        out.push('m');
        push_u64_dec2(&mut out, total % 60);
        out.push('s');
    } else {
        push_u64_dec(&mut out, total);
        out.push('s');
    }
    out
}

/// Canonical icon reference shared across Main Window and resident micro-surfaces.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum IconRef<'a> {
    Brand(&'a str),
    Globe,
}

impl<'a> IconRef<'a> {
    pub fn resolve(raw_id: &'a str) -> Self {
        if canonical_brand_icon_id(raw_id).is_some() {
            Self::Brand(raw_id)
        } else {
            Self::Globe
        }
    }
}

/// Draw a resolved brand icon or generic vector globe fallback (`OpenAI 兼容` / unknown).
#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub fn draw_resolved_icon_dp(
    pm: &mut PixmapMut<'_>,
    icons: &BrandIconPool,
    icon: IconRef<'_>,
    x_dp: f32,
    y_dp: f32,
    size_dp: f32,
    scale: f32,
    is_dark: bool,
) {
    if let IconRef::Brand(brand_id) = icon {
        if let Some(id) = canonical_brand_icon_id(brand_id) {
            if icons.draw_into(pm, id, is_dark, x_dp * scale, y_dp * scale, size_dp * scale) {
                return;
            }
        }
    }
    let (cx, cy) = (
        (x_dp + size_dp * 0.5) * scale,
        (y_dp + size_dp * 0.5) * scale,
    );
    let r = (size_dp * 0.42).max(3.0) * scale;
    let col = if is_dark {
        Color::from_rgba8(178, 187, 203, 255)
    } else {
        Color::from_rgba8(74, 83, 100, 255)
    };
    let stroke = Stroke {
        width: (1.1 * scale).max(1.0),
        ..Stroke::default()
    };
    let mut paint = Paint {
        anti_alias: true,
        ..Paint::default()
    };
    paint.set_color(col);
    if let Some(p) = PathBuilder::from_circle(cx, cy, r) {
        pm.stroke_path(&p, &paint, &stroke, Transform::identity(), None);
    }
    stroke_line(pm, &[(cx - r, cy), (cx + r, cy)], stroke.width, col);
    stroke_line(pm, &[(cx, cy - r), (cx, cy + r)], stroke.width, col);
}

/// Visual tokens for one `AgentPhase` (`D-24`: single-line `Idle` strictly `"等待中"`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PhaseVisual {
    pub icon: PhaseIconKind,
    pub label: &'static str,
    pub color_hex: &'static str,
    pub tint_hex: &'static str,
    pub text_hex: &'static str,
}

pub fn phase_visual(phase: AgentPhase, pal: &SemanticPalette) -> PhaseVisual {
    match phase {
        AgentPhase::Running => PhaseVisual {
            icon: PhaseIconKind::Running,
            label: "执行中",
            color_hex: pal.status_info_dot,
            tint_hex: pal.status_info_tint,
            text_hex: pal.status_info_text,
        },
        AgentPhase::WaitingApproval => PhaseVisual {
            icon: PhaseIconKind::WaitingApproval,
            label: "等待审批",
            color_hex: pal.status_warning_dot,
            tint_hex: pal.status_warning_tint,
            text_hex: pal.status_warning_text,
        },
        AgentPhase::Waiting => PhaseVisual {
            icon: PhaseIconKind::Waiting,
            label: "等待中",
            color_hex: pal.status_waiting_dot,
            tint_hex: pal.status_waiting_tint,
            text_hex: pal.status_waiting_text,
        },
        AgentPhase::Completed => PhaseVisual {
            icon: PhaseIconKind::Completed,
            label: "已完成",
            color_hex: pal.status_ok_dot,
            tint_hex: pal.status_ok_tint,
            text_hex: pal.status_ok_text,
        },
        AgentPhase::Idle => PhaseVisual {
            icon: PhaseIconKind::Idle,
            label: "等待中",
            color_hex: pal.status_muted_dot,
            tint_hex: pal.status_muted_tint,
            text_hex: pal.status_muted_text,
        },
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tpm_core::presentation::resolve_palette;

    #[test]
    fn content_pad_vflow_and_phase_visual() {
        assert!((Space::CONTENT_PAD_X_DP - 16.0).abs() < f32::EPSILON);
        assert_eq!(
            (
                Space::NAV_H,
                Space::CONTROL_H,
                Space::FILTER_H,
                Space::PILL_H,
                Space::CARD_R
            ),
            (32.0, 28.0, 24.0, 18.0, 12.0)
        );
        let mut flow = VFlow::new(0.0, 100.0, 200.0);
        assert_eq!(flow.alloc(90.0, 10.0), None);
        assert_eq!(flow.alloc(40.0, 10.0), Some(100.0));
        assert_eq!(flow.alloc(80.0, 10.0), Some(150.0));
        assert_eq!(flow.alloc(40.0, 10.0), None);
        assert!((flow.elapsed_from(0.0) - 290.0).abs() < 1e-4);
        let pal = resolve_palette(true);
        assert_eq!(phase_visual(AgentPhase::Idle, pal).label, "等待中");
        assert_eq!(phase_visual(AgentPhase::Waiting, pal).label, "等待中");
        assert_eq!(phase_visual(AgentPhase::Running, pal).label, "执行中");
        assert_eq!(
            phase_visual(AgentPhase::WaitingApproval, pal).label,
            "等待审批"
        );
        assert_eq!(phase_visual(AgentPhase::Completed, pal).label, "已完成");
        assert_eq!(
            (
                TypeTier::HeroBar.font_dp(),
                TypeTier::HeroRing.font_dp(),
                TypeTier::HeroRingCompact.font_dp(),
                TypeTier::HeroMetered.font_dp(),
                TypeTier::Title.font_dp(),
                TypeTier::Body.font_dp(),
                TypeTier::Meta.font_dp(),
            ),
            (18.0, 15.0, 14.0, 14.0, 12.0, 11.0, 10.0)
        );
        assert!((nested_radius_dp(20.0, 12.0) - 8.0).abs() < f32::EPSILON);
        assert!((nested_radius_dp(6.0, 4.0) - 4.0).abs() < f32::EPSILON);
        assert_eq!(mix_rgb([0, 100, 200], [100, 200, 200], 0.5), [50, 150, 200]);
        assert_eq!(
            hex_rgba("#14161B", 255),
            Color::from_rgba8(0x14, 0x16, 0x1B, 255)
        );
        let _ = (
            SurfaceTier::Canvas,
            SurfaceTier::Module,
            SurfaceTier::Inset,
            SurfaceTier::Pill,
        );
    }

    #[test]
    fn draw_switch_pill_t_endpoints_and_midpoint() -> Result<(), &'static str> {
        use tiny_skia::Pixmap;
        let off = Color::from_rgba8(0x64, 0x6E, 0x82, 255);
        let on = Color::from_rgba8(0x00, 0x7A, 0xFF, 255);
        let knob = Color::from_rgba8(255, 255, 255, 255);
        let draw_ref = |flag: bool, tr: Color| -> Result<Pixmap, &'static str> {
            let mut pm = Pixmap::new(40, 22).ok_or("Pixmap::new failed")?;
            let mut v = pm.as_mut();
            draw_switch_pill(&mut v, 1.0, 1.0, 38.0, 20.0, 3.0, flag, tr, knob, None);
            Ok(pm)
        };
        let draw_t = |t: f32| -> Result<Pixmap, &'static str> {
            let mut pm = Pixmap::new(40, 22).ok_or("Pixmap::new failed")?;
            let mut v = pm.as_mut();
            draw_switch_pill_t(&mut v, 1.0, 1.0, 38.0, 20.0, 3.0, t, off, on, knob, None);
            Ok(pm)
        };
        let (ref_off, ref_on) = (draw_ref(false, off)?, draw_ref(true, on)?);
        let (t0, t_neg, t_mid) = (draw_t(0.0)?, draw_t(-0.25)?, draw_t(0.5)?);
        let (t1, t_over) = (draw_t(1.0)?, draw_t(1.25)?);
        assert_eq!(t0.data(), ref_off.data());
        assert_eq!(t_neg.data(), ref_off.data());
        assert_eq!(t1.data(), ref_on.data());
        assert_eq!(t_over.data(), ref_on.data());
        assert!(t_mid.data() != ref_off.data() && t_mid.data() != ref_on.data());
        let knob_cx = |pm: &Pixmap| -> f32 {
            let (mut sx, mut cnt) = (0.0_f32, 0.0_f32);
            for y in 0..pm.height() {
                for x in 0..pm.width() {
                    if let Some(p) = pm.pixel(x, y) {
                        if p.red() > 240 && p.green() > 240 && p.blue() > 240 && p.alpha() > 240 {
                            sx += x as f32;
                            cnt += 1.0;
                        }
                    }
                }
            }
            sx / cnt.max(1.0)
        };
        let (cx0, cx_mid, cx1) = (knob_cx(&t0), knob_cx(&t_mid), knob_cx(&t1));
        assert!(
            cx0 < cx_mid && cx_mid < cx1,
            "cx0={cx0} mid={cx_mid} cx1={cx1}"
        );
        let exp = mix_rgb([0x64, 0x6E, 0x82], [0x00, 0x7A, 0xFF], 0.5);
        let px = t_mid.pixel(3, 11).ok_or("track pixel missing")?;
        assert_eq!([px.red(), px.green(), px.blue()], exp);
        Ok(())
    }
}
