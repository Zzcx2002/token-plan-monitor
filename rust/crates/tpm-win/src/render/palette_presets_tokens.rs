#![forbid(unsafe_code)]

//! Surface, sidebar, border, chart, and heatmap token lookup tables for the
//! 6x2 Wave R11 presets (split from `palette_presets.rs` to stay `<= 600 LOC`).

use crate::render::surface_tokens::{
    SidebarSurfaceTokens, SoftMainTokens, L0_BOTTOM_DARK, L0_BOTTOM_LIGHT, SIDEBAR_DARK,
    SIDEBAR_LIGHT, SOFT_MAIN_DARK, SOFT_MAIN_LIGHT,
};
use crate::state_dashboard::PaletteId;

const SIDEBAR_LIGHT_PRESETS: [SidebarSurfaceTokens; 6] = [
    SIDEBAR_LIGHT,
    SidebarSurfaceTokens {
        bg: [0xEC, 0xEE, 0xF2, 255],
        hover_bg: [0xE3, 0xE7, 0xEE, 255],
        active_bg: [0xFF, 0xFF, 0xFF, 255],
        active_border: Some([15, 23, 42, 23]),
        active_fg: [0x17, 0x1A, 0x21, 255],
        active_fg_hex: "#171A21",
        active_icon: [0x43, 0x4A, 0x57, 255],
        indicator: [0x5E, 0x66, 0x75, 255],
        text: [0x2C, 0x30, 0x3A, 255],
        text_hex: "#2C303A",
        muted: [0x5A, 0x62, 0x72, 255],
        muted_hex: "#5A6272",
        focus: [0x5E, 0x66, 0x75, 255],
        divider: [15, 23, 42, 15],
    },
    SidebarSurfaceTokens {
        bg: [0xEC, 0xEC, 0xF3, 255],
        hover_bg: [0xE2, 0xE2, 0xEE, 255],
        active_bg: [0xFF, 0xFF, 0xFF, 255],
        active_border: Some([23, 24, 36, 20]),
        active_fg: [0x17, 0x18, 0x24, 255],
        active_fg_hex: "#171824",
        active_icon: [0x46, 0x42, 0xB8, 255],
        indicator: [0x58, 0x56, 0xD6, 255],
        text: [0x2B, 0x2D, 0x40, 255],
        text_hex: "#2B2D40",
        muted: [0x5B, 0x5D, 0x72, 255],
        muted_hex: "#5B5D72",
        focus: [0x58, 0x56, 0xD6, 255],
        divider: [23, 24, 36, 15],
    },
    SidebarSurfaceTokens {
        bg: [0xE8, 0xEF, 0xED, 255],
        hover_bg: [0xDC, 0xE7, 0xE4, 255],
        active_bg: [0xFF, 0xFF, 0xFF, 255],
        active_border: Some([21, 29, 28, 20]),
        active_fg: [0x15, 0x1D, 0x1C, 255],
        active_fg_hex: "#151D1C",
        active_icon: [0x0B, 0x6E, 0x65, 255],
        indicator: [0x0D, 0x94, 0x88, 255],
        text: [0x28, 0x38, 0x36, 255],
        text_hex: "#283836",
        muted: [0x52, 0x66, 0x63, 255],
        muted_hex: "#526663",
        focus: [0x0D, 0x94, 0x88, 255],
        divider: [21, 29, 28, 15],
    },
    SidebarSurfaceTokens {
        bg: [0xED, 0xE8, 0xDF, 255],
        hover_bg: [0xE3, 0xDC, 0xD0, 255],
        active_bg: [0xFC, 0xFB, 0xF8, 255],
        active_border: Some([31, 27, 22, 23]),
        active_fg: [0x1F, 0x1B, 0x16, 255],
        active_fg_hex: "#1F1B16",
        active_icon: [0x22, 0x55, 0x48, 255],
        indicator: [0x2E, 0x6F, 0x5E, 255],
        text: [0x3A, 0x33, 0x2B, 255],
        text_hex: "#3A332B",
        muted: [0x63, 0x5B, 0x50, 255],
        muted_hex: "#635B50",
        focus: [0x2E, 0x6F, 0x5E, 255],
        divider: [31, 27, 22, 15],
    },
    SidebarSurfaceTokens {
        bg: [0xE0, 0xE0, 0xE6, 255],
        hover_bg: [0xD2, 0xD4, 0xDC, 255],
        active_bg: [0xFF, 0xFF, 0xFF, 255],
        active_border: Some([0, 0, 0, 71]),
        active_fg: [0x00, 0x00, 0x00, 255],
        active_fg_hex: "#000000",
        active_icon: [0x08, 0x3E, 0xA0, 255],
        indicator: [0x08, 0x3E, 0xA0, 255],
        text: [0x00, 0x00, 0x00, 255],
        text_hex: "#000000",
        muted: [0x35, 0x38, 0x40, 255],
        muted_hex: "#353840",
        focus: [0x08, 0x3E, 0xA0, 255],
        divider: [0, 0, 0, 46],
    },
];

const SIDEBAR_DARK_PRESETS: [SidebarSurfaceTokens; 6] = [
    SIDEBAR_DARK,
    SidebarSurfaceTokens {
        bg: [0x18, 0x19, 0x1D, 255],
        hover_bg: [0x2F, 0x30, 0x36, 255],
        active_bg: [0x2A, 0x2E, 0x36, 255],
        active_border: None,
        active_fg: [0xF2, 0xF4, 0xF8, 255],
        active_fg_hex: "#F2F4F8",
        active_icon: [0xC5, 0xCB, 0xD6, 255],
        indicator: [0x9B, 0xA3, 0xB4, 255],
        text: [0xD5, 0xD9, 0xE2, 255],
        text_hex: "#D5D9E2",
        muted: [0x9B, 0xA3, 0xB4, 255],
        muted_hex: "#9BA3B4",
        focus: [0xC5, 0xCB, 0xD6, 255],
        divider: [255, 255, 255, 15],
    },
    SidebarSurfaceTokens {
        bg: [0x16, 0x17, 0x1E, 255],
        hover_bg: [0x26, 0x28, 0x35, 255],
        active_bg: [0x2A, 0x2D, 0x45, 255],
        active_border: None,
        active_fg: [0xF2, 0xF3, 0xFA, 255],
        active_fg_hex: "#F2F3FA",
        active_icon: [0xA5, 0xB4, 0xFC, 255],
        indicator: [0x81, 0x8C, 0xF8, 255],
        text: [0xD2, 0xD5, 0xE6, 255],
        text_hex: "#D2D5E6",
        muted: [0x9F, 0xA3, 0xB8, 255],
        muted_hex: "#9FA3B8",
        focus: [0xA5, 0xB4, 0xFC, 255],
        divider: [255, 255, 255, 15],
    },
    SidebarSurfaceTokens {
        bg: [0x15, 0x19, 0x19, 255],
        hover_bg: [0x22, 0x2A, 0x2A, 255],
        active_bg: [0x1E, 0x36, 0x34, 255],
        active_border: None,
        active_fg: [0xF0, 0xF6, 0xF5, 255],
        active_fg_hex: "#F0F6F5",
        active_icon: [0x5E, 0xEA, 0xD4, 255],
        indicator: [0x2D, 0xD4, 0xBF, 255],
        text: [0xCB, 0xDA, 0xD8, 255],
        text_hex: "#CBDAD8",
        muted: [0x97, 0xAB, 0xA8, 255],
        muted_hex: "#97ABA8",
        focus: [0x5E, 0xEA, 0xD4, 255],
        divider: [255, 255, 255, 15],
    },
    SidebarSurfaceTokens {
        bg: [0x16, 0x14, 0x12, 255],
        hover_bg: [0x27, 0x24, 0x21, 255],
        active_bg: [0x24, 0x35, 0x2F, 255],
        active_border: None,
        active_fg: [0xF6, 0xF3, 0xEE, 255],
        active_fg_hex: "#F6F3EE",
        active_icon: [0x7E, 0xD3, 0xBA, 255],
        indicator: [0x58, 0xB8, 0x9C, 255],
        text: [0xDC, 0xD5, 0xCB, 255],
        text_hex: "#DCD5CB",
        muted: [0xAB, 0xA3, 0x98, 255],
        muted_hex: "#ABA398",
        focus: [0x7E, 0xD3, 0xBA, 255],
        divider: [255, 255, 255, 15],
    },
    SidebarSurfaceTokens {
        bg: [0x0E, 0x0E, 0x10, 255],
        hover_bg: [0x22, 0x24, 0x2B, 255],
        active_bg: [0x1E, 0x1F, 0x24, 255],
        active_border: Some([255, 255, 255, 71]),
        active_fg: [0xFF, 0xFF, 0xFF, 255],
        active_fg_hex: "#FFFFFF",
        active_icon: [0x8C, 0xD0, 0xFF, 255],
        indicator: [0x78, 0xC8, 0xFF, 255],
        text: [0xFF, 0xFF, 0xFF, 255],
        text_hex: "#FFFFFF",
        muted: [0xCB, 0xD2, 0xDF, 255],
        muted_hex: "#CBD2DF",
        focus: [0x78, 0xC8, 0xFF, 255],
        divider: [255, 255, 255, 46],
    },
];

const SOFT_LIGHT_PRESETS: [SoftMainTokens; 6] = [
    SOFT_MAIN_LIGHT,
    SoftMainTokens {
        border: [15, 23, 42, 23],
        sec_btn_border: [15, 23, 42, 23],
        hairline_section: [15, 23, 42, 15],
        card_well_bg: [0xF4, 0xF5, 0xF7, 255],
        selected_acc_bg: [0xEE, 0xF0, 0xF4, 255],
        selected_acc_border: [94, 102, 117, 115],
        focus_ring: [0x5E, 0x66, 0x75, 255],
        ..SOFT_MAIN_LIGHT
    },
    SoftMainTokens {
        border: [23, 24, 36, 20],
        sec_btn_border: [23, 24, 36, 20],
        hairline_section: [23, 24, 36, 15],
        card_well_bg: [0xF5, 0xF5, 0xFA, 255],
        selected_acc_bg: [0xEF, 0xEF, 0xFC, 255],
        selected_acc_border: [88, 86, 214, 115],
        focus_ring: [0x58, 0x56, 0xD6, 255],
        ..SOFT_MAIN_LIGHT
    },
    SoftMainTokens {
        border: [21, 29, 28, 20],
        sec_btn_border: [21, 29, 28, 20],
        hairline_section: [21, 29, 28, 15],
        card_well_bg: [0xF2, 0xF7, 0xF6, 255],
        selected_acc_bg: [0xE7, 0xF5, 0xF3, 255],
        selected_acc_border: [13, 148, 136, 115],
        focus_ring: [0x0D, 0x94, 0x88, 255],
        ..SOFT_MAIN_LIGHT
    },
    SoftMainTokens {
        border: [31, 27, 22, 23],
        sec_btn_border: [31, 27, 22, 23],
        hairline_section: [31, 27, 22, 15],
        card_well_bg: [0xF2, 0xED, 0xE4, 255],
        selected_acc_bg: [0xE9, 0xF1, 0xEE, 255],
        selected_acc_border: [46, 111, 94, 115],
        focus_ring: [0x2E, 0x6F, 0x5E, 255],
        seg_thumb_bg: [0xFC, 0xFB, 0xF8, 255],
        ..SOFT_MAIN_LIGHT
    },
    SoftMainTokens {
        field_outline: [0x4A, 0x4E, 0x58, 255],
        border: [0, 0, 0, 71],
        sec_btn_border: [0, 0, 0, 71],
        hairline_section: [0, 0, 0, 46],
        hairline_card: [0, 0, 0, 46],
        card_well_bg: [0xF0, 0xF1, 0xF5, 255],
        selected_acc_bg: [0xE5, 0xED, 0xFC, 255],
        selected_acc_border: [8, 62, 160, 180],
        focus_ring: [0x08, 0x3E, 0xA0, 255],
        card_border_top: [0, 0, 0, 56],
        card_border_bottom: [0, 0, 0, 71],
        ..SOFT_MAIN_LIGHT
    },
];

const SOFT_DARK_PRESETS: [SoftMainTokens; 6] = [
    SOFT_MAIN_DARK,
    SoftMainTokens {
        selected_acc_bg: [0x2B, 0x2F, 0x38, 255],
        selected_acc_border: [155, 163, 180, 115],
        focus_ring: [0xC5, 0xCB, 0xD6, 255],
        ..SOFT_MAIN_DARK
    },
    SoftMainTokens {
        card_well_bg: [0x1E, 0x1F, 0x2A, 255],
        selected_acc_bg: [0x2A, 0x2C, 0x46, 255],
        selected_acc_border: [129, 140, 248, 120],
        focus_ring: [0xA5, 0xB4, 0xFC, 255],
        ..SOFT_MAIN_DARK
    },
    SoftMainTokens {
        card_well_bg: [0x1C, 0x23, 0x23, 255],
        selected_acc_bg: [0x1C, 0x35, 0x33, 255],
        selected_acc_border: [45, 212, 191, 115],
        focus_ring: [0x5E, 0xEA, 0xD4, 255],
        ..SOFT_MAIN_DARK
    },
    SoftMainTokens {
        card_well_bg: [0x1E, 0x1C, 0x19, 255],
        selected_acc_bg: [0x22, 0x33, 0x2E, 255],
        selected_acc_border: [88, 184, 156, 115],
        focus_ring: [0x7E, 0xD3, 0xBA, 255],
        ..SOFT_MAIN_DARK
    },
    SoftMainTokens {
        field_outline: [0x8C, 0x93, 0xA3, 255],
        border: [255, 255, 255, 71],
        sec_btn_border: [255, 255, 255, 71],
        hairline_section: [255, 255, 255, 46],
        hairline_card: [255, 255, 255, 46],
        card_well_bg: [0x17, 0x18, 0x1D, 255],
        selected_acc_bg: [0x18, 0x2F, 0x4A, 255],
        selected_acc_border: [120, 200, 255, 190],
        focus_ring: [0x78, 0xC8, 0xFF, 255],
        card_border_top: [255, 255, 255, 64],
        card_border_bottom: [255, 255, 255, 46],
        ..SOFT_MAIN_DARK
    },
];

const L0_BOT_LIGHT: [[u8; 4]; 6] = [
    L0_BOTTOM_LIGHT,
    [0xEC, 0xEE, 0xF2, 255],
    [0xEC, 0xEC, 0xF3, 255],
    [0xE8, 0xEF, 0xED, 255],
    [0xED, 0xE8, 0xDF, 255],
    [0xE0, 0xE0, 0xE6, 255],
];
const L0_BOT_DARK: [[u8; 4]; 6] = [
    L0_BOTTOM_DARK,
    [0x16, 0x16, 0x18, 255],
    [0x14, 0x15, 0x1C, 255],
    [0x13, 0x18, 0x18, 255],
    [0x15, 0x13, 0x11, 255],
    [0x0E, 0x0E, 0x10, 255],
];
const CARD_BORDER_LIGHT: [(u8, u8, u8); 6] = [
    (0xDC, 0xE0, 0xE7),
    (0xDA, 0xDE, 0xE4),
    (0xDB, 0xDB, 0xE8),
    (0xD5, 0xE0, 0xDD),
    (0xDF, 0xD8, 0xCC),
    (0x8C, 0x8F, 0x99),
];
const CARD_BORDER_DARK: [(u8, u8, u8); 6] = [
    (0x2B, 0x2D, 0x34),
    (0x2B, 0x2D, 0x34),
    (0x2C, 0x2E, 0x3C),
    (0x27, 0x33, 0x32),
    (0x33, 0x2F, 0x2A),
    (0x5B, 0x5D, 0x64),
];
const SOFT_TINT_LIGHT: [[u8; 4]; 6] = [
    [0, 122, 255, 28],
    [94, 102, 117, 31],
    [88, 86, 214, 28],
    [13, 148, 136, 28],
    [46, 111, 94, 31],
    [8, 62, 160, 36],
];
const SOFT_TINT_DARK: [[u8; 4]; 6] = [
    [96, 165, 250, 41],
    [155, 163, 180, 41],
    [129, 140, 248, 46],
    [45, 212, 191, 41],
    [88, 184, 156, 43],
    [120, 200, 255, 56],
];
const CHART_LIGHT: [[&str; 5]; 6] = [
    ["#007AFF", "#34AADC", "#5AC8FA", "#7E92B8", "#B5C4DC"],
    ["#434A57", "#6E7787", "#94A0B3", "#B4BDCC", "#D2D7E0"],
    ["#5856D6", "#7B79E8", "#A5A3F5", "#8A8FAF", "#C5C8DC"],
    ["#0D9488", "#14B8A6", "#5EEAD4", "#6E9893", "#B6D2CF"],
    ["#2E6F5E", "#508F7D", "#82B5A5", "#A59B8C", "#D2C9BC"],
    ["#1E6EF4", "#007EAE", "#4A5568", "#6C7484", "#9AA2B1"],
];
const CHART_DARK: [[&str; 5]; 6] = [
    ["#60A5FA", "#38BDF8", "#7DD3FC", "#64748B", "#475569"],
    ["#C5CBD6", "#9BA3B4", "#757E91", "#586071", "#424856"],
    ["#818CF8", "#6366F1", "#A5B4FC", "#64698A", "#454965"],
    ["#2DD4BF", "#14B8A6", "#99F6E4", "#527975", "#3A5452"],
    ["#58B89C", "#3D947B", "#9BE0CB", "#7E756A", "#554E46"],
    ["#5CB8FF", "#3BDDEC", "#93C5FD", "#94A3B8", "#64748B"],
];
const HM_LIGHT: [[&str; 5]; 6] = [
    ["#E8EBF0", "#CFE4FF", "#8CC0FF", "#3D94F7", "#0055C4"],
    ["#E9EBEF", "#D5D9E2", "#ABB3C2", "#757F92", "#434A57"],
    ["#ECECF4", "#D6D5FB", "#ABA8F7", "#7471E3", "#4642B8"],
    ["#E6EFED", "#CCFBF1", "#5EEAD4", "#14B8A6", "#0B6E65"],
    ["#ECE6DC", "#CEE3DC", "#8CC0B0", "#468976", "#225548"],
    ["#E2E4EB", "#BFD7FF", "#6AA3FF", "#1E6EF4", "#083EA0"],
];
const HM_DARK: [[&str; 5]; 6] = [
    ["#2E313A", "#1E3A5F", "#2563EB", "#60A5FA", "#93C5FD"],
    ["#2E313A", "#3E434E", "#636B7C", "#9BA3B4", "#D3D8E2"],
    ["#2E3040", "#3730A3", "#4F46E5", "#818CF8", "#C7D2FE"],
    ["#283434", "#115E59", "#0D9488", "#2DD4BF", "#99F6E4"],
    ["#2E2A26", "#214A3E", "#2E6F5E", "#58B89C", "#9BE0CB"],
    ["#282A33", "#1A4D8A", "#2B7DE9", "#5CB8FF", "#A8DBFF"],
];

pub const fn resolve_sidebar_tokens(is_dark: bool, id: PaletteId) -> &'static SidebarSurfaceTokens {
    let i = id.index();
    if is_dark {
        &SIDEBAR_DARK_PRESETS[i]
    } else {
        &SIDEBAR_LIGHT_PRESETS[i]
    }
}
pub const fn resolve_soft_main_tokens(is_dark: bool, id: PaletteId) -> &'static SoftMainTokens {
    let i = id.index();
    if is_dark {
        &SOFT_DARK_PRESETS[i]
    } else {
        &SOFT_LIGHT_PRESETS[i]
    }
}
pub const fn resolve_l0_bottom(is_dark: bool, id: PaletteId) -> [u8; 4] {
    let i = id.index();
    if is_dark {
        L0_BOT_DARK[i]
    } else {
        L0_BOT_LIGHT[i]
    }
}
pub const fn resolve_card_outer_border_rgb(is_dark: bool, id: PaletteId) -> (u8, u8, u8) {
    let i = id.index();
    if is_dark {
        CARD_BORDER_DARK[i]
    } else {
        CARD_BORDER_LIGHT[i]
    }
}
#[allow(dead_code)] // Wired in Wave R11 Stage 2
pub const fn resolve_chart_colors(is_dark: bool, id: PaletteId) -> [&'static str; 5] {
    let i = id.index();
    if is_dark {
        CHART_DARK[i]
    } else {
        CHART_LIGHT[i]
    }
}
#[allow(dead_code)] // Wired in Wave R11 Stage 2
pub const fn resolve_heatmap_colors(is_dark: bool, id: PaletteId) -> [&'static str; 5] {
    let i = id.index();
    if is_dark {
        HM_DARK[i]
    } else {
        HM_LIGHT[i]
    }
}
#[allow(dead_code)] // Wired in Wave R11 Stage 2
pub const fn resolve_soft_tint(is_dark: bool, id: PaletteId) -> [u8; 4] {
    let i = id.index();
    if is_dark {
        SOFT_TINT_DARK[i]
    } else {
        SOFT_TINT_LIGHT[i]
    }
}
