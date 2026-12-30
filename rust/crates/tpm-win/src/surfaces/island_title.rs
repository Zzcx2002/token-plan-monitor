#![forbid(unsafe_code)]

//! Shared pure `island_display_title()` logic, collapsed sizing/layout SSOT (`0px` drift),
//! and neutral slate-gray Dynamic Island waiting capsule tokens (`D-60d` / `D-62`).

use tpm_core::agent::{agent_display_label, catalog::all_catalog_entries};
use tpm_core::presentation::brand::{brand_display_name, canonical_brand_icon_id};
use tpm_core::presentation::labels::sanitize_display_label;
use tpm_core::presentation::{ISLAND_COLLAPSED_MAX_WIDTH_DP, ISLAND_COLLAPSED_TOKEN_MAX_WIDTH_DP};

use super::island_geom::{delta_badge_width_dp, status_pill_label};
use crate::main_window::controls::estimate_text_width_dp;
use crate::render::brand_icons::BrandIconPool;
use crate::render::layout_kit::{display_role_badge_zh, island_subagent_action_suffix, IconRef};
use crate::state::{AgentPhase, AgentRowView, ViewState};

/// Neutral slate-gray `"等待中"` capsule on Dynamic Island shell (`#14161B`, `8.32:1` PASS).
pub(crate) const ISLAND_WAITING_SHELL_BG: [u8; 3] = [0x23, 0x27, 0x32];
/// Neutral slate-gray `"等待中"` capsule on Dynamic Island row (`#1D2028`, `8.08:1` PASS).
pub(crate) const ISLAND_WAITING_ROW_BG: [u8; 3] = [0x25, 0x29, 0x36];
/// Neutral slate-gray `"等待中"` capsule foreground text (`#BAC2D0`).
pub(crate) const ISLAND_WAITING_FG: [u8; 3] = [0xBA, 0xC2, 0xD0];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum IslandTitleSurface {
    Collapsed,
    Expanded,
}

/// Sanitize display titles inside Dynamic Island to eliminate raw underscores.
#[inline(never)]
pub(crate) fn island_clean_title(raw: &str) -> String {
    let cleaned = sanitize_display_label(raw);
    if cleaned.eq_ignore_ascii_case("waiting rate limit") {
        "触发限流，等待重试".to_string()
    } else {
        cleaned
    }
}

/// True only when a real brand icon PNG is resolved and loaded (never Globe / `custom:*`).
pub(crate) fn island_has_brand_png(brand_id: &str, icons: &BrandIconPool) -> bool {
    match IconRef::resolve(brand_id) {
        IconRef::Brand(id) => canonical_brand_icon_id(id)
            .and_then(|canon| icons.get(canon, true))
            .is_some(),
        IconRef::Globe => false,
    }
}

fn push_unique_prefix(out: &mut Vec<String>, candidate: &str) {
    let t = candidate.trim();
    if t.is_empty() {
        return;
    }
    if !out.iter().any(|existing| existing.eq_ignore_ascii_case(t)) {
        out.push(t.to_string());
    }
}

/// Dynamically collect known brand labels from `agent_display_label`, `brand_display_name`,
/// and `AGENT_CATALOG` with zero hardcoded brand table. Sorted longest-first.
pub(crate) fn dynamic_brand_prefixes(brand_id: &str) -> Vec<String> {
    let mut out = Vec::with_capacity(6);
    push_unique_prefix(&mut out, &agent_display_label(brand_id, false));
    push_unique_prefix(&mut out, &agent_display_label(brand_id, true));
    push_unique_prefix(&mut out, brand_display_name(brand_id));
    if let Some(canon) = canonical_brand_icon_id(brand_id) {
        push_unique_prefix(&mut out, brand_display_name(canon));
        for entry in all_catalog_entries() {
            if entry.brand_icon.eq_ignore_ascii_case(canon)
                || entry.agent_id.eq_ignore_ascii_case(canon)
                || entry.agent_id.eq_ignore_ascii_case(brand_id)
            {
                push_unique_prefix(&mut out, entry.label);
                push_unique_prefix(&mut out, entry.short_label);
            }
        }
    }
    out.sort_by(|a, b| b.len().cmp(&a.len()).then_with(|| a.cmp(b)));
    out
}

fn is_title_sep(ch: char) -> bool {
    ch.is_whitespace() || matches!(ch, '·' | '-' | '—' | ':' | '/')
}

fn strip_brand_prefix(cleaned: &str, prefixes: &[String]) -> String {
    let trimmed = cleaned.trim();
    for pref in prefixes {
        if trimmed.eq_ignore_ascii_case(pref) {
            return String::new();
        }
        if trimmed.len() > pref.len()
            && trimmed.is_char_boundary(pref.len())
            && trimmed[..pref.len()].eq_ignore_ascii_case(pref)
        {
            let rest = &trimmed[pref.len()..];
            if rest.chars().next().is_some_and(is_title_sep) {
                return rest.trim_start_matches(is_title_sep).trim().to_string();
            }
        }
    }
    trimmed.to_string()
}

/// Shared pure title formatter used by BOTH `island_geom.rs` (sizing) and
/// `island_render_{collapsed,expanded}.rs` (rendering) -> `0px` drift.
pub(crate) fn island_display_title(
    row: &AgentRowView,
    surface: IslandTitleSurface,
    has_brand_png: bool,
) -> String {
    let cleaned = island_clean_title(&row.title);
    let stripped = if has_brand_png {
        strip_brand_prefix(&cleaned, &dynamic_brand_prefixes(&row.brand_id))
    } else {
        cleaned
    };
    match surface {
        IslandTitleSurface::Collapsed => {
            if !stripped.is_empty() {
                stripped
            } else if row.is_subagent {
                island_subagent_action_suffix(&row.status_text)
                    .map(str::to_string)
                    .unwrap_or_else(|| display_role_badge_zh(&row.subagent_kind, row.is_orca))
            } else {
                String::new()
            }
        }
        IslandTitleSurface::Expanded => {
            if row.is_subagent {
                let action = island_subagent_action_suffix(&row.status_text);
                if !stripped.is_empty() {
                    if let Some(act) = action {
                        if !stripped.contains(act) {
                            return format!("{stripped} · {act}");
                        }
                    }
                    stripped
                } else {
                    action.map(str::to_string).unwrap_or_default()
                }
            } else if !stripped.is_empty() {
                stripped
            } else {
                "主会话".to_string()
            }
        }
    }
}

/// Shared layout metrics ensuring collapsed sizing and rendering share identical title width.
pub(crate) struct CollapsedIslandLayout {
    pub display_title: String,
    pub pill_label: &'static str,
    #[cfg_attr(not(test), allow(dead_code))]
    pub title_w: f32,
    pub pill_w: f32,
    pub target_w_dp: f64,
}

pub(crate) fn compute_collapsed_layout(
    state: &ViewState,
    delta_tokens: u64,
    icons: &BrandIconPool,
) -> CollapsedIslandLayout {
    let max_w = if delta_tokens > 0 {
        ISLAND_COLLAPSED_TOKEN_MAX_WIDTH_DP as f64
    } else {
        ISLAND_COLLAPSED_MAX_WIDTH_DP as f64
    };
    let delta_w = if delta_tokens > 0 {
        delta_badge_width_dp(delta_tokens) + 5.0
    } else {
        0.0
    };
    let Some(lead) = state.agents.first() else {
        let display_title = "等待中".to_string();
        let title_w = estimate_text_width_dp(&display_title, 12.0);
        let raw_w = 51.0 + f64::from(title_w) + 6.0 + f64::from(delta_w) + 12.0;
        return CollapsedIslandLayout {
            display_title,
            pill_label: "",
            title_w,
            pill_w: 0.0,
            target_w_dp: raw_w.clamp(104.0, max_w),
        };
    };
    let has_png = island_has_brand_png(&lead.brand_id, icons);
    let display_title = island_display_title(lead, IslandTitleSurface::Collapsed, has_png);
    let pill_label = status_pill_label(lead);
    let pill_w = (estimate_text_width_dp(pill_label, 10.0) + 12.0).max(40.0);
    let title_w = if display_title.is_empty() {
        0.0
    } else {
        estimate_text_width_dp(&display_title, 12.0)
    };
    let orca_w = if lead.is_orca { 14.0 } else { 0.0 };
    let bot_w = if lead.is_bot && lead.phase != AgentPhase::Idle {
        18.0
    } else {
        0.0
    };
    let raw_w = if display_title.is_empty() {
        46.0 + 8.0 + f64::from(pill_w + orca_w + bot_w + delta_w) + 12.0
    } else {
        51.0 + f64::from(title_w) + 6.0 + f64::from(pill_w + orca_w + bot_w + delta_w) + 12.0
    };
    let min_w = if display_title.is_empty() {
        104.0
    } else {
        128.0
    };
    CollapsedIslandLayout {
        display_title,
        pill_label,
        title_w,
        pill_w,
        target_w_dp: raw_w.clamp(min_w, max_w),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::state::fixture_view_state;

    fn mk_row(brand_id: &str, title: &str, sub: bool, status: &str) -> AgentRowView {
        AgentRowView {
            title: title.to_string(),
            brand_id: brand_id.to_string(),
            phase: AgentPhase::Running,
            status_text: status.to_string(),
            is_subagent: sub,
            is_last_child: true,
            elapsed_label: "00:12".to_string(),
            subagent_count: 0,
            subagent_kind: "审查".to_string(),
            elapsed_base_secs: Some(12),
            is_orca: false,
            is_bot: false,
            source: "hook".to_string(),
            workspace: None,
            remote_host: None,
        }
    }

    #[test]
    fn branded_rows_strip_prefix_dynamically_with_zero_leading_dot() {
        let ag = mk_row("antigravity", "Antigravity · grampus", false, "执行中");
        assert_eq!(
            island_display_title(&ag, IslandTitleSurface::Collapsed, true),
            "grampus"
        );
        assert_eq!(
            island_display_title(&ag, IslandTitleSurface::Expanded, true),
            "grampus"
        );
        let cc = mk_row("claude_code", "Claude Code · elkhorn", false, "执行中");
        assert_eq!(
            island_display_title(&cc, IslandTitleSurface::Collapsed, true),
            "elkhorn"
        );
        let qwen = mk_row("qwen_code", "Qwen Code · fix", false, "执行中");
        assert_eq!(
            island_display_title(&qwen, IslandTitleSurface::Expanded, true),
            "fix"
        );
        // Never strip mid-word when no delimiter follows the brand label.
        let mid = mk_row("cursor", "CursorTest", false, "执行中");
        assert_eq!(
            island_display_title(&mid, IslandTitleSurface::Collapsed, true),
            "CursorTest"
        );
    }

    #[test]
    fn bare_and_custom_rows_follow_collapsed_and_expanded_fallbacks() {
        let bare_parent = mk_row("claude_code", "Claude", false, "执行中");
        assert_eq!(
            island_display_title(&bare_parent, IslandTitleSurface::Collapsed, true),
            ""
        );
        assert_eq!(
            island_display_title(&bare_parent, IslandTitleSurface::Expanded, true),
            "主会话"
        );

        let bare_sub_act = mk_row("codex", "Codex", true, "等待审批 · Bash");
        assert_eq!(
            island_display_title(&bare_sub_act, IslandTitleSurface::Collapsed, true),
            "Bash"
        );
        assert_eq!(
            island_display_title(&bare_sub_act, IslandTitleSurface::Expanded, true),
            "Bash"
        );
        assert!(
            !island_display_title(&bare_sub_act, IslandTitleSurface::Expanded, true)
                .starts_with(" · ")
        );

        let bare_sub_generic = mk_row("codex", "Codex", true, "执行中");
        assert_eq!(
            island_display_title(&bare_sub_generic, IslandTitleSurface::Collapsed, true),
            "审查"
        );
        assert_eq!(
            island_display_title(&bare_sub_generic, IslandTitleSurface::Expanded, true),
            ""
        );

        let icons = BrandIconPool::global();
        let custom = mk_row("custom:mybot", "MyBot · staging", false, "执行中");
        assert!(!island_has_brand_png(&custom.brand_id, icons));
        assert_eq!(
            island_display_title(&custom, IslandTitleSurface::Collapsed, false),
            "MyBot · staging"
        );
        assert_eq!(
            island_display_title(&custom, IslandTitleSurface::Expanded, false),
            "MyBot · staging"
        );
    }

    #[test]
    fn collapsed_sizing_matches_rendered_title_width_exactly() {
        let icons = BrandIconPool::global();
        let mut st = (*fixture_view_state(true, false)).clone();

        // Bare parent compacts well below legacy 176dp minimum.
        st.agents = vec![mk_row("claude_code", "Claude", false, "执行中")];
        let bare = compute_collapsed_layout(&st, 0, icons);
        assert!(bare.display_title.is_empty());
        assert!(bare.target_w_dp < 136.0, "bare w={}", bare.target_w_dp);

        // Stripped row sizing == rendered title slot width (0px drift).
        st.agents = vec![mk_row(
            "antigravity",
            "Antigravity · grampus",
            false,
            "执行中",
        )];
        let stripped = compute_collapsed_layout(&st, 0, icons);
        assert_eq!(stripped.display_title, "grampus");
        let rendered_rx = stripped.target_w_dp as f32 - 12.0 - stripped.pill_w - 6.0;
        let rendered_title_w = rendered_rx - 51.0;
        assert!(
            (rendered_title_w - stripped.title_w).abs() <= 0.01,
            "sizing/render drift: rendered={rendered_title_w} sized={}",
            stripped.title_w
        );
    }
}
