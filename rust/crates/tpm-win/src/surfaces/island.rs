#![forbid(unsafe_code)]

//! Agent Dynamic Island (`WS_EX_LAYERED` + `UpdateLayeredWindow(ULW_ALPHA)`).
//! NEVER mixes `DWMWCP_ROUND` or `SetWindowRgn`.
//! `SharedPulseClock` locked to `125 ms (8 Hz)` auto-stops (`KillTimer`) whenever
//! hidden, idle, waiting-only (static blue-gray hollow ring), resizing, or reduced motion.

use tpm_core::presentation::{
    evaluate_top_center_snap, island_max_rows, resolve_palette, SharedPulseClock,
    ISLAND_COLLAPSED_HEIGHT_DP, ISLAND_EXPANDED_MIN_WIDTH_DP, PULSE_INTERVAL_MS,
};

use super::{clear_active_rect, dp_to_px, hex_rgb, hex_rgba, SharedRenderer, SurfaceBacking};
use crate::render::canvas::{fill_rounded_rect, stroke_rounded_rect};
use crate::render::icons::{
    draw_branch_rail, draw_phase_icon, draw_ring_halo, draw_snap_indicator, PhaseIconKind,
};
use crate::state::{AgentPhase, ViewState};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::window::{Win32Window, WindowSpec};

pub const ISLAND_PULSE_TIMER_ID: usize = 0x501;
/// Track 2 frozen UI spec v1.1 §1: per-pixel transparent overlay outer radius is strictly `8dp`.
pub const ISLAND_OUTER_RADIUS_DP: f64 = 8.0;

pub struct IslandSurface {
    win: Win32Window,
    backing: SurfaceBacking,
    visible: bool,
    expanded: bool,
    pinned: bool,
    snapped: bool,
    pos: (i32, i32),
    scale: f64,
    pulse: SharedPulseClock,
    timer_armed: bool,
}

impl IslandSurface {
    pub fn new(x: i32, y: i32, is_dark: bool, reduce_motion: bool) -> Result<Self, String> {
        let pal = resolve_palette(is_dark);
        let win = Win32Window::create(&WindowSpec {
            title: "TPM Dynamic Island",
            x,
            y,
            width: 240,
            height: ISLAND_COLLAPSED_HEIGHT_DP,
            layered: true,
            tool_window: true,
            resizable: false,
            is_dark,
            surface_rgb: hex_rgb(pal.island_surface),
            border_rgb: hex_rgb(pal.island_border),
            small_round: false,
        })?;
        let scale = win.dpi_scale();
        let mut pulse = SharedPulseClock::new();
        pulse.set_reduce_motion(reduce_motion);
        pulse.set_window_visible(false);
        Ok(Self {
            win,
            backing: SurfaceBacking::new(),
            visible: false,
            expanded: false,
            pinned: false,
            snapped: false,
            pos: (x, y),
            scale,
            pulse,
            timer_armed: false,
        })
    }

    pub fn hwnd_key(&self) -> usize {
        self.win.hwnd_key()
    }

    pub const fn is_visible(&self) -> bool {
        self.visible
    }

    pub const fn is_expanded(&self) -> bool {
        self.expanded
    }

    #[cfg(test)]
    pub const fn is_snapped(&self) -> bool {
        self.snapped
    }

    pub const fn timer_armed(&self) -> bool {
        self.timer_armed
    }

    #[cfg(test)]
    pub const fn backing_allocated(&self) -> bool {
        self.backing.is_allocated()
    }

    #[allow(dead_code)]
    pub fn set_expanded(
        &mut self,
        expanded: bool,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        self.expanded = expanded;
        self.render(state, renderer)
    }

    #[allow(dead_code)]
    pub fn toggle_pin(&mut self) {
        self.pinned = !self.pinned;
        if self.pinned {
            self.expanded = true;
        }
    }

    pub fn set_resizing(&mut self, resizing: bool, state: &ViewState) {
        self.pulse.set_resizing(resizing);
        self.sync_pulse_timer(state);
    }

    pub fn show(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
        self.visible = true;
        self.pulse.set_window_visible(true);
        self.win.show_no_activate();
        self.sync_pulse_timer(state);
        self.render(state, renderer)
    }

    /// Hide Dynamic Island, kill 8 Hz timer immediately, and free backing buffers.
    pub fn hide(&mut self) {
        if self.visible {
            self.win.hide();
            self.visible = false;
        }
        self.pulse.set_window_visible(false);
        self.disarm_timer();
        self.backing.release();
    }

    /// Sync the 125 ms (8 Hz) Win32 timer strictly with live pulsing eligibility.
    /// Waiting-only sessions have `has_pulsing_agent() == false`, so timer stays stopped!
    pub fn sync_pulse_timer(&mut self, state: &ViewState) {
        let needs_pulse = self.visible && state.has_pulsing_agent();
        if needs_pulse && !self.pulse.is_running() {
            self.pulse.subscribe();
        } else if !needs_pulse {
            self.pulse.unsubscribe();
        }
        if needs_pulse && self.pulse.is_running() {
            if !self.timer_armed {
                self.win
                    .set_timer(ISLAND_PULSE_TIMER_ID, PULSE_INTERVAL_MS as u32);
                self.timer_armed = true;
            }
        } else {
            self.disarm_timer();
        }
    }

    fn disarm_timer(&mut self) {
        if self.timer_armed {
            self.win.kill_timer(ISLAND_PULSE_TIMER_ID);
            self.timer_armed = false;
        }
    }

    pub fn on_timer_tick(
        &mut self,
        now_ms: u64,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        self.sync_pulse_timer(state);
        if !self.timer_armed {
            return Ok(());
        }
        if self.pulse.advance_to(now_ms).is_some() {
            self.render(state, renderer)?;
        }
        Ok(())
    }

    /// Apply magnetic top-center snap against `work_area` with hysteresis.
    #[allow(dead_code)]
    pub fn move_with_snap(
        &mut self,
        drag_x: i32,
        drag_y: i32,
        work_area: (i32, i32, i32, i32),
        dragging: bool,
    ) {
        let (w, h) = self.target_size_dp(4, (work_area.3 - work_area.1) as f64 / self.scale);
        let wp = dp_to_px(w, self.scale);
        let hp = dp_to_px(h, self.scale);
        let eval = evaluate_top_center_snap(
            drag_x,
            drag_y,
            wp,
            hp,
            wp,
            work_area,
            self.scale,
            self.snapped,
            dragging,
        );
        self.snapped = eval.engaged;
        self.pos = (eval.display_x, eval.display_y);
        self.apply_pos();
    }

    pub const fn window(&self) -> &Win32Window {
        &self.win
    }

    pub fn pos(&self) -> (i32, i32) {
        self.pos
    }

    pub fn apply_pos(&self) {
        let (l, t, r, b) = self.win.get_rect();
        let w = (r - l).max(1);
        let h = (b - t).max(1);
        self.win.set_position(self.pos.0, self.pos.1, w, h);
    }

    fn target_size_dp(&self, agent_count: usize, work_h_dp: f64) -> (f64, f64) {
        if !self.expanded {
            return (248.0, ISLAND_COLLAPSED_HEIGHT_DP as f64);
        }
        let max_rows = island_max_rows(work_h_dp);
        let visible_rows = agent_count.min(max_rows);
        let h_dp = 30.0 + visible_rows as f64 * 28.0 + 26.0;
        (ISLAND_EXPANDED_MIN_WIDTH_DP as f64, h_dp.max(92.0))
    }

    pub fn render(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
        if !self.visible {
            return Ok(());
        }
        self.sync_pulse_timer(state);
        self.scale = self.win.dpi_scale();
        let is_dark = state.effective_is_dark();
        let pal = resolve_palette(is_dark);
        let s = self.scale as f32;

        let (w_dp, h_dp) = self.target_size_dp(state.agents.len(), 1040.0 / self.scale);
        let w = dp_to_px(w_dp, self.scale) as u32;
        let h = dp_to_px(h_dp, self.scale) as u32;
        let (dib, pm) = self.backing.ensure(w, h)?;
        clear_active_rect(pm, w, h);

        let mut view = pm.as_mut();
        let radius = (ISLAND_OUTER_RADIUS_DP as f32) * s;
        let border_col = if self.snapped {
            hex_rgba(pal.accent, 255)
        } else {
            hex_rgba(pal.island_border, 255)
        };
        let bg_col = hex_rgba(pal.island_surface, 255);
        fill_rounded_rect(&mut view, 0.0, 0.0, w as f32, h as f32, radius, bg_col);
        stroke_rounded_rect(
            &mut view,
            0.5,
            0.5,
            w as f32 - 1.0,
            h as f32 - 1.0,
            radius,
            1.0,
            border_col,
        );
        if self.snapped {
            draw_snap_indicator(
                &mut view,
                w as f32 * 0.5,
                4.0 * s,
                s,
                hex_rgba(pal.accent, 220),
            );
        }

        type TextRow = (String, f32, f32, f32, TextRole, f32, (u8, u8, u8));
        let mut text_items: Vec<TextRow> = Vec::new();
        let text_rgb = hex_rgb(pal.text);
        let muted_rgb = hex_rgb(pal.muted);
        let accent_rgb = hex_rgb(pal.accent);
        let pulse_phase = self.pulse.phase();

        if !self.expanded {
            let lead = state.agents.first();
            let (kind, col, label) = if let Some(a) = lead {
                let (k, c) = phase_style(&a.phase, pal);
                (k, c, format!("{} · {}", a.title, a.status_text))
            } else {
                (
                    PhaseIconKind::Idle,
                    hex_rgba(pal.status_muted_dot, 255),
                    "无活跃会话".to_string(),
                )
            };
            if lead.is_some_and(|a| a.phase.is_pulsing()) && self.pulse.is_running() {
                draw_ring_halo(
                    &mut view,
                    18.0 * s,
                    h as f32 * 0.5,
                    6.0 * s,
                    pulse_phase,
                    col,
                );
            }
            draw_phase_icon(
                &mut view,
                18.0 * s,
                h as f32 * 0.5,
                10.0 * s,
                kind,
                col,
                bg_col,
            );
            if let Some(a) = lead {
                renderer.icons.draw_into(
                    &mut view,
                    &a.brand_id,
                    is_dark,
                    30.0 * s,
                    (h as f32 - 16.0 * s) * 0.5,
                    16.0 * s,
                );
            }
            text_items.push((
                label,
                52.0,
                8.0,
                w_dp as f32 - 64.0,
                TextRole::Body,
                11.5,
                text_rgb,
            ));
        } else {
            let max_rows = island_max_rows(1040.0 / self.scale);
            let mut cy_dp = 12.0;
            text_items.push((
                format!(
                    "Agent 活跃 · {} 个会话",
                    state.agents.len() + state.agent_overflow
                ),
                12.0,
                cy_dp,
                w_dp as f32 - 24.0,
                TextRole::BodyBold,
                12.0,
                text_rgb,
            ));
            cy_dp += 22.0;

            for row in state.agents.iter().take(max_rows) {
                let row_h_dp = if row.is_subagent { 26.0 } else { 28.0 };
                let x_off_dp = if row.is_subagent { 24.0 } else { 10.0 };
                let row_bg = if row.is_subagent {
                    hex_rgba(pal.subagent_surface, 255)
                } else {
                    bg_col
                };
                if row.is_subagent {
                    fill_rounded_rect(
                        &mut view,
                        x_off_dp * s,
                        (cy_dp + 1.0) * s,
                        (w_dp as f32 - x_off_dp - 10.0) * s,
                        (row_h_dp - 3.0) * s,
                        6.0 * s,
                        row_bg,
                    );
                    draw_branch_rail(
                        &mut view,
                        10.0 * s,
                        cy_dp * s,
                        row_h_dp * s,
                        s,
                        row.is_last_child,
                        hex_rgba(pal.subagent_rail, 255),
                    );
                }
                let (kind, col) = phase_style(&row.phase, pal);
                if row.phase.is_pulsing() && self.pulse.is_running() {
                    draw_ring_halo(
                        &mut view,
                        (x_off_dp + 8.0) * s,
                        (cy_dp + row_h_dp * 0.5) * s,
                        5.0 * s,
                        pulse_phase,
                        col,
                    );
                }
                draw_phase_icon(
                    &mut view,
                    (x_off_dp + 8.0) * s,
                    (cy_dp + row_h_dp * 0.5) * s,
                    9.0 * s,
                    kind,
                    col,
                    row_bg,
                );
                renderer.icons.draw_into(
                    &mut view,
                    &row.brand_id,
                    is_dark,
                    (x_off_dp + 18.0) * s,
                    (cy_dp + (row_h_dp - 14.0) * 0.5) * s,
                    14.0 * s,
                );
                let title_rgb = if row.is_subagent {
                    hex_rgb(pal.subagent)
                } else {
                    text_rgb
                };
                text_items.push((
                    row.title.clone(),
                    x_off_dp + 36.0,
                    cy_dp + 5.0,
                    w_dp as f32 - x_off_dp - 110.0,
                    TextRole::BodyBold,
                    11.0,
                    title_rgb,
                ));
                text_items.push((
                    row.elapsed_label.clone(),
                    w_dp as f32 - 58.0,
                    cy_dp + 6.0,
                    48.0,
                    TextRole::Numeric,
                    10.5,
                    muted_rgb,
                ));
                cy_dp += row_h_dp;
            }
            if state.agent_overflow > 0 {
                text_items.push((
                    format!("另有 {} 个会话 · 查看全部 →", state.agent_overflow),
                    12.0,
                    cy_dp + 2.0,
                    w_dp as f32 - 24.0,
                    TextRole::Body,
                    11.0,
                    accent_rgb,
                ));
            }
        }

        let (pw, ph) = (pm.width(), pm.height());
        if let Some(dw) = renderer.dwrite.as_ref() {
            for (text, x, y, mw, role, font_px, rgb) in &text_items {
                let _ = dw.draw_text_grayscale_dpi(
                    pm.data_mut(),
                    pw,
                    ph,
                    text,
                    *x,
                    *y,
                    *mw,
                    22.0,
                    *role,
                    *font_px,
                    s,
                    (rgb.0, rgb.1, rgb.2, 255),
                );
            }
            dib.copy_from_rgba_premul_strided(pm.data(), pw, w, h);
        } else {
            dib.copy_from_rgba_premul_strided(pm.data(), pw, w, h);
            for (text, x, y, _, _, font_px, rgb) in &text_items {
                let _ = dib.draw_gdi_fallback_text_alpha(
                    text,
                    (*x * s) as i32,
                    (*y * s) as i32,
                    (*font_px * s).round() as i32,
                    (rgb.0, rgb.1, rgb.2, 255),
                    false,
                );
            }
        }
        self.backing.present_layered(&self.win, self.pos, 255)
    }
}

fn phase_style(
    phase: &AgentPhase,
    pal: &tpm_core::presentation::SemanticPalette,
) -> (PhaseIconKind, tiny_skia::Color) {
    match phase {
        AgentPhase::Waiting => (
            PhaseIconKind::Waiting,
            hex_rgba(pal.status_waiting_dot, 255),
        ),
        AgentPhase::WaitingApproval => (
            PhaseIconKind::WaitingApproval,
            hex_rgba(pal.status_warning_dot, 255),
        ),
        AgentPhase::Running => (PhaseIconKind::Running, hex_rgba(pal.status_info_dot, 255)),
        AgentPhase::Completed => (PhaseIconKind::Completed, hex_rgba(pal.status_ok_dot, 255)),
        AgentPhase::Error => (PhaseIconKind::Error, hex_rgba(pal.status_error_dot, 255)),
        AgentPhase::Idle => (PhaseIconKind::Idle, hex_rgba(pal.status_muted_dot, 255)),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::state::fixture_view_state;

    #[test]
    fn island_pulse_auto_stops_for_waiting_only_resize_and_hide() -> Result<(), String> {
        let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let renderer = SharedRenderer::new();
        let active = fixture_view_state(true, false);
        let waiting = fixture_view_state(true, true);
        let mut island = IslandSurface::new(200, 10, true, false)?;

        island.show(&active, &renderer)?;
        assert!(island.timer_armed());
        island.set_resizing(true, &active);
        assert!(!island.timer_armed());
        island.set_resizing(false, &active);
        assert!(island.timer_armed());

        // Waiting-only must render static hollow blue-gray ring with zero pulse timer.
        island.render(&waiting, &renderer)?;
        assert!(!island.timer_armed());

        island.set_expanded(true, &active, &renderer)?;
        assert!(island.is_expanded());
        island.hide();
        assert!(!island.timer_armed());
        assert!(!island.backing_allocated());
        Ok(())
    }

    #[test]
    fn island_magnetic_snap_engages_near_top_center() -> Result<(), String> {
        let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let mut island = IslandSurface::new(0, 0, true, false)?;
        island.move_with_snap(850, 16, (0, 0, 1920, 1040), true);
        assert!(island.is_snapped());
        island.move_with_snap(100, 500, (0, 0, 1920, 1040), true);
        assert!(!island.is_snapped());
        assert!((ISLAND_OUTER_RADIUS_DP - 8.0).abs() < f64::EPSILON);
        Ok(())
    }
}
