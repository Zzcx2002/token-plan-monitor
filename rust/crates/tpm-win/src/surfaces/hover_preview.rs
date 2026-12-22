#![forbid(unsafe_code)]

//! `304dp` Hover Preview Overlay (`WS_EX_LAYERED` + `UpdateLayeredWindow(ULW_ALPHA)`).
//! Track 2 locked: `8dp` outer radius, 100% opaque `card` fill, `1px` `border`,
//! zero `DWMWCP_ROUND`/`SetWindowRgn`, work-area clamped, releases backing buffers on hide.

use tpm_core::presentation::{display_remaining, headroom_level, resolve_palette};

use super::{
    clamp_to_work_area, clear_active_rect, dp_to_px, hex_rgb, hex_rgba, SharedRenderer,
    SurfaceBacking,
};
use crate::render::canvas::{draw_card, draw_progress_bar, fill_rounded_rect, stroke_rounded_rect};
use crate::render::icons::{draw_phase_icon, PhaseIconKind};
use crate::state::{AgentPhase, ViewState};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::window::{Win32Window, WindowSpec};

pub const HOVER_WIDTH_DP: f64 = 304.0;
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
        let scale = win.dpi_scale();
        Ok(Self {
            win,
            backing: SurfaceBacking::new(),
            visible: false,
            pos: (0, 0),
            scale,
        })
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
        self.scale = self.win.dpi_scale();
        let h_dp = self.height_dp(state);
        let pw = dp_to_px(HOVER_WIDTH_DP, self.scale);
        let ph = dp_to_px(h_dp, self.scale);
        self.pos = compute_hover_geometry(anchor, (pw, ph), work, dp_to_px(10.0, self.scale));
        self.visible = true;
        self.win.show_no_activate();
        crate::win32_sys::tray_sys::track_mouse_leave(self.win.hwnd());
        self.render(state, renderer)
    }

    /// Hide preview overlay and immediately release backing `DibSurface`/`Pixmap` buffers.
    pub fn hide(&mut self) {
        if self.visible {
            self.win.hide();
            self.visible = false;
        }
        self.backing.release();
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
        let metered_h = if state.metered.enabled { 28.0 } else { 0.0 };
        let agent_h = if state.agents.is_empty() { 0.0 } else { 24.0 };
        36.0 + acc_rows as f64 * 32.0 + metered_h + agent_h + 16.0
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

        type TextRow = (String, f32, f32, f32, TextRole, f32, (u8, u8, u8));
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
        text_items.push((
            state.updated_label.clone(),
            w_dp - pad_dp - 56.0,
            11.0,
            56.0,
            TextRole::Body,
            11.0,
            muted_rgb,
        ));

        let mut cy_dp = 34.0;
        for acc in state.accounts.iter().take(4) {
            draw_card(
                &mut view,
                pad_dp * s,
                cy_dp * s,
                (w_dp - pad_dp * 2.0) * s,
                26.0 * s,
                6.0 * s,
                hex_rgba(pal.hud_slot, 255),
                hex_rgba(pal.border_subtle, 255),
            );
            renderer.icons.draw_into(
                &mut view,
                &acc.brand_id,
                is_dark,
                (pad_dp + 6.0) * s,
                (cy_dp + 5.0) * s,
                15.0 * s,
            );
            let wq = acc.windows.first();
            let used = wq.map(|x| x.used_percent).unwrap_or(0.0);
            let rem = display_remaining(used);
            let lvl = headroom_level(used, &acc.tone, "", 10.0);
            draw_progress_bar(
                &mut view,
                (pad_dp + 96.0) * s,
                (cy_dp + 10.0) * s,
                110.0 * s,
                5.0 * s,
                rem,
                10.0,
                lvl,
                pal,
            );
            text_items.push((
                acc.name.clone(),
                pad_dp + 26.0,
                cy_dp + 5.0,
                66.0,
                TextRole::BodyBold,
                11.0,
                text_rgb,
            ));
            let right_label = match wq {
                Some(x) => format!("{rem:.0}% · {}", x.reset_label),
                None => format!("{rem:.0}%"),
            };
            text_items.push((
                right_label,
                pad_dp + 212.0,
                cy_dp + 5.0,
                72.0,
                TextRole::Numeric,
                10.5,
                sec_rgb,
            ));
            cy_dp += 32.0;
        }

        if state.metered.enabled {
            let m = &state.metered;
            text_items.push((
                format!(
                    "今日按量：{}{:.2} · {:.1}k tok",
                    m.currency_symbol,
                    m.today_cost,
                    m.today_tokens as f64 / 1000.0
                ),
                pad_dp,
                cy_dp + 4.0,
                w_dp - pad_dp * 2.0,
                TextRole::Numeric,
                11.0,
                sec_rgb,
            ));
            cy_dp += 26.0;
        }

        if let Some(a) = state.agents.first() {
            let (kind, col) = match a.phase {
                AgentPhase::Waiting => (
                    PhaseIconKind::Waiting,
                    hex_rgba(pal.status_waiting_dot, 255),
                ),
                AgentPhase::WaitingApproval => (
                    PhaseIconKind::WaitingApproval,
                    hex_rgba(pal.status_warning_dot, 255),
                ),
                AgentPhase::Running => (PhaseIconKind::Running, hex_rgba(pal.status_info_dot, 255)),
                AgentPhase::Completed => {
                    (PhaseIconKind::Completed, hex_rgba(pal.status_ok_dot, 255))
                }
                AgentPhase::Error => (PhaseIconKind::Error, hex_rgba(pal.status_error_dot, 255)),
                AgentPhase::Idle => (PhaseIconKind::Idle, hex_rgba(pal.status_muted_dot, 255)),
            };
            draw_phase_icon(
                &mut view,
                (pad_dp + 6.0) * s,
                (cy_dp + 9.0) * s,
                9.0 * s,
                kind,
                col,
                card_bg,
            );
            text_items.push((
                format!(
                    "Agent：{}（共 {}）",
                    a.title,
                    state.agents.len() + state.agent_overflow
                ),
                pad_dp + 18.0,
                cy_dp + 2.0,
                w_dp - pad_dp * 2.0 - 20.0,
                TextRole::Body,
                11.0,
                muted_rgb,
            ));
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
                    20.0,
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
