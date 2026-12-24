#![forbid(unsafe_code)]

//! `304dp` Hover Preview Overlay (`WS_EX_LAYERED` + `UpdateLayeredWindow(ULW_ALPHA)`).
//! Track 2 locked: `8dp` outer radius, 100% opaque `card` fill, `1px` `border`,
//! zero `DWMWCP_ROUND`/`SetWindowRgn`, work-area clamped, releases backing buffers on hide.

use tpm_core::presentation::resolve_palette;

use super::layered_shadow::{
    draw_layered_shadow, pad_px as shadow_pad_px, popup_shadow_spec, window_pos_from_content,
    ShadowSpec, POPUP_SHADOW_PAD_DP,
};
use super::{
    clamp_to_work_area, clear_active_rect, dp_to_px, dpi_scale_from, flush_text_rows_alpha,
    hex_rgb, hex_rgba, trailing_text_x, SharedRenderer, SurfaceBacking, TextRow,
};
use crate::render::canvas::{fill_rounded_rect, stroke_rounded_rect};
use crate::state::ViewState;
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::window::{Win32Window, WindowSpec};
use crate::win32_sys::window_proc_nc::{set_layered_hit_pad, LayeredHitPad};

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
    #[inline(never)]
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

    #[cfg(test)]
    pub fn outer_ring_max_alpha(&self) -> Option<u8> {
        self.backing.outer_ring_max_alpha()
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
        set_layered_hit_pad(self.win.hwnd_key(), None);
        self.backing.hide_surface(&self.win, &mut self.visible);
    }

    /// True when screen `cursor` left both the visual preview bounds and its `anchor` (4px grace).
    pub fn should_auto_dismiss(&self, cursor: (i32, i32), anchor: (i32, i32, i32, i32)) -> bool {
        if !self.visible {
            return false;
        }
        let (cx, cy) = cursor;
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let wr = self.win.get_rect();
        let vis = (wr.0 + pad, wr.1 + pad, wr.2 - pad, wr.3 - pad);
        let in_r = |r: (i32, i32, i32, i32), g: i32| {
            cx >= r.0 - g && cx <= r.2 + g && cy >= r.1 - g && cy <= r.3 + g
        };
        !in_r(vis, 4) && !in_r(anchor, 4)
    }

    #[cfg(feature = "ui-snapshot")]
    pub(super) fn content_size_dp(&self, state: &ViewState) -> (f64, f64) {
        (HOVER_WIDTH_DP, self.height_dp(state))
    }

    fn height_dp(&self, state: &ViewState) -> f64 {
        let acc_rows = state.accounts.len().clamp(1, 4);
        let row_h = if HOVER_WIDTH_DP < 290.0 { 44.0 } else { 34.0 };
        let overflow_h = if state.accounts.len() > 4 { 18.0 } else { 0.0 };
        let metered_h = if state.metered.enabled {
            24.0 + state.metered.accounts.len().min(3) as f64 * 18.0
        } else {
            0.0
        };
        let agent_h = if state.agent_enabled && !state.agents.is_empty() {
            26.0
        } else {
            0.0
        };
        36.0 + acc_rows as f64 * row_h + overflow_h + metered_h + agent_h + 14.0
    }

    pub fn render(&mut self, state: &ViewState, renderer: &SharedRenderer) -> Result<(), String> {
        if !self.visible {
            return Ok(());
        }
        let is_dark = state.effective_is_dark();
        let pal = resolve_palette(is_dark);
        let s = self.scale as f32;
        let w_dp = HOVER_WIDTH_DP as f32;
        let cw = dp_to_px(HOVER_WIDTH_DP, self.scale) as u32;
        let ch = dp_to_px(self.height_dp(state), self.scale) as u32;
        let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, self.scale);
        let pf = pad as f32;
        let pdp = pf / s;
        let w = cw + (pad as u32) * 2;
        let h = ch + (pad as u32) * 2;
        let radius = (HOVER_RADIUS_DP as f32) * s;
        set_layered_hit_pad(
            self.win.hwnd_key(),
            Some(LayeredHitPad {
                pad_px: pad,
                radius_px: radius,
            }),
        );
        self.backing.with_scratch(renderer, w, h, |dib, pm| {
            clear_active_rect(pm, w, h);

            let mut view = pm.as_mut();
            draw_layered_shadow(
                &mut view,
                cw,
                ch,
                pad,
                radius,
                s,
                if is_dark {
                    ShadowSpec {
                        y_off_dp: 3.0,
                        max_alpha: 0.28,
                    }
                } else {
                    popup_shadow_spec(false)
                },
            );
            let card_bg = hex_rgba(pal.card, 255);
            fill_rounded_rect(&mut view, pf, pf, cw as f32, ch as f32, radius, card_bg);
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

            let mut text_items: Vec<TextRow> = Vec::new();
            let text_rgb = hex_rgb(pal.text);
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
            let upd_fit = crate::main_window::controls::fit_dp(&state.updated_label, upd_w, 11.0);
            let (ux, umw) = trailing_text_x(
                renderer.dwrite.as_ref(),
                &upd_fit,
                TextRole::Body,
                11.0,
                upd_w,
                20.0,
                s,
                w_dp - pad_dp,
            );
            text_items.push((upd_fit, ux, 11.0, umw, TextRole::Body, 11.0, muted_rgb));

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
                super::hover_render::draw_hover_plan_accounts(
                    &mut view,
                    &mut text_items,
                    state,
                    renderer,
                    pal,
                    is_dark,
                    pf,
                    pad_dp,
                    w_dp,
                    &mut cy_dp,
                    s,
                );
            }

            if state.metered.enabled {
                super::hover_render::draw_hover_metered_section(
                    &mut view,
                    &mut text_items,
                    state,
                    renderer,
                    pal,
                    is_dark,
                    pf,
                    pad_dp,
                    w_dp,
                    &mut cy_dp,
                    s,
                );
            }

            if state.agent_enabled {
                super::hover_render::draw_hover_agent_row(
                    &mut view,
                    &mut text_items,
                    state,
                    renderer,
                    pal,
                    is_dark,
                    pf,
                    pad_dp,
                    w_dp,
                    cy_dp,
                    s,
                );
            }

            for item in &mut text_items {
                item.1 += pdp;
                item.2 += pdp;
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
        })?;
        self.backing
            .present_layered(&self.win, window_pos_from_content(self.pos, pad), 255)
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

impl Drop for HoverPreviewSurface {
    fn drop(&mut self) {
        set_layered_hit_pad(self.win.hwnd_key(), None);
    }
}
