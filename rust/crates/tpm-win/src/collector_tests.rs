#![forbid(unsafe_code)]

//! Extracted unit tests for `collector.rs` (keeps `collector.rs` well under 600 LOC).

use std::sync::Arc;
use std::time::{Duration, Instant};

use chrono::Utc;
use tpm_core::http::{HttpError, HttpRequest, HttpResponse, HttpTransport};
use tpm_core::ledger::MeteredLedger;
use tpm_core::providers::models::Credentials;
use tpm_core::schema::config::PlanAccountConfig;
use tpm_core::sys_win::process_spi::SpiProcessSampler;

use crate::alerts::AlertEvaluator;
use crate::collector::{
    plan_poll_interval, run_one_cycle, should_poll_plans, AlertMailbox, BackgroundCollector,
    CycleState,
};
use crate::collector_live::poll_plan_account;
use crate::state::SharedStateHandle;

struct FakeTransport;
impl HttpTransport for FakeTransport {
    fn send(&self, _req: &HttpRequest) -> Result<HttpResponse, HttpError> {
        Ok(HttpResponse {
            status: 200,
            headers: Vec::new(),
            body: br#"{"Result":{"QuotaPercent":35.0,"ResetTime":"2026-12-24T00:00:00Z"}}"#
                .to_vec(),
        })
    }
}

#[test]
fn collector_stops_and_joins_cleanly_without_spawning_proxy_when_disabled() {
    let dir = std::env::temp_dir().join(format!(
        "tpm-m3a-collector-{}",
        uuid::Uuid::new_v4().simple()
    ));
    let _ = std::fs::create_dir_all(&dir);
    let mailbox = Arc::new(SharedStateHandle::new());
    let mut c = BackgroundCollector::start(dir.clone(), 0, Arc::clone(&mailbox), true);
    c.trigger_refresh();
    c.stop_and_join();
    assert!(mailbox.take_latest().is_some());
    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn poll_plan_account_uses_mock_transport_and_falls_back_gracefully() {
    let dir = std::env::temp_dir().join(format!("tpm-m3a-poll-{}", uuid::Uuid::new_v4().simple()));
    let _ = std::fs::create_dir_all(&dir);
    let acc = PlanAccountConfig {
        account_id: "default_volcengine".to_string(),
        provider: "volcengine".to_string(),
        label: "Volc Test".to_string(),
        enabled: true,
        region: "cn-beijing".to_string(),
        plan_scope: "all".to_string(),
        extra: Default::default(),
    };
    let no_cred = |_p: &str, _id: &str| None;
    let view = poll_plan_account(&dir, &acc, 10.0, FakeTransport, &no_cred, Utc::now());
    assert_eq!(view.tone, "unconfigured");

    let fake_cred = |_p: &str, _id: &str| Credentials::new("ak-test", "sk-test").ok();
    let _ = poll_plan_account(&dir, &acc, 10.0, FakeTransport, &fake_cred, Utc::now());
    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn proxy_error_preserves_existing_m3_data() {
    let dir = std::env::temp_dir().join(format!(
        "tpm-m3a-proxyerr-{}",
        uuid::Uuid::new_v4().simple()
    ));
    let _ = std::fs::create_dir_all(&dir);
    let listener = std::net::TcpListener::bind("127.0.0.1:0");
    assert!(listener.is_ok());
    if let Ok(bound) = listener {
        let busy_port = bound.local_addr().map(|a| a.port()).unwrap_or(0);
        let cfg = serde_json::json!({
            "schema_version": 1,
            "proxy": { "enabled": true, "port": busy_port, "inject_stream_usage": true }
        });
        let _ = std::fs::write(dir.join("metered.json"), cfg.to_string());
        let mailbox = SharedStateHandle::new();
        let alerts = AlertMailbox::default();
        let mut ev = AlertEvaluator::new();
        let mut spi = SpiProcessSampler::new();
        let mut watcher = None;
        let mut ph = None;
        let mut err = None;
        let mut cs = CycleState::new(&dir);
        run_one_cycle(
            &dir,
            0,
            &mailbox,
            &alerts,
            &mut ev,
            &mut spi,
            &mut watcher,
            &mut ph,
            &mut err,
            &mut cs,
            true,
            false,
            true,
        );
        let snap = mailbox.take_latest();
        assert!(snap.is_some());
        if let Some(s) = snap {
            let m3 = s.m3.as_ref();
            assert!(
                m3.and_then(|m| m.proxy_error.as_deref()).is_some(),
                "busy port must surface proxy_error without wiping m3"
            );
        }
        drop(cs);
        drop(bound);
    }
    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn collector_cycle_preserves_explicit_dual_write_opt_out() {
    let dir = std::env::temp_dir().join(format!("tpm-m4a-keep0-{}", uuid::Uuid::new_v4().simple()));
    let _ = std::fs::create_dir_all(&dir);
    if let Ok(ledger) = MeteredLedger::open_in_data_dir(&dir) {
        let _ = ledger.set_jsonl_dual_write_compat(false);
    }
    let mailbox = SharedStateHandle::new();
    let alerts = AlertMailbox::default();
    let mut ev = AlertEvaluator::new();
    let mut spi = SpiProcessSampler::new();
    let mut watcher = None;
    let mut ph = None;
    let mut err = None;
    let mut cs = CycleState::new(&dir);
    run_one_cycle(
        &dir,
        0,
        &mailbox,
        &alerts,
        &mut ev,
        &mut spi,
        &mut watcher,
        &mut ph,
        &mut err,
        &mut cs,
        true,
        false,
        true,
    );
    let persisted = MeteredLedger::open_in_data_dir(&dir)
        .and_then(|l| l.jsonl_dual_write_compat())
        .ok();
    assert_eq!(persisted, Some(false));
    drop(cs);
    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn plan_poll_throttling_respects_refresh_minutes_and_manual_force() {
    let now = Instant::now();
    let sig = vec![(
        "a1".to_string(),
        "volcengine".to_string(),
        "cn-beijing".to_string(),
    )];
    let future = Some(now + plan_poll_interval(15));
    assert_eq!(plan_poll_interval(0), Duration::from_secs(60));
    assert_eq!(plan_poll_interval(15), Duration::from_secs(900));
    assert!(!should_poll_plans(false, now, future, &sig, &sig));
    assert!(should_poll_plans(true, now, future, &sig, &sig));
    assert!(should_poll_plans(
        false,
        now + Duration::from_secs(901),
        future,
        &sig,
        &sig
    ));
    assert!(should_poll_plans(false, now, future, &[], &sig));
}

#[test]
fn l1_p0_3_history_filter_preserves_cached_plan_and_metered_balances() {
    let dir = std::env::temp_dir().join(format!("tpm-l1p03-{}", uuid::Uuid::new_v4().simple()));
    let _ = std::fs::create_dir_all(&dir);
    let cfg = serde_json::json!({
        "schema_version": 1,
        "settings": {
            "accounts": [{
                "account_id": "a1", "provider": "volcengine", "region": "cn-beijing",
                "label": "Volc", "enabled": true, "plan_scope": "all"
            }]
        }
    });
    let met = serde_json::json!({
        "schema_version": 1,
        "accounts": [{ "account_id": "m1", "provider": "deepseek", "label": "DS", "enabled": true }]
    });
    let _ = std::fs::write(dir.join("config.json"), cfg.to_string());
    let _ = std::fs::write(dir.join("metered.json"), met.to_string());
    let ledger = MeteredLedger::open_in_data_dir(&dir);
    assert!(ledger.is_ok());
    drop(ledger);

    let mailbox = Arc::new(SharedStateHandle::new());
    let alerts = AlertMailbox::default();
    let mut ev = AlertEvaluator::new();
    let mut spi = SpiProcessSampler::new();
    let mut watcher = None;
    let mut ph = None;
    let mut err = None;
    let mut cs = CycleState::new(&dir);
    cs.cached_plan_accounts = Some(vec![crate::state::PlanAccountView {
        id: "a1".to_string(),
        name: "Volc".to_string(),
        brand_id: "volcengine".to_string(),
        tone: "ok".to_string(),
        windows: vec![crate::state::WindowQuotaView {
            label: "5h".to_string(),
            used_percent: 42.0,
            reset_label: "1h".to_string(),
            tone: "ok".to_string(),
            risk: "ok".to_string(),
            threshold_percent: 10.0,
        }],
        last_error: None,
        is_stale: false,
    }]);
    cs.cached_plan_updated_label = Some("12:34".to_string());
    cs.cached_metered_balances
        .insert("m1".to_string(), rust_decimal::Decimal::new(1250, 2));
    cs.selected_history_account = Some("a1".to_string());

    run_one_cycle(
        &dir,
        0,
        &mailbox,
        &alerts,
        &mut ev,
        &mut spi,
        &mut watcher,
        &mut ph,
        &mut err,
        &mut cs,
        true,
        false,
        false,
    );
    let snap = mailbox.take_latest();
    assert!(snap.is_some());
    if let Some(vs) = snap {
        assert_eq!(vs.accounts.len(), 1);
        assert_eq!(vs.accounts[0].windows[0].used_percent, 42.0);
        assert_eq!(vs.updated_label, "12:34");
        assert_eq!(
            vs.metered.accounts[0].balance,
            Some(rust_decimal::Decimal::new(1250, 2))
        );
    }
    drop(cs);
    let _ = std::fs::remove_dir_all(&dir);
}

struct CaptureTransport<'a> {
    urls: &'a std::sync::Mutex<Vec<String>>,
    body: &'a str,
}
impl HttpTransport for CaptureTransport<'_> {
    fn send(&self, req: &HttpRequest) -> Result<HttpResponse, HttpError> {
        if let Ok(mut guard) = self.urls.lock() {
            guard.push(req.url.clone());
        }
        Ok(HttpResponse::json(200, self.body))
    }
}

#[test]
fn b07_validate_plan_base_url_blocks_ssrf_and_non_https_and_wires_plan_scope() {
    use crate::collector_live::{poll_plan_account_with_spi_rows, validate_plan_base_url};
    for bad in [
        "http://open.volcengineapi.com",
        "https://127.0.0.1",
        "https://localhost",
        "https://[::1]",
        "https://[::ffff:127.0.0.1]",
        "https://10.0.0.1",
        "https://169.254.169.254",
        "https://evil.example.com",
        "https://evil-volces.com",
        "https://user:pass@open.volcengineapi.com",
        "https://open.volcengineapi.com?x=1",
    ] {
        assert!(
            validate_plan_base_url("volcengine", bad).is_err(),
            "must reject {bad}"
        );
    }
    assert!(validate_plan_base_url("volcengine", "https://open.volcengineapi.com").is_ok());
    assert!(validate_plan_base_url("bailian", "https://business.aliyuncs.com").is_ok());
    assert!(validate_plan_base_url("xiaomi_mimo", "https://token-plan-cn.xiaomimimo.com").is_ok());
    assert!(validate_plan_base_url("antigravity", "https://open.volcengineapi.com").is_err());

    let dir = std::env::temp_dir().join(format!("tpm-b07-{}", uuid::Uuid::new_v4().simple()));
    let _ = std::fs::create_dir_all(&dir);
    let mut bad_extra = std::collections::BTreeMap::new();
    bad_extra.insert(
        "base_url".to_string(),
        serde_json::json!("https://169.254.169.254"),
    );
    let bad_acc = PlanAccountConfig {
        account_id: "v1".to_string(),
        provider: "volcengine".to_string(),
        region: "cn-beijing".to_string(),
        label: "Bad".to_string(),
        enabled: true,
        plan_scope: "coding_plan".to_string(),
        extra: bad_extra,
    };
    let hits = std::sync::atomic::AtomicUsize::new(0);
    struct RefCount<'a>(&'a std::sync::atomic::AtomicUsize);
    impl HttpTransport for RefCount<'_> {
        fn send(&self, _req: &HttpRequest) -> Result<HttpResponse, HttpError> {
            self.0.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
            Ok(HttpResponse::json(200, "{}"))
        }
    }
    let load_cred = |_: &str, _: &str| Credentials::new("ak", "sk").ok();
    let view = poll_plan_account_with_spi_rows(
        &dir,
        &bad_acc,
        10.0,
        RefCount(&hits),
        &load_cred,
        Some(&[]),
        Utc::now(),
    );
    assert_eq!(hits.load(std::sync::atomic::Ordering::SeqCst), 0);
    assert_eq!(view.tone, "error");
    assert!(view.last_error.is_some());

    // Valid custom allowlisted host + plan_scope rewrites origin and hits transport.
    let urls = std::sync::Mutex::new(Vec::new());
    let mut ok_extra = std::collections::BTreeMap::new();
    ok_extra.insert(
        "base_url".to_string(),
        serde_json::json!("https://ark.cn-beijing.volces.com"),
    );
    let ok_acc = PlanAccountConfig {
        extra: ok_extra,
        plan_scope: "coding_plan".to_string(),
        ..bad_acc
    };
    let _ = poll_plan_account_with_spi_rows(
        &dir,
        &ok_acc,
        10.0,
        CaptureTransport {
            urls: &urls,
            body: r#"{"Result":{"QuotaPercent":20.0,"ResetTime":"2026-12-26T00:00:00Z"}}"#,
        },
        &load_cred,
        Some(&[]),
        Utc::now(),
    );
    let seen = urls.lock().map(|g| g.clone()).unwrap_or_default();
    assert!(
        !seen.is_empty(),
        "valid custom base_url must reach transport"
    );
    assert!(seen
        .iter()
        .all(|u| u.starts_with("https://ark.cn-beijing.volces.com/")));
    assert!(seen.iter().any(|u| u.contains("Coding")));
    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn d34_cycle_retains_last_good_agents_prefs_on_corrupt_file() {
    let dir = std::env::temp_dir().join(format!("tpm-d34-cyc-{}", uuid::Uuid::new_v4().simple()));
    let _ = std::fs::create_dir_all(&dir);
    let _ = std::fs::write(
        dir.join("agents.json"),
        r#"{"schema_version":2,"agents":{"enabled":true,"island_show_idle":false}}"#,
    );
    let mailbox = Arc::new(SharedStateHandle::new());
    let alerts = AlertMailbox::default();
    let mut ev = AlertEvaluator::new();
    let mut spi = SpiProcessSampler::new();
    let mut watcher = None;
    let mut ph = None;
    let mut err = None;
    let mut cs = CycleState::new(&dir);
    run_one_cycle(
        &dir,
        0,
        &mailbox,
        &alerts,
        &mut ev,
        &mut spi,
        &mut watcher,
        &mut ph,
        &mut err,
        &mut cs,
        true,
        false,
        false,
    );
    assert_eq!(
        mailbox.take_latest().map(|s| s.agent_island_show_idle),
        Some(false)
    );

    let _ = std::fs::write(dir.join("agents.json"), "{broken");
    run_one_cycle(
        &dir,
        0,
        &mailbox,
        &alerts,
        &mut ev,
        &mut spi,
        &mut watcher,
        &mut ph,
        &mut err,
        &mut cs,
        true,
        false,
        false,
    );
    assert_eq!(
        mailbox.take_latest().map(|s| s.agent_island_show_idle),
        Some(false)
    );
    drop(cs);
    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn d35_fuse_and_view_projection_propagates_bot_flag_without_leaking_to_subagent() {
    let now = Utc::now();
    let parent = tpm_core::agent::OrcaSessionInfo {
        orca_session_id: "bot-parent".to_string(),
        agent_id: "claude_code".to_string(),
        native_session_ids: vec!["nat-parent".to_string()],
        lease_live: true,
        is_bot: true,
        is_bot_ws_only: false,
        last_turn_at_ms: now.timestamp_millis(),
        updated_at_ms: now.timestamp_millis(),
        ..Default::default()
    };
    let sub = tpm_core::agent::OrcaSessionInfo {
        orca_session_id: "sub-child".to_string(),
        agent_id: "claude_code".to_string(),
        native_session_ids: vec!["nat-child".to_string()],
        lease_live: true,
        is_bot: true,
        is_bot_ws_only: true,
        last_turn_at_ms: now.timestamp_millis(),
        updated_at_ms: now.timestamp_millis(),
        ..Default::default()
    };
    let act_p = tpm_core::agent::orca_discovery::OrcaLiveActivity {
        orca_session_id: "bot-parent".to_string(),
        agent_id: "claude_code".to_string(),
        native_session_id: "nat-parent".to_string(),
        phase: "running".to_string(),
        detail: "执行工具".to_string(),
        workspace_label: "bot".to_string(),
        started_at: Some(now),
        updated_at: now,
        owner_pid: None,
        parent_orca_session_id: None,
        subagent_group_key: String::new(),
    };
    let act_s = tpm_core::agent::orca_discovery::OrcaLiveActivity {
        orca_session_id: "sub-child".to_string(),
        native_session_id: "nat-child".to_string(),
        parent_orca_session_id: Some("bot-parent".to_string()),
        subagent_group_key: "Worker".to_string(),
        ..act_p.clone()
    };
    let mut merged = std::collections::BTreeMap::new();
    crate::collector_orca_agents::fuse_orca_infos_full(
        &[parent, sub],
        &[&act_p, &act_s],
        None,
        None,
        &[],
        &std::collections::BTreeMap::new(),
        &mut merged,
        now,
    );
    let snap = tpm_core::agent::AgentActivitySnapshot {
        sessions: merged.into_values().collect(),
        observed_at: Some(now),
    };
    let (rows, _) =
        crate::collector_agent_signals::build_agent_views_from_snapshot(&snap, false, now);
    assert!(rows.iter().any(|r| !r.is_subagent && r.is_bot));
    assert!(rows.iter().any(|r| r.is_subagent && !r.is_bot));
}

#[test]
fn d36_today_dims_conserves_today_tokens_and_models_sorted_desc() {
    let dir = std::env::temp_dir().join(format!("tpm-d36-{}", uuid::Uuid::new_v4().simple()));
    let _ = std::fs::create_dir_all(&dir);
    let now = chrono::DateTime::parse_from_rfc3339("2026-12-25T10:00:00Z")
        .map(|d| d.with_timezone(&Utc))
        .unwrap_or_else(|_| Utc::now());
    let yest = now - chrono::Duration::days(1);
    let ledger = MeteredLedger::open_in_data_dir(&dir);
    assert!(ledger.is_ok());
    if let Ok(l) = ledger {
        let conn = l.conn();
        for (id, model, inp, out, cr, cw, rs, ts) in [
            (
                "e1",
                "m-small",
                100i64,
                50i64,
                20i64,
                10i64,
                5i64,
                now.timestamp_millis(),
            ),
            ("e2", "m-big", 500, 300, 100, 0, 50, now.timestamp_millis()),
            ("e3", "m-mid", 200, 100, 50, 0, 0, now.timestamp_millis()),
            (
                "e4",
                "m-top",
                900,
                400,
                200,
                0,
                100,
                yest.timestamp_millis(),
            ),
        ] {
            let dt = chrono::DateTime::<Utc>::from_timestamp_millis(ts).unwrap_or(now);
            let ts_utc = dt.to_rfc3339();
            let utc_month = dt.format("%Y-%m").to_string();
            let res = conn.execute(
                "INSERT INTO events (event_id, ts_utc, ts_epoch_ms, utc_month, account_id, provider, source, model, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, reasoning_tokens, reasoning_included_in_output, requests, estimated_cost_dec, currency)
                 VALUES (?1, ?2, ?3, ?4, 'm1', 'deepseek', 'local_proxy', ?5, ?6, ?7, ?8, ?9, ?10, 1, 1, '1.0', 'CNY')",
                rusqlite::params![id, ts_utc, ts, utc_month, model, inp, out, cr, cw, rs],
            );
            assert!(res.is_ok(), "insert event {id} failed: {res:?}");
        }
    }
    let prefs = tpm_core::schema::metered::MeteredPreferences::default();
    let mut cache = crate::collector_metered::MeteredAggCache::new();
    let agg = crate::collector_metered::load_metered_aggregates_with_tz(
        &dir,
        &prefs,
        &std::collections::HashMap::new(),
        now,
        0,
        &mut cache,
    );
    assert!(agg.is_some());
    if let Some(a) = agg {
        assert_eq!(a.summary.today_dims.total(), a.summary.today_tokens);
        assert_eq!(a.summary.today_tokens, 180 + 900 + 350);
        let top3: Vec<&str> = a
            .models
            .iter()
            .take(3)
            .map(|m| m.model_key.as_str())
            .collect();
        assert_eq!(top3, vec!["m-top", "m-big", "m-mid"]);
    }
    let _ = std::fs::remove_dir_all(&dir);
}
