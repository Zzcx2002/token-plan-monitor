#![forbid(unsafe_code)]

//! Agent Dynamic Island (`WS_EX_LAYERED` + `UpdateLayeredWindow(ULW_ALPHA)`).
//! `SharedPulseClock` locked to `30 ms (32 Hz)` auto-stops (`KillTimer`) whenever
//! hidden, idle, waiting-only, resizing, or reduced motion.
//! Unified `0x506` motion controller handles two-stage open/close morph, snap slide,
//! and snap indicator fade atomically in one `UpdateLayeredWindow` frame.

use std::cell::Cell;
use std::collections::BTreeSet;
use std::time::Instant;

use tpm_core::presentation::{clamp_island_position, SharedPulseClock, DARK_PALETTE};

#[path = "island_clock.rs"]
mod island_clock;
#[path = "island_morph.rs"]
mod island_morph;
pub(crate) use self::island_morph::project_flick_delta_px;
#[cfg(not(test))]
use self::island_morph::IslandMorphTracker;
#[cfg(test)]
pub(crate) use self::island_morph::IslandMorphTracker;
#[cfg(test)]
pub(super) use self::island_morph::ISLAND_MORPH_FADE_IN_START;
#[allow(unused_imports)]
pub use self::island_morph::ISLAND_MOTION_TIMER_ID;
pub(super) use self::island_morph::{draw_expanded_header, MorphStage};
#[cfg(test)]
pub(crate) use self::island_morph::{flick_decay_factor, FLICK_DECEL_PER_MS};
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
use crate::win32_sys::tray_sys::monitor_dpi_for_point;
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
    pulse_interval_ms: u32,
    pub(super) expand_timer_armed: bool,
    pub(super) collapse_timer_armed: bool,
    menu_open: Cell<bool>,
    pub(super) pending_anchor_recenter: bool,
    ui_state_dirty: bool,
    ui_state_hook: Option<UiStateHook>,
    pub(super) collapsed_groups: BTreeSet<String>,
    pub(super) row_hits: Vec<(f64, f64, String)>,
    pub(super) tooltip_hits: Vec<([f32; 4], String)>,
    pub(super) hover_pos_dp: Option<(f32, f32)>,
    pub(super) pin_hit: (f64, f64, f64, f64),
    pub(super) footer_hit: Option<(f64, f64)>,
    pub(super) snapshot_received_at: Instant,
    pub(super) phase_slots: crate::render::agent_phase_anim::PhaseSlotList<
        { crate::render::agent_phase_anim::MAX_ISLAND_PHASE_SLOTS },
    >,
    pub(super) is_dragging: bool,
    pub(super) pressed: bool,
    pub(super) last_rendered_bucket: Option<u64>,
    #[cfg(test)]
    pub(super) last_tick_path: crate::surfaces::island_pulse_dirty::IslandTickPath,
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
            pulse_interval_ms: 0,
            expand_timer_armed: false,
            collapse_timer_armed: false,
            menu_open: Cell::new(false),
            pending_anchor_recenter: false,
            ui_state_dirty: false,
            ui_state_hook: None,
            collapsed_groups: BTreeSet::new(),
            row_hits: Vec::new(),
            tooltip_hits: Vec::new(),
            hover_pos_dp: None,
            pin_hit: (0.0, 0.0, 0.0, 0.0),
            footer_hit: None,
            snapshot_received_at: Instant::now(),
            phase_slots: crate::render::agent_phase_anim::PhaseSlotList::new(),
            is_dragging: false,
            pressed: false,
            last_rendered_bucket: None,
            #[cfg(test)]
            last_tick_path: crate::surfaces::island_pulse_dirty::IslandTickPath::None,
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
        self.is_dragging = true;
        self.cancel_morph_timers();
        self.cancel_snap_anim();
        self.morph.cancel_morph_to(self.expanded);
        self.morph_anchor_cx = None;
        self.sync_motion_timer();
    }

    pub(crate) const fn is_dragging(&self) -> bool {
        self.is_dragging
    }

    pub fn on_mouse_down(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        if !self.pressed {
            self.pressed = true;
            if self.visible {
                let _ = self.render(state, renderer);
            }
        }
    }

    pub fn clear_press(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        if self.pressed {
            self.pressed = false;
            if self.visible {
                let _ = self.render(state, renderer);
            }
        }
    }

    #[cfg(test)]
    pub(crate) const fn is_pressed(&self) -> bool {
        self.pressed
    }

    pub fn on_drag_cancel(&mut self) -> bool {
        self.is_dragging = false;
        std::mem::replace(&mut self.pressed, false)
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

/// Keyboard actions handled on the Dynamic Island surface (`HIG-06`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum IslandKeyAction {
    None,
    Collapse,
    Hide,
    OpenMainWindow,
}

/// Map a Win32 virtual key on the Island (`Esc` collapses/hides; `Enter`/`Space`/`Ctrl+M` opens main).
pub const fn handle_island_key(vk: u16, expanded: bool, ctrl_down: bool) -> IslandKeyAction {
    match vk {
        0x1B if expanded => IslandKeyAction::Collapse,
        0x1B => IslandKeyAction::Hide,
        0x0D | 0x20 => IslandKeyAction::OpenMainWindow,
        0x4D if ctrl_down => IslandKeyAction::OpenMainWindow,
        _ => IslandKeyAction::None,
    }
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
