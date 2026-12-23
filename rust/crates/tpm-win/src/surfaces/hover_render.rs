#![forbid(unsafe_code)]

//! Agent footer row helper & tests extracted from `hover_preview.rs` (`<= 600 LOC`).

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use super::{hex_rgb, hex_rgba, TextRow};
use crate::render::canvas::fill_rounded_rect;
use crate::render::icons::{draw_phase_icon, PhaseIconKind};
use crate::state::{AgentPhase, ViewState};
use crate::win32_sys::dwrite::TextRole;

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_hover_agent_row(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    state: &ViewState,
    pal: &SemanticPalette,
    pf: f32,
    pad_dp: f32,
    w_dp: f32,
    cy_dp: f32,
    s: f32,
) {
    let active_agents: Vec<_> = state
        .agents
        .iter()
        .filter(|a| a.phase != AgentPhase::Idle)
        .collect();
    let Some(a) = active_agents.first() else {
        return;
    };
    let (kind, col) = match a.phase {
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
    fill_rounded_rect(
        view,
        pf + pad_dp * s,
        pf + cy_dp * s,
        (w_dp - pad_dp * 2.0) * s,
        20.0 * s,
        5.0 * s,
        hex_rgba(pal.hud_slot, 255),
    );
    draw_phase_icon(
        view,
        pf + (pad_dp + 9.0) * s,
        pf + (cy_dp + 10.0) * s,
        9.0 * s,
        kind,
        col,
        hex_rgba(pal.hud_slot, 255),
    );
    text_items.push((
        format!(
            "Agent：{}（共 {}）",
            a.title,
            active_agents.len() + state.agent_overflow
        ),
        pad_dp + 21.0,
        cy_dp + 3.0,
        w_dp - pad_dp * 2.0 - 26.0,
        TextRole::Body,
        10.5,
        hex_rgb(pal.text_secondary),
    ));
}

#[cfg(test)]
mod tests {
    use super::super::hover_preview::{compute_hover_geometry, HoverPreviewSurface};
    use super::super::SharedRenderer;
    use crate::state::fixture_view_state;

    #[test]
    fn hover_preview_clamps_flips_and_releases_on_hide() -> Result<(), String> {
        let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let pos_flip =
            compute_hover_geometry((100, 10, 484, 150), (304, 160), (0, 0, 1920, 1040), 10);
        assert_eq!(pos_flip.1, 160);
        let pos_clamp =
            compute_hover_geometry((0, 900, 100, 1000), (304, 160), (0, 0, 1920, 1040), 10);
        assert!(pos_clamp.0 >= 8);

        let renderer = SharedRenderer::new();
        let state = fixture_view_state(false, false);
        let mut preview = HoverPreviewSurface::new(false)?;
        assert!(!preview.backing_allocated());
        preview.show_for_anchor((500, 500, 884, 668), (0, 0, 1920, 1040), &state, &renderer)?;
        assert!(preview.is_visible());
        assert!(preview.backing_allocated());
        preview.hide();
        assert!(!preview.is_visible());
        assert!(!preview.backing_allocated());
        Ok(())
    }
}
