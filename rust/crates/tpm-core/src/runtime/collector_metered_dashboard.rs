#![forbid(unsafe_code)]

//! Bounded Wave R11 dashboard projection built on the background collector thread
//! from `CompactRollup` (zero UI-thread SQLite I/O).

use std::collections::{BTreeMap, BTreeSet, HashMap};

use crate::metered::reconciler_dedup::fixed_offset_from_sec;
use crate::schema::metered::MeteredPreferences;
use chrono::{DateTime, Datelike, Duration, NaiveDate, Utc};
use rust_decimal::prelude::ToPrimitive;
use rust_decimal::Decimal;

use crate::runtime::collector_metered::CompactRollup;
use crate::runtime::collector_metered_agg::{parse_extra_decimal, parse_opt_decimal};
use crate::runtime::collector_metered_balance::{
    add_token_dims, convert_currency_map, format_model_group_meta, DayKey,
};
use crate::runtime::state_dashboard::{
    compute_period_delta_pct, DailyModelSourceCell, DashboardViewData, HeatmapDayCell, HeatmapTier,
    HeroDashboardSummary, HourlyModelSourceCell, HourlyPointView, MiniSparkline, ModelDictEntry,
    SourceDictEntry, WindowKpiSummary, HEATMAP_DAYS, MAX_DAILY_CELLS, MAX_DASHBOARD_MODELS,
    MAX_HOURLY_CELLS, MAX_MODEL_DICT, MAX_SOURCE_DICT, OTHER_MODEL_KEY,
};
use crate::runtime::state_m3::TokenDims;

#[derive(Default)]
struct PeriodAccum {
    dims: TokenDims,
    requests: u64,
    cost: Decimal,
    cache_saved: Decimal,
    models: BTreeSet<String>,
    sources: BTreeSet<String>,
}

fn dec_to_f64(d: Decimal) -> f64 {
    d.to_f64().filter(|v| v.is_finite()).unwrap_or(0.0)
}

fn resolve_effective_daily_budget(prefs: &MeteredPreferences) -> Option<Decimal> {
    let mut sum = Decimal::ZERO;
    let mut any_explicit = false;
    for acc in prefs.accounts.iter().filter(|a| a.enabled) {
        if let Some(b) =
            parse_opt_decimal(acc.daily_budget.as_deref()).filter(|&d| d > Decimal::ZERO)
        {
            sum += b;
            any_explicit = true;
        }
    }
    if any_explicit {
        Some(sum)
    } else {
        parse_extra_decimal(&prefs.extra, "default_daily_budget").filter(|&d| d > Decimal::ZERO)
    }
}

fn build_heatmap(
    rollup: &CompactRollup,
    prefs: &MeteredPreferences,
    today_date: NaiveDate,
    earliest_day: Option<DayKey>,
) -> [HeatmapDayCell; HEATMAP_DAYS] {
    let mut cells = [HeatmapDayCell::default(); HEATMAP_DAYS];
    let mut max_tokens = 0_u64;
    for (idx, cell) in cells.iter_mut().enumerate() {
        let days_ago = (HEATMAP_DAYS - 1 - idx) as i64;
        let date = today_date - Duration::days(days_ago);
        let ymd = (date.year(), date.month(), date.day());
        let (tok, cost_f64, req) = rollup
            .by_day
            .get(&ymd)
            .map(|(cost_map, dims)| {
                (
                    dims.total(),
                    dec_to_f64(convert_currency_map(cost_map, &prefs.fx)),
                    rollup.by_day_requests.get(&ymd).copied().unwrap_or(0),
                )
            })
            .unwrap_or((0, 0.0, 0));
        max_tokens = max_tokens.max(tok);
        *cell = HeatmapDayCell {
            ymd,
            total_tokens: tok,
            cost_f64,
            requests: req,
            tier: HeatmapTier::Zero,
        };
    }
    for cell in &mut cells {
        cell.tier = if earliest_day.is_none_or(|e| cell.ymd < e) {
            HeatmapTier::BeforeCollection
        } else if cell.total_tokens == 0 || max_tokens == 0 {
            HeatmapTier::Zero
        } else {
            let ratio = cell.total_tokens as f64 / max_tokens as f64;
            if ratio <= 0.25 {
                HeatmapTier::Level1
            } else if ratio <= 0.50 {
                HeatmapTier::Level2
            } else if ratio <= 0.75 {
                HeatmapTier::Level3
            } else {
                HeatmapTier::Level4
            }
        };
    }
    cells
}

fn build_dicts_and_sparse_cells(
    rollup: &CompactRollup,
    prefs: &MeteredPreferences,
    today_date: NaiveDate,
) -> (
    Vec<ModelDictEntry>,
    Vec<SourceDictEntry>,
    Vec<DailyModelSourceCell>,
    Vec<HourlyModelSourceCell>,
) {
    let mut model_totals: BTreeMap<String, (u64, String, String)> = BTreeMap::new();
    let mut source_set: BTreeSet<String> = BTreeSet::new();
    for ((ev_day, (model, acc_id, src)), agg) in &rollup.by_group_day {
        let Some(days_ago) = NaiveDate::from_ymd_opt(ev_day.0, ev_day.1, ev_day.2)
            .map(|ed| (today_date - ed).num_days())
        else {
            continue;
        };
        if !(0..90).contains(&days_ago) {
            continue;
        }
        let ent = model_totals
            .entry(model.clone())
            .or_insert_with(|| (0, agg.provider.clone(), acc_id.clone()));
        ent.0 = ent.0.saturating_add(agg.dims.total());
        source_set.insert(src.clone());
    }
    for (_, model, src) in rollup.by_hour_group.keys() {
        model_totals
            .entry(model.clone())
            .or_insert_with(|| (0, String::new(), String::new()));
        source_set.insert(src.clone());
    }
    let mut ranked: Vec<(String, u64, String, String)> = model_totals
        .into_iter()
        .map(|(m, (t, p, a))| (m, t, p, a))
        .collect();
    crate::small_sort::sort_by(&mut ranked, |a, b| {
        b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0))
    });

    let overflow = ranked.len() > MAX_DASHBOARD_MODELS;
    let keep_n = ranked.len().min(MAX_DASHBOARD_MODELS);
    let mut model_dict = Vec::with_capacity((keep_n + usize::from(overflow)).min(MAX_MODEL_DICT));
    let mut model_to_idx: HashMap<String, u16> = HashMap::new();
    for (model, _, prov, acc_id) in ranked.into_iter().take(keep_n) {
        if model_dict.len() + usize::from(overflow) >= MAX_MODEL_DICT {
            break;
        }
        let (brand_id, display_name, _) = format_model_group_meta(&model, &prov, &acc_id, "");
        let idx = model_dict.len() as u16;
        model_dict.push(ModelDictEntry {
            model_key: model.clone(),
            display_name,
            brand_id,
        });
        model_to_idx.insert(model, idx);
    }
    let other_idx = if overflow && model_dict.len() < MAX_MODEL_DICT {
        let idx = model_dict.len() as u16;
        model_dict.push(ModelDictEntry {
            model_key: OTHER_MODEL_KEY.to_string(),
            display_name: "其他模型".to_string(),
            brand_id: String::new(),
        });
        Some(idx)
    } else {
        None
    };

    let mut source_dict = Vec::with_capacity(source_set.len().min(MAX_SOURCE_DICT));
    let mut source_to_idx: HashMap<String, u8> = HashMap::new();
    for src in source_set {
        if source_dict.len() >= MAX_SOURCE_DICT {
            break;
        }
        let (_, _, label) = format_model_group_meta("", "", "", &src);
        let idx = source_dict.len() as u8;
        source_dict.push(SourceDictEntry {
            source_id: src.clone(),
            label,
        });
        source_to_idx.insert(src, idx);
    }

    let mut daily_map: BTreeMap<(u8, u8, u16), DailyModelSourceCell> = BTreeMap::new();
    for ((ev_day, (model, _, src)), agg) in &rollup.by_group_day {
        let Some(days_ago) = NaiveDate::from_ymd_opt(ev_day.0, ev_day.1, ev_day.2)
            .map(|ed| (today_date - ed).num_days())
        else {
            continue;
        };
        if !(0..90).contains(&days_ago) {
            continue;
        }
        let (Some(&source_idx), Some(model_idx)) = (
            source_to_idx.get(src),
            model_to_idx.get(model).copied().or(other_idx),
        ) else {
            continue;
        };
        let cell = daily_map
            .entry((days_ago as u8, source_idx, model_idx))
            .or_insert(DailyModelSourceCell {
                day_offset: days_ago as u8,
                source_idx,
                model_idx,
                ..DailyModelSourceCell::default()
            });
        cell.requests = cell
            .requests
            .saturating_add(agg.requests.min(u32::MAX as u64) as u32);
        add_token_dims(&mut cell.dims, agg.dims);
        cell.cost_f64 += dec_to_f64(convert_currency_map(&agg.cost, &prefs.fx));
        cell.cache_saved_f64 += dec_to_f64(convert_currency_map(&agg.cache_saved, &prefs.fx));
    }
    let mut daily_cells: Vec<DailyModelSourceCell> = daily_map.into_values().collect();
    crate::small_sort::sort_by(&mut daily_cells, |a, b| {
        a.day_offset
            .cmp(&b.day_offset)
            .then_with(|| b.dims.total().cmp(&a.dims.total()))
            .then_with(|| a.model_idx.cmp(&b.model_idx))
            .then_with(|| a.source_idx.cmp(&b.source_idx))
    });
    daily_cells.truncate(MAX_DAILY_CELLS);

    let mut hourly_map: BTreeMap<(u8, u8, u16), HourlyModelSourceCell> = BTreeMap::new();
    for ((hour, model, src), agg) in &rollup.by_hour_group {
        let (Some(&source_idx), Some(model_idx)) = (
            source_to_idx.get(src),
            model_to_idx.get(model).copied().or(other_idx),
        ) else {
            continue;
        };
        let h = (*hour).min(23);
        let cell = hourly_map
            .entry((h, source_idx, model_idx))
            .or_insert(HourlyModelSourceCell {
                hour: h,
                source_idx,
                model_idx,
                ..HourlyModelSourceCell::default()
            });
        cell.requests = cell
            .requests
            .saturating_add(agg.requests.min(u32::MAX as u64) as u32);
        add_token_dims(&mut cell.dims, agg.dims);
        cell.cost_f64 += dec_to_f64(convert_currency_map(&agg.cost, &prefs.fx));
        cell.cache_saved_f64 += dec_to_f64(convert_currency_map(&agg.cache_saved, &prefs.fx));
    }
    let mut hourly_cells: Vec<HourlyModelSourceCell> = hourly_map.into_values().collect();
    crate::small_sort::sort_by(&mut hourly_cells, |a, b| {
        a.hour
            .cmp(&b.hour)
            .then_with(|| b.dims.total().cmp(&a.dims.total()))
            .then_with(|| a.model_idx.cmp(&b.model_idx))
            .then_with(|| a.source_idx.cmp(&b.source_idx))
    });
    hourly_cells.truncate(MAX_HOURLY_CELLS);

    (model_dict, source_dict, daily_cells, hourly_cells)
}

pub(crate) fn build_dashboard_projection(
    rollup: &CompactRollup,
    prefs: &MeteredPreferences,
    now: DateTime<Utc>,
    local_tz_offset_sec: i32,
) -> DashboardViewData {
    let local_now = now.with_timezone(&fixed_offset_from_sec(local_tz_offset_sec));
    let Some(today_date) =
        NaiveDate::from_ymd_opt(local_now.year(), local_now.month(), local_now.day())
    else {
        return DashboardViewData::default();
    };
    let earliest_day = rollup.by_day.keys().next().copied();
    let earliest_days_ago = earliest_day.and_then(|(y, m, d)| {
        NaiveDate::from_ymd_opt(y, m, d).map(|ed| (today_date - ed).num_days().max(0))
    });

    let mut cur: [PeriodAccum; 4] = Default::default();
    let mut prev: [PeriodAccum; 4] = Default::default();
    let spans: [i64; 4] = [1, 7, 30, 90];

    for ((ev_day, (model, _, src)), agg) in &rollup.by_group_day {
        let Some(days_ago) = NaiveDate::from_ymd_opt(ev_day.0, ev_day.1, ev_day.2)
            .map(|ed| (today_date - ed).num_days())
        else {
            continue;
        };
        if days_ago < 0 {
            continue;
        }
        let cost = convert_currency_map(&agg.cost, &prefs.fx);
        let saved = convert_currency_map(&agg.cache_saved, &prefs.fx);
        for (wi, &span) in spans.iter().enumerate() {
            let slot = if days_ago < span {
                &mut cur[wi]
            } else if days_ago < span * 2 {
                &mut prev[wi]
            } else {
                continue;
            };
            add_token_dims(&mut slot.dims, agg.dims);
            slot.requests = slot.requests.saturating_add(agg.requests);
            slot.cost += cost;
            slot.cache_saved += saved;
            if agg.dims.total() > 0 || agg.requests > 0 {
                slot.models.insert(model.clone());
                slot.sources.insert(src.clone());
            }
        }
    }

    let today_hourly: [HourlyPointView; 24] = std::array::from_fn(|h| {
        let b = &rollup.today_hours[h];
        HourlyPointView {
            dims: b.dims,
            cost: convert_currency_map(&b.cost, &prefs.fx),
            cache_saved: convert_currency_map(&b.cache_saved, &prefs.fx),
            requests: b.requests,
        }
    });
    let today_tok_raw: Vec<f64> = today_hourly.iter().map(|p| p.dims.total() as f64).collect();
    let today_cost_raw: Vec<f64> = today_hourly.iter().map(|p| dec_to_f64(p.cost)).collect();
    let today_hit_raw: Vec<f64> = today_hourly
        .iter()
        .map(|p| p.dims.cache_hit_rate())
        .collect();
    let today_req_raw: Vec<f64> = today_hourly.iter().map(|p| p.requests as f64).collect();

    let windows: [WindowKpiSummary; 4] = std::array::from_fn(|wi| {
        let span = spans[wi];
        let has_prev = earliest_days_ago.is_some_and(|d| d >= span);
        let (c, p) = (&cur[wi], &prev[wi]);
        let (cur_tok, prev_tok) = (c.dims.total(), p.dims.total());
        let (cur_hit, prev_hit) = (c.dims.cache_hit_rate(), p.dims.cache_hit_rate());
        let (spark_tokens, spark_cost, spark_cache_hit, spark_activity) = if wi == 0 {
            (
                MiniSparkline::from_raw(&today_tok_raw),
                MiniSparkline::from_raw(&today_cost_raw),
                MiniSparkline::from_raw(&today_hit_raw),
                MiniSparkline::from_raw(&today_req_raw),
            )
        } else {
            let n = span as usize;
            let (mut st, mut sc, mut sh, mut sa) = (
                Vec::with_capacity(n),
                Vec::with_capacity(n),
                Vec::with_capacity(n),
                Vec::with_capacity(n),
            );
            for off in (0..span).rev() {
                let d = today_date - Duration::days(off);
                let ymd = (d.year(), d.month(), d.day());
                if let Some((cmap, dims)) = rollup.by_day.get(&ymd) {
                    st.push(dims.total() as f64);
                    sc.push(dec_to_f64(convert_currency_map(cmap, &prefs.fx)));
                    sh.push(dims.cache_hit_rate());
                    sa.push(rollup.by_day_requests.get(&ymd).copied().unwrap_or(0) as f64);
                } else {
                    st.push(0.0);
                    sc.push(0.0);
                    sh.push(0.0);
                    sa.push(0.0);
                }
            }
            (
                MiniSparkline::from_raw(&st),
                MiniSparkline::from_raw(&sc),
                MiniSparkline::from_raw(&sh),
                MiniSparkline::from_raw(&sa),
            )
        };
        WindowKpiSummary {
            dims: c.dims,
            total_tokens: cur_tok,
            requests: c.requests,
            cost: c.cost,
            cache_saved_cost: c.cache_saved,
            cache_hit_rate_pct: cur_hit as f32,
            active_models: c.models.len().min(u16::MAX as usize) as u16,
            active_sources: c.sources.len().min(u16::MAX as usize) as u16,
            tokens_delta_pct: compute_period_delta_pct(cur_tok as f64, prev_tok as f64, has_prev),
            cost_delta_pct: compute_period_delta_pct(
                dec_to_f64(c.cost),
                dec_to_f64(p.cost),
                has_prev,
            ),
            cache_hit_delta_pct: compute_period_delta_pct(cur_hit, prev_hit, has_prev),
            active_models_delta_pct: compute_period_delta_pct(
                c.models.len() as f64,
                p.models.len() as f64,
                has_prev,
            ),
            daily_avg_cost: c.cost / Decimal::from(span),
            spark_tokens,
            spark_cost,
            spark_cache_hit,
            spark_activity,
        }
    });

    let effective_daily_budget = resolve_effective_daily_budget(prefs);
    let today_cost = convert_currency_map(&rollup.total_today_cost, &prefs.fx);
    let today_cache_saved = convert_currency_map(&rollup.total_today_cache_saved, &prefs.fx);
    let daily_budget_pct = effective_daily_budget
        .and_then(|b| b.to_f64().filter(|&bf| bf > 0.0))
        .and_then(|bf| {
            let pct = dec_to_f64(today_cost) / bf * 100.0;
            pct.is_finite().then_some(pct as f32)
        });
    let heatmap = build_heatmap(rollup, prefs, today_date, earliest_day);
    let (model_dict, source_dict, daily_cells, hourly_cells) =
        build_dicts_and_sparse_cells(rollup, prefs, today_date);

    DashboardViewData {
        ui_prefs: Default::default(),
        hero: HeroDashboardSummary {
            effective_daily_budget,
            today_cost,
            today_cache_saved,
            daily_budget_pct,
            ..Default::default()
        },
        windows,
        today_hourly,
        earliest_day,
        heatmap,
        model_dict,
        source_dict,
        daily_cells,
        hourly_cells,
    }
}

#[cfg(test)]
#[path = "collector_metered_dashboard_tests.rs"]
mod tests;
