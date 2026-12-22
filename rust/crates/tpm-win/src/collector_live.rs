#![forbid(unsafe_code)]

//! Live `tpm-core` collector stages:
//! - 5-provider quota polling via `HttpTransport` (`WinHttpTransport` in live mode;
//!   `MockTransport` in tests) + atomic snapshot/history persistence
//! - Plan history cycle loading (honest reset breaks)
//! - Metered `ledger.sqlite3` aggregate read-only reconciliation + `MeteredBudgetInput` builder.

use std::collections::HashMap;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::Path;

use chrono::{DateTime, Utc};
use rusqlite::{Connection, OpenFlags};
use rust_decimal::Decimal;
use serde_json::Value;
use tpm_core::atomic_io::atomic_write_bytes;
use tpm_core::http::HttpTransport;
use tpm_core::providers::bailian_client::BailianClient;
use tpm_core::providers::mimo::XiaomiMiMoClient;
use tpm_core::providers::models::{Credentials, UsageSnapshot};
use tpm_core::providers::volcengine::VolcengineClient;
use tpm_core::schema::config::{ConfigFile, PlanAccountConfig};
use tpm_core::schema::metered::MeteredPreferences;
use tpm_core::schema::read_json_value;

use crate::alerts::MeteredBudgetInput;
use crate::state::{MeteredAccountView, MeteredSummaryView, PlanAccountView, WindowQuotaView};
use crate::state_m3::{
    HistoryCycle, HistorySample, HistoryViewData, MeteredHistoryPoint, MeteredModelRowView,
    SparklineBucket, TokenDims, TokenModelRow, TokenStatsViewData,
};

/// Poll one enabled plan account using `transport` and credential loader `load_cred`.
/// Falls back to persisted snapshot when credentials are missing or query fails.
pub fn poll_plan_account<T, F>(
    data_dir: &Path,
    acc: &PlanAccountConfig,
    threshold_pct: f64,
    transport: T,
    load_cred: &F,
    now: DateTime<Utc>,
) -> PlanAccountView
where
    T: HttpTransport,
    F: Fn(&str, &str) -> Option<Credentials>,
{
    let name = if !acc.label.trim().is_empty() {
        acc.label.trim().to_string()
    } else {
        acc.provider.clone()
    };
    let brand_id = provider_brand(&acc.provider).to_string();
    let snap_opt = load_cred(&acc.provider, &acc.account_id)
        .and_then(|creds| query_provider(&acc.provider, &acc.region, creds, transport, now));

    if let Some(snap) = snap_opt {
        persist_snapshot_and_history(data_dir, &acc.account_id, &snap);
        return snapshot_to_view(&acc.account_id, &name, &brand_id, &snap, threshold_pct, now);
    }

    if let Some(cached) =
        load_cached_snapshot(data_dir, &acc.account_id, &name, &brand_id, threshold_pct)
    {
        return cached;
    }

    PlanAccountView {
        id: acc.account_id.clone(),
        name,
        brand_id,
        tone: "unconfigured".to_string(),
        windows: Vec::new(),
    }
}

fn query_provider<T: HttpTransport>(
    provider: &str,
    region: &str,
    creds: Credentials,
    transport: T,
    now: DateTime<Utc>,
) -> Option<UsageSnapshot> {
    match provider {
        "volcengine" => VolcengineClient::new(region, creds, transport)
            .query(now)
            .ok(),
        "bailian" => BailianClient::new(region, creds, transport).query(now).ok(),
        "xiaomi_mimo" => XiaomiMiMoClient::new(region, Some(creds), transport)
            .query(now)
            .ok(),
        _ => None,
    }
}

fn persist_snapshot_and_history(data_dir: &Path, account_id: &str, snap: &UsageSnapshot) {
    let snap_dir = data_dir.join("snapshots");
    let hist_dir = data_dir.join("history");
    let _ = fs::create_dir_all(&snap_dir);
    let _ = fs::create_dir_all(&hist_dir);
    let val = snap.to_json_value();
    if let Ok(bytes) = serde_json::to_vec_pretty(&val) {
        let _ = atomic_write_bytes(&snap_dir.join(format!("{account_id}.json")), &bytes, true);
    }
    if let Ok(line) = serde_json::to_string(&val) {
        if let Ok(mut f) = OpenOptions::new()
            .create(true)
            .append(true)
            .open(hist_dir.join(format!("{account_id}.jsonl")))
        {
            let _ = writeln!(f, "{line}");
        }
    }
}

fn load_cached_snapshot(
    data_dir: &Path,
    account_id: &str,
    name: &str,
    brand_id: &str,
    threshold_pct: f64,
) -> Option<PlanAccountView> {
    let raw = read_json_value(
        &data_dir
            .join("snapshots")
            .join(format!("{account_id}.json")),
    )
    .ok()
    .flatten()?;
    let windows_arr = raw.get("windows")?.as_array()?;
    let mut windows = Vec::with_capacity(windows_arr.len());
    let mut worst = "ok";
    for w in windows_arr {
        let used = w.get("used_percent").and_then(Value::as_f64).unwrap_or(0.0);
        let label = w
            .get("label")
            .and_then(Value::as_str)
            .or_else(|| w.get("kind").and_then(Value::as_str))
            .unwrap_or("window")
            .to_string();
        let rem = (100.0 - used).clamp(0.0, 100.0);
        let tone = if rem <= 0.0 {
            worst = "error";
            "error"
        } else if rem < threshold_pct {
            if worst != "error" {
                worst = "warning";
            }
            "warning"
        } else {
            "ok"
        };
        windows.push(WindowQuotaView {
            label,
            used_percent: used,
            tone: tone.to_string(),
            risk: String::new(),
            threshold_percent: threshold_pct,
            reset_label: w
                .get("reset_at")
                .and_then(Value::as_str)
                .map(|s| s.chars().take(10).collect())
                .unwrap_or_default(),
        });
    }
    Some(PlanAccountView {
        id: account_id.to_string(),
        name: name.to_string(),
        brand_id: brand_id.to_string(),
        tone: worst.to_string(),
        windows,
    })
}

fn snapshot_to_view(
    account_id: &str,
    name: &str,
    brand_id: &str,
    snap: &UsageSnapshot,
    threshold_pct: f64,
    now: DateTime<Utc>,
) -> PlanAccountView {
    let mut worst = "ok";
    let windows = snap
        .windows
        .iter()
        .map(|w| {
            let rem = w.remaining_percent().clamp(0.0, 100.0);
            let tone = if rem <= 0.0 {
                worst = "error";
                "error"
            } else if rem < threshold_pct {
                if worst != "error" {
                    worst = "warning";
                }
                "warning"
            } else {
                "ok"
            };
            WindowQuotaView {
                label: w.label.clone().unwrap_or_else(|| w.kind.clone()),
                used_percent: w.used_percent,
                tone: tone.to_string(),
                risk: String::new(),
                threshold_percent: threshold_pct,
                reset_label: w
                    .reset_at
                    .map(|ts| format_reset_countdown((ts - now).num_seconds()))
                    .unwrap_or_default(),
            }
        })
        .collect();
    PlanAccountView {
        id: account_id.to_string(),
        name: name.to_string(),
        brand_id: brand_id.to_string(),
        tone: worst.to_string(),
        windows,
    }
}

/// Load recent history cycles for the first enabled plan account (honest break on resets).
pub fn load_plan_history(data_dir: &Path, cfg: &ConfigFile) -> HistoryViewData {
    let Some(acc) = cfg.settings.accounts.iter().find(|a| a.enabled) else {
        return HistoryViewData::default();
    };
    let path = data_dir
        .join("history")
        .join(format!("{}.jsonl", acc.account_id));
    let Ok(text) = fs::read_to_string(&path) else {
        return HistoryViewData::default();
    };
    let mut samples = Vec::new();
    for line in text
        .lines()
        .rev()
        .take(64)
        .collect::<Vec<_>>()
        .into_iter()
        .rev()
    {
        let Ok(v) = serde_json::from_str::<Value>(line) else {
            continue;
        };
        if let Some(w) = v
            .get("windows")
            .and_then(Value::as_array)
            .and_then(|arr| arr.first())
        {
            let used = w.get("used_percent").and_then(Value::as_f64).unwrap_or(0.0);
            let ts: String = v
                .get("queried_at")
                .and_then(Value::as_str)
                .unwrap_or("")
                .chars()
                .take(16)
                .collect();
            let rst = w
                .get("reset_at")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string();
            samples.push((used, ts, rst));
        }
    }
    if samples.is_empty() {
        return HistoryViewData::default();
    }
    let n = samples.len().max(2) - 1;
    let mut cycles = Vec::new();
    let mut cur = Vec::new();
    let mut reset_marks_x = Vec::new();
    let mut prev: Option<(f64, String)> = None;
    for (i, (used, ts, rst)) in samples.into_iter().enumerate() {
        let x_norm = i as f64 / n as f64;
        if let Some((pu, pr)) = prev.as_ref() {
            let reset = (!pr.is_empty() && !rst.is_empty() && *pr != rst && (*pu - used) >= 5.0)
                || ((*pu - used) >= 20.0);
            if reset && !cur.is_empty() {
                cycles.push(HistoryCycle {
                    samples: std::mem::take(&mut cur),
                });
                reset_marks_x.push(x_norm);
            }
        }
        cur.push(HistorySample {
            timestamp_label: ts,
            x_norm,
            remaining_pct: (100.0 - used).clamp(0.0, 100.0),
            used_pct: used.clamp(0.0, 100.0),
            absolute_label: None,
        });
        prev = Some((used, rst));
    }
    if !cur.is_empty() {
        cycles.push(HistoryCycle { samples: cur });
    }
    HistoryViewData {
        cycles,
        reset_marks_x,
        threshold_pct: f64::from(cfg.settings.alert.threshold_percent),
        ..HistoryViewData::default()
    }
}

pub struct MeteredLedgerAgg {
    pub summary: MeteredSummaryView,
    pub models: Vec<MeteredModelRowView>,
    pub token_stats: TokenStatsViewData,
    pub metered_points: Vec<MeteredHistoryPoint>,
    pub budget_inputs: Vec<MeteredBudgetInput>,
}

/// Read-only aggregate SQL query over `ledger.sqlite3` (zero text/prompt/body columns).
pub fn load_metered_aggregates(
    data_dir: &Path,
    prefs: &MeteredPreferences,
    now: DateTime<Utc>,
) -> Option<MeteredLedgerAgg> {
    let db_path = data_dir.join("metered").join("ledger.sqlite3");
    if !db_path.is_file() {
        return None;
    }
    let conn = Connection::open_with_flags(&db_path, OpenFlags::SQLITE_OPEN_READ_ONLY).ok()?;
    let _ = conn.pragma_update(None, "query_only", "ON");

    let day_str = now.format("%Y-%m-%d").to_string();
    let month_str = now.format("%Y-%m").to_string();
    let currency_symbol = if prefs.fx.target_currency == "USD" {
        "$"
    } else {
        "¥"
    };

    let mut stmt = conn
        .prepare(
            "SELECT model, account_id, source, SUM(input_tokens), SUM(output_tokens), \
             SUM(cache_read_tokens), SUM(cache_write_tokens), SUM(reasoning_tokens), \
             SUM(requests), MAX(ts_epoch_ms), COALESCE(estimated_cost_dec, '0') \
             FROM events GROUP BY model, account_id, source",
        )
        .ok()?;
    let mut token_models = Vec::new();
    let mut total_tokens = 0u64;
    let mut total_cost = Decimal::ZERO;
    let mut by_account: HashMap<String, (Decimal, u64)> = HashMap::new();

    if let Ok(rows) = stmt.query_map([], |r| {
        Ok((
            r.get::<_, String>(0)?,
            r.get::<_, String>(1)?,
            r.get::<_, String>(2)?,
            r.get::<_, i64>(3)?.max(0) as u64,
            r.get::<_, i64>(4)?.max(0) as u64,
            r.get::<_, i64>(5)?.max(0) as u64,
            r.get::<_, i64>(6)?.max(0) as u64,
            r.get::<_, i64>(7)?.max(0) as u64,
            r.get::<_, i64>(8)?.max(0) as u64,
            r.get::<_, i64>(9)?,
            r.get::<_, String>(10)?,
        ))
    }) {
        for (model, acc_id, src, inp, out, cr, cw, reas, reqs, ep, cost_s) in rows.flatten() {
            let dims = TokenDims {
                input: inp,
                cache_read: cr,
                cache_write: cw,
                pure_output: out.saturating_sub(reas),
                reasoning: reas,
            };
            let cost = cost_s.parse::<Decimal>().unwrap_or(Decimal::ZERO);
            total_tokens = total_tokens.saturating_add(dims.total());
            total_cost += cost;
            let entry = by_account.entry(acc_id).or_insert((Decimal::ZERO, 0));
            entry.0 += cost;
            entry.1 = entry.1.saturating_add(dims.total());
            token_models.push(TokenModelRow {
                model_key: model.clone(),
                display_name: model,
                brand_id: "openai".to_string(),
                source_id: src.clone(),
                source_label: src,
                requests: reqs,
                dims,
                recent_epoch: ep / 1000,
                active_live: false,
            });
        }
    }

    let models = token_models
        .iter()
        .map(|m| MeteredModelRowView {
            model_key: m.model_key.clone(),
            display_name: m.display_name.clone(),
            brand_id: m.brand_id.clone(),
            cost: Decimal::ZERO,
            tokens: m.dims.total(),
            share_pct: if total_tokens == 0 {
                0.0
            } else {
                m.dims.total() as f64 / total_tokens as f64 * 100.0
            },
        })
        .collect();

    let mut accounts = Vec::new();
    let mut budget_inputs = Vec::new();
    for acc in prefs.accounts.iter().filter(|a| a.enabled) {
        let (spend, toks) = by_account
            .get(&acc.account_id)
            .copied()
            .unwrap_or((Decimal::ZERO, 0));
        let lbl = if acc.label.trim().is_empty() {
            acc.provider.clone()
        } else {
            acc.label.clone()
        };
        accounts.push(MeteredAccountView {
            name: lbl.clone(),
            brand_id: provider_brand(&acc.provider).to_string(),
            today_cost: spend,
            today_tokens: toks,
            live_tok_s: 0.0,
        });
        budget_inputs.push(MeteredBudgetInput {
            account_id: acc.account_id.clone(),
            label: lbl,
            currency_symbol: currency_symbol.to_string(),
            balance: None,
            balance_threshold: acc
                .balance_alert_threshold
                .as_deref()
                .and_then(|s| s.parse().ok()),
            billing_day: day_str.clone(),
            billing_month: month_str.clone(),
            daily_spend: spend,
            daily_budget: acc.daily_budget.as_deref().and_then(|s| s.parse().ok()),
            monthly_spend: spend,
            monthly_budget: acc.monthly_budget.as_deref().and_then(|s| s.parse().ok()),
            spend_10m: Decimal::ZERO,
            spike_10m_threshold: acc
                .spike_10m_threshold
                .as_deref()
                .and_then(|s| s.parse().ok()),
        });
    }

    let metered_points = vec![MeteredHistoryPoint {
        bucket: day_str,
        is_official: false,
        cost: total_cost.to_string().parse::<f64>().unwrap_or(0.0),
        cost_dec: total_cost,
        dims: TokenDims::default(),
        cache_rate_pct: 0.0,
    }];
    Some(MeteredLedgerAgg {
        summary: MeteredSummaryView {
            enabled: !accounts.is_empty() || total_tokens > 0,
            today_cost: total_cost,
            currency_symbol: currency_symbol.to_string(),
            today_tokens: total_tokens,
            live_tok_s: 0.0,
            accounts,
        },
        models,
        token_stats: TokenStatsViewData {
            models: token_models,
            buckets: Vec::<SparklineBucket>::new(),
            delta_tokens: 0,
        },
        metered_points,
        budget_inputs,
    })
}

fn format_reset_countdown(secs: i64) -> String {
    if secs <= 0 {
        return "即将重置".to_string();
    }
    let h = secs / 3600;
    let m = (secs % 3600) / 60;
    if h >= 24 {
        format!("{}d{}h", h / 24, h % 24)
    } else if h > 0 {
        format!("{h}h{m:02}m")
    } else {
        format!("{m}m")
    }
}

fn provider_brand(provider: &str) -> &'static str {
    let p = provider.to_ascii_lowercase();
    if p.contains("claude") || p.contains("anthropic") {
        "claude"
    } else if p.contains("kimi") {
        "kimi"
    } else if p.contains("mimo") || p.contains("xiaomi") {
        "xiaomi_mimo"
    } else if p.contains("bailian") || p.contains("qwen") {
        "bailian"
    } else if p.contains("deepseek") {
        "deepseek"
    } else if p.contains("volc") || p.contains("ark") {
        "volcengine"
    } else {
        "openai"
    }
}
