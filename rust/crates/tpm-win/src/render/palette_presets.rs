#![forbid(unsafe_code)]

//! Wave R12A 6x2 zero-heap `const` Apple HIG palette presets (`D-60b`, §3.2).
//! `SemanticPalette.name` stays strictly `"light"` or `"dark"` across all 12 entries.

use std::cell::Cell;
use std::sync::atomic::{AtomicBool, Ordering};

use tpm_core::presentation::SemanticPalette;

use crate::state::ViewState;
use crate::state_dashboard::PaletteId;

#[path = "palette_presets_data.rs"]
mod data;
#[path = "palette_presets_data_dark.rs"]
mod data_dark;
#[path = "palette_presets_tokens.rs"]
mod tokens;

pub use self::tokens::{
    resolve_card_outer_border_rgb, resolve_chart_colors, resolve_disabled_primary_btn_colors,
    resolve_heatmap_colors, resolve_l0_bottom, resolve_quota_window_color, resolve_sidebar_tokens,
    resolve_soft_main_tokens, resolve_soft_tint, resolve_tier_badge_colors,
    resolve_token_trend_colors,
};

static OS_HIGH_CONTRAST: AtomicBool = AtomicBool::new(false);
static OS_REDUCE_TRANSPARENCY: AtomicBool = AtomicBool::new(false);

pub fn set_os_accessibility(high_contrast: bool, reduce_transparency: bool) {
    OS_HIGH_CONTRAST.store(high_contrast, Ordering::Relaxed);
    OS_REDUCE_TRANSPARENCY.store(reduce_transparency, Ordering::Relaxed);
}

pub fn os_high_contrast() -> bool {
    OS_HIGH_CONTRAST.load(Ordering::Relaxed)
}

#[allow(dead_code)]
pub fn os_reduce_transparency() -> bool {
    OS_REDUCE_TRANSPARENCY.load(Ordering::Relaxed)
}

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
    if os_high_contrast() {
        return PaletteId::Hc;
    }
    ACTIVE_PALETTE_ID.with(Cell::get)
}

pub fn palette_id_for_state(state: &ViewState) -> PaletteId {
    if os_high_contrast() {
        return PaletteId::Hc;
    }
    state
        .m3
        .as_ref()
        .map(|m| m.dashboard.ui_prefs.palette)
        .unwrap_or(PaletteId::Blue)
}

#[allow(dead_code)]
pub fn resolve_palette_for_state(state: &ViewState) -> &'static SemanticPalette {
    resolve_palette_preset(state.effective_is_dark(), palette_id_for_state(state))
}

const LIGHT_PRESETS: [&SemanticPalette; 6] = [
    &data::BLUE_LIGHT,
    &data::GRAPHITE_LIGHT,
    &data::INDIGO_LIGHT,
    &data::TEAL_LIGHT,
    &data::WARM_LIGHT,
    &data::HC_LIGHT,
];
const DARK_PRESETS: [&SemanticPalette; 6] = [
    &data_dark::BLUE_DARK,
    &data_dark::GRAPHITE_DARK,
    &data_dark::INDIGO_DARK,
    &data_dark::TEAL_DARK,
    &data_dark::WARM_DARK,
    &data_dark::HC_DARK,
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
