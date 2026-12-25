#![forbid(unsafe_code)]

//! Agent Dynamic Island (`WS_EX_LAYERED` + `UpdateLayeredWindow(ULW_ALPHA)`).
//! `SharedPulseClock` locked to `125 ms (8 Hz)` auto-stops (`KillTimer`) whenever
//! hidden, idle, waiting-only, resizing, or reduced motion.
//! Unified `0x506` motion controller handles two-stage open/close morph, snap slide,
//! and snap indicator fade atomically in one `UpdateLayeredWindow` frame.

use std::cell::Cell;
use std::collections::BTreeSet;
use std::time::{Duration, Instant};

use tpm_core::presentation::{
    clamp_island_position, SharedPulseClock, DARK_PALETTE, PULSE_INTERVAL_MS,
};

#[path = "island_morph.rs"]
mod island_morph;
#[cfg(not(test))]
use self::island_morph::IslandMorphTracker;
#[allow(unused_imports)]
pub use self::island_morph::ISLAND_MOTION_TIMER_ID;
pub(super) use self::island_morph::{draw_expanded_header, MorphStage};
#[cfg(test)]
pub(super) use self::island_morph::{IslandMorphTracker, ISLAND_MORPH_REVEAL_T};
#[cfg(test)]
pub use super::island_geom::ISLAND_OUTER_RADIUS_DP;
use super::island_geom::{island_hit_pad, ISLAND_COLLAPSED_H_V2_DP};
use super::island_snap::IslandSnapState;
pub use super::island_snap::{ISLAND_SNAP_ANIM_TIMER_ID, ISLAND_SNAP_FADE_TIMER_ID};
use super::layered_shadow::{
    content_hit_pt, pad_px as shadow_pad_px, window_pos_from_content, ISLAND_SHADOW_PAD_DP,
};
use super::{dp_to_px, dpi_scale_from, hex_rgb, SharedRenderer, SurfaceBacking};
use crate::state::ViewState;
use crate::win32_sys::tray_sys::{monitor_dpi_for_point, monitor_work_area_for_window};
use crate::win32_sys::window::{Win32Window, WindowSpec};
use crate::win32_sys::window_proc_nc::set_layered_hit_pad;

pub const ISLAND_PULSE_TIMER_ID: usize = 0x501;
pub const ISLAND_EXPAND_TIMER_ID: usize = 0x502;
pub const ISLAND_COLLAPSE_TIMER_ID: usize = 0x503;
pub const ISLAND_EXPAND_DELAY_MS: u32 = 180;
pub const ISLAND_COLLAPSE_DELAY_MS: u32 = 260;
pub const ISLAND_DELTA_PULSE_MS: u64 = 2400;
pub const ISLAND_EMPTY_HIDE_GRACE_SECS: u64 = 35;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum IslandHitAction {
    ToggleExpand,
    TogglePin,
    ToggleGroup(String),
    FooterViewAll,
}

type UiStateHook = Box<dyn FnMut(bool, bool)>;

pub struct IslandSurface {
    pub(super) win: Win32Window,
    pub(super) backing: SurfaceBacking,
    pub(super) visible: bool,
    pub(super) manually_hidden: bool,
    pub(super) manual_show_override: bool,
    pub(super) last_island_cfg: Option<(bool, bool)>,
    pub(super) last_show_idle_cfg: Option<bool>,
    pub(super) empty_frames_streak: u8,
    pub(super) empty_since: Option<Instant>,
    pub(super) skip_empty_hysteresis: bool,
    pub(super) expanded: bool,
    pub(super) pinned: bool,
    pub(super) snapped: bool,
    pub(super) snap: IslandSnapState,
    pub(super) morph: IslandMorphTracker,
    pub(super) morph_anchor_cx: Option<f64>,
    pub(super) motion_timer_armed: bool,
    pub(super) last_motion_tick: Option<Instant>,
    pub(super) snap_redraw_pending: bool,
    pub(super) pos: (i32, i32),
    pub(super) last_content_px: (i32, i32),
    pub(super) scale: f64,
    pub(super) pulse: SharedPulseClock,
    pulse_subscribed: bool,
    pub(super) reduce_motion: bool,
    #[cfg(test)]
    pub(super) allow_motion_in_test: bool,
    last_total_tokens: Option<u64>,
    pub(super) delta_tokens: u64,
    pub(super) delta_pulse_until_ms: Option<u64>,
    timer_armed: bool,
    pub(super) expand_timer_armed: bool,
    pub(super) collapse_timer_armed: bool,
    menu_open: Cell<bool>,
    pub(super) pending_anchor_recenter: bool,
    ui_state_dirty: bool,
    ui_state_hook: Option<UiStateHook>,
    pub(super) collapsed_groups: BTreeSet<String>,
    pub(super) row_hits: Vec<(f64, f64, String)>,
    pub(super) pin_hit: (f64, f64, f64, f64),
    pub(super) footer_hit: Option<(f64, f64)>,
    pub(super) shown_at: Instant,
}

impl IslandSurface {
    #[inline(never)]
    pub fn new(x: i32, y: i32, _is_dark: bool, reduce_motion: bool) -> Result<Self, String> {
        let pal = &DARK_PALETTE;
        let init_scale = dpi_scale_from(monitor_dpi_for_point(x, y));
        let init_pad = shadow_pad_px(ISLAND_SHADOW_PAD_DP, init_scale);
        let init_w = dp_to_px(248.0, init_scale);
        let init_h = dp_to_px(ISLAND_COLLAPSED_H_V2_DP, init_scale);
        let (wx, wy) = window_pos_from_content((x, y), init_pad);
        let win = Win32Window::create_with_options(
            &WindowSpec {
                title: "TPM Dynamic Island",
                x: wx,
                y: wy,
                width: init_w + init_pad * 2,
                height: init_h + init_pad * 2,
                layered: true,
                tool_window: true,
                resizable: false,
                is_dark: true,
                surface_rgb: hex_rgb(pal.island_surface),
                border_rgb: hex_rgb(pal.island_border),
                small_round: false,
            },
            true,
            true,
        )?;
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
            manual_show_override: false,
            last_island_cfg: None,
            last_show_idle_cfg: None,
            empty_frames_streak: 0,
            empty_since: None,
            skip_empty_hysteresis: false,
            expanded: false,
            pinned: false,
            snapped: false,
            snap: IslandSnapState::default(),
            morph: IslandMorphTracker::new(),
            morph_anchor_cx: None,
            motion_timer_armed: false,
            last_motion_tick: None,
            snap_redraw_pending: false,
            pos: (x, y),
            last_content_px: (
                dp_to_px(248.0, scale),
                dp_to_px(ISLAND_COLLAPSED_H_V2_DP, scale),
            ),
            scale,
            pulse,
            pulse_subscribed: false,
            reduce_motion,
            #[cfg(test)]
            allow_motion_in_test: false,
            last_total_tokens: None,
            delta_tokens: 0,
            delta_pulse_until_ms: None,
            timer_armed: false,
            expand_timer_armed: false,
            collapse_timer_armed: false,
            menu_open: Cell::new(false),
            pending_anchor_recenter: false,
            ui_state_dirty: false,
            ui_state_hook: None,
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

    pub fn is_os_visible(&self) -> bool {
        self.win.is_visible()
    }

    pub fn ensure_topmost_no_activate(&self) {
        self.win.set_topmost(true);
    }

    pub fn ensure_topmost_if_visible(&self) {
        if self.visible {
            self.ensure_topmost_no_activate();
        }
    }

    #[cfg(test)]
    pub const fn is_manually_hidden(&self) -> bool {
        self.manually_hidden
    }

    pub fn set_manually_hidden(&mut self, hidden: bool) {
        self.manually_hidden = hidden;
        if hidden {
            self.manual_show_override = false;
        }
    }

    #[allow(dead_code)]
    pub const fn is_manual_show_override(&self) -> bool {
        self.manual_show_override
    }

    #[allow(dead_code)]
    pub fn set_manual_show_override(&mut self, enabled: bool) {
        self.manual_show_override = enabled;
    }

    pub fn set_menu_open(&self, open: bool) {
        self.menu_open.set(open);
    }

    pub fn is_menu_open(&self) -> bool {
        self.menu_open.get()
    }

    #[allow(dead_code)]
    pub fn set_ui_state_persist_hook(&mut self, hook: impl FnMut(bool, bool) + 'static) {
        self.ui_state_hook = Some(Box::new(hook));
    }

    #[allow(dead_code)]
    pub fn take_ui_state_dirty(&mut self) -> Option<(bool, bool)> {
        if self.ui_state_dirty {
            self.ui_state_dirty = false;
            Some((self.pinned, self.expanded))
        } else {
            None
        }
    }

    #[allow(dead_code)]
    pub const fn ui_state(&self) -> (bool, bool) {
        (self.pinned, self.expanded)
    }

    pub(super) fn notify_ui_state_changed(&mut self) {
        self.ui_state_dirty = true;
        let (p, e) = (self.pinned, self.expanded);
        if let Some(hook) = self.ui_state_hook.as_mut() {
            hook(p, e);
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
        self.timer_armed
    }

    #[cfg(test)]
    pub const fn backing_allocated(&self) -> bool {
        self.backing.is_allocated()
    }

    /// Observe live total tokens for the `2.4s` `+Δ` pulse (instant update if reduced motion).
    pub fn note_tokens(&mut self, total: u64, now_ms: u64, state: &ViewState) -> bool {
        let mut changed = false;
        if let Some(prev) = self.last_total_tokens {
            if total > prev {
                self.delta_tokens = total - prev;
                changed = true;
                self.delta_pulse_until_ms = if self.reduce_motion {
                    None
                } else {
                    Some(now_ms.saturating_add(ISLAND_DELTA_PULSE_MS))
                };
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

    pub fn on_drag_start(&mut self) {
        self.cancel_morph_timers();
        self.cancel_snap_anim();
        self.morph.cancel_morph_to(self.expanded);
        self.morph_anchor_cx = None;
        self.sync_motion_timer();
    }

    pub fn set_expanded(
        &mut self,
        expanded: bool,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        self.cancel_morph_timers();
        self.cancel_snap_anim();
        let res = self.start_anchored_morph(expanded, state, renderer);
        self.notify_ui_state_changed();
        res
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

    /// Atomic show: `render_inner()? -> show_no_activate() -> ensure_topmost_no_activate() -> visible = true`.
    pub fn show(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
        let prev_visible = self.visible;
        self.shown_at = Instant::now();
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

    pub fn sync_pulse_timer(&mut self, state: &ViewState) {
        let needs_pulse =
            self.visible && (state.has_pulsing_agent() || self.delta_pulse_until_ms.is_some());
        if needs_pulse && !self.pulse_subscribed {
            self.pulse.subscribe();
            self.pulse_subscribed = true;
        } else if !needs_pulse && self.pulse_subscribed {
            self.pulse.unsubscribe();
            self.pulse_subscribed = false;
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
            Some(island_hit_pad(self.expanded, h_dp, self.scale)),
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
        self.render_inner(state, renderer)
    }
}

pub(super) fn clamp_island_frame_pos(
    pos: (i32, i32),
    content_px: (i32, i32),
    work: (i32, i32, i32, i32),
) -> (i32, i32) {
    clamp_island_position(pos.0, pos.1, content_px.0, content_px.1, work)
}

impl Drop for IslandSurface {
    fn drop(&mut self) {
        self.visible = false;
        self.cancel_morph_timers();
        self.disarm_timer();
        self.sync_motion_timer();
        if self.pulse_subscribed {
            self.pulse.unsubscribe();
            self.pulse_subscribed = false;
        }
        set_layered_hit_pad(self.win.hwnd_key(), None);
    }
}
