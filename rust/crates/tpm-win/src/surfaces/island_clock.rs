#![forbid(unsafe_code)]

//! Dynamic Island `0x501` pulse / `reduce_motion` 1s elapsed timer lifecycle (`<= 80 LOC`).

use std::time::Instant;

use super::{IslandSurface, SharedRenderer, ISLAND_PULSE_TIMER_ID};
use crate::render::agent_phase_anim::{now_phase_ms, PHASE_ANIM_TICK_MS};
use crate::state::ViewState;
use crate::surfaces::island_pulse_dirty::{island_elapsed_bucket, update_island_dirty_slots};

impl IslandSurface {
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
