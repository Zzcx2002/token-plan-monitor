#![forbid(unsafe_code)]

//! History toolbar layout, account filter option helpers, and account dropdown popup
//! (extracted from `history_filters.rs` in Wave R11 pre-split).

use crate::main_window::history_table::HistoryTabState;
use crate::state::ViewState;
use crate::state_m3::{HistoryMode, HistoryViewData};

/// Return available `(account_id, display_label)` options for the active History mode.
pub(in crate::main_window) fn history_account_options(
    state: &ViewState,
    history: &HistoryViewData,
    mode: HistoryMode,
) -> Vec<(String, String)> {
    match mode {
        HistoryMode::Plans => state
            .accounts
            .iter()
            .map(|a| (a.id.clone(), a.name.clone()))
            .collect(),
        HistoryMode::Metered => history.metered_account_options.clone(),
    }
}

/// Return the active account filter for `ht.mode`.
pub(in crate::main_window) fn active_account_filter(ht: &HistoryTabState) -> Option<&str> {
    match ht.mode {
        HistoryMode::Plans => ht.account_filter.as_deref(),
        HistoryMode::Metered => ht.metered_account_filter.as_deref(),
    }
}

/// Auto-reset stale/deleted/disabled account filters in `HistoryTabState` back to `None`
/// (`"全部账号"`), preventing empty dead-ends when an account is removed or the dropdown hides.
pub(in crate::main_window) fn sanitize_history_account_filters(
    state: &ViewState,
    history: &HistoryViewData,
    ht: &mut HistoryTabState,
) {
    if let Some(ref id) = ht.account_filter {
        if !state.accounts.iter().any(|a| a.id == *id) {
            ht.account_filter = None;
        }
    }
    if let Some(ref id) = ht.metered_account_filter {
        if !history
            .metered_account_options
            .iter()
            .any(|(oid, _)| oid == id)
        {
            ht.metered_account_filter = None;
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) struct HistoryRow1Geom {
    pub range_x: f32,
    pub range_w: f32,
    pub dd_x: f32,
    pub dd_w: f32,
    pub plans_acc_inline: bool,
}

/// Compute History Row 1 geometry, sizing the tail dropdown first to guarantee `range_right <= dd_x - 8.0`.
pub(crate) fn compute_history_row1_layout(
    origin_x: f32,
    content_w: f32,
    mode: HistoryMode,
    acc_opts_len: usize,
) -> HistoryRow1Geom {
    let max_dd_cap = (content_w - 108.0 - 16.0 - 120.0).max(112.0);
    let (dd_w, plans_acc_inline) = match mode {
        HistoryMode::Metered => (
            (content_w * 0.24).clamp(112.0, 180.0).min(max_dd_cap),
            false,
        ),
        HistoryMode::Plans if acc_opts_len > 1 => {
            let p_cap = max_dd_cap.min(220.0);
            let candidate = (content_w * 0.28).clamp(140.0_f32.min(p_cap), p_cap);
            if content_w >= 108.0 + 16.0 + 120.0 + candidate {
                (candidate, true)
            } else {
                (0.0, false)
            }
        }
        HistoryMode::Plans => (0.0, false),
    };
    let range_x = origin_x + 116.0;
    let range_w = (content_w - 108.0 - 16.0 - dd_w).clamp(120.0, 320.0);
    let dd_x = (origin_x + content_w - dd_w).max(range_x + range_w + 8.0);
    HistoryRow1Geom {
        range_x,
        range_w,
        dd_x,
        dd_w,
        plans_acc_inline,
    }
}

/// Compute panic-proof History Metered Row 2 account dropdown width (`156..=240dp` when `cw >= 248dp`).
pub(crate) fn compute_history_metered_acc_w(content_w: f32) -> f32 {
    let avail = (content_w - 92.0).max(80.0);
    avail.clamp(156.0_f32.min(avail), 240.0)
}

#[allow(clippy::too_many_arguments)]
pub(in crate::main_window) fn draw_history_mode_and_range_bars_with_acc(
    pm: &mut tiny_skia::PixmapMut<'_>,
    texts: &mut Vec<crate::main_window::controls::TextBufItem>,
    hits: &mut Vec<crate::main_window::controls::HitRegion>,
    ht: &HistoryTabState,
    origin_x: f32,
    y: f32,
    content_w: f32,
    acc_opts_len: usize,
    scale: f32,
    palette: &tpm_core::presentation::SemanticPalette,
) -> (f32, f32) {
    use crate::main_window::controls::{draw_segmented_bar, HitAction};
    use crate::state_m3::HistoryRange;
    let tb_h = if content_w < 460.0 { 26.0 } else { 28.0 };
    draw_segmented_bar(
        pm,
        texts,
        hits,
        origin_x,
        y,
        108.0,
        tb_h,
        8.0,
        scale,
        &[
            ("套餐", HitAction::SelectHistoryMode(HistoryMode::Plans)),
            ("按量", HitAction::SelectHistoryMode(HistoryMode::Metered)),
        ],
        if ht.mode == HistoryMode::Plans { 0 } else { 1 },
        None,
        None,
        palette,
    );
    let range_items: Vec<(&str, HitAction)> = HistoryRange::ALL
        .iter()
        .map(|r| (r.label(), HitAction::SelectHistoryRange(*r)))
        .collect();
    let r_idx = HistoryRange::ALL
        .iter()
        .position(|r| *r == ht.range)
        .unwrap_or(1);
    let row1 = compute_history_row1_layout(origin_x, content_w, ht.mode, acc_opts_len);
    draw_segmented_bar(
        pm,
        texts,
        hits,
        row1.range_x,
        y,
        row1.range_w,
        tb_h,
        8.0,
        scale,
        &range_items,
        r_idx,
        None,
        None,
        palette,
    );
    (row1.dd_x, row1.dd_w)
}

/// Draw the History account dropdown popup aligned to inline Plans, row-2 Plans, or Metered row-2.
#[allow(clippy::too_many_arguments)]
pub(in crate::main_window) fn draw_history_account_popup_for_layout(
    pm: &mut tiny_skia::PixmapMut<'_>,
    texts: &mut Vec<crate::main_window::controls::TextBufItem>,
    hits: &mut Vec<crate::main_window::controls::HitRegion>,
    state: &ViewState,
    history: &HistoryViewData,
    ht: &HistoryTabState,
    icons: &crate::render::brand_icons::BrandIconPool,
    is_dark: bool,
    origin_x: f32,
    content_w: f32,
    metric_dd_x: f32,
    metric_dd_y: f32,
    plans_acc_inline: bool,
    scale: f32,
    palette: &tpm_core::presentation::SemanticPalette,
) {
    let tb_h = if content_w < 460.0 { 26.0 } else { 28.0 };
    let (ax, ay, aw) = match ht.mode {
        HistoryMode::Plans if plans_acc_inline => (
            metric_dd_x,
            metric_dd_y + tb_h + 2.0,
            compute_history_row1_layout(origin_x, content_w, ht.mode, 2).dd_w,
        ),
        HistoryMode::Plans => (
            origin_x + 176.0,
            metric_dd_y + tb_h * 2.0 + 8.0,
            (content_w - 176.0).clamp(112.0, 220.0),
        ),
        HistoryMode::Metered => (
            origin_x + 92.0,
            metric_dd_y + tb_h * 2.0 + 8.0,
            compute_history_metered_acc_w(content_w),
        ),
    };
    crate::main_window::history_table::draw_history_account_popup(
        pm, texts, hits, state, history, ht, icons, is_dark, ax, ay, aw, scale, palette,
    );
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::main_window::history_metered::metered_history_bar_w;

    #[test]
    fn history_toolbar_sweep_540_to_1920_has_zero_overlap_and_bounded_bars() {
        for win_w in (540..=1920).step_by(20) {
            let sb_w = if win_w < 800 { 56.0_f32 } else { 184.0_f32 };
            let cw = win_w as f32 - sb_w - 32.0;
            let ox = sb_w + 16.0;

            let m = compute_history_row1_layout(ox, cw, HistoryMode::Metered, 3);
            assert!(m.range_x + m.range_w <= m.dd_x - 8.0 + 0.01);
            assert!((112.0..=180.0).contains(&m.dd_w));
            let acc_w = compute_history_metered_acc_w(cw);
            assert!((156.0..=240.0).contains(&acc_w));

            let p = compute_history_row1_layout(ox, cw, HistoryMode::Plans, 3);
            if p.plans_acc_inline {
                assert!(p.range_x + p.range_w <= p.dd_x - 8.0 + 0.01);
                assert!((140.0..=220.0).contains(&p.dd_w));
            }

            let bw = metered_history_bar_w((cw - 58.0).max(80.0), 1);
            assert!((3.0..=52.0).contains(&bw));
        }
    }
}
