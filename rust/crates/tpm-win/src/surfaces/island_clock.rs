#![forbid(unsafe_code)]

//! Dynamic Island `0x501` pulse / `reduce_motion` 1s elapsed timer lifecycle and show/hide.

use std::time::{Duration, Instant};

use tpm_core::presentation::clamp_island_position;

#[cfg(test)]
use super::super::layered_shadow::{pad_px as shadow_pad_px, ISLAND_SHADOW_PAD_DP};
use super::{dp_to_px, IslandSurface, SharedRenderer, ISLAND_PULSE_TIMER_ID};
use crate::render::agent_phase_anim::{now_phase_ms, PHASE_ANIM_TICK_MS};
use crate::state::ViewState;
use crate::surfaces::island_pulse_dirty::{island_elapsed_bucket, update_island_dirty_slots};
use crate::win32_sys::tray_sys::monitor_work_area_for_window;
use crate::win32_sys::window_proc_nc::set_layered_hit_pad;

impl IslandSurface {
    #[cfg(test)]
    pub const fn delta_tokens(&self) -> u64 {
        self.delta_tokens
    }

    #[cfg(test)]
    pub const fn delta_pulse_active(&self) -> bool {
        self.delta_pulse_until_ms.is_some()
    }

    #[cfg(test)]
    pub const fn is_snapped(&self) -> bool {
        self.snapped
    }

    #[cfg(test)]
    pub const fn snap_anim_armed(&self) -> bool {
        self.motion_timer_armed && self.morph.has_slide()
    }

    #[cfg(test)]
    pub const fn snap_fade_armed(&self) -> bool {
        self.motion_timer_armed && self.morph.has_fade()
    }

    #[cfg(test)]
    pub const fn motion_timer_armed(&self) -> bool {
        self.motion_timer_armed
    }

    #[cfg(test)]
    pub fn set_allow_motion_in_test(&mut self, allow: bool) {
        self.allow_motion_in_test = allow;
    }

    #[cfg(test)]
    pub const fn has_morph_anchor_cx(&self) -> bool {
        self.morph_anchor_cx.is_some()
    }

    #[cfg(test)]
    pub const fn snap_alpha(&self) -> f32 {
        self.morph.snap_alpha()
    }

    #[cfg(test)]
    pub const fn pulse_subscribed(&self) -> bool {
        self.pulse_subscribed
    }

    #[cfg(test)]
    pub fn outer_ring_max_alpha(&self) -> Option<u8> {
        self.backing.outer_ring_max_alpha()
    }

    #[cfg(test)]
    pub fn shadow_pad_px(&self) -> i32 {
        shadow_pad_px(ISLAND_SHADOW_PAD_DP, self.scale)
    }

    #[cfg(test)]
    pub const fn content_size_px(&self) -> (i32, i32) {
        self.last_content_px
    }

    #[cfg(any(test, feature = "bench-harness"))]
    pub const fn timer_armed(&self) -> bool {
        self.pulse_interval_ms > 0
    }

    #[cfg(test)]
    pub const fn pulse_interval_ms(&self) -> u32 {
        self.pulse_interval_ms
    }

    #[cfg(test)]
    pub fn set_snapshot_received_at_for_test(&mut self, t: Instant) {
        self.snapshot_received_at = t;
    }

    #[cfg(test)]
    pub fn snapshot_received_at_elapsed(&self) -> Duration {
        self.snapshot_received_at.elapsed()
    }

    #[cfg(test)]
    pub const fn backing_allocated(&self) -> bool {
        self.backing.is_allocated()
    }

    /// Atomic show: `render_inner()? -> show_no_activate() -> ensure_topmost_no_activate() -> visible = true`.
    pub fn show(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
        let prev_visible = self.visible;
        self.snapshot_received_at = Instant::now();
        self.scale = self.win.dpi_scale();
        let work = monitor_work_area_for_window(self.win.hwnd());
        let work_h_dp = ((work.3 - work.1).max(320) as f64) / self.scale.max(0.5);
        let (w_dp, h_dp) = self.target_size_dp(state, work_h_dp);
        let (wp, hp) = (dp_to_px(w_dp, self.scale), dp_to_px(h_dp, self.scale));
        self.last_content_px = (wp, hp);
        self.pos = clamp_island_position(self.pos.0, self.pos.1, wp, hp, work);
        self.apply_pos();
        self.morph
            .snap_all(self.expanded, (w_dp as f32, h_dp as f32));
        if let Err(err) = self.render_inner(state, renderer) {
            self.visible = prev_visible;
            self.pulse.set_window_visible(prev_visible);
            crate::logging::log_warn_rate_limited(
                "island",
                "show_render_err",
                Duration::from_secs(30),
                &err,
            );
            return Err(err);
        }
        self.win.show_no_activate();
        self.ensure_topmost_no_activate();
        self.visible = true;
        self.empty_frames_streak = 0;
        self.empty_since = None;
        self.skip_empty_hysteresis = false;
        self.pulse.set_window_visible(true);
        self.sync_pulse_timer(state);
        self.sync_motion_timer();
        Ok(())
    }

    /// Hide Dynamic Island, kill all timers immediately, and free backing buffers.
    pub fn hide(&mut self) {
        self.is_dragging = false;
        self.pressed = false;
        self.phase_slots.clear();
        self.last_rendered_bucket = None;
        self.cancel_morph_timers();
        self.cancel_snap_anim();
        self.morph_anchor_cx = None;
        self.empty_frames_streak = 0;
        self.empty_since = None;
        self.skip_empty_hysteresis = false;
        self.pulse.set_window_visible(false);
        if self.pulse_subscribed {
            self.pulse.unsubscribe();
            self.pulse_subscribed = false;
        }
        self.disarm_timer();
        set_layered_hit_pad(self.win.hwnd_key(), None);
        self.backing.hide_surface(&self.win, &mut self.visible);
        self.sync_motion_timer();
    }

    pub fn mark_snapshot_received(&mut self) {
        self.snapshot_received_at = Instant::now();
    }

    pub fn sync_pulse_timer(&mut self, state: &ViewState) {
        let has_pulsing = state.has_pulsing_agent();
        let needs_anim = self.visible
            && !self.reduce_motion
            && (has_pulsing || self.delta_pulse_until_ms.is_some());
        if needs_anim != self.pulse_subscribed {
            if needs_anim {
                self.pulse.subscribe();
            } else {
                self.pulse.unsubscribe();
            }
            self.pulse_subscribed = needs_anim;
        }
        let desired = if needs_anim && self.pulse.is_running() {
            PHASE_ANIM_TICK_MS
        } else if self.visible && self.reduce_motion && self.expanded && has_pulsing {
            1000
        } else {
            0
        };
        if desired > 0 && self.pulse_interval_ms != desired {
            self.win.set_timer(ISLAND_PULSE_TIMER_ID, desired);
            self.pulse_interval_ms = desired;
        } else if desired == 0 {
            self.disarm_timer();
        }
    }

    pub(super) fn disarm_timer(&mut self) {
        if self.pulse_interval_ms > 0 {
            self.win.kill_timer(ISLAND_PULSE_TIMER_ID);
            self.pulse_interval_ms = 0;
        }
    }

    #[cfg(test)]
    pub(crate) const fn last_tick_path(
        &self,
    ) -> crate::surfaces::island_pulse_dirty::IslandTickPath {
        self.last_tick_path
    }

    pub fn on_timer_tick(
        &mut self,
        now_ms: u64,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        #[cfg(test)]
        {
            self.last_tick_path = crate::surfaces::island_pulse_dirty::IslandTickPath::None;
        }
        let delta_expired = self.delta_pulse_until_ms.is_some_and(|u| now_ms >= u);
        if delta_expired {
            self.delta_pulse_until_ms = None;
            self.delta_tokens = 0;
        }
        self.sync_pulse_timer(state);
        if self.pulse_interval_ms == 0 {
            if delta_expired && self.visible {
                self.render(state, renderer)?;
                #[cfg(test)]
                {
                    self.last_tick_path =
                        crate::surfaces::island_pulse_dirty::IslandTickPath::FullRender;
                }
            }
            return Ok(());
        }
        if self.is_dragging || self.motion_timer_armed || self.morph.is_morphing() {
            return Ok(());
        }
        let tick_delta_secs = self.snapshot_received_at.elapsed().as_secs();
        let bucket_now = island_elapsed_bucket(state, tick_delta_secs);
        let bucket_changed = bucket_now != self.last_rendered_bucket;
        if self.pulse_interval_ms == 1000 {
            if bucket_changed || delta_expired {
                self.render(state, renderer)?;
                #[cfg(test)]
                {
                    self.last_tick_path =
                        crate::surfaces::island_pulse_dirty::IslandTickPath::FullRender;
                }
            }
            return Ok(());
        }
        if delta_expired
            || self.delta_pulse_until_ms.is_some()
            || (self.expanded && bucket_changed)
            || self.phase_slots.needs_full_frame()
        {
            self.render(state, renderer)?;
            #[cfg(test)]
            {
                self.last_tick_path =
                    crate::surfaces::island_pulse_dirty::IslandTickPath::FullRender;
            }
            return Ok(());
        }
        if !self.phase_slots.is_empty() {
            let phase_ms = if now_ms == 0 { now_phase_ms() } else { now_ms };
            let n = update_island_dirty_slots(self, phase_ms, renderer)?;
            #[cfg(test)]
            {
                self.last_tick_path =
                    crate::surfaces::island_pulse_dirty::IslandTickPath::DirtySlots(n);
            }
            let _ = n;
        }
        Ok(())
    }
}
