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

#[allow(clippy::too_many_arguments)]
pub(in crate::main_window) fn draw_history_mode_and_range_bars(
    pm: &mut tiny_skia::PixmapMut<'_>,
    texts: &mut Vec<crate::main_window::controls::TextBufItem>,
    hits: &mut Vec<crate::main_window::controls::HitRegion>,
    ht: &HistoryTabState,
    origin_x: f32,
    y: f32,
    content_w: f32,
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
    let rw = if ht.mode == HistoryMode::Metered {
        (content_w - 118.0 - 96.0).clamp(120.0, 240.0)
    } else {
        (content_w - 118.0).clamp(120.0, 240.0)
    };
    draw_segmented_bar(
        pm,
        texts,
        hits,
        origin_x + 116.0,
        y,
        rw,
        tb_h,
        8.0,
        scale,
        &range_items,
        r_idx,
        None,
        None,
        palette,
    );
    let metric_dd_x = origin_x + 116.0 + rw + 6.0;
    let metric_dd_w = (origin_x + content_w - metric_dd_x).max(0.0);
    (metric_dd_x, metric_dd_w)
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
            (origin_x + content_w - metric_dd_x).clamp(112.0, 180.0),
        ),
        HistoryMode::Plans => (
            origin_x + 176.0,
            metric_dd_y + tb_h * 2.0 + 8.0,
            (content_w - 176.0).clamp(112.0, 180.0),
        ),
        HistoryMode::Metered => (origin_x + 92.0, metric_dd_y + tb_h * 2.0 + 8.0, 156.0),
    };
    crate::main_window::history_table::draw_history_account_popup(
        pm, texts, hits, state, history, ht, icons, is_dark, ax, ay, aw, scale, palette,
    );
}
