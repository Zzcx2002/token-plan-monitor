#![forbid(unsafe_code)]

//! Render & child-`EDIT` synchronization for `MainWindowSurface` (split from `mod.rs`).
//! Runs `sync_settings_edits_and_shake` (`DeferWindowPos`/hide/destroy) BEFORE `present_opaque`
//! so `WS_CLIPCHILDREN` clips strictly against the NEW child rects (zero unpainted holes).

use std::time::Instant;

use tpm_core::presentation::resolve_palette;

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
use crate::render::surface_tokens::{l0_bottom, rgb_tuple, rgba_color, SoftMainTokens};
use crate::state::ViewState;
use crate::state_m3::MainTab;
use crate::surfaces::{clamp_to_work_area, dib_pixmap_mut, hex_rgb, SharedRenderer};

impl MainWindowSurface {
    /// Hide Main Window, stop all timers (`0x3041..0x3045`), and release backing buffers.
    pub fn hide(&mut self) {
        self.visible = false;
        if self.scroll_dragging {
            self.scroll_dragging = false;
            crate::win32_sys::tray_sys::release_mouse_capture();
        }
        for id in [
            crate::main_window::MAIN_COPY_TIMER_ID,
            crate::main_window::MAIN_SHAKE_TIMER_ID,
            crate::main_window::MAIN_TOAST_TIMER_ID,
        ] {
            self.win.kill_timer(id);
        }
        self.kill_agent_clock_timer();
        self.kill_anim_timer();
        self.anim.snap_all();
        self.sidebar.on_hide();
        self.tooltip_warmup_until = None;
        self.focus_zone = FocusZone::None;
        self.pending_scroll_to_bottom = false;
        self.pending_hotkey_toggle_theme = false;
        self.last_anim_tick = None;
        self.settings.on_window_hide();
        self.settings.reset_hookup_dd_scroll();
        self.edit_host.destroy_all();
        self.win.hide();
        self.backing.release();
        self.hits.clear();
        self.texts.clear();
        self.overlay_texts.clear();
        self.overlay_popup_scroll = 0.0;
        self.last_overlay_popup_rect = None;
        self.last_overlay_popup_max_scroll = 0.0;
        self.edits_buf.clear();
    }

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
        let instant = self.should_snap_instant();
        let theme_switched = self.last_chrome_dark != Some(is_dark);
        if theme_switched {
            self.anim.snap_all();
            self.kill_anim_timer();
            self.sidebar.trigger_theme_icon_pop(instant);
            self.win.set_surface_rgb(hex_rgb(palette.surface));
            self.win
                .set_edit_colors(hex_rgb(palette.field), hex_rgb(palette.text));
            self.win
                .update_chrome(is_dark, hex_rgb(palette.border), false);
            self.last_chrome_dark = Some(is_dark);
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
        let shell = sidebar::ShellLayout::compute(
            w_dp,
            h_dp,
            self.sidebar.width_dp(),
            self.sidebar.target_width_dp(),
            self.active_tab,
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
        let max_scroll = (self.content_h - vh).max(0.0);
        if allow_refocus && self.pending_scroll_to_bottom && self.visible {
            self.pending_scroll_to_bottom = false;
            if (max_scroll - self.scroll_y).abs() > 0.5 {
                self.scroll_y = max_scroll;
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
        );
        let mut overlay_layout =
            overlay::layout_overlays(&overlay_queue, &shell, scale, self.overlay_popup_scroll);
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
        if let Some((hx, hy)) = self.hover_pos {
            if !overlay_layout.hit_contains_popup(hx, hy) {
                if let Some(lines) = self
                    .hits
                    .iter()
                    .rev()
                    .find(|r| r.contains(hx, hy))
                    .and_then(|r| r.tooltip.as_deref())
                {
                    if let Some(tip_px) =
                        overlay_layout.push_hover_tooltip(lines, hx, hy, w_dp, h_dp, scale)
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
        self.sync_anim_timer(scale);
        self.sync_agent_clock_timer(state);
        res
    }
}

impl Drop for MainWindowSurface {
    fn drop(&mut self) {
        self.win.kill_timer(crate::main_window::MAIN_COPY_TIMER_ID);
        self.win.kill_timer(crate::main_window::MAIN_SHAKE_TIMER_ID);
        self.win.kill_timer(crate::main_window::MAIN_TOAST_TIMER_ID);
        self.kill_agent_clock_timer();
        self.kill_anim_timer();
    }
}

pub(crate) use crate::main_window::widgets::{draw_inset_group_card, draw_inset_group_card_accent};

pub(crate) fn l0_bottom_color(is_dark: bool) -> tiny_skia::Color {
    rgba_color(l0_bottom(is_dark))
}

/// D-37 L0 canvas: lock `y < 32dp` strictly to `pal.surface`, fade `y >= 32dp` to L0 bottom.
pub(crate) fn fill_main_l0_canvas(
    pm: &mut tiny_skia::PixmapMut<'_>,
    w_px: u32,
    h_px: u32,
    scale: f32,
    is_dark: bool,
    pal: &tpm_core::presentation::SemanticPalette,
) {
    let top_rgb = hex_rgb(pal.surface);
    let lock_px = (32.0 * scale).ceil().clamp(1.0, h_px as f32) as u32;
    crate::surfaces::fill_active_rect(pm, w_px, lock_px, top_rgb);
    if h_px > lock_px {
        let bot_rgb = rgb_tuple(l0_bottom(is_dark));
        crate::surfaces::fill_v_grad_rows(pm, w_px, lock_px, h_px, top_rgb, bot_rgb);
    }
}

pub(super) fn is_titlebar_dblclk_zone(mw: &MainWindowSurface, x_px: i32, y_px: i32) -> bool {
    let scale = mw.win.dpi_scale().max(0.5) as f32;
    mw.shell_layout()
        .is_caption_dblclk_zone(x_px as f32 / scale, y_px as f32 / scale)
}

pub(super) fn is_titlebar_drag_zone(mw: &MainWindowSurface, x_px: i32, y_px: i32) -> bool {
    let scale = mw.win.dpi_scale().max(0.5) as f32;
    mw.shell_layout().is_caption_drag_zone(
        x_px as f32 / scale,
        y_px as f32 / scale,
        mw.win.is_maximized(),
    )
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_seg_thumb(
    pm: &mut tiny_skia::PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    r: f32,
    press_t: f32,
    scale: f32,
    palette: &tpm_core::presentation::SemanticPalette,
) {
    let is_dark = palette.name == "dark";
    let soft = SoftMainTokens::resolve(is_dark);
    let inset = crate::main_window::anim::press_inset_px(press_t, scale);
    let (tx, ty) = (x * scale + inset, y * scale + inset);
    let (tw, th) = (
        (w * scale - inset * 2.0).max(2.0),
        (h * scale - inset * 2.0).max(2.0),
    );
    let tr = (r * scale - inset).max(3.0);
    if !is_dark && soft.seg_thumb_shadow[3] > 0 {
        crate::render::canvas::fill_rounded_rect(
            pm,
            tx,
            ty + 1.0 * scale,
            tw,
            th,
            tr,
            rgba_color(soft.seg_thumb_shadow),
        );
    }
    let thumb_bg = rgba_color(soft.seg_thumb_bg);
    let thumb_bd = rgba_color(soft.seg_thumb_border);
    crate::render::gradients::draw_soft_card(
        pm,
        [tx, ty, tw, th, tr],
        [thumb_bg, thumb_bg],
        [thumb_bd, thumb_bd],
        true,
    );
    if is_dark {
        crate::render::canvas_chrome::stroke_soft_top_rim(
            pm,
            tx,
            ty + 1.0,
            tw,
            tr,
            rgba_color(soft.card_top_rim),
        );
    }
}
