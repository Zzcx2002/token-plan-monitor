#![forbid(unsafe_code)]

//! Thin Windows re-export shim delegating state models & persistence to `tpm_core::runtime::state`.

pub use tpm_core::runtime::state::*;

#[cfg(any(test, feature = "bench-harness"))]
pub use crate::state_fixtures::{fixture_m3_view_state, fixture_view_state};

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn waiting_only_fixture_has_no_pulsing_phase() {
        let state = fixture_view_state(true, true);
        assert!(!state.has_pulsing_agent());
        assert_eq!(state.agents[0].phase, AgentPhase::Waiting);
        let active = fixture_view_state(false, false);
        assert!(active.has_pulsing_agent());
        assert!(active.has_waiting_approval());
    }
}
