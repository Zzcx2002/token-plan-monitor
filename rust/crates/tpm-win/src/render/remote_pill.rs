#![forbid(unsafe_code)]

//! Uniform pure-Chinese indigo `远程` capsule pill (`D-63b`, `§2.2`, `contrast.mjs 6/6 PASS`)
//! shared by Main Window Overview, Dynamic Island, and Desktop Card.

use tiny_skia::PixmapMut;

use crate::main_window::controls::{push_text_centered, HitAction, HitRegion, TextBufItem};
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::render::palette_presets::active_frame_palette;
use crate::state_dashboard::PaletteId;
use crate::win32_sys::dwrite::TextRole;

pub const REMOTE_PILL_LABEL: &str = "远程";
pub const REMOTE_PILL_MAIN_W_DP: f32 = 35.0;
pub const REMOTE_PILL_SURFACE_W_DP: f32 = 34.0;
pub const REMOTE_PILL_MAIN_H_DP: f32 = 16.0;
pub const REMOTE_PILL_SURFACE_H_DP: f32 = 15.0;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RemotePillColors {
    pub fg_hex: &'static str,
    pub bg_hex: &'static str,
    pub border_hex: Option<&'static str>,
}

impl RemotePillColors {
    /// Exact §2.2 contrast-verified colors for Main Window Overview rows.
    pub const fn for_main(is_dark: bool, is_hc: bool) -> Self {
        match (is_dark, is_hc) {
            (false, false) => Self {
                fg_hex: "#3F36B8",
                bg_hex: "#EDEDFD",
                border_hex: None,
            },
            (true, false) => Self {
                fg_hex: "#C7CEFF",
                bg_hex: "#292C4A",
                border_hex: None,
            },
            (false, true) => Self {
                fg_hex: "#2B228F",
                bg_hex: "#EDEDFD",
                border_hex: Some("#5E626E"),
            },
            (true, true) => Self {
                fg_hex: "#D8DEFF",
                bg_hex: "#272B4A",
                border_hex: Some("#8E94A4"),
            },
        }
    }

    /// Exact §2.2 color pair against Dynamic Island outer shell (`#14161B`).
    #[allow(dead_code)]
    pub const fn for_island_shell() -> Self {
        Self {
            fg_hex: "#C7CEFF",
            bg_hex: "#242847",
            border_hex: None,
        }
    }

    /// Exact §2.2 color pair for Dynamic Island rows (`#1D2028`) and Desktop Card chips.
    pub const fn for_island_row_or_card(is_dark: bool, is_hc: bool) -> Self {
        if is_dark {
            Self {
                fg_hex: if is_hc { "#D8DEFF" } else { "#C7CEFF" },
                bg_hex: "#272B4A",
                border_hex: if is_hc { Some("#8E94A4") } else { None },
            }
        } else {
            Self::for_main(false, is_hc)
        }
    }
}

pub fn normalized_remote_host(opt: Option<&str>) -> Option<&str> {
    opt.map(str::trim).filter(|s| !s.is_empty())
}

pub fn remote_host_tooltip_line(host: &str) -> String {
    format!("远程主机：{host}")
}

/// Draw the borderless (or HC `1px`-bordered) indigo `远程` capsule background.
pub fn draw_remote_pill_shape(
    pm: &mut PixmapMut<'_>,
    x_dp: f32,
    y_dp: f32,
    w_dp: f32,
    h_dp: f32,
    colors: RemotePillColors,
    scale: f32,
) {
    let r = h_dp * 0.5 * scale;
    fill_rounded_rect(
        pm,
        x_dp * scale,
        y_dp * scale,
        w_dp * scale,
        h_dp * scale,
        r,
        hex_color(colors.bg_hex, 255),
    );
    if let Some(bhex) = colors.border_hex {
        stroke_rounded_rect(
            pm,
            x_dp * scale,
            y_dp * scale,
            w_dp * scale,
            h_dp * scale,
            r,
            1.0,
            hex_color(bhex, 255),
        );
    }
}

/// Render `35dp x 16dp` indigo `远程` capsule inside Main Window Overview Col 3 and attach
/// a Pass-2 HoverTooltip region `远程主机：<server_name>`. Returns horizontal advance (`39dp`).
#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(crate) fn draw_overview_remote_pill(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    host: &str,
    x_dp: f32,
    y_dp: f32,
    scale: f32,
    is_dark: bool,
) -> f32 {
    let is_hc = active_frame_palette() == PaletteId::Hc;
    let colors = RemotePillColors::for_main(is_dark, is_hc);
    draw_remote_pill_shape(
        pm,
        x_dp,
        y_dp,
        REMOTE_PILL_MAIN_W_DP,
        REMOTE_PILL_MAIN_H_DP,
        colors,
        scale,
    );
    push_text_centered(
        texts,
        REMOTE_PILL_LABEL,
        x_dp,
        y_dp + 1.0,
        REMOTE_PILL_MAIN_W_DP,
        14.0,
        TextRole::BodyBold,
        10.0,
        colors.fg_hex,
    );
    hits.push(HitRegion {
        x: x_dp,
        y: y_dp,
        w: REMOTE_PILL_MAIN_W_DP,
        h: REMOTE_PILL_MAIN_H_DP,
        action: HitAction::None,
        tooltip: Some(vec![remote_host_tooltip_line(host)]),
    });
    REMOTE_PILL_MAIN_W_DP + 4.0
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn remote_pill_colors_match_frozen_section_2_2_spec() {
        assert_eq!(
            RemotePillColors::for_main(false, false),
            RemotePillColors {
                fg_hex: "#3F36B8",
                bg_hex: "#EDEDFD",
                border_hex: None,
            }
        );
        assert_eq!(
            RemotePillColors::for_main(true, false),
            RemotePillColors {
                fg_hex: "#C7CEFF",
                bg_hex: "#292C4A",
                border_hex: None,
            }
        );
        assert_eq!(
            RemotePillColors::for_main(false, true),
            RemotePillColors {
                fg_hex: "#2B228F",
                bg_hex: "#EDEDFD",
                border_hex: Some("#5E626E"),
            }
        );
        assert_eq!(
            RemotePillColors::for_main(true, true),
            RemotePillColors {
                fg_hex: "#D8DEFF",
                bg_hex: "#272B4A",
                border_hex: Some("#8E94A4"),
            }
        );
        assert_eq!(RemotePillColors::for_island_shell().bg_hex, "#242847");
        assert_eq!(
            RemotePillColors::for_island_row_or_card(true, false).bg_hex,
            "#272B4A"
        );
        assert_eq!(
            RemotePillColors::for_island_row_or_card(true, true),
            RemotePillColors {
                fg_hex: "#D8DEFF",
                bg_hex: "#272B4A",
                border_hex: Some("#8E94A4"),
            }
        );
        let tip = remote_host_tooltip_line("MacBook-Air");
        assert_eq!(tip, "远程主机：MacBook-Air");
        assert!(tip.contains('\u{FF1A}') && !tip.contains(':'));
        assert_eq!(normalized_remote_host(Some("  ")), None);
    }
}
