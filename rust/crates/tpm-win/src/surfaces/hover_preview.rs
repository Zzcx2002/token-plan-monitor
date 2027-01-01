#![forbid(unsafe_code)]

//! `304dp` Hover Preview Overlay (`WS_EX_LAYERED` + `UpdateLayeredWindow(ULW_ALPHA)`).
//! `10dp` outer radius, 2-stop soft card surface + `1px` top rim highlight,
//! zero-redraw `0x605` `ULW` alpha fade (`135ms` in / `100ms` out, `4dp` shift),
//! work-area clamped, releases backing buffers immediately on hide.

use std::time::Instant;

use tpm_core::presentation::{EaseKind, Tween1D};

use super::layered_shadow::{
    pad_px as shadow_pad_px, window_pos_from_content, POPUP_SHADOW_PAD_DP,
};
use super::{
    clamp_to_work_area, dp_to_px, dpi_scale_from, hex_rgb, SharedRenderer, SurfaceBacking,
};
use crate::state::ViewState;
use crate::win32_sys::tray_sys::{monitor_dpi_for_point, track_mouse_leave};
use crate::win32_sys::window::{Win32Window, WindowSpec};
use crate::win32_sys::window_proc_nc::set_layered_hit_pad;

pub const HOVER_WIDTH_DP: f64 = 304.0;
pub const HOVER_SHOW_TIMER_ID: usize = 0x601;
pub const HOVER_POLL_TIMER_ID: usize = 0x602;
pub const HOVER_ANIM_TIMER_ID: usize = 0x605;
pub const HOVER_SHOW_DELAY_MS: u32 = 350;
pub const HOVER_POLL_INTERVAL_MS: u32 = 150;
const HOVER_ANIM_TICK_MS: u32 = 15;
const HOVER_FADE_IN_S: f32 = 0.135;
#[allow(dead_code)]
const HOVER_FADE_OUT_S: f32 = 0.100;
const HOVER_SHIFT_DP: f32 = 4.0;
const HOVER_RADIUS_DP: f64 = 10.0;

#[derive(Debug, Clone, Copy)]
struct HoverFadeAnim {
    alpha: Tween1D,
    fading_out: bool,
    shift_dir_y: i8,
}

impl HoverFadeAnim {
    const fn new() -> Self {
        Self {
            alpha: Tween1D::new(0.0),
            fading_out: false,
            shift_dir_y: 1,
        }
    }
}

/// Compute clamped `(x, y)` centered above `anchor`, flipping below if near top work edge.
pub fn compute_hover_geometry(
    anchor: (i32, i32, i32, i32),
    preview_size: (i32, i32),
    work: (i32, i32, i32, i32),
    gap_px: i32,
) -> (i32, i32) {
    let (al, at, ar, ab) = anchor;
    let (pw, ph) = preview_size;
    let center_x = (al + ar) / 2;
    let raw_x = center_x - pw / 2;
    let above_y = at - gap_px - ph;
    let raw_y = if above_y < work.1 + 8 {
        ab + gap_px
    } else {
        above_y
    };
    clamp_to_work_area(raw_x, raw_y, pw, ph, work, 8)
}

pub struct HoverPreviewSurface {
    win: Win32Window,
    backing: SurfaceBacking,
    visible: bool,
    pos: (i32, i32),
    scale: f64,
    fade: HoverFadeAnim,
    show_timer_armed: bool,
    poll_timer_armed: bool,
    anim_timer_armed: bool,
    last_anim_tick: Option<Instant>,
    reduce_motion: bool,
    #[cfg(test)]
    allow_motion_in_test: bool,
}

impl HoverPreviewSurface {
    #[inline(never)]
    pub fn new(is_dark: bool) -> Result<Self, String> {
        let pal = crate::render::palette_presets::resolve_palette_preset(
            is_dark,
            crate::render::palette_presets::active_frame_palette(),
        );
        let win = Win32Window::create(&WindowSpec {
            title: "TPM Hover Preview",
            x: 0,
            y: 0,
            width: HOVER_WIDTH_DP as i32,
            height: 168,
            layered: true,
            tool_window: true,
            resizable: false,
            is_dark,
            surface_rgb: hex_rgb(pal.card),
            border_rgb: hex_rgb(pal.border),
            small_round: false,
        })?;
        win.set_topmost(true);
        let scale = win.dpi_scale();
        Ok(Self {
            win,
            backing: SurfaceBacking::new(),
            visible: false,
            pos: (0, 0),
            scale,
            fade: HoverFadeAnim::new(),
            show_timer_armed: false,
            poll_timer_armed: false,
            anim_timer_armed: false,
            last_anim_tick: None,
            reduce_motion: false,
            #[cfg(test)]
            allow_motion_in_test: false,
        })
    }

    fn motion_bypass(&self) -> bool {
        #[cfg(test)]
        if self.allow_motion_in_test && !self.reduce_motion {
            return false;
        }
        self.reduce_motion
            || cfg!(feature = "ui-snapshot")
            || crate::win32_sys::window::no_activate_test_mode()
    }

    #[allow(dead_code)]
    pub fn set_reduce_motion(&mut self, reduce: bool) {
        self.reduce_motion = reduce;
        if reduce {
            self.kill_anim_timer();
            if self.visible {
                if self.fade.fading_out {
                    self.hide();
                } else {
                    self.fade.alpha.snap(1.0);
                    self.present_fade_frame();
                }
            }
        }
    }

    fn kill_anim_timer(&mut self) {
        if self.anim_timer_armed {
            self.win.kill_timer(HOVER_ANIM_TIMER_ID);
            self.anim_timer_armed = false;
            self.last_anim_tick = None;
        }
    }

    fn arm_anim_timer(&mut self) {
        if !self.anim_timer_armed && self.visible && !self.motion_bypass() {
            self.win.set_timer(HOVER_ANIM_TIMER_ID, HOVER_ANIM_TICK_MS);
            self.anim_timer_armed = true;
            self.last_anim_tick = Some(Instant::now());
        }
    }

    fn current_shift_pos(&self) -> (i32, i32) {
        let t = (1.0 - self.fade.alpha.value()).clamp(0.0, 1.0);
        let dy = (t * HOVER_SHIFT_DP * self.scale as f32 * f32::from(self.fade.shift_dir_y)).round()
            as i32;
        (self.pos.0, self.pos.1 + dy)
    }

    #[allow(dead_code)]
    fn present_fade_frame(&self) {
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let alpha = (self.fade.alpha.value() * 255.0).round().clamp(1.0, 255.0) as u8;
        if let Err(err) = self.backing.present_layered(
            &self.win,
            window_pos_from_content(self.current_shift_pos(), pad),
            alpha,
        ) {
            crate::logging::log_warn_rate_limited(
                "hover_preview",
                "present_fade_err",
                std::time::Duration::from_secs(30),
                &err,
            );
        }
    }

    #[allow(dead_code)]
    pub fn fade_out(&mut self) {
        if !self.visible {
            return;
        }
        if self.motion_bypass() {
            self.hide();
            return;
        }
        self.fade.fading_out = true;
        self.fade
            .alpha
            .animate_to(0.0, HOVER_FADE_OUT_S, EaseKind::Exit, false);
        self.arm_anim_timer();
    }

    /// Zero-redraw `ULW` alpha + `4dp` shift frame step (`< 0.5ms/frame`).
    #[allow(dead_code)]
    pub fn on_anim_timer(&mut self) {
        if !self.visible {
            self.kill_anim_timer();
            return;
        }
        let now = Instant::now();
        let dt_s = self
            .last_anim_tick
            .map_or(0.016, |p| now.saturating_duration_since(p).as_secs_f32());
        self.last_anim_tick = Some(now);
        let active = self.fade.alpha.step(dt_s.clamp(0.001, 0.05));
        if self.fade.fading_out && self.fade.alpha.value() <= 0.01 {
            self.hide();
            return;
        }
        self.present_fade_frame();
        if !active {
            self.kill_anim_timer();
        }
    }

    #[allow(dead_code)]
    pub fn on_mouse_move(&mut self) {
        if !self.visible {
            return;
        }
        track_mouse_leave(self.win.hwnd());
        if self.fade.fading_out {
            self.fade.fading_out = false;
            self.fade
                .alpha
                .animate_to(1.0, HOVER_FADE_IN_S, EaseKind::Enter, self.motion_bypass());
            if self.motion_bypass() {
                self.present_fade_frame();
            } else {
                self.arm_anim_timer();
            }
        }
    }

    #[allow(dead_code)]
    pub fn on_click(&mut self) -> bool {
        if !self.visible {
            return false;
        }
        self.hide();
        true
    }

    #[allow(dead_code)]
    pub fn hide_and_restore_island(&mut self, island: &super::island::IslandSurface) {
        self.hide();
        island.ensure_topmost_if_visible();
    }

    pub fn arm_show_delay(&mut self) {
        if !self.show_timer_armed {
            self.win.set_timer(HOVER_SHOW_TIMER_ID, HOVER_SHOW_DELAY_MS);
            self.show_timer_armed = true;
        }
    }

    pub fn cancel_show_delay(&mut self) {
        if self.show_timer_armed {
            self.win.kill_timer(HOVER_SHOW_TIMER_ID);
            self.show_timer_armed = false;
        }
    }

    #[cfg(feature = "bench-harness")]
    pub fn cancel_poll_timer(&mut self) {
        if self.poll_timer_armed {
            self.win.kill_timer(HOVER_POLL_TIMER_ID);
            self.poll_timer_armed = false;
        }
    }

    pub fn on_dpi_changed(&mut self, dpi: u32, state: &ViewState, renderer: &SharedRenderer) {
        if dpi >= 48 {
            self.scale = dpi_scale_from(dpi);
        }
        if self.visible {
            let _ = self.render(state, renderer);
        }
    }

    pub fn hwnd_key(&self) -> usize {
        self.win.hwnd_key()
    }

    pub const fn is_visible(&self) -> bool {
        self.visible
    }

    #[cfg(test)]
    pub const fn backing_allocated(&self) -> bool {
        self.backing.is_allocated()
    }

    #[cfg(test)]
    pub fn outer_ring_max_alpha(&self) -> Option<u8> {
        self.backing.outer_ring_max_alpha()
    }

    pub fn show_for_anchor(
        &mut self,
        anchor: (i32, i32, i32, i32),
        work: (i32, i32, i32, i32),
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        self.cancel_show_delay();
        let dpi = monitor_dpi_for_point((anchor.0 + anchor.2) / 2, (anchor.1 + anchor.3) / 2);
        self.scale = dpi_scale_from(dpi);
        let h_dp = self.height_dp(state);
        let pw = dp_to_px(HOVER_WIDTH_DP, self.scale);
        let ph = dp_to_px(h_dp, self.scale);
        let gap = dp_to_px(10.0, self.scale);
        self.pos = compute_hover_geometry(anchor, (pw, ph), work, gap);
        self.fade.shift_dir_y = if self.pos.1 >= anchor.3 { -1 } else { 1 };
        self.fade.fading_out = false;
        let instant = self.motion_bypass();
        let init_alpha = if instant {
            self.fade.alpha.snap(1.0);
            255u8
        } else {
            self.fade.alpha.snap(0.06);
            self.fade
                .alpha
                .animate_to(1.0, HOVER_FADE_IN_S, EaseKind::Enter, false);
            16u8
        };
        let prev = self.visible;
        self.visible = true;
        if let Err(err) = self.render_with_opacity(state, renderer, init_alpha) {
            self.visible = prev;
            return Err(err);
        }
        self.win.show_no_activate();
        track_mouse_leave(self.win.hwnd());
        if !self.poll_timer_armed {
            self.win
                .set_timer(HOVER_POLL_TIMER_ID, HOVER_POLL_INTERVAL_MS);
            self.poll_timer_armed = true;
        }
        if !instant {
            self.arm_anim_timer();
        }
        Ok(())
    }

    /// Hide preview overlay immediately (`0ms`), kill timers, and free backing buffers.
    pub fn hide(&mut self) {
        self.cancel_show_delay();
        self.kill_anim_timer();
        if self.poll_timer_armed {
            self.win.kill_timer(HOVER_POLL_TIMER_ID);
            self.poll_timer_armed = false;
        }
        self.fade.fading_out = false;
        self.fade.alpha.snap(0.0);
        set_layered_hit_pad(self.win.hwnd_key(), None);
        self.backing.hide_surface(&self.win, &mut self.visible);
    }

    /// True when screen `cursor` left preview, `anchor`, and the vertical gap corridor between them.
    pub fn should_auto_dismiss(&self, cursor: (i32, i32), anchor: (i32, i32, i32, i32)) -> bool {
        if !self.visible {
            return false;
        }
        let (cx, cy) = cursor;
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let wr = self.win.get_rect();
        let vis = (wr.0 + pad, wr.1 + pad, wr.2 - pad, wr.3 - pad);
        let in_r = |r: (i32, i32, i32, i32), g: i32| {
            cx >= r.0 - g && cx <= r.2 + g && cy >= r.1 - g && cy <= r.3 + g
        };
        if in_r(vis, 4) || in_r(anchor, 4) {
            return false;
        }
        let cor_l = vis.0.max(anchor.0).min(vis.2.min(anchor.2));
        let cor_r = vis.2.min(anchor.2).max(cor_l);
        let cor_t = vis.3.min(anchor.3);
        let cor_b = vis.1.max(anchor.1);
        let in_corridor = cor_t <= cor_b && in_r((cor_l, cor_t, cor_r, cor_b), 8);
        !in_corridor
    }

    #[cfg(feature = "ui-snapshot")]
    pub(super) fn content_size_dp(&self, state: &ViewState) -> (f64, f64) {
        (HOVER_WIDTH_DP, self.height_dp(state))
    }

    fn height_dp(&self, state: &ViewState) -> f64 {
        super::hover_render::hover_content_height_dp(state, HOVER_WIDTH_DP)
    }

    pub fn render(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
        let opacity = if self.fade.alpha.is_active() {
            (self.fade.alpha.value() * 255.0).round().clamp(1.0, 255.0) as u8
        } else {
            255
        };
        self.render_with_opacity(state, renderer, opacity)
    }

    fn render_with_opacity(
        &mut self,
        state: &ViewState,
        renderer: &SharedRenderer,
        opacity: u8,
    ) -> Result<(), String> {
        if !self.visible {
            return Ok(());
        }
        let present_pos = if self.fade.alpha.is_active() {
            self.current_shift_pos()
        } else {
            self.pos
        };
        let height_dp = self.height_dp(state);
        super::hover_render::render_hover_frame_opacity(
            &self.win,
            &mut self.backing,
            present_pos,
            self.scale,
            HOVER_WIDTH_DP,
            height_dp,
            HOVER_RADIUS_DP,
            opacity,
            state,
            renderer,
        )
    }

    #[cfg(test)]
    pub(super) fn anim_timer_armed(&self) -> bool {
        self.anim_timer_armed
    }

    #[cfg(test)]
    pub(super) fn set_test_allow_motion(&mut self, allow: bool) {
        self.allow_motion_in_test = allow;
    }

    #[cfg(test)]
    pub(super) fn fade_alpha(&self) -> f32 {
        self.fade.alpha.value()
    }

    #[cfg(test)]
    pub(super) fn test_render_bot_and_fade(
        &mut self,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        self.set_test_allow_motion(true);
        let anc = (500, 500, 540, 540);
        self.show_for_anchor(anc, (0, 0, 1920, 1040), state, renderer)?;
        assert!(self.anim_timer_armed());
        assert!(!self.should_auto_dismiss((520, 495), anc));
        self.on_anim_timer();
        assert!(self.fade_alpha() > 0.06);
        self.fade_out();
        assert!(self.anim_timer_armed());
        self.hide();
        assert!(!self.anim_timer_armed());
        Ok(())
    }

    #[cfg(test)]
    pub(crate) fn test_render_bgra(
        &mut self,
        state: &ViewState,
        scale: f64,
        renderer: &SharedRenderer,
    ) -> Result<(u32, u32, Vec<u8>), String> {
        self.scale = scale.max(0.5);
        self.pos = (-20_000, -20_000);
        self.visible = true;
        let res = self.render(state, renderer);
        self.visible = false;
        res?;
        let dib = self.backing.active_dib().ok_or("hover dib missing")?;
        let (w, h) = (
            self.backing.active_w.min(dib.width()),
            self.backing.active_h.min(dib.height()),
        );
        let (stride, row_b, src) = (dib.stride_bytes(), w as usize * 4, dib.pixels());
        let mut out = Vec::with_capacity(row_b * h as usize);
        for r in 0..h as usize {
            out.extend_from_slice(&src[r * stride..r * stride + row_b]);
        }
        Ok((w, h, out))
    }

    #[cfg(feature = "ui-snapshot")]
    pub(super) fn snapshot_render_hover(
        &mut self,
        state: &ViewState,
        scale: f64,
        renderer: &SharedRenderer,
    ) -> Result<super::snapshot_hooks::RawSurfaceFrame, String> {
        self.scale = scale.max(0.5);
        self.pos = (-20_000, -20_000);
        self.visible = true;
        let _ = self.render(state, renderer);
        self.visible = false;
        super::snapshot_hooks::extract_frame(&self.backing, false)
    }
}

impl Drop for HoverPreviewSurface {
    fn drop(&mut self) {
        set_layered_hit_pad(self.win.hwnd_key(), None);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::state::fixture_view_state;

    #[test]
    fn hover_preview_clamps_flips_and_releases_on_hide() -> Result<(), String> {
        let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let pos_flip =
            compute_hover_geometry((100, 10, 484, 150), (304, 160), (0, 0, 1920, 1040), 10);
        assert_eq!(pos_flip.1, 160);
        let pos_clamp =
            compute_hover_geometry((0, 900, 100, 1000), (304, 160), (0, 0, 1920, 1040), 10);
        assert!(pos_clamp.0 >= 8);
        let renderer = SharedRenderer::new();
        let state = fixture_view_state(false, false);
        let mut preview = HoverPreviewSurface::new(false)?;
        assert!(!preview.backing_allocated());
        preview.show_for_anchor((500, 500, 884, 668), (0, 0, 1920, 1040), &state, &renderer)?;
        assert!(preview.is_visible() && preview.backing_allocated());
        preview.hide();
        assert!(!preview.is_visible() && !preview.backing_allocated());
        let mut bot_state = (*state).clone();
        bot_state.agents[0].is_bot = true;
        preview.test_render_bot_and_fade(&bot_state, &renderer)?;
        Ok(())
    }
}
