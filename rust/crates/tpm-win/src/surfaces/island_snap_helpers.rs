#![forbid(unsafe_code)]

//! Pure geometry, grouping, color, and dock coordinate helpers extracted from `island_snap.rs`.

use std::collections::BTreeSet;

use tiny_skia::Color;
use tpm_core::presentation::{clamp_island_position, SemanticPalette};

use crate::render::layout_kit::{format_pct_rounded, phase_visual};
use crate::state::{AgentPhase, AgentRowView, ViewState};
use crate::surfaces::hex_rgba;

#[cfg_attr(not(test), allow(dead_code))]
pub(in crate::surfaces) fn ease_snap(t: f32) -> f32 {
    tpm_core::presentation::motion::cubic_bezier(0.25, 1.0, 0.5, 1.0, f64::from(t.clamp(0.0, 1.0)))
        .clamp(0.0, 1.0) as f32
}

#[cfg_attr(not(test), allow(dead_code))]
pub(in crate::surfaces) fn ease_indicator(t: f32) -> f32 {
    tpm_core::presentation::motion::cubic_bezier(0.22, 1.0, 0.36, 1.0, f64::from(t.clamp(0.0, 1.0)))
        .clamp(0.0, 1.0) as f32
}

pub(in crate::surfaces) fn format_elapsed(row: &AgentRowView, tick_delta_secs: u64) -> String {
    crate::render::layout_kit::resolve_row_elapsed(row, tick_delta_secs)
}

/// Group rows by stable `group_key` (fallback to deduplicated `row.title`), keeping orphans unindented.
pub(crate) fn visible_rows_with_groups_keyed<'a>(
    agents: &'a [AgentRowView],
    group_keys: &[String],
    collapsed: &BTreeSet<String>,
) -> Vec<(&'a AgentRowView, Option<String>, bool)> {
    let mut out = Vec::with_capacity(agents.len());
    let mut seen: Vec<(&'a str, usize)> = Vec::new();
    let mut cur_parent: Option<String> = None;
    for (i, row) in agents.iter().enumerate() {
        let explicit = group_keys
            .get(i)
            .map(String::as_str)
            .filter(|k| !k.is_empty());
        if !row.is_subagent {
            let key = match explicit {
                Some(k) => k.to_string(),
                None => match seen.iter_mut().find(|(t, _)| *t == row.title) {
                    Some((_, c)) => {
                        *c += 1;
                        format!("{}#{c}", row.title)
                    }
                    None => {
                        seen.push((row.title.as_str(), 1));
                        row.title.clone()
                    }
                },
            };
            cur_parent = Some(key);
            out.push((row, cur_parent.clone(), false));
        } else {
            let same_grp = cur_parent
                .as_deref()
                .is_some_and(|p| group_keys.is_empty() || Some(p) == explicit);
            if !same_grp {
                cur_parent = None;
                out.push((row, None, true));
            } else if !cur_parent.as_deref().is_some_and(|p| collapsed.contains(p)) {
                out.push((row, cur_parent.clone(), false));
            }
        }
    }
    out
}

/// Legacy wrapper grouping by `row.title` when explicit `group_keys` are unavailable.
#[cfg_attr(not(test), allow(dead_code))]
pub(in crate::surfaces) fn visible_rows_with_groups<'a>(
    agents: &'a [AgentRowView],
    collapsed: &BTreeSet<String>,
) -> Vec<(&'a AgentRowView, Option<String>)> {
    visible_rows_with_groups_keyed(agents, &[], collapsed)
        .into_iter()
        .map(|(r, k, _)| (r, k))
        .collect()
}

pub(in crate::surfaces) fn tone_colors(
    tone: &str,
    pal: &SemanticPalette,
) -> (&'static str, &'static str) {
    match tone {
        "warning" => (pal.status_warning_tint, pal.status_warning_text),
        "info" => (pal.status_info_tint, pal.status_info_text),
        "subagent" => (pal.subagent_surface, pal.subagent),
        "ok" => (pal.status_ok_tint, pal.status_ok_text),
        "waiting" => (pal.status_waiting_tint, pal.status_waiting_text),
        _ => (pal.status_muted_tint, pal.status_muted_text),
    }
}

pub(in crate::surfaces) fn pill_border_color(
    phase: AgentPhase,
    pal: &SemanticPalette,
    approval: bool,
) -> Color {
    if approval {
        Color::from_rgba8(0xFF, 0x9F, 0x0A, 52)
    } else {
        hex_rgba(phase_visual(phase, pal).color_hex, 52)
    }
}

pub(in crate::surfaces) fn has_models_row(state: &ViewState, delta_tokens: u64) -> bool {
    delta_tokens > 0
        || state.metered.live_tok_s > 0.0
        || state
            .m3
            .as_ref()
            .is_some_and(|m| !m.metered_models.is_empty())
}

pub(in crate::surfaces) fn format_cache_hit_label(
    dims: crate::state_m3::TokenDims,
) -> Option<String> {
    (dims.cache_read > 0).then(|| {
        format!(
            "命中 {}",
            format_pct_rounded(dims.cache_hit_rate().clamp(0.0, 100.0))
        )
    })
}

#[derive(Default)]
pub(in crate::surfaces) struct IslandSnapState {
    pub last_dock: Option<(i32, i32, i32, bool)>,
}

pub(in crate::surfaces) fn anchored_toggle_pos(
    pos: (i32, i32),
    old_w: i32,
    new_w: i32,
    new_h: i32,
    work: (i32, i32, i32, i32),
) -> (i32, i32) {
    let anchor_cx = pos.0 as f64 + old_w as f64 * 0.5;
    let raw_x = (anchor_cx - new_w as f64 * 0.5).round() as i32;
    clamp_island_position(raw_x, pos.1, new_w, new_h, work)
}

pub(in crate::surfaces) fn is_primary_work_area(work: (i32, i32, i32, i32)) -> bool {
    work == crate::win32_sys::tray_sys::monitor_work_area_for_point(0, 0)
}

pub(in crate::surfaces) fn top_center_dock(
    w_px: i32,
    h_px: i32,
    compact_w_px: i32,
    work: (i32, i32, i32, i32),
    scale: f64,
) -> (i32, i32, i32) {
    let s = scale.max(0.5);
    let cx = (work.0 + work.2) as f64 * 0.5;
    let dock_y = work.1 + (tpm_core::presentation::ISLAND_TOP_MARGIN_DP as f64 * s).round() as i32;
    let (dx, dy) = clamp_island_position(
        (cx - w_px as f64 * 0.5).round() as i32,
        dock_y,
        w_px,
        h_px,
        work,
    );
    let (cdx, _) = clamp_island_position(
        (cx - compact_w_px as f64 * 0.5).round() as i32,
        dy,
        compact_w_px,
        h_px,
        work,
    );
    (dx, dy, cdx)
}

pub(in crate::surfaces) fn dock_persist_coords(
    is_primary: bool,
    compact_dock_x: i32,
    dock_y: i32,
) -> (Option<i32>, Option<i32>) {
    if is_primary {
        (None, None)
    } else {
        (Some(compact_dock_x), Some(dock_y))
    }
}
