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
