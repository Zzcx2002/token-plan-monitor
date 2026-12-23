#![forbid(unsafe_code)]

//! `304dp` Hover Preview Overlay (`WS_EX_LAYERED` + `UpdateLayeredWindow(ULW_ALPHA)`).
//! Track 2 locked: `8dp` outer radius, 100% opaque `card` fill, `1px` `border`,
//! zero `DWMWCP_ROUND`/`SetWindowRgn`, work-area clamped, releases backing buffers on hide.

use tpm_core::presentation::{display_remaining, headroom_level, resolve_palette};

use super::{
    clamp_to_work_area, clear_active_rect, dp_to_px, dpi_scale_from, flush_text_rows_alpha,
    hex_rgb, hex_rgba, SharedRenderer, SurfaceBacking, TextRow,
};
use crate::render::canvas::{draw_card, draw_progress_bar, fill_rounded_rect, stroke_rounded_rect};
use crate::render::icons::{draw_phase_icon, PhaseIconKind};
use crate::state::{AgentPhase, ViewState};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::window::{Win32Window, WindowSpec};

pub const HOVER_WIDTH_DP: f64 = 304.0;
pub const HOVER_SHOW_TIMER_ID: usize = 0x601;
pub const HOVER_POLL_TIMER_ID: usize = 0x602;
pub const HOVER_SHOW_DELAY_MS: u32 = 350;
pub const HOVER_POLL_INTERVAL_MS: u32 = 150;
const HOVER_RADIUS_DP: f64 = 8.0;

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
    show_timer_armed: bool,
    poll_timer_armed: bool,
}

impl HoverPreviewSurface {
    pub fn new(is_dark: bool) -> Result<Self, String> {
        let pal = resolve_palette(is_dark);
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
            show_timer_armed: false,
            poll_timer_armed: false,
        })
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

    pub fn show_for_anchor(
        &mut self,
        anchor: (i32, i32, i32, i32),
        work: (i32, i32, i32, i32),
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> Result<(), String> {
        self.cancel_show_delay();
        self.scale = self.win.dpi_scale();
        let h_dp = self.height_dp(state);
        let pw = dp_to_px(HOVER_WIDTH_DP, self.scale);
        let ph = dp_to_px(h_dp, self.scale);
        self.pos = compute_hover_geometry(anchor, (pw, ph), work, dp_to_px(10.0, self.scale));
        self.visible = true;
        self.render(state, renderer)?;
        self.win.show_no_activate();
        crate::win32_sys::tray_sys::track_mouse_leave(self.win.hwnd());
        if !self.poll_timer_armed {
            self.win
                .set_timer(HOVER_POLL_TIMER_ID, HOVER_POLL_INTERVAL_MS);
            self.poll_timer_armed = true;
        }
        Ok(())
    }

    /// Hide preview overlay, kill hover timers, and immediately release backing buffers.
    pub fn hide(&mut self) {
        self.cancel_show_delay();
        if self.poll_timer_armed {
            self.win.kill_timer(HOVER_POLL_TIMER_ID);
            self.poll_timer_armed = false;
        }
        self.backing.hide_surface(&self.win, &mut self.visible);
    }

    /// True when screen `cursor` left both the preview bounds and its tray/card `anchor` (with 4px grace).
    pub fn should_auto_dismiss(&self, cursor: (i32, i32), anchor: (i32, i32, i32, i32)) -> bool {
        if !self.visible {
            return false;
        }
        let (cx, cy) = cursor;
        let in_rect = |r: (i32, i32, i32, i32), pad: i32| {
            cx >= r.0 - pad && cx <= r.2 + pad && cy >= r.1 - pad && cy <= r.3 + pad
        };
        !in_rect(self.win.get_rect(), 4) && !in_rect(anchor, 4)
    }

    fn height_dp(&self, state: &ViewState) -> f64 {
        let acc_rows = state.accounts.len().clamp(1, 4);
        let overflow_h = if state.accounts.len() > 4 { 18.0 } else { 0.0 };
        let metered_rows = state.metered.accounts.len().min(3);
        let metered_h = if state.metered.enabled {
            24.0 + metered_rows as f64 * 18.0
        } else {
            0.0
        };
        let agent_h = if state.agent_enabled && !state.agents.is_empty() {
            26.0
        } else {
            0.0
        };
        36.0 + acc_rows as f64 * 34.0 + overflow_h + metered_h + agent_h + 14.0
    }

    pub fn render(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
        if !self.visible {
            return Ok(());
        }
        let is_dark = state.effective_is_dark();
        let pal = resolve_palette(is_dark);
        let s = self.scale as f32;
        let w_dp = HOVER_WIDTH_DP as f32;
        let w = dp_to_px(HOVER_WIDTH_DP, self.scale) as u32;
        let h = dp_to_px(self.height_dp(state), self.scale) as u32;
        let (dib, pm) = self.backing.ensure(w, h)?;
        clear_active_rect(pm, w, h);

        let mut view = pm.as_mut();
        let radius = (HOVER_RADIUS_DP as f32) * s;
        let card_bg = hex_rgba(pal.card, 255);
        fill_rounded_rect(&mut view, 0.0, 0.0, w as f32, h as f32, radius, card_bg);
        stroke_rounded_rect(
            &mut view,
            0.5,
            0.5,
            w as f32 - 1.0,
            h as f32 - 1.0,
            radius,
            1.0,
            hex_rgba(pal.border, 255),
        );

        let mut text_items: Vec<TextRow> = Vec::new();
        let text_rgb = hex_rgb(pal.text);
        let sec_rgb = hex_rgb(pal.text_secondary);
        let muted_rgb = hex_rgb(pal.muted);

        let pad_dp = 12.0;
        text_items.push((
            "配额预览".to_string(),
            pad_dp,
            10.0,
            120.0,
            TextRole::BodyBold,
            12.0,
            text_rgb,
        ));
        let upd_w =
            crate::main_window::controls::estimate_text_width_dp(&state.updated_label, 11.0)
                .clamp(28.0, 110.0);
        text_items.push((
            crate::main_window::controls::fit_dp(&state.updated_label, upd_w, 11.0),
            w_dp - 8.0 - upd_w,
            11.0,
            upd_w,
            TextRole::Body,
            11.0,
            muted_rgb,
        ));

        let mut cy_dp = 34.0;
        let is_empty =
            state.accounts.is_empty() && !state.metered.enabled && state.agents.is_empty();
        if is_empty {
            let msg = if state.is_refreshing {
                "正在拉取配额与用量…"
            } else {
                "暂未配置套餐或按量账号"
            };
            text_items.push((
                msg.to_string(),
                pad_dp,
                cy_dp + 6.0,
                w_dp - pad_dp * 2.0,
                TextRole::Body,
                11.0,
                muted_rgb,
            ));
            cy_dp += 30.0;
        } else if state.accounts.is_empty() {
            let msg = if state.is_refreshing {
                "正在加载套餐配额…"
            } else {
                "暂无套餐账号"
            };
            text_items.push((
                msg.to_string(),
                pad_dp,
                cy_dp + 6.0,
                w_dp - pad_dp * 2.0,
                TextRole::Body,
                11.0,
                muted_rgb,
            ));
            cy_dp += 30.0;
        } else {
            for acc in state.accounts.iter().take(4) {
                draw_card(
                    &mut view,
                    pad_dp * s,
                    cy_dp * s,
                    (w_dp - pad_dp * 2.0) * s,
                    28.0 * s,
                    6.0 * s,
                    hex_rgba(pal.hud_slot, 255),
                    hex_rgba(pal.border_subtle, 255),
                );
                renderer.icons.draw_into(
                    &mut view,
                    &acc.brand_id,
                    is_dark,
                    (pad_dp + 6.0) * s,
                    (cy_dp + 6.0) * s,
                    15.0 * s,
                );
                let wq = acc.windows.first();
                let used = wq.map(|x| x.used_percent).unwrap_or(0.0);
                let thresh = wq.map(|x| x.threshold_percent).unwrap_or(10.0);
                let rem = display_remaining(used);
                let lvl = headroom_level(
                    used,
                    &acc.tone,
                    wq.map(|x| x.risk.as_str()).unwrap_or(""),
                    thresh,
                );
                let right_label = if let Some(err) = acc.last_error.as_deref() {
                    format!("异常 · {}", err.chars().take(6).collect::<String>())
                } else if acc.is_stale {
                    format!("{rem:.0}% · 旧")
                } else if let Some(x) = wq {
                    if let Some(w2) = acc.windows.get(1) {
                        let rem2 = display_remaining(w2.used_percent);
                        format!("{rem:.0}% / {rem2:.0}%")
                    } else {
                        let clean_r = super::card_chrome::normalize_reset_label(&x.reset_label);
                        if clean_r.is_empty() {
                            format!("{rem:.0}%")
                        } else {
                            format!("{rem:.0}% · {clean_r}")
                        }
                    }
                } else {
                    format!("{rem:.0}%")
                };
                let right_w =
                    (crate::main_window::controls::estimate_text_width_dp(&right_label, 10.0)
                        + 10.0)
                        .clamp(48.0, 112.0);
                let name_w = 64.0_f32;
                let bar_x = pad_dp + 26.0 + name_w + 6.0;
                let bar_w = (w_dp - pad_dp - right_w - 10.0 - bar_x).max(36.0);
                draw_progress_bar(
                    &mut view,
                    bar_x * s,
                    (cy_dp + 11.0) * s,
                    bar_w * s,
                    5.0 * s,
                    rem,
                    thresh,
                    lvl,
                    pal,
                );
                text_items.push((
                    crate::main_window::controls::fit_dp(&acc.name, name_w, 11.0),
                    pad_dp + 26.0,
                    cy_dp + 6.0,
                    name_w,
                    TextRole::BodyBold,
                    11.0,
                    text_rgb,
                ));
                let right_col = if acc.last_error.is_some() {
                    hex_rgb(pal.error)
                } else if acc.is_stale {
                    hex_rgb(pal.warning)
                } else {
                    sec_rgb
                };
                text_items.push((
                    crate::main_window::controls::fit_dp(&right_label, right_w, 10.0),
                    w_dp - pad_dp - right_w - 4.0,
                    cy_dp + 6.0,
                    right_w,
                    TextRole::Numeric,
                    10.0,
                    right_col,
                ));
                cy_dp += 34.0;
            }
            if state.accounts.len() > 4 {
                text_items.push((
                    format!("+{} 个套餐账号", state.accounts.len() - 4),
                    pad_dp,
                    cy_dp - 2.0,
                    w_dp - pad_dp * 2.0,
                    TextRole::Body,
                    10.0,
                    muted_rgb,
                ));
                cy_dp += 16.0;
            }
        }

        if state.metered.enabled {
            let m = &state.metered;
            let cost_str = super::format_cost(&m.currency_symbol, m.today_cost, m.is_estimated);
            text_items.push((
                format!(
                    "今日按量：{cost_str} · {:.1}k tok",
                    m.today_tokens as f64 / 1000.0
                ),
                pad_dp,
                cy_dp + 2.0,
                w_dp - pad_dp * 2.0,
                TextRole::Numeric,
                11.0,
                sec_rgb,
            ));
            cy_dp += 20.0;
            for ma in m.accounts.iter().take(3) {
                renderer.icons.draw_into(
                    &mut view,
                    &ma.brand_id,
                    is_dark,
                    (pad_dp + 4.0) * s,
                    (cy_dp + 2.0) * s,
                    12.0 * s,
                );
                let mut detail =
                    super::format_cost(&m.currency_symbol, ma.today_cost, ma.is_estimated);
                if let Some(pts) = ma.points_balance {
                    detail.push_str(&format!(" · {}pts", pts.round_dp(0)));
                } else if let Some(bal) = ma.balance {
                    detail.push_str(&format!(
                        " · 余{}",
                        super::format_cost(&m.currency_symbol, bal, false)
                    ));
                }
                let col = if ma.balance_alert {
                    hex_rgb(pal.warning)
                } else {
                    muted_rgb
                };
                let det_w = crate::main_window::controls::estimate_text_width_dp(&detail, 10.0)
                    .clamp(48.0, w_dp - pad_dp - 110.0 - 8.0);
                text_items.push((
                    crate::main_window::controls::fit_dp(&ma.name, 84.0, 10.0),
                    pad_dp + 20.0,
                    cy_dp,
                    84.0,
                    TextRole::Body,
                    10.0,
                    sec_rgb,
                ));
                text_items.push((
                    crate::main_window::controls::fit_dp(&detail, det_w, 10.0),
                    w_dp - 8.0 - det_w,
                    cy_dp,
                    det_w,
                    TextRole::Numeric,
                    10.0,
                    col,
                ));
                cy_dp += 18.0;
            }
            cy_dp += 4.0;
        }

        if state.agent_enabled {
            let active_agents: Vec<_> = state
                .agents
                .iter()
                .filter(|a| a.phase != AgentPhase::Idle)
                .collect();
            if let Some(a) = active_agents.first() {
                let (kind, col) = match a.phase {
                    AgentPhase::Waiting => (
                        PhaseIconKind::Waiting,
                        hex_rgba(pal.status_waiting_dot, 255),
                    ),
                    AgentPhase::WaitingApproval => (
                        PhaseIconKind::WaitingApproval,
                        hex_rgba(pal.status_warning_dot, 255),
                    ),
                    AgentPhase::Running => {
                        (PhaseIconKind::Running, hex_rgba(pal.status_info_dot, 255))
                    }
                    AgentPhase::Completed => {
                        (PhaseIconKind::Completed, hex_rgba(pal.status_ok_dot, 255))
                    }
                    AgentPhase::Idle => (PhaseIconKind::Idle, hex_rgba(pal.status_muted_dot, 255)),
                };
                fill_rounded_rect(
                    &mut view,
                    pad_dp * s,
                    cy_dp * s,
                    (w_dp - pad_dp * 2.0) * s,
                    20.0 * s,
                    5.0 * s,
                    hex_rgba(pal.hud_slot, 255),
                );
                draw_phase_icon(
                    &mut view,
                    (pad_dp + 9.0) * s,
                    (cy_dp + 10.0) * s,
                    9.0 * s,
                    kind,
                    col,
                    hex_rgba(pal.hud_slot, 255),
                );
                text_items.push((
                    format!(
                        "Agent：{}（共 {}）",
                        a.title,
                        active_agents.len() + state.agent_overflow
                    ),
                    pad_dp + 21.0,
                    cy_dp + 3.0,
                    w_dp - pad_dp * 2.0 - 26.0,
                    TextRole::Body,
                    10.5,
                    sec_rgb,
                ));
            }
        }

        flush_text_rows_alpha(
            dib,
            pm,
            w,
            h,
            renderer.dwrite.as_ref(),
            &text_items,
            20.0,
            s,
        );
        self.backing.present_layered(&self.win, self.pos, 255)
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
        assert!(preview.is_visible());
        assert!(preview.backing_allocated());
        preview.hide();
        assert!(!preview.is_visible());
        assert!(!preview.backing_allocated());
        Ok(())
    }
}
