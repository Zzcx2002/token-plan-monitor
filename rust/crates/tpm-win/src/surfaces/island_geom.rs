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

#[cfg(test)]
mod tests {
    use super::*;
    use crate::surfaces::layered_shadow::{draw_layered_shadow, island_shadow_spec};
    use crate::win32_sys::window_proc_nc::{hit_test_layered_pad, HTCLIENT, HTTRANSPARENT};
    use tiny_skia::Pixmap;

    fn sample_agent(phase: AgentPhase, title: &str, status_text: &str) -> AgentRowView {
        AgentRowView {
            title: title.to_string(),
            brand_id: "claude".to_string(),
            phase,
            status_text: status_text.to_string(),
            is_subagent: false,
            is_last_child: false,
            elapsed_label: "01:23".to_string(),
            subagent_count: 0,
            subagent_kind: String::new(),
            elapsed_base_secs: Some(83),
            is_orca: false,
            source: "hook".to_string(),
        }
    }

    #[test]
    fn capsule_radius_and_adaptive_widths_match_v2_spec() {
        assert!((island_corner_radius_dp(false, 34.0) - 17.0).abs() < f32::EPSILON);
        assert!((island_corner_radius_dp(false, 28.0) - 14.0).abs() < f32::EPSILON);
        assert!((island_corner_radius_dp(true, 120.0) - 20.0).abs() < f32::EPSILON);

        let empty = BTreeSet::new();
        let mut st = (*crate::state::fixture_view_state(false, false)).clone();
        st.agents.clear();
        assert_eq!(
            island_target_size_dp(false, &empty, 0, &st, 900.0),
            (132.0, 28.0)
        );
        st.agents
            .push(sample_agent(AgentPhase::Idle, "Claude", "等待中"));
        assert_eq!(
            island_target_size_dp(false, &empty, 0, &st, 900.0),
            (132.0, 28.0)
        );

        let long_title = "这是一个非常非常非常非常非常非常非常非常长的会话标题测试";
        for (phase, status, expected_pill) in [
            (AgentPhase::WaitingApproval, "等待审批", "待审批"),
            (AgentPhase::Running, "执行中", "执行中"),
            (AgentPhase::Completed, "已完成", "已完成"),
            (AgentPhase::Waiting, "等待输入", "等待输入"),
            (AgentPhase::Idle, "idle", "等待中"),
        ] {
            let row = sample_agent(phase, long_title, status);
            assert_eq!(status_pill_label(&row), expected_pill);
            st.agents = vec![row];
            let (w, h) = island_target_size_dp(false, &empty, 0, &st, 900.0);
            if phase != AgentPhase::Idle {
                assert!((176.0..=328.0).contains(&w));
                assert!((h - 34.0).abs() < f64::EPSILON);
            }
            let (wd, hd) = island_target_size_dp(false, &empty, 12_300, &st, 900.0);
            assert!((176.0..=372.0).contains(&wd));
            assert!((hd - 34.0).abs() < f64::EPSILON);
        }
    }

    #[test]
    fn summary_pill_uses_only_state_agents_and_zero_brackets() {
        assert_eq!(island_summary_pill(&[]), ("空闲".to_string(), "muted"));
        let mut sub_run = sample_agent(AgentPhase::Running, "S", "执行中");
        sub_run.is_subagent = true;
        let rows = vec![sample_agent(AgentPhase::WaitingApproval, "A", "待审批")];
        assert_eq!(
            island_summary_pill(&rows),
            ("1 个待审批".to_string(), "warning")
        );
        assert_eq!(
            island_summary_pill(&[
                sample_agent(AgentPhase::WaitingApproval, "A", "待审批"),
                sub_run.clone(),
            ]),
            ("1 个待审批".to_string(), "warning")
        );
        assert_eq!(
            island_summary_pill(&[sample_agent(AgentPhase::Running, "A", "执行中"), sub_run]),
            ("1 主 · 1 子活跃".to_string(), "info")
        );
        assert_eq!(
            island_summary_pill(&[sample_agent(AgentPhase::Completed, "A", "已完成")]),
            ("刚刚完成".to_string(), "ok")
        );
        assert_eq!(
            island_summary_pill(&[sample_agent(AgentPhase::Waiting, "A", "等待输入")]),
            ("1 个等待中".to_string(), "waiting")
        );
        assert_eq!(
            island_summary_pill(&[sample_agent(AgentPhase::Idle, "A", "idle")]),
            ("空闲".to_string(), "muted")
        );
        assert_eq!(localized_subagent_role("Worker"), "执行");
        assert_eq!(localized_subagent_role("Explore"), "探索");
    }

    #[test]
    fn island_brand_icons_stay_inside_shadow_pad_and_centered() {
        let icons = BrandIconPool::global();
        for dpi_scale in [1.0_f64, 2.0_f64] {
            let s = dpi_scale as f32;
            let pad = shadow_pad_px(ISLAND_SHADOW_PAD_DP, dpi_scale);
            let pad_dp = pad as f32 / s;
            let cw = (240.0 * dpi_scale).round() as u32;
            let ch = (34.0 * dpi_scale).round() as u32;
            let tw = cw + (pad as u32) * 2;
            let th = ch + (pad as u32) * 2;
            for (brand_id, x_dp, size_dp, is_dark) in [
                ("claude", 30.0_f32, 16.0_f32, true),
                ("openclaw", 30.0_f32, 16.0_f32, true),
                ("claude", 33.0_f32, 14.0_f32, true),
                ("codex", 12.0_f32, 12.0_f32, false),
            ] {
                let Some(mut pm) = Pixmap::new(tw, th) else {
                    return;
                };
                let y_dp = 17.0 - size_dp * 0.5;
                let mut view = pm.as_mut();
                draw_island_brand_icon(
                    &mut view, icons, brand_id, pad_dp, x_dp, y_dp, size_dp, s, is_dark,
                );
                let data = pm.data();
                let (mut min_x, mut max_x, mut min_y, mut max_y) = (tw, 0u32, th, 0u32);
                let mut found = false;
                for y in 0..th {
                    for x in 0..tw {
                        if data[((y * tw + x) * 4 + 3) as usize] > 8 {
                            found = true;
                            min_x = min_x.min(x);
                            max_x = max_x.max(x);
                            min_y = min_y.min(y);
                            max_y = max_y.max(y);
                        }
                    }
                }
                assert!(found, "expected non-empty pixels for {brand_id}");
                let p = pad as u32;
                assert!(
                    min_x >= p && max_x < p + cw && min_y >= p && max_y < p + ch,
                    "{brand_id}@{dpi_scale}x escaped capsule: ({min_x},{min_y})..({max_x},{max_y}) vs pad={p} ({cw}x{ch})"
                );
                let cy = (min_y + max_y) as f32 * 0.5;
                let expected_cy = pad as f32 + 17.0 * s;
                assert!(
                    (cy - expected_cy).abs() <= 2.0 * s,
                    "{brand_id}@{dpi_scale}x off-center vertically: {cy} vs {expected_cy}"
                );
            }
        }
    }

    #[test]
    fn shadow_eight_layers_preserve_outer_ring_alpha_zero_and_dpi_hit_pad() {
        for dpi_scale in [1.0_f64, 2.0_f64] {
            for is_dark in [false, true] {
                let pad = shadow_pad_px(ISLAND_SHADOW_PAD_DP, dpi_scale);
                let cw = (220.0 * dpi_scale).round() as u32;
                let ch = (34.0 * dpi_scale).round() as u32;
                let tw = cw + (pad as u32) * 2;
                let th = ch + (pad as u32) * 2;
                let r_px = island_corner_radius_dp(false, 34.0) * dpi_scale as f32;
                let Some(mut pm) = Pixmap::new(tw, th) else {
                    return;
                };
                let mut view = pm.as_mut();
                draw_layered_shadow(
                    &mut view,
                    cw,
                    ch,
                    pad,
                    r_px,
                    dpi_scale as f32,
                    island_shadow_spec(is_dark),
                );
                let data = pm.data();
                for x in 0..tw {
                    assert_eq!(data[((x) * 4 + 3) as usize], 0);
                    assert_eq!(data[(((th - 1) * tw + x) * 4 + 3) as usize], 0);
                }
                for y in 0..th {
                    assert_eq!(data[((y * tw) * 4 + 3) as usize], 0);
                    assert_eq!(data[((y * tw + tw - 1) * 4 + 3) as usize], 0);
                }
                let cfg = island_hit_pad(false, 34.0, dpi_scale);
                let rc = (0, 0, tw as i32, th as i32);
                assert_eq!(hit_test_layered_pad(pad, pad, rc, cfg), HTTRANSPARENT);
                assert_eq!(
                    hit_test_layered_pad(pad + (cw / 2) as i32, pad + (ch / 2) as i32, rc, cfg),
                    HTCLIENT
                );
            }
        }
    }
}
