#![forbid(unsafe_code)]

//! L2 semantic surface tokens for Wave R9 (`render/surface_tokens.rs`).
//!
//! Values mirror the frozen R9-0A / UI-contract §4 / Seam-Audit §3.1 definitions
//! locally so `R9-0B` compiles cleanly in parallel with `R9-0A`; `R9-1a` can
//! re-alias to `tpm_core::presentation::tokens` without changing callers.
//! Zero `SemanticPalette` mutations keep all 49 non-main surfaces pixel-identical.

use tiny_skia::Color;

/// L0 main-window canvas bottom gradient stop (Dark `#161618`).
#[allow(dead_code)] // Wired in R9-1a
pub const L0_BOTTOM_DARK: [u8; 4] = [0x16, 0x16, 0x18, 255];

/// L0 main-window canvas bottom gradient stop (Light `#ECEEF2`).
#[allow(dead_code)] // Wired in R9-1a
pub const L0_BOTTOM_LIGHT: [u8; 4] = [0xEC, 0xEE, 0xF2, 255];

/// Convert `[r, g, b, a]` bytes into a `tiny_skia::Color`.
#[allow(dead_code)] // Wired in R9-1a
#[inline]
pub fn rgba_color(rgba: [u8; 4]) -> Color {
    Color::from_rgba8(rgba[0], rgba[1], rgba[2], rgba[3])
}

/// Extract `(r, g, b)` tuple from `[r, g, b, a]` bytes.
#[allow(dead_code)] // Wired in R9-1a
#[inline]
pub const fn rgb_tuple(rgba: [u8; 4]) -> (u8, u8, u8) {
    (rgba[0], rgba[1], rgba[2])
}

/// Resolve L0 canvas bottom stop for the active theme.
#[allow(dead_code)] // Wired in R9-1a
#[inline]
pub const fn l0_bottom(is_dark: bool) -> [u8; 4] {
    if is_dark {
        L0_BOTTOM_DARK
    } else {
        L0_BOTTOM_LIGHT
    }
}

/// L2 opaque sidebar surface & state tokens (`alpha == 255`).
#[allow(dead_code)] // Wired in R9-1a
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SidebarSurfaceTokens {
    pub bg: [u8; 4],
    pub hover_bg: [u8; 4],
    pub active_bg: [u8; 4],
    pub active_border: Option<[u8; 4]>,
    pub active_fg: [u8; 4],
    pub active_fg_hex: &'static str,
    pub active_icon: [u8; 4],
    pub indicator: [u8; 4],
    pub text: [u8; 4],
    pub text_hex: &'static str,
    pub muted: [u8; 4],
    pub muted_hex: &'static str,
    pub focus: [u8; 4],
    pub divider: [u8; 4],
    pub obsidian_outline: [u8; 4],
}

/// Frozen Dark sidebar palette (`#18191D`, `#243247` active pill).
#[allow(dead_code)] // Wired in R9-1a
pub const SIDEBAR_DARK: SidebarSurfaceTokens = SidebarSurfaceTokens {
    bg: [0x18, 0x19, 0x1D, 255],
    hover_bg: [0x2F, 0x30, 0x36, 255],
    active_bg: [0x24, 0x32, 0x47, 255],
    active_border: None,
    active_fg: [0xF8, 0xFA, 0xFC, 255],
    active_fg_hex: "#F8FAFC",
    active_icon: [0x85, 0xC2, 0xFF, 255],
    indicator: [0x40, 0x9C, 0xFF, 255],
    text: [0xD5, 0xD9, 0xE2, 255],
    text_hex: "#D5D9E2",
    muted: [0xB4, 0xBA, 0xC6, 255],
    muted_hex: "#B4BAC6",
    focus: [0x70, 0xBE, 0xFF, 255],
    divider: [0x2D, 0x31, 0x3B, 255],
    obsidian_outline: [0x7E, 0x87, 0x99, 255],
};

/// Frozen Light sidebar palette (`#ECEEF2`, lifted `#FFFFFF` + `#D2D8E2` active card).
#[allow(dead_code)] // Wired in R9-1a
pub const SIDEBAR_LIGHT: SidebarSurfaceTokens = SidebarSurfaceTokens {
    bg: [0xEC, 0xEE, 0xF2, 255],
    hover_bg: [0xE3, 0xE7, 0xEE, 255],
    active_bg: [0xFF, 0xFF, 0xFF, 255],
    active_border: Some([0xD2, 0xD8, 0xE2, 255]),
    active_fg: [0x11, 0x14, 0x1B, 255],
    active_fg_hex: "#11141B",
    active_icon: [0x00, 0x58, 0xB8, 255],
    indicator: [0x00, 0x7A, 0xFF, 255],
    text: [0x2C, 0x30, 0x3A, 255],
    text_hex: "#2C303A",
    muted: [0x47, 0x4D, 0x59, 255],
    muted_hex: "#474D59",
    focus: [0x00, 0x7A, 0xFF, 255],
    divider: [0xD2, 0xD8, 0xE2, 255],
    obsidian_outline: [0x7E, 0x87, 0x99, 255],
};

impl SidebarSurfaceTokens {
    #[allow(dead_code)] // Wired in R9-1a
    #[inline]
    pub const fn resolve(is_dark: bool) -> &'static Self {
        if is_dark {
            &SIDEBAR_DARK
        } else {
            &SIDEBAR_LIGHT
        }
    }
}

/// Unified Inset Grouped card border & specular rim tokens.
#[allow(dead_code)] // Wired in R9-1a
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct InsetCardTokens {
    pub border_top: [u8; 4],
    pub border_bottom: [u8; 4],
    pub top_rim: [u8; 4],
    pub focus_border_alpha_bottom: u8,
}

#[allow(dead_code)] // Wired in R9-1a
pub const INSET_CARD_DARK: InsetCardTokens = InsetCardTokens {
    border_top: [255, 255, 255, 28],
    border_bottom: [255, 255, 255, 10],
    top_rim: [255, 255, 255, 24],
    focus_border_alpha_bottom: 210,
};

#[allow(dead_code)] // Wired in R9-1a
pub const INSET_CARD_LIGHT: InsetCardTokens = InsetCardTokens {
    border_top: [15, 23, 42, 16],
    border_bottom: [15, 23, 42, 33],
    top_rim: [255, 255, 255, 190],
    focus_border_alpha_bottom: 210,
};

impl InsetCardTokens {
    #[allow(dead_code)] // Wired in R9-1a
    #[inline]
    pub const fn resolve(is_dark: bool) -> &'static Self {
        if is_dark {
            &INSET_CARD_DARK
        } else {
            &INSET_CARD_LIGHT
        }
    }
}

/// Unified high-contrast cyan `"Bot"` badge tokens (`D-35`).
#[allow(dead_code)] // Wired in R9-1a
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BotBadgeTokens {
    pub bg: [u8; 4],
    pub fg: [u8; 4],
    pub fg_hex: &'static str,
    pub border: [u8; 4],
}

#[allow(dead_code)] // Wired in R9-1a
pub const BOT_BADGE_DARK: BotBadgeTokens = BotBadgeTokens {
    bg: [0x15, 0x34, 0x38, 255],
    fg: [0x67, 0xE8, 0xF9, 255],
    fg_hex: "#67E8F9",
    border: [45, 212, 191, 140],
};

#[allow(dead_code)] // Wired in R9-1a
pub const BOT_BADGE_LIGHT: BotBadgeTokens = BotBadgeTokens {
    bg: [0xE0, 0xF2, 0xF1, 255],
    fg: [0x0D, 0x5C, 0x56, 255],
    fg_hex: "#0D5C56",
    border: [0x0F, 0x76, 0x6E, 255],
};

impl BotBadgeTokens {
    #[allow(dead_code)] // Wired in R9-1a
    #[inline]
    pub const fn resolve(is_dark: bool) -> &'static Self {
        if is_dark {
            &BOT_BADGE_DARK
        } else {
            &BOT_BADGE_LIGHT
        }
    }
}

/// Segmented control recessed track fill & border tokens.
#[allow(dead_code)] // Wired in R9-1a
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SegTrackTokens {
    pub bg: [u8; 4],
    pub border: [u8; 4],
}

#[allow(dead_code)] // Wired in R9-1a
pub const SEG_TRACK_DARK: SegTrackTokens = SegTrackTokens {
    bg: [0, 0, 0, 72],
    border: [255, 255, 255, 16],
};

#[allow(dead_code)] // Wired in R9-1a
pub const SEG_TRACK_LIGHT: SegTrackTokens = SegTrackTokens {
    bg: [15, 23, 42, 14],
    border: [15, 23, 42, 20],
};

impl SegTrackTokens {
    #[allow(dead_code)] // Wired in R9-1a
    #[inline]
    pub const fn resolve(is_dark: bool) -> &'static Self {
        if is_dark {
            &SEG_TRACK_DARK
        } else {
            &SEG_TRACK_LIGHT
        }
    }
}

/// Segmented control lifted thumb gradient, border & specular rim tokens.
#[allow(dead_code)] // Wired in R9-1a
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SegThumbTokens {
    pub mix_target: [u8; 3],
    pub mix_ratio: f32,
    pub border_top: [u8; 4],
    pub border_bottom: [u8; 4],
    pub top_rim: [u8; 4],
}

#[allow(dead_code)] // Wired in R9-1a
pub const SEG_THUMB_DARK: SegThumbTokens = SegThumbTokens {
    mix_target: [0, 0, 0],
    mix_ratio: 0.08,
    border_top: [255, 255, 255, 32],
    border_bottom: [255, 255, 255, 12],
    top_rim: [255, 255, 255, 28],
};

#[allow(dead_code)] // Wired in R9-1a
pub const SEG_THUMB_LIGHT: SegThumbTokens = SegThumbTokens {
    mix_target: [15, 23, 42],
    mix_ratio: 0.03,
    border_top: [0xCF, 0xD6, 0xE3, 255],
    border_bottom: [15, 23, 42, 34],
    top_rim: [255, 255, 255, 210],
};

impl SegThumbTokens {
    #[allow(dead_code)] // Wired in R9-1a
    #[inline]
    pub const fn resolve(is_dark: bool) -> &'static Self {
        if is_dark {
            &SEG_THUMB_DARK
        } else {
            &SEG_THUMB_LIGHT
        }
    }
}

/// Wave R10A softened MainWindow surface & control tokens (UI v1.4-frozen §2.1).
/// Coexists with legacy R9 constants until R10A-3 parity sync retires them.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SoftMainTokens {
    pub field_outline: [u8; 4],
    pub warning_border: [u8; 4],
    pub error_border: [u8; 4],
    pub border: [u8; 4],
    pub sec_btn_border: [u8; 4],
    pub hairline_section: [u8; 4],
    pub hairline_card: [u8; 4],
    pub card_well_bg: [u8; 4],
    pub selected_acc_bg: [u8; 4],
    pub selected_acc_border: [u8; 4],
    pub toggle_off_track: [u8; 4],
    pub headroom_tick: [u8; 4],
    pub sidebar_active_border: Option<[u8; 4]>,
    pub focus_ring: [u8; 4],
    pub seg_track_bg: [u8; 4],
    pub seg_thumb_bg: [u8; 4],
    pub seg_thumb_border: [u8; 4],
    pub seg_thumb_shadow: [u8; 4],
    pub card_border_top: [u8; 4],
    pub card_border_bottom: [u8; 4],
    pub card_top_rim: [u8; 4],
}

pub const SOFT_MAIN_DARK: SoftMainTokens = SoftMainTokens {
    field_outline: [0x6F, 0x77, 0x88, 255],
    warning_border: [255, 159, 10, 61],
    error_border: [255, 69, 58, 61],
    border: [255, 255, 255, 23],
    sec_btn_border: [255, 255, 255, 23],
    hairline_section: [255, 255, 255, 15],
    hairline_card: [255, 255, 255, 13],
    card_well_bg: [0x1F, 0x22, 0x29, 255],
    selected_acc_bg: [0x1E, 0x2C, 0x3F, 255],
    selected_acc_border: [64, 156, 255, 115],
    toggle_off_track: [0x39, 0x3B, 0x44, 255],
    headroom_tick: [255, 255, 255, 26],
    sidebar_active_border: None,
    focus_ring: [0x70, 0xBE, 0xFF, 255],
    seg_track_bg: [0, 0, 0, 71],
    seg_thumb_bg: [0x35, 0x38, 0x42, 255],
    seg_thumb_border: [255, 255, 255, 18],
    seg_thumb_shadow: [0, 0, 0, 0],
    card_border_top: [255, 255, 255, 18],
    card_border_bottom: [255, 255, 255, 8],
    card_top_rim: [255, 255, 255, 15],
};

pub const SOFT_MAIN_LIGHT: SoftMainTokens = SoftMainTokens {
    field_outline: [0x75, 0x7D, 0x8F, 255],
    warning_border: [217, 119, 6, 56],
    error_border: [220, 38, 38, 56],
    border: [15, 23, 42, 20],
    sec_btn_border: [15, 23, 42, 20],
    hairline_section: [15, 23, 42, 15],
    hairline_card: [15, 23, 42, 13],
    card_well_bg: [0xEA, 0xEC, 0xEF, 255],
    selected_acc_bg: [0xEF, 0xF5, 0xFF, 255],
    selected_acc_border: [0, 122, 255, 115],
    toggle_off_track: [0xD8, 0xDC, 0xE5, 255],
    headroom_tick: [15, 23, 42, 31],
    sidebar_active_border: Some([15, 23, 42, 20]),
    focus_ring: [0x00, 0x7A, 0xFF, 255],
    seg_track_bg: [15, 23, 42, 15],
    seg_thumb_bg: [0xFF, 0xFF, 0xFF, 255],
    seg_thumb_border: [15, 23, 42, 13],
    seg_thumb_shadow: [20, 23, 31, 15],
    card_border_top: [15, 23, 42, 10],
    card_border_bottom: [15, 23, 42, 18],
    card_top_rim: [255, 255, 255, 191],
};

impl SoftMainTokens {
    #[inline]
    pub const fn resolve(is_dark: bool) -> &'static Self {
        if is_dark {
            &SOFT_MAIN_DARK
        } else {
            &SOFT_MAIN_LIGHT
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tpm_core::presentation::{parse_hex_rgb, DARK_PALETTE, LIGHT_PALETTE};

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

    fn contrast_ratio(a: (u8, u8, u8), b: (u8, u8, u8)) -> f64 {
        let (la, lb) = (rel_luminance(a), rel_luminance(b));
        let (hi, lo) = if la >= lb { (la, lb) } else { (lb, la) };
        (hi + 0.05) / (lo + 0.05)
    }

    fn max_channel_delta(a: (u8, u8, u8), b: (u8, u8, u8)) -> u8 {
        a.0.abs_diff(b.0)
            .max(a.1.abs_diff(b.1))
            .max(a.2.abs_diff(b.2))
    }

    #[test]
    fn sidebar_surfaces_opaque_and_hex_parity() -> Result<(), &'static str> {
        for (name, tok, surf_hex) in [
            ("dark", &SIDEBAR_DARK, DARK_PALETTE.surface),
            ("light", &SIDEBAR_LIGHT, LIGHT_PALETTE.surface),
        ] {
            for (field, val) in [
                ("bg", tok.bg),
                ("hover_bg", tok.hover_bg),
                ("active_bg", tok.active_bg),
                ("active_fg", tok.active_fg),
                ("active_icon", tok.active_icon),
                ("indicator", tok.indicator),
                ("text", tok.text),
                ("muted", tok.muted),
                ("focus", tok.focus),
                ("divider", tok.divider),
                ("obsidian_outline", tok.obsidian_outline),
            ] {
                assert_eq!(val[3], 255, "{name}.{field} must be opaque");
            }
            if let Some(bd) = tok.active_border {
                assert_eq!(bd[3], 255, "{name}.active_border must be opaque");
            }
            assert_eq!(
                parse_hex_rgb(tok.active_fg_hex).ok_or("bad active_fg_hex")?,
                rgb_tuple(tok.active_fg)
            );
            assert_eq!(
                parse_hex_rgb(tok.text_hex).ok_or("bad text_hex")?,
                rgb_tuple(tok.text)
            );
            assert_eq!(
                parse_hex_rgb(tok.muted_hex).ok_or("bad muted_hex")?,
                rgb_tuple(tok.muted)
            );
            let surf_rgb = parse_hex_rgb(surf_hex).ok_or("bad surface hex")?;
            let delta = max_channel_delta(rgb_tuple(tok.bg), surf_rgb);
            assert!(delta <= 6, "{name} sidebar bg vs surface delta={delta}");
        }
        assert_eq!(L0_BOTTOM_DARK[3], 255);
        assert_eq!(L0_BOTTOM_LIGHT[3], 255);
        assert_eq!(BOT_BADGE_DARK.bg[3], 255);
        assert_eq!(BOT_BADGE_LIGHT.bg[3], 255);
        assert_eq!(
            parse_hex_rgb(BOT_BADGE_DARK.fg_hex).ok_or("bad bot dark fg")?,
            rgb_tuple(BOT_BADGE_DARK.fg)
        );
        assert_eq!(
            parse_hex_rgb(BOT_BADGE_LIGHT.fg_hex).ok_or("bad bot light fg")?,
            rgb_tuple(BOT_BADGE_LIGHT.fg)
        );
        assert_ne!(SIDEBAR_LIGHT.text_hex, "#007AFF");
        assert_ne!(SIDEBAR_LIGHT.active_fg_hex, "#007AFF");
        assert_ne!(SIDEBAR_LIGHT.muted_hex, "#007AFF");
        Ok(())
    }

    #[test]
    fn wcag_21_contrast_invariants() {
        let d = &SIDEBAR_DARK;
        assert!(contrast_ratio(rgb_tuple(d.text), rgb_tuple(d.bg)) >= 12.0);
        assert!(contrast_ratio(rgb_tuple(d.text), rgb_tuple(d.hover_bg)) >= 9.0);
        assert!(contrast_ratio(rgb_tuple(d.active_fg), rgb_tuple(d.active_bg)) >= 12.0);
        assert!(contrast_ratio(rgb_tuple(d.active_icon), rgb_tuple(d.active_bg)) >= 6.8);
        assert!(contrast_ratio(rgb_tuple(d.indicator), rgb_tuple(d.active_bg)) >= 4.5);
        assert!(contrast_ratio(rgb_tuple(d.muted), rgb_tuple(d.bg)) >= 9.0);
        assert!(contrast_ratio(rgb_tuple(d.focus), rgb_tuple(d.bg)) >= 8.7);
        assert!(contrast_ratio(rgb_tuple(d.focus), rgb_tuple(d.active_bg)) >= 6.4);
        assert!(contrast_ratio(rgb_tuple(d.obsidian_outline), rgb_tuple(d.bg)) >= 4.8);

        let l = &SIDEBAR_LIGHT;
        assert!(contrast_ratio(rgb_tuple(l.text), rgb_tuple(l.bg)) >= 11.3);
        assert!(contrast_ratio(rgb_tuple(l.text), rgb_tuple(l.hover_bg)) >= 10.6);
        assert!(contrast_ratio(rgb_tuple(l.active_fg), rgb_tuple(l.active_bg)) >= 18.0);
        assert!(contrast_ratio(rgb_tuple(l.active_icon), rgb_tuple(l.active_bg)) >= 6.7);
        assert!(contrast_ratio(rgb_tuple(l.indicator), rgb_tuple(l.active_bg)) >= 4.0);
        assert!(contrast_ratio(rgb_tuple(l.muted), rgb_tuple(l.bg)) >= 7.3);
        assert!(contrast_ratio(rgb_tuple(l.focus), rgb_tuple(l.bg)) >= 3.4);
        assert!(contrast_ratio(rgb_tuple(l.obsidian_outline), rgb_tuple(l.bg)) >= 3.1);

        assert!(contrast_ratio(rgb_tuple(BOT_BADGE_DARK.fg), rgb_tuple(BOT_BADGE_DARK.bg)) >= 4.5);
        assert!(
            contrast_ratio(rgb_tuple(BOT_BADGE_LIGHT.fg), rgb_tuple(BOT_BADGE_LIGHT.bg)) >= 4.5
        );
    }

    #[test]
    fn resolve_and_color_helpers_match_theme() {
        assert_eq!(SidebarSurfaceTokens::resolve(true), &SIDEBAR_DARK);
        assert_eq!(SidebarSurfaceTokens::resolve(false), &SIDEBAR_LIGHT);
        assert_eq!(InsetCardTokens::resolve(true), &INSET_CARD_DARK);
        assert_eq!(InsetCardTokens::resolve(false), &INSET_CARD_LIGHT);
        assert_eq!(BotBadgeTokens::resolve(true), &BOT_BADGE_DARK);
        assert_eq!(BotBadgeTokens::resolve(false), &BOT_BADGE_LIGHT);
        assert_eq!(SegTrackTokens::resolve(true), &SEG_TRACK_DARK);
        assert_eq!(SegTrackTokens::resolve(false), &SEG_TRACK_LIGHT);
        assert_eq!(SegThumbTokens::resolve(true), &SEG_THUMB_DARK);
        assert_eq!(SegThumbTokens::resolve(false), &SEG_THUMB_LIGHT);
        assert_eq!(l0_bottom(true), L0_BOTTOM_DARK);
        assert_eq!(l0_bottom(false), L0_BOTTOM_LIGHT);
    }

    // Co-located here to keep render/canvas.rs <= 600 LOC without touching legacy helpers.
    #[test]
    fn window_caption_buttons_draws_only_three_buttons() -> Result<(), &'static str> {
        use super::super::canvas::{draw_window_caption_buttons, ControlState};
        use tiny_skia::Pixmap;

        let rect_has_pixels = |pm: &Pixmap, x0: u32, x1: u32, y0: u32, y1: u32| {
            (y0..y1).any(|y| (x0..x1).any(|x| pm.pixel(x, y).is_some_and(|p| p.alpha() > 0)))
        };
        let states = [
            ControlState::Normal,
            ControlState::Normal,
            ControlState::Hover,
        ];
        let mut pm = Pixmap::new(600, 40).ok_or("Pixmap::new failed")?;
        draw_window_caption_buttons(&mut pm.as_mut(), 600.0, 1.0, &DARK_PALETTE, false, states);
        assert!(rect_has_pixels(&pm, 462, 508, 0, 32));
        assert!(rect_has_pixels(&pm, 508, 554, 0, 32));
        assert!(rect_has_pixels(&pm, 554, 600, 0, 32));
        assert!(!rect_has_pixels(&pm, 0, 462, 0, 40));

        let mut pm_max = Pixmap::new(600, 40).ok_or("Pixmap::new failed")?;
        draw_window_caption_buttons(
            &mut pm_max.as_mut(),
            600.0,
            1.0,
            &DARK_PALETTE,
            true,
            states,
        );
        let max_slice = |p: &Pixmap| -> Vec<u8> {
            (0..32)
                .flat_map(|y| {
                    (508..554).flat_map(move |x| {
                        p.pixel(x, y)
                            .map_or([0; 4], |px| [px.red(), px.green(), px.blue(), px.alpha()])
                    })
                })
                .collect()
        };
        assert_ne!(max_slice(&pm), max_slice(&pm_max));
        Ok(())
    }
}
