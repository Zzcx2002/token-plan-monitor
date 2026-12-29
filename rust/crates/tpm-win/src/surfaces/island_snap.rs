#![forbid(unsafe_code)]

//! Dynamic Island magnetic snap slide, indicator fade, anchor locking,
//! visibility hysteresis, DPI handling, and shared row helpers. All motion routes through `0x506`.

use std::time::{Duration, Instant};

use tpm_core::presentation::{clamp_island_position, evaluate_top_center_snap};

use super::island::{IslandSurface, ISLAND_EMPTY_HIDE_GRACE_SECS};
use super::island_geom::ISLAND_COLLAPSED_H_V2_DP;
use super::{dp_to_px, dpi_scale_from, SharedRenderer};
use crate::state::ViewState;
use crate::win32_sys::tray_sys::{monitor_dpi_for_point, monitor_work_area_for_window};

/// Legacy timer IDs kept for `R7-2` call-site compatibility; never armed by `IslandSurface`.
pub const ISLAND_SNAP_ANIM_TIMER_ID: usize = 0x504;
pub const ISLAND_SNAP_FADE_TIMER_ID: usize = 0x505;

#[path = "island_snap_helpers.rs"]
mod helpers;
pub(in crate::surfaces) use self::helpers::tone_colors;
pub(crate) use self::helpers::visible_rows_with_groups_keyed;
pub(in crate::surfaces) use self::helpers::{
    anchored_toggle_pos, dock_persist_coords, format_cache_hit_label, format_elapsed,
    has_models_row, is_primary_work_area, pill_border_color, top_center_dock, IslandSnapState,
};
#[cfg(test)]
pub(in crate::surfaces) use self::helpers::{ease_indicator, ease_snap, visible_rows_with_groups};

impl IslandSurface {
    pub fn set_reduce_motion(&mut self, reduce: bool, state: &ViewState) {
        self.reduce_motion = reduce;
        self.pulse.set_reduce_motion(reduce);
        if reduce {
            let slide_to = self.morph.slide_target();
            self.delta_pulse_until_ms = None;
            let work = monitor_work_area_for_window(self.win.hwnd());
            let work_h_dp = ((work.3 - work.1).max(320) as f64) / self.scale.max(0.5);
            let (w_dp, h_dp) = self.target_size_dp(state, work_h_dp);
            self.morph
                .snap_all(self.expanded, (w_dp as f32, h_dp as f32));
            let _ = self
                .morph
                .set_snap_alpha(if self.snapped { 1.0 } else { 0.0 }, true);
            self.morph_anchor_cx = None;
            if let Some(target) = slide_to {
                self.pos = target;
                if self.visible {
                    self.apply_pos();
                }
            }
        }
        self.sync_motion_timer();
        self.sync_pulse_timer(state);
    }

    pub fn clear_manual_hide_if_cfg_changed(&mut self, enabled: bool, show_island: bool) {
        let cur = (enabled, show_island);
        if self.last_island_cfg.is_some_and(|prev| prev != cur) {
            self.manually_hidden = false;
            self.manual_show_override = false;
        }
        self.last_island_cfg = Some(cur);
    }

    pub fn clear_manual_hide_if_cfg_changed_with_idle(
        &mut self,
        enabled: bool,
        show_island: bool,
        show_idle: bool,
    ) {
        self.clear_manual_hide_if_cfg_changed(enabled, show_island);
        if self
            .last_show_idle_cfg
            .is_some_and(|prev| prev != show_idle)
        {
            self.manually_hidden = false;
            self.manual_show_override = false;
            if !show_idle {
                self.skip_empty_hysteresis = true;
            }
        }
        self.last_show_idle_cfg = Some(show_idle);
    }

    pub fn request_immediate_idle_hide(&mut self) {
        self.skip_empty_hysteresis = true;
    }

    #[cfg(test)]
    pub fn toggle_pin(&mut self) {
        self.pinned = !self.pinned;
        if self.pinned {
            if !self.expanded {
                self.expanded = true;
                self.pending_anchor_recenter = true;
                self.morph.cancel_morph_to(true);
                self.morph_anchor_cx = None;
                self.sync_motion_timer();
            }
            self.cancel_morph_timers();
        }
        self.notify_ui_state_changed();
    }

    pub fn toggle_pin_anchored(
        &mut self,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        self.pinned = !self.pinned;
        if self.pinned && !self.expanded {
            self.set_expanded(true, state, renderer)
        } else {
            self.notify_ui_state_changed();
            self.render(state, renderer)
        }
    }

    /// Evaluate desired visibility with `~35s` / 2-consecutive-empty-frame hysteresis.
    pub fn evaluate_visibility_at(&mut self, state: &ViewState, now: Instant) -> bool {
        let skip_hysteresis = std::mem::take(&mut self.skip_empty_hysteresis);
        if !state.agent_enabled || !state.agent_show_island || self.manually_hidden {
            self.manual_show_override = false;
            self.empty_frames_streak = 0;
            self.empty_since = None;
            return false;
        }
        if !state.agents.is_empty() || state.agent_island_show_idle || self.manual_show_override {
            self.empty_frames_streak = 0;
            self.empty_since = None;
            return true;
        }
        if !self.visible {
            self.empty_frames_streak = 0;
            self.empty_since = None;
            return false;
        }
        if skip_hysteresis {
            self.empty_frames_streak = 0;
            self.empty_since = None;
            return false;
        }
        self.empty_frames_streak = self.empty_frames_streak.saturating_add(1);
        let since = *self.empty_since.get_or_insert(now);
        let expired = self.empty_frames_streak >= 2
            && now.saturating_duration_since(since)
                >= Duration::from_secs(ISLAND_EMPTY_HIDE_GRACE_SECS);
        if expired {
            self.empty_frames_streak = 0;
            self.empty_since = None;
            false
        } else {
            true
        }
    }

    /// Reconcile visibility with config watchers, hysteresis, and ghost-hidden auto-heal.
    pub fn reconcile_visibility(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        self.clear_manual_hide_if_cfg_changed_with_idle(
            state.agent_enabled,
            state.agent_show_island,
            state.agent_island_show_idle,
        );
        let want = self.evaluate_visibility_at(state, Instant::now());
        if want && (!self.visible || !self.is_os_visible()) {
            if let Err(err) = self.show(state, renderer) {
                crate::logging::log_warn_rate_limited(
                    "island",
                    "reconcile_show_err",
                    Duration::from_secs(30),
                    &err,
                );
            }
        } else if !want && self.visible {
            self.hide();
        } else if self.visible {
            if let Err(err) = self.render(state, renderer) {
                crate::logging::log_warn_rate_limited(
                    "island",
                    "reconcile_render_err",
                    Duration::from_secs(30),
                    &err,
                );
            }
        }
    }

    pub fn toggle_manual(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        if self.visible {
            self.manually_hidden = true;
            self.manual_show_override = false;
            self.hide();
        } else {
            self.manually_hidden = false;
            self.manual_show_override = true;
            if let Err(err) = self.show(state, renderer) {
                crate::logging::log_warn_rate_limited(
                    "island",
                    "toggle_manual_show_err",
                    Duration::from_secs(30),
                    &err,
                );
            }
        }
    }

    pub fn on_dpi_changed(&mut self, dpi: u32, state: &ViewState, renderer: &SharedRenderer) {
        if dpi >= 48 {
            self.scale = dpi_scale_from(dpi);
        }
        if !self.visible {
            return;
        }
        let work = monitor_work_area_for_window(self.win.hwnd());
        let work_h_dp = ((work.3 - work.1).max(320) as f64) / self.scale.max(0.5);
        let (w_dp, h_dp) = self.target_size_dp(state, work_h_dp);
        let (wp, hp) = (dp_to_px(w_dp, self.scale), dp_to_px(h_dp, self.scale));
        self.last_content_px = (wp, hp);
        self.pos = clamp_island_position(self.pos.0, self.pos.1, wp, hp, work);
        self.apply_pos();
        if let Err(err) = self.render(state, renderer) {
            crate::logging::log_warn_rate_limited(
                "island",
                "dpi_render_err",
                Duration::from_secs(30),
                &err,
            );
        }
        self.ensure_topmost_no_activate();
    }

    pub fn cancel_snap_anim(&mut self) {
        self.morph.cancel_snap();
        self.snapped = false;
        self.snap_redraw_pending = false;
        self.sync_motion_timer();
    }

    #[allow(dead_code)]
    pub fn take_snap_redraw_pending(&mut self) -> bool {
        let p = self.snap_redraw_pending;
        self.snap_redraw_pending = false;
        p
    }

    pub(super) fn set_snap_fade(
        &mut self,
        target: f32,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) {
        let instant = self.motion_bypass() || !self.visible;
        let snapped_now = self.morph.set_snap_alpha(target, instant);
        self.sync_motion_timer();
        if snapped_now && self.visible {
            if let Err(err) = self.render(state, renderer) {
                crate::logging::log_warn_rate_limited(
                    "island",
                    "snap_fade_render_err",
                    Duration::from_secs(30),
                    &err,
                );
            }
        }
    }

    pub(super) fn start_dock_slide(
        &mut self,
        to: (i32, i32),
        state: &ViewState,
        renderer: &SharedRenderer,
    ) {
        self.start_dock_slide_with_vel(to, (0.0, 0.0), state, renderer);
    }

    pub(super) fn start_dock_slide_with_vel(
        &mut self,
        to: (i32, i32),
        vel_px_s: (f32, f32),
        state: &ViewState,
        renderer: &SharedRenderer,
    ) {
        self.snapped = false;
        let instant = self.motion_bypass() || !self.visible || self.pos == to;
        self.morph
            .start_slide_with_vel(self.pos, to, vel_px_s, instant);
        if instant {
            self.pos = to;
            if self.visible {
                self.apply_pos();
            }
            self.set_snap_fade(0.0, state, renderer);
            return;
        }
        let _ = self.morph.set_snap_alpha(0.0, false);
        self.sync_motion_timer();
    }

    #[cfg(test)]
    pub fn on_snap_anim_timer(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        self.on_motion_timer(state, renderer);
    }

    #[allow(dead_code)]
    pub fn finish_drag_snap(
        &mut self,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> (Option<i32>, Option<i32>) {
        self.finish_drag_snap_with_vel((0.0, 0.0), state, renderer)
    }

    pub fn finish_drag_snap_with_vel(
        &mut self,
        vel_px_s: (f32, f32),
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> (Option<i32>, Option<i32>) {
        self.is_dragging = false;
        self.pressed = false;
        let work = monitor_work_area_for_window(self.win.hwnd());
        let (w, h) = (self.last_content_px.0.max(1), self.last_content_px.1.max(1));
        if self.snapped {
            let (dx, dy, cdx, is_primary) = self.snap.last_dock.unwrap_or_else(|| {
                let (dx, dy, cdx) =
                    top_center_dock(w, h, dp_to_px(248.0, self.scale), work, self.scale);
                (dx, dy, cdx, is_primary_work_area(work))
            });
            self.start_dock_slide_with_vel((dx, dy), vel_px_s, state, renderer);
            dock_persist_coords(is_primary, cdx, dy)
        } else {
            let vel_mag = (vel_px_s.0 * vel_px_s.0 + vel_px_s.1 * vel_px_s.1).sqrt();
            if !self.motion_bypass() && vel_mag.is_finite() && vel_mag > 60.0 {
                let (fx, fy) = super::island::project_flick_delta_px(vel_px_s);
                let proj_x = self.pos.0 + fx.round() as i32;
                let proj_y = self.pos.1 + fy.round() as i32;
                let is_primary = is_primary_work_area(work);
                let eval = evaluate_top_center_snap(
                    proj_x,
                    proj_y,
                    w,
                    h,
                    dp_to_px(248.0, self.scale),
                    work,
                    self.scale,
                    false,
                    is_primary,
                );
                if eval.engaged {
                    self.snap.last_dock =
                        Some((eval.dock_x, eval.dock_y, eval.compact_dock_x, is_primary));
                    self.start_dock_slide_with_vel(
                        (eval.dock_x, eval.dock_y),
                        vel_px_s,
                        state,
                        renderer,
                    );
                    return dock_persist_coords(is_primary, eval.compact_dock_x, eval.dock_y);
                }
                let (cx, cy, _, _, _) = tpm_core::presentation::resolve_dropped_position(
                    proj_x, proj_y, w, h, w, h, work, false,
                );
                self.start_dock_slide_with_vel((cx, cy), vel_px_s, state, renderer);
                return (Some(cx), Some(cy));
            }
            let (cx, cy, _, _, _) = tpm_core::presentation::resolve_dropped_position(
                self.pos.0, self.pos.1, w, h, w, h, work, false,
            );
            self.pos = (cx, cy);
            if self.visible {
                self.apply_pos();
            }
            self.set_snap_fade(0.0, state, renderer);
            (Some(self.pos.0), Some(self.pos.1))
        }
    }

    pub fn dock_to_top_center(
        &mut self,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> (Option<i32>, Option<i32>) {
        let work = monitor_work_area_for_window(self.win.hwnd());
        let (w, h) = self.last_content_px;
        let (dx, dy, cdx) = top_center_dock(w, h, dp_to_px(248.0, self.scale), work, self.scale);
        let is_primary = is_primary_work_area(work);
        self.start_dock_slide((dx, dy), state, renderer);
        dock_persist_coords(is_primary, cdx, dy)
    }

    pub fn move_with_snap(
        &mut self,
        drag_x: i32,
        drag_y: i32,
        work_area: (i32, i32, i32, i32),
        dragging: bool,
    ) {
        let next_scale = dpi_scale_from(monitor_dpi_for_point(drag_x, drag_y));
        if (next_scale - self.scale).abs() > 0.01 && self.scale > 0.0 {
            let ratio = next_scale / self.scale;
            self.scale = next_scale;
            self.last_content_px = (
                ((self.last_content_px.0 as f64) * ratio).round().max(1.0) as i32,
                ((self.last_content_px.1 as f64) * ratio).round().max(1.0) as i32,
            );
        }
        let (wp, hp) = if self.last_content_px.0 > 0 && self.last_content_px.1 > 0 {
            self.last_content_px
        } else {
            (
                dp_to_px(248.0, self.scale),
                dp_to_px(ISLAND_COLLAPSED_H_V2_DP, self.scale),
            )
        };
        let is_primary = is_primary_work_area(work_area);
        let eval = evaluate_top_center_snap(
            drag_x,
            drag_y,
            wp,
            hp,
            dp_to_px(248.0, self.scale),
            work_area,
            self.scale,
            self.snapped,
            is_primary,
        );
        let changed = eval.engaged != self.snapped;
        self.snapped = eval.engaged;
        self.snap.last_dock = Some((eval.dock_x, eval.dock_y, eval.compact_dock_x, is_primary));
        if changed && dragging {
            if self
                .morph
                .set_snap_alpha(if eval.engaged { 1.0 } else { 0.0 }, self.motion_bypass())
            {
                self.snap_redraw_pending = true;
            }
            self.sync_motion_timer();
        }
        self.pos = if !eval.engaged && !dragging {
            clamp_island_position(eval.display_x, eval.display_y, wp, hp, work_area)
        } else {
            (eval.display_x, eval.display_y)
        };
        if self.visible || dragging {
            self.apply_pos();
        }
    }

    #[allow(dead_code)]
    pub fn move_with_snap_rendered(
        &mut self,
        drag_x: i32,
        drag_y: i32,
        work_area: (i32, i32, i32, i32),
        dragging: bool,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) {
        self.move_with_snap(drag_x, drag_y, work_area, dragging);
        if self.take_snap_redraw_pending() && self.visible {
            if let Err(err) = self.render(state, renderer) {
                crate::logging::log_warn_rate_limited(
                    "island",
                    "snap_move_render_err",
                    Duration::from_secs(30),
                    &err,
                );
            }
        }
    }

    #[cfg(test)]
    pub(super) fn force_snap_slide_for_test(&mut self, to: (i32, i32)) {
        self.snapped = false;
        self.morph.start_slide(self.pos, to, false);
        for _ in 0..3 {
            let _ = self.morph.step(0.05);
        }
        self.motion_timer_armed = true;
        self.last_motion_tick = Some(Instant::now() - Duration::from_millis(25));
    }

    #[cfg(test)]
    pub(crate) fn current_work_area(&self) -> (i32, i32, i32, i32) {
        monitor_work_area_for_window(self.win.hwnd())
    }
}

#[cfg(test)]
#[path = "island_snap_tests.rs"]
mod gate8_tests;
