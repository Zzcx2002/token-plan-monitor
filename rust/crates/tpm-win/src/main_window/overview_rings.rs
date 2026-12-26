#![forbid(unsafe_code)]

//! Overview multi-row quota ring grid and narrow-window `SegmentedBar -> FluentSelect` rule.

use tiny_skia::PixmapMut;
use tpm_core::presentation::{headroom_level, SemanticPalette};

use crate::main_window::controls::{estimate_text_width_dp, fit_dp, push_text, TextBufItem};
use crate::render::canvas::hex_color;
use crate::state::WindowQuotaView;
use crate::surfaces::card_chrome::normalize_reset_label;
use crate::win32_sys::dwrite::TextRole;

#[allow(clippy::too_many_arguments)]
fn draw_overview_quota_ring(
    pm: &mut PixmapMut<'_>,
    cx: f32,
    cy: f32,
    diameter: f32,
    stroke_w: f32,
    rem: f64,
    threshold_pct: f64,
    lvl: tpm_core::presentation::HeadroomLevel,
    palette: &SemanticPalette,
) {
    let r = ((diameter - stroke_w) * 0.5).max(4.0);
    let trough_hex = if rem <= 0.0 {
        palette.depleted_trough
    } else {
        palette.trough
    };
    if let Some(bg) = tiny_skia::PathBuilder::from_circle(cx, cy, r) {
        let mut paint = tiny_skia::Paint {
            anti_alias: true,
            ..tiny_skia::Paint::default()
        };
        paint.set_color(hex_color(trough_hex, 255));
        let stroke = tiny_skia::Stroke {
            width: stroke_w,
            ..tiny_skia::Stroke::default()
        };
        pm.stroke_path(&bg, &paint, &stroke, tiny_skia::Transform::identity(), None);
    }
    let pct = rem.clamp(0.0, 100.0) as f32;
    if pct > 0.2 {
        let (s_hex, e_hex) = tpm_core::presentation::palette::headroom_palette(palette, lvl);
        let s_rgb = tpm_core::presentation::parse_hex_rgb(s_hex).unwrap_or((0, 122, 255));
        let e_rgb = tpm_core::presentation::parse_hex_rgb(e_hex).unwrap_or((64, 156, 255));
        crate::render::gradients::draw_chord_ring_grad(
            pm,
            [cx, cy, r, -90.0, pct * 3.6, stroke_w],
            [s_rgb, e_rgb],
        );
    }
    if threshold_pct > 0.0 && threshold_pct < 100.0 {
        let angle = (-90.0 + threshold_pct as f32 * 3.6) * std::f32::consts::PI / 180.0;
        let (sy, sx) = angle.sin_cos();
        let (inner, outer) = (r - stroke_w * 0.52, r + stroke_w * 0.52);
        let mut pb = tiny_skia::PathBuilder::new();
        pb.move_to(cx + inner * sx, cy + inner * sy);
        pb.line_to(cx + outer * sx, cy + outer * sy);
        if let Some(tick) = pb.finish() {
            let mut paint = tiny_skia::Paint {
                anti_alias: true,
                ..tiny_skia::Paint::default()
            };
            paint.set_color(hex_color(
                tpm_core::presentation::palette::headroom_threshold_color(
                    palette,
                    rem,
                    threshold_pct,
                ),
                255,
            ));
            let stroke = tiny_skia::Stroke {
                width: 1.3,
                line_cap: tiny_skia::LineCap::Round,
                ..tiny_skia::Stroke::default()
            };
            pm.stroke_path(
                &tick,
                &paint,
                &stroke,
                tiny_skia::Transform::identity(),
                None,
            );
        }
    }
}

pub(crate) const MIN_SEGMENT_WIDTH_DP: f32 = 88.0;

/// Switch plan switcher from `SegmentedBar` to `FluentSelect` when `accounts > 4`
/// or per-segment width falls below `88.0dp` (including the `"全部"` segment).
pub(crate) fn should_use_plan_select(account_count: usize, content_w: f32) -> bool {
    if account_count > 4 {
        return true;
    }
    let seg_count = (account_count + 1).max(1) as f32;
    let inner_w = (content_w - 6.0).max(1.0);
    (inner_w / seg_count) < MIN_SEGMENT_WIDTH_DP
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) struct RingGridMetrics {
    pub cols: usize,
    pub rows: usize,
    pub col_w: f32,
    pub diameter: f32,
    pub row_h: f32,
    pub card_h: f32,
}

pub(crate) fn compute_ring_grid(
    content_w: f32,
    win_count: usize,
    banner_h: f32,
) -> RingGridMetrics {
    let n = win_count.max(1);
    let inner_w = (content_w - 28.0).max(80.0);
    let cols = if win_count <= 2 {
        n
    } else if win_count == 4 {
        if inner_w >= 448.0 {
            4
        } else {
            2
        }
    } else {
        (inner_w / 112.0).floor().clamp(1.0, 3.0) as usize
    };
    let col_w = inner_w / cols as f32;
    let diameter = (col_w * 0.48).clamp(52.0, 64.0);
    let row_h = diameter + 38.0;
    let rows = n.div_ceil(cols);
    let card_h = 40.0 + banner_h + rows as f32 * row_h + 8.0;
    RingGridMetrics {
        cols,
        rows,
        col_w,
        diameter,
        row_h,
        card_h,
    }
}

pub(crate) fn ring_pct_font_dp(diameter: f32) -> f32 {
    (diameter * 0.22).round().clamp(12.0, 14.0)
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn render_ring_grid(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    windows: &[WindowQuotaView],
    origin_x: f32,
    card_y: f32,
    banner_h: f32,
    content_w: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    let m = compute_ring_grid(content_w, windows.len(), banner_h);
    let grid_top_y = card_y + 40.0 + banner_h;
    let pct_font = ring_pct_font_dp(m.diameter);
    let pct_line_h = pct_font + 4.0;
    for (wi, w) in windows.iter().enumerate() {
        let col = wi % m.cols;
        let row = wi / m.cols;
        let rem = (100.0 - w.used_percent).clamp(0.0, 100.0);
        let lvl = headroom_level(w.used_percent, &w.tone, &w.risk, w.threshold_percent);
        let cx = origin_x + 14.0 + m.col_w * (col as f32 + 0.5);
        let cy = grid_top_y + row as f32 * m.row_h + m.diameter * 0.5 + 4.0;
        draw_overview_quota_ring(
            pm,
            cx * scale,
            cy * scale,
            m.diameter * scale,
            5.0 * scale,
            rem,
            w.threshold_percent,
            lvl,
            palette,
        );
        let pct_str = crate::render::layout_kit::format_pct_rounded(rem);
        let pw = estimate_text_width_dp(&pct_str, pct_font);
        push_text(
            texts,
            pct_str,
            cx - pw * 0.5,
            cy - pct_line_h * 0.5,
            pw + 4.0,
            pct_line_h,
            TextRole::NumericBold,
            pct_font,
            palette.text,
        );
        let clean_r = normalize_reset_label(&w.reset_label);
        let raw_lbl = if clean_r.is_empty() {
            w.label.clone()
        } else {
            crate::render::layout_kit::concat3(&w.label, " · ", clean_r)
        };
        let lbl = fit_dp(&raw_lbl, (m.col_w - 8.0).max(24.0), 11.0);
        let lw = estimate_text_width_dp(&lbl, 11.0).min((m.col_w - 8.0).max(24.0));
        push_text(
            texts,
            lbl,
            cx - lw * 0.5,
            cy + m.diameter * 0.5 + 6.0,
            (m.col_w - 8.0).max(24.0),
            16.0,
            TextRole::Numeric,
            11.0,
            palette.muted,
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn narrow_window_segmented_bar_fallback_boundary() {
        let pad = 2.0 * crate::render::layout_kit::Space::CONTENT_PAD_X_DP;
        assert!((crate::render::layout_kit::Space::CONTENT_PAD_X_DP - 16.0).abs() < f32::EPSILON);
        assert!((pad - 32.0).abs() < f32::EPSILON);
        // Exact CONTENT_PAD_X_DP = 16.0 transition boundary:
        // 471dp -> content_w 439dp (< 440dp); 472dp -> content_w 440dp (== 5 * 88dp).
        assert!(((471.0 - pad) - 439.0).abs() < f32::EPSILON);
        assert!(((472.0 - pad) - 440.0).abs() < f32::EPSILON);
        assert!(should_use_plan_select(4, 471.0 - pad)); // 433 / 5 = 86.6 < 88.0
        assert!(should_use_plan_select(4, 472.0 - pad)); // 434 / 5 = 86.8 < 88.0
                                                         // With 6dp inner SegmentedBar padding, 4-account flip occurs at 477dp vs 478dp.
        assert!(should_use_plan_select(4, 477.0 - pad)); // 439 / 5 = 87.8 < 88.0
        assert!(!should_use_plan_select(4, 478.0 - pad)); // 440 / 5 = 88.0 >= 88.0
                                                          // Window widths 479 / 480 / 481dp with 2 * CONTENT_PAD_X_DP = 32dp padding -> content_w 447 / 448 / 449dp.
        assert!(!should_use_plan_select(4, 479.0 - pad)); // 441 / 5 = 88.2 >= 88.0
        assert!(!should_use_plan_select(4, 480.0 - pad)); // 442 / 5 = 88.4 >= 88.0
        assert!(!should_use_plan_select(4, 481.0 - pad)); // 443 / 5 = 88.6 >= 88.0
        assert!(should_use_plan_select(4, 445.0)); // 439 / 5 = 87.8 < 88.0
                                                   // 5+ accounts ALWAYS fall back to FluentSelect across 479 / 480 / 481dp
        for w in [479.0, 480.0, 481.0] {
            assert!(should_use_plan_select(5, w - pad));
            assert!(should_use_plan_select(6, w - pad));
            // 4 rings in narrow windows stay symmetric 2x2 (no 3+1 orphan).
            let g4 = compute_ring_grid(w - pad, 4, 0.0);
            assert_eq!((g4.cols, g4.rows), (2, 2));
        }
        // Wide window lays out 4 rings in symmetric 4x1.
        let g4_wide = compute_ring_grid(520.0, 4, 0.0);
        assert_eq!((g4_wide.cols, g4_wide.rows), (4, 1));
    }

    #[test]
    fn ring_grid_respects_banner_h_and_multi_row_clamping() {
        let two = compute_ring_grid(520.0, 2, 20.0);
        assert_eq!(two.cols, 2);
        assert_eq!(two.rows, 1);
        assert!(two.diameter >= 52.0 && two.diameter <= 64.0);
        assert!((two.row_h - (two.diameter + 38.0)).abs() < 1e-4);

        let five = compute_ring_grid(400.0, 5, 20.0);
        assert_eq!(five.cols, 3); // (400-28)/112 = 3.32 -> 3
        assert_eq!(five.rows, 2);
        let no_banner = compute_ring_grid(400.0, 5, 0.0);
        assert!((five.card_h - no_banner.card_h - 20.0).abs() < 1e-4);
    }

    #[test]
    fn shell_l0_canvas_locks_top_strip_and_opaque_edges() -> Result<(), String> {
        for is_dark in [true, false] {
            let pal = tpm_core::presentation::resolve_palette(is_dark);
            let want = crate::surfaces::hex_rgb(pal.surface);
            for scale in [1.0_f32, 1.5_f32] {
                let (w, h) = (120_u32, 160_u32);
                let mut pm = tiny_skia::Pixmap::new(w, h)
                    .ok_or_else(|| "pixmap alloc failed".to_string())?;
                crate::main_window::render_sync::fill_main_l0_canvas(
                    &mut pm.as_mut(),
                    w,
                    h,
                    scale,
                    is_dark,
                    pal,
                );
                let lock_rows = (32.0 * scale).ceil().clamp(1.0, h as f32) as u32;
                for y in 0..lock_rows {
                    for x in 0..w {
                        let px = pm
                            .pixel(x, y)
                            .ok_or_else(|| format!("missing px {x},{y}"))?;
                        assert_eq!(px.alpha(), 255, "dark={is_dark} scale={scale} ({x},{y})");
                        assert_eq!(
                            (px.red(), px.green(), px.blue()),
                            want,
                            "top strip drift dark={is_dark} scale={scale} ({x},{y})"
                        );
                    }
                }
                for x in 0..w {
                    for y in [0, h - 1] {
                        let px = pm
                            .pixel(x, y)
                            .ok_or_else(|| format!("missing edge px {x},{y}"))?;
                        assert_eq!(px.alpha(), 255, "horiz edge dark={is_dark} ({x},{y})");
                    }
                }
                for y in 0..h {
                    for x in [0, w - 1] {
                        let px = pm
                            .pixel(x, y)
                            .ok_or_else(|| format!("missing edge px {x},{y}"))?;
                        assert_eq!(px.alpha(), 255, "vert edge dark={is_dark} ({x},{y})");
                    }
                }
            }
        }
        Ok(())
    }

    #[test]
    fn shell_titlebar_zones_scrollbar_click_and_hide_settle() -> Result<(), String> {
        let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let r = crate::surfaces::SharedRenderer::new();
        let st = crate::state::fixture_m3_view_state(true);
        let mut mw = crate::main_window::MainWindowSurface::new(40, 40, None, true)?;

        let scale = mw.win.dpi_scale().max(0.5) as f32;
        let shell = mw.shell_layout();
        let cap_left = shell.caption_buttons_left();
        let mid_y = (shell.caption_h * 0.5 * scale) as i32;
        let below_y = ((shell.caption_h + 2.0) * scale).ceil() as i32;
        let inside_x = ((cap_left - 2.0) * scale).floor() as i32;
        let cap_x = ((cap_left + 1.0) * scale).ceil() as i32;
        assert!(crate::main_window::render_sync::is_titlebar_dblclk_zone(
            &mw, inside_x, mid_y
        ));
        assert!(!crate::main_window::render_sync::is_titlebar_dblclk_zone(
            &mw, cap_x, mid_y
        ));
        assert!(!crate::main_window::render_sync::is_titlebar_dblclk_zone(
            &mw, inside_x, below_y
        ));
        assert!(crate::main_window::render_sync::is_titlebar_drag_zone(
            &mw, inside_x, mid_y
        ));
        assert!(!crate::main_window::render_sync::is_titlebar_drag_zone(
            &mw, cap_x, mid_y
        ));
        if let Some(cb) = shell.collapse_btn {
            let cbx = ((cb[0] + 4.0) * scale).round() as i32;
            let cby = ((cb[1] + 4.0) * scale).round() as i32;
            assert!(!crate::main_window::render_sync::is_titlebar_dblclk_zone(
                &mw, cbx, cby
            ));
            assert!(!crate::main_window::render_sync::is_titlebar_drag_zone(
                &mw, cbx, cby
            ));
        }

        let _ = crate::main_window::actions::apply_hit_action(
            &mut mw,
            crate::main_window::controls::HitAction::ScrollbarTrack,
            0.0,
            &st,
            &r,
        );
        assert!(!mw.scroll_dragging);

        mw.scroll_dragging = true;
        mw.anim.on_press(7);
        mw.anim.on_release(false);
        assert!(mw.anim.is_active());
        mw.hide();
        assert!(!mw.scroll_dragging);
        assert!(!mw.anim.is_active());
        Ok(())
    }

    #[test]
    fn width_lock_preserves_manual_width_across_tab_switches() {
        use crate::main_window::body_clip::compute_tab_width_dp;
        use crate::state_m3::MainTab;
        assert_eq!(
            compute_tab_width_dp(600.0, Some(720.0), MainTab::Overview),
            720.0
        );
        assert_eq!(
            compute_tab_width_dp(600.0, Some(400.0), MainTab::Tokens),
            540.0
        );
        assert_eq!(
            compute_tab_width_dp(400.0, Some(400.0), MainTab::Hookup),
            640.0
        );
        assert_eq!(
            compute_tab_width_dp(400.0, Some(400.0), MainTab::Settings),
            640.0
        );
        assert_eq!(compute_tab_width_dp(380.0, None, MainTab::History), 540.0);
    }

    #[test]
    fn press_releases_on_mouse_leave_and_snaps_on_hide() -> Result<(), String> {
        use crate::main_window::anim::{hit_action_key, MainAnimState};
        use crate::main_window::controls::HitAction;

        let k = hit_action_key(&HitAction::RefreshNow);
        let mut st = MainAnimState::new(false);
        st.on_press(k);
        assert!(st.press_held() && st.press_val(k) == 1.0);
        assert!(st.on_release(false));
        assert!(!st.press_held() && st.is_active());
        for _ in 0..20 {
            st.step(0.016);
        }
        assert!(st.press_val(k) == 0.0 && !st.is_active());
        assert!(!st.on_release(false));

        st.on_press(k);
        assert!(st.press_held() && st.press_val(k) == 1.0);
        st.snap_all();
        assert!(!st.press_held() && st.press_val(k) == 0.0 && !st.is_active());

        let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let r = crate::surfaces::SharedRenderer::new();
        let vs = crate::state::fixture_m3_view_state(true);
        let mut mw = crate::main_window::MainWindowSurface::new(40, 40, None, true)?;
        mw.anim.on_press(k);
        assert!(mw.anim.press_held() && mw.anim.press_val(k) == 1.0);
        crate::main_window::body_clip::handle_mouse_leave(&mut mw, &vs, &r);
        assert!(!mw.anim.press_held() && mw.anim.press_val(k) == 0.0 && !mw.anim.is_active());

        mw.anim.on_press(k);
        assert!(mw.anim.press_held() && mw.anim.press_val(k) == 1.0);
        mw.hide();
        assert!(!mw.anim.press_held() && mw.anim.press_val(k) == 0.0 && !mw.anim.is_active());
        Ok(())
    }

    #[test]
    fn toggle_slots_evict_on_settle_respect_external_flip_and_rapid_four() {
        use crate::main_window::anim::MainAnimState;

        let mut st = MainAnimState::new(false);
        assert!(st.set_toggle(11, true, false) && st.step(0.085));
        let mid = st.toggle_t(11, true);
        assert!(mid > 0.2 && mid < 0.9);
        assert_eq!(st.toggle_t(11, false), 0.0);
        for _ in 0..12 {
            st.step(0.016);
        }
        assert!(!st.is_active());
        assert_eq!(st.toggle_t(11, true), 1.0);
        assert_eq!(st.toggle_t(11, false), 0.0);

        assert!(st.set_toggle(12, true, false) && st.step(0.050));
        st.snap_all();
        assert!(!st.is_active());
        assert_eq!(st.toggle_t(12, true), 1.0);
        assert_eq!(st.toggle_t(12, false), 0.0);

        assert!(st.set_toggle(1, true, false) && st.step(0.032));
        assert!(st.set_toggle(2, true, false) && st.step(0.032));
        assert!(st.set_toggle(3, true, false));
        let t2 = st.toggle_t(2, true);
        let t3 = st.toggle_t(3, true);
        assert!(t2 > 0.1 && t2 < 0.9, "toggle 2 should keep animating: {t2}");
        assert!(t3 < 0.1, "toggle 3 should start near 0: {t3}");
        assert!(st.step(0.032));
        assert!(st.set_toggle(4, true, false));
        let t3_after = st.toggle_t(3, true);
        let t4 = st.toggle_t(4, true);
        assert!(
            t3_after > 0.1 && t3_after < 0.9,
            "toggle 3 must not be clobbered by toggle 4: {t3_after}"
        );
        assert!(t4 < 0.1, "toggle 4 should start near 0: {t4}");
        for _ in 0..20 {
            st.step(0.016);
        }
        assert!(!st.is_active());
        for k in [1, 2, 3, 4] {
            assert_eq!(st.toggle_t(k, false), 0.0);
            assert_eq!(st.toggle_t(k, true), 1.0);
        }
    }

    #[test]
    fn non_animated_hits_and_absent_scrollbar_do_not_arm_anim_timer() -> Result<(), String> {
        use crate::main_window::anim::{hit_action_key, supports_hover_press, MainAnimState};
        use crate::main_window::controls::{HitAction, HitRegion};
        use crate::state_m3::{MainTab, TokenRange};

        for act in [
            HitAction::RefreshNow,
            HitAction::SwitchTab(MainTab::Overview),
            HitAction::ToggleSidebar,
            HitAction::ChromeTheme,
            HitAction::OpenAboutPrefs,
            HitAction::OpenAgentsSettings,
            HitAction::TogglePlanDropdown,
            HitAction::SelectTokenRange(TokenRange::Today),
            HitAction::SettingsSavePrefs,
        ] {
            assert!(supports_hover_press(&act), "expected animated: {act:?}");
        }
        for act in [
            HitAction::None,
            HitAction::ChromeClose,
            HitAction::ScrollbarTrack,
            HitAction::SelectTokenModel(None),
            HitAction::SortHistoryTable(0),
            HitAction::JumpModelTokens("m1".to_string()),
            HitAction::ToggleAgentExpandAll,
            HitAction::ToggleGroupCollapse("g1".to_string()),
            HitAction::ToggleTopmost,
            HitAction::SettingsToggleSection("sec".to_string()),
        ] {
            assert!(!supports_hover_press(&act), "expected static: {act:?}");
        }

        let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let r = crate::surfaces::SharedRenderer::new();
        let vs = crate::state::fixture_m3_view_state(true);
        let mut mw = crate::main_window::MainWindowSurface::new(40, 40, None, true)?;
        let scale = mw.win.dpi_scale().max(0.5) as f32;
        let edge_x = ((mw.width_dp as f32 - 6.0) * scale) as i32;
        let edge_y = (140.0 * scale) as i32;

        mw.content_h = 200.0;
        crate::main_window::body_clip::handle_mouse_move(&mut mw, edge_x, edge_y, &vs, &r);
        assert_eq!(mw.anim.scrollbar_hover_t(), 0.0);
        assert!(!mw.anim.is_active() && !mw.anim.timer_armed());

        mw.content_h = mw.viewport_h() + 120.0;
        crate::main_window::body_clip::handle_mouse_move(&mut mw, edge_x, edge_y, &vs, &r);
        assert_eq!(mw.anim.scrollbar_hover_t(), 1.0);

        let non_anim = HitAction::SelectTokenModel(None);
        let anim_act = HitAction::OpenAgentsSettings;
        let (k_non, k_anim) = (hit_action_key(&non_anim), hit_action_key(&anim_act));
        mw.hits = vec![
            HitRegion {
                x: 20.0,
                y: 120.0,
                w: 120.0,
                h: 40.0,
                action: non_anim,
                tooltip: None,
            },
            HitRegion {
                x: 200.0,
                y: 120.0,
                w: 80.0,
                h: 30.0,
                action: anim_act,
                tooltip: None,
            },
        ];
        mw.anim.snap_all();
        crate::main_window::body_clip::handle_mouse_move(
            &mut mw,
            (40.0 * scale) as i32,
            (135.0 * scale) as i32,
            &vs,
            &r,
        );
        mw.on_mouse_down((40.0 * scale) as i32, (135.0 * scale) as i32, &vs, &r);
        assert_eq!(mw.anim.hover_val(k_non), 0.0);
        assert!(!mw.anim.press_held() && mw.anim.press_val(k_non) == 0.0);
        assert!(!mw.anim.is_active() && !mw.anim.timer_armed());

        crate::main_window::body_clip::handle_mouse_move(
            &mut mw,
            (220.0 * scale) as i32,
            (135.0 * scale) as i32,
            &vs,
            &r,
        );
        mw.on_mouse_down((220.0 * scale) as i32, (135.0 * scale) as i32, &vs, &r);
        assert_eq!(mw.anim.hover_val(k_anim), 1.0);
        assert!(mw.anim.press_held() && mw.anim.press_val(k_anim) == 1.0);
        mw.hide();

        let mut live = MainAnimState::new(false);
        assert!(!live.set_hover(0, false) && !live.set_scrollbar_hover(false, false));
        assert!(!live.is_active());
        assert!(live.set_hover(k_anim, false) && live.is_active());
        Ok(())
    }
}
