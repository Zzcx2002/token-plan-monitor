#![forbid(unsafe_code)]

//! Main Window `0x3044` adaptive animation timer (moved from `action_types.rs` for `<= 600 LOC`)
//! and `0x3046` (`30ms / 32Hz`) dirty-rect micro-icon phase timer (`D-53` mutex, no `validate_full`).

use crate::main_window::MainWindowSurface;
use crate::render::agent_phase_anim::{
    now_phase_ms, render_slot_into_dib, slot_intersects_overlay, MAX_MAIN_PHASE_SLOTS,
    PHASE_ANIM_TICK_MS,
};
use crate::state::ViewState;
use crate::state_m3::{has_active_overview_agent, MainTab};
use crate::surfaces::SharedRenderer;

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_and_record_overview_phase(
    pm: &mut tiny_skia::PixmapMut<'_>,
    phase: crate::state::AgentPhase,
    cx_px: f32,
    cy_px: f32,
    size_dp: f32,
    scale: f32,
    use_compact_wc: bool,
    left_clamp_px: i32,
    right_clamp_px: i32,
    is_dark: bool,
    palette: &tpm_core::presentation::SemanticPalette,
) {
    use crate::render::agent_phase_anim::{
        build_phase_slot_mode, draw_agent_phase_icon, main_frame_reduce_motion,
        main_frame_snapshot_mode, main_panel_grad, phase_anim_kind_for,
        phase_color_mode_for_palette, record_main_phase_slot, SlotBgSpec,
    };
    let (reduced, snap) = (main_frame_reduce_motion(), main_frame_snapshot_mode());
    let bg_card = crate::render::canvas::hex_color(palette.card, 255);
    draw_agent_phase_icon(
        pm,
        phase,
        cx_px,
        cy_px,
        size_dp,
        scale,
        use_compact_wc,
        reduced,
        snap,
        bg_card,
        palette,
    );
    if !reduced && !snap && phase.is_pulsing() {
        if let (Some(k), Some(g)) = (
            phase_anim_kind_for(phase, use_compact_wc),
            main_panel_grad(),
        ) {
            let bg = SlotBgSpec::VerticalGrad {
                top_rgb: g.top_rgb,
                bot_rgb: g.bot_rgb,
                y0_px: g.y0_px,
                y1_px: g.y1_px,
                clip_x0: 0,
                clip_w: 0,
                clip_rad_q4: 0,
            };
            let _ = is_dark;
            let clamp = [left_clamp_px, g.vp_top_px, right_clamp_px, g.vp_bot_px];
            record_main_phase_slot(build_phase_slot_mode(
                k,
                cx_px,
                cy_px,
                size_dp,
                scale,
                phase_color_mode_for_palette(palette),
                bg,
                clamp,
                g.surf_px,
            ));
        }
    }
}

impl MainWindowSurface {
    pub fn mark_snapshot_received(&mut self) {
        self.snapshot_received_at = std::time::Instant::now();
    }
    #[cfg(test)]
    pub const fn agent_clock_armed(&self) -> bool {
        self.agent_clock_armed
    }
    pub(crate) fn kill_agent_clock_timer(&mut self) {
        if self.agent_clock_armed {
            self.win
                .kill_timer(crate::main_window::MAIN_AGENT_CLOCK_TIMER_ID);
            self.agent_clock_armed = false;
        }
    }
    pub(crate) fn sync_agent_clock_timer(&mut self, state: &ViewState) {
        let need = self.visible
            && self.active_tab == MainTab::Overview
            && !self.anim.reduce_motion()
            && has_active_overview_agent(state);
        if need && !self.agent_clock_armed {
            self.win
                .set_timer(crate::main_window::MAIN_AGENT_CLOCK_TIMER_ID, 1000);
            self.agent_clock_armed = true;
        } else if !need {
            self.kill_agent_clock_timer();
        }
    }
    pub fn on_agent_clock_timer(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        self.sync_agent_clock_timer(state);
        if self.agent_clock_armed && self.visible && self.active_tab == MainTab::Overview {
            let _ = self.render(state, renderer);
        }
    }
    #[cfg(test)]
    pub(crate) const fn anim_backed_off(&self) -> bool {
        self.anim_backed_off
    }

    pub(crate) fn note_anim_render_ms(&mut self, render_ms: f64) {
        if render_ms > 13.0 {
            self.slow_anim_frames = self.slow_anim_frames.saturating_add(1);
            if self.slow_anim_frames >= 2 {
                self.anim_backed_off = true;
            }
        } else {
            self.slow_anim_frames = 0;
        }
    }

    pub(super) fn kill_anim_timer(&mut self) {
        self.win.kill_timer(crate::main_window::MAIN_ANIM_TIMER_ID);
        self.anim.set_timer_state(false, 0);
        self.last_anim_tick = None;
        self.slow_anim_frames = 0;
        self.anim_backed_off = false;
    }

    pub(super) fn sync_anim_timer(&mut self, scale: f32) {
        if !self.visible || self.should_snap_instant() {
            if self.anim.timer_armed() {
                self.kill_anim_timer();
            } else {
                self.last_anim_tick = None;
                self.slow_anim_frames = 0;
                self.anim_backed_off = false;
            }
            return;
        }
        let base_ms = if self.anim_backed_off {
            30
        } else {
            crate::main_window::anim::anim_timer_period_ms(scale) as u16
        };
        let other_active = self.anim.is_active()
            || self.scroll_anim.is_active()
            || self.quota_anim.is_active()
            || self.overlay_anim.is_active()
            || self.settings.is_shake_active()
            || self.settings.has_active_hookup_anim();
        let period = if other_active {
            Some(base_ms)
        } else {
            self.sidebar.desired_timer_period_ms(base_ms)
        };
        let Some(period) = period else {
            if self.anim.timer_armed() {
                self.kill_anim_timer();
            } else {
                self.last_anim_tick = None;
                self.slow_anim_frames = 0;
                self.anim_backed_off = false;
            }
            return;
        };
        if !self.anim.timer_armed() || self.anim.timer_period_ms() != u32::from(period) {
            self.win
                .set_timer(crate::main_window::MAIN_ANIM_TIMER_ID, u32::from(period));
            self.anim.set_timer_state(true, u32::from(period));
            self.last_anim_tick = Some(std::time::Instant::now());
        }
    }

    /// Unified animation tick for `MAIN_ANIM_TIMER_ID (0x3044)`.
    pub fn on_anim_timer(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        if !self.visible || self.should_snap_instant() {
            self.anim.snap_all();
            self.sidebar.snap_all();
            self.kill_anim_timer();
            return;
        }
        let now = std::time::Instant::now();
        let raw_elapsed = self
            .last_anim_tick
            .map_or(std::time::Duration::from_millis(15), |prev| {
                now.saturating_duration_since(prev)
            });
        let raw_dt_ms = raw_elapsed.as_millis().min(u32::MAX as u128) as u32;
        let dt_s = raw_elapsed.as_secs_f32().clamp(0.001, 0.05);
        self.last_anim_tick = Some(now);
        let a_active = self.anim.step(dt_s);
        let sb_active = self.sidebar.step(dt_s, raw_dt_ms);
        let max_scroll = (self.content_h - self.viewport_h()).max(0.0);
        let allow_rb = !matches!(self.active_tab, MainTab::Settings | MainTab::Hookup);
        let sc_active = self.scroll_anim.step(dt_s, max_scroll, allow_rb);
        if (sc_active || self.scroll_y != self.scroll_anim.value()) && !self.scroll_dragging {
            self.scroll_y = self.scroll_anim.value();
        }
        let q_active = self.quota_anim.step(dt_s);
        let ov_active = self.overlay_anim.step(dt_s);
        let hk_active = self.settings.step_hookup_anim(dt_s);
        if !a_active
            && !sb_active
            && !sc_active
            && !q_active
            && !ov_active
            && !hk_active
            && !self.settings.is_shake_active()
            && !self.settings.has_active_hookup_anim()
        {
            self.anim.snap_all();
            self.kill_anim_timer();
        }
        let t0 = std::time::Instant::now();
        let _ = self.render(state, renderer);
        if self.anim.timer_armed() {
            self.note_anim_render_ms(t0.elapsed().as_secs_f64() * 1000.0);
            if self.anim_backed_off && self.anim.timer_period_ms() != 30 {
                self.sync_anim_timer(self.win.dpi_scale().max(0.5) as f32);
            }
        }
    }

    /// Update `reduce_motion` preference dynamically (`MotionSettingChanged`).
    pub fn set_reduce_motion(&mut self, reduce: bool) {
        self.anim.set_reduce_motion(reduce);
        self.settings.prefers_reduced_motion = reduce;
        if reduce {
            self.sidebar.snap_all();
            self.scroll_anim.snap(
                self.scroll_y
                    .clamp(0.0, (self.content_h - self.viewport_h()).max(0.0)),
            );
            self.scroll_y = self.scroll_anim.value();
            self.quota_anim.snap_all();
            self.overlay_anim.snap_all();
            self.settings.hookup_dropdown_anim = None;
            self.settings.hookup_success_pulse_at = None;
            self.kill_agent_clock_timer();
            self.kill_agent_phase_timer();
            self.kill_anim_timer();
        }
    }

    #[cfg(test)]
    pub const fn agent_phase_armed(&self) -> bool {
        self.agent_phase_armed
    }

    #[cfg(test)]
    pub(crate) fn phase_slots_len(&self) -> usize {
        self.phase_slots.len()
    }

    #[cfg(test)]
    pub(crate) fn last_overlay_rects_slice(&self) -> &[[i32; 4]] {
        &self.last_overlay_rects_px[..self.last_overlay_rects_len as usize]
    }

    pub(crate) fn kill_agent_phase_timer(&mut self) {
        if self.agent_phase_armed {
            self.win
                .kill_timer(crate::main_window::MAIN_AGENT_PHASE_TIMER_ID);
            self.agent_phase_armed = false;
        }
    }

    pub(crate) fn sync_agent_phase_timer(&mut self, state: &ViewState) {
        let need = self.visible
            && self.active_tab == MainTab::Overview
            && !self.anim.reduce_motion()
            && !self.is_resizing
            && !self.scroll_dragging
            && !self.phase_slots.is_empty()
            && has_active_overview_agent(state);
        if need && !self.agent_phase_armed {
            self.win.set_timer(
                crate::main_window::MAIN_AGENT_PHASE_TIMER_ID,
                PHASE_ANIM_TICK_MS,
            );
            self.agent_phase_armed = true;
        } else if !need {
            self.kill_agent_phase_timer();
        }
    }

    pub fn on_enter_size_move(&mut self) {
        self.is_resizing = true;
        self.hover_pos = None;
        self.scroll_anim.snap(self.scroll_y);
        self.kill_agent_phase_timer();
        self.overlay_anim.clear_select_cache();
        self.close_any_dropdown();
    }

    #[cfg(test)]
    pub(crate) fn set_test_overlay_covering_phase_slots(&mut self) {
        if let Some(s) = self.phase_slots.iter().next() {
            let pad = (crate::main_window::overlay::OVERLAY_SHADOW_PAD_DP
                * self.win.dpi_scale().max(0.5) as f32)
                .ceil() as i32;
            let (mut x0, mut y0) = (i32::from(s.rect_x), i32::from(s.rect_y));
            let (mut x1, mut y1) = (x0 + i32::from(s.rect_w), y0 + i32::from(s.rect_h));
            for slot in self.phase_slots.iter().skip(1) {
                x0 = x0.min(i32::from(slot.rect_x));
                y0 = y0.min(i32::from(slot.rect_y));
                x1 = x1.max(i32::from(slot.rect_x) + i32::from(slot.rect_w));
                y1 = y1.max(i32::from(slot.rect_y) + i32::from(slot.rect_h));
            }
            self.last_overlay_rects_px[0] = [
                x0.saturating_sub(pad),
                y0.saturating_sub(pad),
                x1.saturating_add(pad),
                y1.saturating_add(pad),
            ];
            self.last_overlay_rects_len = 1;
        }
    }

    #[cfg(test)]
    pub(crate) fn win_dpi_scale_for_test(&self) -> f32 {
        self.win.dpi_scale().max(0.5) as f32
    }

    #[cfg(test)]
    pub(crate) fn dib_bytes_snapshot(&mut self) -> Vec<u8> {
        self.backing
            .dib_mut()
            .map_or_else(Vec::new, |d| d.pixels().to_vec())
    }

    /// Dirty-rect `0x3046` micro-icon pulse tick (`+0 GDI`, no `validate_full`).
    /// Skips while `0x3044` is active, resizing, or scroll-dragging.
    pub fn on_agent_phase_timer(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        let _ = self.tick_agent_phase_dirty(state, renderer);
    }

    pub(crate) fn tick_agent_phase_dirty(
        &mut self,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> usize {
        if !self.visible
            || self.active_tab != MainTab::Overview
            || self.anim.reduce_motion()
            || !has_active_overview_agent(state)
        {
            self.kill_agent_phase_timer();
            return 0;
        }
        if self.anim.timer_armed() || self.is_resizing || self.scroll_dragging {
            return 0;
        }
        if self.phase_slots.needs_full_frame() {
            let _ = self.render(state, renderer);
            return 0;
        }
        if self.phase_slots.is_empty() {
            self.kill_agent_phase_timer();
            return 0;
        }
        let overlays = &self.last_overlay_rects_px[..self.last_overlay_rects_len as usize];
        let now_ms = now_phase_ms();
        let Some(dib) = self.backing.dib_mut() else {
            return 0;
        };
        let Ok(mut micro) = renderer.phase_micro_buf.try_borrow_mut() else {
            return 0;
        };
        dib.gdi_flush();
        let mut blits = [(0u32, 0u32, 0u32, 0u32); MAX_MAIN_PHASE_SLOTS];
        let mut blit_n = 0usize;
        for slot in self.phase_slots.iter() {
            if slot_intersects_overlay(slot, overlays) {
                continue;
            }
            if render_slot_into_dib(dib, &mut micro, slot, now_ms, false) && blit_n < blits.len() {
                blits[blit_n] = (
                    u32::from(slot.rect_x),
                    u32::from(slot.rect_y),
                    u32::from(slot.rect_w),
                    u32::from(slot.rect_h),
                );
                blit_n += 1;
            }
        }
        drop(micro);
        if blit_n > 0 {
            if let Some(dc) = self.win.get_dc() {
                for &(x, y, w, h) in &blits[..blit_n] {
                    let _ = dib.blit_rect_to(dc, x, y, w, h);
                }
                self.win.release_dc(dc);
            }
        }
        blit_n
    }
}
