#![forbid(unsafe_code)]

//! Pure per-model token usage aggregation and time bucketing (`build_token_stats`).
//! Exact parity with frozen Python `src/token_plan_monitor/metered/token_stats.py`.

use std::collections::{BTreeSet, HashMap, HashSet};

use chrono::{DateTime, Datelike, Duration, NaiveDate, NaiveTime, TimeZone, Timelike, Utc};

use crate::metered::datetime_from_iso;
use crate::metered::model_display::format_model_display_name;
use crate::metered::reconciler::{
    billing_tz_offset_for_provider, fixed_offset_from_sec, normalize_model_for_dedup,
    MeteredViewState,
};
pub use crate::metered::token_accumulator::{
    build_token_island_summary, TodayTokenAccumulator, TokenIslandModelRow, TokenIslandSummary,
};
pub use crate::metered::token_types::{
    canonical_model_key, classify_event_source, entry_matches_source, normalize_breakdown,
    short_model_label, ModelTokenStats, TokenActivityBucket, TokenDimensionCounts,
    TokenStatsOptions, TokenStatsSnapshot, LIVE_ACTIVE_WINDOW_SECONDS, LIVE_RATE_WINDOW_SECONDS,
    TOKEN_RANGE_KEYS, TOKEN_SORT_KEYS, TOKEN_SOURCE_KEYS,
};
pub(crate) use crate::metered::token_types::{pick_preferred_display, NormalizedEntry};

pub(crate) fn collect_entries(
    state: &MeteredViewState,
    tz_offset_sec: i32,
    now: DateTime<Utc>,
    local_today: NaiveDate,
    utc_cutoff: Option<DateTime<Utc>>,
) -> (Vec<NormalizedEntry>, bool) {
    let has_any = !state.events.is_empty() || !state.official_token_bills.is_empty();
    let tz = fixed_offset_from_sec(tz_offset_sec);

    let acct_provider: HashMap<&str, &str> = state
        .accounts
        .iter()
        .map(|a| (a.config.account_id.as_str(), a.config.provider.as_str()))
        .collect();

    let mut needed_bill_tzs: Vec<i32> = vec![tz_offset_sec];
    for bill in &state.official_token_bills {
        if bill.usage.total_tokens() > 0 {
            let prov = acct_provider
                .get(bill.account_id.as_str())
                .copied()
                .unwrap_or("");
            let btz = billing_tz_offset_for_provider(prov).unwrap_or(tz_offset_sec);
            if !needed_bill_tzs.contains(&btz) {
                needed_bill_tzs.push(btz);
            }
        }
    }

    let mut entries = Vec::new();
    let mut proxy_acct_dates: HashSet<(String, String)> = HashSet::new();
    let mut proxy_triples: HashSet<(String, String, String)> = HashSet::new();
    let mut log_date_models_by_tz: HashMap<i32, HashSet<(String, String)>> = needed_bill_tzs
        .iter()
        .map(|&off| (off, HashSet::new()))
        .collect();

    for ev in &state.events {
        let ts = datetime_from_iso(&ev.t).unwrap_or(DateTime::<Utc>::UNIX_EPOCH);
        if utc_cutoff.is_some_and(|cut| ts < cut) {
            continue;
        }
        let src = classify_event_source(ev);
        let mkey = canonical_model_key(&ev.model);
        let dedup_key = normalize_model_for_dedup(&ev.model);
        let local_d = ts.with_timezone(&tz).date_naive();
        if ev.source == "local_proxy" {
            let ev_btz = billing_tz_offset_for_provider(&ev.provider).unwrap_or(tz_offset_sec);
            let ev_bdate = ts
                .with_timezone(&fixed_offset_from_sec(ev_btz))
                .format("%Y-%m-%d")
                .to_string();
            proxy_acct_dates.insert((ev_bdate.clone(), ev.account_id.clone()));
            proxy_triples.insert((ev_bdate, ev.account_id.clone(), dedup_key));
        } else {
            for &btz in &needed_bill_tzs {
                let d_str = ts
                    .with_timezone(&fixed_offset_from_sec(btz))
                    .format("%Y-%m-%d")
                    .to_string();
                if let Some(set) = log_date_models_by_tz.get_mut(&btz) {
                    set.insert((d_str, dedup_key.clone()));
                }
            }
        }
        entries.push(NormalizedEntry {
            model: ev.model.clone(),
            model_key: mkey,
            source: src,
            timestamp: ts,
            local_date: local_d,
            usage: normalize_breakdown(&ev.usage),
            is_live_stream: true,
            host: ev.host.clone(),
        });
    }

    for bill in &state.official_token_bills {
        if bill.usage.total_tokens() <= 0 {
            continue;
        }
        let mkey = canonical_model_key(&bill.model);
        let dedup_mkey = normalize_model_for_dedup(&bill.model);
        let prov = acct_provider
            .get(bill.account_id.as_str())
            .copied()
            .unwrap_or("");
        let btz = billing_tz_offset_for_provider(prov).unwrap_or(tz_offset_sec);
        if bill.model.trim().eq_ignore_ascii_case("all")
            && proxy_acct_dates.contains(&(bill.date.clone(), bill.account_id.clone()))
        {
            continue;
        }
        if proxy_triples.contains(&(
            bill.date.clone(),
            bill.account_id.clone(),
            dedup_mkey.clone(),
        )) {
            continue;
        }
        if log_date_models_by_tz
            .get(&btz)
            .is_some_and(|s| s.contains(&(bill.date.clone(), dedup_mkey)))
        {
            continue;
        }
        let Ok(bill_d) = NaiveDate::parse_from_str(&bill.date, "%Y-%m-%d") else {
            continue;
        };
        let bill_today_in_tz = now.with_timezone(&fixed_offset_from_sec(btz)).date_naive();
        let effective_local_d = if bill_d == bill_today_in_tz {
            bill_d.min(local_today)
        } else {
            bill_d
        };
        let noon_naive =
            effective_local_d.and_time(NaiveTime::from_hms_opt(12, 0, 0).unwrap_or(NaiveTime::MIN));
        let mut local_noon = tz
            .from_local_datetime(&noon_naive)
            .single()
            .unwrap_or_else(|| now.with_timezone(&tz));
        if effective_local_d == local_today {
            let now_in_tz = now.with_timezone(&tz);
            if local_noon > now_in_tz {
                local_noon = now_in_tz;
            }
        }
        entries.push(NormalizedEntry {
            model: bill.model.clone(),
            model_key: mkey,
            source: "official_bill",
            timestamp: local_noon.with_timezone(&Utc),
            local_date: effective_local_d,
            usage: normalize_breakdown(&bill.usage),
            is_live_stream: false,
            host: None,
        });
    }
    (entries, has_any)
}

fn filter_by_range(
    entries: &[NormalizedEntry],
    range_key: &str,
    local_today: NaiveDate,
    session_started_at: DateTime<Utc>,
) -> Vec<NormalizedEntry> {
    match range_key {
        "session" => entries
            .iter()
            .filter(|e| e.is_live_stream && e.timestamp >= session_started_at)
            .cloned()
            .collect(),
        "today" => entries
            .iter()
            .filter(|e| e.local_date == local_today)
            .cloned()
            .collect(),
        other => {
            let days = match other {
                "7d" => 7,
                "30d" => 30,
                "90d" => 90,
                _ => 1,
            };
            let cutoff = local_today - Duration::days(days - 1);
            entries
                .iter()
                .filter(|e| e.local_date >= cutoff && e.local_date <= local_today)
                .cloned()
                .collect()
        }
    }
}

pub(crate) fn aggregate_models(
    entries: &[NormalizedEntry],
    now: DateTime<Utc>,
    sort_key: &str,
    recent_window_sec: f64,
) -> (TokenDimensionCounts, Vec<ModelTokenStats>) {
    let mut totals = TokenDimensionCounts::default();
    let mut by_key: HashMap<String, TokenDimensionCounts> = HashMap::new();
    let mut display_name: HashMap<String, String> = HashMap::new();
    let mut sources_map: HashMap<String, BTreeSet<String>> = HashMap::new();
    let mut hosts_map: HashMap<String, BTreeSet<String>> = HashMap::new();
    let mut last_ts_map: HashMap<String, DateTime<Utc>> = HashMap::new();
    let mut recent_map: HashMap<String, i64> = HashMap::new();

    let active_cutoff = now - Duration::seconds(LIVE_ACTIVE_WINDOW_SECONDS);
    let recent_cutoff = now - Duration::milliseconds((recent_window_sec * 1000.0).round() as i64);

    for e in entries {
        totals = totals.add(e.usage);
        by_key
            .entry(e.model_key.clone())
            .and_modify(|u| *u = u.add(e.usage))
            .or_insert(e.usage);
        if pick_preferred_display(display_name.get(&e.model_key), &e.model) {
            display_name.insert(e.model_key.clone(), e.model.clone());
        }
        sources_map
            .entry(e.model_key.clone())
            .or_default()
            .insert(e.source.to_string());
        if let Some(ref h) = e.host {
            hosts_map
                .entry(e.model_key.clone())
                .or_default()
                .insert(h.clone());
        }
        if e.is_live_stream {
            last_ts_map
                .entry(e.model_key.clone())
                .and_modify(|prev| {
                    if e.timestamp > *prev {
                        *prev = e.timestamp;
                    }
                })
                .or_insert(e.timestamp);
            if e.timestamp >= recent_cutoff {
                *recent_map.entry(e.model_key.clone()).or_insert(0) += e.usage.total_tokens();
            }
        }
    }

    let grand_total = totals.total_tokens();
    let mut models: Vec<ModelTokenStats> = by_key
        .into_iter()
        .map(|(mkey, usage)| {
            let last_ts = last_ts_map.get(&mkey).copied();
            let is_active = last_ts.is_some_and(|t| t >= active_cutoff);
            let name = display_name.remove(&mkey).unwrap_or_else(|| mkey.clone());
            let share = if grand_total > 0 {
                usage.total_tokens() as f64 / grand_total as f64
            } else {
                0.0
            };
            ModelTokenStats {
                short_label: short_model_label(&name, 18),
                display_name: format_model_display_name(&name),
                model: name,
                sources: sources_map
                    .remove(&mkey)
                    .map(|s| s.into_iter().collect())
                    .unwrap_or_default(),
                hosts: hosts_map
                    .remove(&mkey)
                    .map(|s| s.into_iter().collect())
                    .unwrap_or_default(),
                usage,
                share_of_total: share,
                last_event_at: last_ts,
                is_active,
                recent_delta_tokens: recent_map.get(&mkey).copied().unwrap_or(0),
                model_key: mkey,
            }
        })
        .collect();

    crate::small_sort::sort_by(&mut models, |a, b| match sort_key {
        "input" => b
            .usage
            .input_tokens
            .cmp(&a.usage.input_tokens)
            .then(b.usage.total_tokens().cmp(&a.usage.total_tokens()))
            .then(a.model_key.cmp(&b.model_key)),
        "output" => b
            .usage
            .output_tokens
            .cmp(&a.usage.output_tokens)
            .then(b.usage.total_tokens().cmp(&a.usage.total_tokens()))
            .then(a.model_key.cmp(&b.model_key)),
        "cache_read" => b
            .usage
            .cache_read_tokens
            .cmp(&a.usage.cache_read_tokens)
            .then(b.usage.total_tokens().cmp(&a.usage.total_tokens()))
            .then(a.model_key.cmp(&b.model_key)),
        "recent" => {
            let ta = a.last_event_at.map_or(i64::MIN, |t| t.timestamp_micros());
            let tb = b.last_event_at.map_or(i64::MIN, |t| t.timestamp_micros());
            tb.cmp(&ta)
                .then(b.usage.total_tokens().cmp(&a.usage.total_tokens()))
                .then(a.model_key.cmp(&b.model_key))
        }
        _ => b
            .usage
            .total_tokens()
            .cmp(&a.usage.total_tokens())
            .then(a.model_key.cmp(&b.model_key)),
    });

    (totals, models)
}

fn build_buckets(
    entries: &[NormalizedEntry],
    range_key: &str,
    now: DateTime<Utc>,
    tz_offset_sec: i32,
) -> Vec<TokenActivityBucket> {
    let tz = fixed_offset_from_sec(tz_offset_sec);
    let now_local = now.with_timezone(&tz);
    let mut specs: Vec<(String, DateTime<Utc>, DateTime<Utc>, bool)> = Vec::new();
    let start_bound_utc: DateTime<Utc>;
    let end_bound_utc: DateTime<Utc>;
    let start_local_date: NaiveDate;

    if range_key == "session" {
        let end_utc = Utc
            .with_ymd_and_hms(
                now.year_ce().1 as i32,
                now.month0() + 1,
                now.day0() + 1,
                now.hour(),
                now.minute(),
                0,
            )
            .single()
            .unwrap_or(now);
        let start_utc = end_utc - Duration::minutes(29);
        for i in 0..30 {
            let s_utc = start_utc + Duration::minutes(i);
            let e_utc = s_utc + Duration::minutes(1);
            let label = s_utc.with_timezone(&tz).format("%H:%M").to_string();
            specs.push((label, s_utc, e_utc, i == 29));
        }
        start_bound_utc = start_utc;
        end_bound_utc = start_utc + Duration::minutes(30);
        start_local_date = start_bound_utc.with_timezone(&tz).date_naive();
    } else if range_key == "today" {
        let today_d = now_local.date_naive();
        let start_loc = tz
            .from_local_datetime(&today_d.and_time(NaiveTime::MIN))
            .single()
            .unwrap_or(now_local);
        start_bound_utc = start_loc.with_timezone(&Utc);
        end_bound_utc = start_bound_utc + Duration::days(1);
        start_local_date = today_d;
        for h in 0..24u32 {
            let s_utc = start_bound_utc + Duration::hours(i64::from(h));
            let e_utc = s_utc + Duration::hours(1);
            specs.push((format!("{h:02}:00"), s_utc, e_utc, h == now_local.hour()));
        }
    } else {
        let days: i64 = match range_key {
            "7d" => 7,
            "30d" => 30,
            "90d" => 90,
            _ => 7,
        };
        let today_d = now_local.date_naive();
        let first_d = today_d - Duration::days(days - 1);
        let first_loc = tz
            .from_local_datetime(&first_d.and_time(NaiveTime::MIN))
            .single()
            .unwrap_or(now_local);
        start_bound_utc = first_loc.with_timezone(&Utc);
        end_bound_utc = start_bound_utc + Duration::days(days);
        start_local_date = first_d;
        for i in 0..days {
            let d = first_d + Duration::days(i);
            let s_utc = start_bound_utc + Duration::days(i);
            let e_utc = s_utc + Duration::days(1);
            specs.push((d.format("%m-%d").to_string(), s_utc, e_utc, i == days - 1));
        }
    }

    let mut bucket_totals = vec![TokenDimensionCounts::default(); specs.len()];
    let mut bucket_models: Vec<HashMap<String, TokenDimensionCounts>> =
        vec![HashMap::new(); specs.len()];

    for entry in entries {
        let idx_opt: Option<usize> = if range_key == "session" {
            if entry.timestamp < start_bound_utc || entry.timestamp >= end_bound_utc {
                None
            } else {
                let mins = (entry.timestamp - start_bound_utc)
                    .num_seconds()
                    .div_euclid(60);
                usize::try_from(mins).ok()
            }
        } else if range_key == "today" {
            if entry.timestamp < start_bound_utc || entry.timestamp >= end_bound_utc {
                None
            } else {
                Some(entry.timestamp.with_timezone(&tz).hour() as usize)
            }
        } else {
            let diff = (entry.local_date - start_local_date).num_days();
            usize::try_from(diff).ok()
        };
        if let Some(idx) = idx_opt.filter(|&i| i < specs.len()) {
            bucket_totals[idx] = bucket_totals[idx].add(entry.usage);
            bucket_models[idx]
                .entry(entry.model_key.clone())
                .and_modify(|u| *u = u.add(entry.usage))
                .or_insert(entry.usage);
        }
    }

    specs
        .into_iter()
        .enumerate()
        .map(|(idx, (label, start_at, end_at, is_current))| {
            let mut bm: Vec<(String, TokenDimensionCounts)> = bucket_models[idx].drain().collect();
            crate::small_sort::sort_by(&mut bm, |a, b| {
                b.1.total_tokens()
                    .cmp(&a.1.total_tokens())
                    .then(a.0.cmp(&b.0))
            });
            TokenActivityBucket {
                label,
                start_at,
                end_at,
                usage: bucket_totals[idx],
                by_model: bm,
                is_current,
            }
        })
        .collect()
}

/// Aggregate per-model, per-dimension token statistics from [`MeteredViewState`].
pub fn build_token_stats(state: &MeteredViewState, opts: &TokenStatsOptions) -> TokenStatsSnapshot {
    let rk = if TOKEN_RANGE_KEYS.contains(&opts.range_key.as_str()) {
        opts.range_key.as_str()
    } else {
        "today"
    };
    let mut sf = if TOKEN_SOURCE_KEYS.contains(&opts.source_filter.as_str()) {
        opts.source_filter.as_str()
    } else {
        "all"
    };
    let sk = if TOKEN_SORT_KEYS.contains(&opts.sort_key.as_str()) {
        opts.sort_key.as_str()
    } else {
        "total"
    };
    let tz = fixed_offset_from_sec(opts.tz_offset_sec);
    let local_today = opts.now.with_timezone(&tz).date_naive();
    let sess_start = opts
        .session_started_at
        .unwrap_or_else(|| opts.now - Duration::hours(12));
    let mf = opts
        .model_filter
        .as_deref()
        .filter(|s| !s.trim().is_empty())
        .map(canonical_model_key);

    let utc_cutoff = match rk {
        "session" => Some(sess_start - Duration::seconds(1)),
        "today" => Some(opts.now - Duration::days(2)),
        "7d" => Some(opts.now - Duration::days(9)),
        "30d" => Some(opts.now - Duration::days(32)),
        _ => Some(opts.now - Duration::days(92)),
    };

    let (all_entries, has_any) =
        collect_entries(state, opts.tz_offset_sec, opts.now, local_today, utc_cutoff);
    let range_entries = filter_by_range(&all_entries, rk, local_today, sess_start);

    let available_sources: Vec<String> = TOKEN_SOURCE_KEYS
        .iter()
        .copied()
        .filter(|&key| {
            key == "all"
                || (key == "orca"
                    && range_entries
                        .iter()
                        .any(|e| e.host.as_deref() == Some("orca")))
                || (key != "orca" && range_entries.iter().any(|e| e.source == key))
        })
        .map(str::to_string)
        .collect();
    if sf != "all" && !available_sources.iter().any(|s| s == sf) {
        sf = "all";
    }

    let src_entries: Vec<NormalizedEntry> = range_entries
        .into_iter()
        .filter(|e| entry_matches_source(e.source, e.host.as_deref(), sf))
        .collect();
    let (all_totals, all_models) =
        aggregate_models(&src_entries, opts.now, sk, opts.recent_window_sec);
    let available_models: Vec<String> = all_models.iter().map(|m| m.model_key.clone()).collect();

    let (totals, models, buckets) = if let Some(ref mf_key) = mf {
        let focused: Vec<NormalizedEntry> = src_entries
            .into_iter()
            .filter(|e| &e.model_key == mf_key)
            .collect();
        let (t, m) = aggregate_models(&focused, opts.now, sk, opts.recent_window_sec);
        let b = build_buckets(&focused, rk, opts.now, opts.tz_offset_sec);
        (t, m, b)
    } else {
        let b = build_buckets(&src_entries, rk, opts.now, opts.tz_offset_sec);
        (all_totals, all_models.clone(), b)
    };

    let one_min_ago = opts.now - Duration::seconds(LIVE_RATE_WINDOW_SECONDS);
    let active_cutoff = opts.now - Duration::seconds(LIVE_ACTIVE_WINDOW_SECONDS);
    let recent_cutoff =
        opts.now - Duration::milliseconds((opts.recent_window_sec * 1000.0).round() as i64);

    let live_entries: Vec<&NormalizedEntry> = all_entries
        .iter()
        .filter(|e| {
            e.is_live_stream
                && entry_matches_source(e.source, e.host.as_deref(), sf)
                && mf.as_deref().is_none_or(|k| e.model_key == k)
        })
        .collect();
    let live_tokens_per_min: i64 = live_entries
        .iter()
        .filter(|e| e.timestamp >= one_min_ago)
        .map(|e| e.usage.total_tokens())
        .sum();
    let recent_delta: i64 = live_entries
        .iter()
        .filter(|e| e.timestamp >= recent_cutoff)
        .map(|e| e.usage.total_tokens())
        .sum();
    let latest_live = crate::metered::token_types::latest_entry_first_max(&live_entries);
    let live_active = latest_live.is_some_and(|e| e.timestamp >= active_cutoff);
    let active_model = if live_active {
        latest_live.map(|e| e.model.clone())
    } else {
        None
    };

    TokenStatsSnapshot {
        range_key: rk.to_string(),
        source_filter: sf.to_string(),
        model_filter: mf,
        sort_key: sk.to_string(),
        generated_at: opts.now,
        session_started_at: sess_start,
        totals,
        all_totals,
        models,
        all_models,
        buckets,
        live_tokens_per_min,
        live_active,
        active_model,
        recent_delta_tokens: recent_delta,
        available_sources,
        available_models,
        has_any_data: has_any,
        log_reader_active: state.log_reader_active,
        proxy_running: state.proxy_running,
    }
}
