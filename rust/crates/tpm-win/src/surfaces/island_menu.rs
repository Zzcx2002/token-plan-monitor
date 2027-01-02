#![forbid(unsafe_code)]

//! Independent Dynamic Island right-click context menu (`WS_EX_LAYERED`, zero idle HWND/GDI).
//! Actions: Pin / Expand / Show Idle / Hide. Creates its Win32 window lazily on open
//! and destroys it immediately on hide so idle `USER`/`GDI` handle counts stay unchanged.

use super::island::IslandSurface;
use super::layered_popup_fade::{
    FadeStepOutcome, LayeredPopupFade, LayeredPopupFadeConfig, ReduceMotionOutcome,
};
use super::layered_shadow::{
    pad_px as shadow_pad_px, window_pos_from_content, POPUP_SHADOW_PAD_DP,
};
use super::{
    clamp_to_work_area, dp_to_px, dpi_scale_from, hex_rgb, SharedRenderer, SurfaceBacking,
};
use crate::state::ViewState;
use crate::win32_sys::tray_sys::{monitor_dpi_for_point, monitor_work_area_for_point};
use crate::win32_sys::window::{Win32Window, WindowSpec};

pub const ISLAND_MENU_ANIM_TIMER_ID: usize = 0x606;
const MENU_ANIM_TICK_MS: u32 = 15;
const MENU_FADE_IN_S: f32 = 0.110;
const MENU_FADE_OUT_S: f32 = 0.085;
const MENU_SHIFT_DP: f32 = 4.0;

pub(super) const MENU_W_DP: f64 = 168.0;
pub(super) const ROW_H_DP: f64 = 28.0;
pub(super) const PAD_DP: f64 = 6.0;
pub(super) const SEP_AFTER_IDX: usize = 2;
pub(super) const SEP_H_DP: f64 = 9.0;
pub(super) const RADIUS_DP: f64 = 10.0;
pub(super) const ROW_RADIUS_DP: f32 = 8.0;

pub(super) fn menu_height_dp(n: usize) -> f64 {
    PAD_DP * 2.0 + n as f64 * ROW_H_DP + if n > SEP_AFTER_IDX + 1 { SEP_H_DP } else { 0.0 }
}

pub(super) fn row_top_dp(i: usize) -> f64 {
    PAD_DP + i as f64 * ROW_H_DP + if i > SEP_AFTER_IDX { SEP_H_DP } else { 0.0 }
}

const ISLAND_MENU_FADE_CFG: LayeredPopupFadeConfig = LayeredPopupFadeConfig {
    timer_id: ISLAND_MENU_ANIM_TIMER_ID,
    tick_ms: MENU_ANIM_TICK_MS,
    shift_dp: MENU_SHIFT_DP,
    fade_in_s: MENU_FADE_IN_S,
    fade_out_s: MENU_FADE_OUT_S,
    log_tag: "island_menu",
};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum IslandMenuAction {
    TogglePin,
    ToggleExpand,
    DockTopCenter,
    ToggleShowIdle,
    Hide,
}

pub struct IslandMenuSurface {
    win: Option<Win32Window>,
    backing: SurfaceBacking,
    visible: bool,
    pos: (i32, i32),
    last_cursor: (i32, i32),
    scale: f64,
    hover_idx: Option<usize>,
    pressed_idx: Option<usize>,
    fade: LayeredPopupFade,
    items: Vec<(IslandMenuAction, String, bool)>,
}

impl Default for IslandMenuSurface {
    fn default() -> Self {
        Self::new()
    }
}

impl IslandMenuSurface {
    pub const fn new() -> Self {
        Self {
            win: None,
            backing: SurfaceBacking::new(),
            visible: false,
            pos: (0, 0),
            last_cursor: (0, 0),
            scale: 1.0,
            hover_idx: None,
            pressed_idx: None,
            fade: LayeredPopupFade::new(ISLAND_MENU_FADE_CFG, -1),
            items: Vec::new(),
        }
    }

    pub fn hwnd_key(&self) -> Option<usize> {
        self.win.as_ref().map(|w| w.hwnd_key())
    }

    pub const fn is_visible(&self) -> bool {
        self.visible
    }

    #[cfg(test)]
    pub(crate) const fn scale(&self) -> f64 {
        self.scale
    }

    #[cfg(test)]
    pub(crate) fn shadow_pad_px(&self) -> i32 {
        shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale)
    }

    #[cfg_attr(not(test), allow(dead_code))]
    pub fn set_reduce_motion(&mut self, reduce: bool) {
        if self
            .fade
            .set_reduce_motion(self.win.as_ref(), self.visible, reduce, false)
            == ReduceMotionOutcome::SnapAndPresent
        {
            if let Some(ref win) = self.win {
                self.fade
                    .present_frame(&self.backing, win, self.pos, self.scale, true);
            }
        }
    }

    pub fn begin_fade_out(&mut self) {
        if self
            .fade
            .begin_fade_out(self.win.as_ref(), self.visible, true)
        {
            self.hide();
            return;
        }
        self.pressed_idx = None;
    }

    pub fn on_anim_timer(&mut self) {
        match self.fade.step_timer(self.win.as_ref(), self.visible, true) {
            FadeStepOutcome::ShouldHide => {
                if self.visible {
                    self.hide();
                }
            }
            FadeStepOutcome::PresentAndContinue | FadeStepOutcome::PresentAndSettled => {
                if let Some(ref win) = self.win {
                    self.fade
                        .present_frame(&self.backing, win, self.pos, self.scale, true);
                }
            }
        }
    }

    #[cfg(test)]
    pub(crate) fn advance_anim_for_test(&mut self, ms: u64) {
        self.fade.backdate_tick(ms);
        self.on_anim_timer();
    }

    pub fn show_at(
        &mut self,
        cursor: (i32, i32),
        island: &IslandSurface,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        let instant = self.fade.motion_bypass();
        let reuse_fade = self.visible && self.fade.fading_out && !instant && self.win.is_some();
        if !reuse_fade && (self.visible || self.win.is_some()) {
            self.hide();
        }
        let live_alpha = reuse_fade.then(|| self.fade.alpha.value().clamp(0.06, 1.0));
        self.fade.fading_out = false;
        self.pressed_idx = None;
        island.set_menu_open(false);
        let is_dark = state.effective_is_dark();
        let pid = crate::render::palette_presets::palette_id_for_state(state);
        let _palette_guard = crate::render::palette_presets::PaletteFrameGuard::enter(pid);
        let pal = crate::render::palette_presets::resolve_palette_preset(is_dark, pid);
        self.last_cursor = cursor;
        self.items = vec![
            (
                IslandMenuAction::TogglePin,
                if island.is_pinned_pub() {
                    "取消固定".to_string()
                } else {
                    "固定展开".to_string()
                },
                island.is_pinned_pub(),
            ),
            (
                IslandMenuAction::ToggleExpand,
                if island.is_expanded() {
                    "收起悬浮胶囊".to_string()
                } else {
                    "展开悬浮胶囊".to_string()
                },
                false,
            ),
            (
                IslandMenuAction::DockTopCenter,
                "吸附到顶部中央".to_string(),
                false,
            ),
            (
                IslandMenuAction::ToggleShowIdle,
                "空闲时常显".to_string(),
                state.agent_island_show_idle,
            ),
            (IslandMenuAction::Hide, "隐藏悬浮胶囊".to_string(), false),
        ];
        self.hover_idx = None;
        let h_dp = menu_height_dp(self.items.len());
        self.scale = dpi_scale_from(monitor_dpi_for_point(cursor.0, cursor.1));
        let wp = dp_to_px(MENU_W_DP, self.scale);
        let hp = dp_to_px(h_dp, self.scale);
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let work = monitor_work_area_for_point(cursor.0, cursor.1);
        self.pos = clamp_to_work_area(cursor.0, cursor.1, wp, hp, work, 0);
        let shift_dir = if self.pos.1 >= cursor.1 { -1 } else { 1 };
        let (init_alpha, instant) = self.fade.prepare_show(shift_dir, live_alpha);
        let (wx, wy) =
            window_pos_from_content(self.fade.current_shift_pos(self.pos, self.scale), pad);
        if let Some(w) = self.win.as_ref().filter(|_| reuse_fade) {
            w.set_position(wx, wy, wp + pad * 2, hp + pad * 2);
        } else {
            let w = Win32Window::create(&WindowSpec {
                title: "TPM Island Menu",
                x: cursor.0,
                y: cursor.1,
                width: MENU_W_DP.round() as i32,
                height: h_dp.round() as i32,
                layered: true,
                tool_window: true,
                resizable: false,
                is_dark,
                surface_rgb: hex_rgb(pal.card),
                border_rgb: hex_rgb(pal.border),
                small_round: false,
            })?;
            w.set_topmost(true);
            w.set_position(wx, wy, wp + pad * 2, hp + pad * 2);
            self.win = Some(w);
        }
        self.visible = true;
        if let Err(err) = self.render_with_opacity(state, renderer, init_alpha) {
            self.hide();
            island.set_menu_open(false);
            island.ensure_topmost_if_visible();
            return Err(err);
        }
        island.set_menu_open(true);
        if let Some(ref w) = self.win {
            w.show_activate();
            w.focus();
            if !instant {
                self.fade.arm_timer(Some(w), true);
            }
        }
        Ok(())
    }

    pub fn hide(&mut self) {
        self.fade.reset_hidden(self.win.as_ref());
        self.pressed_idx = None;
        if let Some(w) = self.win.take() {
            self.backing.hide_surface(&w, &mut self.visible);
            drop(w);
        } else {
            self.backing.release();
            self.visible = false;
        }
        self.hover_idx = None;
    }

    #[allow(dead_code)]
    pub fn on_kill_focus(&mut self, island: &IslandSurface) {
        self.begin_fade_out();
        if !self.visible {
            island.set_menu_open(false);
            island.ensure_topmost_if_visible();
        }
    }

    pub fn on_dpi_changed(&mut self, dpi: u32, state: &ViewState, renderer: &SharedRenderer) {
        if dpi >= 48 {
            self.scale = dpi_scale_from(dpi);
        }
        if !self.visible {
            return;
        }
        let h_dp = menu_height_dp(self.items.len());
        let wp = dp_to_px(MENU_W_DP, self.scale);
        let hp = dp_to_px(h_dp, self.scale);
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let work = monitor_work_area_for_point(self.last_cursor.0, self.last_cursor.1);
        self.pos = clamp_to_work_area(self.last_cursor.0, self.last_cursor.1, wp, hp, work, 0);
        if let Some(ref w) = self.win {
            let (wx, wy) = window_pos_from_content(self.pos, pad);
            w.set_position(wx, wy, wp + pad * 2, hp + pad * 2);
        }
        let _ = self.render(state, renderer);
    }

    pub fn on_theme_changed(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        if self.visible {
            let _ = self.render(state, renderer);
        }
    }

    fn render(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
        let opacity = self.fade.active_opacity();
        self.render_with_opacity(state, renderer, opacity)
    }

    fn render_with_opacity(
        &mut self,
        state: &ViewState,
        renderer: &SharedRenderer,
        opacity: u8,
    ) -> Result<(), String> {
        let Some(ref win) = self.win else {
            return Ok(());
        };
        let pad = super::surface_chrome::render_island_menu_backing(
            &mut self.backing,
            &self.items,
            self.hover_idx,
            self.pressed_idx,
            self.scale,
            state,
            renderer,
        )?;
        let present_pos = self.fade.present_pos(self.pos, self.scale);
        self.backing
            .present_layered(win, window_pos_from_content(present_pos, pad), opacity)
    }
}

#[path = "island_menu_input.rs"]
mod input;

#[allow(unused_imports)]
#[cfg(test)]
pub(crate) use super::menu_input::{
    apply_island_menu_action_with_persist, persist_island_show_idle, persist_island_ui_state,
};
pub(crate) use super::menu_input::{handle_island_menu_event, sync_island_ui_state_to_persistence};
