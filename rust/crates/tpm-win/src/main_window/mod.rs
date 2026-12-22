#![forbid(unsafe_code)]

//! Unified 4-Tab opaque Win32 Main Window shell:
//! - Initial size `600×500dp`, exact `MAIN_VIEW_MINIMUMS` via `WM_GETMINMAXINFO`
//! - Manual resize width lock (`user_locked_width`, never shrinks on tab switch)
//! - `window_geometry.json` atomic persistence (`"main"` key)
//! - Win11 titlebar (`46×32dp` / `<420dp` `38×30dp`, `#C42B1C`/`#B22417` close, `2px` `HTTOPRIGHT` lip,
//!   `28×26dp` `ThemeIconButton`, `2dp` focus bar `30%–70%`)
//! - `SegmentedBar` nav (`32dp` height, `10dp` radius, `概览` / `Token 统计` / `用量历史` / `设置`)
//! - Releases backing `DibSurface`/`Pixmap` IMMEDIATELY on `hide()`.

pub mod actions;
pub mod controls;
mod history_metered;
mod history_table;
mod overview_agents;
pub mod settings;
pub mod tab_history;
pub mod tab_overview;
pub mod tab_tokens;
mod tokens_charts;
mod tokens_kpi;
pub mod widgets;

use std::path::PathBuf;
use std::time::Instant;

use tpm_core::presentation::{chrome_button_size, resolve_palette};

use crate::main_window::actions::{apply_hit_action, draw_titlebar_and_nav, update_hover_state};
use crate::main_window::controls::{
    draw_fluent_scrollbar, draw_hover_tooltip, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::settings::{render_settings_tab, SettingsState};
use crate::main_window::tab_history::{render_history_tab, HistoryTabState};
use crate::main_window::tab_overview::{render_overview_tab, OverviewTabState};
use crate::main_window::tab_tokens::{render_tokens_tab, TokensTabState};
use crate::render::canvas::ControlState;
use crate::state::ViewState;
use crate::state_m3::{MainTab, MAIN_INITIAL_HEIGHT_DP, MAIN_INITIAL_WIDTH_DP};
use crate::surfaces::{fill_active_rect, hex_rgb, SharedRenderer, SurfaceBacking};
use crate::win32_sys::dwrite::TextDrawItem;
use crate::win32_sys::edit_host::{EditFieldSpec, EditHost};
use crate::win32_sys::window::{Win32Window, WindowSpec};

pub const MAIN_COPY_TIMER_ID: usize = 0x3041;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum MainWindowAction {
    None,
    Hide,
    ToggleTheme,
    SetTheme(String),
    ToggleCardStyle,
    ToggleTopmost,
    RefreshNow,
    HookupMenu(usize),
    ExportReady { kind: String, contents: String },
}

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
    close_state: ControlState,
    theme_state: ControlState,
    last_chrome_dark: Option<bool>,
    overview: OverviewTabState,
    tokens: TokensTabState,
    history: HistoryTabState,
    pub settings: SettingsState,
    edit_host: EditHost,
    edits_buf: Vec<EditFieldSpec>,
    data_dir: Option<PathBuf>,
    hits: Vec<HitRegion>,
    texts: Vec<TextBufItem>,
}

impl MainWindowSurface {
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
            close_state: ControlState::Normal,
            theme_state: ControlState::Normal,
            last_chrome_dark: Some(is_dark),
            overview: OverviewTabState::default(),
            tokens: TokensTabState::default(),
            history: HistoryTabState::default(),
            settings: SettingsState::default(),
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

    pub const fn backing_allocated(&self) -> bool {
        self.backing.is_allocated()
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
        if !self.visible {
            self.visible = true;
            self.win.show_activate();
        }
        self.win.focus();
        self.render(state, renderer)?;
        Ok(())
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
        let scale = (dpi as f64 / 96.0).max(0.75);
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
        let step = -(delta as f32 / 120.0) * 44.0;
        self.scroll_y = (self.scroll_y + step).clamp(0.0, max_scroll);
        if self.active_tab == MainTab::History && self.history.table_open {
            if let Some(m3) = state.m3.as_ref() {
                let total = match self.history.mode {
                    crate::state_m3::HistoryMode::Plans => m3
                        .history
                        .cycles
                        .iter()
                        .map(|c| c.samples.len())
                        .sum::<usize>(),
                    crate::state_m3::HistoryMode::Metered => m3.history.metered_points.len(),
                };
                if max_scroll <= 1.0 && total > 8 {
                    let next =
                        self.history.table_scroll_row as isize + if delta < 0 { 1 } else { -1 };
                    self.history.table_scroll_row =
                        next.clamp(0, total.saturating_sub(8) as isize) as usize;
                }
            }
        }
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
        let scale = self.win.dpi_scale().max(0.5) as f32;
        let x = x_px as f32 / scale;
        let y = y_px as f32 / scale;
        let prev_pos = self.hover_pos.replace((x, y));

        if self.scroll_dragging {
            let vh = self.viewport_h().max(1.0);
            let max_s = (self.content_h - vh).max(0.0);
            if max_s > 0.0 {
                let dy = y - self.scroll_drag_anchor_y;
                self.scroll_y =
                    (self.scroll_drag_start_y + dy * (self.content_h / vh)).clamp(0.0, max_s);
                let _ = self.render(state, renderer);
            }
            return;
        }

        let m = chrome_button_size(self.width_dp);
        let bw = m.width_dp as f32;
        let bh = m.height_dp as f32;
        let w = self.width_dp as f32;
        let lip = m.edge_lip_px as f32 / scale;
        let in_close = x >= w - bw && x <= w - lip && y >= lip && y <= bh;
        let in_theme = x >= w - 3.0 * bw - m.theme_width_dp as f32 - 4.0
            && x <= w - 3.0 * bw - 4.0
            && y >= (bh - m.theme_height_dp as f32) * 0.5
            && y <= (bh + m.theme_height_dp as f32) * 0.5;
        let next_close = if in_close {
            ControlState::Hover
        } else {
            ControlState::Normal
        };
        let next_theme = if in_theme {
            ControlState::Hover
        } else {
            ControlState::Normal
        };
        let changed = next_close != self.close_state || next_theme != self.theme_state;
        self.close_state = next_close;
        self.theme_state = next_theme;
        let dirty = update_hover_state(self, x, y, prev_pos) || changed;
        if dirty && self.visible {
            let _ = self.render(state, renderer);
        }
    }

    /// Clear hover crosshair & tooltip on `WM_MOUSELEAVE` and repaint if anything was active.
    pub fn on_mouse_leave(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        let h0 = self.hover_pos.take().is_some();
        let h1 = self.tokens.hover_x_dp.take().is_some();
        let h2 = self.history.hover_x_dp.take().is_some();
        let had_hover = h0
            || h1
            || h2
            || self.close_state != ControlState::Normal
            || self.theme_state != ControlState::Normal;
        self.close_state = ControlState::Normal;
        self.theme_state = ControlState::Normal;
        self.scroll_dragging = false;
        if had_hover && self.visible {
            let _ = self.render(state, renderer);
        }
    }

    /// Single-shot timer callback reverting `"✓ 已复制"` back to `"复制摘要"` after 1500ms.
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

        let action = apply_hit_action(self, hit, y, state, renderer);
        if self.visible && !matches!(action, MainWindowAction::Hide) {
            let _ = self.render(state, renderer);
        }
        action
    }

    pub fn render(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
        let scale = self.win.dpi_scale().max(0.5) as f32;
        let is_dark = state.effective_is_dark();
        let palette = resolve_palette(is_dark);
        let w_dp = self.width_dp.max(240.0) as f32;
        let h_dp = self.height_dp.max(200.0) as f32;
        let w_px = (w_dp * scale).round().max(1.0) as u32;
        let h_px = (h_dp * scale).round().max(1.0) as u32;

        if self.last_chrome_dark != Some(is_dark) {
            self.win.set_surface_rgb(hex_rgb(palette.surface));
            self.win
                .set_edit_colors(hex_rgb(palette.field), hex_rgb(palette.text));
            self.win
                .update_chrome(is_dark, hex_rgb(palette.border), false);
            self.last_chrome_dark = Some(is_dark);
        }

        let (dib, pm) = self.backing.ensure(w_px, h_px)?;
        fill_active_rect(pm, w_px, h_px, hex_rgb(palette.surface));

        self.hits.clear();
        self.texts.clear();
        self.edits_buf.clear();
        let now = Instant::now();
        let mut pmut = pm.as_mut();

        let (body_y, content_w) = draw_titlebar_and_nav(
            &mut pmut,
            &mut self.texts,
            &mut self.hits,
            self.width_dp,
            w_dp,
            scale,
            palette,
            is_dark,
            self.active_tab,
            self.close_state,
            self.theme_state,
            self.focused_chrome.as_ref(),
            self.win.is_maximized(),
        );
        self.content_h = match self.active_tab {
            MainTab::Overview => render_overview_tab(
                &mut pmut,
                &mut self.texts,
                &mut self.hits,
                state,
                &self.overview,
                renderer.icons,
                16.0,
                body_y,
                content_w,
                h_dp,
                self.scroll_y,
                scale,
                palette,
            ),
            MainTab::Tokens => render_tokens_tab(
                &mut pmut,
                &mut self.texts,
                &mut self.hits,
                state,
                &self.tokens,
                renderer.icons,
                16.0,
                body_y,
                content_w,
                self.scroll_y,
                scale,
                palette,
                now,
            ),
            MainTab::History => render_history_tab(
                &mut pmut,
                &mut self.texts,
                &mut self.hits,
                state,
                &self.history,
                16.0,
                body_y,
                content_w,
                self.scroll_y,
                scale,
                palette,
            ),
            MainTab::Settings => render_settings_tab(
                &mut pmut,
                &mut self.texts,
                &mut self.hits,
                &mut self.edits_buf,
                state,
                &self.settings,
                Some(renderer.icons),
                16.0,
                body_y,
                content_w,
                self.scroll_y,
                (h_dp - body_y - 8.0).max(40.0),
                scale,
                palette,
            ),
        };

        let vh = (h_dp - body_y - 8.0).max(40.0);
        draw_fluent_scrollbar(
            &mut pmut,
            &mut self.hits,
            w_dp - 10.0,
            body_y,
            vh,
            self.content_h,
            self.scroll_y,
            scale,
            self.hover_pos.is_some_and(|(hx, _)| hx >= w_dp - 18.0),
            self.scroll_dragging,
            palette,
        );

        if let Some((hx, hy)) = self.hover_pos {
            if let Some(lines) = self
                .hits
                .iter()
                .rev()
                .find(|r| r.contains(hx, hy) && r.tooltip.is_some())
                .and_then(|r| r.tooltip.as_deref())
            {
                draw_hover_tooltip(
                    &mut pmut,
                    &mut self.texts,
                    lines,
                    hx,
                    hy,
                    w_dp,
                    h_dp,
                    scale,
                    palette,
                );
            }
        }

        let pm_w = pm.width();
        dib.copy_from_rgba_premul_strided(pm.data(), pm_w, w_px, h_px);
        if let Some(dw) = renderer.dwrite.as_ref() {
            let draw_items: Vec<TextDrawItem<'_>> =
                self.texts.iter().map(TextBufItem::as_draw_item).collect();
            let _ = dw.draw_text_cleartype_batch_dpi(dib, &draw_items, scale);
        }
        let res = self.backing.present_opaque(&self.win);
        if self.active_tab == MainTab::Settings && self.visible {
            self.edit_host
                .sync_fields(self.win.hwnd(), &self.edits_buf, scale);
            if let Some(fid) = self.settings.pending_focus_field.take() {
                let _ = self.edit_host.focus_field(fid);
            }
        }
        res
    }

    fn viewport_h(&self) -> f32 {
        let cm = chrome_button_size(self.width_dp);
        (self.height_dp as f32 - (cm.height_dp as f32 + 48.0) - 8.0).max(40.0)
    }
}

/// Pure width-lock policy: switching tabs never shrinks a manually locked width.
pub fn compute_tab_width_dp(cur_w: f64, user_locked_w: Option<f64>, target: MainTab) -> f64 {
    let (min_w, _) = target.min_size_dp();
    match user_locked_w {
        Some(locked) => locked.max(min_w),
        None => cur_w.max(min_w),
    }
}
