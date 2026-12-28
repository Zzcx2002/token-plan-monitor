#![forbid(unsafe_code)]

//! Desktop Floating Card (`WS_EX_LAYERED`-free opaque `HWND` + `DWMWCP_ROUND` + `BitBlt`).

#[path = "card_anim.rs"]
pub(crate) mod card_anim;

use std::cell::Cell;
use std::time::Instant;
use tpm_core::presentation::layout::{card_min_size_dp, CardLayoutMode, CardLayoutSpec};
use tpm_core::presentation::{resolve_palette, CARD_MIN_HEIGHT, CARD_MIN_WIDTH};

pub const CARD_ANIM_TIMER_ID: usize = card_anim::CARD_ANIM_TIMER_ID;
#[allow(dead_code)]
pub const CARD_SPINNER_TIMER_ID: usize = CARD_ANIM_TIMER_ID;

pub(crate) use super::card_chips::card_min_size_for;
use super::card_chips::{
    card_has_agents, card_layout_mode_for, card_shows_style_toggle, is_single_card_mode,
    resolve_mode_transition_height, CardCx, ProgSizeEcho,
};
use super::card_chrome::{card_chrome_layout, create_card_window};
pub use super::card_render::CardHitAction;
use super::card_render::{compute_resize_step, paint_card_frame};
use super::{
    clamp_to_work_area, dp_to_px, dpi_scale_from, flush_text_rows, hex_rgb, SharedRenderer,
    SurfaceBacking,
};
use crate::state::{CardPlanMode, CardTabMode, ViewState};
use crate::win32_sys::window::Win32Window;
use card_anim::{compute_min_track_px, should_snap_instant, CardAnimState, CardControlId};
const TICK_MS: u32 = card_anim::CARD_ANIM_TICK_MS;

type WorkRect = (i32, i32, i32, i32);
type MinTrackCache = (CardLayoutMode, bool, u64, i32, i32, WorkRect);
type MinTrackSync = (CardLayoutMode, CardLayoutSpec, i32, i32, WorkRect);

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
    prog_echo: ProgSizeEcho,
    #[cfg(test)]
    force_motion_in_test: bool,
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
        let (w, h) = (
            width_dp.max(CARD_MIN_WIDTH as u32) as f64,
            height_dp.max(CARD_MIN_HEIGHT as u32) as f64,
        );
        let (win, scale, _w_px, _h_px) = create_card_window(x, y, w, h, is_dark, topmost)?;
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
            prog_echo: ProgSizeEcho::new(),
            #[cfg(test)]
            force_motion_in_test: false,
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
        s.clamp_to_work_area(work);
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

    pub(crate) fn apply_min_track_for(&self, spec: CardLayoutSpec) -> (i32, i32, WorkRect) {
        let (mw, mh, w, _) = self.mt_rel(spec, None);
        (mw, mh, w)
    }

    fn sync_header_flags(&mut self, st: &ViewState) {
        self.can_page = st.card_tab_mode == CardTabMode::Plans
            && st.card_plan_mode == CardPlanMode::Single
            && st.accounts.len() > 1;
        self.can_toggle_style = card_shows_style_toggle(st);
    }

    fn cur_height_dp(&self) -> f64 {
        let ch = self.win.get_client_size().1;
        if ch > 0 {
            ch as f64 / self.scale
        } else {
            self.height_dp
        }
    }

    pub(crate) fn sync_min_track_for_state(&mut self, state: &ViewState) -> MinTrackSync {
        self.sync_min_track_with_floor(state, None)
    }

    fn sync_min_track_with_floor(&mut self, st: &ViewState, rel: Option<f64>) -> MinTrackSync {
        self.scale = self.win.dpi_scale().max(0.5);
        let (mode, ha, sb) = (
            card_layout_mode_for(st),
            card_has_agents(st),
            self.scale.to_bits(),
        );
        self.sync_header_flags(st);
        let spec = card_min_size_dp(mode, ha);
        if let (None, Some((cm, ca, cb, mw, mh, w))) = (rel, self.min_track_cache.get()) {
            if cm == mode && ca == ha && cb == sb {
                return (mode, spec, mw, mh, w);
            }
        }
        let (mw, mh, work, ir) = self.mt_rel(spec, rel);
        self.min_track_cache
            .set((!ir).then_some((mode, ha, sb, mw, mh, work)));
        (mode, spec, mw, mh, work)
    }

    fn mt_rel(&self, sp: CardLayoutSpec, rel: Option<f64>) -> (i32, i32, WorkRect, bool) {
        let w = crate::win32_sys::tray_sys::monitor_work_area_for_window(self.win.hwnd());
        let (sc, fh) = (self.scale, CARD_MIN_HEIGHT as f64);
        let (mw, mh, ir) = compute_min_track_px(sp.min_w_dp, sp.min_h_dp, sc, w, rel, fh);
        self.win.set_min_track_size(mw, mh);
        (mw, mh, w, ir)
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
        let sc = self.scale.max(0.5);
        (self.width_dp, self.height_dp) = (rw as f64 / sc, rh as f64 / sc);
        (rw as u32, rh as u32)
    }

    pub fn show(&mut self, st: &ViewState, ren: &SharedRenderer) -> Result<(), String> {
        self.visible = true;
        self.prog_echo.clear();
        self.invalidate_min_track_cache();
        self.sync_theme(st.effective_is_dark());
        let (mode, spec, mw, mh, work) = self.sync_min_track_for_state(st);
        self.prev_single_mode = is_single_card_mode(mode);
        let dh = self.height_dp.max(spec.min_h_dp);
        self.anim.snap_from_state(st, dh as f32);
        self.rz_render((spec.min_w_dp, [mw, mh], work), dh, st, ren, [false, true])?;
        self.win.show_no_activate();
        self.win.set_topmost(self.topmost);
        let res = self.backing.present_opaque(&self.win);
        self.sync_anim_timer();
        res
    }

    pub fn hide(&mut self) {
        self.reset_motion();
        self.invalidate_min_track_cache();
        self.backing.hide_surface(&self.win, &mut self.visible);
    }

    pub fn set_reduce_motion(&mut self, reduce: bool) {
        self.reduce_motion = reduce;
        if reduce {
            self.reset_motion();
        }
    }

    fn reset_motion(&mut self) {
        self.anim.snap_all();
        self.prog_echo.clear();
        self.kill_anim_timer();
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
            self.win.set_timer(CARD_ANIM_TIMER_ID, TICK_MS);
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

    fn rz_render(
        &mut self,
        bx: (f64, [i32; 2], (i32, i32, i32, i32)),
        dh: f64,
        st: &ViewState,
        ren: &SharedRenderer,
        fl: [bool; 2],
    ) -> Result<(), String> {
        let (min_w_dp, min_px, work) = bx;
        let (cw0, ch0) = self.win.get_client_size();
        let (w_dp, ch_dp) = (self.width_dp.max(min_w_dp), self.cur_height_dp());
        let ([tw, th], rz) =
            compute_resize_step(min_px, work, [cw0, ch0], ch_dp, dh, w_dp, self.scale, fl);
        if let Some([cw, nh]) = rz {
            self.win.resize(cw, nh);
            self.clamp_to_work_area(work);
            let (aw, ah) = self.win.get_client_size();
            if fl[0] && aw > 0 && ah > 0 && (aw != cw0 || ah != ch0) {
                self.prog_echo.push(aw, ah);
            }
        }
        let (w, h) = self.sync_client_dp(tw, th);
        if !fl[0] {
            self.anim.snap_height(self.height_dp as f32);
        }
        self.render_inner_present(w, h, st, ren, fl[0])
    }

    pub(crate) fn step_anim_dt(&mut self, dt_s: f32, st: &ViewState, ren: &SharedRenderer) {
        let was_h = self.anim.height_active();
        let _ = self.anim.step(dt_s);
        let sp = self.anim.height_active() && !self.anim.is_resizing();
        let rh = f64::from(self.anim.current_height_dp()).max(CARD_MIN_HEIGHT as f64);
        let (_, spec, mw, mh, w) = self.sync_min_track_with_floor(st, sp.then_some(rh));
        let dh = if sp { rh } else { rh.max(spec.min_h_dp) };
        let _ = self.rz_render(
            (spec.min_w_dp, [mw, mh], w),
            dh,
            st,
            ren,
            [true, was_h || sp],
        );
        self.sync_anim_timer();
    }

    pub fn on_anim_tick(&mut self, st: &ViewState, ren: &SharedRenderer) {
        if !self.visible || self.snap() || self.anim.is_resizing() {
            self.reset_motion();
            if self.visible {
                let _ = self.render(st, ren);
            }
            return;
        }
        let now = Instant::now();
        let dt = self
            .last_anim_tick
            .map_or(0.016, |p| now.saturating_duration_since(p).as_secs_f32());
        self.last_anim_tick = Some(now);
        self.step_anim_dt(dt.clamp(0.0, 0.05), st, ren);
    }

    /// `R7-2` hook: pause `0x512` and bypass height spring during manual resize drag (`0ms`).
    #[allow(dead_code)]
    pub fn on_enter_size_move(&mut self) {
        self.prog_echo.clear();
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
        if self.prog_echo.take(w_px, h_px) {
            return;
        }
        self.prog_echo.clear();
        self.anim.snap_height(self.height_dp as f32);
        self.sync_anim_timer();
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
        self.reset_motion();
        let pal = resolve_palette(is_dark);
        self.win.set_surface_rgb(hex_rgb(pal.surface));
        self.win.update_chrome(
            is_dark,
            super::surface_chrome::card_outer_border_rgb(is_dark),
            false,
        );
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
        self.prog_echo.clear();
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
        self.prog_echo.clear();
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
        #[cfg(test)]
        if self.force_motion_in_test {
            return self.reduce_motion;
        }
        should_snap_instant(self.reduce_motion)
    }

    pub(crate) fn hit_test_with_control(&self, x: i32, y: i32) -> (CardHitAction, CardControlId) {
        let s = self.scale;
        let g = [x as f64 / s, y as f64 / s, self.width_dp, self.height_dp, s];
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
    pub fn can_start_body_drag(&self, x: i32, y: i32) -> bool {
        use CardHitAction as A;
        matches!(
            self.hit_test(x, y),
            A::None | A::PlanRow(_) | A::MeteredRow(_) | A::AgentFooter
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

    pub fn render(&mut self, st: &ViewState, ren: &SharedRenderer) -> Result<(), String> {
        if !self.visible {
            let _ = self.sync_min_track_for_state(st);
            return Ok(());
        }
        self.sync_theme(st.effective_is_dark());
        self.scale = self.win.dpi_scale().max(0.5);
        let mode = card_layout_mode_for(st);
        let spec = card_min_size_dp(mode, card_has_agents(st));
        let bh = if self.anim.height_active() && !self.anim.is_resizing() {
            f64::from(self.anim.target_height_dp())
        } else {
            self.cur_height_dp()
        };
        let (ns, pm, sv) = (
            is_single_card_mode(mode),
            self.prev_single_mode,
            &mut self.single_card_height_dp,
        );
        let th = resolve_mode_transition_height(bh, spec.min_h_dp, pm, ns, sv);
        self.prev_single_mode = ns;
        let inst = self.snap() || self.anim.is_resizing();
        self.anim.sync_from_state(st, th as f32, inst);
        let sp = !inst && self.anim.height_active();
        let ch = f64::from(self.anim.current_height_dp());
        let dh = if inst {
            th
        } else {
            ch.max(if sp {
                CARD_MIN_HEIGHT as f64
            } else {
                spec.min_h_dp
            })
        };
        let (_, spec, mw, mh, w) = self.sync_min_track_with_floor(st, sp.then_some(dh));
        let res = self.rz_render((spec.min_w_dp, [mw, mh], w), dh, st, ren, [true, inst]);
        self.sync_anim_timer();
        res
    }

    fn render_inner_present(
        &mut self,
        w: u32,
        h: u32,
        st: &ViewState,
        ren: &SharedRenderer,
        pres: bool,
    ) -> Result<(), String> {
        let (is_dark, s) = (st.effective_is_dark(), self.scale as f32);
        let (pal, pose) = (resolve_palette(is_dark), self.anim.pose(st));
        let dp = [w as f64 / self.scale, h as f64 / self.scale];
        self.sync_header_flags(st);
        let cx = CardCx {
            pal,
            is_dark,
            s,
            pose: &pose,
        };
        let (reduce, hits) = (self.reduce_motion, &mut self.row_hits);
        self.has_agent_footer = self.backing.with_single_buffer(
            w,
            h,
            |mut view| paint_card_frame(&mut view, [w, h], dp, cx, st, ren, reduce, hits),
            |dib, (items, mask, footer)| {
                dib.swizzle_rgba_to_bgra_in_place();
                flush_text_rows(dib, ren.dwrite.as_ref(), &items, mask, cx.s);
                footer
            },
        )?;
        if pres {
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
