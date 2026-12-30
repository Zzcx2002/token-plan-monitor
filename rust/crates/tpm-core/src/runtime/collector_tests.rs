#![forbid(unsafe_code)]

//! Extracted unit tests for `collector.rs` (keeps `collector.rs` well under 600 LOC).

use std::sync::Arc;
use std::time::{Duration, Instant};

use chrono::Utc;
use crate::http::{HttpError, HttpRequest, HttpResponse, HttpTransport};
use crate::ledger::MeteredLedger;
use crate::providers::models::Credentials;
use crate::schema::config::PlanAccountConfig;
use crate::runtime::proc_platform::{DataDirWatcher, PlatformProcessSampler};

use crate::runtime::alerts::AlertEvaluator;
use crate::runtime::collector::{
    plan_poll_interval, run_one_cycle, should_poll_plans, AlertMailbox, BackgroundCollector,
    CycleState,
};
use crate::runtime::collector_live::poll_plan_account;
use crate::runtime::state::SharedStateHandle;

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

fn run_cycle_once(
    dir: &std::path::Path,
    mailbox: &SharedStateHandle,
    cs: &mut CycleState,
    force: bool,
) {
    let alerts = AlertMailbox::default();
    let mut ev = AlertEvaluator::new();
    let mut spi = PlatformProcessSampler::new();
    let mut watcher: DataDirWatcher = crate::runtime::proc_platform::watch_data_dir(dir);
    let mut ph = None;
    let mut err = None;
    let stop_flag = std::sync::atomic::AtomicBool::new(false);
    let wake: crate::runtime::WakeSink = Arc::new(|| {});
    let vault = crate::runtime::MemorySecretBackend::new();
    run_one_cycle(
        dir,
        &wake,
        mailbox,
        &alerts,
        &mut ev,
        &mut spi,
        &mut watcher,
        &mut ph,
        &mut err,
        cs,
        &vault,
        true,
        true,
        false,
        force,
        &stop_flag,
    );
}

#[test]
fn collector_stops_and_joins_cleanly_without_spawning_proxy_when_disabled() {
    let dir = std::env::temp_dir().join(format!(
        "tpm-m3a-collector-{}",
        uuid::Uuid::new_v4().simple()
    ));
    let _ = std::fs::create_dir_all(&dir);
    let _ = std::fs::write(
        dir.join("metered.json"),
        r#"{"schema_version":1,"log_reader":{"enabled":false}}"#,
    );
    let mailbox = Arc::new(SharedStateHandle::new());
    let mut c = BackgroundCollector::start(dir.clone(), 0, Arc::clone(&mailbox), true);
    c.trigger_refresh();
    let deadline = Instant::now() + Duration::from_secs(5);
    let mut got_snapshot = false;
    while Instant::now() < deadline {
        if mailbox.take_latest().is_some() {
            got_snapshot = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    c.stop_and_join();
    assert!(got_snapshot);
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
        let mut cs = CycleState::new(&dir);
        run_cycle_once(&dir, &mailbox, &mut cs, true);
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
    let mut cs = CycleState::new(&dir);
    run_cycle_once(&dir, &mailbox, &mut cs, true);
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
    let s = |sc: &str, bu: &str| {
        vec![(
            "a1".into(),
            "volcengine".into(),
            "cn-beijing".into(),
            sc.into(),
            bu.into(),
        )]
    };
    let (sig, fut) = (s("all", ""), Some(now + plan_poll_interval(15)));
    assert_eq!(
        (plan_poll_interval(0), plan_poll_interval(15)),
        (Duration::from_secs(60), Duration::from_secs(900))
    );
    assert!(!should_poll_plans(false, now, fut, &sig, &sig));
    assert!(should_poll_plans(true, now, fut, &sig, &sig));
    assert!(should_poll_plans(
        false,
        now + Duration::from_secs(901),
        fut,
        &sig,
        &sig
    ));
    assert!(should_poll_plans(false, now, fut, &[], &sig));
    assert!(should_poll_plans(
        false,
        now,
        fut,
        &sig,
        &s("coding_plan", "")
    ));
    assert!(should_poll_plans(
        false,
        now,
        fut,
        &sig,
        &s("all", "https://open.volcengineapi.com")
    ));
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
    let mut cs = CycleState::new(&dir);
    cs.cached_plan_accounts = Some(vec![crate::runtime::state::PlanAccountView {
        id: "a1".to_string(),
        name: "Volc".to_string(),
        brand_id: "volcengine".to_string(),
        tone: "ok".to_string(),
        windows: vec![crate::runtime::state::WindowQuotaView {
            label: "5h".to_string(),
            used_percent: 42.0,
            reset_label: "1h".to_string(),
            tone: "ok".to_string(),
            risk: "ok".to_string(),
            threshold_percent: 10.0,
        }],
        last_error: None,
        is_stale: false,
        stale_hint: None,
        updated_hint: None,
    }]);
    cs.cached_plan_updated_label = Some("12:34".to_string());
    cs.cached_metered_balances
        .insert("m1".to_string(), rust_decimal::Decimal::new(1250, 2));
    cs.selected_history_account = Some("a1".to_string());

    run_cycle_once(&dir, &mailbox, &mut cs, false);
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
    reqs: &'a std::sync::Mutex<Vec<(String, String, String)>>,
    body: &'a str,
}
impl HttpTransport for CaptureTransport<'_> {
    fn send(&self, req: &HttpRequest) -> Result<HttpResponse, HttpError> {
        let hdr = |n: &str| {
            req.headers
                .iter()
                .find(|(k, _)| k.eq_ignore_ascii_case(n))
                .map(|(_, v)| v.clone())
                .unwrap_or_default()
        };
        if let Ok(mut g) = self.reqs.lock() {
            g.push((req.url.clone(), hdr("host"), hdr("authorization")));
        }
        let out = if req.url.contains("generateAccessToken") {
            r#"{"cliAccessToken":"tok-1"}"#
        } else {
            self.body
        };
        Ok(HttpResponse::json(200, out))
    }
}

#[test]
fn b07_validate_plan_base_url_blocks_ssrf_and_non_https_and_wires_plan_scope() {
    use crate::runtime::collector_live::{poll_plan_account_with_spi_rows, validate_plan_base_url};
    let check_err = |prov: &str, url: &str| {
        let err = validate_plan_base_url(prov, url)
            .err()
            .unwrap_or_else(|| panic!("must reject {prov} {url}"));
        assert!(
            !err.chars().any(|c| c.is_ascii_alphabetic()),
            "error must be pure Chinese: {err}"
        );
    };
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
        "https://open.volcengineapi.com#f",
        "https://attacker-bucket.tos-cn-beijing.volces.com:8443",
        "https://attacker-bucket.tos-cn-beijing.volces.com",
        "https://ark.cn-beijing.volces.com",
        "https://open.volcengineapi.com:8443",
        "https://open.volcengineapi.com/v1",
        "https://modelstudio.cn-beijing.aliyuncs.com",
    ] {
        check_err("volcengine", bad);
    }
    for bad in [
        "https://attacker-bucket.oss-cn-beijing.aliyuncs.com:8443",
        "https://attacker-bucket.oss-cn-beijing.aliyuncs.com",
        "https://foo.aliyun.com",
        "https://modelstudio.cn-beijing.aliyuncs.com:8443",
        "https://modelstudio.cn-beijing.aliyuncs.com/v1",
        "https://open.volcengineapi.com",
    ] {
        check_err("bailian", bad);
    }
    for bad in [
        "https://evil.xiaomimimo.com",
        "https://xiaomimimo.com",
        "https://token-plan-cn.xiaomimimo.com:8443",
        "https://token-plan-cn.xiaomimimo.com/v1",
    ] {
        check_err("xiaomi_mimo", bad);
    }
    check_err("antigravity", "https://open.volcengineapi.com");
    assert!(validate_plan_base_url("volcengine", "https://open.volcengineapi.com").is_ok());
    for h in crate::providers::signing::ALIYUN_OFFICIAL_HOSTS {
        assert!(validate_plan_base_url("bailian", &format!("https://{h}")).is_ok());
    }
    for r in ["cn", "sgp", "ams"] {
        assert!(validate_plan_base_url(
            "xiaomi_mimo",
            &format!("https://token-plan-{r}.xiaomimimo.com")
        )
        .is_ok());
    }

    let dir = std::env::temp_dir().join(format!("tpm-b07-{}", uuid::Uuid::new_v4().simple()));
    let _ = std::fs::create_dir_all(&dir);
    let load_cred = |_: &str, _: &str| Credentials::new("ak", "sk").ok();
    let mk_acc = |id: &str, prov: &str, reg: &str, scope: &str, bu: &str| PlanAccountConfig {
        account_id: id.into(),
        provider: prov.into(),
        region: reg.into(),
        label: id.into(),
        enabled: true,
        plan_scope: scope.into(),
        extra: [("base_url".into(), serde_json::json!(bu))]
            .into_iter()
            .collect(),
    };
    let reqs = std::sync::Mutex::new(Vec::new());
    let take = || {
        let mut g = reqs.lock().unwrap_or_else(|e| e.into_inner());
        std::mem::take(&mut *g)
    };
    let poll = |acc: &PlanAccountConfig, body: &str| {
        poll_plan_account_with_spi_rows(
            &dir,
            acc,
            10.0,
            CaptureTransport { reqs: &reqs, body },
            &load_cred,
            Some(&[]),
            Utc::now(),
        )
    };

    for bad in [
        "https://169.254.169.254",
        "https://ark.cn-beijing.volces.com",
    ] {
        let v = poll(
            &mk_acc("v1", "volcengine", "cn-beijing", "coding_plan", bad),
            "{}",
        );
        assert!(take().is_empty() && v.tone == "error" && v.last_error.is_some());
    }
    let _ = poll(
        &mk_acc(
            "v2",
            "volcengine",
            "cn-beijing",
            "coding_plan",
            "https://open.volcengineapi.com",
        ),
        r#"{"Result":{"QuotaPercent":20.0,"ResetTime":"2026-12-26T00:00:00Z"}}"#,
    );
    let seen = take();
    assert!(
        !seen.is_empty()
            && seen.iter().all(
                |(u, h, a)| u.starts_with("https://open.volcengineapi.com/?")
                    && h == "open.volcengineapi.com"
                    && a.starts_with("HMAC-SHA256 ")
            )
    );
    assert!(seen.iter().any(|(u, _, _)| u.contains("Coding")));

    let _ = poll(
        &mk_acc(
            "b1",
            "bailian",
            "cn-beijing",
            "coding_plan",
            "https://modelstudio.cn-beijing.aliyuncs.com",
        ),
        r#"{"success":true,"data":{}}"#,
    );
    let seen = take();
    assert!(seen.iter().any(|(u, h, a)| u
        == "https://modelstudio.cn-beijing.aliyuncs.com/modelstudio/cli/generateAccessToken"
        && h == "modelstudio.cn-beijing.aliyuncs.com"
        && a.starts_with("ACS3-HMAC-SHA256 ")));
    assert!(seen.iter().any(|(u, _, a)| u
        .starts_with("https://bailian-cs.console.aliyun.com/cli/api.json?")
        && a == "Bearer tok-1"));

    let _ = poll(
        &mk_acc(
            "m1",
            "xiaomi_mimo",
            "cn",
            "token_plan",
            "https://token-plan-sgp.xiaomimimo.com",
        ),
        r#"{"data":{"plan_code":"pro","quota":{"total_credits":100,"used_credits":10}}}"#,
    );
    let seen = take();
    assert_eq!(seen.len(), 1);
    assert_eq!(
        (seen[0].0.as_str(), seen[0].2.as_str()),
        (
            "https://token-plan-sgp.xiaomimimo.com/v1/platform/token_plan",
            "Bearer sk"
        )
    );
    assert!(std::fs::remove_dir_all(&dir).is_ok());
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
    let mut cs = CycleState::new(&dir);
    run_cycle_once(&dir, &mailbox, &mut cs, false);
    assert_eq!(
        mailbox.take_latest().map(|s| s.agent_island_show_idle),
        Some(false)
    );

    let _ = std::fs::write(dir.join("agents.json"), "{broken");
    run_cycle_once(&dir, &mailbox, &mut cs, false);
    assert_eq!(
        mailbox.take_latest().map(|s| s.agent_island_show_idle),
        Some(false)
    );
    drop(cs);
    let _ = std::fs::remove_dir_all(&dir);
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
    let prefs = crate::schema::metered::MeteredPreferences::default();
    let mut cache = crate::runtime::collector_metered::MeteredAggCache::new();
    let agg = crate::runtime::collector_metered::load_metered_aggregates_with_tz(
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
    drop(cache);
    assert!(std::fs::remove_dir_all(&dir).is_ok());
}
