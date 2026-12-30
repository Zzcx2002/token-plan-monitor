#![forbid(unsafe_code)]

//! Wave R9/R10 L1 primitive design tokens (pure `const`, zero heap allocations).
//! Single cross-crate source for opaque sidebar colors, brand/surface primitives,
//! spacing/radius/integer typography scales, motion durations, and sidebar geometry.
//!
//! Synchronized with R10A softened `SemanticPalette` tokens in `palette.rs`.

/// Dark sidebar opaque surface background (Gate #7; sRGB delta <= 6 vs `#1C1C1E`).
pub const SIDEBAR_DARK_BG: &str = "#18191D";
/// Dark sidebar hovered item background.
pub const SIDEBAR_DARK_HOVER: &str = "#2F3036";
/// Dark sidebar active navigation pill background.
pub const SIDEBAR_DARK_ACTIVE_BG: &str = "#243247";
/// Dark sidebar active item text color.
pub const SIDEBAR_DARK_ACTIVE_TEXT: &str = "#F8FAFC";
/// Dark sidebar active item icon color.
pub const SIDEBAR_DARK_ACTIVE_ICON: &str = "#85C2FF";
/// Dark sidebar active `3x16dp` indicator bar color.
pub const SIDEBAR_DARK_ACTIVE_BAR: &str = "#409CFF";
/// Dark sidebar inactive item text color.
pub const SIDEBAR_DARK_INACTIVE_TEXT: &str = "#D5D9E2";
/// Dark sidebar muted caption and group header text color.
pub const SIDEBAR_DARK_MUTED_TEXT: &str = "#B4BAC6";
/// Dark sidebar `2px` keyboard focus ring color.
pub const SIDEBAR_DARK_FOCUS_RING: &str = "#70BEFF";

/// Light sidebar opaque surface background (Gate #7; sRGB delta <= 6 vs `#F2F2F5`).
pub const SIDEBAR_LIGHT_BG: &str = "#ECEEF2";
/// Light sidebar hovered item background.
pub const SIDEBAR_LIGHT_HOVER: &str = "#E3E7EE";
/// Light sidebar lifted active navigation card background.
pub const SIDEBAR_LIGHT_ACTIVE_BG: &str = "#FFFFFF";
/// Light sidebar lifted active card `1px` border color (`rgba(15, 23, 42, 0.08)`).
pub const SIDEBAR_LIGHT_ACTIVE_BORDER: &str = "rgba(15, 23, 42, 0.08)";
/// Light sidebar active item text color.
pub const SIDEBAR_LIGHT_ACTIVE_TEXT: &str = "#11141B";
/// Light sidebar active item icon color.
pub const SIDEBAR_LIGHT_ACTIVE_ICON: &str = "#0058B8";
/// Light sidebar active `3x16dp` indicator bar color (non-text accent only).
pub const SIDEBAR_LIGHT_ACTIVE_BAR: &str = "#007AFF";
/// Light sidebar inactive item text color.
pub const SIDEBAR_LIGHT_INACTIVE_TEXT: &str = "#2C303A";
/// Light sidebar muted caption and group header text color.
pub const SIDEBAR_LIGHT_MUTED_TEXT: &str = "#474D59";
/// Light sidebar `2px` keyboard focus ring color (non-text accent only).
pub const SIDEBAR_LIGHT_FOCUS_RING: &str = "#007AFF";

/// Grouped L1 primitive color set for the main-window sidebar.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SidebarColorTokens {
    pub bg: &'static str,
    pub hover: &'static str,
    pub active_bg: &'static str,
    pub active_border: Option<&'static str>,
    pub active_text: &'static str,
    pub active_icon: &'static str,
    pub active_bar: &'static str,
    pub inactive_text: &'static str,
    pub muted_text: &'static str,
    pub focus_ring: &'static str,
}

/// Dark theme sidebar color token set.
pub const DARK_SIDEBAR_TOKENS: SidebarColorTokens = SidebarColorTokens {
    bg: SIDEBAR_DARK_BG,
    hover: SIDEBAR_DARK_HOVER,
    active_bg: SIDEBAR_DARK_ACTIVE_BG,
    active_border: None,
    active_text: SIDEBAR_DARK_ACTIVE_TEXT,
    active_icon: SIDEBAR_DARK_ACTIVE_ICON,
    active_bar: SIDEBAR_DARK_ACTIVE_BAR,
    inactive_text: SIDEBAR_DARK_INACTIVE_TEXT,
    muted_text: SIDEBAR_DARK_MUTED_TEXT,
    focus_ring: SIDEBAR_DARK_FOCUS_RING,
};

/// Light theme sidebar color token set (`#007AFF` strictly banned as text color).
pub const LIGHT_SIDEBAR_TOKENS: SidebarColorTokens = SidebarColorTokens {
    bg: SIDEBAR_LIGHT_BG,
    hover: SIDEBAR_LIGHT_HOVER,
    active_bg: SIDEBAR_LIGHT_ACTIVE_BG,
    active_border: Some(SIDEBAR_LIGHT_ACTIVE_BORDER),
    active_text: SIDEBAR_LIGHT_ACTIVE_TEXT,
    active_icon: SIDEBAR_LIGHT_ACTIVE_ICON,
    active_bar: SIDEBAR_LIGHT_ACTIVE_BAR,
    inactive_text: SIDEBAR_LIGHT_INACTIVE_TEXT,
    muted_text: SIDEBAR_LIGHT_MUTED_TEXT,
    focus_ring: SIDEBAR_LIGHT_FOCUS_RING,
};

/// Resolve the sidebar primitive color set for the active theme.
pub const fn resolve_sidebar_tokens(is_dark: bool) -> &'static SidebarColorTokens {
    if is_dark {
        &DARK_SIDEBAR_TOKENS
    } else {
        &LIGHT_SIDEBAR_TOKENS
    }
}

/// Soft-Bevel Obsidian Gauge (`D-46`) inner micro-bevel top stop RGBA bytes.
pub const OBSIDIAN_GAUGE_BEVEL_TOP_RGBA: [u8; 4] = [255, 255, 255, 51];
/// Soft-Bevel Obsidian Gauge (`D-46`) inner micro-bevel bottom stop RGBA bytes.
pub const OBSIDIAN_GAUGE_BEVEL_BOTTOM_RGBA: [u8; 4] = [255, 255, 255, 8];
/// Obsidian Gauge master profile top gradient stop.
pub const OBSIDIAN_GAUGE_BODY_TOP: &str = "#343A46";
/// Obsidian Gauge master profile bottom gradient stop.
pub const OBSIDIAN_GAUGE_BODY_BOTTOM: &str = "#1E222B";
/// Obsidian Gauge optical-16 top gradient stop.
pub const OBSIDIAN_GAUGE_OPTICAL_BODY_TOP: &str = "#2E3440";
/// Obsidian Gauge optical-16 bottom gradient stop.
pub const OBSIDIAN_GAUGE_OPTICAL_BODY_BOTTOM: &str = "#1F232C";
/// Obsidian Gauge inactive arc track color.
pub const OBSIDIAN_GAUGE_TRACK: &str = "#424A5C";
/// Obsidian Gauge master active arc start color.
pub const OBSIDIAN_GAUGE_ARC_START: &str = "#1D7CF2";
/// Obsidian Gauge master active arc end color.
pub const OBSIDIAN_GAUGE_ARC_END: &str = "#63B3FF";
/// Obsidian Gauge optical-16 active arc solid color.
pub const OBSIDIAN_GAUGE_OPTICAL_ARC: &str = "#3898FF";
/// Obsidian Gauge inner "T" glyph color.
pub const OBSIDIAN_GAUGE_GLYPH: &str = "#F8FAFC";

/// Dark L0 canvas bottom stop (`D-37`).
pub const L0_CANVAS_BOTTOM_DARK: &str = "#161618";
/// Dark L0 canvas bottom RGBA bytes.
pub const L0_CANVAS_BOTTOM_DARK_RGBA: [u8; 4] = [0x16, 0x16, 0x18, 255];
/// Light L0 canvas bottom stop (`D-37`).
pub const L0_CANVAS_BOTTOM_LIGHT: &str = "#ECEEF2";
/// Light L0 canvas bottom RGBA bytes.
pub const L0_CANVAS_BOTTOM_LIGHT_RGBA: [u8; 4] = [0xEC, 0xEE, 0xF2, 255];

/// Dark `D-35` cyan Bot badge background color.
pub const BOT_BADGE_DARK_BG: &str = "#153438";
/// Dark `D-35` cyan Bot badge foreground color.
pub const BOT_BADGE_DARK_FG: &str = "#67E8F9";
/// Dark `D-35` cyan Bot badge borderless tonal sentinel.
pub const BOT_BADGE_DARK_BORDER_RGBA: [u8; 4] = [0, 0, 0, 0];

/// Light `D-35` cyan Bot badge background color.
pub const BOT_BADGE_LIGHT_BG: &str = "#E0F2F1";
/// Light `D-35` cyan Bot badge foreground color.
pub const BOT_BADGE_LIGHT_FG: &str = "#0D5C56";
/// Light `D-35` cyan Bot badge borderless tonal sentinel.
pub const BOT_BADGE_LIGHT_BORDER: &str = "none";
/// Light `D-35` cyan Bot badge borderless tonal RGBA sentinel.
pub const BOT_BADGE_LIGHT_BORDER_RGBA: [u8; 4] = [0, 0, 0, 0];

// Spacing scale (dp)
pub const SPACE_XXS_DP: u16 = 4;
pub const SPACE_XS_DP: u16 = 8;
pub const SPACE_SM_DP: u16 = 12;
pub const SPACE_MD_DP: u16 = 16;
pub const SPACE_LG_DP: u16 = 24;
pub const SPACING_SCALE_DP: [u16; 5] = [
    SPACE_XXS_DP,
    SPACE_XS_DP,
    SPACE_SM_DP,
    SPACE_MD_DP,
    SPACE_LG_DP,
];

// Radius scale (dp)
pub const RADIUS_XS_DP: u16 = 4;
pub const RADIUS_SM_DP: u16 = 6;
pub const RADIUS_MD_DP: u16 = 8;
pub const RADIUS_LG_DP: u16 = 10;
pub const RADIUS_XL_DP: u16 = 12;
pub const RADIUS_XXL_DP: u16 = 16;
pub const RADIUS_SCALE_DP: [u16; 6] = [
    RADIUS_XS_DP,
    RADIUS_SM_DP,
    RADIUS_MD_DP,
    RADIUS_LG_DP,
    RADIUS_XL_DP,
    RADIUS_XXL_DP,
];

// Pure-integer typography scale (dp; zero fractional sizes)
pub const FONT_DISPLAY_DP: u16 = 18;
pub const FONT_HERO_DP: u16 = 15;
pub const FONT_TITLE_DP: u16 = 14;
pub const FONT_SUBHEAD_DP: u16 = 13;
pub const FONT_BODY_DP: u16 = 12;
pub const FONT_CAPTION_DP: u16 = 11;
pub const FONT_MICRO_DP: u16 = 10;
pub const TYPE_SCALE_DP: [u16; 7] = [
    FONT_DISPLAY_DP,
    FONT_HERO_DP,
    FONT_TITLE_DP,
    FONT_SUBHEAD_DP,
    FONT_BODY_DP,
    FONT_CAPTION_DP,
    FONT_MICRO_DP,
];

// Wave R12A Dashboard v2 5-step desktop typography scale (pure integers, >= 10dp)
pub const FONT_METRIC_HERO_DP: u16 = 28;
pub const FONT_METRIC_HERO_MAX_DP: u16 = 30;
pub const FONT_METRIC_KPI_DP: u16 = 22;
pub const FONT_SECTION_TITLE_DP: u16 = 14;
pub const FONT_BODY_LABEL_DP: u16 = 12;
pub const FONT_META_BADGE_DP: u16 = 11;
pub const TYPE_SCALE_MAX_DP: u16 = FONT_METRIC_HERO_MAX_DP;
pub const DESKTOP_TYPE_SCALE_DP: [u16; 5] = [
    FONT_METRIC_HERO_DP,
    FONT_METRIC_KPI_DP,
    FONT_SECTION_TITLE_DP,
    FONT_BODY_LABEL_DP,
    FONT_META_BADGE_DP,
];

// Motion durations (ms)
pub const NAV_THUMB_SPRING_MS: u32 = 180;
pub const SIDEBAR_TOGGLE_MS: u32 = 140;
pub const TAB_ENTER_MS: u32 = 110;
pub const HOVER_IN_MS: u32 = 55;
pub const HOVER_OUT_MS: u32 = 115;
pub const PRESS_REBOUND_MS: u32 = 120;
pub const REFRESH_SPIN_REV_MS: u32 = 857;
pub const REFRESH_PULSE_MS: u32 = 220;
pub const THEME_ICON_POP_MS: u32 = 180;
pub const TOOLTIP_DELAY_MS: u32 = 350;
pub const TOOLTIP_WARMUP_MS: u32 = 400;
pub const TOOLTIP_IN_MS: u32 = 125;
pub const TOOLTIP_OUT_MS: u32 = 95;
pub const SWITCH_SLIDE_MS: u32 = 170;
pub const ACCORDION_EXPAND_MS: u32 = 160;
pub const ACCORDION_COLLAPSE_MS: u32 = 120;

// Sidebar geometry constants (dp)
pub const MAIN_DEFAULT_W_DP: u16 = 920;
pub const MAIN_DEFAULT_H_DP: u16 = 640;
pub const SIDEBAR_EXPANDED_W_DP: u16 = 184;
pub const SIDEBAR_RAIL_W_DP: u16 = 56;
pub const SIDEBAR_AUTO_COLLAPSE_W_DP: u16 = 800;
pub const SIDEBAR_AUTO_RESTORE_W_DP: u16 = 840;
pub const SIDEBAR_ITEM_H_DP: u16 = 34;
pub const SIDEBAR_ITEM_R_DP: u16 = 8;
pub const SIDEBAR_PAD_X_DP: u16 = 8;
pub const SIDEBAR_ICON_EXP_DP: u16 = 16;
pub const SIDEBAR_ICON_RAIL_DP: u16 = 18;
pub const SIDEBAR_INDICATOR_W_DP: u16 = 3;
pub const SIDEBAR_INDICATOR_H_DP: u16 = 16;
pub const SIDEBAR_FOCUS_W_DP: u16 = 2;
pub const SIDEBAR_LOCKUP_ICON_DP: u16 = 24;
pub const SIDEBAR_FOOTER_BTN_H_DP: u16 = 30;

#[cfg(test)]
mod tests {
    use super::*;
    use crate::presentation::{parse_hex_rgb, DARK_PALETTE, LIGHT_PALETTE};

    fn hex_rgb(hex: &str) -> (u8, u8, u8) {
        let parsed = parse_hex_rgb(hex);
        assert!(parsed.is_some());
        parsed.unwrap_or_default()
    }

    fn srgb_to_lin(c: u8) -> f64 {
        let v = f64::from(c) / 255.0;
        if v <= 0.03928 {
            v / 12.92
        } else {
            ((v + 0.055) / 1.055).powf(2.4)
        }
    }

    fn rel_luminance(rgb: (u8, u8, u8)) -> f64 {
        0.2126 * srgb_to_lin(rgb.0) + 0.7152 * srgb_to_lin(rgb.1) + 0.0722 * srgb_to_lin(rgb.2)
    }

    fn contrast_ratio(a: &str, b: &str) -> f64 {
        let (la, lb) = (rel_luminance(hex_rgb(a)), rel_luminance(hex_rgb(b)));
        let (hi, lo) = if la >= lb { (la, lb) } else { (lb, la) };
        (hi + 0.05) / (lo + 0.05)
    }

    fn max_channel_delta(a: &str, b: &str) -> u8 {
        let (ar, ag, ab) = hex_rgb(a);
        let (br, bg, bb) = hex_rgb(b);
        ar.abs_diff(br).max(ag.abs_diff(bg)).max(ab.abs_diff(bb))
    }

    #[test]
    fn spacing_radius_and_typography_scales_are_monotonic() {
        assert_eq!(SPACING_SCALE_DP, [4, 8, 12, 16, 24]);
        for pair in SPACING_SCALE_DP.windows(2) {
            assert!(pair[0] < pair[1]);
        }
        for &step in &SPACING_SCALE_DP {
            assert_eq!(step % 4, 0);
        }

        assert_eq!(RADIUS_SCALE_DP, [4, 6, 8, 10, 12, 16]);
        for pair in RADIUS_SCALE_DP.windows(2) {
            assert!(pair[0] < pair[1]);
        }
        for &rad in &RADIUS_SCALE_DP {
            assert!(rad >= 4 && rad % 2 == 0);
        }

        assert_eq!(TYPE_SCALE_DP, [18, 15, 14, 13, 12, 11, 10]);
        for pair in TYPE_SCALE_DP.windows(2) {
            assert!(pair[0] > pair[1]);
        }
        for &size in &TYPE_SCALE_DP {
            assert!(size >= 10);
        }

        assert_eq!(DESKTOP_TYPE_SCALE_DP, [28, 22, 14, 12, 11]);
        assert_eq!(TYPE_SCALE_MAX_DP, 30);
        for pair in DESKTOP_TYPE_SCALE_DP.windows(2) {
            assert!(pair[0] > pair[1]);
        }
        for &size in &DESKTOP_TYPE_SCALE_DP {
            assert!(size >= 10);
        }
    }

    #[test]
    fn sidebar_geometry_and_motion_invariants() {
        const {
            assert!(SIDEBAR_EXPANDED_W_DP.is_multiple_of(8));
            assert!(SIDEBAR_RAIL_W_DP.is_multiple_of(8));
            assert!(SIDEBAR_AUTO_RESTORE_W_DP - SIDEBAR_AUTO_COLLAPSE_W_DP == 40);
            assert!(SIDEBAR_PAD_X_DP >= 8);
            assert!(MAIN_DEFAULT_W_DP - SIDEBAR_EXPANDED_W_DP - 32 == 704);
            assert!(SIDEBAR_ICON_EXP_DP < SIDEBAR_ICON_RAIL_DP);
            assert!(SIDEBAR_INDICATOR_W_DP < SIDEBAR_INDICATOR_H_DP);
            assert!(SIDEBAR_FOCUS_W_DP == 2);
            assert!(SIDEBAR_LOCKUP_ICON_DP == 24);
            assert!(SIDEBAR_FOOTER_BTN_H_DP < SIDEBAR_ITEM_H_DP);
            assert!(HOVER_IN_MS < HOVER_OUT_MS);
            assert!(TOOLTIP_OUT_MS < TOOLTIP_IN_MS);
            assert!(ACCORDION_COLLAPSE_MS < ACCORDION_EXPAND_MS);
        }

        let all_durations = [
            NAV_THUMB_SPRING_MS,
            SIDEBAR_TOGGLE_MS,
            TAB_ENTER_MS,
            HOVER_IN_MS,
            HOVER_OUT_MS,
            PRESS_REBOUND_MS,
            REFRESH_SPIN_REV_MS,
            REFRESH_PULSE_MS,
            THEME_ICON_POP_MS,
            TOOLTIP_DELAY_MS,
            TOOLTIP_WARMUP_MS,
            TOOLTIP_IN_MS,
            TOOLTIP_OUT_MS,
            SWITCH_SLIDE_MS,
            ACCORDION_EXPAND_MS,
            ACCORDION_COLLAPSE_MS,
        ];
        for &ms in &all_durations {
            assert!(ms > 0);
        }
    }

    #[test]
    fn dark_sidebar_wcag_contrast_floors() {
        let dark = resolve_sidebar_tokens(true);
        assert_eq!(dark, &DARK_SIDEBAR_TOKENS);
        assert!(dark.active_border.is_none());
        assert!(max_channel_delta(dark.bg, DARK_PALETTE.surface) <= 6);

        assert!(contrast_ratio(dark.inactive_text, dark.bg) >= 12.40);
        assert!(contrast_ratio(dark.inactive_text, dark.hover) >= 9.25);
        assert!(contrast_ratio(dark.active_text, dark.active_bg) >= 12.35);
        assert!(contrast_ratio(dark.active_icon, dark.active_bg) >= 6.85);
        assert!(contrast_ratio(dark.active_bar, dark.active_bg) >= 4.55);
        assert!(contrast_ratio(dark.muted_text, dark.bg) >= 9.00);
        assert!(contrast_ratio(dark.focus_ring, dark.bg) >= 8.75);
        assert!(contrast_ratio(dark.focus_ring, dark.active_bg) >= 6.45);
        assert!(contrast_ratio(OBSIDIAN_GAUGE_OPTICAL_ARC, dark.bg) >= 5.00);
        assert!(contrast_ratio(OBSIDIAN_GAUGE_GLYPH, dark.bg) >= 15.00);
        assert!(contrast_ratio(OBSIDIAN_GAUGE_ARC_END, dark.bg) >= 5.00);
        let (br, bg, bb) = hex_rgb(dark.bg);
        let a = f64::from(OBSIDIAN_GAUGE_BEVEL_TOP_RGBA[3]) / 255.0;
        let bevel_rgb = (
            (255.0 * a + f64::from(br) * (1.0 - a)).round() as u8,
            (255.0 * a + f64::from(bg) * (1.0 - a)).round() as u8,
            (255.0 * a + f64::from(bb) * (1.0 - a)).round() as u8,
        );
        let (la, lb) = (rel_luminance(bevel_rgb), rel_luminance((br, bg, bb)));
        assert!((la.max(lb) + 0.05) / (la.min(lb) + 0.05) <= 2.2);
    }

    #[test]
    fn light_sidebar_wcag_contrast_floors_and_non_text_accent() {
        let light = resolve_sidebar_tokens(false);
        assert_eq!(light, &LIGHT_SIDEBAR_TOKENS);
        assert_eq!(light.active_border, Some("rgba(15, 23, 42, 0.08)"));
        assert!(max_channel_delta(light.bg, LIGHT_PALETTE.surface) <= 6);

        // Hard rule: Light #007AFF is strictly non-text.
        assert_ne!(light.active_text, "#007AFF");
        assert_ne!(light.inactive_text, "#007AFF");
        assert_ne!(light.muted_text, "#007AFF");
        assert_ne!(light.active_icon, "#007AFF");
        assert_eq!(light.active_bar, "#007AFF");
        assert_eq!(light.focus_ring, "#007AFF");

        assert!(contrast_ratio(light.inactive_text, light.bg) >= 11.35);
        assert!(contrast_ratio(light.inactive_text, light.hover) >= 10.60);
        assert!(contrast_ratio(light.active_text, light.active_bg) >= 18.40);
        assert!(contrast_ratio(light.active_icon, light.active_bg) >= 6.75);
        assert!(contrast_ratio(light.active_bar, light.active_bg) >= 4.00);
        assert!(contrast_ratio(light.muted_text, light.bg) >= 7.30);
        assert!(contrast_ratio(light.focus_ring, light.bg) >= 3.45);
        assert!(contrast_ratio(light.focus_ring, light.active_bg) >= 4.00);
        assert!(contrast_ratio(OBSIDIAN_GAUGE_BODY_TOP, light.bg) >= 9.50);
        assert!(contrast_ratio(OBSIDIAN_GAUGE_OPTICAL_BODY_TOP, light.bg) >= 9.50);
    }

    #[test]
    fn shared_primitives_rgba_parity_and_bot_badge_contrast() {
        let (dr, dg, db) = hex_rgb(L0_CANVAS_BOTTOM_DARK);
        assert_eq!(L0_CANVAS_BOTTOM_DARK_RGBA, [dr, dg, db, 255]);
        let (lr, lg, lb) = hex_rgb(L0_CANVAS_BOTTOM_LIGHT);
        assert_eq!(L0_CANVAS_BOTTOM_LIGHT_RGBA, [lr, lg, lb, 255]);

        assert_eq!(BOT_BADGE_LIGHT_BORDER, "none");
        assert_eq!(BOT_BADGE_LIGHT_BORDER_RGBA, [0, 0, 0, 0]);
        assert_eq!(BOT_BADGE_DARK_BORDER_RGBA, [0, 0, 0, 0]);
        assert_eq!(OBSIDIAN_GAUGE_BEVEL_TOP_RGBA, [255, 255, 255, 51]);
        assert_eq!(OBSIDIAN_GAUGE_BEVEL_BOTTOM_RGBA, [255, 255, 255, 8]);

        assert!(contrast_ratio(BOT_BADGE_DARK_FG, BOT_BADGE_DARK_BG) >= 9.15);
        assert!(contrast_ratio(BOT_BADGE_LIGHT_FG, BOT_BADGE_LIGHT_BG) >= 6.75);
    }
}
