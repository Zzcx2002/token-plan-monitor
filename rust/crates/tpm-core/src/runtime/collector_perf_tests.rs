#![forbid(unsafe_code)]

//! Targeted unit tests for Fix Batch 3-A:
//! (a) Persistent RW `MeteredLedger` reuse + `checkpoint_passive()`.
//! (b) Orca SQLite `sqlite_triple_signature` cache hit & `-wal` invalidation.
//! (c) Hot/cold log-root scan tiering & immediate wake on mtime change / force-refresh.
//! (d) `persist_snapshot_and_history` legacy dedup + torn-tail repair.
//! (e) `LOW-11` settings wiring (`poll_interval_seconds`, `notify_enabled`, default budgets).

use std::collections::{BTreeMap, HashMap};
use std::fs::{self, File};
use std::io::Write;
use std::path::PathBuf;
use std::time::{Duration, Instant};

use crate::metered::readers::companion_sqlite_path;
use crate::providers::models::{QuotaWindow, UsageSnapshot};
use crate::schema::agents::AgentPreferences;
use crate::schema::config::{ConfigFile, PlanAccountConfig};
use crate::schema::metered::{MeteredAccountConfig, MeteredLogReaderConfig, MeteredPreferences};
use chrono::{Duration as ChronoDuration, TimeZone, Utc};
use rusqlite::Connection;
use rust_decimal::Decimal;
use serde_json::{json, Value};

use super::collector_perf::{
    disabled_quota_account_ids, resolve_local_poll_interval, OrcaSqliteCache,
    PersistentLedgerState, RootScanTierState, CHECKPOINT_INTERVAL, CHECKPOINT_WRITE_THRESHOLD,
    COLD_ROOT_SCAN_INTERVAL, DEFAULT_LOCAL_POLL_SECS, MAX_LOCAL_POLL_SECS, MIN_LOCAL_POLL_SECS,
};
use crate::runtime::alerts::{AlertEvaluator, AlertPolicy};
use crate::runtime::collector_agents::collect_agent_views_cached;
use crate::runtime::collector_live::persist_snapshot_and_history;
use crate::runtime::collector_metered::{
    ingest_into_rollup, materialize_agg, CompactRollup, TzContext,
};
use crate::runtime::collector_readers::{LocalLogReaderState, LocalLogRoots};
use crate::runtime::state::{PlanAccountView, WindowQuotaView};
use crate::runtime::state_m3::TokenDims;

struct TempDir(PathBuf);

impl TempDir {
    fn new(tag: &str) -> Self {
        let p =
            std::env::temp_dir().join(format!("tpm-b3a-{tag}-{}", uuid::Uuid::new_v4().simple()));
        let _ = fs::create_dir_all(&p);
        Self(p)
    }
}

impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn make_snap(
    ts: chrono::DateTime<Utc>,
    reset_at: chrono::DateTime<Utc>,
    used_percent: f64,
) -> UsageSnapshot {
    let w = QuotaWindow {
        kind: "five_hour".to_string(),
        used_percent,
        reset_at: Some(reset_at),
        quota: Some(100.0),
        used: Some(used_percent),
        label: Some("5h".to_string()),
    };
    UsageSnapshot::new("coding_plan", Some("Volc".to_string()), ts, vec![w])
        .unwrap_or_else(|e| panic!("make_snap failed: {e}"))
}

fn make_plan_acc(id: &str, extra: BTreeMap<String, Value>) -> PlanAccountConfig {
    PlanAccountConfig {
        account_id: id.to_string(),
        provider: "volcengine".to_string(),
        region: "cn-beijing".to_string(),
        label: id.to_string(),
        enabled: true,
        plan_scope: "all".to_string(),
        extra,
    }
}

fn init_minimal_orca_domain_db(db_path: &PathBuf, session_id: &str) {
    let conn = Connection::open(db_path).unwrap_or_else(|e| panic!("open domain db: {e}"));
    conn.execute_batch(
        "PRAGMA journal_mode=WAL;
         CREATE TABLE IF NOT EXISTS agent_session_records (
           session_id TEXT PRIMARY KEY,
           adopted_native_id TEXT,
           record_json TEXT
         );",
    )
    .unwrap_or_else(|e| panic!("init domain schema: {e}"));
    let rec = json!({
        "agent": "claude_code",
        "workspacePath": "C:/ws/demo",
        "updatedAt": 1_800_000_000_000i64,
        "lease": { "status": "claimed", "ownerPid": 1234 }
    });
    conn.execute(
        "INSERT OR REPLACE INTO agent_session_records (session_id, adopted_native_id, record_json)
         VALUES (?1, 'nat-1', ?2)",
        rusqlite::params![session_id, rec.to_string()],
    )
    .unwrap_or_else(|e| panic!("insert domain row: {e}"));
}

fn init_minimal_orca_orch_db(db_path: &PathBuf) {
    let conn = Connection::open(db_path).unwrap_or_else(|e| panic!("open orch db: {e}"));
    conn.execute_batch(
        "PRAGMA journal_mode=WAL;
         CREATE TABLE IF NOT EXISTS orchestration_tasks (
           task_id TEXT PRIMARY KEY,
           status TEXT
         );",
    )
    .unwrap_or_else(|e| panic!("init orch schema: {e}"));
}

#[test]
fn persistent_rw_ledger_reuses_handle_and_checkpoints_passively() {
    let dir_a = TempDir::new("ledger-a");
    let dir_b = TempDir::new("ledger-b");
    let mut state = PersistentLedgerState::new();

    // First open initializes the handle once.
    {
        let l1 = state.ensure_open(&dir_a.0);
        assert!(l1.is_some());
        if let Some(l) = l1 {
            assert!(l.checkpoint_passive().is_ok());
        }
    }
    assert_eq!(state.open_count, 1);

    // Repeated cycles against the same data_dir reuse the persistent handle.
    assert!(state.ensure_open(&dir_a.0).is_some());
    assert!(state.ensure_open(&dir_a.0).is_some());
    assert_eq!(state.open_count, 1);

    // Write threshold triggers passive checkpoint.
    let t0 = Instant::now();
    state.record_writes(CHECKPOINT_WRITE_THRESHOLD);
    state.maybe_checkpoint_passive(t0);
    assert_eq!(state.checkpoint_count, 1);

    // Time interval triggers passive checkpoint even with zero new writes.
    state.maybe_checkpoint_passive(t0 + Duration::from_secs(60));
    assert_eq!(state.checkpoint_count, 1);
    state.maybe_checkpoint_passive(t0 + CHECKPOINT_INTERVAL + Duration::from_secs(1));
    assert_eq!(state.checkpoint_count, 2);

    // Changing data_dir reopens.
    assert!(state.ensure_open(&dir_b.0).is_some());
    assert_eq!(state.open_count, 2);

    // Explicit invalidate forces reopen next cycle.
    state.invalidate();
    assert!(state.ensure_open(&dir_b.0).is_some());
    assert_eq!(state.open_count, 3);

    // Shutdown executes final passive checkpoint.
    state.checkpoint_on_shutdown();
    assert_eq!(state.checkpoint_count, 3);
}

#[test]
fn orca_sqlite_cache_hits_and_invalidates_on_wal_change() {
    let dir = TempDir::new("orca-cache");
    let domain_db = dir.0.join("agent-session-domain.db");
    let orch_db = dir.0.join("orchestration.db");
    init_minimal_orca_domain_db(&domain_db, "sess-1");
    init_minimal_orca_orch_db(&orch_db);

    let now = Utc::now();
    let mut cache = OrcaSqliteCache::new();
    let prefs = AgentPreferences {
        enabled: true,
        monitor_orca_sessions: true,
        island_show_idle: true,
        ..AgentPreferences::default()
    };

    // First refresh opens each DB once; collector_agents reuses cache with 0 extra opens.
    cache.refresh_domain(&dir.0, now);
    cache.refresh_orchestration(&dir.0, now);
    assert_eq!(cache.domain_open_count, 1);
    assert_eq!(cache.orch_open_count, 1);
    assert!(cache.hint_index().is_some());

    let _ = collect_agent_views_cached(&dir.0, &prefs, &[], &mut cache, now);
    assert_eq!(
        cache.domain_open_count, 1,
        "agent view must reuse domain cache"
    );
    assert_eq!(cache.orch_open_count, 1, "agent view must reuse orch cache");

    // Repeated refresh without file changes stays at 1 open each.
    cache.refresh_domain(&dir.0, now);
    cache.refresh_orchestration(&dir.0, now);
    assert_eq!(cache.domain_open_count, 1);
    assert_eq!(cache.orch_open_count, 1);

    // Appending/updating companion `-wal` invalidates cache immediately.
    let domain_wal = companion_sqlite_path(&domain_db, "-wal");
    let orig_len = fs::metadata(&domain_wal).map(|m| m.len()).unwrap_or(0);
    if let Ok(mut f) = fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&domain_wal)
    {
        let _ = f.write_all(b" ");
        let _ = f.flush();
    }
    let new_len = fs::metadata(&domain_wal).map(|m| m.len()).unwrap_or(0);
    assert_ne!(orig_len, new_len);

    cache.refresh_domain(&dir.0, now);
    assert_eq!(
        cache.domain_open_count, 2,
        "-wal change must invalidate domain cache"
    );

    let orch_wal = companion_sqlite_path(&orch_db, "-wal");
    if let Ok(mut f) = fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&orch_wal)
    {
        let _ = f.write_all(b"  ");
        let _ = f.flush();
    }
    cache.refresh_orchestration(&dir.0, now);
    assert_eq!(
        cache.orch_open_count, 2,
        "-wal change must invalidate orch cache"
    );
}

#[test]
fn hot_cold_log_tiering_skips_cold_wakes_on_mtime_and_force_and_skips_cursor_rewrite() {
    let data_dir = TempDir::new("tier-data");
    let cold_root = TempDir::new("tier-cold");
    let hot_root = TempDir::new("tier-hot");

    // Write one unit-level RootScanTierState check covering exact transitions.
    let mut tier = RootScanTierState::new();
    let t0 = Instant::now();
    assert!(tier.should_scan("cold", Some((10, 0, 0, 0)), false, t0));
    tier.record_scan("cold".to_string(), Some((10, 0, 0, 0)), false, t0);
    // Unchanged cold root skipped on 30s tick.
    assert!(!tier.should_scan(
        "cold",
        Some((10, 0, 0, 0)),
        false,
        t0 + Duration::from_secs(30)
    ));
    // Wakes immediately on mtime/size change.
    assert!(tier.should_scan(
        "cold",
        Some((11, 0, 0, 0)),
        false,
        t0 + Duration::from_secs(30)
    ));
    // Wakes immediately on force (DirWatcher / RefreshNow).
    assert!(tier.should_scan(
        "cold",
        Some((10, 0, 0, 0)),
        true,
        t0 + Duration::from_secs(30)
    ));
    // Scanned after COLD_ROOT_SCAN_INTERVAL (5 min).
    assert!(tier.should_scan(
        "cold",
        Some((10, 0, 0, 0)),
        false,
        t0 + COLD_ROOT_SCAN_INTERVAL
    ));
    // Hot active root stays hot on 30s ticks.
    tier.record_scan("hot".to_string(), Some((20, 0, 0, 0)), true, t0);
    assert!(tier.should_scan(
        "hot",
        Some((20, 0, 0, 0)),
        false,
        t0 + Duration::from_secs(30)
    ));

    // End-to-end check via LocalLogReaderState::poll_with_roots_tiered.
    let mut ledger_state = PersistentLedgerState::new();
    let Some(ledger) = ledger_state.ensure_open(&data_dir.0) else {
        panic!("ledger open failed");
    };
    let mut reader = LocalLogReaderState::new(&data_dir.0);
    let roots = LocalLogRoots {
        claude_roots: vec![(cold_root.0.clone(), false), (hot_root.0.clone(), false)],
        ..LocalLogRoots::default()
    };
    let cfg = MeteredLogReaderConfig {
        enabled: true,
        claude_enabled: true,
        ..MeteredLogReaderConfig::default()
    };
    let now = Utc::now();
    let cursor_path = data_dir.0.join("metered").join("log_cursors.json");

    // Tick 1: both roots scanned, dirty=false -> cursor file NOT created/rewritten.
    let out1 =
        reader.poll_with_roots_tiered(&data_dir.0, &cfg, &roots, ledger, &[], now, false, t0);
    assert_eq!(reader.last_roots_scanned, 2);
    assert!(!out1.cursors_saved);
    assert!(!cursor_path.exists());

    // Tick 2 (+30s): both cold & unchanged -> 0 roots scanned.
    let out2 = reader.poll_with_roots_tiered(
        &data_dir.0,
        &cfg,
        &roots,
        ledger,
        &[],
        now,
        false,
        t0 + Duration::from_secs(30),
    );
    assert_eq!(reader.last_roots_scanned, 0);
    assert!(!out2.cursors_saved);

    // Tick 3 (force=true, simulating RefreshNow / DirWatcher wake): both scanned immediately.
    let _ = reader.poll_with_roots_tiered(
        &data_dir.0,
        &cfg,
        &roots,
        ledger,
        &[],
        now,
        true,
        t0 + Duration::from_secs(60),
    );
    assert_eq!(reader.last_roots_scanned, 2);

    // Tick 4 (+5m from tick 3): cold interval elapsed -> both scanned again.
    let _ = reader.poll_with_roots_tiered(
        &data_dir.0,
        &cfg,
        &roots,
        ledger,
        &[],
        now,
        false,
        t0 + Duration::from_secs(60) + COLD_ROOT_SCAN_INTERVAL,
    );
    assert_eq!(reader.last_roots_scanned, 2);
}

#[test]
fn legacy_persist_snapshot_and_history_dedups_and_repairs_torn_tail() {
    let dir = TempDir::new("legacy-hist");
    let acc = make_plan_acc("legacy_volc", BTreeMap::new());
    let hist_path = dir.0.join("history").join("legacy_volc.jsonl");
    let t0 = Utc
        .with_ymd_and_hms(2026, 12, 23, 8, 0, 0)
        .single()
        .unwrap_or_else(Utc::now);

    // Seed a torn tail line missing trailing '\n'.
    let _ = fs::create_dir_all(dir.0.join("history"));
    {
        let mut f = File::create(&hist_path).unwrap_or_else(|e| panic!("create hist: {e}"));
        let _ = f.write_all(br#"{"v":1,"torn":true}"#);
    }

    let fixed_reset = t0 + ChronoDuration::hours(3);
    // First write repairs torn tail newline and appends row #1.
    persist_snapshot_and_history(&dir.0, &acc, None, &make_snap(t0, fixed_reset, 20.0));
    // Identical write (same reset_at + used_percent) within 15m MUST be deduped.
    persist_snapshot_and_history(
        &dir.0,
        &acc,
        None,
        &make_snap(t0 + ChronoDuration::seconds(60), fixed_reset, 20.0),
    );
    // Changed used_percent MUST append row #2.
    persist_snapshot_and_history(
        &dir.0,
        &acc,
        None,
        &make_snap(t0 + ChronoDuration::seconds(120), fixed_reset, 35.0),
    );

    let text = fs::read_to_string(&hist_path).unwrap_or_default();
    let lines: Vec<&str> = text.lines().collect();
    assert_eq!(
        lines.len(),
        3,
        "expected torn line + 2 deduped history rows"
    );
    for line in &lines {
        assert!(
            serde_json::from_str::<Value>(line).is_ok(),
            "line must parse as JSON: {line}"
        );
    }
    assert!(dir.0.join("snapshots").join("legacy_volc.json").is_file());
}

#[test]
fn low_11_settings_wire_poll_interval_notify_enabled_and_default_budgets() {
    // 1. `poll_interval_seconds` clamp (5..=300s) and default (30s).
    let mut cfg = ConfigFile::default();
    assert_eq!(
        resolve_local_poll_interval(&cfg),
        Duration::from_secs(DEFAULT_LOCAL_POLL_SECS)
    );
    let mut ex_low = BTreeMap::new();
    ex_low.insert("poll_interval_seconds".to_string(), json!(1));
    cfg.settings.accounts.push(make_plan_acc("a_low", ex_low));
    assert_eq!(
        resolve_local_poll_interval(&cfg),
        Duration::from_secs(MIN_LOCAL_POLL_SECS)
    );
    cfg.settings.accounts.clear();
    let mut ex_hi = BTreeMap::new();
    ex_hi.insert("poll_interval_seconds".to_string(), json!(9999));
    cfg.settings.accounts.push(make_plan_acc("a_hi", ex_hi));
    assert_eq!(
        resolve_local_poll_interval(&cfg),
        Duration::from_secs(MAX_LOCAL_POLL_SECS)
    );
    let mut ex_mid = BTreeMap::new();
    ex_mid.insert("poll_interval_seconds".to_string(), json!(45));
    cfg.settings.accounts.push(make_plan_acc("a_mid", ex_mid));
    assert_eq!(resolve_local_poll_interval(&cfg), Duration::from_secs(45));

    // 2. `notify_enabled` combined with global `alert.enabled`.
    let mut ex_off = BTreeMap::new();
    ex_off.insert("notify_enabled".to_string(), json!(false));
    cfg.settings.accounts.push(make_plan_acc("muted", ex_off));
    let disabled = disabled_quota_account_ids(&cfg);
    assert!(disabled.contains("muted"));
    assert!(!disabled.contains("a_mid"));

    let mut ev = AlertEvaluator::new();
    let now = Utc::now();
    let mut view = crate::runtime::state_load::load_live_view_state(
        std::path::Path::new("nonexistent-tpm-test"),
        false,
    )
    .as_ref()
    .clone();
    view.accounts = vec![
        PlanAccountView {
            id: "muted".to_string(),
            name: "Muted".to_string(),
            brand_id: "volcengine".to_string(),
            tone: "warning".to_string(),
            windows: vec![WindowQuotaView {
                label: "5h".to_string(),
                used_percent: 95.0,
                tone: "warning".to_string(),
                risk: String::new(),
                threshold_percent: 10.0,
                reset_label: "1h".to_string(),
            }],
            last_error: None,
            is_stale: false,
            stale_hint: None,
            updated_hint: None,
        },
        PlanAccountView {
            id: "a_mid".to_string(),
            name: "Active".to_string(),
            brand_id: "volcengine".to_string(),
            tone: "warning".to_string(),
            windows: vec![WindowQuotaView {
                label: "5h".to_string(),
                used_percent: 95.0,
                tone: "warning".to_string(),
                risk: String::new(),
                threshold_percent: 10.0,
                reset_label: "1h".to_string(),
            }],
            last_error: None,
            is_stale: false,
            stale_hint: None,
            updated_hint: None,
        },
    ];
    let fired =
        ev.evaluate_view_state_with_disabled(&view, AlertPolicy::all_enabled(30), &disabled, now);
    assert_eq!(fired.len(), 1);
    assert_eq!(fired[0].dedup_key, "low_quota:a_mid:5h");

    // 3. `default_daily_budget`, `default_monthly_budget`, `default_spike_10m_threshold` fallbacks.
    let mut prefs = MeteredPreferences::default();
    prefs
        .extra
        .insert("default_daily_budget".to_string(), json!("12.5"));
    prefs
        .extra
        .insert("default_monthly_budget".to_string(), json!("120"));
    prefs
        .extra
        .insert("default_spike_10m_threshold".to_string(), json!("4"));
    prefs.accounts.push(MeteredAccountConfig {
        account_id: "m_default".to_string(),
        provider: "deepseek".to_string(),
        label: "Defaulted".to_string(),
        enabled: true,
        region: "cn-beijing".to_string(),
        base_url: String::new(),
        reuse_plan_credentials: false,
        currency: "CNY".to_string(),
        daily_budget: None,
        monthly_budget: None,
        balance_alert_threshold: None,
        spike_10m_threshold: None,
        proxy_inject_key: false,
        refresh_minutes: 15,
        allow_unauthenticated_passthrough: false,
        extra: BTreeMap::new(),
    });
    prefs.accounts.push(MeteredAccountConfig {
        account_id: "m_override".to_string(),
        provider: "deepseek".to_string(),
        label: "Override".to_string(),
        enabled: true,
        region: "cn-beijing".to_string(),
        base_url: String::new(),
        reuse_plan_credentials: false,
        currency: "CNY".to_string(),
        daily_budget: Some("99".to_string()),
        monthly_budget: Some("999".to_string()),
        balance_alert_threshold: None,
        spike_10m_threshold: Some("50".to_string()),
        proxy_inject_key: false,
        refresh_minutes: 15,
        allow_unauthenticated_passthrough: false,
        extra: BTreeMap::new(),
    });
    let mut tz = TzContext::new(&prefs, now, 0);
    let mut rollup = CompactRollup::default();
    let (ev_day, today_ymd, now_ym) = tz.classify("m_default", "deepseek", now.timestamp_millis());
    ingest_into_rollup(
        &mut rollup,
        "deepseek-v4".to_string(),
        "m_default".to_string(),
        "deepseek".to_string(),
        "local_proxy".to_string(),
        TokenDims::default(),
        1,
        now.timestamp_millis(),
        Decimal::from(10),
        "CNY",
        ev_day,
        today_ymd,
        now_ym,
    );
    let agg = materialize_agg(&rollup, &HashMap::new(), &prefs, &HashMap::new(), now, 0);
    let d_in = agg
        .budget_inputs
        .iter()
        .find(|b| b.account_id == "m_default");
    let o_in = agg
        .budget_inputs
        .iter()
        .find(|b| b.account_id == "m_override");
    assert_eq!(
        d_in.and_then(|b| b.daily_budget),
        "12.5".parse::<Decimal>().ok()
    );
    assert_eq!(
        d_in.and_then(|b| b.monthly_budget),
        Some(Decimal::from(120))
    );
    assert_eq!(
        d_in.and_then(|b| b.spike_10m_threshold),
        Some(Decimal::from(4))
    );
    assert_eq!(o_in.and_then(|b| b.daily_budget), Some(Decimal::from(99)));
    assert_eq!(
        o_in.and_then(|b| b.monthly_budget),
        Some(Decimal::from(999))
    );
    assert_eq!(
        o_in.and_then(|b| b.spike_10m_threshold),
        Some(Decimal::from(50))
    );
}
