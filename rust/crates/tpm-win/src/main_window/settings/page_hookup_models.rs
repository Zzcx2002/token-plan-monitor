#![forbid(unsafe_code)]

//! Clickable fetched-model suggestion chips for Settings Page 5 (`Agent 接入`).

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{draw_action_button, HitAction, HitRegion, TextBufItem};
use crate::main_window::settings::SettingsState;

pub(super) fn fetched_model_chips_height(models: &[String]) -> f32 {
    if models.is_empty() {
        return 0.0;
    }
    let show_n = models.len().min(9);
    let rows = show_n.div_ceil(3) as f32;
    rows * 26.0 + 4.0
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_fetched_model_chips(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    st: &SettingsState,
    ix: f32,
    fy: f32,
    iw: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let h = fetched_model_chips_height(&st.hookup_fetched_models);
    if h <= 0.0 {
        return 0.0;
    }
    let chip_w = ((iw - 12.0) / 3.0).max(72.0);
    for (i, m) in st.hookup_fetched_models.iter().take(9).enumerate() {
        let cx = ix + (i % 3) as f32 * (chip_w + 6.0);
        let cy = fy + (i / 3) as f32 * 26.0;
        let short = if m.chars().count() > 18 {
            format!("{}…", m.chars().take(17).collect::<String>())
        } else {
            m.clone()
        };
        draw_action_button(
            pm,
            texts,
            hits,
            cx,
            cy,
            chip_w,
            22.0,
            scale,
            &short,
            st.hookup_model == *m,
            HitAction::SettingsSelectHookupModel(m.clone()),
            palette,
        );
    }
    h
}
