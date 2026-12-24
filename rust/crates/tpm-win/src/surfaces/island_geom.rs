#![forbid(unsafe_code)]

//! Dynamic Island 2.0 geometry, corner radius, adaptive sizing, summary pill,
//! localized 5-phase labels, and hit-pad single source of truth.

use std::collections::BTreeSet;

use tiny_skia::PixmapMut;
use tpm_core::presentation::brand::{brand_needs_dark_backing, canonical_brand_icon_id};
use tpm_core::presentation::labels::{format_subagent_role_zh, sanitize_display_label};
use tpm_core::presentation::{
    island_max_rows, ISLAND_COLLAPSED_MAX_WIDTH_DP, ISLAND_COLLAPSED_TOKEN_MAX_WIDTH_DP,
    ISLAND_EXPANDED_MIN_WIDTH_DP,
};

use super::island_render::visible_rows_with_groups;
use super::layered_shadow::{pad_px as shadow_pad_px, ISLAND_SHADOW_PAD_DP};
use crate::main_window::controls::{estimate_text_width_dp, format_tokens_compact};
use crate::render::brand_icons::BrandIconPool;
use crate::render::layout_kit::{draw_resolved_icon_dp, IconRef};
use crate::state::{AgentPhase, AgentRowView, ViewState};
use crate::win32_sys::window_proc_nc::LayeredHitPad;

pub const ISLAND_COLLAPSED_H_V2_DP: f64 = 34.0;
pub const ISLAND_COLLAPSED_MIN_W_V2_DP: f64 = 176.0;
pub const ISLAND_IDLE_COMPACT_W_DP: f64 = 132.0;
pub const ISLAND_IDLE_COMPACT_H_DP: f64 = 28.0;
pub const ISLAND_EXPANDED_W_V2_DP: f64 = 392.0;
pub const ISLAND_EXPANDED_RADIUS_DP: f64 = 20.0;
#[cfg(test)]
pub const ISLAND_OUTER_RADIUS_DP: f64 = ISLAND_EXPANDED_RADIUS_DP;
pub const ISLAND_PAD_DP: f64 = 12.0;
pub const ISLAND_HEADER_H_DP: f64 = 22.0;
pub const ISLAND_ROW_GAP_DP: f64 = 8.0;
pub const ISLAND_MAIN_ROW_H_DP: f64 = 30.0;
pub const ISLAND_SUB_ROW_H_DP: f64 = 26.0;
pub const ISLAND_MODELS_H_DP: f64 = 18.0;
pub const ISLAND_FOOTER_H_DP: f64 = 20.0;

/// Single corner-radius function shared by island rendering, shadow, and `HTTRANSPARENT` hit pad.
/// Collapsed state is a true capsule (`r = h / 2`: `34/17dp` active, `28/14dp` idle compact);
/// expanded state uses `20.0dp`.
pub fn island_corner_radius_dp(expanded: bool, h_dp: f32) -> f32 {
    if expanded {
        ISLAND_EXPANDED_RADIUS_DP as f32
    } else {
        h_dp.max(0.0) * 0.5
    }
}

/// True when the collapsed island should render as the compact `132x28dp / r=14dp` idle pill.
pub(super) fn is_idle_compact(state: &ViewState, delta_tokens: u64) -> bool {
    delta_tokens == 0
        && (state.agents.is_empty() || state.agents.iter().all(|a| a.phase == AgentPhase::Idle))
}

/// Single-row height for expanded island rows (`30dp` main, `26dp` subagent).
pub(super) const fn expanded_row_height_dp(is_subagent: bool) -> f64 {
    if is_subagent {
        ISLAND_SUB_ROW_H_DP
    } else {
        ISLAND_MAIN_ROW_H_DP
    }
}

/// Concise non-truncating Chinese status pill label for collapsed and expanded island rows.
/// Enforces `D-24`: single-line `Idle` is strictly `"等待中"`, never `"空闲"`.
pub(super) fn status_pill_label(row: &AgentRowView) -> &'static str {
    match row.phase {
        AgentPhase::WaitingApproval => "待审批",
        AgentPhase::Running => "执行中",
        AgentPhase::Completed => "已完成",
        AgentPhase::Waiting => {
            if row.status_text.contains("子任务") {
                "等待子任务"
            } else if row.status_text.contains("输入") {
                "等待输入"
            } else {
                "等待中"
            }
        }
        AgentPhase::Idle => "等待中",
    }
}

/// Localize subagent role using `tpm_core::presentation::labels::format_subagent_role_zh`.
pub(super) fn localized_subagent_role(kind: &str) -> String {
    format_subagent_role_zh(kind)
}

/// Sanitize display titles inside Dynamic Island to eliminate raw underscores.
#[inline(never)]
pub(super) fn island_clean_title(raw: &str) -> String {
    let cleaned = sanitize_display_label(raw);
    if cleaned.eq_ignore_ascii_case("waiting rate limit") {
        "触发限流，等待重试".to_string()
    } else {
        cleaned
    }
}

/// Compute top-bar summary pill strictly from `state.agents` (`island_rows`) with zero intermediate
/// `Vec`/`AgentSession`/`Utc::now()` allocations, matching `D-24`/`D-27` and `agent_summary_pill`.
#[inline(never)]
pub(super) fn island_summary_pill(agents: &[AgentRowView]) -> (String, &'static str) {
    let ((mut wait_m, mut wait_s), (mut run_m, mut run_s)) = ((0usize, 0usize), (0usize, 0usize));
    let (mut done_m, mut done_s, mut standby, mut has_sub) = (0usize, 0usize, 0usize, false);
    for row in agents {
        let sub = row.is_subagent;
        if sub && row.phase != AgentPhase::Idle {
            has_sub = true;
        }
        match (row.phase, sub) {
            (AgentPhase::WaitingApproval, false) => wait_m += 1,
            (AgentPhase::WaitingApproval, true) => wait_s += 1,
            (AgentPhase::Running, false) => run_m += 1,
            (AgentPhase::Running, true) => run_s += 1,
            (AgentPhase::Completed, false) => done_m += 1,
            (AgentPhase::Completed, true) => done_s += 1,
            (AgentPhase::Waiting, _) => standby += 1,
            (AgentPhase::Idle, _) => {}
        }
    }
    if wait_m + wait_s > 0 {
        let txt = match (wait_m, wait_s) {
            (0, s) => format!("{s} 个子代理待审批"),
            (m, 0) => format!("{m} 个待审批"),
            (m, s) => format!("{m} 主 · {s} 子待审批"),
        };
        return (txt, "warning");
    }
    if run_m + run_s > 0 {
        return match (has_sub, run_m, run_s) {
            (false, _, _) | (_, _, 0) => (format!("{} 个活跃", run_m + run_s), "info"),
            (_, m, s) if m > 0 => (format!("{m} 主 · {s} 子活跃"), "info"),
            (_, _, s) => (format!("{s} 个子代理活跃"), "subagent"),
        };
    }
    if done_m + done_s > 0 {
        let lbl = if done_m == 0 {
            "子代理已完成"
        } else {
            "刚刚完成"
        };
        return (lbl.to_string(), "ok");
    }
    if standby > 0 {
        (format!("{standby} 个等待中"), "waiting")
    } else {
        ("空闲".to_string(), "muted")
    }
}

/// Compute the pill width for a `+Δ` token pulse badge.
pub(super) fn delta_badge_width_dp(delta_tokens: u64) -> f32 {
    if delta_tokens == 0 {
        return 0.0;
    }
    let dtxt = format!("+{}", format_tokens_compact(delta_tokens));
    (estimate_text_width_dp(&dtxt, 10.0) + 12.0).clamp(36.0, 56.0)
}

/// Compute whether the expanded island displays the Top-3 metered models footer strip.
pub(super) fn has_models_strip(state: &ViewState, delta_tokens: u64) -> bool {
    delta_tokens > 0
        || state
            .m3
            .as_ref()
            .is_some_and(|m| !m.metered_models.is_empty() || state.metered.live_tok_s > 0.0)
}

/// Draw a brand icon in Dynamic Island offset by `pad_dp` (matching capsule/row shadow pad),
/// using circular 20% backing for `openclaw` dark mode and `draw_resolved_icon_dp` otherwise.
#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_island_brand_icon(
    view: &mut PixmapMut<'_>,
    icons: &BrandIconPool,
    brand_id: &str,
    pad_dp: f32,
    x_dp: f32,
    y_dp: f32,
    size_dp: f32,
    s: f32,
    is_dark: bool,
) {
    let px_dp = pad_dp + x_dp;
    let py_dp = pad_dp + y_dp;
    if canonical_brand_icon_id(brand_id).is_some_and(brand_needs_dark_backing)
        && icons.draw_into_shaped(
            view,
            brand_id,
            is_dark,
            true,
            px_dp * s,
            py_dp * s,
            size_dp * s,
        )
    {
        return;
    }
    draw_resolved_icon_dp(
        view,
        icons,
        IconRef::resolve(brand_id),
        px_dp,
        py_dp,
        size_dp,
        s,
        is_dark,
    );
}

/// Compute the target `(width_dp, height_dp)` for collapsed or expanded Dynamic Island.
#[inline(never)]
pub(super) fn island_target_size_dp(
    expanded: bool,
    collapsed: &BTreeSet<String>,
    delta_tokens: u64,
    state: &ViewState,
    work_h_dp: f64,
) -> (f64, f64) {
    if !expanded {
        if is_idle_compact(state, delta_tokens) {
            return (ISLAND_IDLE_COMPACT_W_DP, ISLAND_IDLE_COMPACT_H_DP);
        }
        let max_w = if delta_tokens > 0 {
            ISLAND_COLLAPSED_TOKEN_MAX_WIDTH_DP as f64
        } else {
            ISLAND_COLLAPSED_MAX_WIDTH_DP as f64
        };
        let (title_w, pill_w, orca_w) = if let Some(lead) = state.agents.first() {
            let tw = estimate_text_width_dp(&island_clean_title(&lead.title), 11.5) as f64;
            let pw = (estimate_text_width_dp(status_pill_label(lead), 10.0) + 12.0) as f64;
            let ow = if lead.is_orca { 14.0 } else { 0.0 };
            (tw, pw, ow)
        } else {
            (estimate_text_width_dp("等待中", 11.5) as f64, 0.0, 0.0)
        };
        let delta_w = if delta_tokens > 0 {
            delta_badge_width_dp(delta_tokens) as f64 + 6.0
        } else {
            0.0
        };
        // Left arc-safe slot (51dp) + middle title + gaps + non-truncating status pill + right margin (15dp).
        let raw_w = 51.0 + title_w + 8.0 + pill_w + orca_w + delta_w + 15.0;
        return (
            raw_w.clamp(ISLAND_COLLAPSED_MIN_W_V2_DP, max_w),
            ISLAND_COLLAPSED_H_V2_DP,
        );
    }
    let visible_rows = visible_rows_with_groups(&state.agents, collapsed);
    let max_rows = island_max_rows(work_h_dp);
    let shown: Vec<_> = visible_rows.iter().take(max_rows).collect();
    let mut rows_h = 0.0_f64;
    for (i, (row, _)) in shown.iter().enumerate() {
        if i > 0 {
            rows_h += ISLAND_ROW_GAP_DP;
        }
        rows_h += expanded_row_height_dp(row.is_subagent);
    }
    let models_h = if has_models_strip(state, delta_tokens) {
        ISLAND_ROW_GAP_DP + ISLAND_MODELS_H_DP
    } else {
        0.0
    };
    let extra_overflow = state.agent_overflow + visible_rows.len().saturating_sub(max_rows);
    let overflow_h = if extra_overflow > 0 {
        6.0 + ISLAND_FOOTER_H_DP
    } else {
        0.0
    };
    let h_dp = ISLAND_PAD_DP
        + ISLAND_HEADER_H_DP
        + ISLAND_ROW_GAP_DP
        + rows_h
        + models_h
        + overflow_h
        + ISLAND_PAD_DP;
    let w_dp = (ISLAND_EXPANDED_MIN_WIDTH_DP as f64).max(ISLAND_EXPANDED_W_V2_DP);
    (w_dp, h_dp.max(92.0))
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

/// All-day Obsidian-Graphite Dynamic Island palette tokens (`D-31`, `L2` isolation, packed RGB/RGBA).
#[allow(dead_code)]
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) struct IslandTheme {
    pub shell: [u8; 3],
    pub border: [u8; 3],
    pub shadow_max_alpha: f32,
    pub parent_row: [u8; 3],
    pub parent_border: [u8; 3],
    pub subagent_row: [u8; 3],
    pub subagent_border: [u8; 4],
    pub subagent_tag: [u8; 3],
    pub subagent_tag_text: [u8; 3],
    pub subagent_title: [u8; 3],
    pub approval_row: [u8; 3],
    pub approval_border: [u8; 4],
    pub approval_bar: [u8; 3],
    pub approval_pill: [u8; 3],
    pub approval_pill_text: [u8; 3],
    pub model_well: [u8; 3],
    pub model_well_border: [u8; 3],
    pub model_well_muted: [u8; 3],
    pub delta_bg: [u8; 3],
    pub delta_text: [u8; 3],
    pub overflow_link: [u8; 3],
    pub openclaw_backing_alpha: u8,
    pub openclaw_border_alpha: u8,
}

#[allow(dead_code)]
pub(crate) const ISLAND_DARK: IslandTheme = IslandTheme {
    shell: [0x14, 0x16, 0x1B],
    border: [0x2B, 0x30, 0x3C],
    shadow_max_alpha: 0.34,
    parent_row: [0x21, 0x25, 0x2F],
    parent_border: [0x34, 0x3A, 0x48],
    subagent_row: [0x1E, 0x19, 0x2B],
    subagent_border: [197, 176, 232, 66],
    subagent_tag: [0x31, 0x27, 0x48],
    subagent_tag_text: [0xCF, 0xB3, 0xFF],
    subagent_title: [0xBC, 0xC4, 0xD2],
    approval_row: [0x2A, 0x20, 0x15],
    approval_border: [245, 158, 11, 102],
    approval_bar: [0xF5, 0x9E, 0x0B],
    approval_pill: [0x46, 0x31, 0x18],
    approval_pill_text: [0xFF, 0xC8, 0x78],
    model_well: [0x0E, 0x10, 0x15],
    model_well_border: [0x24, 0x29, 0x36],
    model_well_muted: [0x93, 0x9B, 0xA9],
    delta_bg: [0x18, 0x2B, 0x44],
    delta_text: [0x85, 0xC2, 0xFF],
    overflow_link: [0x40, 0x9C, 0xFF],
    openclaw_backing_alpha: 89,
    openclaw_border_alpha: 72,
};

#[cfg(test)]
#[path = "island_geom_tests.rs"]
mod tests;
