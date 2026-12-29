#![forbid(unsafe_code)]

//! Wave R11 6x2 zero-heap `const` Apple HIG palette presets (`D-55b`).
//! `PaletteId::Blue` directly reuses `&LIGHT_PALETTE` / `&DARK_PALETTE` and
//! existing surface tokens verbatim; `SemanticPalette.name` is strictly
//! `"light"` or `"dark"` across all 12 entries; alert semantic RGBs stay constant.

use std::cell::Cell;

use tpm_core::presentation::{SemanticPalette, DARK_PALETTE, LIGHT_PALETTE};

use crate::state::ViewState;
use crate::state_dashboard::PaletteId;

#[path = "palette_presets_tokens.rs"]
mod tokens;

pub use self::tokens::{
    resolve_card_outer_border_rgb, resolve_l0_bottom, resolve_sidebar_tokens,
    resolve_soft_main_tokens,
};
#[allow(unused_imports)] // Wired in Wave R11 Stage 2
pub use self::tokens::{resolve_chart_colors, resolve_heatmap_colors, resolve_soft_tint};

thread_local! {
    static ACTIVE_PALETTE_ID: Cell<PaletteId> = const { Cell::new(PaletteId::Blue) };
}

pub(crate) struct PaletteFrameGuard(PaletteId);
impl PaletteFrameGuard {
    pub(crate) fn enter(id: PaletteId) -> Self {
        Self(ACTIVE_PALETTE_ID.with(|c| c.replace(id)))
    }
}
impl Drop for PaletteFrameGuard {
    fn drop(&mut self) {
        ACTIVE_PALETTE_ID.with(|c| c.set(self.0));
    }
}

pub(crate) fn active_frame_palette() -> PaletteId {
    ACTIVE_PALETTE_ID.with(Cell::get)
}

pub fn palette_id_for_state(state: &ViewState) -> PaletteId {
    state
        .m3
        .as_ref()
        .map(|m| m.dashboard.ui_prefs.palette)
        .unwrap_or(PaletteId::Blue)
}

#[allow(dead_code)] // Wired in Wave R11 Stage 2
pub fn resolve_palette_for_state(state: &ViewState) -> &'static SemanticPalette {
    resolve_palette_preset(state.effective_is_dark(), palette_id_for_state(state))
}

const GRAPHITE_LIGHT: SemanticPalette = SemanticPalette {
    surface: "#F2F2F5",
    card: "#FFFFFF",
    card_elevated: "#FFFFFF",
    card_top: "#FFFFFF",
    card_bottom: "#F4F5F7",
    well_inset: "#F4F5F7",
    field: "#F4F5F7",
    hud_slot_active: "#ECEEF2",
    text: "#171A21",
    text_secondary: "#2C303A",
    muted: "#5A6272",
    text_tertiary: "#5A6272",
    accent: "#5E6675",
    accent_active: "#434A57",
    accent_start: "#7A8496",
    accent_link: "#434A57",
    focus: "#5E6675",
    button_top: "#434A57",
    button_hover: "#3A404B",
    button_bottom: "#434A57",
    button_pressed: "#333842",
    button_text: "#FFFFFF",
    ..LIGHT_PALETTE
};
const INDIGO_LIGHT: SemanticPalette = SemanticPalette {
    surface: "#F3F3F8",
    card: "#FFFFFF",
    card_elevated: "#FFFFFF",
    card_top: "#FFFFFF",
    card_bottom: "#F5F5FA",
    well_inset: "#F5F5FA",
    field: "#F5F5FA",
    hud_slot_active: "#ECECF8",
    text: "#171824",
    text_secondary: "#2B2D40",
    muted: "#5B5D72",
    text_tertiary: "#5B5D72",
    accent: "#5856D6",
    accent_active: "#4642B8",
    accent_start: "#7B79E8",
    accent_link: "#4642B8",
    focus: "#5856D6",
    button_top: "#4642B8",
    button_hover: "#3E3AA6",
    button_bottom: "#4642B8",
    button_pressed: "#353291",
    button_text: "#FFFFFF",
    ..LIGHT_PALETTE
};
const TEAL_LIGHT: SemanticPalette = SemanticPalette {
    surface: "#F1F5F4",
    card: "#FFFFFF",
    card_elevated: "#FFFFFF",
    card_top: "#FFFFFF",
    card_bottom: "#F2F7F6",
    well_inset: "#F2F7F6",
    field: "#F2F7F6",
    hud_slot_active: "#E6F2F0",
    text: "#151D1C",
    text_secondary: "#283836",
    muted: "#526663",
    text_tertiary: "#526663",
    accent: "#0D9488",
    accent_active: "#0B6E65",
    accent_start: "#14B8A6",
    accent_link: "#0B6E65",
    focus: "#0D9488",
    // Locked WCAG errata: btn_fill = #0B6E65 + #FFFFFF (6.12:1 AA).
    button_top: "#0B6E65",
    button_hover: "#095E56",
    button_bottom: "#0B6E65",
    button_pressed: "#084E48",
    button_text: "#FFFFFF",
    ..LIGHT_PALETTE
};
const WARM_LIGHT: SemanticPalette = SemanticPalette {
    surface: "#F5F2EB",
    card: "#FCFBF8",
    card_elevated: "#FCFBF8",
    card_top: "#FCFBF8",
    card_bottom: "#F2EDE4",
    well_inset: "#F2EDE4",
    field: "#F2EDE4",
    hud_slot_active: "#EAE5DA",
    text: "#1F1B16",
    text_secondary: "#3A332B",
    muted: "#635B50",
    text_tertiary: "#635B50",
    accent: "#2E6F5E",
    accent_active: "#225548",
    accent_start: "#508F7D",
    accent_link: "#225548",
    focus: "#2E6F5E",
    button_top: "#225548",
    button_hover: "#1C473C",
    button_bottom: "#225548",
    button_pressed: "#173A31",
    button_text: "#FFFFFF",
    ..LIGHT_PALETTE
};
const HC_LIGHT: SemanticPalette = SemanticPalette {
    surface: "#EBEBF0",
    card: "#FFFFFF",
    card_elevated: "#FFFFFF",
    card_top: "#FFFFFF",
    card_bottom: "#FFFFFF",
    well_inset: "#F0F1F5",
    field: "#F0F1F5",
    hud_slot_active: "#E0E8F8",
    border: "#B8B8BF",
    border_subtle: "#C8C8CE",
    seam: "#C8C8CE",
    field_outline: "#4A4E58",
    text: "#000000",
    text_secondary: "#11141B",
    muted: "#353840",
    text_tertiary: "#353840",
    // Locked WCAG AAA errata: acc = link = btn_fill = #083EA0, sub = #353840.
    accent: "#083EA0",
    accent_active: "#062F7A",
    accent_start: "#1E6EF4",
    accent_link: "#083EA0",
    focus: "#083EA0",
    button_top: "#083EA0",
    button_hover: "#063282",
    button_bottom: "#083EA0",
    button_pressed: "#052768",
    button_text: "#FFFFFF",
    ..LIGHT_PALETTE
};

const GRAPHITE_DARK: SemanticPalette = SemanticPalette {
    surface: "#1C1C1E",
    card: "#25262B",
    card_elevated: "#2C2E36",
    card_top: "#2A2B30",
    card_bottom: "#24252A",
    well_inset: "#1F2229",
    field: "#1F2229",
    hud_slot_active: "#2D313B",
    text: "#F2F4F8",
    text_secondary: "#D5D9E2",
    muted: "#9BA3B4",
    text_tertiary: "#9BA3B4",
    accent: "#9BA3B4",
    accent_active: "#C5CBD6",
    accent_start: "#C5CBD6",
    accent_link: "#C5CBD6",
    focus: "#C5CBD6",
    button_top: "#9BA3B4",
    button_hover: "#B1B8C7",
    button_bottom: "#9BA3B4",
    button_pressed: "#8790A3",
    button_text: "#11141B",
    ..DARK_PALETTE
};
const INDIGO_DARK: SemanticPalette = SemanticPalette {
    surface: "#1A1B23",
    card: "#242530",
    card_elevated: "#2B2D3A",
    card_top: "#282A36",
    card_bottom: "#21222D",
    well_inset: "#1E1F2A",
    field: "#1E1F2A",
    hud_slot_active: "#2A2D45",
    text: "#F2F3FA",
    text_secondary: "#D2D5E6",
    muted: "#9FA3B8",
    text_tertiary: "#9FA3B8",
    accent: "#818CF8",
    accent_active: "#6366F1",
    accent_start: "#A5B4FC",
    accent_link: "#A5B4FC",
    focus: "#A5B4FC",
    button_top: "#818CF8",
    button_hover: "#949EFA",
    button_bottom: "#818CF8",
    button_pressed: "#6F7BF5",
    button_text: "#11141B",
    ..DARK_PALETTE
};
const TEAL_DARK: SemanticPalette = SemanticPalette {
    surface: "#191E1E",
    card: "#222929",
    card_elevated: "#293232",
    card_top: "#262E2E",
    card_bottom: "#202626",
    well_inset: "#1C2323",
    field: "#1C2323",
    hud_slot_active: "#1E3634",
    text: "#F0F6F5",
    text_secondary: "#CBDAD8",
    muted: "#97ABA8",
    text_tertiary: "#97ABA8",
    accent: "#2DD4BF",
    accent_active: "#14B8A6",
    accent_start: "#5EEAD4",
    accent_link: "#5EEAD4",
    focus: "#5EEAD4",
    button_top: "#2DD4BF",
    button_hover: "#4DE0CE",
    button_bottom: "#2DD4BF",
    button_pressed: "#1CC0AB",
    button_text: "#0F1616",
    ..DARK_PALETTE
};
const WARM_DARK: SemanticPalette = SemanticPalette {
    surface: "#1B1917",
    card: "#25221F",
    card_elevated: "#2D2926",
    card_top: "#292622",
    card_bottom: "#221F1C",
    well_inset: "#1E1C19",
    field: "#1E1C19",
    hud_slot_active: "#24352F",
    text: "#F6F3EE",
    text_secondary: "#DCD5CB",
    muted: "#ABA398",
    text_tertiary: "#ABA398",
    accent: "#58B89C",
    accent_active: "#3D947B",
    accent_start: "#7ED3BA",
    accent_link: "#7ED3BA",
    focus: "#7ED3BA",
    button_top: "#58B89C",
    button_hover: "#70C4AB",
    button_bottom: "#58B89C",
    button_pressed: "#49A68B",
    button_text: "#131210",
    ..DARK_PALETTE
};
const HC_DARK: SemanticPalette = SemanticPalette {
    surface: "#141416",
    card: "#1E1F24",
    card_elevated: "#26282E",
    card_top: "#1E1F24",
    card_bottom: "#1E1F24",
    well_inset: "#17181D",
    field: "#17181D",
    hud_slot_active: "#1A2F4A",
    border: "#5B5D64",
    border_subtle: "#42444B",
    seam: "#42444B",
    field_outline: "#8C93A3",
    text: "#FFFFFF",
    text_secondary: "#E5E8F0",
    muted: "#CBD2DF",
    text_tertiary: "#CBD2DF",
    // Locked WCAG AAA errata: acc = btn_fill = #78C8FF + btn_tx = #000000 (11.50:1 AAA).
    accent: "#78C8FF",
    accent_active: "#5CB8FF",
    accent_start: "#8CD0FF",
    accent_link: "#8CD0FF",
    focus: "#78C8FF",
    button_top: "#78C8FF",
    button_hover: "#94D4FF",
    button_bottom: "#78C8FF",
    button_pressed: "#5CB8FF",
    button_text: "#000000",
    ..DARK_PALETTE
};

const LIGHT_PRESETS: [&SemanticPalette; 6] = [
    &LIGHT_PALETTE,
    &GRAPHITE_LIGHT,
    &INDIGO_LIGHT,
    &TEAL_LIGHT,
    &WARM_LIGHT,
    &HC_LIGHT,
];
const DARK_PRESETS: [&SemanticPalette; 6] = [
    &DARK_PALETTE,
    &GRAPHITE_DARK,
    &INDIGO_DARK,
    &TEAL_DARK,
    &WARM_DARK,
    &HC_DARK,
];

pub const fn resolve_palette_preset(is_dark: bool, id: PaletteId) -> &'static SemanticPalette {
    let i = id.index();
    if is_dark {
        DARK_PRESETS[i]
    } else {
        LIGHT_PRESETS[i]
    }
}

#[cfg(test)]
#[path = "palette_presets_tests.rs"]
mod tests;
