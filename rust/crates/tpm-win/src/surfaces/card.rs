#![forbid(unsafe_code)]

//! Desktop Floating Card (`WS_EX_LAYERED`-free opaque `HWND` + `DWMWCP_ROUND` + `BitBlt`).

#[path = "card_anim.rs"]
pub(crate) mod card_anim;

use std::cell::Cell;
use std::time::Instant;
use tpm_core::presentation::layout::{
    card_min_size_dp, card_min_track_px, CardLayoutMode, CardLayoutSpec,
};
use tpm_core::presentation::{resolve_palette, CARD_MIN_HEIGHT, CARD_MIN_WIDTH};

pub const CARD_ANIM_TIMER_ID: usize = card_anim::CARD_ANIM_TIMER_ID;
#[allow(dead_code)]
pub const CARD_SPINNER_TIMER_ID: usize = CARD_ANIM_TIMER_ID;

pub(crate) use super::card_chips::card_min_size_for;
use super::card_chips::CardCx;
use super::card_chips::{
    card_has_agents, card_layout_mode_for, card_shows_style_toggle, is_single_card_mode,
    resolve_mode_transition_height,
};
use super::card_chrome::card_chrome_layout;
use super::card_render::paint_card_frame;
use super::{
    clamp_to_work_area, dp_to_px, dpi_scale_from, hex_rgb, SharedRenderer, SurfaceBacking,
};
use crate::state::{CardPlanMode, CardTabMode, ViewState};
use crate::win32_sys::window::{Win32Window, WindowSpec};
use card_anim::{should_snap_instant, CardAnimState, CardControlId, CARD_ANIM_TICK_MS};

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
    /// `R7-2` contract: open Main Window Overview Agent section (do NOT toggle Dynamic Island).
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
    anim: CardAnimState,
    anim_timer_armed: bool,
    last_anim_tick: Option<Instant>,
    row_hits: Vec<(f64, f64, CardHitAction, CardControlId)>,
    can_page: bool,
    can_toggle_style: bool,
    has_agent_footer: bool,
    prev_single_mode: bool,
    single_card_height_dp: Option<f64>,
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
        let (w, h) = (
            width_dp.max(CARD_MIN_WIDTH as u32) as f64,
            height_dp.max(CARD_MIN_HEIGHT as u32) as f64,
        );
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
        let (scale, w_px, h_px) = (
            win.dpi_scale(),
            dp_to_px(w, win.dpi_scale()),
            dp_to_px(h, win.dpi_scale()),
        );
        if (scale - 1.0).abs() > 0.01 {
            win.resize(w_px, h_px);
        }
        let s = Self {
            win,
            backing: SurfaceBacking::new(),
            visible: false,
            width_dp: w,
            height_dp: h,
            scale,
            is_dark,
            topmost,
            anim: CardAnimState::new(h as f32),
            anim_timer_armed: false,
            last_anim_tick: None,
            row_hits: Vec::new(),
            can_page: false,
            can_toggle_style: true,
            has_agent_footer: false,
            prev_single_mode: true,
            single_card_height_dp: None,
            reduce_motion: false,
            min_track_cache: Cell::new(None),
        };
        let (_, _, work) = s.apply_min_track_for(card_min_size_dp(CardLayoutMode::Empty, false));
        let (l, t, r, b) = s.win.get_rect();
        let (rw, rh) = ((r - l).max(w_px), (b - t).max(h_px));
        let (nx, ny) = clamp_to_work_area(l, t, rw, rh, work, 8);
        if nx != l || ny != t {
            s.win.set_position(nx, ny, rw, rh);
        }
        s.win.set_topmost(topmost);
        Ok(s)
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
    pub fn rect(&self) -> (i32, i32, i32, i32) {
        self.win.get_rect()
    }
    pub fn invalidate_min_track_cache(&mut self) {
        self.min_track_cache.set(None);
    }

    #[cfg(test)]
    pub(crate) fn top_bottom_row_alpha_stats(&self) -> Option<crate::surfaces::RowAlphaStats> {
        self.backing.top_bottom_row_alpha_stats()
    }
    #[cfg(test)]
    pub const fn backing_allocated(&self) -> bool {
        self.backing.is_allocated()
    }

    pub fn move_to(&self, x: i32, y: i32) {
        let (l, t, r, b) = self.win.get_rect();
        self.win.set_position(x, y, (r - l).max(1), (b - t).max(1));
        self.min_track_cache.set(None);
    }

    pub(crate) fn apply_min_track_for(
        &self,
        spec: CardLayoutSpec,
    ) -> (i32, i32, (i32, i32, i32, i32)) {
        let work = crate::win32_sys::tray_sys::monitor_work_area_for_window(self.win.hwnd());
        let mw = card_min_track_px(spec.min_w_dp, self.scale).min((work.2 - work.0).max(1));
        let mh = card_min_track_px(spec.min_h_dp, self.scale).min((work.3 - work.1).max(1));
        self.win.set_min_track_size(mw, mh);
        (mw, mh, work)
    }

    fn sync_header_flags(&mut self, state: &ViewState) {
        self.can_page = state.card_tab_mode == CardTabMode::Plans
            && state.card_plan_mode == CardPlanMode::Single
            && state.accounts.len() > 1;
        self.can_toggle_style = card_shows_style_toggle(state);
    }

    fn cur_height_dp(&self) -> f64 {
        let (_, ch0) = self.win.get_client_size();
        if ch0 > 0 {
            ch0 as f64 / self.scale
        } else {
            self.height_dp
        }
    }

    pub(crate) fn sync_min_track_for_state(&mut self, state: &ViewState) -> MinTrackSync {
        self.scale = self.win.dpi_scale().max(0.5);
        let (mode, has_agents) = (card_layout_mode_for(state), card_has_agents(state));
        let scale_bits = self.scale.to_bits();
        self.sync_header_flags(state);
        let spec = card_min_size_dp(mode, has_agents);
        if let Some((cm, ca, cb, mw, mh, w)) = self.min_track_cache.get() {
            if cm == mode && ca == has_agents && cb == scale_bits {
                return (mode, spec, mw, mh, w);
            }
        }
        let (mw, mh, work) = self.apply_min_track_for(spec);
        self.min_track_cache
            .set(Some((mode, has_agents, scale_bits, mw, mh, work)));
        (mode, spec, mw, mh, work)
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
        let (mode, spec, min_w, _, work) = self.sync_min_track_for_state(state);
        self.prev_single_mode = is_single_card_mode(mode);
        let desired_h = self.height_dp.max(spec.min_h_dp);
        self.anim.snap_from_state(state, desired_h as f32);
        self.resize_and_render(spec, min_w, work, desired_h, state, renderer, false)?;
        self.win.show_no_activate();
        self.win.set_topmost(self.topmost);
        let res = self.backing.present_opaque(&self.win);
        self.sync_anim_timer();
        res
    }

    pub fn hide(&mut self) {
        self.anim.snap_all();
        self.kill_anim_timer();
        self.invalidate_min_track_cache();
        self.backing.hide_surface(&self.win, &mut self.visible);
    }

    pub fn set_reduce_motion(&mut self, reduce: bool) {
        self.reduce_motion = reduce;
        if reduce {
            self.anim.snap_all();
            self.kill_anim_timer();
        }
    }

    fn kill_anim_timer(&mut self) {
        if self.anim_timer_armed {
            self.win.kill_timer(CARD_ANIM_TIMER_ID);
            self.anim_timer_armed = false;
        }
        self.last_anim_tick = None;
    }

    fn apply_anim_change(&mut self, changed: bool) -> bool {
        if changed {
            self.sync_anim_timer();
        }
        changed
    }

    pub(crate) fn sync_anim_timer(&mut self) {
        let want =
            self.visible && !self.snap() && !self.anim.is_resizing() && self.anim.needs_tick();
        if want && !self.anim_timer_armed {
            self.last_anim_tick = Some(Instant::now());
            self.win.set_timer(CARD_ANIM_TIMER_ID, CARD_ANIM_TICK_MS);
            self.anim_timer_armed = true;
        } else if !want && self.anim_timer_armed {
            self.kill_anim_timer();
        }
    }

    #[allow(dead_code)]
    pub fn sync_spinner_timer(&mut self, active: bool) {
        self.anim.set_refreshing(active, self.snap());
        self.sync_anim_timer();
    }

    #[allow(clippy::too_many_arguments)]
    fn resize_and_render(
        &mut self,
        spec: CardLayoutSpec,
        min_w: i32,
        work: (i32, i32, i32, i32),
        desired_h: f64,
        state: &ViewState,
        renderer: &SharedRenderer,
        present_now: bool,
    ) -> Result<(), String> {
        let (ww, wh) = ((work.2 - work.0).max(1), (work.3 - work.1).max(1));
        let (cw0, _) = self.win.get_client_size();
        let cur_h = self.cur_height_dp();
        let th_px = card_min_track_px(desired_h, self.scale).min(wh);
        let tw_px = card_min_track_px(self.width_dp.max(spec.min_w_dp), self.scale).min(ww);
        if !present_now || (desired_h - cur_h).abs() > 0.75 || (cw0 > 0 && cw0 < min_w) {
            let cw = if present_now && cw0 > 0 { cw0 } else { tw_px };
            self.win.resize(cw.max(min_w).min(ww), th_px);
            self.clamp_to_work_area(work);
        }
        let (w, h) = self.sync_client_dp(tw_px, th_px);
        if !present_now {
            self.anim.snap_height(self.height_dp as f32);
        }
        self.render_inner_present(w, h, state, renderer, present_now)
    }

    pub fn on_anim_tick(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        if !self.visible || self.snap() || self.anim.is_resizing() {
            self.anim.snap_all();
            self.kill_anim_timer();
            if self.visible {
                let _ = self.render(state, renderer);
            }
            return;
        }
        let now = Instant::now();
        let dt_s = self
            .last_anim_tick
            .map_or(0.016, |p| now.saturating_duration_since(p).as_secs_f32())
            .clamp(0.0, 0.05);
        self.last_anim_tick = Some(now);
        let _ = self.anim.step(dt_s);
        let (_, spec, min_w, _, work) = self.sync_min_track_for_state(state);
        let dh = f64::from(self.anim.current_height_dp()).max(spec.min_h_dp);
        let _ = self.resize_and_render(spec, min_w, work, dh, state, renderer, true);
        self.sync_anim_timer();
    }

    pub fn on_spinner_tick(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        self.on_anim_tick(state, renderer);
    }

    /// `R7-2` hook: pause `0x512` and bypass height spring during manual resize drag (`0ms`).
    #[allow(dead_code)]
    pub fn on_enter_size_move(&mut self) {
        self.anim.set_resizing(true, self.height_dp as f32);
        self.kill_anim_timer();
    }

    #[allow(dead_code)]
    pub fn on_exit_size_move(&mut self) {
        self.anim.set_resizing(false, self.height_dp as f32);
        self.sync_anim_timer();
    }

    pub fn on_size(&mut self, w_px: i32, h_px: i32, state: &ViewState, renderer: &SharedRenderer) {
        if w_px <= 0 || h_px <= 0 {
            return;
        }
        self.scale = self.win.dpi_scale().max(0.5);
        self.width_dp = w_px as f64 / self.scale;
        self.height_dp = h_px as f64 / self.scale;
        self.anim.snap_height(self.height_dp as f32);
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
        self.anim.snap_all();
        self.kill_anim_timer();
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
        let (w, h) = (w_px.max(1), h_px.max(1));
        self.width_dp = w as f64 / self.scale.max(0.5);
        self.height_dp = h as f64 / self.scale.max(0.5);
        self.anim.snap_height(self.height_dp as f32);
        self.win.resize(w as i32, h as i32);
        let tp0 = Instant::now();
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

    /// `P2-4`: never allocate backing buffers while hidden on DPI change.
    pub fn on_dpi_changed(&mut self, dpi: u32, state: &ViewState, renderer: &SharedRenderer) {
        if dpi >= 48 {
            self.scale = dpi_scale_from(dpi);
        }
        self.invalidate_min_track_cache();
        if !self.visible {
            return;
        }
        let (_, _, work) = self.apply_min_track_for(card_min_size_for(state));
        self.clamp_to_work_area(work);
        let (w, h) = self.sync_client_dp(
            dp_to_px(self.width_dp.max(CARD_MIN_WIDTH as f64), self.scale),
            dp_to_px(self.height_dp.max(CARD_MIN_HEIGHT as f64), self.scale),
        );
        self.anim.snap_height(self.height_dp as f32);
        let _ = self.render_inner_present(w, h, state, renderer, true);
    }

    pub fn has_live_pager(&self) -> bool {
        let g = card_chrome_layout(self.width_dp, self.height_dp, self.scale);
        self.can_page && g.pager_x + g.pager_w <= g.theme_left - 2.0
    }

    fn snap(&self) -> bool {
        should_snap_instant(self.reduce_motion)
    }

    pub(crate) fn hit_test_with_control(
        &self,
        x_px: i32,
        y_px: i32,
    ) -> (CardHitAction, CardControlId) {
        let s = self.scale;
        let g = [
            x_px as f64 / s,
            y_px as f64 / s,
            self.width_dp,
            self.height_dp,
            s,
        ];
        let f = [
            self.can_toggle_style,
            self.has_live_pager(),
            self.has_agent_footer,
        ];
        super::card_render::hit_test_card(g, f, &self.row_hits)
    }

    pub fn hit_test(&self, x_px: i32, y_px: i32) -> CardHitAction {
        self.hit_test_with_control(x_px, y_px).0
    }

    #[allow(dead_code)]
    pub fn can_start_body_drag(&self, x_px: i32, y_px: i32) -> bool {
        matches!(
            self.hit_test(x_px, y_px),
            CardHitAction::None
                | CardHitAction::PlanRow(_)
                | CardHitAction::MeteredRow(_)
                | CardHitAction::AgentFooter
        )
    }

    #[allow(dead_code)]
    pub const fn can_cycle_plan(&self) -> bool {
        self.can_page
    }

    #[allow(dead_code)]
    pub fn on_mouse_down(&mut self, x_px: i32, y_px: i32) -> bool {
        let (_, ctrl) = self.hit_test_with_control(x_px, y_px);
        let ch = self.anim.press.press_down(ctrl);
        self.apply_anim_change(ch)
    }

    #[allow(dead_code)]
    pub fn on_mouse_up(&mut self) -> bool {
        let ch = self.anim.press.press_up(self.snap());
        self.apply_anim_change(ch)
    }

    #[allow(dead_code)]
    pub fn cancel_press(&mut self) -> bool {
        let ch = self.anim.press.cancel();
        self.apply_anim_change(ch)
    }

    pub fn set_hover(&mut self, x_px: i32, y_px: i32) -> bool {
        let (_, ctrl) = self.hit_test_with_control(x_px, y_px);
        let ch = self.anim.hover.set_target(ctrl, self.snap());
        self.apply_anim_change(ch)
    }

    pub fn clear_hover(&mut self) -> bool {
        let ch = self.anim.hover.clear(self.snap());
        self.apply_anim_change(ch)
    }

    pub fn render(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
        let (mode, spec, min_w, _, work) = self.sync_min_track_for_state(state);
        if !self.visible {
            return Ok(());
        }
        self.sync_theme(state.effective_is_dark());
        let (now_single, cur_h_dp) = (is_single_card_mode(mode), self.cur_height_dp());
        let target_h = resolve_mode_transition_height(
            cur_h_dp,
            spec.min_h_dp,
            self.prev_single_mode,
            now_single,
            &mut self.single_card_height_dp,
        );
        self.prev_single_mode = now_single;
        let instant = self.snap() || self.anim.is_resizing();
        self.anim.sync_from_state(state, target_h as f32, instant);
        let desired_h = if instant {
            target_h
        } else {
            f64::from(self.anim.current_height_dp()).max(spec.min_h_dp)
        };
        let res = self.resize_and_render(spec, min_w, work, desired_h, state, renderer, true);
        self.sync_anim_timer();
        res
    }

    fn render_inner_present(
        &mut self,
        w: u32,
        h: u32,
        state: &ViewState,
        renderer: &SharedRenderer,
        present_now: bool,
    ) -> Result<(), String> {
        let (is_dark, s) = (state.effective_is_dark(), self.scale as f32);
        let (pal, pose) = (resolve_palette(is_dark), self.anim.pose(state));
        let dp = [w as f64 / self.scale, h as f64 / self.scale];
        self.sync_header_flags(state);
        let cx = CardCx {
            pal,
            is_dark,
            s,
            pose: &pose,
        };
        let (reduce, hits) = (self.reduce_motion, &mut self.row_hits);
        self.has_agent_footer = self.backing.with_scratch(renderer, w, h, |dib, pm| {
            paint_card_frame(dib, pm, [w, h], dp, cx, state, renderer, reduce, hits)
        })?;
        if present_now {
            self.backing.present_opaque(&self.win)
        } else {
            self.backing.sync_paint_backing(&self.win);
            Ok(())
        }
    }
}

#[cfg(test)]
#[path = "card_tests.rs"]
mod tests;
