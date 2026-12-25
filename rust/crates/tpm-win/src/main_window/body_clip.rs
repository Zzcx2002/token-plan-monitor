#![forbid(unsafe_code)]

//! Strict `[body_y, viewport_bottom]` clipping helper for all 4 main-window tabs
//! (masks `tiny-skia` overflow pixels, clips `DWrite` text items, and clamps hit regions
//! so scrolled content can never bleed into or steal clicks from the titlebar/tab strip).

use tiny_skia::{PixmapMut, Rect};
use tpm_core::presentation::SemanticPalette;

use crate::main_window::actions::update_hover_state;
use crate::main_window::controls::{HitAction, HitRegion, TextBufItem};
use crate::main_window::MainWindowSurface;
use crate::render::canvas::{hex_color, ControlState};
use crate::state::ViewState;
use crate::surfaces::SharedRenderer;
use tpm_core::presentation::chrome_button_size;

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

    let m = chrome_button_size(mw.width_dp);
    let bw = m.width_dp as f32;
    let bh = m.height_dp as f32;
    let w = mw.width_dp as f32;
    let lip = m.edge_lip_px as f32 / scale;
    let in_close = x >= w - bw && x <= w - lip && y >= lip && y <= bh;
    let in_max = x >= w - 2.0 * bw && x < w - bw && y >= 0.0 && y <= bh;
    let in_min = x >= w - 3.0 * bw && x < w - 2.0 * bw && y >= 0.0 && y <= bh;
    let in_theme = x >= w - 3.0 * bw - m.theme_width_dp as f32 - 4.0
        && x <= w - 3.0 * bw - 4.0
        && y >= (bh - m.theme_height_dp as f32) * 0.5
        && y <= (bh + m.theme_height_dp as f32) * 0.5;
    let (mut next_close, mut next_max, mut next_min, mut next_theme) = (
        ControlState::Normal,
        ControlState::Normal,
        ControlState::Normal,
        ControlState::Normal,
    );
    if in_close {
        next_close = ControlState::Hover;
    }
    if in_max {
        next_max = ControlState::Hover;
    }
    if in_min {
        next_min = ControlState::Hover;
    }
    if in_theme {
        next_theme = ControlState::Hover;
    }
    let changed = next_close != mw.close_state
        || next_max != mw.max_state
        || next_min != mw.min_state
        || next_theme != mw.theme_state;
    mw.close_state = next_close;
    mw.max_state = next_max;
    mw.min_state = next_min;
    mw.theme_state = next_theme;
    let hit_key = mw
        .hits
        .iter()
        .rev()
        .find(|r| r.contains(x, y))
        .map_or(0, |r| crate::main_window::anim::hit_action_key(&r.action));
    let instant = mw.should_snap_instant();
    let anim_dirty =
        mw.anim.set_hover(hit_key, instant) | mw.anim.set_scrollbar_hover(x >= w - 18.0, instant);
    let dirty = update_hover_state(mw, x, y, prev_pos) || changed || anim_dirty;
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
        || mw.close_state != ControlState::Normal
        || mw.theme_state != ControlState::Normal;
    let instant = mw.should_snap_instant();
    let anim_dirty = mw.anim.clear_hover(instant) | mw.anim.set_scrollbar_hover(false, instant);
    mw.min_state = ControlState::Normal;
    mw.max_state = ControlState::Normal;
    mw.close_state = ControlState::Normal;
    mw.theme_state = ControlState::Normal;
    if (had_hover || anim_dirty) && mw.visible {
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
        // L1-P0-2: Return focus from child EDIT to parent HWND so `EditHost::sync_fields` refreshes.
        if !crate::win32_sys::window::no_activate_test_mode() {
            self.win.focus();
        }
        let scale = self.win.dpi_scale().max(0.5) as f32;
        let x = x_px as f32 / scale;
        let y = y_px as f32 / scale;
        let m = chrome_button_size(self.width_dp);
        let bw = m.width_dp as f32;
        let bh = m.height_dp as f32;
        let w = self.width_dp as f32;
        let lip = m.edge_lip_px as f32 / scale;
        let mut changed = false;
        if x >= w - bw && x <= w - lip && y >= lip && y <= bh {
            self.close_state = ControlState::Pressed;
            changed = true;
        } else if x >= w - 2.0 * bw && x < w - bw && y >= 0.0 && y <= bh {
            self.max_state = ControlState::Pressed;
            changed = true;
        } else if x >= w - 3.0 * bw && x < w - 2.0 * bw && y >= 0.0 && y <= bh {
            self.min_state = ControlState::Pressed;
            changed = true;
        } else if x >= w - 3.0 * bw - m.theme_width_dp as f32 - 4.0
            && x <= w - 3.0 * bw - 4.0
            && y >= (bh - m.theme_height_dp as f32) * 0.5
            && y <= (bh + m.theme_height_dp as f32) * 0.5
        {
            self.theme_state = ControlState::Pressed;
            changed = true;
        } else if let Some(act) = self
            .hits
            .iter()
            .rev()
            .find(|r| r.contains(x, y))
            .map(|r| r.action.clone())
        {
            if act == HitAction::ScrollbarTrack {
                let vh = self.viewport_h().max(1.0);
                let max_s = (self.content_h - vh).max(0.0);
                if max_s > 0.0 {
                    let body_y = self.body_y_dp();
                    let thumb_h = (vh * (vh / self.content_h).clamp(0.08, 1.0)).max(24.0);
                    let travel = (vh - thumb_h).max(1.0);
                    let thumb_y = body_y + (self.scroll_y / max_s) * travel;
                    if y < thumb_y || y > thumb_y + thumb_h {
                        self.scroll_y =
                            (((y - body_y - thumb_h * 0.5) / travel) * max_s).clamp(0.0, max_s);
                    }
                    self.scroll_dragging = true;
                    self.scroll_drag_anchor_y = y;
                    self.scroll_drag_start_y = self.scroll_y;
                    crate::win32_sys::tray_sys::capture_mouse(self.win.hwnd());
                }
            } else {
                self.anim
                    .on_press(crate::main_window::anim::hit_action_key(&act));
            }
            changed = true;
        }
        if changed && self.visible {
            let _ = self.render(state, renderer);
        }
    }
}

pub(super) fn clear_pressed_chrome(mw: &mut MainWindowSurface) {
    for st in [
        &mut mw.min_state,
        &mut mw.max_state,
        &mut mw.close_state,
        &mut mw.theme_state,
    ] {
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
    if mw.visible {
        let _ = mw.render(state, renderer);
    }
}

pub(super) fn try_scroll_history_table(
    mw: &mut MainWindowSurface,
    delta: i16,
    max_scroll: f32,
    state: &ViewState,
) -> bool {
    let Some(m3) = state.m3.as_ref() else {
        return false;
    };
    let scoped = crate::main_window::history_filters::scope_history(&m3.history, &mw.history);
    let total = if mw.history.mode == crate::state_m3::HistoryMode::Plans {
        crate::main_window::history_table::filter_plan_samples_for_window(
            scoped.as_ref(),
            mw.history.range,
            mw.history.window_kind,
        )
        .len()
    } else {
        crate::main_window::history_table::filter_metered_points(scoped.as_ref(), mw.history.range)
            .len()
    };
    let in_tbl = mw
        .hover_pos
        .zip(mw.history.table_bounds_y)
        .is_some_and(|((_, hy), (ty, tb))| hy >= ty && hy <= tb);
    if (in_tbl || max_scroll <= 1.0) && total > 8 {
        let next = mw.history.table_scroll_row as isize + if delta < 0 { 1 } else { -1 };
        mw.history.table_scroll_row = next.clamp(0, total.saturating_sub(8) as isize) as usize;
        return true;
    }
    false
}

pub fn compute_tab_width_dp(
    cur_w: f64,
    user_locked_w: Option<f64>,
    target: crate::state_m3::MainTab,
) -> f64 {
    let (min_w, _) = target.min_size_dp();
    user_locked_w.map_or_else(|| cur_w.max(min_w), |l| l.max(min_w))
}

pub(super) fn dismiss_outside_dropdowns(mw: &mut MainWindowSurface, hit: &HitAction) {
    clear_pressed_chrome(mw);
    if !matches!(
        hit,
        HitAction::TogglePlanDropdown | HitAction::SelectPlan(_)
    ) {
        mw.overview.plan_dropdown_open = false;
    }
    if !matches!(
        hit,
        HitAction::HookupMenu(_) | HitAction::HookupMenuTarget(_, _)
    ) {
        mw.overview.hookup_menu_for = None;
    }
    if !matches!(
        hit,
        HitAction::ToggleTokenSourceDropdown | HitAction::SelectTokenSource(_)
    ) {
        mw.tokens.source_dropdown_open = false;
    }
    if !matches!(
        hit,
        HitAction::ToggleTokenModelDropdown | HitAction::SelectTokenModel(_)
    ) {
        mw.tokens.model_dropdown_open = false;
    }
    if !matches!(
        hit,
        HitAction::ToggleHistoryMetricDropdown | HitAction::SelectHistoryMetric(_)
    ) {
        mw.history.metric_dropdown_open = false;
    }
    if !matches!(
        hit,
        HitAction::ToggleHistoryAccountDropdown | HitAction::SelectHistoryAccount(_)
    ) {
        mw.history.account_dropdown_open = false;
    }
}

/// Shared visibility predicate used by both input border painting and `EditFieldSpec`.
#[inline]
pub(crate) fn is_edit_field_visible(
    fy_dp: f32,
    fh_dp: f32,
    viewport_top_dp: f32,
    viewport_bot_dp: f32,
) -> bool {
    fy_dp >= viewport_top_dp && fy_dp + fh_dp <= viewport_bot_dp
}

pub(super) fn draw_focused_edit_outline(
    pm: &mut PixmapMut<'_>,
    edits: &[crate::win32_sys::edit_host::EditFieldSpec],
    focused_id: Option<u16>,
    scale: f32,
    palette: &SemanticPalette,
) {
    let Some(fid) = focused_id else {
        return;
    };
    let Some(spec) = edits.iter().find(|s| s.id == fid && s.visible) else {
        return;
    };
    let ring_w = if spec.frame_w_px > 0 {
        spec.frame_w_px as f32
    } else {
        spec.w_px as f32 + 16.0 * scale
    };
    crate::render::canvas::stroke_rounded_rect(
        pm,
        spec.x_px as f32 - 8.0 * scale,
        spec.y_px as f32 - 5.0 * scale,
        ring_w,
        spec.h_px as f32 + 10.0 * scale,
        7.0 * scale,
        1.5,
        hex_color(palette.focus, 255),
    );
}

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
            16.0,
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
        active_subtab.min(4),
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

    if body_y > 0.0 {
        if let Some(top_r) = Rect::from_xywh(0.0, 0.0, w_dp * scale, body_y * scale) {
            pm.fill_rect(top_r, &paint, tf, None);
        }
    }
    if viewport_bottom < h_dp {
        let bot_h = (h_dp - viewport_bottom).max(0.0);
        paint.set_color(crate::main_window::render_sync::l0_bottom_color(
            palette.name == "dark",
        ));
        if let Some(bot_r) =
            Rect::from_xywh(0.0, viewport_bottom * scale, w_dp * scale, bot_h * scale)
        {
            pm.fill_rect(bot_r, &paint, tf, None);
        }
    }

    crate::main_window::chrome::set_body_clip_bottom(viewport_bottom);
    texts.retain(|item| {
        let item_bot = item.y + item.max_h;
        // Drop any text straddling the fixed header boundary cleanly (zero jump-to-top flicker).
        if item.y < body_y - 1.0 || item.y >= viewport_bottom {
            return false;
        }
        if item_bot > viewport_bottom && (viewport_bottom - item.y) < item.font_dp * 0.6 {
            return false;
        }
        // Preserve `item.max_h` so scrolling does not thrash DWrite's layout LRU cache;
        // pixel clipping at `viewport_bottom` is handled by `GdiClipGuard::intersect`.
        true
    });

    hits.retain_mut(|r| {
        let r_bot = r.y + r.h;
        if r_bot <= body_y || r.y >= viewport_bottom {
            return false;
        }
        let clipped_top = r.y.max(body_y);
        let clipped_bot = r_bot.min(viewport_bottom);
        r.y = clipped_top;
        r.h = (clipped_bot - clipped_top).max(0.0);
        r.h > 0.5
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
    fn width_lock_preserves_manual_width_across_tab_switches() {
        use crate::state_m3::MainTab;
        assert_eq!(
            compute_tab_width_dp(600.0, Some(720.0), MainTab::Overview),
            720.0
        );
        assert_eq!(
            compute_tab_width_dp(600.0, Some(400.0), MainTab::Tokens),
            520.0
        );
        assert_eq!(
            compute_tab_width_dp(400.0, Some(400.0), MainTab::Settings),
            600.0
        );
        assert_eq!(compute_tab_width_dp(380.0, None, MainTab::History), 480.0);
    }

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
            &mut pmut, &mut texts, &mut hits, 200.0, 200.0, 70.0, 190.0, 1.0, pal,
        );
        assert_eq!(texts.len(), 1);
        assert_eq!(texts[0].text, "inside");
        assert_eq!(hits.len(), 1);
        assert_eq!(hits[0].y, 70.0);
        // Pixel at (20, 20) must be cleared back to surface color, not red.
        let idx = (20 * 200 + 20) * 4;
        assert_ne!(pm.data()[idx], 255);
        Ok(())
    }
}
