#![forbid(unsafe_code)]

//! Independent Dynamic Island right-click context menu (`WS_EX_LAYERED`, zero idle HWND/GDI).
//! Actions: Pin / Expand / Show Idle / Hide. Creates its Win32 window lazily on open
//! and destroys it immediately on hide so idle `USER`/`GDI` handle counts stay unchanged.

use std::time::Instant;

use tiny_skia::Color;
use tpm_core::presentation::{resolve_palette, EaseKind, Tween1D};

use super::island::IslandSurface;
use super::layered_shadow::{
    content_hit_pt, draw_layered_shadow, inside_content_rrect, pad_px as shadow_pad_px,
    popup_shadow_spec, window_pos_from_content, POPUP_SHADOW_PAD_DP,
};
use super::{
    clamp_to_work_area, clear_active_rect, dp_to_px, dpi_scale_from, flush_text_rows_alpha,
    hex_rgb, hex_rgba, SharedRenderer, SurfaceBacking, TextRow,
};
use crate::render::canvas::{fill_rounded_rect, stroke_rounded_rect};
use crate::render::gradients::{fill_v_grad_rrect, stroke_top_rim};
use crate::render::icons::draw_checkmark;
use crate::state::ViewState;
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::tray_sys::{
    monitor_dpi_for_point, monitor_work_area_for_point, track_mouse_leave,
};
use crate::win32_sys::window::{Win32Window, WindowSpec};

pub const ISLAND_MENU_ANIM_TIMER_ID: usize = 0x606;
const MENU_ANIM_TICK_MS: u32 = 16;
const MENU_FADE_IN_S: f32 = 0.110;
const MENU_SHIFT_DP: f32 = 4.0;

const MENU_W_DP: f64 = 168.0;
const ROW_H_DP: f64 = 28.0;
const PAD_DP: f64 = 6.0;
const RADIUS_DP: f64 = 10.0;
const ROW_RADIUS_DP: f32 = 8.0;

#[derive(Debug, Clone, Copy)]
struct IslandMenuFade {
    alpha: Tween1D,
    shift_dir_y: i8,
}

impl IslandMenuFade {
    const fn new() -> Self {
        Self {
            alpha: Tween1D::new(0.0),
            shift_dir_y: -1,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum IslandMenuAction {
    TogglePin,
    ToggleExpand,
    DockTopCenter,
    ToggleShowIdle,
    Hide,
}

#[derive(Default)]
pub struct IslandMenuSurface {
    win: Option<Win32Window>,
    backing: SurfaceBacking,
    visible: bool,
    pos: (i32, i32),
    last_cursor: (i32, i32),
    scale: f64,
    hover_idx: Option<usize>,
    fade: IslandMenuFade,
    anim_timer_armed: bool,
    last_anim_tick: Option<Instant>,
    reduce_motion: bool,
    items: Vec<(IslandMenuAction, String, bool)>,
}

impl Default for IslandMenuFade {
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
            fade: IslandMenuFade::new(),
            anim_timer_armed: false,
            last_anim_tick: None,
            reduce_motion: false,
            items: Vec::new(),
        }
    }

    pub fn hwnd_key(&self) -> Option<usize> {
        self.win.as_ref().map(|w| w.hwnd_key())
    }

    pub const fn is_visible(&self) -> bool {
        self.visible
    }

    fn motion_bypass(&self) -> bool {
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
                self.fade.alpha.snap(1.0);
                self.present_fade_frame();
            }
        }
    }

    fn kill_anim_timer(&mut self) {
        if self.anim_timer_armed {
            if let Some(ref w) = self.win {
                w.kill_timer(ISLAND_MENU_ANIM_TIMER_ID);
            }
            self.anim_timer_armed = false;
            self.last_anim_tick = None;
        }
    }

    fn current_shift_pos(&self) -> (i32, i32) {
        let t = (1.0 - self.fade.alpha.value()).clamp(0.0, 1.0);
        let dy = (t * MENU_SHIFT_DP * self.scale as f32 * f32::from(self.fade.shift_dir_y)).round()
            as i32;
        (self.pos.0, self.pos.1 + dy)
    }

    fn present_fade_frame(&self) {
        let Some(ref win) = self.win else { return };
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let alpha = (self.fade.alpha.value() * 255.0).round().clamp(1.0, 255.0) as u8;
        if let Err(err) = self.backing.present_layered(
            win,
            window_pos_from_content(self.current_shift_pos(), pad),
            alpha,
        ) {
            crate::logging::log_warn_rate_limited(
                "island_menu",
                "present_fade_err",
                std::time::Duration::from_secs(30),
                &err,
            );
        }
    }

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
        self.present_fade_frame();
        if !active {
            self.kill_anim_timer();
        }
    }

    pub fn show_at(
        &mut self,
        cursor: (i32, i32),
        island: &IslandSurface,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        if self.visible || self.win.is_some() {
            self.hide();
        }
        island.set_menu_open(false);
        let is_dark = state.effective_is_dark();
        let pal = resolve_palette(is_dark);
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
                    "收起灵动岛".to_string()
                } else {
                    "展开灵动岛".to_string()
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
            (IslandMenuAction::Hide, "隐藏灵动岛".to_string(), false),
        ];
        self.hover_idx = None;
        let h_dp = PAD_DP * 2.0 + self.items.len() as f64 * ROW_H_DP;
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
        self.scale = dpi_scale_from(monitor_dpi_for_point(cursor.0, cursor.1));
        let wp = dp_to_px(MENU_W_DP, self.scale);
        let hp = dp_to_px(h_dp, self.scale);
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let work = monitor_work_area_for_point(cursor.0, cursor.1);
        self.pos = clamp_to_work_area(cursor.0, cursor.1, wp, hp, work, 0);
        self.fade.shift_dir_y = if self.pos.1 >= cursor.1 { -1 } else { 1 };
        let (wx, wy) = window_pos_from_content(self.current_shift_pos(), pad);
        w.set_position(wx, wy, wp + pad * 2, hp + pad * 2);
        self.win = Some(w);
        let instant = self.motion_bypass();
        let init_alpha = if instant {
            self.fade.alpha.snap(1.0);
            255u8
        } else {
            self.fade.alpha.snap(0.06);
            self.fade
                .alpha
                .animate_to(1.0, MENU_FADE_IN_S, EaseKind::Enter, false);
            16u8
        };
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
                w.set_timer(ISLAND_MENU_ANIM_TIMER_ID, MENU_ANIM_TICK_MS);
                self.anim_timer_armed = true;
                self.last_anim_tick = Some(Instant::now());
            }
        }
        Ok(())
    }

    pub fn hide(&mut self) {
        self.kill_anim_timer();
        self.fade.alpha.snap(0.0);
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
        self.hide();
        island.set_menu_open(false);
        island.ensure_topmost_if_visible();
    }

    pub fn on_dpi_changed(&mut self, dpi: u32, state: &ViewState, renderer: &SharedRenderer) {
        if dpi >= 48 {
            self.scale = dpi_scale_from(dpi);
        }
        if !self.visible {
            return;
        }
        let h_dp = PAD_DP * 2.0 + self.items.len() as f64 * ROW_H_DP;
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

    pub fn on_mouse_move(
        &mut self,
        x_px: i32,
        y_px: i32,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) {
        if let Some(ref w) = self.win {
            track_mouse_leave(w.hwnd());
        }
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let (cx, cy) = content_hit_pt((x_px, y_px), pad);
        let cw = dp_to_px(MENU_W_DP, self.scale);
        let next = if cx >= 0 && cx < cw {
            self.hit_index(cy + pad)
        } else {
            None
        };
        if next != self.hover_idx {
            self.hover_idx = next;
            let _ = self.render(state, renderer);
        }
    }

    pub fn on_mouse_leave(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        if self.visible && self.hover_idx.take().is_some() {
            let _ = self.render(state, renderer);
        }
    }

    pub fn on_click(&mut self, x_px: i32, y_px: i32) -> Option<IslandMenuAction> {
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let h_dp = PAD_DP * 2.0 + self.items.len() as f64 * ROW_H_DP;
        let cw = dp_to_px(MENU_W_DP, self.scale);
        let ch = dp_to_px(h_dp, self.scale);
        if !inside_content_rrect(
            x_px,
            y_px,
            cw,
            ch,
            pad,
            RADIUS_DP as f32 * self.scale as f32,
        ) {
            self.hide();
            return None;
        }
        let idx = self.hit_index(y_px)?;
        let act = self.items.get(idx).map(|(a, _, _)| *a);
        self.hide();
        act
    }

    pub fn on_key(&mut self, vk: u16) -> Option<IslandMenuAction> {
        let len = self.items.len();
        match vk {
            0x1B => {
                self.hide();
                None
            }
            0x26 if len > 0 => {
                self.hover_idx = Some(match self.hover_idx {
                    Some(i) => (i + len - 1) % len,
                    None => len - 1,
                });
                None
            }
            0x28 if len > 0 => {
                self.hover_idx = Some(match self.hover_idx {
                    Some(i) => (i + 1) % len,
                    None => 0,
                });
                None
            }
            0x24 if len > 0 => {
                self.hover_idx = Some(0);
                None
            }
            0x23 if len > 0 => {
                self.hover_idx = Some(len - 1);
                None
            }
            0x0D | 0x20 => {
                let idx = self.hover_idx?;
                let act = self.items.get(idx).map(|(a, _, _)| *a);
                self.hide();
                act
            }
            _ => None,
        }
    }

    pub fn on_key_redraw(
        &mut self,
        vk: u16,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Option<IslandMenuAction> {
        let prev = self.hover_idx;
        let act = self.on_key(vk);
        if self.visible && self.hover_idx != prev {
            let _ = self.render(state, renderer);
        }
        act
    }

    fn hit_index(&self, y_px: i32) -> Option<usize> {
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let (_, cy_px) = content_hit_pt((0, y_px), pad);
        let y_dp = cy_px as f64 / self.scale.max(0.5);
        if y_dp < PAD_DP {
            return None;
        }
        let idx = ((y_dp - PAD_DP) / ROW_H_DP).floor() as usize;
        (idx < self.items.len()).then_some(idx)
    }

    fn render(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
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
        let Some(ref win) = self.win else {
            return Ok(());
        };
        let is_dark = state.effective_is_dark();
        let pal = resolve_palette(is_dark);
        let s = self.scale as f32;
        let h_dp = PAD_DP * 2.0 + self.items.len() as f64 * ROW_H_DP;
        let cw = dp_to_px(MENU_W_DP, self.scale) as u32;
        let ch = dp_to_px(h_dp, self.scale) as u32;
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let pf = pad as f32;
        let pdp = pf / s;
        let w = cw + (pad as u32) * 2;
        let h = ch + (pad as u32) * 2;
        let radius = RADIUS_DP as f32 * s;
        self.backing.with_single_buffer(
            w,
            h,
            |mut view| {
                clear_active_rect(&mut view, w, h);
                draw_layered_shadow(
                    &mut view,
                    cw,
                    ch,
                    pad,
                    radius,
                    s,
                    popup_shadow_spec(is_dark),
                );
                fill_v_grad_rrect(
                    &mut view,
                    [pf, pf, cw as f32, ch as f32, radius],
                    hex_rgba(pal.card_top, 255),
                    hex_rgba(pal.card_bottom, 255),
                );
                stroke_rounded_rect(
                    &mut view,
                    pf + 0.5,
                    pf + 0.5,
                    cw as f32 - 1.0,
                    ch as f32 - 1.0,
                    (radius - 0.5).max(0.0),
                    1.0,
                    hex_rgba(pal.border, 255),
                );
                stroke_top_rim(
                    &mut view,
                    pf,
                    pf + 0.5,
                    cw as f32,
                    radius,
                    Color::from_rgba8(255, 255, 255, if is_dark { 26 } else { 220 }),
                );
                let mut text_items: Vec<TextRow> = Vec::with_capacity(self.items.len());
                for (i, (_, label, checked)) in self.items.iter().enumerate() {
                    let ry = (PAD_DP + i as f64 * ROW_H_DP) as f32;
                    if self.hover_idx == Some(i) {
                        fill_rounded_rect(
                            &mut view,
                            pf + PAD_DP as f32 * s,
                            pf + ry * s,
                            (MENU_W_DP - PAD_DP * 2.0) as f32 * s,
                            ROW_H_DP as f32 * s,
                            ROW_RADIUS_DP * s,
                            hex_rgba(pal.hover, 255),
                        );
                    }
                    if *checked {
                        draw_checkmark(
                            &mut view,
                            pf + (MENU_W_DP as f32 - 18.0) * s,
                            pf + (ry + ROW_H_DP as f32 * 0.5) * s,
                            10.0 * s,
                            hex_rgba(pal.accent, 255),
                        );
                    }
                    text_items.push((
                        label.clone(),
                        pdp + 12.0,
                        pdp + ry + 6.0,
                        MENU_W_DP as f32 - 38.0,
                        TextRole::Body,
                        11.0,
                        hex_rgb(pal.text),
                    ));
                }
                text_items
            },
            |dib, text_items| {
                flush_text_rows_alpha(dib, renderer.dwrite.as_ref(), &text_items, 20.0, 0, s);
            },
        )?;
        let present_pos = if self.fade.alpha.is_active() {
            self.current_shift_pos()
        } else {
            self.pos
        };
        self.backing
            .present_layered(win, window_pos_from_content(present_pos, pad), opacity)
    }

    #[cfg(test)]
    pub(super) fn hover_idx(&self) -> Option<usize> {
        self.hover_idx
    }
}

#[allow(unused_imports)]
#[cfg(test)]
pub(crate) use super::menu_input::{
    apply_island_menu_action_with_persist, persist_island_show_idle, persist_island_ui_state,
};
pub(crate) use super::menu_input::{handle_island_menu_event, sync_island_ui_state_to_persistence};
