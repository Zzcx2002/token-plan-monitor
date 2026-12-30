#![forbid(unsafe_code)]

//! Window navigation, tab switching, DPI, resize, wheel, and click handlers for `MainWindowSurface`
//! (extracted from `main_window/mod.rs` for `<= 600 LOC` headroom).

use std::time::{Duration, Instant};

use crate::main_window::actions::apply_hit_action;
use crate::main_window::body_clip;
use crate::main_window::controls::HitAction;
use crate::main_window::input;
use crate::main_window::MainWindowAction;
use crate::main_window::MainWindowSurface;
use crate::state::ViewState;
use crate::state_m3::MainTab;
use crate::surfaces::SharedRenderer;

impl MainWindowSurface {
    pub fn open_tab(
        &mut self,
        tab: MainTab,
        model_filter: Option<String>,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        if crate::main_window::settings::connectivity::global_connectivity_mailbox().has_pending() {
            let _ = crate::main_window::settings::connectivity::drain_connectivity_results(
                &mut self.settings,
            );
        }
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
            self.snapshot_received_at = Instant::now();
            self.win.show_activate();
        }
        self.win.focus();
        self.render(state, renderer)?;
        Ok(())
    }

    #[cfg(any(test, feature = "bench-harness"))]
    pub fn open_tab_no_activate(
        &mut self,
        tab: MainTab,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        self.switch_tab(tab, state, renderer)?;
        if !self.visible {
            self.visible = true;
            self.snapshot_received_at = Instant::now();
            self.win.show_no_activate();
        }
        self.render(state, renderer)?;
        Ok(())
    }

    pub fn on_user_resize_exit(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        self.is_resizing = false;
        let (cw, ch) = self.win.get_client_size();
        if cw > 0 && ch > 0 {
            let scale = self.win.dpi_scale().max(0.5);
            self.width_dp = (cw as f64 / scale).max(240.0);
            self.height_dp = (ch as f64 / scale).max(200.0);
            self.user_locked_width_dp = Some(self.width_dp);
            let edit_focus = self.edit_host.focused_field_id().is_some();
            let instant = self.should_snap_instant();
            if self
                .sidebar
                .sync_window_width(self.width_dp as f32, edit_focus, instant)
            {
                if self.sidebar.effective_collapsed() && self.sidebar.focus_slot >= 8 {
                    self.sidebar.focus_slot = 7;
                }
                if self.sidebar.edits_deferred()
                    && matches!(self.active_tab, MainTab::Settings | MainTab::Hookup)
                {
                    self.sidebar.defer_edits(self.edit_host.focused_field_id());
                    self.edit_host.hide_all();
                }
            }
            let _ = self.backing.maybe_shrink_after_resize(cw as u32, ch as u32);
        }
        if self.visible {
            let _ = self.render(state, renderer);
        }
        self.sync_agent_phase_timer(state);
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
        self.scroll_anim.snap(self.scroll_y);
        self.overlay_anim.clear_select_cache();
        self.sidebar
            .sync_window_width(self.width_dp as f32, false, self.should_snap_instant());
        self.win.resize(width_px as i32, height_px as i32);
        let tp0 = Instant::now();
        self.render(state, renderer)?;
        self.last_resize_paint_ms = tp0.elapsed().as_secs_f64() * 1000.0;
        Ok(t0.elapsed().as_secs_f64() * 1000.0)
    }

    pub fn on_mouse_wheel(&mut self, delta: i16, state: &ViewState, renderer: &SharedRenderer) {
        let max_scroll = (self.content_h - self.viewport_h()).max(0.0);
        let in_overlay_popup = self
            .last_overlay_popup_rect
            .zip(self.hover_pos)
            .is_some_and(|([px, py, pw, ph], (hx, hy))| {
                self.last_overlay_popup_max_scroll > 0.5
                    && hx >= px
                    && hx <= px + pw
                    && hy >= py
                    && hy <= py + ph
            });
        let handled = if in_overlay_popup {
            let step = (delta as f32 / 120.0) * 28.0;
            self.overlay_popup_scroll =
                (self.overlay_popup_scroll - step).clamp(0.0, self.last_overlay_popup_max_scroll);
            true
        } else if self.active_tab == MainTab::Hookup
            && self
                .settings
                .try_scroll_hookup_dropdown(delta, self.hover_pos)
        {
            true
        } else if self.active_tab == MainTab::History && self.history.table_open {
            body_clip::try_scroll_history_table(self, delta, max_scroll, state)
        } else {
            let (hk_ok, pos) = (self.active_tab == MainTab::Hookup, self.hover_pos);
            hk_ok
                && self
                    .settings
                    .try_scroll_batch_confirm(delta, pos, max_scroll)
        };
        if !handled {
            let allow_rb = !matches!(self.active_tab, MainTab::Settings | MainTab::Hookup);
            self.scroll_y =
                self.scroll_anim
                    .on_wheel(delta, max_scroll, allow_rb, self.should_snap_instant());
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
        body_clip::handle_mouse_move(self, x_px, y_px, state, renderer);
    }

    pub fn on_mouse_leave(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        body_clip::handle_mouse_leave(self, state, renderer);
    }

    pub fn on_click(
        &mut self,
        x_px: i32,
        y_px: i32,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> MainWindowAction {
        let instant = self.should_snap_instant();
        self.anim.on_release(instant);
        self.focus_zone = input::FocusZone::None;
        if self.scroll_dragging {
            self.scroll_dragging = false;
            crate::win32_sys::tray_sys::release_mouse_capture();
            if self.visible {
                let _ = self.render(state, renderer);
            }
            return MainWindowAction::None;
        }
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

    pub(crate) fn toggle_sidebar_user(&mut self) {
        let work = crate::win32_sys::tray_sys::monitor_work_area_for_window(self.win.hwnd());
        let scale = self.win.dpi_scale().max(0.5);
        let max_w_dp = ((work.2 - work.0).max(1) as f64 / scale) as f32;
        let edit_focus = self.edit_host.focused_field_id().is_some();
        let instant = self.should_snap_instant();
        let out =
            self.sidebar
                .toggle_user_collapsed(self.width_dp as f32, max_w_dp, edit_focus, instant);
        self.sidebar_collapsed_dirty = Some(out.user_collapsed);
        if self.sidebar.effective_collapsed() && self.sidebar.focus_slot >= 8 {
            self.sidebar.focus_slot = 7;
        }
        if let Some(target_w) = out.widen_window_to_dp {
            self.width_dp = f64::from(target_w);
            if let Some(locked) = &mut self.user_locked_width_dp {
                *locked = locked.max(f64::from(target_w));
            }
            self.win.resize(
                (self.width_dp * scale).round() as i32,
                (self.height_dp * scale).round() as i32,
            );
            self.clamp_to_work_area(work);
        }
        if self.sidebar.edits_deferred()
            && matches!(self.active_tab, MainTab::Settings | MainTab::Hookup)
        {
            self.sidebar.defer_edits(self.edit_host.focused_field_id());
            self.edit_host.hide_all();
        }
    }

    pub fn set_export_feedback(&mut self, msg: String, is_err: bool) {
        self.export_feedback = Some((msg, is_err, Instant::now() + Duration::from_millis(4000)));
        self.overlay_anim
            .sync_toast_show(self.should_snap_instant());
        self.win
            .set_timer(crate::main_window::MAIN_TOAST_TIMER_ID, 4050);
    }

    pub fn on_toast_timer(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        self.win.kill_timer(crate::main_window::MAIN_TOAST_TIMER_ID);
        if let Some((msg, is_err, _)) = self.export_feedback.take() {
            self.overlay_anim
                .begin_toast_close(msg, is_err, self.should_snap_instant());
        }
        if self.visible {
            let _ = self.render(state, renderer);
        }
    }

    pub fn on_copy_timer(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        let now = Instant::now();
        let mut redraw = false;
        if self.tokens.copied_until.is_some_and(|t| now >= t) {
            self.tokens.copied_until = None;
            redraw |= self.active_tab == MainTab::Tokens;
        }
        if self
            .overview
            .feedback
            .as_ref()
            .is_some_and(|(_, t)| now >= *t)
        {
            self.overview.feedback = None;
            redraw |= self.active_tab == MainTab::Overview;
        }
        let next_rem = [
            self.tokens.copied_until,
            self.overview.feedback.as_ref().map(|(_, t)| *t),
        ]
        .into_iter()
        .flatten()
        .map(|t| t.saturating_duration_since(now).as_millis() as u32)
        .min();
        if let Some(ms) = next_rem {
            self.win.set_timer(
                crate::main_window::MAIN_COPY_TIMER_ID,
                ms.saturating_add(50),
            );
        } else {
            self.win.kill_timer(crate::main_window::MAIN_COPY_TIMER_ID);
        }
        if self.visible && redraw {
            let _ = self.render(state, renderer);
        }
    }

    pub fn on_shake_timer(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        self.win.kill_timer(crate::main_window::MAIN_SHAKE_TIMER_ID);
        self.on_anim_timer(state, renderer);
    }
}
