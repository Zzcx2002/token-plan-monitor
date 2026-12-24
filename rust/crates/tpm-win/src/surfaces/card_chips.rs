#![forbid(unsafe_code)]

//! Footer Agent chips renderer for `DesktopCardSurface`
//! (extracted from `card_chrome.rs` to keep both files well under 520 LOC).

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use super::card_chrome::draw_brand_or_fallback;
use super::{hex_rgb, hex_rgba, TextRow};
use crate::main_window::controls::fit_dp;
use crate::render::canvas::{fill_rounded_rect, stroke_rounded_rect};
use crate::render::icons::{draw_phase_icon, PhaseIconKind};
use crate::state::{AgentPhase, ViewState};
use crate::win32_sys::dwrite::TextRole;

/// Footer Agent chips (`min_w = 88dp`, `12dp` brand icon + `is_orca`, overflow `+N`).
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_agent_chips_footer(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    state: &ViewState,
    pal: &SemanticPalette,
    w_dp: f64,
    h_dp: f64,
    pad_dp: f32,
    s: f32,
) {
    let muted_rgb = hex_rgb(pal.muted);
    let fy_dp = h_dp as f32 - 24.0;
    let avail_w = (w_dp as f32 - pad_dp * 2.0).max(60.0);
    let gap = 5.0;
    let max_fit = ((avail_w + gap) / (88.0 + gap)).floor().clamp(1.0, 5.0) as usize;
    let has_overflow = state.agents.len() > max_fit;
    let plus_w = if has_overflow { 28.0 + gap } else { 0.0 };
    let chip_count = if has_overflow {
        max_fit.saturating_sub(1).max(1)
    } else {
        state.agents.len().min(max_fit)
    };
    let chip_row_w = (avail_w - plus_w).max(48.0);
    let chip_w =
        (chip_row_w - gap * chip_count.saturating_sub(1) as f32) / chip_count.max(1) as f32;
    let chip_bg = if pal.name == "light" {
        pal.card
    } else {
        pal.hud_slot
    };
    let chip_border = hex_rgba(pal.border_subtle, 255);
    let icons = crate::render::brand_icons::BrandIconPool::global();
    for (i, ag) in state.agents.iter().take(chip_count).enumerate() {
        let cx = pad_dp + i as f32 * (chip_w + gap);
        fill_rounded_rect(
            view,
            cx * s,
            fy_dp * s,
            chip_w * s,
            18.0 * s,
            5.0 * s,
            hex_rgba(chip_bg, 255),
        );
        stroke_rounded_rect(
            view,
            cx * s,
            fy_dp * s,
            chip_w * s,
            18.0 * s,
            5.0 * s,
            1.0,
            chip_border,
        );
        let (kind, col) = match ag.phase {
            AgentPhase::Waiting => (
                PhaseIconKind::Waiting,
                hex_rgba(pal.status_waiting_dot, 255),
            ),
            AgentPhase::WaitingApproval => (
                PhaseIconKind::WaitingApproval,
                hex_rgba(pal.status_warning_dot, 255),
            ),
            AgentPhase::Running => (PhaseIconKind::Running, hex_rgba(pal.status_info_dot, 255)),
            AgentPhase::Completed => (PhaseIconKind::Completed, hex_rgba(pal.status_ok_dot, 255)),
            AgentPhase::Idle => (PhaseIconKind::Idle, hex_rgba(pal.status_muted_dot, 255)),
        };
        draw_phase_icon(
            view,
            (cx + 7.0) * s,
            (fy_dp + 9.0) * s,
            7.5 * s,
            kind,
            col,
            hex_rgba(chip_bg, 255),
        );
        draw_brand_or_fallback(
            view,
            icons,
            &ag.brand_id,
            pal.name != "light",
            (cx + 13.0) * s,
            (fy_dp + 3.0) * s,
            12.0 * s,
            hex_rgba(pal.muted, 220),
        );
        let orca_reserve = if ag.is_orca { 13.0 } else { 0.0 };
        let inner_w = (chip_w - 31.0 - orca_reserve).max(12.0);
        text_items.push((
            fit_dp(&ag.title, inner_w, 9.5),
            cx + 28.0,
            fy_dp + 2.0,
            inner_w,
            TextRole::Body,
            9.5,
            muted_rgb,
        ));
        if ag.is_orca {
            if let Some(oid) = tpm_core::presentation::brand::canonical_brand_icon_id("orca") {
                let ox = cx + chip_w - 13.0;
                let _ = icons.draw_into(
                    view,
                    oid,
                    pal.name != "light",
                    ox * s,
                    (fy_dp + 4.5) * s,
                    9.0 * s,
                );
            }
        }
    }
    let overflow = state.agents.len().saturating_sub(chip_count);
    if overflow > 0 {
        let ox = pad_dp + chip_count as f32 * (chip_w + gap);
        fill_rounded_rect(
            view,
            ox * s,
            fy_dp * s,
            28.0 * s,
            18.0 * s,
            5.0 * s,
            hex_rgba(chip_bg, 255),
        );
        stroke_rounded_rect(
            view,
            ox * s,
            fy_dp * s,
            28.0 * s,
            18.0 * s,
            5.0 * s,
            1.0,
            chip_border,
        );
        text_items.push((
            format!("+{overflow}"),
            ox + 4.0,
            fy_dp + 2.0,
            20.0,
            TextRole::NumericBold,
            9.5,
            muted_rgb,
        ));
    }
}
