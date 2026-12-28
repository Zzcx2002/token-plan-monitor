#![forbid(unsafe_code)]

//! Unified Dynamic Island `0x506` motion controller & atomic frame renderer:
//! - Single timer absorbs legacy `0x504` (snap slide) and `0x505` (indicator fade).
//! - Asymmetric open/close two-stage morph (`ShellOnly` hides expanded rows until open `t >= 0.85`).
//! - Zero heap allocation (`Copy`, `<= 120 B`).

use std::time::Instant;

use tiny_skia::PixmapMut;
use tpm_core::presentation::{
    clamp_island_position, EaseKind, SemanticPalette, SpringPreset, SpringTrack, Tween1D, DUR_FAST,
};

use super::super::island_geom::{
    island_corner_radius_dp, island_hit_pad, island_summary_pill, rgb_color, rgb_tuple,
    ISLAND_DARK, ISLAND_EXPANDED_RADIUS_DP, ISLAND_HEADER_H_DP, ISLAND_PAD_DP, ISLAND_ROW_GAP_DP,
};
use super::super::island_render::{push_centered_text, render_island_frame_morphed};
use super::super::island_snap::{anchored_toggle_pos, tone_colors};
use super::super::{dp_to_px, hex_rgb, hex_rgba, SharedRenderer, TextRow};
use super::{clamp_island_frame_pos, IslandSurface};
use crate::main_window::controls::{estimate_text_width_dp, fit_dp};
use crate::render::app_icon::{draw_app_icon, AppIconStatus};
use crate::render::canvas::fill_rounded_rect;
use crate::render::menu_icons::{draw_menu_icon, MenuIconKind};
use crate::state::ViewState;
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::tray_sys::monitor_work_area_for_window;
use crate::win32_sys::window_proc_nc::set_layered_hit_pad;

pub const ISLAND_MOTION_TIMER_ID: usize = 0x506;
pub(super) const ISLAND_MOTION_TICK_MS: u32 = 16;
pub(in crate::surfaces) const ISLAND_MORPH_REVEAL_T: f32 = 0.85;

const SLIDE_DUR_S: f32 = 0.160;
const FADE_DUR_S: f32 = DUR_FAST as f32 / 1000.0;
const DEFAULT_DT_S: f32 = 0.016;

/// Normalized `[0.0, 1.0]` open spring (`k=340, c=29.0`, soft underdamped overshoot `< 6%`).
pub(super) const ISLAND_MORPH_OPEN_PRESET: SpringPreset = SpringPreset {
    stiffness: 340.0,
    damping: 29.0,
    eps_pos: 0.002,
    eps_vel: 0.01,
};

/// Normalized `[0.0, 1.0]` close spring (`k=560, c=47.3`, critically damped zero overshoot).
pub(super) const ISLAND_MORPH_CLOSE_PRESET: SpringPreset = SpringPreset {
    stiffness: 560.0,
    damping: 47.3,
    eps_pos: 0.002,
    eps_vel: 0.01,
};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(in crate::surfaces) enum MorphStage {
    Settled,
    ShellOnly,
}

/// Zero-allocation unified motion tracker for island morph, snap slide, and snap bar fade.
#[derive(Debug, Clone, Copy)]
pub(in crate::surfaces) struct IslandMorphTracker {
    morph: SpringTrack,
    collapsed_w_dp: f32,
    collapsed_h_dp: f32,
    expanded_w_dp: f32,
    expanded_h_dp: f32,
    opening: bool,
    slide_active: bool,
    slide_t: Tween1D,
    slide_from: (i32, i32),
    slide_to: (i32, i32),
    snap_alpha: Tween1D,
}

impl Default for IslandMorphTracker {
    fn default() -> Self {
        Self::new()
    }
}

impl IslandMorphTracker {
    pub const fn new() -> Self {
        Self {
            morph: SpringTrack::new(0.0),
            collapsed_w_dp: 248.0,
            collapsed_h_dp: 34.0,
            expanded_w_dp: 392.0,
            expanded_h_dp: 120.0,
            opening: false,
            slide_active: false,
            slide_t: Tween1D::new(1.0),
            slide_from: (0, 0),
            slide_to: (0, 0),
            snap_alpha: Tween1D::new(0.0),
        }
    }

    pub const fn is_morphing(&self) -> bool {
        self.morph.is_active()
    }

    pub const fn has_slide(&self) -> bool {
        self.slide_active
    }

    pub const fn has_fade(&self) -> bool {
        self.snap_alpha.is_active()
    }

    pub const fn slide_target(&self) -> Option<(i32, i32)> {
        if self.slide_active {
            Some(self.slide_to)
        } else {
            None
        }
    }

    pub fn cancel_morph_to(&mut self, expanded: bool) {
        self.opening = expanded;
        self.morph.snap(if expanded { 1.0 } else { 0.0 });
    }

    pub const fn is_active(&self) -> bool {
        self.morph.is_active() || self.slide_active || self.snap_alpha.is_active()
    }

    pub const fn snap_alpha(&self) -> f32 {
        self.snap_alpha.value()
    }

    pub fn morph_stage(&self) -> MorphStage {
        if !self.morph.is_active() || (self.opening && self.morph.value() >= ISLAND_MORPH_REVEAL_T)
        {
            MorphStage::Settled
        } else {
            MorphStage::ShellOnly
        }
    }

    pub fn start_morph(
        &mut self,
        cur_size: (f32, f32),
        target_size: (f32, f32),
        opening: bool,
        instant: bool,
    ) {
        let was_active = self.morph.is_active();
        if opening {
            if !was_active {
                self.collapsed_w_dp = cur_size.0;
                self.collapsed_h_dp = cur_size.1;
                self.morph.snap(0.0);
            }
            self.expanded_w_dp = target_size.0;
            self.expanded_h_dp = target_size.1;
        } else {
            if !was_active {
                self.expanded_w_dp = cur_size.0;
                self.expanded_h_dp = cur_size.1;
                self.morph.snap(1.0);
            }
            self.collapsed_w_dp = target_size.0;
            self.collapsed_h_dp = target_size.1;
        }
        self.opening = opening;
        self.morph
            .set_target(if opening { 1.0 } else { 0.0 }, instant);
    }

    pub fn start_slide(&mut self, from: (i32, i32), to: (i32, i32), instant: bool) {
        self.slide_from = from;
        self.slide_to = to;
        if instant || from == to {
            self.slide_t.snap(1.0);
            self.slide_active = false;
            return;
        }
        self.slide_t.snap(0.0);
        self.slide_active = self
            .slide_t
            .animate_to(1.0, SLIDE_DUR_S, EaseKind::Move, false);
    }

    /// Returns `true` when updated immediately (instant bypass) and caller should redraw.
    pub fn set_snap_alpha(&mut self, target: f32, instant: bool) -> bool {
        let clamped = target.clamp(0.0, 1.0);
        if instant {
            let changed =
                (self.snap_alpha.value() - clamped).abs() > 1e-4 || self.snap_alpha.is_active();
            self.snap_alpha.snap(clamped);
            return changed;
        }
        self.snap_alpha
            .animate_to(clamped, FADE_DUR_S, EaseKind::Enter, false);
        false
    }

    pub fn cancel_snap(&mut self) {
        self.slide_active = false;
        self.slide_t.snap(1.0);
        self.snap_alpha.snap(0.0);
    }

    pub fn snap_all(&mut self, expanded: bool, target_size: (f32, f32)) {
        self.opening = expanded;
        if expanded {
            self.expanded_w_dp = target_size.0;
            self.expanded_h_dp = target_size.1;
            self.morph.snap(1.0);
        } else {
            self.collapsed_w_dp = target_size.0;
            self.collapsed_h_dp = target_size.1;
            self.morph.snap(0.0);
        }
        self.slide_active = false;
        self.slide_t.snap(1.0);
    }

    pub fn step(&mut self, dt_s: f32) -> (Option<(i32, i32)>, bool) {
        if self.morph.is_active() {
            let preset = if self.opening {
                ISLAND_MORPH_OPEN_PRESET
            } else {
                ISLAND_MORPH_CLOSE_PRESET
            };
            self.morph.step(dt_s, preset);
        }
        let next_pos = if self.slide_active {
            let running = self.slide_t.step(dt_s);
            let e = self.slide_t.value();
            let x = (self.slide_from.0 as f32 + (self.slide_to.0 - self.slide_from.0) as f32 * e)
                .round() as i32;
            let y = (self.slide_from.1 as f32 + (self.slide_to.1 - self.slide_from.1) as f32 * e)
                .round() as i32;
            if !running {
                self.slide_active = false;
                Some(self.slide_to)
            } else {
                Some((x, y))
            }
        } else {
            None
        };
        if self.snap_alpha.is_active() {
            self.snap_alpha.step(dt_s);
        }
        (next_pos, self.is_active())
    }

    pub fn interpolated_size_dp(&self) -> (f64, f64, f32) {
        let t = self.morph.value();
        let w = (self.collapsed_w_dp + (self.expanded_w_dp - self.collapsed_w_dp) * t).max(24.0);
        let h = (self.collapsed_h_dp + (self.expanded_h_dp - self.collapsed_h_dp) * t).max(24.0);
        let r0 = island_corner_radius_dp(false, self.collapsed_h_dp);
        let r = (r0 + (ISLAND_EXPANDED_RADIUS_DP as f32 - r0) * t.clamp(0.0, 1.0)).min(h * 0.5);
        (w as f64, h as f64, r)
    }

    #[cfg(test)]
    pub(in crate::surfaces) fn morph_value(&self) -> f32 {
        self.morph.value()
    }

    #[cfg(test)]
    pub(in crate::surfaces) fn morph_velocity(&self) -> f32 {
        self.morph.velocity()
    }
}

impl IslandSurface {
    pub(in crate::surfaces) fn motion_bypass(&self) -> bool {
        #[cfg(test)]
        if self.allow_motion_in_test && !self.reduce_motion {
            return false;
        }
        self.reduce_motion
            || cfg!(feature = "ui-snapshot")
            || crate::win32_sys::window::no_activate_test_mode()
    }

    pub(in crate::surfaces) fn sync_motion_timer(&mut self) {
        let need = self.visible && !self.motion_bypass() && self.morph.is_active();
        if need {
            if !self.motion_timer_armed {
                self.win
                    .set_timer(ISLAND_MOTION_TIMER_ID, ISLAND_MOTION_TICK_MS);
                self.motion_timer_armed = true;
                self.last_motion_tick = Some(Instant::now());
            }
        } else if self.motion_timer_armed {
            self.win.kill_timer(ISLAND_MOTION_TIMER_ID);
            self.motion_timer_armed = false;
            self.last_motion_tick = None;
        }
    }

    /// Unified `0x506` frame step: commits `(pos, snap_alpha, morph)` atomically in one `ULW`.
    pub fn on_motion_timer(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        if !self.motion_timer_armed {
            return;
        }
        let now = Instant::now();
        let dt_s = self.last_motion_tick.map_or(DEFAULT_DT_S, |prev| {
            now.saturating_duration_since(prev).as_secs_f32()
        });
        self.last_motion_tick = Some(now);
        let (next_pos, active) = self.morph.step(dt_s.clamp(0.001, 0.05));
        if let Some(p) = next_pos {
            self.pos = p;
        }
        if !active {
            self.morph_anchor_cx = None;
        }
        self.sync_motion_timer();
        if self.visible {
            if let Err(err) = self.render_inner(state, renderer) {
                crate::logging::log_warn_rate_limited(
                    "island",
                    "motion_render_err",
                    std::time::Duration::from_secs(30),
                    &err,
                );
            }
        }
    }

    pub(in crate::surfaces) fn start_anchored_morph(
        &mut self,
        expanded: bool,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        if self.expanded == expanded && !self.morph.is_morphing() {
            if !expanded {
                self.pinned = false;
            }
            return if self.visible {
                self.render_inner(state, renderer)
            } else {
                Ok(())
            };
        }
        let work = monitor_work_area_for_window(self.win.hwnd());
        let work_h_dp = ((work.3 - work.1).max(320) as f64) / self.scale.max(0.5);
        let (cur_w_dp, cur_h_dp) = if self.morph.is_morphing() {
            let (w, h, _) = self.morph.interpolated_size_dp();
            (w as f32, h as f32)
        } else {
            let (w, h) = self.target_size_dp(state, work_h_dp);
            (w as f32, h as f32)
        };
        let old_w_px = dp_to_px(cur_w_dp as f64, self.scale);
        let anchor_cx = self
            .morph_anchor_cx
            .unwrap_or(self.pos.0 as f64 + old_w_px as f64 * 0.5);

        self.expanded = expanded;
        if !expanded {
            self.pinned = false;
        }
        let (new_w_dp, new_h_dp) = self.target_size_dp(state, work_h_dp);
        let instant = self.motion_bypass() || !self.visible;
        self.morph.start_morph(
            (cur_w_dp, cur_h_dp),
            (new_w_dp as f32, new_h_dp as f32),
            expanded,
            instant,
        );
        self.morph_anchor_cx = self.morph.is_morphing().then_some(anchor_cx);
        let (frame_w_dp, frame_h_dp, _) = if self.morph.is_morphing() {
            self.morph.interpolated_size_dp()
        } else {
            (new_w_dp, new_h_dp, 0.0)
        };
        let (fw, fh) = (
            dp_to_px(frame_w_dp, self.scale),
            dp_to_px(frame_h_dp, self.scale),
        );
        let raw_x = (anchor_cx - fw as f64 * 0.5).round() as i32;
        self.pos = clamp_island_position(raw_x, self.pos.1, fw, fh, work);
        self.last_content_px = (fw, fh);
        self.sync_motion_timer();
        self.sync_pulse_timer(state);
        if self.visible {
            self.render_inner(state, renderer)
        } else {
            Ok(())
        }
    }

    pub(in crate::surfaces) fn anchored_morph_pos(
        &self,
        old_w_px: i32,
        new_w_px: i32,
        new_h_px: i32,
        work: (i32, i32, i32, i32),
    ) -> (i32, i32) {
        if let Some(cx) = self.morph_anchor_cx {
            let raw_x = (cx - new_w_px as f64 * 0.5).round() as i32;
            clamp_island_position(raw_x, self.pos.1, new_w_px, new_h_px, work)
        } else {
            anchored_toggle_pos(self.pos, old_w_px, new_w_px, new_h_px, work)
        }
    }

    pub(in crate::surfaces) fn render_inner(
        &mut self,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        self.scale = self.win.dpi_scale();
        let work = monitor_work_area_for_window(self.win.hwnd());
        let work_h_dp = ((work.3 - work.1).max(320) as f64) / self.scale.max(0.5);
        let (w_dp, h_dp, r_override, morph_stage) = if self.morph.is_morphing() {
            let (mw, mh, mr) = self.morph.interpolated_size_dp();
            (mw, mh, Some(mr), self.morph.morph_stage())
        } else {
            let (tw, th) = self.target_size_dp(state, work_h_dp);
            (tw, th, None, MorphStage::Settled)
        };
        let old_cw = self.last_content_px.0;
        let (cw, ch) = (dp_to_px(w_dp, self.scale), dp_to_px(h_dp, self.scale));
        self.last_content_px = (cw, ch);
        let render_pos = if self.pending_anchor_recenter {
            self.pending_anchor_recenter = false;
            self.anchored_morph_pos(old_cw, cw, ch, work)
        } else if self.morph.is_morphing() && !self.morph.has_slide() {
            self.anchored_morph_pos(old_cw, cw, ch, work)
        } else if !self.morph.has_slide() && old_cw > 0 && old_cw != cw {
            anchored_toggle_pos(self.pos, old_cw, cw, ch, work)
        } else {
            clamp_island_frame_pos(self.pos, (cw, ch), work)
        };
        if !self.morph.has_slide() && render_pos != self.pos {
            self.pos = render_pos;
        }
        set_layered_hit_pad(
            self.win.hwnd_key(),
            Some(island_hit_pad(self.expanded, h_dp, self.scale)),
        );
        let tick_delta_secs = self.snapshot_received_at.elapsed().as_secs();
        let delta_alpha = if self.delta_pulse_until_ms.is_some() {
            0.35 + 0.65 * (self.pulse.phase() * std::f32::consts::TAU).sin().abs()
        } else {
            1.0
        };
        let snap_alpha = if self.snapped && !self.morph.has_fade() {
            1.0
        } else {
            self.morph.snap_alpha()
        };
        render_island_frame_morphed(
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
            r_override,
            morph_stage,
            state,
            renderer,
        )
    }
}

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(in crate::surfaces) fn draw_expanded_header(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    centered_mask: &mut u64,
    pin_hit: &mut (f64, f64, f64, f64),
    state: &ViewState,
    pal: &SemanticPalette,
    wf: f32,
    pad_f: f32,
    _pad_dp: f32,
    s: f32,
    pinned: bool,
    draw_divider: bool,
) -> f32 {
    let outer_pad = ISLAND_PAD_DP as f32;
    let cy_dp = outer_pad;
    let pin_x = wf - outer_pad - 20.0;
    *pin_hit = (
        pin_x as f64,
        cy_dp as f64,
        (wf - outer_pad) as f64,
        (cy_dp + ISLAND_HEADER_H_DP as f32) as f64,
    );
    if pinned {
        fill_rounded_rect(
            view,
            pad_f + pin_x * s,
            pad_f + (cy_dp + 1.0) * s,
            20.0 * s,
            20.0 * s,
            6.0 * s,
            hex_rgba(pal.accent, 52),
        );
    }
    let pin_col = hex_rgba(if pinned { pal.accent } else { pal.muted }, 255);
    draw_menu_icon(
        view,
        pad_f + (pin_x + 10.0) * s,
        pad_f + (cy_dp + 11.0) * s,
        12.0 * s,
        MenuIconKind::Pin,
        pin_col,
    );
    let (pill_txt, pill_tone) = island_summary_pill(&state.agents);
    let (pt_bg, pt_fg) = if pill_tone == "warning" {
        (
            rgb_color(ISLAND_DARK.approval_pill, 255),
            rgb_tuple(ISLAND_DARK.approval_pill_text),
        )
    } else {
        let (bg, fg) = tone_colors(pill_tone, pal);
        (hex_rgba(bg, 255), hex_rgb(fg))
    };
    let pill_role = if pill_tone == "warning" {
        TextRole::BodyBold
    } else {
        TextRole::Body
    };
    draw_app_icon(
        view,
        pad_f + outer_pad * s,
        pad_f + (cy_dp + 4.0) * s,
        14.0 * s,
        AppIconStatus::Ok,
    );
    let pill_x = outer_pad + 20.0;
    let sp_w = (estimate_text_width_dp(&pill_txt, 10.0) + 16.0).min((wf - 84.0).max(24.0));
    fill_rounded_rect(
        view,
        pad_f + pill_x * s,
        pad_f + (cy_dp + 1.0) * s,
        sp_w * s,
        20.0 * s,
        10.0 * s,
        pt_bg,
    );
    push_centered_text(
        text_items,
        centered_mask,
        (
            fit_dp(&pill_txt, (sp_w - 12.0).max(12.0), 10.0),
            pill_x,
            cy_dp + 3.5,
            sp_w,
            pill_role,
            10.0,
            pt_fg,
        ),
    );
    if draw_divider {
        super::super::surface_chrome::draw_inset_hairline_px(
            view,
            pad_f + outer_pad * s,
            pad_f + (cy_dp + ISLAND_HEADER_H_DP as f32 + 3.0) * s,
            (wf - outer_pad * 2.0) * s,
            true,
            true,
        );
    }
    cy_dp + ISLAND_HEADER_H_DP as f32 + ISLAND_ROW_GAP_DP as f32
}
