#![forbid(unsafe_code)]

//! Cross-platform single visual truth source shared by `tpm-win` and future `tpm-ffi` clients.
//! Mirrors `src/token_plan_monitor/core/appearance.py`, `core/presentation.py`,
//! `core/island_snap.py`, and `ui_tk/motion_core.py`.

pub mod agent_labels;
pub mod brand;
pub mod labels;
pub mod layout;
pub mod motion;
pub mod palette;
pub mod tokens;

pub use agent_labels::{
    disambiguate_sibling_titles, format_agent_elapsed_display, format_subagent_title,
    normalize_subagent_role_zh, resolve_agent_elapsed,
};
pub use brand::{
    brand_display_name, brand_needs_dark_backing, canonical_brand_icon_id,
    format_model_display_name, format_short_model_label, metered_account_brand_icon,
    model_brand_icon_id, token_source_display_name,
};
pub use labels::{
    api_mode_display_name, auth_style_display_name, format_model_label_ui, format_subagent_role_zh,
    humanize_display_label, openclaw_agent_slot_label, plan_scope_display_name,
    provider_error_category_label, reasoning_effort_display_name, region_display_name,
    sanitize_display_label,
};

pub use layout::{
    adaptive_ring_card_layout, chrome_button_size, clamp_island_position,
    dynamic_ring_detail_max_height, evaluate_top_center_snap, island_max_rows, resize_hit_metrics,
    resolve_dropped_position, resolve_island_position, stacked_card_min_height,
    AdaptiveRingCardLayout, ChromeControlMetrics, ResizeHitMetrics, SnapEvaluation,
    CARD_BAR_HEIGHT, CARD_DEFAULT_HEIGHT, CARD_DEFAULT_WIDTH, CARD_MIN_HEIGHT, CARD_MIN_WIDTH,
    CARD_RING_SIZE, CARD_RING_STROKE, CHROME_EDGE_LIP_PX, DETAIL_BAR_HEIGHT,
    ISLAND_COLLAPSED_HEIGHT_DP, ISLAND_COLLAPSED_MAX_WIDTH_DP, ISLAND_COLLAPSED_MIN_WIDTH_DP,
    ISLAND_COLLAPSED_TOKEN_MAX_WIDTH_DP, ISLAND_EXPANDED_MAX_WIDTH_DP,
    ISLAND_EXPANDED_MIN_WIDTH_DP, ISLAND_MAX_ROWS_CAP, ISLAND_MAX_ROWS_FLOOR, ISLAND_TOP_MARGIN_DP,
    OUTER_PADDING, POPUP_BAR_HEIGHT, RING_ACTION_HEIGHT, RING_CARD_FOOTER_INSET, RING_CARD_MARGIN,
    RING_CARD_MIN_HEIGHT, RING_DETAIL_DYNAMIC_CAP, RING_DETAIL_MAX_HEIGHT, SECTION_GAP,
    SNAP_ENTER_DX_DP, SNAP_ENTER_DY_DP, SNAP_EXIT_DX_DP, SNAP_EXIT_DY_DP, SNAP_PULL_FACTOR,
    THEME_BUTTON_HEIGHT_DP, THEME_BUTTON_RADIUS_DP, THEME_BUTTON_WIDTH_DP,
};
pub use motion::{
    cubic_bezier, ease_enter, ease_exit, ease_in_out, ease_move, ease_press, ease_snap, lerp_rgb,
    EaseKind, SharedPulseClock, SpringPreset, SpringTrack, Tween1D, TweenPreset, DUR_DATA,
    DUR_EXIT, DUR_FAST, DUR_HOVER, DUR_HOVER_EXIT, DUR_MOVE, DUR_PRESS, DUR_PULSE, DUR_STANDARD,
    DUR_TOOLTIP, PRESET_HOVER_IN, PRESET_HOVER_OUT, PRESET_ISLAND_CLOSE, PRESET_ISLAND_OPEN,
    PRESET_QUOTA_COUNTER, PRESET_THUMB_HEIGHT, PULSE_INTERVAL_MS,
};
pub use palette::{
    headroom_palette, headroom_threshold_color, mix_rgb, parse_hex_rgb, resolve_palette,
    SemanticPalette, DARK_PALETTE, LIGHT_PALETTE,
};
pub use tokens::{
    resolve_sidebar_tokens, SidebarColorTokens, ACCORDION_COLLAPSE_MS, ACCORDION_EXPAND_MS,
    BOT_BADGE_DARK_BG, BOT_BADGE_DARK_BORDER_RGBA, BOT_BADGE_DARK_FG, BOT_BADGE_LIGHT_BG,
    BOT_BADGE_LIGHT_BORDER, BOT_BADGE_LIGHT_BORDER_RGBA, BOT_BADGE_LIGHT_FG, DARK_SIDEBAR_TOKENS,
    DESKTOP_TYPE_SCALE_DP, FONT_BODY_DP, FONT_BODY_LABEL_DP, FONT_CAPTION_DP, FONT_DISPLAY_DP,
    FONT_HERO_DP, FONT_META_BADGE_DP, FONT_METRIC_HERO_DP, FONT_METRIC_HERO_MAX_DP,
    FONT_METRIC_KPI_DP, FONT_MICRO_DP, FONT_SECTION_TITLE_DP, FONT_SUBHEAD_DP, FONT_TITLE_DP,
    HOVER_IN_MS, HOVER_OUT_MS, L0_CANVAS_BOTTOM_DARK, L0_CANVAS_BOTTOM_DARK_RGBA,
    L0_CANVAS_BOTTOM_LIGHT, L0_CANVAS_BOTTOM_LIGHT_RGBA, LIGHT_SIDEBAR_TOKENS, MAIN_DEFAULT_H_DP,
    MAIN_DEFAULT_W_DP, NAV_THUMB_SPRING_MS, OBSIDIAN_GAUGE_ARC_END, OBSIDIAN_GAUGE_ARC_START,
    OBSIDIAN_GAUGE_BEVEL_BOTTOM_RGBA, OBSIDIAN_GAUGE_BEVEL_TOP_RGBA, OBSIDIAN_GAUGE_BODY_BOTTOM,
    OBSIDIAN_GAUGE_BODY_TOP, OBSIDIAN_GAUGE_GLYPH, OBSIDIAN_GAUGE_OPTICAL_ARC,
    OBSIDIAN_GAUGE_OPTICAL_BODY_BOTTOM, OBSIDIAN_GAUGE_OPTICAL_BODY_TOP, OBSIDIAN_GAUGE_TRACK,
    PRESS_REBOUND_MS, RADIUS_LG_DP, RADIUS_MD_DP, RADIUS_SCALE_DP, RADIUS_SM_DP, RADIUS_XL_DP,
    RADIUS_XS_DP, RADIUS_XXL_DP, REFRESH_PULSE_MS, REFRESH_SPIN_REV_MS, SIDEBAR_AUTO_COLLAPSE_W_DP,
    SIDEBAR_AUTO_RESTORE_W_DP, SIDEBAR_DARK_ACTIVE_BAR, SIDEBAR_DARK_ACTIVE_BG,
    SIDEBAR_DARK_ACTIVE_ICON, SIDEBAR_DARK_ACTIVE_TEXT, SIDEBAR_DARK_BG, SIDEBAR_DARK_FOCUS_RING,
    SIDEBAR_DARK_HOVER, SIDEBAR_DARK_INACTIVE_TEXT, SIDEBAR_DARK_MUTED_TEXT, SIDEBAR_EXPANDED_W_DP,
    SIDEBAR_FOCUS_W_DP, SIDEBAR_FOOTER_BTN_H_DP, SIDEBAR_ICON_EXP_DP, SIDEBAR_ICON_RAIL_DP,
    SIDEBAR_INDICATOR_H_DP, SIDEBAR_INDICATOR_W_DP, SIDEBAR_ITEM_H_DP, SIDEBAR_ITEM_R_DP,
    SIDEBAR_LIGHT_ACTIVE_BAR, SIDEBAR_LIGHT_ACTIVE_BG, SIDEBAR_LIGHT_ACTIVE_BORDER,
    SIDEBAR_LIGHT_ACTIVE_ICON, SIDEBAR_LIGHT_ACTIVE_TEXT, SIDEBAR_LIGHT_BG,
    SIDEBAR_LIGHT_FOCUS_RING, SIDEBAR_LIGHT_HOVER, SIDEBAR_LIGHT_INACTIVE_TEXT,
    SIDEBAR_LIGHT_MUTED_TEXT, SIDEBAR_LOCKUP_ICON_DP, SIDEBAR_PAD_X_DP, SIDEBAR_RAIL_W_DP,
    SIDEBAR_TOGGLE_MS, SPACE_LG_DP, SPACE_MD_DP, SPACE_SM_DP, SPACE_XS_DP, SPACE_XXS_DP,
    SPACING_SCALE_DP, SWITCH_SLIDE_MS, TAB_ENTER_MS, THEME_ICON_POP_MS, TOOLTIP_DELAY_MS,
    TOOLTIP_IN_MS, TOOLTIP_OUT_MS, TOOLTIP_WARMUP_MS, TYPE_SCALE_DP, TYPE_SCALE_MAX_DP,
};

use serde::{Deserialize, Serialize};

/// 4-tier visual headroom spectrum shared across Windows and future macOS FFI clients.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum HeadroomLevel {
    Abundant,
    Steady,
    Tight,
    Critical,
}

impl HeadroomLevel {
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Abundant => "abundant",
            Self::Steady => "steady",
            Self::Tight => "tight",
            Self::Critical => "critical",
        }
    }
}

/// Clamp remaining percent to `[0.0, 100.0]` for display surfaces (matches Python `display_remaining`).
pub fn display_remaining(used_percent: f64) -> f64 {
    (100.0 - used_percent).clamp(0.0, 100.0)
}

/// Classify remaining quota into the 4-tier visual headroom spectrum
/// (exact mirror of `core/presentation.py::headroom_level`).
pub fn headroom_level(
    used_percent: f64,
    tone: &str,
    risk: &str,
    threshold_percent: f64,
) -> HeadroomLevel {
    let raw_remaining = 100.0 - used_percent;
    let remaining = display_remaining(used_percent);
    if tone == "error" || remaining <= 0.0 {
        return HeadroomLevel::Critical;
    }
    if raw_remaining < threshold_percent || (tone == "warning" && risk == "偏低") {
        return HeadroomLevel::Critical;
    }
    if risk == "重置待确认" || remaining < 30.0 {
        return HeadroomLevel::Tight;
    }
    if remaining < 60.0 {
        return HeadroomLevel::Steady;
    }
    HeadroomLevel::Abundant
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn headroom_tiers_match_python_thresholds() {
        assert_eq!(
            headroom_level(20.0, "ok", "", 10.0),
            HeadroomLevel::Abundant
        );
        assert_eq!(headroom_level(50.0, "ok", "", 10.0), HeadroomLevel::Steady);
        assert_eq!(headroom_level(75.0, "ok", "", 10.0), HeadroomLevel::Tight);
        assert_eq!(
            headroom_level(92.0, "ok", "", 10.0),
            HeadroomLevel::Critical
        );
        assert_eq!(
            headroom_level(105.0, "ok", "", 10.0),
            HeadroomLevel::Critical
        );
        assert_eq!(
            headroom_level(10.0, "ok", "重置待确认", 10.0),
            HeadroomLevel::Tight
        );
        assert_eq!(
            headroom_level(10.0, "error", "", 10.0),
            HeadroomLevel::Critical
        );
        assert_eq!(
            headroom_level(50.0, "warning", "偏低", 10.0),
            HeadroomLevel::Critical
        );
    }

    #[test]
    fn palette_tokens_match_track2_spec() {
        assert_eq!(LIGHT_PALETTE.surface, "#F2F2F5");
        assert_eq!(DARK_PALETTE.surface, "#1C1C1E");
        assert_eq!(LIGHT_PALETTE.card, "#FFFFFF");
        assert_eq!(DARK_PALETTE.card, "#25262B");
        assert_eq!(DARK_PALETTE.card_elevated, "#2C2E36");
        assert_eq!(DARK_PALETTE.hover, "#2F3036");
        assert_eq!(LIGHT_PALETTE.well_inset, "#EAECEF");
        assert_eq!(DARK_PALETTE.well_inset, "#1F2229");
        assert_eq!(LIGHT_PALETTE.field, "#F8FAFC");
        assert_eq!(DARK_PALETTE.field, "#1F2229");
        assert_eq!(LIGHT_PALETTE.card_top, "#FFFFFF");
        assert_eq!(LIGHT_PALETTE.card_bottom, "#F9FAFB");
        assert_eq!(DARK_PALETTE.card_top, "#2A2B30");
        assert_eq!(DARK_PALETTE.card_bottom, "#24252A");
        assert_eq!(LIGHT_PALETTE.field_outline, "#757D8F");
        assert_eq!(DARK_PALETTE.field_outline, "#6F7788");
        assert_eq!(LIGHT_PALETTE.border, "#DFE2E8");
        assert_eq!(DARK_PALETTE.border, "#333640");
        assert_eq!(LIGHT_PALETTE.sec_btn_border, "#DFE3EB");
        assert_eq!(DARK_PALETTE.sec_btn_border, "#373A44");
        assert_eq!(LIGHT_PALETTE.seg_thumb, "#FFFFFF");
        assert_eq!(DARK_PALETTE.seg_thumb, "#353842");
        assert_eq!(LIGHT_PALETTE.seg_thumb_border, "#E6E8EE");
        assert_eq!(DARK_PALETTE.seg_thumb_border, "#3C3F4A");
        assert_eq!(LIGHT_PALETTE.warning_border, "#F7E1C8");
        assert_eq!(DARK_PALETTE.warning_border, "#594326");
        assert_eq!(LIGHT_PALETTE.border_subtle, "#E5E7EB");
        assert_eq!(DARK_PALETTE.border_subtle, "#2D313B");
        assert_eq!(LIGHT_PALETTE.text, "#11141B");
        assert_eq!(DARK_PALETTE.text, "#F8FAFC");
        assert_eq!(LIGHT_PALETTE.text_secondary, "#2C303A");
        assert_eq!(DARK_PALETTE.text_secondary, "#D5D9E2");
        assert_eq!(LIGHT_PALETTE.muted, "#474D59");
        assert_eq!(DARK_PALETTE.muted, "#B4BAC6");
        assert_eq!(LIGHT_PALETTE.text_tertiary, "#4C525E");
        assert_eq!(DARK_PALETTE.text_tertiary, "#ACB3C0");
        assert_eq!(LIGHT_PALETTE.status_muted_text, "#3E4554");
        assert_eq!(DARK_PALETTE.status_muted_text, "#C4CAD6");
        assert_eq!(LIGHT_PALETTE.sec_btn_disabled_fg, "#5A6170");
        assert_eq!(DARK_PALETTE.sec_btn_disabled_fg, "#9198A6");
        assert_eq!(LIGHT_PALETTE.metered_points, "#005461");
        assert_eq!(DARK_PALETTE.metered_points, "#61D6E6");
        assert_eq!(LIGHT_PALETTE.accent_link, "#0058B8");
        assert_eq!(LIGHT_PALETTE.headroom_tick, "#C9CFD9");
        assert_eq!(DARK_PALETTE.headroom_tick, "#474C58");
        assert_eq!(LIGHT_PALETTE.chart_grid, "#D4DAE4");
        assert_eq!(DARK_PALETTE.chart_grid, "#3C424F");
        assert_eq!(LIGHT_PALETTE.accent, "#007AFF");
        assert_eq!(DARK_PALETTE.accent, "#409CFF");
        assert_eq!(LIGHT_PALETTE.status_waiting_dot, "#5B7FA6");
        assert_eq!(LIGHT_PALETTE.status_waiting_tint, "#ECF2F8");
        assert_eq!(LIGHT_PALETTE.status_waiting_text, "#3E5C7A");
        assert_eq!(DARK_PALETTE.status_waiting_dot, "#7BA3CC");
        assert_eq!(DARK_PALETTE.status_waiting_tint, "#222C38");
        assert_eq!(DARK_PALETTE.status_waiting_text, "#9EC0E2");
        assert_eq!(LIGHT_PALETTE.chrome_close_hover, "#C42B1C");
        assert_eq!(LIGHT_PALETTE.chrome_close_pressed, "#B22417");
        assert_eq!(LIGHT_PALETTE.chrome_close_fg, "#FFFFFF");
        assert_eq!(
            headroom_palette(&LIGHT_PALETTE, HeadroomLevel::Abundant),
            ("#16A34A", "#34C759")
        );
        assert_eq!(
            headroom_palette(&DARK_PALETTE, HeadroomLevel::Critical),
            ("#EF4444", "#FB923C")
        );
        assert_eq!(
            headroom_threshold_color(&LIGHT_PALETTE, 5.0, 10.0),
            "#C92A39"
        );
        assert_eq!(
            headroom_threshold_color(&DARK_PALETTE, 25.0, 10.0),
            "#FFB75E"
        );
    }

    #[test]
    fn hex_parse_and_mix_rgb_behave_deterministically() {
        assert_eq!(parse_hex_rgb("#007AFF"), Some((0, 122, 255)));
        assert_eq!(parse_hex_rgb("invalid"), None);
        assert_eq!(mix_rgb((0, 0, 0), (200, 100, 50), 0.5), (100, 50, 25));
        assert_eq!(mix_rgb((10, 20, 30), (200, 210, 220), -1.0), (10, 20, 30));
        assert_eq!(mix_rgb((10, 20, 30), (200, 210, 220), 2.0), (200, 210, 220));
    }

    #[test]
    fn adaptive_ring_and_stacked_height_match_python() {
        let one = adaptive_ring_card_layout(384.0, 168.0, 1, true, false, false);
        assert!((one.column_width - 220.0).abs() < 1e-6);
        assert_eq!(one.centers.len(), 1);
        assert!((one.centers[0] - 192.0).abs() < 1e-6);
        assert!(one.diameter >= 52.0 && one.diameter <= 74.0);

        let two = adaptive_ring_card_layout(384.0, 196.0, 2, true, true, true);
        assert_eq!(two.centers.len(), 2);
        assert!(two.centers[0] < two.centers[1]);
        assert!((two.risk_height - 16.0).abs() < 1e-6);

        assert_eq!(stacked_card_min_height(1, 4, 34, 6, 34, 22, 16, 124), 124);
        assert_eq!(stacked_card_min_height(4, 4, 34, 6, 34, 22, 16, 124), 218);
        assert_eq!(stacked_card_min_height(6, 4, 34, 6, 34, 22, 16, 124), 234);
    }

    #[test]
    fn island_rows_and_magnetic_snap_match_python() {
        assert_eq!(island_max_rows(500.0), 6);
        assert_eq!(island_max_rows(720.0), 8);
        assert_eq!(island_max_rows(1440.0), 14);

        let engaged =
            evaluate_top_center_snap(860, 18, 220, 32, 220, (0, 0, 1920, 1040), 1.0, false, true);
        assert!(engaged.engaged);
        assert_eq!(engaged.dock_x, 850);
        assert_eq!(engaged.dock_y, 10);
        assert_eq!(engaged.display_x, 852);
        assert!(engaged.strength >= 0.35 && engaged.strength <= 1.0);

        let hysteresis =
            evaluate_top_center_snap(915, 10, 220, 32, 220, (0, 0, 1920, 1040), 1.0, true, true);
        assert!(hysteresis.engaged);

        let detached =
            evaluate_top_center_snap(400, 200, 220, 32, 220, (0, 0, 1920, 1040), 1.0, true, true);
        assert!(!detached.engaged);
    }

    #[test]
    fn chrome_control_metrics_and_pulse_clock_invariants() {
        let regular = chrome_button_size(600.0);
        assert_eq!((regular.width_dp, regular.height_dp), (46, 32));
        assert_eq!(regular.edge_lip_px, 2);
        let compact = chrome_button_size(384.0);
        assert_eq!((compact.width_dp, compact.height_dp), (38, 30));

        let mut clock = SharedPulseClock::new();
        assert!(!clock.is_running());
        assert_eq!(clock.next_tick_ms(100), None);
        clock.subscribe();
        assert!(clock.is_running());
        assert_eq!(clock.next_tick_ms(100), Some(30));
        assert!(clock.advance_to(130).is_some());
        assert_eq!(clock.advance_to(140), None);
        let p1 = clock.phase();
        assert!(clock.advance_to(430).is_some());
        assert!(clock.phase() > p1 && clock.phase() < 1.0);
        assert!(clock.advance_to(1200).is_some());
        assert_eq!(clock.phase(), 0.0);

        // Hide, resize, and reduce_motion must stop the 8 Hz clock.
        clock.set_window_visible(false);
        assert!(!clock.is_running());
        clock.set_window_visible(true);
        clock.set_resizing(true);
        assert!(!clock.is_running());
        clock.set_resizing(false);
        assert!(clock.is_running());
        clock.set_reduce_motion(true);
        assert!(!clock.is_running());
        assert!((clock.phase() - 1.0).abs() < 1e-6);
    }
}
