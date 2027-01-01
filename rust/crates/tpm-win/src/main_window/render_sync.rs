#![forbid(unsafe_code)]

//! Render & child-`EDIT` synchronization for `MainWindowSurface` (split from `mod.rs`).
//! Runs `sync_settings_edits_and_shake` (`DeferWindowPos`/hide/destroy) BEFORE `present_opaque`
//! so `WS_CLIPCHILDREN` clips strictly against the NEW child rects (zero unpainted holes).

use std::time::Instant;

use crate::main_window::body_clip;
use crate::main_window::chrome;
use crate::main_window::controls::draw_fluent_scrollbar;
use crate::main_window::input::FocusZone;
use crate::main_window::overlay;
use crate::main_window::settings::{render_hookup_page, render_settings_tab};
use crate::main_window::sidebar;
use crate::main_window::tab_history::render_history_tab;
use crate::main_window::tab_overview::render_overview_tab_with_pulse;
use crate::main_window::tab_tokens::render_tokens_tab_with_pulse;
use crate::main_window::MainWindowSurface;
use crate::state::ViewState;
use crate::state_m3::MainTab;
use crate::surfaces::{clamp_to_work_area, dib_pixmap_mut, hex_rgb, SharedRenderer};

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
        self.shell_layout().body_y
    }

    pub(super) fn render_inner(
        &mut self,
        state: &ViewState,
        renderer: &SharedRenderer,
        allow_refocus: bool,
    ) -> Result<(), String> {
        let scale = self.win.dpi_scale().max(0.5) as f32;
        let is_dark = state.effective_is_dark();
        let palette_id = crate::render::palette_presets::palette_id_for_state(state);
        let palette = crate::render::palette_presets::resolve_palette_preset(is_dark, palette_id);
        let _palette_guard = crate::render::palette_presets::PaletteFrameGuard::enter(palette_id);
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
        let instant = self.should_snap_instant();
        let theme_key = (is_dark, palette_id);
        let theme_switched = self.last_chrome_theme != Some(theme_key);
        if theme_switched {
            self.anim.snap_all();
            self.kill_anim_timer();
            self.sidebar.trigger_theme_icon_pop(instant);
            self.win.set_surface_rgb(hex_rgb(palette.surface));
            self.win
                .set_edit_colors(hex_rgb(palette.field), hex_rgb(palette.text));
            self.win
                .update_chrome(is_dark, hex_rgb(palette.border), false);
            self.last_chrome_theme = Some(theme_key);
        }
        let has_err = state.m3.as_ref().is_some_and(|m| m.proxy_error.is_some())
            || state.accounts.iter().any(|a| a.last_error.is_some());
        self.sidebar
            .sync_refreshing(state.is_refreshing, has_err, instant);
        let nav_idx = MainTab::ALL
            .iter()
            .position(|t| *t == self.active_tab)
            .unwrap_or(0);
        if self.anim.nav_thumb_pos(nav_idx).is_nan() {
            self.anim.set_nav_target(nav_idx, true);
        }
        let shell = sidebar::ShellLayout::compute_with_resize(
            w_dp,
            h_dp,
            self.sidebar.width_dp(),
            self.sidebar.target_width_dp(),
            self.active_tab,
            self.is_resizing,
        );
        let (body_y, vp_top, vp_bot) = (shell.body_y, shell.clip_top, shell.viewport_bottom);
        let slide_y = body_y + self.sidebar.tab_enter_offset_dp();
        let dib = self.backing.ensure_dib(w_px, h_px)?;
        let mut pmut = dib_pixmap_mut(dib)?;
        fill_main_l0_canvas(&mut pmut, w_px, h_px, scale, is_dark, palette);
        self.hits.clear();
        self.texts.clear();
        self.overlay_texts.clear();
        self.edits_buf.clear();
        let now = Instant::now();
        let _anim_guard = crate::main_window::anim::AnimFrameGuard::enter(self.anim);
        let _sidebar_anim_guard =
            crate::main_window::tokens_share::SidebarAnimFrameGuard::enter(self.sidebar);
        let _pulse_guard = crate::main_window::tokens_share::FrameRefreshPulseGuard::enter(
            self.sidebar.refresh_pulse_t,
        );
        let _edit_x_guard =
            body_clip::EditClipXGuard::enter(shell.sidebar_w, w_dp, self.sidebar.edits_deferred());
        let is_settings = self.active_tab == MainTab::Settings;
        let is_edit_tab = matches!(self.active_tab, MainTab::Settings | MainTab::Hookup);
        let vh = shell.viewport_h();
        let ox = shell.content_x;
        let cw_dp = shell.content_w;
        self.overview.tick_delta_secs = self.snapshot_received_at.elapsed().as_secs();
        if self.active_tab == MainTab::Overview {
            let _ = self.quota_anim.sync_from_state(state, instant);
        }
        let _quota_guard = crate::main_window::overview_quota_anim::OverviewQuotaFrameGuard::enter(
            self.quota_anim,
        );
        let phase_slot_guard = crate::render::agent_phase_anim::PhaseSlotFrameGuard::enter(
            false,
            self.anim.reduce_motion(),
        );
        let mut overlay_queue = {
            let og = overlay::OverlayFrameGuard::enter(vp_top, vp_bot, w_dp);
            self.content_h = match self.active_tab {
                MainTab::Overview => {
                    8.0 + render_overview_tab_with_pulse(
                        &mut pmut,
                        &mut self.texts,
                        &mut self.hits,
                        state,
                        &self.overview,
                        renderer.icons,
                        ox,
                        slide_y + 8.0,
                        cw_dp,
                        vp_bot,
                        self.scroll_y,
                        scale,
                        palette,
                        crate::main_window::tokens_share::frame_refresh_pulse(),
                    )
                }
                MainTab::Tokens => {
                    8.0 + render_tokens_tab_with_pulse(
                        &mut pmut,
                        &mut self.texts,
                        &mut self.hits,
                        state,
                        &self.tokens,
                        renderer.icons,
                        ox,
                        slide_y + 8.0,
                        cw_dp,
                        vp_bot,
                        self.scroll_y,
                        scale,
                        palette,
                        now,
                        crate::main_window::tokens_share::frame_refresh_pulse(),
                    )
                }
                MainTab::History => {
                    8.0 + render_history_tab(
                        &mut pmut,
                        &mut self.texts,
                        &mut self.hits,
                        state,
                        &mut self.history,
                        renderer.icons,
                        ox,
                        slide_y + 8.0,
                        cw_dp,
                        vp_bot,
                        self.scroll_y,
                        scale,
                        palette,
                    )
                }
                MainTab::Hookup => {
                    8.0 + render_hookup_page(
                        &mut pmut,
                        &mut self.texts,
                        &mut self.hits,
                        &mut self.edits_buf,
                        &self.settings,
                        Some(renderer.icons),
                        is_dark,
                        ox,
                        slide_y + 8.0 - self.scroll_y,
                        cw_dp,
                        vp_top,
                        vp_bot,
                        scale,
                        palette,
                    )
                }
                MainTab::Settings => render_settings_tab(
                    &mut pmut,
                    &mut self.texts,
                    &mut self.hits,
                    &mut self.edits_buf,
                    state,
                    &self.settings,
                    Some(renderer.icons),
                    ox,
                    slide_y,
                    cw_dp,
                    self.scroll_y,
                    (vp_bot - body_y).max(40.0),
                    scale,
                    palette,
                ),
            };
            og.take_queue()
        };
        self.phase_slots = if self.active_tab == MainTab::Overview {
            phase_slot_guard.take()
        } else {
            let _ = phase_slot_guard.take();
            crate::render::agent_phase_anim::PhaseSlotList::new()
        };
        let max_scroll = (self.content_h - vh).max(0.0);
        if allow_refocus && self.pending_scroll_to_bottom && self.visible {
            self.pending_scroll_to_bottom = false;
            if (max_scroll - self.scroll_y).abs() > 0.5 {
                self.scroll_y = max_scroll;
                self.scroll_anim.snap(max_scroll);
                let _ = (pmut,);
                return self.render_inner(state, renderer, false);
            }
        }
        let mut focus_after_refocus = None;
        let mut needs_refocus = false;
        if allow_refocus && is_edit_tab && self.visible {
            if let Some(fid) = self.settings.pending_focus_field {
                if let Some(spec) = self.edits_buf.iter().find(|s| s.id == fid) {
                    let fy_dp = spec.y_px as f32 / scale.max(0.5);
                    let mut next_scroll = self.scroll_y;
                    if fy_dp < vp_top + 4.0 {
                        next_scroll =
                            (self.scroll_y - (vp_top + 4.0 - fy_dp)).clamp(0.0, max_scroll);
                    } else if fy_dp + 44.0 > body_y + vh {
                        next_scroll =
                            (self.scroll_y + (fy_dp + 44.0 - (body_y + vh))).clamp(0.0, max_scroll);
                    }
                    if (next_scroll - self.scroll_y).abs() > 0.5 {
                        self.scroll_y = next_scroll;
                        self.scroll_anim.snap(next_scroll);
                        needs_refocus = true;
                        focus_after_refocus = self.settings.pending_focus_field.take();
                    }
                }
            }
        }
        if needs_refocus {
            let _ = (pmut,);
            let res = self.render_inner(state, renderer, false);
            if res.is_ok() && !self.sidebar.edits_deferred() {
                if let Some(fid) = focus_after_refocus {
                    let _ = self.edit_host.focus_field(fid);
                }
            }
            return res;
        }
        overlay_queue.rail_tooltip = overlay::layout_rail_tooltip(&shell, &self.sidebar);
        overlay_queue.export_toast = overlay::layout_export_toast(
            self.export_feedback.as_ref(),
            now,
            shell.pane_x,
            w_dp,
            h_dp,
        )
        .or_else(|| {
            self.overlay_anim.toast_closing().map(|(msg, is_err)| {
                let pane_w = (w_dp - shell.pane_x).max(160.0);
                let tw = (pane_w - 48.0).clamp(160.0, 460.0);
                chrome::ExportToastSpec {
                    rect: [
                        shell.pane_x + (pane_w - tw) * 0.5,
                        (h_dp - 42.0).max(60.0),
                        tw,
                        28.0,
                    ],
                    msg: msg.clone(),
                    is_err: *is_err,
                }
            })
        });
        if let Some(et) = overlay_queue.export_toast.as_mut() {
            et.rect[1] += self.overlay_anim.toast_slide_y_dp();
        }
        let mut overlay_layout =
            overlay::layout_overlays(&overlay_queue, &shell, scale, self.overlay_popup_scroll);
        self.overlay_anim
            .apply_select_transition(&mut overlay_layout, scale, instant);
        if let Some((rect, max_s)) = overlay_layout.primary_select_scroll_info() {
            self.last_overlay_popup_rect = Some(rect);
            self.last_overlay_popup_max_scroll = max_s;
            self.overlay_popup_scroll = self.overlay_popup_scroll.clamp(0.0, max_s);
        } else {
            self.last_overlay_popup_rect = None;
            self.last_overlay_popup_max_scroll = 0.0;
            self.overlay_popup_scroll = 0.0;
        }
        let focused_fid = if is_edit_tab && !self.sidebar.edits_deferred() {
            self.edit_host.focused_field_id()
        } else {
            None
        };
        if is_edit_tab {
            if self.sidebar.edits_deferred() {
                crate::main_window::sidebar_layout::draw_static_edit_previews(
                    &mut self.texts,
                    &self.edits_buf,
                    shell.sidebar_w,
                    w_dp,
                    vp_top,
                    vp_bot,
                    scale,
                    palette,
                );
            } else {
                if let Some(fid) = chrome::apply_overlay_edit_occlusion(
                    &mut self.texts,
                    &mut self.edits_buf,
                    &overlay_layout.overlay_rects_px,
                    focused_fid,
                    shell.sidebar_w,
                    w_dp,
                    vp_top,
                    vp_bot,
                    scale,
                    palette,
                ) {
                    self.edit_host.remember_occluded_focus(fid);
                }
                let outline_fid = focused_fid.or_else(|| {
                    self.edit_host
                        .occluded_focus_id()
                        .filter(|&fid| self.edits_buf.iter().any(|s| s.id == fid && s.visible))
                });
                body_clip::draw_focused_edit_outline(
                    &mut pmut,
                    &self.edits_buf,
                    outline_fid,
                    scale,
                    palette,
                );
            }
        }
        body_clip::finalize_body_clip(
            &mut pmut,
            &mut self.texts,
            &mut self.hits,
            is_settings,
            self.settings.active_subtab,
            shell.sidebar_w,
            ox,
            w_dp,
            h_dp,
            body_y,
            cw_dp,
            vp_bot,
            scale,
            palette,
        );
        chrome::draw_right_caption(
            &mut pmut,
            &mut self.texts,
            &mut self.hits,
            &shell,
            scale,
            palette,
            self.active_tab,
            self.settings.active_subtab,
            self.min_state,
            self.max_state,
            self.close_state,
            self.win.is_maximized(),
        );
        let focus_slot = (self.focus_zone == FocusZone::Sidebar).then_some(self.sidebar.focus_slot);
        if let Some(hit_i) = crate::main_window::input::active_content_focus_hit_idx(
            self.focus_zone,
            self.edit_host.focused_field_id(),
            &self.hits,
        ) {
            let hr = &self.hits[hit_i];
            let is_hc = crate::render::palette_presets::active_frame_palette()
                == crate::state_dashboard::PaletteId::Hc;
            self::helpers::draw_content_focus_ring(
                &mut pmut,
                [hr.x, hr.y, hr.w, hr.h],
                body_y,
                vp_bot,
                scale,
                is_dark,
                is_hc,
            );
        }
        sidebar::draw_sidebar(
            &mut pmut,
            &mut self.texts,
            &mut self.hits,
            &shell,
            state,
            &self.sidebar,
            self.active_tab,
            is_dark,
            focus_slot,
            scale,
            palette,
        );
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
        let mut hover_tip_lines: Option<&[String]> = None;
        if let Some((hx, hy)) = self.hover_pos {
            if !overlay_layout.hit_contains_popup(hx, hy) {
                if let Some(lines) = self
                    .hits
                    .iter()
                    .rev()
                    .find(|r| r.contains(hx, hy))
                    .and_then(|r| r.tooltip.as_deref())
                {
                    hover_tip_lines = Some(lines);
                    let dy = self.overlay_anim.sync_hover_tip(Some(lines), instant);
                    let (ax, ay) = if self.active_tab == MainTab::Tokens {
                        if let (Some(hm_idx), Some((gx, gy))) = (
                            self.tokens.hover_heatmap_idx,
                            self.tokens.heatmap_grid_origin.get(),
                        ) {
                            crate::main_window::bento_heatmap::heatmap_tooltip_anchor_for_cell(
                                gx,
                                gy - 14.0,
                                hm_idx,
                                lines,
                            )
                        } else {
                            (hx, hy)
                        }
                    } else {
                        (hx, hy)
                    };
                    if let Some(tip_px) = overlay_layout
                        .push_hover_tooltip_offset(lines, ax, ay, w_dp, h_dp, scale, dy)
                    {
                        if is_edit_tab && !self.sidebar.edits_deferred() {
                            if let Some(fid) = chrome::apply_overlay_edit_occlusion(
                                &mut self.texts,
                                &mut self.edits_buf,
                                &[tip_px],
                                focused_fid,
                                shell.sidebar_w,
                                w_dp,
                                vp_top,
                                vp_bot,
                                scale,
                                palette,
                            ) {
                                self.edit_host.remember_occluded_focus(fid);
                            }
                        }
                    }
                }
            }
        }
        if hover_tip_lines.is_none() {
            let _ = self.overlay_anim.sync_hover_tip(None, instant);
        }
        let _ = (pmut,);
        dib.swizzle_rgba_to_bgra_in_place();
        let refocused_fid = if allow_refocus && is_edit_tab && self.visible {
            self.settings.pending_focus_field.take()
        } else {
            None
        };
        if let Some(dib) = self.backing.dib_mut() {
            chrome::draw_main_texts(dib, &self.texts, renderer.dwrite.as_ref(), scale);
            overlay::render_overlays_pass2(
                dib,
                &overlay_layout,
                &mut self.overlay_texts,
                &mut self.hits,
                renderer.icons,
                renderer.dwrite.as_ref(),
                self.hover_pos,
                h_dp,
                scale,
                palette,
            )?;
        }
        // Move/hide/destroy child EDIT HWNDs BEFORE present_opaque so WS_CLIPCHILDREN clips R_new.
        let focus_target = if is_edit_tab && self.visible {
            if self.sidebar.edits_deferred() {
                self.edit_host.hide_all();
                None
            } else {
                self.edit_host
                    .set_clip_left_px(Some((shell.sidebar_w * scale).ceil() as i32));
                self.edit_host
                    .set_overlay_rects_px(&overlay_layout.overlay_rects_px);
                self.sync_settings_edits_and_shake(vp_top, scale)
                    .or_else(|| self.sidebar.take_pre_transition_focus())
                    .or_else(|| self.edit_host.take_restored_overlay_focus(&self.edits_buf))
                    .or(refocused_fid)
            }
        } else {
            self.edit_host.set_clip_left_px(None);
            self.edit_host.set_overlay_rects_px(&[]);
            None
        };
        let res = self.backing.present_opaque(&self.win);
        if theme_switched && self.visible {
            self.win.redraw_all_children();
        }
        if let Some(fid) = focus_target {
            let _ = self.edit_host.focus_field(fid);
        }
        let pad_px = (overlay::OVERLAY_SHADOW_PAD_DP * scale).ceil() as i32;
        self.last_overlay_rects_len = 0;
        for &[rx, ry, rw, rh] in &overlay_layout.overlay_rects_px {
            let idx = self.last_overlay_rects_len as usize;
            if idx < self.last_overlay_rects_px.len() {
                self.last_overlay_rects_px[idx] = [
                    rx.saturating_sub(pad_px),
                    ry.saturating_sub(pad_px),
                    rx.saturating_add(rw).saturating_add(pad_px),
                    ry.saturating_add(rh).saturating_add(pad_px),
                ];
                self.last_overlay_rects_len += 1;
            }
        }
        self.sync_anim_timer(scale);
        self.sync_agent_clock_timer(state);
        self.sync_agent_phase_timer(state);
        res
    }
}

#[path = "render_sync_helpers.rs"]
mod helpers;
#[cfg(any(test, feature = "ui-snapshot"))]
pub(crate) use self::helpers::draw_content_focus_ring;
pub(in crate::main_window) use self::helpers::{
    draw_seg_thumb, is_titlebar_dblclk_zone, is_titlebar_drag_zone,
};
pub(crate) use self::helpers::{fill_main_l0_canvas, l0_bottom_color};
pub(crate) use crate::main_window::widgets::{draw_inset_group_card, draw_inset_group_card_accent};
