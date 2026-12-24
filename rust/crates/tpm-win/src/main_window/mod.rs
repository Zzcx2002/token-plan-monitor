#![forbid(unsafe_code)]

//! Unified 4-Tab opaque Win32 Main Window shell (`600×500dp`, Win11 titlebar, immediate hide release).

pub mod actions;
mod body_clip;
mod chrome;
pub mod controls;
mod history_filters;
mod history_metered;
mod history_plan;
mod history_table;
mod overview_agents;
mod overview_agents_rows;
mod overview_metered;
mod render_sync;
pub mod settings;
#[cfg(feature = "ui-snapshot")]
pub(crate) mod snapshot_hooks;
pub mod tab_history;
pub mod tab_overview;
pub mod tab_tokens;
mod tokens_charts;
mod tokens_kpi;
mod tokens_legends;
mod tokens_share;
pub mod widgets;

use std::path::PathBuf;
use std::time::Instant;

use tpm_core::presentation::{chrome_button_size, resolve_palette};

use crate::main_window::actions::apply_hit_action;
use crate::main_window::controls::{HitAction, HitRegion, TextBufItem};
use crate::main_window::settings::SettingsState;
use crate::main_window::tab_history::HistoryTabState;
use crate::main_window::tab_overview::OverviewTabState;
use crate::main_window::tab_tokens::TokensTabState;
use crate::render::canvas::ControlState;
use crate::state::ViewState;
use crate::state_m3::{MainTab, MAIN_INITIAL_HEIGHT_DP, MAIN_INITIAL_WIDTH_DP};
use crate::surfaces::{hex_rgb, SharedRenderer, SurfaceBacking};
use crate::win32_sys::edit_host::{EditFieldSpec, EditHost};
use crate::win32_sys::window::{Win32Window, WindowSpec};

pub use crate::main_window::actions::MainWindowAction;
pub const MAIN_COPY_TIMER_ID: usize = 0x3041;
pub const MAIN_SHAKE_TIMER_ID: usize = 0x3042;
pub const MAIN_TOAST_TIMER_ID: usize = 0x3043;

pub struct MainWindowSurface {
    win: Win32Window,
    backing: SurfaceBacking,
    visible: bool,
    pub active_tab: MainTab,
    pub user_locked_width_dp: Option<f64>,
    width_dp: f64,
    height_dp: f64,
    scroll_y: f32,
    content_h: f32,
    hover_pos: Option<(f32, f32)>,
    scroll_dragging: bool,
    scroll_drag_anchor_y: f32,
    scroll_drag_start_y: f32,
    focused_chrome: Option<HitAction>,
    min_state: ControlState,
    max_state: ControlState,
    close_state: ControlState,
    theme_state: ControlState,
    last_chrome_dark: Option<bool>,
    pub overview: OverviewTabState,
    pub tokens: TokensTabState,
    pub history: HistoryTabState,
    pub settings: SettingsState,
    pub export_feedback: Option<(String, bool, Instant)>,
    pending_hotkey_refresh: bool,
    pending_hotkey_tab: Option<MainTab>,
    edit_host: EditHost,
    edits_buf: Vec<EditFieldSpec>,
    data_dir: Option<PathBuf>,
    hits: Vec<HitRegion>,
    texts: Vec<TextBufItem>,
}

impl MainWindowSurface {
    #[inline(never)]
    pub fn new(
        x: i32,
        y: i32,
        saved_size_dp: Option<[f64; 2]>,
        is_dark: bool,
    ) -> Result<Self, String> {
        let palette = resolve_palette(is_dark);
        let (init_w, init_h) = match saved_size_dp {
            Some([w, h]) if w.is_finite() && h.is_finite() => (
                w.max(MAIN_INITIAL_WIDTH_DP.min(MainTab::Overview.min_size_dp().0)),
                h.max(MainTab::Overview.min_size_dp().1),
            ),
            _ => (MAIN_INITIAL_WIDTH_DP, MAIN_INITIAL_HEIGHT_DP),
        };
        let win = Win32Window::create(&WindowSpec {
            title: "Token Plan Monitor",
            x,
            y,
            width: init_w.round() as i32,
            height: init_h.round() as i32,
            layered: false,
            tool_window: false,
            resizable: true,
            is_dark,
            surface_rgb: hex_rgb(palette.surface),
            border_rgb: hex_rgb(palette.border),
            small_round: false,
        })?;
        let scale = win.dpi_scale();
        let (mw, mh) = MainTab::Overview.min_size_dp();
        win.set_min_track_size((mw * scale).round() as i32, (mh * scale).round() as i32);
        win.set_edit_colors(hex_rgb(palette.field), hex_rgb(palette.text));
        win.resize(
            (init_w * scale).round() as i32,
            (init_h * scale).round() as i32,
        );

        Ok(Self {
            win,
            backing: SurfaceBacking::new(),
            visible: false,
            active_tab: MainTab::Overview,
            user_locked_width_dp: None,
            width_dp: init_w,
            height_dp: init_h,
            scroll_y: 0.0,
            content_h: 0.0,
            hover_pos: None,
            scroll_dragging: false,
            scroll_drag_anchor_y: 0.0,
            scroll_drag_start_y: 0.0,
            focused_chrome: None,
            min_state: ControlState::Normal,
            max_state: ControlState::Normal,
            close_state: ControlState::Normal,
            theme_state: ControlState::Normal,
            last_chrome_dark: Some(is_dark),
            overview: OverviewTabState::default(),
            tokens: TokensTabState::default(),
            history: HistoryTabState::default(),
            settings: SettingsState::default(),
            export_feedback: None,
            pending_hotkey_refresh: false,
            pending_hotkey_tab: None,
            edit_host: EditHost::new(),
            edits_buf: Vec::with_capacity(16),
            data_dir: None,
            hits: Vec::with_capacity(64),
            texts: Vec::with_capacity(128),
        })
    }

    #[allow(dead_code)]
    pub fn window(&self) -> &Win32Window {
        &self.win
    }

    pub fn hwnd_key(&self) -> usize {
        self.win.hwnd_key()
    }

    pub const fn is_visible(&self) -> bool {
        self.visible
    }

    #[cfg(feature = "bench-harness")]
    pub const fn backing_allocated(&self) -> bool {
        self.backing.is_allocated()
    }

    #[cfg(test)]
    pub(crate) fn top_bottom_row_alpha_stats(&self) -> Option<crate::surfaces::RowAlphaStats> {
        self.backing.top_bottom_row_alpha_stats()
    }

    pub const fn size_dp(&self) -> (f64, f64) {
        (self.width_dp, self.height_dp)
    }

    pub fn open_tab(
        &mut self,
        tab: MainTab,
        model_filter: Option<String>,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        if tab == MainTab::Tokens {
            if let Some(f) = model_filter {
                self.tokens.model_filter = Some(f);
            }
        }
        self.switch_tab(tab, state, renderer)?;
        if self.visible {
            if self.win.is_minimized() {
                self.win.restore();
            }
        } else {
            self.visible = true;
            self.win.show_activate();
        }
        self.win.focus();
        self.render(state, renderer)?;
        Ok(())
    }

    #[cfg(feature = "bench-harness")]
    pub fn open_tab_no_activate(
        &mut self,
        tab: MainTab,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        self.switch_tab(tab, state, renderer)?;
        if !self.visible {
            self.visible = true;
            self.win.show_no_activate();
        }
        self.render(state, renderer)?;
        Ok(())
    }

    pub fn rect(&self) -> (i32, i32, i32, i32) {
        self.win.get_rect()
    }

    pub fn move_to(&self, x: i32, y: i32) {
        let (l, t, r, b) = self.win.get_rect();
        self.win.set_position(x, y, (r - l).max(1), (b - t).max(1));
    }

    pub fn is_titlebar_drag_zone(&self, x_px: i32, y_px: i32) -> bool {
        body_clip::is_titlebar_drag_zone(self, x_px, y_px)
    }

    pub fn on_size(&mut self, w_px: i32, h_px: i32, state: &ViewState, renderer: &SharedRenderer) {
        body_clip::handle_on_size(self, w_px, h_px, state, renderer);
    }

    /// Switch tab respecting manual resize width lock (`max(locked_w, target_min_w)`).
    pub fn switch_tab(
        &mut self,
        tab: MainTab,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        self.active_tab = tab;
        if tab != MainTab::Settings {
            self.edit_host.hide_all();
        }
        self.scroll_y = 0.0;
        self.overview.plan_dropdown_open = false;
        self.tokens.source_dropdown_open = false;
        self.tokens.model_dropdown_open = false;
        self.history.metric_dropdown_open = false;

        let (min_w, min_h) = tab.min_size_dp();
        let scale = self.win.dpi_scale();
        self.win.set_min_track_size(
            (min_w * scale).round() as i32,
            (min_h * scale).round() as i32,
        );

        let next_w = compute_tab_width_dp(self.width_dp, self.user_locked_width_dp, tab);
        let next_h = self.height_dp.max(min_h);
        if (next_w - self.width_dp).abs() > 0.5 || (next_h - self.height_dp).abs() > 0.5 {
            self.width_dp = next_w;
            self.height_dp = next_h;
            self.win.resize(
                (next_w * scale).round() as i32,
                (next_h * scale).round() as i32,
            );
        }
        if self.visible {
            self.render(state, renderer)?;
        }
        Ok(())
    }

    /// Hide Main Window and IMMEDIATELY release backing `DibSurface`/`Pixmap` and ALL child `EDIT` HWNDs.
    pub fn hide(&mut self) {
        self.visible = false;
        self.scroll_dragging = false;
        self.edit_host.destroy_all();
        self.win.hide();
        self.backing.release();
        self.hits.clear();
        self.texts.clear();
        self.edits_buf.clear();
    }

    pub fn on_user_resize_exit(&mut self) {
        let (l, t, r, b) = self.win.get_rect();
        let scale = self.win.dpi_scale().max(0.5);
        self.width_dp = ((r - l).max(1) as f64) / scale;
        self.height_dp = ((b - t).max(1) as f64) / scale;
        self.user_locked_width_dp = Some(self.width_dp);
    }

    pub fn on_dpi_changed(&mut self, dpi: u32, state: &ViewState, renderer: &SharedRenderer) {
        let scale = crate::surfaces::dpi_scale_from(dpi);
        let (min_w, min_h) = self.active_tab.min_size_dp();
        self.win.set_min_track_size(
            (min_w * scale).round() as i32,
            (min_h * scale).round() as i32,
        );
        if self.visible {
            let _ = self.render(state, renderer);
        }
    }

    /// Honest resize including `SetWindowPos`, returning total elapsed frame ms.
    #[cfg(feature = "bench-harness")]
    pub fn resize_px(
        &mut self,
        width_px: u32,
        height_px: u32,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<f64, String> {
        let t0 = Instant::now();
        let scale = self.win.dpi_scale().max(0.5);
        self.width_dp = width_px.max(1) as f64 / scale;
        self.height_dp = height_px.max(1) as f64 / scale;
        self.win.resize(width_px as i32, height_px as i32);
        self.render(state, renderer)?;
        Ok(t0.elapsed().as_secs_f64() * 1000.0)
    }

    pub fn on_mouse_wheel(&mut self, delta: i16, state: &ViewState, renderer: &SharedRenderer) {
        let max_scroll = (self.content_h - self.viewport_h()).max(0.0);
        if self.active_tab == MainTab::History
            && self.history.table_open
            && body_clip::try_scroll_history_table(self, delta, max_scroll, state)
        {
            if self.visible {
                let _ = self.render(state, renderer);
            }
            return;
        }
        self.scroll_y = (self.scroll_y - (delta as f32 / 120.0) * 44.0).clamp(0.0, max_scroll);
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
        body_clip::handle_mouse_move(self, x_px, y_px, state, renderer);
    }

    pub fn on_mouse_leave(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        body_clip::handle_mouse_leave(self, state, renderer);
    }

    pub fn on_copy_timer(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        self.win.kill_timer(MAIN_COPY_TIMER_ID);
        self.tokens.copied_until = None;
        if self.visible && self.active_tab == MainTab::Tokens {
            let _ = self.render(state, renderer);
        }
    }

    pub fn on_click(
        &mut self,
        x_px: i32,
        y_px: i32,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> MainWindowAction {
        self.scroll_dragging = false;
        let scale = self.win.dpi_scale().max(0.5) as f32;
        let x = x_px as f32 / scale;
        let y = y_px as f32 / scale;
        let hit = self
            .hits
            .iter()
            .rev()
            .find(|r| r.contains(x, y))
            .map(|r| r.action.clone())
            .unwrap_or(HitAction::None);
        body_clip::dismiss_outside_dropdowns(self, &hit);
        let action = apply_hit_action(self, hit, y, state, renderer);
        if self.visible && !matches!(action, MainWindowAction::Hide) {
            let _ = self.render(state, renderer);
        }
        action
    }

    pub fn render(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
        self.render_inner(state, renderer, true)
    }

    #[cfg(test)]
    pub(crate) fn visible_edit_rects(&self) -> Vec<(u16, (i32, i32, i32, i32))> {
        self.edit_host.visible_edit_rects()
    }

    #[cfg(test)]
    pub(crate) fn password_edit_frame_covers_eye_toggle(&self) -> bool {
        let scale = self.win.dpi_scale().max(0.5) as f32;
        self.edits_buf
            .iter()
            .filter(|s| s.password && s.visible)
            .all(|s| s.frame_w_px as f32 > s.w_px as f32 + 16.0 * scale + 10.0)
            && self.edits_buf.iter().any(|s| s.password && s.visible)
    }

    pub fn take_hotkey_refresh(&mut self) -> bool {
        std::mem::take(&mut self.pending_hotkey_refresh)
    }

    pub fn take_hotkey_tab(&mut self) -> Option<MainTab> {
        self.pending_hotkey_tab.take()
    }

    pub(super) fn viewport_h(&self) -> f32 {
        let cm = chrome_button_size(self.width_dp);
        (self.height_dp as f32 - (cm.height_dp as f32 + 48.0) - 8.0).max(40.0)
    }
}
pub use crate::main_window::body_clip::compute_tab_width_dp;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn width_lock_preserves_manual_width_across_tab_switches() {
        assert_eq!(
            compute_tab_width_dp(600.0, Some(720.0), MainTab::Overview),
            720.0
        );
        assert_eq!(
            compute_tab_width_dp(600.0, Some(400.0), MainTab::Tokens),
            520.0
        );
        assert_eq!(
            compute_tab_width_dp(400.0, Some(400.0), MainTab::Settings),
            600.0
        );
        assert_eq!(compute_tab_width_dp(380.0, None, MainTab::History), 480.0);
    }

    #[test]
    fn hover_move_sets_crosshair_and_leave_clears_it() -> Result<(), String> {
        let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let (r, st) = (
            SharedRenderer::new(),
            crate::state::fixture_m3_view_state(true),
        );
        let mut mw = MainWindowSurface::new(40, 40, None, true)?;
        mw.open_tab(MainTab::History, None, &st, &r)?;
        let (tx, ty) = mw
            .hits
            .iter()
            .find(|h| h.tooltip.is_some())
            .map(|h| (h.x + h.w * 0.5, h.y + h.h * 0.5))
            .ok_or("missing tooltip")?;
        let s = mw.win.dpi_scale() as f32;
        mw.on_mouse_move((tx * s) as i32, (ty * s) as i32, &st, &r);
        assert!(mw.history.hover_x_dp.is_some());
        mw.on_mouse_leave(&st, &r);
        assert!(mw.history.hover_x_dp.is_none() && mw.hover_pos.is_none());
        mw.hide();
        Ok(())
    }
}
