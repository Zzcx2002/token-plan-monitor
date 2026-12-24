#![forbid(unsafe_code)]

//! Agent Dynamic Island (`WS_EX_LAYERED` + `UpdateLayeredWindow(ULW_ALPHA)`).
//! `SharedPulseClock` locked to `125 ms (8 Hz)` auto-stops (`KillTimer`) whenever
//! hidden, idle, waiting-only, resizing, or reduced motion.
//! Supports `180ms` hover-expand / `260ms` leave-collapse morph timers, pin button,
//! parent-child group folding, live elapsed ticking, and monitor-aware work-area clamping.

use std::collections::BTreeSet;
use std::time::Instant;

use tpm_core::presentation::{
    clamp_island_position, resolve_palette, SharedPulseClock, PULSE_INTERVAL_MS,
};

#[cfg(test)]
pub use super::island_geom::ISLAND_OUTER_RADIUS_DP;
use super::island_geom::{island_hit_pad, ISLAND_COLLAPSED_H_V2_DP};
use super::island_render::render_island_frame;
use super::island_snap::IslandSnapState;
pub use super::island_snap::{ISLAND_SNAP_ANIM_TIMER_ID, ISLAND_SNAP_FADE_TIMER_ID};
use super::layered_shadow::{
    content_hit_pt, pad_px as shadow_pad_px, window_pos_from_content, ISLAND_SHADOW_PAD_DP,
};
use super::{dp_to_px, hex_rgb, SharedRenderer, SurfaceBacking};
use crate::state::ViewState;
use crate::win32_sys::tray_sys::monitor_work_area_for_window;
use crate::win32_sys::window::{Win32Window, WindowSpec};
use crate::win32_sys::window_proc_nc::set_layered_hit_pad;

pub const ISLAND_PULSE_TIMER_ID: usize = 0x501;
pub const ISLAND_EXPAND_TIMER_ID: usize = 0x502;
pub const ISLAND_COLLAPSE_TIMER_ID: usize = 0x503;
pub const ISLAND_EXPAND_DELAY_MS: u32 = 180;
pub const ISLAND_COLLAPSE_DELAY_MS: u32 = 260;
pub const ISLAND_DELTA_PULSE_MS: u64 = 2400;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum IslandHitAction {
    ToggleExpand,
    TogglePin,
    ToggleGroup(String),
    FooterViewAll,
}

pub struct IslandSurface {
    pub(super) win: Win32Window,
    backing: SurfaceBacking,
    pub(super) visible: bool,
    manually_hidden: bool,
    last_island_cfg: Option<(bool, bool)>,
    pub(super) expanded: bool,
    pub(super) pinned: bool,
    pub(super) snapped: bool,
    pub(super) snap: IslandSnapState,
    pub(super) snap_anim_armed: bool,
    pub(super) snap_fade_armed: bool,
    pub(super) pos: (i32, i32),
    pub(super) last_content_px: (i32, i32),
    pub(super) scale: f64,
    pulse: SharedPulseClock,
    pub(super) reduce_motion: bool,
    last_total_tokens: Option<u64>,
    delta_tokens: u64,
    delta_pulse_until_ms: Option<u64>,
    timer_armed: bool,
    pub(super) expand_timer_armed: bool,
    pub(super) collapse_timer_armed: bool,
    pub(super) collapsed_groups: BTreeSet<String>,
    row_hits: Vec<(f64, f64, String)>,
    pin_hit: (f64, f64, f64, f64),
    footer_hit: Option<(f64, f64)>,
    shown_at: Instant,
}

impl IslandSurface {
    #[inline(never)]
    pub fn new(x: i32, y: i32, is_dark: bool, reduce_motion: bool) -> Result<Self, String> {
        let pal = resolve_palette(is_dark);
        let win = Win32Window::create(&WindowSpec {
            title: "TPM Dynamic Island",
            x,
            y,
            width: 240,
            height: ISLAND_COLLAPSED_H_V2_DP as i32,
            layered: true,
            tool_window: true,
            resizable: false,
            is_dark,
            surface_rgb: hex_rgb(pal.island_surface),
            border_rgb: hex_rgb(pal.island_border),
            small_round: false,
        })?;
        win.set_topmost(true);
        let scale = win.dpi_scale();
        let mut pulse = SharedPulseClock::new();
        pulse.set_reduce_motion(reduce_motion);
        pulse.set_window_visible(false);
        Ok(Self {
            win,
            backing: SurfaceBacking::new(),
            visible: false,
            manually_hidden: false,
            last_island_cfg: None,
            expanded: false,
            pinned: false,
            snapped: false,
            snap: IslandSnapState::default(),
            snap_anim_armed: false,
            snap_fade_armed: false,
            pos: (x, y),
            last_content_px: (
                dp_to_px(248.0, scale),
                dp_to_px(ISLAND_COLLAPSED_H_V2_DP, scale),
            ),
            scale,
            pulse,
            reduce_motion,
            last_total_tokens: None,
            delta_tokens: 0,
            delta_pulse_until_ms: None,
            timer_armed: false,
            expand_timer_armed: false,
            collapse_timer_armed: false,
            collapsed_groups: BTreeSet::new(),
            row_hits: Vec::new(),
            pin_hit: (0.0, 0.0, 0.0, 0.0),
            footer_hit: None,
            shown_at: Instant::now(),
        })
    }

    pub fn hwnd_key(&self) -> usize {
        self.win.hwnd_key()
    }

    pub const fn is_visible(&self) -> bool {
        self.visible
    }

    pub const fn is_manually_hidden(&self) -> bool {
        self.manually_hidden
    }

    pub fn set_manually_hidden(&mut self, hidden: bool) {
        self.manually_hidden = hidden;
    }

    pub fn set_reduce_motion(&mut self, reduce: bool, state: &ViewState) {
        self.reduce_motion = reduce;
        self.pulse.set_reduce_motion(reduce);
        if reduce {
            self.delta_pulse_until_ms = None;
        }
        self.sync_pulse_timer(state);
    }

    /// Clear `manually_hidden` only when `(agent_enabled, agent_show_island)` changes.
    pub fn clear_manual_hide_if_cfg_changed(&mut self, enabled: bool, show_island: bool) {
        let cur = (enabled, show_island);
        if self.last_island_cfg.is_some_and(|prev| prev != cur) {
            self.manually_hidden = false;
        }
        self.last_island_cfg = Some(cur);
    }

    /// Manual show/hide toggle shared by tray menu & desktop card footer.
    pub fn toggle_manual(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        if self.visible {
            self.manually_hidden = true;
            self.hide();
        } else {
            self.manually_hidden = false;
            let _ = self.show(state, renderer);
        }
    }

    pub const fn is_expanded(&self) -> bool {
        self.expanded
    }

    pub const fn is_pinned_pub(&self) -> bool {
        self.pinned
    }

    #[cfg(test)]
    pub const fn is_pinned(&self) -> bool {
        self.pinned
    }

    #[cfg(test)]
    pub const fn delta_tokens(&self) -> u64 {
        self.delta_tokens
    }

    #[cfg(test)]
    pub const fn delta_pulse_active(&self) -> bool {
        self.delta_pulse_until_ms.is_some()
    }

    /// Observe live total tokens for the `2.4s` `+Δ` pulse (instant update if reduced motion).
    /// Returns `true` when `delta_tokens` changed (so caller renders even under `reduce_motion`).
    pub fn note_tokens(&mut self, total: u64, now_ms: u64, state: &ViewState) -> bool {
        let mut changed = false;
        if let Some(prev) = self.last_total_tokens {
            if total > prev {
                self.delta_tokens = total - prev;
                changed = true;
                if self.reduce_motion {
                    self.delta_pulse_until_ms = None;
                } else {
                    self.delta_pulse_until_ms = Some(now_ms.saturating_add(ISLAND_DELTA_PULSE_MS));
                }
            }
        }
        self.last_total_tokens = Some(total);
        self.sync_pulse_timer(state);
        changed
    }

    pub fn restore_ui_state(&mut self, pinned: bool, expanded: bool) {
        self.pinned = pinned;
        self.expanded = pinned || expanded;
    }

    #[cfg(test)]
    pub const fn is_snapped(&self) -> bool {
        self.snapped
    }

    #[cfg(test)]
    pub const fn snap_anim_armed(&self) -> bool {
        self.snap_anim_armed
    }

    #[cfg(test)]
    pub const fn snap_fade_armed(&self) -> bool {
        self.snap_fade_armed
    }

    #[cfg(test)]
    pub fn snap_alpha(&self) -> f32 {
        self.snap.alpha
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
        self.timer_armed
    }

    #[cfg(test)]
    pub const fn backing_allocated(&self) -> bool {
        self.backing.is_allocated()
    }

    pub fn set_expanded(
        &mut self,
        expanded: bool,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        self.cancel_morph_timers();
        self.cancel_snap_anim();
        self.apply_anchored_expand(expanded, state);
        self.render(state, renderer)
    }

    pub fn toggle_pin(&mut self) {
        self.pinned = !self.pinned;
        if self.pinned {
            self.expanded = true;
            self.cancel_morph_timers();
        }
    }

    pub fn hit_test_click(&self, x_px: i32, y_px: i32) -> IslandHitAction {
        if !self.expanded {
            return IslandHitAction::ToggleExpand;
        }
        let pad = shadow_pad_px(ISLAND_SHADOW_PAD_DP, self.scale);
        let (cx, cy) = content_hit_pt((x_px, y_px), pad);
        super::island_geom::island_hit_test_dp(
            self.expanded,
            cx as f64 / self.scale,
            cy as f64 / self.scale,
            self.pin_hit,
            self.footer_hit,
            &self.row_hits,
        )
    }

    pub fn toggle_group(&mut self, key: &str) {
        if !self.collapsed_groups.remove(key) {
            self.collapsed_groups.insert(key.to_string());
        }
    }

    pub fn set_resizing(&mut self, resizing: bool, state: &ViewState) {
        self.pulse.set_resizing(resizing);
        self.sync_pulse_timer(state);
    }

    pub fn show(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
        self.visible = true;
        self.shown_at = Instant::now();
        self.scale = self.win.dpi_scale();
        let work = monitor_work_area_for_window(self.win.hwnd());
        let (w_dp, h_dp) = self.target_size_dp(
            state,
            ((work.3 - work.1).max(320) as f64) / self.scale.max(0.5),
        );
        let wp = dp_to_px(w_dp, self.scale);
        let hp = dp_to_px(h_dp, self.scale);
        self.last_content_px = (wp, hp);
        self.pos = clamp_island_position(self.pos.0, self.pos.1, wp, hp, work);
        self.apply_pos();
        self.pulse.set_window_visible(true);
        self.render(state, renderer)?;
        self.win.show_no_activate();
        self.sync_pulse_timer(state);
        Ok(())
    }

    /// Hide Dynamic Island, kill timers immediately, and free backing buffers.
    pub fn hide(&mut self) {
        self.cancel_morph_timers();
        self.cancel_snap_anim();
        self.pulse.set_window_visible(false);
        self.disarm_timer();
        set_layered_hit_pad(self.win.hwnd_key(), None);
        self.backing.hide_surface(&self.win, &mut self.visible);
    }

    pub fn sync_pulse_timer(&mut self, state: &ViewState) {
        let needs_pulse =
            self.visible && (state.has_pulsing_agent() || self.delta_pulse_until_ms.is_some());
        if needs_pulse && !self.pulse.is_running() {
            self.pulse.subscribe();
        } else if !needs_pulse {
            self.pulse.unsubscribe();
        }
        if needs_pulse && self.pulse.is_running() {
            if !self.timer_armed {
                self.win
                    .set_timer(ISLAND_PULSE_TIMER_ID, PULSE_INTERVAL_MS as u32);
                self.timer_armed = true;
            }
        } else {
            self.disarm_timer();
        }
    }

    fn disarm_timer(&mut self) {
        if self.timer_armed {
            self.win.kill_timer(ISLAND_PULSE_TIMER_ID);
            self.timer_armed = false;
        }
    }

    pub fn on_timer_tick(
        &mut self,
        now_ms: u64,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        let mut delta_expired = false;
        if let Some(until) = self.delta_pulse_until_ms {
            if now_ms >= until {
                self.delta_pulse_until_ms = None;
                self.delta_tokens = 0;
                delta_expired = true;
            }
        }
        self.sync_pulse_timer(state);
        if !self.timer_armed {
            if delta_expired && self.visible {
                self.render(state, renderer)?;
            }
            return Ok(());
        }
        if self.pulse.advance_to(now_ms).is_some() || delta_expired {
            self.render(state, renderer)?;
        }
        Ok(())
    }

    pub fn on_dpi_changed(&mut self, dpi: u32, state: &ViewState, renderer: &SharedRenderer) {
        if dpi >= 48 {
            self.scale = super::dpi_scale_from(dpi);
        }
        let work = monitor_work_area_for_window(self.win.hwnd());
        let (w_dp, h_dp) = self.target_size_dp(state, (work.3 - work.1) as f64 / self.scale);
        let wp = dp_to_px(w_dp, self.scale);
        let hp = dp_to_px(h_dp, self.scale);
        self.last_content_px = (wp, hp);
        self.pos = clamp_island_position(self.pos.0, self.pos.1, wp, hp, work);
        self.apply_pos();
        if self.visible {
            let _ = self.render(state, renderer);
        }
    }

    pub const fn window(&self) -> &Win32Window {
        &self.win
    }

    pub fn pos(&self) -> (i32, i32) {
        self.pos
    }

    pub fn apply_pos(&self) {
        let h_dp = self.last_content_px.1 as f64 / self.scale.max(0.5);
        let pad = shadow_pad_px(ISLAND_SHADOW_PAD_DP, self.scale);
        let (wx, wy) = window_pos_from_content(self.pos, pad);
        let w = (self.last_content_px.0 + pad * 2).max(1);
        let h = (self.last_content_px.1 + pad * 2).max(1);
        set_layered_hit_pad(
            self.win.hwnd_key(),
            Some(super::island_geom::island_hit_pad(
                self.expanded,
                h_dp,
                self.scale,
            )),
        );
        self.win.set_position(wx, wy, w, h);
    }

    pub(super) fn target_size_dp(&self, state: &ViewState, work_h_dp: f64) -> (f64, f64) {
        super::island_geom::island_target_size_dp(
            self.expanded,
            &self.collapsed_groups,
            self.delta_tokens,
            state,
            work_h_dp,
        )
    }

    pub fn render(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
        if !self.visible {
            return Ok(());
        }
        self.sync_pulse_timer(state);
        self.scale = self.win.dpi_scale();
        let work = monitor_work_area_for_window(self.win.hwnd());
        let work_h_dp = ((work.3 - work.1).max(320) as f64) / self.scale.max(0.5);
        let (w_dp, h_dp) = self.target_size_dp(state, work_h_dp);
        let cw = dp_to_px(w_dp, self.scale);
        let ch = dp_to_px(h_dp, self.scale);
        let size_changed = (cw, ch) != self.last_content_px;
        self.last_content_px = (cw, ch);
        let render_pos = clamp_island_frame_pos(self.pos, (cw, ch), work);
        if self.snap.slide.is_none() && (render_pos != self.pos || size_changed) {
            self.pos = render_pos;
        }
        set_layered_hit_pad(
            self.win.hwnd_key(),
            Some(island_hit_pad(self.expanded, h_dp, self.scale)),
        );
        let tick_delta_secs = self.shown_at.elapsed().as_secs();
        let delta_alpha = if self.delta_pulse_until_ms.is_some() {
            0.35 + 0.65 * (self.pulse.phase() * std::f32::consts::TAU).sin().abs()
        } else {
            1.0
        };
        let snap_alpha = if self.snapped && self.snap.fade.is_none() {
            1.0
        } else {
            self.snap.alpha
        };
        render_island_frame(
            &self.win,
            &mut self.backing,
            render_pos,
            self.scale,
            self.expanded,
            self.pinned,
            snap_alpha,
            self.pulse.phase(),
            self.pulse.is_running(),
            self.delta_tokens,
            delta_alpha,
            work_h_dp,
            tick_delta_secs,
            &self.collapsed_groups,
            &mut self.row_hits,
            &mut self.pin_hit,
            &mut self.footer_hit,
            w_dp,
            h_dp,
            state,
            renderer,
        )
    }
}

/// Re-clamp visual `(vx, vy)` against `work` (`margin = 0`) so dynamic size changes
/// never overflow the monitor work area while leaving non-overflowing positions untouched.
pub(super) fn clamp_island_frame_pos(
    pos: (i32, i32),
    content_px: (i32, i32),
    work: (i32, i32, i32, i32),
) -> (i32, i32) {
    clamp_island_position(pos.0, pos.1, content_px.0, content_px.1, work)
}

impl Drop for IslandSurface {
    fn drop(&mut self) {
        set_layered_hit_pad(self.win.hwnd_key(), None);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dynamic_width_growth_reclamps_right_edge_at_200pct_dpi() {
        let work = (0, 0, 2940, 1750);
        let scale = 2.0;
        let pad = shadow_pad_px(ISLAND_SHADOW_PAD_DP, scale);
        // 248dp -> 496px right-aligned at x=2444, then widens to 328dp (656px).
        let p_248_to_328 = clamp_island_frame_pos(
            (2444, 0),
            (dp_to_px(328.0, scale), dp_to_px(34.0, scale)),
            work,
        );
        assert_eq!(p_248_to_328, (2284, 0));
        assert_eq!(p_248_to_328.0 + dp_to_px(328.0, scale), work.2);
        assert_eq!(
            window_pos_from_content(p_248_to_328, pad),
            (2284 - pad, -pad)
        );

        // 132dp (264px) -> 328dp (656px) from right edge (2676 -> 2284).
        let p_132_to_328 = clamp_island_frame_pos(
            (2940 - dp_to_px(132.0, scale), 0),
            (dp_to_px(328.0, scale), dp_to_px(34.0, scale)),
            work,
        );
        assert_eq!(p_132_to_328, (2284, 0));

        // 328dp (656px) -> 392dp (784px) from right edge (2284 -> 2156).
        let w392 = dp_to_px(392.0, scale);
        let h_exp = dp_to_px(200.0, scale);
        let p_328_to_392 = clamp_island_frame_pos(p_248_to_328, (w392, h_exp), work);
        assert_eq!(p_328_to_392, (2156, 0));
        assert!(p_328_to_392.0 >= work.0 && p_328_to_392.0 + w392 <= work.2);
        assert!(p_328_to_392.1 >= work.1 && p_328_to_392.1 + h_exp <= work.3);

        // Non-overflowing centered position stays unchanged (preserves anchor_cx).
        assert_eq!(
            clamp_island_frame_pos(
                (1142, 20),
                (dp_to_px(328.0, scale), dp_to_px(34.0, scale)),
                work
            ),
            (1142, 20)
        );
    }
}
