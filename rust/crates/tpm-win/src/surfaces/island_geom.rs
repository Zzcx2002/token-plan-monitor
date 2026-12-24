#![forbid(unsafe_code)]

//! Dynamic Island geometry and hit-pad single source of truth.
//!
//! Wave R5-0 preserves the legacy `8.0dp` corner radius so existing tests stay green;
//! Wave R5-1 Lane B switches `island_corner_radius_dp` to `h_dp * 0.5` (`34/17dp`)
//! collapsed and `20.0dp` expanded.

use tpm_core::presentation::{
    island_max_rows, ISLAND_COLLAPSED_HEIGHT_DP, ISLAND_EXPANDED_MIN_WIDTH_DP,
};

use super::layered_shadow::{pad_px as shadow_pad_px, ISLAND_SHADOW_PAD_DP};
use crate::state::ViewState;
use crate::win32_sys::window_proc_nc::LayeredHitPad;

pub const ISLAND_OUTER_RADIUS_DP: f64 = 8.0;

/// Single corner-radius function shared by island rendering, shadow, and `HTTRANSPARENT` hit pad.
pub fn island_corner_radius_dp(_expanded: bool, _h_dp: f32) -> f32 {
    ISLAND_OUTER_RADIUS_DP as f32
}

/// Compute the target `(width_dp, height_dp)` for collapsed or expanded Dynamic Island.
pub(super) fn island_target_size_dp(
    expanded: bool,
    visible_row_count: usize,
    delta_tokens: u64,
    state: &ViewState,
    work_h_dp: f64,
) -> (f64, f64) {
    if !expanded {
        return (248.0, ISLAND_COLLAPSED_HEIGHT_DP as f64);
    }
    let max_rows = island_max_rows(work_h_dp);
    let shown = visible_row_count.min(max_rows);
    let models_h = if delta_tokens > 0
        || state
            .m3
            .as_ref()
            .is_some_and(|m| !m.metered_models.is_empty() || state.metered.live_tok_s > 0.0)
    {
        16.0
    } else {
        0.0
    };
    let overflow_h = if state.agent_overflow > 0 || visible_row_count > max_rows {
        22.0
    } else {
        4.0
    };
    let h_dp = 32.0 + shown as f64 * 26.0 + models_h + overflow_h + 6.0;
    (ISLAND_EXPANDED_MIN_WIDTH_DP as f64, h_dp.max(92.0))
}

/// Build the layered shadow hit-test padding matching `island_corner_radius_dp`.
pub(super) fn island_hit_pad(expanded: bool, h_dp: f64, scale: f64) -> LayeredHitPad {
    LayeredHitPad {
        pad_px: shadow_pad_px(ISLAND_SHADOW_PAD_DP, scale),
        radius_px: island_corner_radius_dp(expanded, h_dp as f32) * scale as f32,
    }
}

/// Pure hit-testing helper for expanded Dynamic Island coordinates (DIPs).
pub(super) fn island_hit_test_dp(
    expanded: bool,
    x_dp: f64,
    y_dp: f64,
    pin_hit: (f64, f64, f64, f64),
    footer_hit: Option<(f64, f64)>,
    row_hits: &[(f64, f64, String)],
) -> super::island::IslandHitAction {
    use super::island::IslandHitAction;
    if !expanded {
        return IslandHitAction::ToggleExpand;
    }
    if x_dp >= pin_hit.0 && x_dp <= pin_hit.2 && y_dp >= pin_hit.1 && y_dp <= pin_hit.3 {
        return IslandHitAction::TogglePin;
    }
    if let Some((ft, fb)) = footer_hit {
        if y_dp >= ft && y_dp <= fb {
            return IslandHitAction::FooterViewAll;
        }
    }
    for (top, bot, key) in row_hits {
        if y_dp >= *top && y_dp <= *bot {
            return IslandHitAction::ToggleGroup(key.clone());
        }
    }
    IslandHitAction::ToggleExpand
}

impl super::island::IslandSurface {
    pub fn on_hover_enter(&mut self) {
        if self.collapse_timer_armed {
            self.win.kill_timer(super::island::ISLAND_COLLAPSE_TIMER_ID);
            self.collapse_timer_armed = false;
        }
        if !self.expanded && !self.expand_timer_armed && self.visible {
            self.win.set_timer(
                super::island::ISLAND_EXPAND_TIMER_ID,
                super::island::ISLAND_EXPAND_DELAY_MS,
            );
            self.expand_timer_armed = true;
        }
    }

    pub fn on_hover_leave(&mut self) {
        if self.expand_timer_armed {
            self.win.kill_timer(super::island::ISLAND_EXPAND_TIMER_ID);
            self.expand_timer_armed = false;
        }
        if self.expanded && !self.pinned && !self.collapse_timer_armed && self.visible {
            self.win.set_timer(
                super::island::ISLAND_COLLAPSE_TIMER_ID,
                super::island::ISLAND_COLLAPSE_DELAY_MS,
            );
            self.collapse_timer_armed = true;
        }
    }

    pub fn on_expand_timer(&mut self, state: &ViewState, renderer: &super::SharedRenderer) {
        self.win.kill_timer(super::island::ISLAND_EXPAND_TIMER_ID);
        self.expand_timer_armed = false;
        if self.visible && !self.expanded {
            self.cancel_snap_anim();
            self.apply_anchored_expand(true, state);
            let _ = self.render(state, renderer);
        }
    }

    pub fn on_collapse_timer(&mut self, state: &ViewState, renderer: &super::SharedRenderer) {
        self.win.kill_timer(super::island::ISLAND_COLLAPSE_TIMER_ID);
        self.collapse_timer_armed = false;
        if self.visible && self.expanded && !self.pinned {
            self.cancel_snap_anim();
            self.apply_anchored_expand(false, state);
            let _ = self.render(state, renderer);
        }
    }

    pub(super) fn cancel_morph_timers(&mut self) {
        if self.expand_timer_armed {
            self.win.kill_timer(super::island::ISLAND_EXPAND_TIMER_ID);
            self.expand_timer_armed = false;
        }
        if self.collapse_timer_armed {
            self.win.kill_timer(super::island::ISLAND_COLLAPSE_TIMER_ID);
            self.collapse_timer_armed = false;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn corner_radius_keeps_baseline_in_r5_0() {
        assert!((island_corner_radius_dp(false, 32.0) - 8.0).abs() < f32::EPSILON);
        assert!((island_corner_radius_dp(true, 120.0) - 8.0).abs() < f32::EPSILON);
    }
}
