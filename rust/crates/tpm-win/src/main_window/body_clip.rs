#![forbid(unsafe_code)]

//! Strict `[body_y, viewport_bottom]` clipping helper for all 4 main-window tabs
//! (masks `tiny-skia` overflow pixels, clips `DWrite` text items, and clamps hit regions
//! so scrolled content can never bleed into or steal clicks from the titlebar/tab strip).

use std::cell::Cell;
use std::time::{Duration, Instant};

use tiny_skia::{PixmapMut, Rect};
use tpm_core::presentation::SemanticPalette;

use crate::main_window::actions::update_hover_state;
use crate::main_window::controls::{HitAction, HitRegion, TextBufItem};
use crate::main_window::sidebar::hit_rail_tooltip_item;
use crate::main_window::sidebar_anim::TOOLTIP_WARMUP_MS;
use crate::main_window::MainWindowSurface;
use crate::render::canvas::{hex_color, ControlState};
use crate::state::ViewState;
use crate::surfaces::SharedRenderer;

thread_local! {
    static FRAME_EDIT_X_BOUNDS: Cell<(f32, f32, bool)> =
        const { Cell::new((0.0, f32::INFINITY, false)) };
}

pub(crate) struct EditClipXGuard((f32, f32, bool));

impl EditClipXGuard {
    pub(crate) fn enter(sidebar_w_dp: f32, win_w_dp: f32, edits_deferred: bool) -> Self {
        Self(FRAME_EDIT_X_BOUNDS.with(|c| c.replace((sidebar_w_dp, win_w_dp, edits_deferred))))
    }
}

impl Drop for EditClipXGuard {
    fn drop(&mut self) {
        FRAME_EDIT_X_BOUNDS.with(|c| c.set(self.0));
    }
}

#[inline]
pub(crate) fn current_edit_x_bounds() -> (f32, f32, bool) {
    FRAME_EDIT_X_BOUNDS.with(Cell::get)
}

#[inline]
pub(crate) fn should_focus_parent_on_mouse_down(hit: Option<&HitAction>) -> bool {
    !matches!(hit, Some(HitAction::ToggleSidebar))
}

pub(super) fn handle_mouse_move(
    mw: &mut MainWindowSurface,
    x_px: i32,
    y_px: i32,
    state: &ViewState,
    renderer: &SharedRenderer,
) {
    let scale = mw.win.dpi_scale().max(0.5) as f32;
    let x = x_px as f32 / scale;
    let y = y_px as f32 / scale;
    let prev_pos = mw.hover_pos.replace((x, y));

    if mw.scroll_dragging {
        let vh = mw.viewport_h().max(1.0);
        let max_s = (mw.content_h - vh).max(0.0);
        if max_s > 0.0 {
            let thumb_h = (vh * (vh / mw.content_h).clamp(0.08, 1.0)).max(24.0);
            let travel = (vh - thumb_h).max(1.0);
            let dy = y - mw.scroll_drag_anchor_y;
            mw.scroll_y = (mw.scroll_drag_start_y + dy * (max_s / travel)).clamp(0.0, max_s);
            let _ = mw.render(state, renderer);
        }
        return;
    }

    let shell = mw.shell_layout();
    let w = shell.win_w;
    let (mut next_close, mut next_max, mut next_min) = (
        ControlState::Normal,
        ControlState::Normal,
        ControlState::Normal,
    );
    match shell.hit_chrome_button(x, y, scale) {
        Some(HitAction::ChromeClose) => next_close = ControlState::Hover,
        Some(HitAction::ChromeMaximize) => next_max = ControlState::Hover,
        Some(HitAction::ChromeMinimize) => next_min = ControlState::Hover,
        _ => {}
    }
    let changed =
        next_close != mw.close_state || next_max != mw.max_state || next_min != mw.min_state;
    mw.close_state = next_close;
    mw.max_state = next_max;
    mw.min_state = next_min;
    let hit_key = mw
        .hits
        .iter()
        .rev()
        .find(|r| r.contains(x, y))
        .filter(|r| crate::main_window::anim::supports_hover_press(&r.action))
        .map_or(0, |r| crate::main_window::anim::hit_action_key(&r.action));
    let instant = mw.should_snap_instant();
    let has_sb = mw.content_h > mw.viewport_h() + 1.0;
    let anim_dirty = mw.anim.set_hover(hit_key, instant)
        | mw.anim
            .set_scrollbar_hover(has_sb && x >= w - 18.0, instant);
    let now = Instant::now();
    let prev_tip = (mw.sidebar.tooltip_phase(), mw.sidebar.tooltip_item_idx());
    if let Some(idx) = hit_rail_tooltip_item(&shell, x, y) {
        let warm = mw.tooltip_warmup_until.is_some_and(|t| now <= t);
        mw.sidebar.on_rail_hover_enter(idx, warm, instant);
    } else if mw.sidebar.on_rail_hover_leave(instant) {
        mw.tooltip_warmup_until = Some(now + Duration::from_millis(TOOLTIP_WARMUP_MS));
    }
    let tip_dirty = prev_tip != (mw.sidebar.tooltip_phase(), mw.sidebar.tooltip_item_idx());
    let dirty = update_hover_state(mw, x, y, prev_pos) || changed || anim_dirty || tip_dirty;
    if dirty && mw.visible {
        let _ = mw.render(state, renderer);
    }
}

pub(super) fn handle_mouse_leave(
    mw: &mut MainWindowSurface,
    state: &ViewState,
    renderer: &SharedRenderer,
) {
    let h0 = mw.hover_pos.take().is_some();
    let h1 = mw.tokens.hover_x_dp.take().is_some();
    let h2 = mw.history.hover_x_dp.take().is_some();
    let had_hover = h0
        || h1
        || h2
        || mw.min_state != ControlState::Normal
        || mw.max_state != ControlState::Normal
        || mw.close_state != ControlState::Normal;
    let instant = mw.should_snap_instant();
    if mw.sidebar.on_rail_hover_leave(instant) {
        mw.tooltip_warmup_until = Some(Instant::now() + Duration::from_millis(TOOLTIP_WARMUP_MS));
    }
    let anim_dirty = mw.anim.clear_hover(instant)
        | mw.anim.set_scrollbar_hover(false, instant)
        | mw.anim.on_release(instant);
    mw.min_state = ControlState::Normal;
    mw.max_state = ControlState::Normal;
    mw.close_state = ControlState::Normal;
    if (had_hover || anim_dirty || mw.sidebar.has_active_anim()) && mw.visible {
        let _ = mw.render(state, renderer);
    }
}

impl MainWindowSurface {
    pub fn on_mouse_down(
        &mut self,
        x_px: i32,
        y_px: i32,
        state: &ViewState,
        renderer: &SharedRenderer,
    ) {
        let scale = self.win.dpi_scale().max(0.5) as f32;
        let x = x_px as f32 / scale;
        let y = y_px as f32 / scale;
        let shell = self.shell_layout();
        let chrome_hit = shell.hit_chrome_button(x, y, scale);
        let body_hit = if chrome_hit.is_none() {
            self.hits
                .iter()
                .rev()
                .find(|r| r.contains(x, y))
                .map(|r| r.action.clone())
        } else {
            None
        };
        let resolved_hit = chrome_hit.as_ref().or(body_hit.as_ref());
        // L1-P0-2: Return focus from child EDIT to parent HWND except on ToggleSidebar (H-1).
        if !crate::win32_sys::window::no_activate_test_mode()
            && should_focus_parent_on_mouse_down(resolved_hit)
        {
            self.win.focus();
        }
        let mut changed = false;
        match chrome_hit {
            Some(HitAction::ChromeClose) => {
                self.close_state = ControlState::Pressed;
                changed = true;
            }
            Some(HitAction::ChromeMaximize) => {
                self.max_state = ControlState::Pressed;
                changed = true;
            }
            Some(HitAction::ChromeMinimize) => {
                self.min_state = ControlState::Pressed;
                changed = true;
            }
            _ => {
                if let Some(act) = body_hit {
                    if act == HitAction::ScrollbarTrack {
                        let vh = self.viewport_h().max(1.0);
                        let max_s = (self.content_h - vh).max(0.0);
                        if max_s > 0.0 {
                            let body_y = self.body_y_dp();
                            let thumb_h = (vh * (vh / self.content_h).clamp(0.08, 1.0)).max(24.0);
                            let travel = (vh - thumb_h).max(1.0);
                            let thumb_y = body_y + (self.scroll_y / max_s) * travel;
                            if y < thumb_y || y > thumb_y + thumb_h {
                                self.scroll_y = (((y - body_y - thumb_h * 0.5) / travel) * max_s)
                                    .clamp(0.0, max_s);
                            }
                            self.scroll_dragging = true;
                            self.scroll_drag_anchor_y = y;
                            self.scroll_drag_start_y = self.scroll_y;
                            crate::win32_sys::tray_sys::capture_mouse(self.win.hwnd());
                            changed = true;
                        }
                    } else if crate::main_window::anim::supports_hover_press(&act) {
                        self.anim
                            .on_press(crate::main_window::anim::hit_action_key(&act));
                        changed = true;
                    }
                }
            }
        }
        if changed && self.visible {
            let _ = self.render(state, renderer);
        }
    }
}

pub(super) fn clear_pressed_chrome(mw: &mut MainWindowSurface) {
    for st in [&mut mw.min_state, &mut mw.max_state, &mut mw.close_state] {
        if *st == ControlState::Pressed {
            *st = ControlState::Normal;
        }
    }
}

pub(super) fn handle_on_size(
    mw: &mut MainWindowSurface,
    w_px: i32,
    h_px: i32,
    state: &ViewState,
    renderer: &SharedRenderer,
) {
    if w_px <= 0 || h_px <= 0 {
        return;
    }
    let scale = mw.win.dpi_scale().max(0.5);
    mw.width_dp = (w_px as f64 / scale).max(240.0);
    mw.height_dp = (h_px as f64 / scale).max(200.0);
    let edit_focus = mw.edit_host.focused_field_id().is_some();
    let instant = mw.should_snap_instant();
    if mw
        .sidebar
        .sync_window_width(mw.width_dp as f32, edit_focus, instant)
    {
        if mw.sidebar.effective_collapsed() && mw.sidebar.focus_slot >= 8 {
            mw.sidebar.focus_slot = 7;
        }
        if mw.sidebar.edits_deferred()
            && matches!(
                mw.active_tab,
                crate::state_m3::MainTab::Settings | crate::state_m3::MainTab::Hookup
            )
        {
            mw.sidebar.defer_edits(mw.edit_host.focused_field_id());
            mw.edit_host.hide_all();
        }
    }
    if mw.visible {
        let _ = mw.render(state, renderer);
    }
}

pub use crate::main_window::action_types::compute_tab_width_dp;
pub(super) use crate::main_window::action_types::{
    dismiss_outside_dropdowns, try_scroll_history_table,
};

/// Shared visibility predicate with horizontal sidebar/right-edge guard.
#[inline]
#[allow(clippy::too_many_arguments)]
pub(crate) fn is_edit_field_visible(
    fx_dp: f32,
    fw_dp: f32,
    fy_dp: f32,
    fh_dp: f32,
    sidebar_w_dp: f32,
    w_dp: f32,
    viewport_top_dp: f32,
    viewport_bot_dp: f32,
) -> bool {
    fx_dp >= sidebar_w_dp
        && fx_dp + fw_dp <= w_dp - 12.0
        && fy_dp >= viewport_top_dp
        && fy_dp + fh_dp <= viewport_bot_dp
}

/// Visual visibility during `edits_deferred` transitions vs settled native HWND check (`H-2`).
#[inline]
#[allow(clippy::too_many_arguments)]
pub(crate) fn is_edit_visual_visible(
    fx_dp: f32,
    fw_dp: f32,
    fy_dp: f32,
    fh_dp: f32,
    sidebar_w_dp: f32,
    w_dp: f32,
    viewport_top_dp: f32,
    viewport_bot_dp: f32,
    edits_deferred: bool,
) -> bool {
    if !edits_deferred {
        return is_edit_field_visible(
            fx_dp,
            fw_dp,
            fy_dp,
            fh_dp,
            sidebar_w_dp,
            w_dp,
            viewport_top_dp,
            viewport_bot_dp,
        );
    }
    fx_dp + fw_dp > sidebar_w_dp
        && fx_dp < w_dp
        && fy_dp >= viewport_top_dp
        && fy_dp + fh_dp <= viewport_bot_dp
}

pub(super) use crate::main_window::sidebar_layout::draw_focused_edit_outline;

/// Single shared height of the sticky Settings subtab bar (`46.0dp` with `6dp` top breathing gap).
pub(crate) const SETTINGS_SUBTAB_BAR_H_DP: f32 = 46.0;

/// Clip body pixels/text/hits and, on Settings, draw sticky subtabs above the clip.
#[allow(clippy::too_many_arguments)]
pub(super) fn finalize_body_clip(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    is_settings: bool,
    active_subtab: usize,
    sidebar_w: f32,
    content_x: f32,
    w_dp: f32,
    h_dp: f32,
    body_y: f32,
    content_w: f32,
    viewport_bottom: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    let clip_top = if is_settings {
        body_y + SETTINGS_SUBTAB_BAR_H_DP
    } else {
        body_y
    };
    clip_body_buffers(
        pm,
        texts,
        hits,
        sidebar_w,
        w_dp,
        h_dp,
        clip_top,
        viewport_bottom,
        scale,
        palette,
    );
    if is_settings {
        draw_settings_subtab_bar(
            pm,
            texts,
            hits,
            active_subtab,
            content_x,
            body_y,
            content_w,
            scale,
            palette,
        );
    }
}

/// Sticky secondary tab bar for Settings drawn AFTER `clip_body_buffers`.
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_settings_subtab_bar(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    active_subtab: usize,
    origin_x: f32,
    start_y: f32,
    content_w: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    let items: Vec<(&str, HitAction)> = crate::main_window::settings::SETTINGS_SUBTABS
        .iter()
        .enumerate()
        .map(|(i, s)| (*s, HitAction::SelectSettingsSubtab(i)))
        .collect();
    crate::main_window::controls::draw_segmented_bar(
        pm,
        texts,
        hits,
        origin_x,
        start_y + 6.0,
        content_w,
        30.0,
        8.0,
        scale,
        &items,
        active_subtab.min(3),
        None,
        None,
        palette,
    );
}

#[allow(clippy::too_many_arguments)]
pub(super) fn clip_body_buffers(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    sidebar_w: f32,
    w_dp: f32,
    h_dp: f32,
    body_y: f32,
    viewport_bottom: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    let mut paint = tiny_skia::Paint::default();
    paint.set_color(hex_color(palette.surface, 255));
    paint.anti_alias = false;
    let tf = tiny_skia::Transform::identity();
    let pane_w = (w_dp - sidebar_w).max(0.0);

    if body_y > 0.0 && pane_w > 0.0 {
        if let Some(top_r) = Rect::from_xywh(sidebar_w * scale, 0.0, pane_w * scale, body_y * scale)
        {
            pm.fill_rect(top_r, &paint, tf, None);
        }
    }
    if viewport_bottom < h_dp && pane_w > 0.0 {
        let bot_h = (h_dp - viewport_bottom).max(0.0);
        paint.set_color(crate::main_window::render_sync::l0_bottom_color(
            palette.name == "dark",
        ));
        if let Some(bot_r) = Rect::from_xywh(
            sidebar_w * scale,
            viewport_bottom * scale,
            pane_w * scale,
            bot_h * scale,
        ) {
            pm.fill_rect(bot_r, &paint, tf, None);
        }
    }

    crate::main_window::chrome::set_body_clip_bottom(viewport_bottom);
    texts.retain(|item| {
        let item_bot = item.y + item.max_h;
        if item.x < sidebar_w - 0.5 || item.x + item.max_w <= sidebar_w || item.x >= w_dp {
            return false;
        }
        if item.y < body_y - 1.0 || item.y >= viewport_bottom {
            return false;
        }
        if item_bot > viewport_bottom && (viewport_bottom - item.y) < item.font_dp * 0.6 {
            return false;
        }
        true
    });

    hits.retain_mut(|r| {
        let r_bot = r.y + r.h;
        let r_right = r.x + r.w;
        if r_bot <= body_y || r.y >= viewport_bottom || r_right <= sidebar_w || r.x >= w_dp {
            return false;
        }
        let clipped_left = r.x.max(sidebar_w);
        let clipped_right = r_right.min(w_dp);
        let clipped_top = r.y.max(body_y);
        let clipped_bot = r_bot.min(viewport_bottom);
        r.x = clipped_left;
        r.w = (clipped_right - clipped_left).max(0.0);
        r.y = clipped_top;
        r.h = (clipped_bot - clipped_top).max(0.0);
        r.h > 0.5 && r.w > 0.5
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::main_window::controls::HitAction;
    use crate::win32_sys::dwrite::TextRole;
    use tiny_skia::Pixmap;
    use tpm_core::presentation::resolve_palette;

    #[test]
    fn clip_body_buffers_drops_scrolled_text_hits_and_clears_pixels() -> Result<(), &'static str> {
        let mut pm = Pixmap::new(200, 200).ok_or("Pixmap::new failed")?;
        let pal = resolve_palette(true);
        let mut pmut = pm.as_mut();
        // Paint bright red inside titlebar area [0..50) to simulate scroll bleed.
        let mut paint = tiny_skia::Paint::default();
        paint.set_color(tiny_skia::Color::from_rgba8(255, 0, 0, 255));
        if let Some(r) = Rect::from_xywh(0.0, 10.0, 100.0, 20.0) {
            pmut.fill_rect(r, &paint, tiny_skia::Transform::identity(), None);
        }
        let mut texts = vec![
            TextBufItem {
                text: "above".to_string(),
                x: 10.0,
                y: 12.0,
                max_w: 80.0,
                max_h: 16.0,
                role: TextRole::Body,
                font_dp: 12.0,
                rgb: (255, 255, 255),
                centered: false,
            },
            TextBufItem {
                text: "inside".to_string(),
                x: 10.0,
                y: 80.0,
                max_w: 80.0,
                max_h: 16.0,
                role: TextRole::Body,
                font_dp: 12.0,
                rgb: (255, 255, 255),
                centered: false,
            },
            TextBufItem {
                text: "below".to_string(),
                x: 10.0,
                y: 195.0,
                max_w: 80.0,
                max_h: 16.0,
                role: TextRole::Body,
                font_dp: 12.0,
                rgb: (255, 255, 255),
                centered: false,
            },
        ];
        let mut hits = vec![
            HitRegion {
                x: 0.0,
                y: 10.0,
                w: 80.0,
                h: 20.0,
                action: HitAction::SettingsSavePrefs,
                tooltip: None,
            },
            HitRegion {
                x: 0.0,
                y: 60.0,
                w: 80.0,
                h: 30.0,
                action: HitAction::SettingsSaveMetered,
                tooltip: None,
            },
        ];
        clip_body_buffers(
            &mut pmut, &mut texts, &mut hits, 0.0, 200.0, 200.0, 70.0, 190.0, 1.0, pal,
        );
        assert_eq!(texts.len(), 1);
        assert_eq!(texts[0].text, "inside");
        assert_eq!(hits.len(), 1);
        assert_eq!(hits[0].y, 70.0);
        // Pixel at (20, 20) must be cleared back to surface color, not red.
        let idx = (20 * 200 + 20) * 4;
        assert_ne!(pm.data()[idx], 255);
        assert!(!is_edit_field_visible(
            40.0, 120.0, 100.0, 29.0, 56.0, 640.0, 32.0, 600.0
        ));
        assert!(is_edit_field_visible(
            72.0, 120.0, 100.0, 29.0, 56.0, 640.0, 32.0, 600.0
        ));
        assert!(!is_edit_field_visible(
            540.0, 120.0, 100.0, 29.0, 56.0, 640.0, 32.0, 600.0
        ));
        Ok(())
    }
}
