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
use crate::surfaces::{clamp_to_work_area, hex_rgb, SharedRenderer};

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
            self.anim.snap_all();
            self.kill_anim_timer();
            self.win.set_surface_rgb(hex_rgb(palette.surface));
            self.win
                .set_edit_colors(hex_rgb(palette.field), hex_rgb(palette.text));
            self.win
                .update_chrome(is_dark, hex_rgb(palette.border), false);
            self.last_chrome_dark = Some(is_dark);
        }
        let nav_idx = MainTab::ALL
            .iter()
            .position(|t| *t == self.active_tab)
            .unwrap_or(0);
        if self.anim.nav_thumb_pos(nav_idx).is_nan() {
            self.anim.set_nav_target(nav_idx, true);
        }

        let body_y = self.body_y_dp();
        let settings_vp_top = self.settings_viewport_top_dp();
        let (dib, pm) = self.backing.ensure(w_px, h_px)?;
        fill_main_l0_canvas(pm, w_px, h_px, scale, is_dark, palette);

        self.hits.clear();
        self.texts.clear();
        self.edits_buf.clear();
        let now = Instant::now();
        let _anim_guard = crate::main_window::anim::AnimFrameGuard::enter(self.anim);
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
        self.sync_anim_timer(scale);
        res
    }

    pub(super) fn kill_anim_timer(&mut self) {
        self.win.kill_timer(crate::main_window::MAIN_ANIM_TIMER_ID);
        self.anim.set_timer_state(false, 0);
        self.last_anim_tick = None;
    }

    pub(super) fn sync_anim_timer(&mut self, scale: f32) {
        let needs = self.visible
            && !self.should_snap_instant()
            && (self.anim.is_active()
                || self.settings.is_shake_active()
                || self.settings.has_active_hookup_anim());
        if !needs {
            if self.anim.timer_armed() {
                self.win.kill_timer(crate::main_window::MAIN_ANIM_TIMER_ID);
                self.anim.set_timer_state(false, 0);
            }
            self.last_anim_tick = None;
            return;
        }
        let period = crate::main_window::anim::anim_timer_period_ms(scale);
        if !self.anim.timer_armed() || self.anim.timer_period_ms() != period {
            self.win
                .set_timer(crate::main_window::MAIN_ANIM_TIMER_ID, period);
            self.anim.set_timer_state(true, period);
            self.last_anim_tick = Some(Instant::now());
        }
    }

    /// Unified animation tick for `MAIN_ANIM_TIMER_ID (0x3044)` (wired by R7-2 in `app.rs`).
    #[allow(dead_code)] // Wired by R7-2
    pub fn on_anim_timer(&mut self, state: &ViewState, renderer: &SharedRenderer) {
        if !self.visible || self.should_snap_instant() {
            self.anim.snap_all();
            self.kill_anim_timer();
            return;
        }
        let now = Instant::now();
        let dt_s = self
            .last_anim_tick
            .map_or(0.016, |prev| {
                now.saturating_duration_since(prev).as_secs_f32()
            })
            .clamp(0.001, 0.05);
        self.last_anim_tick = Some(now);
        if !self.anim.step(dt_s)
            && !self.settings.is_shake_active()
            && !self.settings.has_active_hookup_anim()
        {
            self.anim.snap_all();
            self.kill_anim_timer();
        }
        let _ = self.render(state, renderer);
    }

    /// Update `reduce_motion` preference dynamically (wired by R7-2 on `MotionSettingChanged`).
    #[allow(dead_code)] // Wired by R7-2
    pub fn set_reduce_motion(&mut self, reduce: bool) {
        self.anim.set_reduce_motion(reduce);
        self.settings.prefers_reduced_motion = reduce;
        if reduce {
            self.settings.hookup_dropdown_anim = None;
            self.settings.hookup_success_pulse_at = None;
            self.kill_anim_timer();
        }
    }

    /// Handle titlebar `WM_LBUTTONDBLCLK` maximize/restore toggle (wired by R7-2).
    #[allow(dead_code)] // Wired by R7-2
    pub fn on_titlebar_dblclk(
        &mut self,
        x_px: i32,
        y_px: i32,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) -> bool {
        if !is_titlebar_dblclk_zone(self, x_px, y_px) {
            return false;
        }
        if self.win.is_maximized() {
            self.win.restore();
        } else {
            self.win.maximize();
        }
        if self.visible {
            let _ = self.render(state, renderer);
        }
        true
    }
}

pub(crate) fn l0_bottom_color(is_dark: bool) -> tiny_skia::Color {
    if is_dark {
        tiny_skia::Color::from_rgba8(0x16, 0x16, 0x18, 255)
    } else {
        tiny_skia::Color::from_rgba8(0xEC, 0xEE, 0xF2, 255)
    }
}

/// D-37 L0 canvas: lock `y < 32dp` strictly to `pal.surface`, fade `y >= 32dp` to L0 bottom.
pub(crate) fn fill_main_l0_canvas(
    pm: &mut tiny_skia::Pixmap,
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
        let bot_rgb = if is_dark {
            (0x16, 0x16, 0x18)
        } else {
            (0xEC, 0xEE, 0xF2)
        };
        crate::surfaces::fill_v_grad_rows(&mut pm.as_mut(), w_px, lock_px, h_px, top_rgb, bot_rgb);
    }
}

pub(super) fn is_titlebar_dblclk_zone(mw: &MainWindowSurface, x_px: i32, y_px: i32) -> bool {
    let scale = mw.win.dpi_scale().max(0.5) as f32;
    let m = chrome_button_size(mw.width_dp);
    let x = x_px as f32 / scale;
    let y = y_px as f32 / scale;
    let theme_left =
        (mw.width_dp as f32 - 3.0 * m.width_dp as f32 - m.theme_width_dp as f32 - 4.0).max(80.0);
    y >= 0.0 && y <= m.height_dp as f32 && x >= 0.0 && x < theme_left
}

pub(super) fn is_titlebar_drag_zone(mw: &MainWindowSurface, x_px: i32, y_px: i32) -> bool {
    !mw.win.is_maximized() && is_titlebar_dblclk_zone(mw, x_px, y_px)
}

/// Draw a D-37 macOS Sequoia Inset Grouped card (`12dp`, `card_top -> card_bottom`, `0` dark shadow).
#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_inset_group_card(
    pm: &mut tiny_skia::PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    scale: f32,
    palette: &tpm_core::presentation::SemanticPalette,
) {
    draw_inset_group_card_inner(pm, x, y, w, h, scale, palette, false);
}

/// Focused variant of `draw_inset_group_card` with an accent border.
#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_inset_group_card_accent(
    pm: &mut tiny_skia::PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    scale: f32,
    palette: &tpm_core::presentation::SemanticPalette,
) {
    draw_inset_group_card_inner(pm, x, y, w, h, scale, palette, true);
}

#[allow(clippy::too_many_arguments)]
fn draw_inset_group_card_inner(
    pm: &mut tiny_skia::PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    scale: f32,
    palette: &tpm_core::presentation::SemanticPalette,
    focused: bool,
) {
    use crate::render::canvas::hex_color;
    use tiny_skia::Color;
    let is_dark = palette.name == "dark";
    let border = if focused {
        [
            hex_color(palette.accent, 255),
            hex_color(palette.accent, 210),
        ]
    } else if is_dark {
        [
            Color::from_rgba8(255, 255, 255, 28),
            Color::from_rgba8(255, 255, 255, 10),
        ]
    } else {
        [
            Color::from_rgba8(15, 23, 42, 16),
            Color::from_rgba8(15, 23, 42, 33),
        ]
    };
    let r = 12.0 * scale;
    crate::render::gradients::draw_soft_card(
        pm,
        [x * scale, y * scale, w * scale, h * scale, r],
        [
            hex_color(palette.card_top, 255),
            hex_color(palette.card_bottom, 255),
        ],
        border,
        is_dark,
    );
    let rim = if is_dark {
        Color::from_rgba8(255, 255, 255, 24)
    } else {
        Color::from_rgba8(255, 255, 255, 190)
    };
    crate::render::gradients::stroke_top_rim(pm, x * scale, y * scale + 1.0, w * scale, r, rim);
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
    use crate::render::canvas::{hex_color, rgb_color};
    use tpm_core::presentation::{mix_rgb, parse_hex_rgb};
    let is_dark = palette.name == "dark";
    let inset = crate::main_window::anim::press_inset_px(press_t, scale);
    let (tx, ty) = (x * scale + inset, y * scale + inset);
    let (tw, th) = (
        (w * scale - inset * 2.0).max(2.0),
        (h * scale - inset * 2.0).max(2.0),
    );
    let tr = (r * scale - inset).max(3.0);
    let thumb_top = hex_color(palette.seg_thumb, 255);
    let thumb_bot_rgb = mix_rgb(
        parse_hex_rgb(palette.seg_thumb).unwrap_or((255, 255, 255)),
        if is_dark { (0, 0, 0) } else { (15, 23, 42) },
        if is_dark { 0.08 } else { 0.03 },
    );
    let thumb_bd = if is_dark {
        [
            tiny_skia::Color::from_rgba8(255, 255, 255, 32),
            tiny_skia::Color::from_rgba8(255, 255, 255, 12),
        ]
    } else {
        [
            hex_color(palette.seg_thumb_border, 255),
            tiny_skia::Color::from_rgba8(15, 23, 42, 34),
        ]
    };
    crate::render::gradients::draw_soft_card(
        pm,
        [tx, ty, tw, th, tr],
        [thumb_top, rgb_color(thumb_bot_rgb, 255)],
        thumb_bd,
        is_dark,
    );
    let rim = if is_dark {
        tiny_skia::Color::from_rgba8(255, 255, 255, 28)
    } else {
        tiny_skia::Color::from_rgba8(255, 255, 255, 210)
    };
    crate::render::gradients::stroke_top_rim(pm, tx, ty + 1.0, tw, tr, rim);
}
