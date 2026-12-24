#![forbid(unsafe_code)]
#![allow(dead_code)]

//! Design System 2.0 shared layout tokens, bidirectional viewport culling cursor,
//! unified icon + label primitives, and canonical agent-phase visual mapping.

use tiny_skia::{Color, Paint, PathBuilder, PixmapMut, Stroke, Transform};
use tpm_core::presentation::brand::canonical_brand_icon_id;
use tpm_core::presentation::{mix_rgb as mix_rgb_tuple, parse_hex_rgb, SemanticPalette};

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

/// Parse `#RRGGBB` into a `tiny_skia::Color` with explicit `alpha` (fallback mid-gray).
pub fn hex_rgba(hex: &str, alpha: u8) -> Color {
    let (r, g, b) = parse_hex_rgb(hex).unwrap_or((128, 128, 128));
    Color::from_rgba8(r, g, b, alpha)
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
        Color::from_rgba8(156, 163, 175, 220)
    } else {
        Color::from_rgba8(107, 114, 128, 220)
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
}
