#![forbid(unsafe_code)]

//! Dynamic Island 2.0 geometry, corner radius, adaptive sizing, summary pill,
//! localized 5-phase labels, and hit-pad single source of truth.

use std::collections::BTreeSet;

use tiny_skia::{Color, PixmapMut};
use tpm_core::presentation::labels::sanitize_display_label;
use tpm_core::presentation::{
    island_max_rows, ISLAND_COLLAPSED_MAX_WIDTH_DP, ISLAND_COLLAPSED_TOKEN_MAX_WIDTH_DP,
    ISLAND_EXPANDED_MIN_WIDTH_DP,
};

use super::island_render::visible_rows_with_groups_keyed;
use super::layered_shadow::{pad_px as shadow_pad_px, ISLAND_SHADOW_PAD_DP};
use crate::main_window::controls::{estimate_text_width_dp, format_tokens_compact};
use crate::render::brand_icons::BrandIconPool;
use crate::render::layout_kit::{draw_resolved_icon_dp, push_u64_dec, IconRef};
use crate::state::{AgentPhase, AgentRowView, ViewState};
use crate::win32_sys::window_proc_nc::LayeredHitPad;

pub const ISLAND_COLLAPSED_H_V2_DP: f64 = 34.0;
pub const ISLAND_COLLAPSED_MIN_W_V2_DP: f64 = 176.0;
pub const ISLAND_IDLE_COMPACT_W_DP: f64 = 96.0;
pub const ISLAND_IDLE_COMPACT_H_DP: f64 = 28.0;
pub const ISLAND_EXPANDED_W_V2_DP: f64 = 392.0;
pub const ISLAND_EXPANDED_RADIUS_DP: f64 = 20.0;
#[cfg(test)]
pub const ISLAND_OUTER_RADIUS_DP: f64 = ISLAND_EXPANDED_RADIUS_DP;
pub const ISLAND_PAD_DP: f64 = 12.0;
pub const ISLAND_HEADER_H_DP: f64 = 22.0;
pub const ISLAND_ROW_GAP_DP: f64 = 8.0;
pub const ISLAND_GROUP_GAP_DP: f64 = 4.0;
#[cfg(test)]
pub const ISLAND_ELAPSED_COL_W_DP: f32 = crate::render::agent_row_grid::ELAPSED_COL_W_DP;
pub const ISLAND_MAIN_ROW_H_DP: f64 = 30.0;
pub const ISLAND_SUB_ROW_H_DP: f64 = 26.0;
#[allow(dead_code)]
pub const ISLAND_MODELS_H_DP: f64 = 24.0;
pub const ISLAND_FOOTER_H_DP: f64 = 20.0;
pub(super) const ISLAND_BOT_CYAN_FG: [u8; 3] = [0x7C, 0xF0, 0xFF];
pub(super) const ISLAND_BOT_CYAN_BG: [u8; 3] = [0x13, 0x35, 0x3B];
#[allow(dead_code)]
pub(super) const ISLAND_BOT_CYAN_BORDER: [u8; 4] = [45, 212, 191, 140];

pub(super) const fn island_row_gap_dp(is_subagent: bool) -> f64 {
    if is_subagent {
        ISLAND_GROUP_GAP_DP
    } else {
        ISLAND_ROW_GAP_DP
    }
}

pub(super) const fn rgb_tuple(rgb: [u8; 3]) -> (u8, u8, u8) {
    (rgb[0], rgb[1], rgb[2])
}

pub(super) fn rgb_color(rgb: [u8; 3], a: u8) -> Color {
    Color::from_rgba8(rgb[0], rgb[1], rgb[2], a)
}

pub(super) fn rgba_color(rgba: [u8; 4]) -> Color {
    Color::from_rgba8(rgba[0], rgba[1], rgba[2], rgba[3])
}

/// Build compact idle label: `"等待中"` when zero today tokens, else `"等待中 · 今日 1.24M"`.
pub(super) fn idle_compact_label(today_tokens: u64) -> String {
    if today_tokens == 0 {
        return "等待中".to_string();
    }
    let mut out = String::with_capacity(28);
    out.push_str("等待中 · 今日 ");
    out.push_str(&format_tokens_compact(today_tokens));
    out
}

/// Target width for idle compact capsule (`96dp` zero tokens, trimmed slack with today tokens).
pub(super) fn idle_compact_width_dp(today_tokens: u64) -> f64 {
    if today_tokens == 0 {
        return ISLAND_IDLE_COMPACT_W_DP;
    }
    let label = idle_compact_label(today_tokens);
    let text_w = estimate_text_width_dp(&label, 11.0) as f64;
    (14.0 + 6.0 + text_w + 26.0).clamp(136.0, 212.0)
}

/// Center `[14dp icon + 6dp gap + text_w_dp]` horizontally inside a pill of width `pill_w_dp`.
pub(super) fn idle_compact_layout_for_w_dp(pill_w_dp: f32, text_w_dp: f32) -> (f32, f32) {
    let group_w = 14.0 + 6.0 + text_w_dp.max(0.0);
    let start_x = ((pill_w_dp - group_w) * 0.5).max(8.0);
    (start_x + 7.0, start_x + 20.0)
}

/// Center `[14dp icon + 6dp gap + text_w_dp]` horizontally inside `island__idle_compact`.
#[cfg(test)]
pub(super) fn idle_compact_layout_dp(text_w_dp: f32) -> (f32, f32) {
    idle_compact_layout_for_w_dp(ISLAND_IDLE_COMPACT_W_DP as f32, text_w_dp)
}

/// Inset approval left accent bar `(y_dp, h_dp)` so rounded corners never protrude.
pub(super) fn approval_bar_rect_dp(row_y_dp: f32, row_h_dp: f32) -> (f32, f32) {
    (row_y_dp + 5.0, (row_h_dp - 10.0).max(4.0))
}

/// Allocate up to 3 model footer slot widths proportionally from measured desired widths.
pub(super) fn layout_model_slots_dp(desired: &[f32], avail_w: f32, gap_dp: f32) -> [f32; 3] {
    let mut out = [0.0_f32; 3];
    let n = desired.len().min(3);
    if n == 0 {
        return out;
    }
    let usable = (avail_w - gap_dp * (n.saturating_sub(1) as f32)).max(0.0);
    let sum: f32 = desired[..n].iter().copied().map(|w| w.max(0.0)).sum();
    if sum <= 0.0 || usable <= 0.0 {
        return out;
    }
    let scale = if sum > usable { usable / sum } else { 1.0 };
    for i in 0..n {
        out[i] = desired[i].max(0.0) * scale;
    }
    out
}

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
        AgentPhase::Error => "异常",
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

/// Localize subagent role using the shared `agent_row_grid::display_role_badge_zh` helper.
#[cfg(test)]
pub(super) fn localized_subagent_role(kind: &str) -> String {
    crate::render::layout_kit::display_role_badge_zh(kind, false)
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
pub(crate) fn island_summary_pill(agents: &[AgentRowView]) -> (String, &'static str) {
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
            (AgentPhase::Error | AgentPhase::Idle, _) => {}
        }
    }
    if wait_m + wait_s > 0 {
        let mut txt = String::with_capacity(24);
        match (wait_m, wait_s) {
            (0, s) => {
                push_u64_dec(&mut txt, s as u64);
                txt.push_str(" 个子代理待审批");
            }
            (m, 0) => {
                push_u64_dec(&mut txt, m as u64);
                txt.push_str(" 个待审批");
            }
            (m, s) => {
                push_u64_dec(&mut txt, m as u64);
                txt.push_str(" 主 · ");
                push_u64_dec(&mut txt, s as u64);
                txt.push_str(" 子待审批");
            }
        }
        return (txt, "warning");
    }
    if run_m + run_s > 0 {
        let mut txt = String::with_capacity(24);
        let tone = match (has_sub, run_m, run_s) {
            (false, _, _) | (_, _, 0) => {
                push_u64_dec(&mut txt, (run_m + run_s) as u64);
                txt.push_str(" 个活跃");
                "info"
            }
            (_, m, s) if m > 0 => {
                push_u64_dec(&mut txt, m as u64);
                txt.push_str(" 主 · ");
                push_u64_dec(&mut txt, s as u64);
                txt.push_str(" 子活跃");
                "info"
            }
            (_, _, s) => {
                push_u64_dec(&mut txt, s as u64);
                txt.push_str(" 个子代理活跃");
                "subagent"
            }
        };
        return (txt, tone);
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
        let mut txt = String::with_capacity(16);
        push_u64_dec(&mut txt, standby as u64);
        txt.push_str(" 个等待中");
        (txt, "waiting")
    } else {
        ("空闲".to_string(), "muted")
    }
}

/// Compute the pill width for a `+Δ` token pulse badge.
pub(super) fn delta_badge_width_dp(delta_tokens: u64) -> f32 {
    if delta_tokens == 0 {
        return 0.0;
    }
    let mut dtxt = String::with_capacity(12);
    dtxt.push('+');
    dtxt.push_str(&format_tokens_compact(delta_tokens));
    (estimate_text_width_dp(&dtxt, 10.0) + 12.0).clamp(36.0, 56.0)
}

/// Compute whether the expanded island displays the Top-3 metered models footer strip.
#[allow(dead_code)]
pub(super) fn has_models_strip(state: &ViewState, delta_tokens: u64) -> bool {
    super::island_render_expanded::expanded_token_strip_height_dp(state, delta_tokens) > 0.0
}

/// Draw a brand icon in Dynamic Island offset by `pad_dp` (matching capsule/row shadow pad).
/// Always uses dark-theme assets and `BrandIconPool::draw_into_shaped` circular backing for
/// `openclaw` so light desktop themes keep crisp contrast on Obsidian `#14161B`.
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
    _is_dark: bool,
) {
    let px_dp = pad_dp + x_dp;
    let py_dp = pad_dp + y_dp;
    if let IconRef::Brand(id) = IconRef::resolve(brand_id) {
        if icons.draw_into_shaped(view, id, true, true, px_dp * s, py_dp * s, size_dp * s) {
            return;
        }
    }
    draw_resolved_icon_dp(view, icons, IconRef::Globe, px_dp, py_dp, size_dp, s, true);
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
            return (
                idle_compact_width_dp(state.metered.today_tokens),
                ISLAND_IDLE_COMPACT_H_DP,
            );
        }
        let max_w = if delta_tokens > 0 {
            ISLAND_COLLAPSED_TOKEN_MAX_WIDTH_DP as f64
        } else {
            ISLAND_COLLAPSED_MAX_WIDTH_DP as f64
        };
        let (title_w, pill_w, orca_w, bot_w) = if let Some(lead) = state.agents.first() {
            let tw = estimate_text_width_dp(&island_clean_title(&lead.title), 12.0) as f64;
            let pw = (estimate_text_width_dp(status_pill_label(lead), 10.0) + 12.0) as f64;
            let ow = if lead.is_orca { 14.0 } else { 0.0 };
            let bw = if lead.is_bot && lead.phase != AgentPhase::Idle {
                18.0
            } else {
                0.0
            };
            (tw, pw, ow, bw)
        } else {
            (estimate_text_width_dp("等待中", 12.0) as f64, 0.0, 0.0, 0.0)
        };
        let delta_w = if delta_tokens > 0 {
            delta_badge_width_dp(delta_tokens) as f64 + 6.0
        } else {
            0.0
        };
        // Left arc-safe slot (51dp) + middle title + gaps + non-truncating status pill + right margin (15dp).
        let raw_w = 51.0 + title_w + 8.0 + pill_w + orca_w + bot_w + delta_w + 15.0;
        return (
            raw_w.clamp(ISLAND_COLLAPSED_MIN_W_V2_DP, max_w),
            ISLAND_COLLAPSED_H_V2_DP,
        );
    }
    let group_keys = state
        .m3
        .as_ref()
        .map(|m| m.island_group_keys.as_slice())
        .unwrap_or(&[]);
    let visible_rows = visible_rows_with_groups_keyed(&state.agents, group_keys, collapsed);
    let max_rows = island_max_rows(work_h_dp);
    let shown: Vec<_> = visible_rows.iter().take(max_rows).collect();
    let mut rows_h = 0.0_f64;
    for (i, (row, _, is_orphan)) in shown.iter().enumerate() {
        let nested = row.is_subagent && !*is_orphan;
        if i > 0 {
            rows_h += island_row_gap_dp(nested);
        }
        rows_h += expanded_row_height_dp(nested);
    }
    let strip_h =
        super::island_render_expanded::expanded_token_strip_height_dp(state, delta_tokens);
    let models_h = if strip_h > 0.0 {
        ISLAND_ROW_GAP_DP + strip_h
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
        if self.is_menu_open() {
            return;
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
            if let Err(err) = self.set_expanded(true, state, renderer) {
                crate::logging::log_warn_rate_limited(
                    "island",
                    "expand_timer_err",
                    std::time::Duration::from_secs(30),
                    &err,
                );
            }
        }
    }

    pub fn on_collapse_timer(&mut self, state: &ViewState, renderer: &super::SharedRenderer) {
        self.win.kill_timer(super::island::ISLAND_COLLAPSE_TIMER_ID);
        self.collapse_timer_armed = false;
        if self.is_menu_open() {
            return;
        }
        if self.visible && self.expanded && !self.pinned {
            if let Err(err) = self.set_expanded(false, state, renderer) {
                crate::logging::log_warn_rate_limited(
                    "island",
                    "collapse_timer_err",
                    std::time::Duration::from_secs(30),
                    &err,
                );
            }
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
    subagent_title: [0xD5, 0xD9, 0xE2],
    approval_row: [0x2A, 0x20, 0x15],
    approval_border: [245, 158, 11, 102],
    approval_bar: [0xF5, 0x9E, 0x0B],
    approval_pill: [0x46, 0x31, 0x18],
    approval_pill_text: [0xFF, 0xC8, 0x78],
    model_well: [0x0E, 0x10, 0x15],
    model_well_border: [0x24, 0x29, 0x36],
    model_well_muted: [0xB4, 0xBA, 0xC6],
    delta_bg: [0x18, 0x2B, 0x44],
    delta_text: [0x85, 0xC2, 0xFF],
    overflow_link: [0x6B, 0xB6, 0xFF],
    openclaw_backing_alpha: 90,
    openclaw_border_alpha: 72,
};

/// Wave R10A softened rendering tokens for Dynamic Island (`D-31` fixed dark `#14161B`).
/// Kept alongside `ISLAND_DARK` so `gate_r6_hierarchy_tests` stays intact (`0 diff`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) struct IslandSoftTokens {
    pub shell: [u8; 3],
    pub outer_border: [u8; 4],
    pub parent_row: [u8; 3],
    pub child_row: [u8; 3],
    pub token_well: [u8; 3],
    pub token_well_border: [u8; 4],
    pub approval_bar: [u8; 3],
    pub approval_wash_left: [u8; 4],
    pub approval_wash_right: [u8; 4],
}

pub(crate) const ISLAND_SOFT: IslandSoftTokens = IslandSoftTokens {
    shell: [0x14, 0x16, 0x1B],
    outer_border: [255, 255, 255, 20],
    parent_row: [0x1D, 0x20, 0x28],
    child_row: [0x1A, 0x1D, 0x24],
    token_well: [0x18, 0x1B, 0x22],
    token_well_border: [255, 255, 255, 13],
    approval_bar: [0xFF, 0x9F, 0x0A],
    approval_wash_left: [0xFF, 0x9F, 0x0A, 34],
    approval_wash_right: [0xFF, 0x9F, 0x0A, 6],
};

#[cfg(test)]
#[path = "island_geom_tests.rs"]
mod tests;
