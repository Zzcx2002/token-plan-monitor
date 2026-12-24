#![forbid(unsafe_code)]

//! Dynamic Island magnetic snap slide (`160ms ease_snap`), indicator fade (`120ms`),
//! anchor locking, and current-monitor docking helpers.

use std::time::Instant;

use tpm_core::presentation::{clamp_island_position, evaluate_top_center_snap};

use super::dp_to_px;
use super::island::IslandSurface;
use super::island_geom::ISLAND_COLLAPSED_H_V2_DP;
use crate::state::ViewState;
use crate::surfaces::SharedRenderer;
use crate::win32_sys::tray_sys::monitor_work_area_for_window;

pub const ISLAND_SNAP_ANIM_TIMER_ID: usize = 0x504;
pub const ISLAND_SNAP_FADE_TIMER_ID: usize = 0x505;
pub const ISLAND_SNAP_ANIM_MS: f32 = 160.0;
pub const ISLAND_SNAP_FADE_MS: f32 = 120.0;
pub const ISLAND_SNAP_TICK_MS: u32 = 16;

/// Evaluate CSS `cubic-bezier(x1, y1, x2, y2)` via 5-step Newton solve.
pub(super) fn cubic_bezier_y(x: f32, x1: f32, y1: f32, x2: f32, y2: f32) -> f32 {
    let x = x.clamp(0.0, 1.0);
    let bez = |t: f32, p1: f32, p2: f32| -> f32 {
        let u = 1.0 - t;
        3.0 * u * u * t * p1 + 3.0 * u * t * t * p2 + t * t * t
    };
    let dbez = |t: f32, p1: f32, p2: f32| -> f32 {
        let u = 1.0 - t;
        3.0 * u * u * p1 + 6.0 * u * t * (p2 - p1) + 3.0 * t * t * (1.0 - p2)
    };
    let mut t = x;
    for _ in 0..5 {
        let dx = dbez(t, x1, x2);
        if dx.abs() < 1e-5 {
            break;
        }
        t = (t - (bez(t, x1, x2) - x) / dx).clamp(0.0, 1.0);
    }
    bez(t, y1, y2).clamp(0.0, 1.0)
}

pub(super) fn ease_snap(t: f32) -> f32 {
    cubic_bezier_y(t, 0.25, 1.0, 0.5, 1.0)
}

pub(super) fn ease_indicator(t: f32) -> f32 {
    cubic_bezier_y(t, 0.22, 1.0, 0.36, 1.0)
}

#[derive(Debug, Clone, Copy)]
pub(super) struct SnapSlide {
    pub from: (i32, i32),
    pub to: (i32, i32),
    pub started_at: Instant,
}

#[derive(Debug, Clone, Copy)]
pub(super) struct SnapFade {
    pub from: f32,
    pub to: f32,
    pub started_at: Instant,
}

#[derive(Default)]
pub(super) struct IslandSnapState {
    pub slide: Option<SnapSlide>,
    pub fade: Option<SnapFade>,
    pub alpha: f32,
    pub last_dock: Option<(i32, i32, i32, bool)>,
}

/// Lock visual center X and top Y across expand/collapse transitions, clamped with `margin = 0`.
pub(super) fn anchored_toggle_pos(
    pos: (i32, i32),
    old_w: i32,
    new_w: i32,
    new_h: i32,
    work: (i32, i32, i32, i32),
) -> (i32, i32) {
    let anchor_cx = pos.0 as f64 + old_w as f64 * 0.5;
    let raw_x = (anchor_cx - new_w as f64 * 0.5).round() as i32;
    clamp_island_position(raw_x, pos.1, new_w, new_h, work)
}

/// Return `true` when `work` belongs to the Windows primary monitor (containing `(0, 0)`).
pub(super) fn is_primary_work_area(work: (i32, i32, i32, i32)) -> bool {
    work == crate::win32_sys::tray_sys::monitor_work_area_for_point(0, 0)
}

/// Compute top-center dock `(dock_x, dock_y, compact_dock_x)` for visual capsule geometry.
pub(super) fn top_center_dock(
    w_px: i32,
    h_px: i32,
    compact_w_px: i32,
    work: (i32, i32, i32, i32),
    scale: f64,
) -> (i32, i32, i32) {
    let s = scale.max(0.5);
    let cx = (work.0 + work.2) as f64 * 0.5;
    let dock_y = work.1 + (tpm_core::presentation::ISLAND_TOP_MARGIN_DP as f64 * s).round() as i32;
    let (dx, dy) = clamp_island_position(
        (cx - w_px as f64 * 0.5).round() as i32,
        dock_y,
        w_px,
        h_px,
        work,
    );
    let (cdx, _) = clamp_island_position(
        (cx - compact_w_px as f64 * 0.5).round() as i32,
        dy,
        compact_w_px,
        h_px,
        work,
    );
    (dx, dy, cdx)
}

/// Decide persistence payload for a completed dock action on `work`.
pub(super) fn dock_persist_coords(
    is_primary: bool,
    compact_dock_x: i32,
    dock_y: i32,
) -> (Option<i32>, Option<i32>) {
    if is_primary {
        (None, None)
    } else {
        (Some(compact_dock_x), Some(dock_y))
    }
}

/// Advance slide animation by `elapsed_ms`; returns `(pos, finished)`.
pub(super) fn step_slide(slide: SnapSlide, elapsed_ms: f32) -> ((i32, i32), bool) {
    let t = (elapsed_ms / ISLAND_SNAP_ANIM_MS).clamp(0.0, 1.0);
    if t >= 1.0 {
        return (slide.to, true);
    }
    let e = ease_snap(t);
    let x = (slide.from.0 as f32 + (slide.to.0 - slide.from.0) as f32 * e).round() as i32;
    let y = (slide.from.1 as f32 + (slide.to.1 - slide.from.1) as f32 * e).round() as i32;
    ((x, y), false)
}

/// Advance indicator fade by `elapsed_ms`; returns `(alpha, finished)`.
pub(super) fn step_fade(fade: SnapFade, elapsed_ms: f32) -> (f32, bool) {
    let t = (elapsed_ms / ISLAND_SNAP_FADE_MS).clamp(0.0, 1.0);
    if t >= 1.0 {
        return (fade.to, true);
    }
    let e = ease_indicator(t);
    (
        (fade.from + (fade.to - fade.from) * e).clamp(0.0, 1.0),
        false,
    )
}

impl IslandSurface {
    pub fn cancel_snap_anim(&mut self) {
        if self.snap_anim_armed {
            self.win.kill_timer(ISLAND_SNAP_ANIM_TIMER_ID);
            self.snap_anim_armed = false;
        }
        if self.snap_fade_armed {
            self.win.kill_timer(ISLAND_SNAP_FADE_TIMER_ID);
            self.snap_fade_armed = false;
        }
        self.snap.slide = None;
        self.snap.fade = None;
        self.snapped = false;
        self.snap.alpha = 0.0;
    }

    pub(super) fn set_snap_fade(
        &mut self,
        target: f32,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) {
        let target = target.clamp(0.0, 1.0);
        if self.reduce_motion {
            if self.snap_fade_armed {
                self.win.kill_timer(ISLAND_SNAP_FADE_TIMER_ID);
                self.snap_fade_armed = false;
            }
            self.snap.fade = None;
            self.snap.alpha = target;
            if self.visible {
                let _ = self.render(state, renderer);
            }
            return;
        }
        self.snap.fade = Some(SnapFade {
            from: self.snap.alpha,
            to: target,
            started_at: Instant::now(),
        });
        if !self.snap_fade_armed && self.visible {
            self.win
                .set_timer(ISLAND_SNAP_FADE_TIMER_ID, ISLAND_SNAP_TICK_MS);
            self.snap_fade_armed = true;
        }
    }

    pub(super) fn start_dock_slide(
        &mut self,
        to: (i32, i32),
        state: &ViewState,
        renderer: &SharedRenderer,
    ) {
        self.snapped = false;
        if self.reduce_motion || self.pos == to {
            if self.snap_anim_armed {
                self.win.kill_timer(ISLAND_SNAP_ANIM_TIMER_ID);
                self.snap_anim_armed = false;
            }
            self.snap.slide = None;
            self.pos = to;
            self.apply_pos();
            self.set_snap_fade(0.0, state, renderer);
            return;
        }
        self.snap.slide = Some(SnapSlide {
            from: self.pos,
            to,
            started_at: Instant::now(),
        });
        if !self.snap_anim_armed {
            self.win
                .set_timer(ISLAND_SNAP_ANIM_TIMER_ID, ISLAND_SNAP_TICK_MS);
            self.snap_anim_armed = true;
        }
        self.set_snap_fade(0.0, state, renderer);
    }

    pub fn on_snap_anim_timer(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        let Some(slide) = self.snap.slide else {
            if self.snap_anim_armed {
                self.win.kill_timer(ISLAND_SNAP_ANIM_TIMER_ID);
                self.snap_anim_armed = false;
            }
            return;
        };
        let (p, done) = step_slide(slide, slide.started_at.elapsed().as_secs_f32() * 1000.0);
        self.pos = p;
        self.apply_pos();
        if done {
            self.snap.slide = None;
            if self.snap_anim_armed {
                self.win.kill_timer(ISLAND_SNAP_ANIM_TIMER_ID);
                self.snap_anim_armed = false;
            }
            let _ = self.render(state, renderer);
        }
    }

    pub fn on_snap_fade_timer(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        let Some(fade) = self.snap.fade else {
            if self.snap_fade_armed {
                self.win.kill_timer(ISLAND_SNAP_FADE_TIMER_ID);
                self.snap_fade_armed = false;
            }
            return;
        };
        let (alpha, done) = step_fade(fade, fade.started_at.elapsed().as_secs_f32() * 1000.0);
        self.snap.alpha = alpha;
        if done {
            self.snap.fade = None;
            if self.snap_fade_armed {
                self.win.kill_timer(ISLAND_SNAP_FADE_TIMER_ID);
                self.snap_fade_armed = false;
            }
        }
        if self.visible {
            let _ = self.render(state, renderer);
        }
    }

    /// Finish drag: snap-slide `160ms` (or `0ms` reduced motion) & return visual persist coords.
    pub fn finish_drag_snap(
        &mut self,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> (Option<i32>, Option<i32>) {
        if self.snapped {
            let (dx, dy, cdx, is_primary) = self.snap.last_dock.unwrap_or_else(|| {
                let work = monitor_work_area_for_window(self.win.hwnd());
                let (w, h) = self.last_content_px;
                let cw = dp_to_px(248.0, self.scale);
                let (dx, dy, cdx) = top_center_dock(w, h, cw, work, self.scale);
                (dx, dy, cdx, is_primary_work_area(work))
            });
            self.start_dock_slide((dx, dy), state, renderer);
            dock_persist_coords(is_primary, cdx, dy)
        } else {
            self.set_snap_fade(0.0, state, renderer);
            (Some(self.pos.0), Some(self.pos.1))
        }
    }

    /// Dock to top-center of the monitor currently containing the island; returns persist coords.
    pub fn dock_to_top_center(
        &mut self,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> (Option<i32>, Option<i32>) {
        let work = monitor_work_area_for_window(self.win.hwnd());
        let (w, h) = self.last_content_px;
        let cw = dp_to_px(248.0, self.scale);
        let (dx, dy, cdx) = top_center_dock(w, h, cw, work, self.scale);
        let is_primary = is_primary_work_area(work);
        self.start_dock_slide((dx, dy), state, renderer);
        dock_persist_coords(is_primary, cdx, dy)
    }

    pub(super) fn apply_anchored_expand(&mut self, expanded: bool, state: &ViewState) {
        let work = monitor_work_area_for_window(self.win.hwnd());
        let work_h_dp = ((work.3 - work.1).max(320) as f64) / self.scale.max(0.5);
        let (old_w_dp, _) = self.target_size_dp(state, work_h_dp);
        let old_w = dp_to_px(old_w_dp, self.scale);
        self.expanded = expanded;
        let (new_w_dp, new_h_dp) = self.target_size_dp(state, work_h_dp);
        let new_w = dp_to_px(new_w_dp, self.scale);
        let new_h = dp_to_px(new_h_dp, self.scale);
        self.pos = anchored_toggle_pos(self.pos, old_w, new_w, new_h, work);
        self.last_content_px = (new_w, new_h);
    }

    pub fn move_with_snap(
        &mut self,
        drag_x: i32,
        drag_y: i32,
        work_area: (i32, i32, i32, i32),
        dragging: bool,
    ) {
        let (wp, hp) = if self.last_content_px.0 > 0 && self.last_content_px.1 > 0 {
            self.last_content_px
        } else {
            (
                dp_to_px(248.0, self.scale),
                dp_to_px(ISLAND_COLLAPSED_H_V2_DP, self.scale),
            )
        };
        let compact_w = dp_to_px(248.0, self.scale);
        let is_primary = is_primary_work_area(work_area);
        let eval = evaluate_top_center_snap(
            drag_x,
            drag_y,
            wp,
            hp,
            compact_w,
            work_area,
            self.scale,
            self.snapped,
            is_primary,
        );
        let changed = eval.engaged != self.snapped;
        self.snapped = eval.engaged;
        self.snap.last_dock = Some((eval.dock_x, eval.dock_y, eval.compact_dock_x, is_primary));
        if changed && dragging {
            let target = if eval.engaged { 1.0 } else { 0.0 };
            if self.reduce_motion {
                self.snap.fade = None;
                self.snap.alpha = target;
            } else {
                self.snap.fade = Some(SnapFade {
                    from: self.snap.alpha,
                    to: target,
                    started_at: Instant::now(),
                });
                if !self.snap_fade_armed && self.visible {
                    self.win
                        .set_timer(ISLAND_SNAP_FADE_TIMER_ID, ISLAND_SNAP_TICK_MS);
                    self.snap_fade_armed = true;
                }
            }
        }
        self.pos = (eval.display_x, eval.display_y);
        self.apply_pos();
    }

    #[cfg(test)]
    pub(super) fn force_snap_slide_for_test(&mut self, to: (i32, i32)) {
        self.snapped = false;
        self.snap.slide = Some(SnapSlide {
            from: self.pos,
            to,
            started_at: Instant::now() - std::time::Duration::from_millis(200),
        });
        self.snap_anim_armed = true;
    }

    #[cfg(test)]
    pub(super) fn current_work_area(&self) -> (i32, i32, i32, i32) {
        monitor_work_area_for_window(self.win.hwnd())
    }
}

#[cfg(test)]
mod gate8_tests {
    use super::*;
    use crate::app_drag::clamp_island_pos;
    use crate::surfaces::hover_preview::HoverPreviewSurface;
    use crate::surfaces::layered_shadow::{
        content_pos_from_window, window_pos_from_content, ISLAND_SHADOW_PAD_DP,
    };
    use crate::surfaces::SharedRenderer;
    use crate::win32_sys::window_proc_nc::{
        hit_test_layered_pad, LayeredHitPad, HTCLIENT, HTTRANSPARENT,
    };

    #[test]
    fn g1_display2_three_states_and_margin_zero() {
        let display2 = (2560, -8, 4000, 2492);
        let s = 1.25;
        // (a) Saved island_y = -5 stays -5 (not pushed to 0 by legacy margin=8).
        assert_eq!(
            clamp_island_pos((Some(3000), Some(-5)), display2, s),
            (3000, -5)
        );
        // (b) Non-snap drag above top edge clamps to -8 (0px gap).
        assert_eq!(
            clamp_island_pos((Some(2600), Some(-40)), display2, s),
            (2600, -8)
        );
        // (c) Top-center dock lands at -8 + round(10 * 1.25) = +5.
        let (dx, dy, cdx) = top_center_dock(310, 45, 310, display2, s);
        assert_eq!(dy, 5);
        assert_eq!(dx, cdx);
        assert_eq!(dock_persist_coords(true, cdx, dy), (None, None));
        assert_eq!(dock_persist_coords(false, cdx, dy), (Some(cdx), Some(dy)));
    }

    #[test]
    fn g2_g3_g5_snap_lifecycle_anchor_and_layered_shadow() -> Result<(), String> {
        let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let renderer = SharedRenderer::new();
        let active = crate::state::fixture_view_state(true, false);

        // G2: hysteresis, 160ms slide, KillTimer, mid-slide cancel, 0ms reduced motion.
        let mut island = IslandSurface::new(200, 100, true, false)?;
        island.show(&active, &renderer)?;
        let work = island.current_work_area();
        let (cw, ch) = island.content_size_px();
        let dock_x = (work.0 + work.2 - cw) / 2;
        island.move_with_snap(dock_x + 10, work.1 + 12, work, true);
        assert!(island.is_snapped());
        assert_eq!(island.outer_ring_max_alpha(), Some(0));
        // Slide completes & kills timer & clears snapped.
        let persist = island.finish_drag_snap(&active, &renderer);
        assert!(!island.is_snapped());
        assert_eq!(persist, (None, None));
        island.force_snap_slide_for_test((dock_x, work.1 + 10));
        island.on_snap_anim_timer(&active, &renderer);
        assert!(!island.snap_anim_armed());
        assert!(!island.is_snapped());
        // Mid-slide cancel leaves no snapped / timer.
        island.force_snap_slide_for_test((dock_x, work.1 + 10));
        island.cancel_snap_anim();
        assert!(!island.snap_anim_armed());
        assert!(!island.snap_fade_armed());
        assert!(!island.is_snapped());
        // Reduced motion: 0ms jump, 0 timers, cleared snapped.
        island.set_reduce_motion(true, &active);
        island.move_with_snap(dock_x + 8, work.1 + 12, work, true);
        let _ = island.finish_drag_snap(&active, &renderer);
        assert!(!island.snap_anim_armed());
        assert!(!island.snap_fade_armed());
        assert!(!island.is_snapped());
        assert_eq!(island.snap_alpha(), 0.0);

        // G3: expand/collapse preserves anchor_cx (|Δcx| <= 1px) & anchor_top (Δtop == 0).
        let before_pos = island.pos();
        let (bw, _) = island.content_size_px();
        let cx_before = before_pos.0 as f64 + bw as f64 * 0.5;
        island.set_expanded(true, &active, &renderer)?;
        let after_pos = island.pos();
        let (aw, _) = island.content_size_px();
        let cx_after = after_pos.0 as f64 + aw as f64 * 0.5;
        assert!((cx_after - cx_before).abs() <= 1.0);
        assert_eq!(after_pos.1, before_pos.1);

        // G5: roundtrip visual<->window coords & HTTRANSPARENT on outer shadow ring.
        let pad = island.shadow_pad_px();
        assert_eq!(
            pad,
            crate::surfaces::layered_shadow::pad_px(ISLAND_SHADOW_PAD_DP, island.scale)
        );
        let wp = window_pos_from_content(after_pos, pad);
        assert_eq!(content_pos_from_window(wp, pad), after_pos);
        let cfg = LayeredHitPad {
            pad_px: pad,
            radius_px: crate::surfaces::island_geom::island_corner_radius_dp(
                true,
                ch as f32 / island.scale as f32,
            ) * island.scale as f32,
        };
        let rc = (100, 100, 100 + aw + pad * 2, 100 + ch + pad * 2);
        assert_eq!(hit_test_layered_pad(101, 101, rc, cfg), HTTRANSPARENT);
        assert_eq!(
            hit_test_layered_pad(100 + pad + aw / 2, 100 + pad + ch / 2, rc, cfg),
            HTCLIENT
        );

        island.hide();

        // G5: HoverPreview outer 1px ring alpha == 0.
        let mut hover = HoverPreviewSurface::new(false)?;
        hover.show_for_anchor((500, 500, 884, 668), (0, 0, 1920, 1040), &active, &renderer)?;
        assert_eq!(hover.outer_ring_max_alpha(), Some(0));
        hover.hide();
        Ok(())
    }

    #[test]
    fn island_pulse_auto_stops_and_group_fold_works() -> Result<(), String> {
        let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let renderer = SharedRenderer::new();
        let active = crate::state::fixture_view_state(true, false);
        let waiting = crate::state::fixture_view_state(true, true);
        let mut island = IslandSurface::new(200, 10, true, false)?;

        island.show(&active, &renderer)?;
        assert!(island.timer_armed());
        island.set_resizing(true, &active);
        assert!(!island.timer_armed());
        island.set_resizing(false, &active);
        assert!(island.timer_armed());

        island.render(&waiting, &renderer)?;
        assert!(!island.timer_armed());

        island.set_expanded(true, &active, &renderer)?;
        assert!(island.is_expanded());
        island.toggle_pin();
        assert!(island.is_pinned());
        island.toggle_group("Claude Code");
        assert!(island.collapsed_groups.contains("Claude Code"));
        island.render(&active, &renderer)?;
        island.hide();
        assert!(!island.timer_armed());
        assert!(!island.backing_allocated());
        Ok(())
    }

    #[test]
    fn island_magnetic_snap_engages_near_top_center() -> Result<(), String> {
        let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let mut island = IslandSurface::new(0, 0, true, false)?;
        let work = (0, 0, 1920, 1040);
        let (wp, _) = island.content_size_px();
        let center_x = (work.0 + work.2 - wp) / 2;
        let top_y = work.1 + (16.0 * island.scale).round() as i32;
        island.move_with_snap(center_x, top_y, work, true);
        assert!(island.is_snapped());
        island.move_with_snap(100, 500, work, true);
        assert!(!island.is_snapped());
        assert!((crate::surfaces::island::ISLAND_OUTER_RADIUS_DP - 20.0).abs() < f64::EPSILON);
        assert!(
            (crate::surfaces::island_geom::island_corner_radius_dp(false, 34.0) - 17.0).abs()
                < f32::EPSILON
        );
        Ok(())
    }

    #[test]
    fn bezier_easing_monotonic_endpoints() {
        assert!((ease_snap(0.0) - 0.0).abs() < 1e-4);
        assert!((ease_snap(1.0) - 1.0).abs() < 1e-4);
        assert!(ease_snap(0.5) > ease_snap(0.2));
        assert!((ease_indicator(0.0) - 0.0).abs() < 1e-4);
        assert!((ease_indicator(1.0) - 1.0).abs() < 1e-4);
    }
}
