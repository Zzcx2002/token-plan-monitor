#![forbid(unsafe_code)]

//! Render & child-`EDIT` synchronization for `MainWindowSurface` (split from `mod.rs`).
//! Runs `sync_settings_edits_and_shake` (`DeferWindowPos`/hide/destroy) BEFORE `present_opaque`
//! so `WS_CLIPCHILDREN` clips strictly against the NEW child rects (zero unpainted holes).

use std::time::Instant;

use tpm_core::presentation::{chrome_button_size, resolve_palette};

use crate::main_window::body_clip;
use crate::main_window::chrome::{self, draw_titlebar_and_nav};
use crate::main_window::controls::{draw_fluent_scrollbar, draw_hover_tooltip};
use crate::main_window::settings::render_settings_tab;
use crate::main_window::tab_history::render_history_tab;
use crate::main_window::tab_overview::render_overview_tab;
use crate::main_window::tab_tokens::render_tokens_tab;
use crate::main_window::MainWindowSurface;
use crate::state::ViewState;
use crate::state_m3::MainTab;
use crate::surfaces::{clamp_to_work_area, fill_active_rect, hex_rgb, SharedRenderer};

impl MainWindowSurface {
    pub fn clamp_to_work_area(&self, work: (i32, i32, i32, i32)) {
        let (l, t, r, b) = self.win.get_rect();
        let (w, h) = ((r - l).max(1), (b - t).max(1));
        let (nx, ny) = clamp_to_work_area(l, t, w, h, work, 8);
        if nx != l || ny != t {
            self.win.set_position(nx, ny, w, h);
        }
    }

    pub(super) fn body_y_dp(&self) -> f32 {
        chrome_button_size(self.width_dp).height_dp as f32 + 48.0
    }

    pub(super) fn settings_viewport_top_dp(&self) -> f32 {
        self.body_y_dp() + body_clip::SETTINGS_SUBTAB_BAR_H_DP
    }

    pub(super) fn render_inner(
        &mut self,
        state: &ViewState,
        renderer: &SharedRenderer,
        allow_refocus: bool,
    ) -> Result<(), String> {
        let scale = self.win.dpi_scale().max(0.5) as f32;
        let is_dark = state.effective_is_dark();
        let palette = resolve_palette(is_dark);
        let (cw, ch) = self.win.get_client_size();
        let (w_px, h_px, w_dp, h_dp) = if cw > 0 && ch > 0 {
            (cw as u32, ch as u32, cw as f32 / scale, ch as f32 / scale)
        } else {
            let wd = self.width_dp.max(240.0) as f32;
            let hd = self.height_dp.max(200.0) as f32;
            (
                (wd * scale).round().max(1.0) as u32,
                (hd * scale).round().max(1.0) as u32,
                wd,
                hd,
            )
        };

        let theme_switched = self.last_chrome_dark != Some(is_dark);
        if theme_switched {
            self.win.set_surface_rgb(hex_rgb(palette.surface));
            self.win
                .set_edit_colors(hex_rgb(palette.field), hex_rgb(palette.text));
            self.win
                .update_chrome(is_dark, hex_rgb(palette.border), false);
            self.last_chrome_dark = Some(is_dark);
        }

        let body_y = self.body_y_dp();
        let settings_vp_top = self.settings_viewport_top_dp();
        let (dib, pm) = self.backing.ensure(w_px, h_px)?;
        fill_active_rect(pm, w_px, h_px, hex_rgb(palette.surface));

        self.hits.clear();
        self.texts.clear();
        self.edits_buf.clear();
        let now = Instant::now();
        let mut pmut = pm.as_mut();

        let content_w =
            (w_dp - 2.0 * crate::render::layout_kit::Space::CONTENT_PAD_X_DP).max(180.0);
        let viewport_bottom = (h_dp - 8.0).max(body_y + 40.0);

        // Render active tab body FIRST so chrome + surface mask strictly clip scrolled pixels.
        self.content_h = match self.active_tab {
            MainTab::Overview => render_overview_tab(
                &mut pmut,
                &mut self.texts,
                &mut self.hits,
                state,
                &self.overview,
                renderer.icons,
                crate::render::layout_kit::Space::CONTENT_PAD_X_DP,
                body_y,
                content_w,
                viewport_bottom,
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
                crate::render::layout_kit::Space::CONTENT_PAD_X_DP,
                body_y,
                content_w,
                viewport_bottom,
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
                &mut self.history,
                renderer.icons,
                crate::render::layout_kit::Space::CONTENT_PAD_X_DP,
                body_y,
                content_w,
                viewport_bottom,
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
                crate::render::layout_kit::Space::CONTENT_PAD_X_DP,
                body_y,
                content_w,
                self.scroll_y,
                (viewport_bottom - body_y).max(40.0),
                scale,
                palette,
            ),
        };
        if self.active_tab == MainTab::Settings {
            body_clip::draw_focused_edit_outline(
                &mut pmut,
                &self.edits_buf,
                self.edit_host.focused_field_id(),
                scale,
                palette,
            );
        }
        body_clip::finalize_body_clip(
            &mut pmut,
            &mut self.texts,
            &mut self.hits,
            self.active_tab == MainTab::Settings,
            self.settings.active_subtab,
            w_dp,
            h_dp,
            body_y,
            content_w,
            viewport_bottom,
            scale,
            palette,
        );

        let _ = draw_titlebar_and_nav(
            &mut pmut,
            &mut self.texts,
            &mut self.hits,
            self.width_dp,
            w_dp,
            scale,
            palette,
            is_dark,
            self.active_tab,
            self.min_state,
            self.max_state,
            self.close_state,
            self.theme_state,
            self.focused_chrome.as_ref(),
            self.win.is_maximized(),
        );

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

        chrome::draw_export_toast_opt(
            &mut pmut,
            &mut self.texts,
            self.export_feedback.as_ref(),
            now,
            w_dp,
            h_dp,
            scale,
            palette,
        );
        // Handle pending focus scrolling BEFORE copying pixels to the DIB (eliminates redundant blit).
        let mut focus_after_refocus = None;
        let mut needs_refocus = false;
        if allow_refocus && self.active_tab == MainTab::Settings && self.visible {
            if let Some(fid) = self.settings.pending_focus_field {
                if let Some(spec) = self.edits_buf.iter().find(|s| s.id == fid) {
                    let fy_dp = spec.y_px as f32 / scale.max(0.5);
                    let max_scroll = (self.content_h - vh).max(0.0);
                    let mut next_scroll = self.scroll_y;
                    if fy_dp < settings_vp_top + 4.0 {
                        next_scroll = (self.scroll_y - (settings_vp_top + 4.0 - fy_dp))
                            .clamp(0.0, max_scroll);
                    } else if fy_dp + 44.0 > body_y + vh {
                        next_scroll =
                            (self.scroll_y + (fy_dp + 44.0 - (body_y + vh))).clamp(0.0, max_scroll);
                    }
                    if (next_scroll - self.scroll_y).abs() > 0.5 {
                        self.scroll_y = next_scroll;
                        needs_refocus = true;
                        focus_after_refocus = self.settings.pending_focus_field.take();
                    }
                }
            }
        }
        if needs_refocus {
            let _ = (dib, pm);
            let res = self.render_inner(state, renderer, false);
            if res.is_ok() {
                if let Some(fid) = focus_after_refocus {
                    let _ = self.edit_host.focus_field(fid);
                }
            }
            return res;
        }
        let pm_w = pm.width();
        dib.copy_from_rgba_premul_strided(pm.data(), pm_w, w_px, h_px);
        let _ = (dib, pm);
        let refocused_fid = if allow_refocus && self.active_tab == MainTab::Settings && self.visible
        {
            self.settings.pending_focus_field.take()
        } else {
            None
        };
        crate::main_window::controls::recenter_action_button_texts(
            &mut self.texts,
            &self.hits,
            renderer.dwrite.as_ref(),
            scale,
        );
        if let Some((dib, _)) = self.backing.dib_mut() {
            chrome::draw_main_texts(dib, &self.texts, renderer.dwrite.as_ref(), scale);
        }

        // Move/hide/destroy child EDIT HWNDs BEFORE present_opaque so WS_CLIPCHILDREN clips R_new.
        let focus_target = if self.active_tab == MainTab::Settings && self.visible {
            self.sync_settings_edits_and_shake(body_y, scale)
                .or(refocused_fid)
        } else {
            None
        };
        let res = self.backing.present_opaque(&self.win);
        if theme_switched && self.visible {
            self.win.redraw_all_children();
        }
        if let Some(fid) = focus_target {
            let _ = self.edit_host.focus_field(fid);
        }
        res
    }
}
