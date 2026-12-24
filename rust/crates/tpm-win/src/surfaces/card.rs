#![forbid(unsafe_code)]

//! Desktop Floating Card (`WS_EX_LAYERED`-free opaque `HWND` + `DWMWCP_ROUND` + `BitBlt`).
//! Single shared chrome geometry source for `hit_test`, `set_hover`, and `render_inner`.

use std::cell::Cell;
use tpm_core::presentation::layout::{
    card_min_size_dp, card_min_track_px, CardLayoutMode, CardLayoutSpec,
};
use tpm_core::presentation::{resolve_palette, CARD_MIN_HEIGHT, CARD_MIN_WIDTH, PULSE_INTERVAL_MS};

pub const CARD_SPINNER_TIMER_ID: usize = 0x511;

pub(crate) use super::card_chips::card_min_size_for;
use super::card_chips::{
    card_has_agents, card_layout_mode_for, is_single_card_mode, resolve_mode_transition_height,
};
use super::card_chrome::{card_chrome_layout, draw_card_header_chrome_centered};
use super::card_render::draw_card_body_centered;
use super::{
    clamp_to_work_area, dp_to_px, dpi_scale_from, fill_active_rect, flush_text_rows, hex_rgb,
    SharedRenderer, SurfaceBacking, TextRow,
};
use crate::state::{CardPlanMode, CardTabMode, ViewState};
use crate::win32_sys::window::{Win32Window, WindowSpec};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CardHitAction {
    None,
    ThemeToggle,
    Refresh,
    ModePlans,
    ModeMetered,
    ToggleStyle,
    PrevPlan,
    NextPlan,
    PlanRow(usize),
    MeteredRow(usize),
    AgentFooter,
}

type MinTrackCache = (CardLayoutMode, bool, u64, i32, i32, (i32, i32, i32, i32));
type MinTrackSync = (
    CardLayoutMode,
    CardLayoutSpec,
    i32,
    i32,
    (i32, i32, i32, i32),
);

pub struct DesktopCardSurface {
    win: Win32Window,
    backing: SurfaceBacking,
    visible: bool,
    width_dp: f64,
    height_dp: f64,
    scale: f64,
    is_dark: bool,
    topmost: bool,
    hovered_theme: bool,
    hovered_refresh: bool,
    row_hits: Vec<(f64, f64, CardHitAction)>,
    can_page: bool,
    has_agent_footer: bool,
    prev_single_mode: bool,
    single_card_height_dp: Option<f64>,
    spinner_frame: usize,
    spinner_timer_armed: bool,
    reduce_motion: bool,
    min_track_cache: Cell<Option<MinTrackCache>>,
}

impl DesktopCardSurface {
    #[inline(never)]
    pub fn new(
        x: i32,
        y: i32,
        width_dp: u32,
        height_dp: u32,
        is_dark: bool,
        topmost: bool,
    ) -> Result<Self, String> {
        let pal = resolve_palette(is_dark);
        let w = width_dp.max(CARD_MIN_WIDTH as u32) as f64;
        let h = height_dp.max(CARD_MIN_HEIGHT as u32) as f64;
        let win = Win32Window::create_with_topmost(
            &WindowSpec {
                title: "Token Plan Monitor Card",
                x,
                y,
                width: w as i32,
                height: h as i32,
                layered: false,
                tool_window: true,
                resizable: true,
                is_dark,
                surface_rgb: hex_rgb(pal.surface),
                border_rgb: hex_rgb(pal.border),
                small_round: false,
            },
            topmost,
        )?;
        let scale = win.dpi_scale();
        let w_px = dp_to_px(w, scale);
        let h_px = dp_to_px(h, scale);
        if (scale - 1.0).abs() > 0.01 {
            win.resize(w_px, h_px);
        }
        let work = crate::win32_sys::tray_sys::monitor_work_area_for_window(win.hwnd());
        let (work_w, work_h) = ((work.2 - work.0).max(1), (work.3 - work.1).max(1));
        let init_spec = card_min_size_dp(CardLayoutMode::Empty, false);
        win.set_min_track_size(
            card_min_track_px(init_spec.min_w_dp, scale).min(work_w),
            card_min_track_px(init_spec.min_h_dp, scale).min(work_h),
        );
        let (l, t, r, b) = win.get_rect();
        let (rw, rh) = ((r - l).max(w_px), (b - t).max(h_px));
        let (nx, ny) = clamp_to_work_area(l, t, rw, rh, work, 8);
        if nx != l || ny != t {
            win.set_position(nx, ny, rw, rh);
        }
        win.set_topmost(topmost);
        Ok(Self {
            win,
            backing: SurfaceBacking::new(),
            visible: false,
            width_dp: w,
            height_dp: h,
            scale,
            is_dark,
            topmost,
            hovered_theme: false,
            hovered_refresh: false,
            row_hits: Vec::new(),
            can_page: false,
            has_agent_footer: false,
            prev_single_mode: true,
            single_card_height_dp: None,
            spinner_frame: 0,
            spinner_timer_armed: false,
            reduce_motion: false,
            min_track_cache: Cell::new(None),
        })
    }

    pub const fn window(&self) -> &Win32Window {
        &self.win
    }

    pub fn hwnd_key(&self) -> usize {
        self.win.hwnd_key()
    }

    pub const fn is_visible(&self) -> bool {
        self.visible
    }

    #[cfg(test)]
    pub(crate) fn top_bottom_row_alpha_stats(&self) -> Option<crate::surfaces::RowAlphaStats> {
        self.backing.top_bottom_row_alpha_stats()
    }

    #[cfg(test)]
    pub const fn backing_allocated(&self) -> bool {
        self.backing.is_allocated()
    }

    pub fn rect(&self) -> (i32, i32, i32, i32) {
        self.win.get_rect()
    }

    pub fn move_to(&self, x: i32, y: i32) {
        let (l, t, r, b) = self.win.get_rect();
        self.win.set_position(x, y, (r - l).max(1), (b - t).max(1));
        self.min_track_cache.set(None);
    }

    pub fn invalidate_min_track_cache(&mut self) {
        self.min_track_cache.set(None);
    }

    /// Apply dynamic `WM_GETMINMAXINFO` minimum track size clamped to monitor work area.
    pub(crate) fn apply_min_track_for(
        &self,
        spec: CardLayoutSpec,
    ) -> (i32, i32, (i32, i32, i32, i32)) {
        let work = crate::win32_sys::tray_sys::monitor_work_area_for_window(self.win.hwnd());
        let min_w = card_min_track_px(spec.min_w_dp, self.scale).min((work.2 - work.0).max(1));
        let min_h = card_min_track_px(spec.min_h_dp, self.scale).min((work.3 - work.1).max(1));
        self.win.set_min_track_size(min_w, min_h);
        (min_w, min_h, work)
    }

    pub(crate) fn sync_min_track_for_state(&mut self, state: &ViewState) -> MinTrackSync {
        self.scale = self.win.dpi_scale().max(0.5);
        let mode = card_layout_mode_for(state);
        let has_agents = card_has_agents(state);
        let scale_bits = self.scale.to_bits();
        self.can_page = state.card_tab_mode == CardTabMode::Plans
            && state.card_plan_mode == CardPlanMode::Single
            && state.accounts.len() > 1;
        let spec = card_min_size_dp(mode, has_agents);
        if let Some((cm, ca, cb, mw, mh, w)) = self.min_track_cache.get() {
            if cm == mode && ca == has_agents && cb == scale_bits {
                return (mode, spec, mw, mh, w);
            }
        }
        let (mw, mh, w) = self.apply_min_track_for(spec);
        self.min_track_cache
            .set(Some((mode, has_agents, scale_bits, mw, mh, w)));
        (mode, spec, mw, mh, w)
    }

    pub fn sync_size_from_window(&mut self) -> (u32, u32) {
        let (l, t, r, b) = self.win.get_rect();
        self.sync_client_dp((r - l).max(1), (b - t).max(1));
        (self.width_dp.round() as u32, self.height_dp.round() as u32)
    }

    fn sync_client_dp(&mut self, fw: i32, fh: i32) -> (u32, u32) {
        let (cw, ch) = self.win.get_client_size();
        let (rw, rh) = if cw > 0 && ch > 0 {
            (cw, ch)
        } else {
            (fw.max(1), fh.max(1))
        };
        let scale = self.scale.max(0.5);
        self.width_dp = rw as f64 / scale;
        self.height_dp = rh as f64 / scale;
        (rw as u32, rh as u32)
    }

    pub fn show(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
        self.visible = true;
        self.invalidate_min_track_cache();
        self.sync_theme(state.effective_is_dark());
        let (mode, spec, min_w, min_h, work) = self.sync_min_track_for_state(state);
        let (work_w, work_h) = ((work.2 - work.0).max(1), (work.3 - work.1).max(1));
        let w_px = card_min_track_px(self.width_dp.max(spec.min_w_dp), self.scale)
            .max(min_w)
            .min(work_w);
        let h_px = card_min_track_px(self.height_dp.max(spec.min_h_dp), self.scale)
            .max(min_h)
            .min(work_h);
        self.prev_single_mode = is_single_card_mode(mode);
        self.win.resize(w_px, h_px);
        self.clamp_to_work_area(work);
        let (rw, rh) = self.sync_client_dp(w_px, h_px);
        // Render offscreen into cached DIB FIRST, then show + enforce WS_EX_TOPMOST, then BitBlt.
        self.render_inner_present(rw, rh, state, renderer, false)?;
        self.win.show_no_activate();
        self.win.set_topmost(self.topmost);
        self.backing.present_opaque(&self.win)
    }

    /// Hide desktop card and release backing `DibSurface`/`Pixmap` buffers immediately.
    pub fn hide(&mut self) {
        self.hovered_theme = false;
        self.hovered_refresh = false;
        self.invalidate_min_track_cache();
        self.sync_spinner_timer(false);
        self.backing.hide_surface(&self.win, &mut self.visible);
    }

    pub fn set_reduce_motion(&mut self, reduce: bool) {
        self.reduce_motion = reduce;
        if reduce {
            self.sync_spinner_timer(false);
        }
    }

    pub fn sync_spinner_timer(&mut self, active: bool) {
        let want = active && self.visible && !self.reduce_motion;
        if want && !self.spinner_timer_armed {
            self.win
                .set_timer(CARD_SPINNER_TIMER_ID, PULSE_INTERVAL_MS as u32);
            self.spinner_timer_armed = true;
        } else if !want && self.spinner_timer_armed {
            self.win.kill_timer(CARD_SPINNER_TIMER_ID);
            self.spinner_timer_armed = false;
            self.spinner_frame = 0;
        }
    }

    pub fn on_spinner_tick(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        if !state.is_refreshing || !self.visible || self.reduce_motion {
            self.sync_spinner_timer(false);
            let _ = self.render(state, renderer);
            return;
        }
        self.spinner_frame = self.spinner_frame.wrapping_add(1) % 15;
        let _ = self.render(state, renderer);
    }

    /// Live `WM_SIZE` handler: stores true unclamped client DIP so `hit_test() == render()`.
    pub fn on_size(&mut self, w_px: i32, h_px: i32, state: &ViewState, renderer: &SharedRenderer) {
        if w_px <= 0 || h_px <= 0 {
            return;
        }
        self.scale = self.win.dpi_scale().max(0.5);
        self.width_dp = w_px as f64 / self.scale;
        self.height_dp = h_px as f64 / self.scale;
        if self.visible {
            let _ = self.render_inner_present(w_px as u32, h_px as u32, state, renderer, true);
        }
    }

    pub fn set_topmost(&mut self, topmost: bool) {
        self.topmost = topmost;
        self.win.set_topmost(topmost);
    }

    pub fn sync_theme(&mut self, is_dark: bool) {
        if self.is_dark == is_dark {
            return;
        }
        self.is_dark = is_dark;
        let pal = resolve_palette(is_dark);
        self.win.set_surface_rgb(hex_rgb(pal.surface));
        self.win.update_chrome(is_dark, hex_rgb(pal.border), false);
    }

    #[cfg(feature = "bench-harness")]
    pub fn resize_px(
        &mut self,
        w_px: u32,
        h_px: u32,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<f64, String> {
        let w = w_px.max(1);
        let h = h_px.max(1);
        let scale = self.scale.max(0.5);
        self.width_dp = w as f64 / scale;
        self.height_dp = h as f64 / scale;
        self.win.resize(w as i32, h as i32);
        let tp0 = std::time::Instant::now();
        if self.visible {
            self.render_inner_present(w, h, state, renderer, true)?;
        }
        Ok(tp0.elapsed().as_secs_f64() * 1000.0)
    }

    pub fn clamp_to_work_area(&self, work: (i32, i32, i32, i32)) {
        let (l, t, r, b) = self.win.get_rect();
        let (w, h) = ((r - l).max(1), (b - t).max(1));
        let (nx, ny) = clamp_to_work_area(l, t, w, h, work, 8);
        if nx != l || ny != t {
            self.win.set_position(nx, ny, w, h);
        }
    }

    pub fn on_dpi_changed(&mut self, dpi: u32, state: &ViewState, renderer: &SharedRenderer) {
        if dpi >= 48 {
            self.scale = dpi_scale_from(dpi);
        }
        self.invalidate_min_track_cache();
        let spec = card_min_size_for(state);
        let (_, _, work) = self.apply_min_track_for(spec);
        self.clamp_to_work_area(work);
        let (w, h) = self.sync_client_dp(
            dp_to_px(self.width_dp.max(CARD_MIN_WIDTH as f64), self.scale),
            dp_to_px(self.height_dp.max(CARD_MIN_HEIGHT as f64), self.scale),
        );
        let _ = self.render_inner_present(w, h, state, renderer, true);
    }

    pub fn has_live_pager(&self) -> bool {
        let g = card_chrome_layout(self.width_dp, self.height_dp, self.scale);
        self.can_page && (g.pager_x + g.pager_w <= g.theme_left - 2.0 || g.pager_w <= 36.0)
    }

    pub fn hit_test(&self, x_px: i32, y_px: i32) -> CardHitAction {
        let s = self.scale;
        let x_dp = x_px as f64 / s;
        let y_dp = y_px as f64 / s;
        let g = card_chrome_layout(self.width_dp, self.height_dp, s);
        if (2.0..=28.0).contains(&y_dp) && x_dp >= g.theme_left && x_dp < g.theme_right {
            return CardHitAction::ThemeToggle;
        }
        if (5.0..=27.0).contains(&y_dp) && (4.0..=26.0).contains(&x_dp) {
            return CardHitAction::Refresh;
        }
        if (g.pill_y..=g.pill_y + g.pill_h).contains(&y_dp) {
            let mid = g.pill_x + g.pill_w * 0.5;
            if x_dp >= g.pill_x && x_dp < mid {
                return CardHitAction::ModePlans;
            }
            if x_dp >= mid && x_dp < g.pill_x + g.pill_w {
                return CardHitAction::ModeMetered;
            }
            if x_dp >= g.style_x && x_dp < g.style_x + g.style_w {
                return CardHitAction::ToggleStyle;
            }
            if self.has_live_pager() && x_dp >= g.pager_x && x_dp < g.pager_x + g.pager_w {
                return if x_dp < g.pager_x + g.pager_w * 0.5 {
                    CardHitAction::PrevPlan
                } else {
                    CardHitAction::NextPlan
                };
            }
        }
        if self.has_agent_footer && y_dp >= g.footer_top {
            return CardHitAction::AgentFooter;
        }
        for &(top, bot, act) in &self.row_hits {
            if y_dp >= top && y_dp < bot {
                return act;
            }
        }
        CardHitAction::None
    }

    pub fn set_hover(&mut self, x_px: i32, y_px: i32) -> bool {
        let hit = self.hit_test(x_px, y_px);
        let nt = hit == CardHitAction::ThemeToggle;
        let nr = hit == CardHitAction::Refresh;
        let changed = nt != self.hovered_theme || nr != self.hovered_refresh;
        self.hovered_theme = nt;
        self.hovered_refresh = nr;
        changed
    }

    pub fn clear_hover(&mut self) -> bool {
        let changed = self.hovered_theme || self.hovered_refresh;
        self.hovered_theme = false;
        self.hovered_refresh = false;
        changed
    }

    pub fn render(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
        let (mode, spec, min_w, _, work) = self.sync_min_track_for_state(state);
        if !self.visible {
            return Ok(());
        }
        self.sync_theme(state.effective_is_dark());
        let now_single = is_single_card_mode(mode);
        let (work_w, work_h) = ((work.2 - work.0).max(1), (work.3 - work.1).max(1));
        let (cw0, ch0) = self.win.get_client_size();
        let cur_h_dp = if ch0 > 0 {
            ch0 as f64 / self.scale
        } else {
            self.height_dp
        };
        let target_h_dp = resolve_mode_transition_height(
            cur_h_dp,
            spec.min_h_dp,
            self.prev_single_mode,
            now_single,
            &mut self.single_card_height_dp,
        );
        self.prev_single_mode = now_single;
        if (target_h_dp - cur_h_dp).abs() > 0.75 || (cw0 > 0 && cw0 < min_w) {
            let cur_w = if cw0 > 0 {
                cw0
            } else {
                dp_to_px(self.width_dp.max(spec.min_w_dp), self.scale)
            };
            self.win.resize(
                cur_w.max(min_w).min(work_w),
                card_min_track_px(target_h_dp, self.scale).min(work_h),
            );
            self.clamp_to_work_area(work);
        }
        let (w, h) = self.sync_client_dp(
            card_min_track_px(self.width_dp.max(spec.min_w_dp), self.scale).min(work_w),
            card_min_track_px(target_h_dp, self.scale).min(work_h),
        );
        self.render_inner_present(w, h, state, renderer, true)
    }

    fn render_inner_present(
        &mut self,
        w: u32,
        h: u32,
        state: &ViewState,
        renderer: &SharedRenderer,
        present_now: bool,
    ) -> Result<(), String> {
        let is_dark = state.effective_is_dark();
        let pal = resolve_palette(is_dark);
        let s = self.scale as f32;
        let w_dp = w as f64 / self.scale;
        let h_dp = h as f64 / self.scale;

        self.sync_spinner_timer(state.is_refreshing);
        self.can_page = state.card_tab_mode == CardTabMode::Plans
            && state.card_plan_mode == CardPlanMode::Single
            && state.accounts.len() > 1;
        let mut text_items: Vec<TextRow> = Vec::new();
        let mut centered_mask = 0u64;
        let g = card_chrome_layout(w_dp, h_dp, self.scale);
        let has_agent_footer = self.backing.with_scratch(renderer, w, h, |dib, pm| {
            fill_active_rect(pm, w, h, hex_rgb(pal.surface));
            let mut view = pm.as_mut();
            let _pager = draw_card_header_chrome_centered(
                &mut view,
                &mut text_items,
                &mut centered_mask,
                &g,
                state,
                pal,
                is_dark,
                w,
                s,
                self.hovered_refresh,
                self.hovered_theme,
                self.spinner_frame,
                self.reduce_motion,
            );
            self.row_hits.clear();
            let footer = card_has_agents(state);
            draw_card_body_centered(
                &mut view,
                &mut text_items,
                &mut centered_mask,
                &mut self.row_hits,
                state,
                renderer,
                pal,
                is_dark,
                w_dp,
                h_dp,
                s,
            );
            dib.copy_from_rgba_premul_strided(pm.data(), pm.width(), w, h);
            flush_text_rows(dib, renderer.dwrite.as_ref(), &text_items, centered_mask, s);
            footer
        })?;
        self.has_agent_footer = has_agent_footer;
        if present_now {
            self.backing.present_opaque(&self.win)
        } else {
            self.backing.sync_paint_backing(&self.win);
            Ok(())
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::state::{fixture_view_state, CardPlanMode, CardStyle, CardTabMode};

    #[test]
    fn card_chrome_alignment_no_ghost_footer_and_hover_reset() -> Result<(), String> {
        let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let renderer = SharedRenderer::new();
        let mut card = DesktopCardSurface::new(80, 80, 384, 168, true, true)?;
        let mut state = (*fixture_view_state(true, false)).clone();
        card.show(&state, &renderer)?;
        assert!(card.backing_allocated() && card.has_live_pager() == (state.accounts.len() > 1));
        state.card_style = CardStyle::Ring;
        card.render(&state, &renderer)?;
        state.card_plan_mode = CardPlanMode::Stacked;
        card.render(&state, &renderer)?;
        assert!(!card.has_live_pager());
        state.card_tab_mode = CardTabMode::Metered;
        card.render(&state, &renderer)?;
        let (s, sc) = (card.scale, card.scale);
        let px = move |v: f64| (v * sc).round() as i32;
        let g = card_chrome_layout(card.width_dp, card.height_dp, s);
        let h = |x, y| card.hit_test(px(x), px(y));
        assert_eq!(h(g.theme_left + 4.0, 14.0), CardHitAction::ThemeToggle);
        assert_eq!(h(14.0, 14.0), CardHitAction::Refresh);
        assert_eq!(h(card.width_dp - 2.0, 12.0), CardHitAction::None);
        assert_eq!(h(card.width_dp - 8.0, 12.0), CardHitAction::ThemeToggle);
        assert!(card.set_hover(px(14.0), px(14.0)) && card.clear_hover());
        card.on_size(px(280.0), px(140.0), &state, &renderer);
        assert!((card.width_dp - 280.0).abs() < 2.0);
        card.on_size(px(620.0), px(260.0), &state, &renderer);
        assert!(card.width_dp > 400.0 && card.height_dp > 180.0);
        state.agents.clear();
        card.render(&state, &renderer)?;
        assert_ne!(
            card.hit_test(px(60.0), px(g.footer_top + 6.0)),
            CardHitAction::AgentFooter
        );
        card.hide();
        assert!(!card.is_visible() && !card.backing_allocated());
        assert!(card.min_track_cache.get().is_none());
        let _ = card.sync_min_track_for_state(&state);
        let old = card.min_track_cache.get().map(|c| c.2);
        if let Some((m, a, _, mw, mh, w)) = card.min_track_cache.get() {
            let stale = 2.0_f64.to_bits();
            card.min_track_cache.set(Some((m, a, stale, mw, mh, w)));
        }
        let _ = card.sync_min_track_for_state(&state);
        assert_eq!(card.min_track_cache.get().map(|c| c.2), old);
        card.invalidate_min_track_cache();
        assert!(card.min_track_cache.get().is_none());
        Ok(())
    }
}
