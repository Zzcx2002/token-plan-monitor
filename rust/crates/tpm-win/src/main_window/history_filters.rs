#![forbid(unsafe_code)]

//! End-to-end History multi-account scoping helpers (`P2-7`), kept out of `tab_history.rs`
//! so `tab_history.rs` stays strictly `<= 600 LOC`.

use std::borrow::Cow;

use crate::main_window::history_table::HistoryTabState;
use crate::state::ViewState;
use crate::state_m3::{HistoryCycle, HistoryMode, HistoryViewData};

/// Return available `(account_id, display_label)` options for the active History mode.
pub(super) fn history_account_options(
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
pub(super) fn active_account_filter(ht: &HistoryTabState) -> Option<&str> {
    match ht.mode {
        HistoryMode::Plans => ht.account_filter.as_deref(),
        HistoryMode::Metered => ht.metered_account_filter.as_deref(),
    }
}

/// Auto-reset stale/deleted/disabled account filters in `HistoryTabState` back to `None`
/// (`"全部账号"`), preventing empty dead-ends when an account is removed or the dropdown hides.
pub(super) fn sanitize_history_account_filters(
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
pub(super) fn draw_history_mode_and_range_bars(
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
pub(super) fn draw_history_account_popup_for_layout(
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

/// Compute a lightweight fingerprint over slice lengths plus boundary timestamps/values
/// so same-length refreshes never hit a stale cached `Arc<HistoryViewData>`.
fn history_data_fingerprint(h: &HistoryViewData) -> u64 {
    use std::hash::{Hash, Hasher};
    let mut hasher = std::collections::hash_map::DefaultHasher::new();
    h.cycles.len().hash(&mut hasher);
    for c in [
        h.cycles.first(),
        (h.cycles.len() > 2)
            .then(|| h.cycles.get(h.cycles.len() / 2))
            .flatten(),
        h.cycles.last(),
    ]
    .into_iter()
    .flatten()
    {
        c.account_id.hash(&mut hasher);
        c.samples.len().hash(&mut hasher);
        for s in [
            c.samples.first(),
            (c.samples.len() > 2)
                .then(|| c.samples.get(c.samples.len() / 2))
                .flatten(),
            c.samples.last(),
        ]
        .into_iter()
        .flatten()
        {
            s.timestamp_label.hash(&mut hasher);
            s.remaining_pct.to_bits().hash(&mut hasher);
            s.used_pct.to_bits().hash(&mut hasher);
        }
    }
    h.metered_points.len().hash(&mut hasher);
    for p in [
        h.metered_points.first(),
        (h.metered_points.len() > 2)
            .then(|| h.metered_points.get(h.metered_points.len() / 2))
            .flatten(),
        h.metered_points.last(),
    ]
    .into_iter()
    .flatten()
    {
        p.bucket.hash(&mut hasher);
        p.cost_dec.mantissa().hash(&mut hasher);
        p.cost_dec.scale().hash(&mut hasher);
        p.dims.total().hash(&mut hasher);
        p.cache_rate_pct.to_bits().hash(&mut hasher);
    }
    h.metered_points_by_account.len().hash(&mut hasher);
    h.threshold_pct.to_bits().hash(&mut hasher);
    h.daily_budget.map(f64::to_bits).hash(&mut hasher);
    hasher.finish()
}

/// Return a cached `Arc<HistoryViewData>` when an account filter is active,
/// eliminating per-scroll-frame cloning of `HistoryViewData`.
pub(super) fn scope_history_cached(
    h: &HistoryViewData,
    ht: &mut HistoryTabState,
) -> Option<std::sync::Arc<HistoryViewData>> {
    let filtered = match ht.mode {
        HistoryMode::Plans => ht.account_filter.is_some(),
        HistoryMode::Metered => ht.metered_account_filter.is_some(),
    };
    if !filtered {
        ht.cached_scoped_key = None;
        ht.cached_scoped_data = None;
        return None;
    }
    let key = (
        ht.mode,
        ht.account_filter.clone(),
        ht.metered_account_filter.clone(),
        history_data_fingerprint(h),
    );
    if ht.cached_scoped_key.as_ref() == Some(&key) {
        if let Some(ref arc) = ht.cached_scoped_data {
            return Some(std::sync::Arc::clone(arc));
        }
    }
    let owned = scope_history(h, ht).into_owned();
    let arc = std::sync::Arc::new(owned);
    ht.cached_scoped_key = Some(key);
    ht.cached_scoped_data = Some(std::sync::Arc::clone(&arc));
    Some(arc)
}

/// Scope `HistoryViewData` to the selected account when `account_filter` is `Some`,
/// or borrow the full history unchanged when `"全部账号"` (`None`) is selected.
pub(super) fn scope_history<'a>(
    h: &'a HistoryViewData,
    ht: &HistoryTabState,
) -> Cow<'a, HistoryViewData> {
    match ht.mode {
        HistoryMode::Plans => {
            let Some(acc_id) = ht.account_filter.as_deref() else {
                return Cow::Borrowed(h);
            };
            let mut cycles: Vec<HistoryCycle> = h
                .cycles
                .iter()
                .filter(|c| c.account_id.as_deref() == Some(acc_id))
                .cloned()
                .collect();
            let total: usize = cycles.iter().map(|c| c.samples.len()).sum();
            let denom = total.max(2) - 1;
            let mut idx = 0usize;
            let mut reset_marks_x = Vec::new();
            for (ci, c) in cycles.iter_mut().enumerate() {
                if ci > 0 {
                    reset_marks_x.push(idx as f64 / denom as f64);
                }
                for s in &mut c.samples {
                    s.x_norm = idx as f64 / denom as f64;
                    idx += 1;
                }
            }
            Cow::Owned(HistoryViewData {
                cycles,
                reset_marks_x,
                threshold_pct: h.threshold_pct,
                metered_points: h.metered_points.clone(),
                metered_points_by_account: h.metered_points_by_account.clone(),
                metered_account_options: h.metered_account_options.clone(),
                daily_budget: h.daily_budget,
                currency_symbol: h.currency_symbol.clone(),
                unit_label: h.unit_label.clone(),
            })
        }
        HistoryMode::Metered => {
            let Some(acc_id) = ht.metered_account_filter.as_deref() else {
                return Cow::Borrowed(h);
            };
            let metered_points = h
                .metered_points_by_account
                .get(acc_id)
                .cloned()
                .unwrap_or_default();
            Cow::Owned(HistoryViewData {
                cycles: h.cycles.clone(),
                reset_marks_x: h.reset_marks_x.clone(),
                threshold_pct: h.threshold_pct,
                metered_points,
                metered_points_by_account: h.metered_points_by_account.clone(),
                metered_account_options: h.metered_account_options.clone(),
                daily_budget: h.daily_budget,
                currency_symbol: h.currency_symbol.clone(),
                unit_label: h.unit_label.clone(),
            })
        }
    }
}

pub(super) fn sort_plan_rows(
    list: &mut [(usize, &crate::state_m3::HistorySample)],
    col: usize,
    asc: bool,
) {
    use crate::main_window::tab_tokens::chart_axis::parse_timestamp_sort_key;
    tpm_core::small_sort::sort_by(list, |a, b| {
        let ord = match col {
            1 => a.1.remaining_pct.total_cmp(&b.1.remaining_pct),
            2 => a.1.used_pct.total_cmp(&b.1.used_pct),
            3 => {
                a.1.absolute_label
                    .as_deref()
                    .unwrap_or("")
                    .cmp(b.1.absolute_label.as_deref().unwrap_or(""))
            }
            _ => std::cmp::Ordering::Equal,
        }
        .then_with(|| {
            parse_timestamp_sort_key(&a.1.timestamp_label)
                .cmp(&parse_timestamp_sort_key(&b.1.timestamp_label))
        })
        .then(a.0.cmp(&b.0));
        if asc {
            ord
        } else {
            ord.reverse()
        }
    });
}

pub(super) fn sort_metered_rows(
    list: &mut [&crate::state_m3::MeteredHistoryPoint],
    col: usize,
    asc: bool,
) {
    use crate::main_window::tab_tokens::chart_axis::parse_timestamp_sort_key;
    tpm_core::small_sort::sort_by(list, |a, b| {
        let ord = match col {
            1 => a.is_official.cmp(&b.is_official),
            2 => a.cost_dec.cmp(&b.cost_dec),
            3 => a.dims.total().cmp(&b.dims.total()),
            4 => a.cache_rate_pct.total_cmp(&b.cache_rate_pct),
            _ => std::cmp::Ordering::Equal,
        }
        .then_with(|| parse_timestamp_sort_key(&a.bucket).cmp(&parse_timestamp_sort_key(&b.bucket)))
        .then_with(|| a.bucket.cmp(&b.bucket))
        .then_with(|| a.is_official.cmp(&b.is_official))
        .then_with(|| a.cost_dec.cmp(&b.cost_dec))
        .then_with(|| a.dims.total().cmp(&b.dims.total()))
        .then_with(|| a.cache_rate_pct.total_cmp(&b.cache_rate_pct));
        if asc {
            ord
        } else {
            ord.reverse()
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::state_m3::{HistorySample, MeteredHistoryPoint, TokenDims};
    use rust_decimal::Decimal;

    fn sample(ts: &str, rem: f64) -> HistorySample {
        HistorySample {
            timestamp_label: ts.to_string(),
            x_norm: 0.5,
            remaining_pct: rem,
            used_pct: 100.0 - rem,
            absolute_label: None,
        }
    }

    fn metered_pt(bucket: &str, cost: i64) -> MeteredHistoryPoint {
        MeteredHistoryPoint {
            bucket: bucket.to_string(),
            is_official: false,
            cost: cost as f64,
            cost_dec: Decimal::from(cost),
            dims: TokenDims {
                input: 100,
                ..TokenDims::default()
            },
            cache_rate_pct: 0.0,
        }
    }

    #[test]
    fn scope_history_filters_plan_and_metered_accounts_and_restores_all() {
        let mut by_acc = std::collections::BTreeMap::new();
        by_acc.insert("m_a".to_string(), vec![metered_pt("2026-12-20", 12)]);
        by_acc.insert("m_b".to_string(), vec![metered_pt("2026-12-20", 34)]);
        let h = HistoryViewData {
            cycles: vec![
                HistoryCycle {
                    account_id: Some("p_a".to_string()),
                    samples: vec![sample("10:00", 80.0), sample("11:00", 60.0)],
                },
                HistoryCycle {
                    account_id: Some("p_b".to_string()),
                    samples: vec![sample("12:00", 40.0)],
                },
            ],
            metered_points: vec![metered_pt("2026-12-20", 46)],
            metered_points_by_account: by_acc,
            metered_account_options: vec![
                ("m_a".to_string(), "DeepSeek".to_string()),
                ("m_b".to_string(), "Bailian".to_string()),
            ],
            ..HistoryViewData::default()
        };

        let mut ht = HistoryTabState::default();
        assert_eq!(scope_history(&h, &ht).cycles.len(), 2);

        ht.account_filter = Some("p_a".to_string());
        let pa = scope_history(&h, &ht);
        assert_eq!(pa.cycles.len(), 1);
        assert_eq!(pa.cycles[0].account_id.as_deref(), Some("p_a"));
        assert_eq!(pa.cycles[0].samples[0].x_norm, 0.0);
        assert_eq!(pa.cycles[0].samples[1].x_norm, 1.0);

        ht.account_filter = None;
        assert_eq!(scope_history(&h, &ht).cycles.len(), 2);

        ht.mode = HistoryMode::Metered;
        assert_eq!(
            scope_history(&h, &ht).metered_points[0].cost_dec,
            Decimal::from(46)
        );

        ht.metered_account_filter = Some("m_b".to_string());
        let mb = scope_history(&h, &ht);
        assert_eq!(mb.metered_points.len(), 1);
        assert_eq!(mb.metered_points[0].cost_dec, Decimal::from(34));

        ht.metered_account_filter = None;
        assert_eq!(
            scope_history(&h, &ht).metered_points[0].cost_dec,
            Decimal::from(46)
        );
    }

    #[test]
    fn sanitize_resets_stale_deleted_account_filters_to_all() {
        let state = crate::state::fixture_m3_view_state(true);
        let h = HistoryViewData {
            metered_account_options: vec![("m_live".to_string(), "Live".to_string())],
            ..HistoryViewData::default()
        };
        let mut ht = HistoryTabState {
            account_filter: Some("deleted_plan".to_string()),
            metered_account_filter: Some("deleted_metered".to_string()),
            ..HistoryTabState::default()
        };
        sanitize_history_account_filters(&state, &h, &mut ht);
        assert_eq!(ht.account_filter, None);
        assert_eq!(ht.metered_account_filter, None);
    }

    #[test]
    fn history_keeps_independent_reset_cycles_and_exports_safe_csv_json() {
        let state = crate::state::fixture_m3_view_state(true);
        let cycles = state
            .m3
            .as_ref()
            .map(|m| m.history.cycles.len())
            .unwrap_or(0);
        assert!(cycles >= 2, "reset cycles must stay split independently");
        let mut ht = HistoryTabState::default();
        let plan_csv = ht.export_csv(&state);
        assert!(plan_csv.starts_with('\u{FEFF}'));
        ht.mode = HistoryMode::Metered;
        let met_json = ht.export_json(&state);
        assert!(met_json.contains("\"official\""));
        assert!(met_json.contains("\"estimated\""));
    }

    #[test]
    fn scope_history_cached_invalidates_on_same_length_update() {
        let mut h = HistoryViewData {
            cycles: vec![HistoryCycle {
                account_id: Some("a1".to_string()),
                samples: vec![crate::state_m3::HistorySample {
                    timestamp_label: "10:00".to_string(),
                    x_norm: 0.0,
                    remaining_pct: 80.0,
                    used_pct: 20.0,
                    absolute_label: None,
                }],
            }],
            ..HistoryViewData::default()
        };
        let mut ht = HistoryTabState {
            account_filter: Some("a1".to_string()),
            ..HistoryTabState::default()
        };
        let first = scope_history_cached(&h, &mut ht);
        let second = scope_history_cached(&h, &mut ht);
        assert!(matches!(
            (first.as_ref(), second.as_ref()),
            (Some(a), Some(b)) if std::sync::Arc::ptr_eq(a, b)
        ));
        // Mutate value in-place keeping slice length identical.
        h.cycles[0].samples[0].remaining_pct = 55.0;
        let third = scope_history_cached(&h, &mut ht);
        assert!(matches!(
            (first.as_ref(), third.as_ref()),
            (Some(a), Some(c)) if !std::sync::Arc::ptr_eq(a, c)
        ));
        assert_eq!(
            third.as_ref().map(|d| d.cycles[0].samples[0].remaining_pct),
            Some(55.0)
        );
    }

    #[test]
    fn history_exports_and_wheel_honor_account_and_window_kind() {
        let mut st = (*crate::state::fixture_m3_view_state(true)).clone();
        if let Some(m3) = st.m3.as_mut().map(std::sync::Arc::make_mut) {
            let mut by_acc = std::collections::BTreeMap::new();
            by_acc.insert("m_a".to_string(), vec![metered_pt("2026-12-20", 12)]);
            by_acc.insert("m_b".to_string(), vec![metered_pt("2026-12-20", 34)]);
            m3.history = HistoryViewData {
                cycles: vec![
                    HistoryCycle {
                        account_id: Some("p_a".to_string()),
                        samples: vec![
                            HistorySample {
                                timestamp_label: "10:00".to_string(),
                                absolute_label: Some("5h · 10/100".to_string()),
                                ..sample("10:00", 80.0)
                            },
                            HistorySample {
                                timestamp_label: "11:00".to_string(),
                                absolute_label: Some("7d · 20/100".to_string()),
                                ..sample("11:00", 60.0)
                            },
                        ],
                    },
                    HistoryCycle {
                        account_id: Some("p_b".to_string()),
                        samples: vec![HistorySample {
                            timestamp_label: "12:00".to_string(),
                            absolute_label: Some("5h · 30/100".to_string()),
                            ..sample("12:00", 40.0)
                        }],
                    },
                ],
                metered_points: vec![metered_pt("2026-12-20", 46)],
                metered_points_by_account: by_acc,
                metered_account_options: vec![
                    ("m_a".to_string(), "DeepSeek".to_string()),
                    ("m_b".to_string(), "Bailian".to_string()),
                ],
                ..HistoryViewData::default()
            };
        }
        let mut ht = HistoryTabState {
            range: crate::state_m3::HistoryRange::Days90,
            account_filter: Some("p_a".to_string()),
            window_kind: 1,
            ..HistoryTabState::default()
        };
        let p_csv = ht.export_csv(&st);
        assert!(p_csv.contains("5h") && !p_csv.contains("7d") && !p_csv.contains("12:00"));
        let p_json = ht.export_json(&st);
        assert!(p_json.contains("5h") && !p_json.contains("7d") && !p_json.contains("12:00"));

        ht.mode = HistoryMode::Metered;
        ht.metered_account_filter = Some("m_b".to_string());
        let m_csv = ht.export_csv(&st);
        assert!(m_csv.contains(",34,") && !m_csv.contains(",12,") && !m_csv.contains(",46,"));
    }
}
