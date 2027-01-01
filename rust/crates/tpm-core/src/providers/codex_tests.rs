use std::fs;

use chrono::{Duration, TimeZone, Utc};

use super::codex::{CodexClient, CodexRpcSource};
use super::models::{ProviderErrorDetail, ProviderResult};
use serde_json::Value;

struct FailingRpc;

impl CodexRpcSource for FailingRpc {
    fn read_rate_limits(&self) -> ProviderResult<Value> {
        Err(ProviderErrorDetail::network("rpc offline"))
    }
}

#[test]
fn codex_tier2_rejects_missing_timestamp_and_accepts_valid_timestamp() {
    let base = std::env::temp_dir().join(format!(
        "tpm-codex-ts-honesty-{}",
        uuid::Uuid::new_v4().simple()
    ));
    let _ = fs::create_dir_all(&base);
    let now = Utc
        .with_ymd_and_hms(2026, 12, 30, 10, 0, 0)
        .single()
        .unwrap_or_else(Utc::now);
    let future_reset = (now + Duration::hours(2)).to_rfc3339();

    // Missing timestamp must NOT fabricate `now`; Tier 2 skips it and returns Tier 1 error.
    let no_ts = format!(
        "{{\"type\":\"event_msg\",\"payload\":{{\"type\":\"token_count\",\"rate_limits\":{{\"primary\":{{\"used_percent\":25,\"window_minutes\":300,\"resets_at\":\"{future_reset}\"}}}}}}}}\n"
    );
    let _ = fs::write(base.join("missing_ts.jsonl"), no_ts);
    let mut client = CodexClient::new(FailingRpc, Some(base.clone()));
    let err = client.query(now);
    assert!(
        err.is_err(),
        "missing timestamp must not fabricate fresh snapshot"
    );

    // Valid timestamp succeeds normally.
    let with_ts = format!(
        "{{\"type\":\"event_msg\",\"timestamp\":\"{}\",\"payload\":{{\"type\":\"token_count\",\"rate_limits\":{{\"primary\":{{\"used_percent\":25,\"window_minutes\":300,\"resets_at\":\"{future_reset}\"}}}}}}}}\n",
        (now - Duration::minutes(5)).to_rfc3339()
    );
    let _ = fs::write(base.join("missing_ts.jsonl"), with_ts);
    let ok = client.query(now);
    assert!(ok.is_ok(), "valid timestamp should succeed");
    if let Ok(snap) = ok {
        assert_eq!(snap.queried_at, now - Duration::minutes(5));
    }

    let _ = fs::remove_dir_all(&base);
}
