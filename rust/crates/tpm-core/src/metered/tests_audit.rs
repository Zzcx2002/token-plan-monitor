#![forbid(unsafe_code)]

use std::collections::BTreeMap;
use std::fs;
use std::path::PathBuf;

use chrono::{DateTime, Utc};
use rusqlite::Connection;
use rust_decimal::Decimal;
use serde_json::json;

use crate::http::{HttpError, HttpResponse, MockTransport};
use crate::metered::clients::bailian::normalize_bailian_model;
use crate::metered::clients::deepseek::DeepSeekMeteredClient;
use crate::metered::clients::map_http_err;
use crate::metered::readers::hermes_reader::{HermesDbCursor, MAX_HERMES_PK_CURSORS};
use crate::metered::readers::sqlite_reader::{SqliteAgentKind, SqliteSessionTokenReader};
use crate::metered::readers::{companion_sqlite_path, sqlite_readonly_uri, CLAUDE_LOG_ACCOUNT_ID};
use crate::metered::reconciler::{
    build_view_state, deduplicate_events, BuildViewStateOptions, MeteredAccountState,
};
use crate::metered::token_stats::{
    build_token_island_summary, build_token_stats, TodayTokenAccumulator, TokenStatsOptions,
};
use crate::providers::models::ErrorCategory;
use crate::schema::metered::MeteredAccountConfig;
use crate::schema::metered_ledger::{MeteredLedgerEvent, TokenUsageBreakdown};

fn ts(rfc3339: &str) -> DateTime<Utc> {
    DateTime::parse_from_rfc3339(rfc3339)
        .map(|d| d.with_timezone(&Utc))
        .unwrap_or(DateTime::<Utc>::UNIX_EPOCH)
}

fn make_temp_dir(label: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("tpm-audit-{label}-{}", uuid::Uuid::new_v4()));
    assert!(fs::create_dir_all(&dir).is_ok(), "create temp dir");
    dir
}

fn make_event(
    id: &str,
    rfc3339: &str,
    model: &str,
    source: &str,
    input: i64,
    output: i64,
    rid: Option<&str>,
) -> MeteredLedgerEvent {
    MeteredLedgerEvent {
        v: 1,
        id: id.to_string(),
        t: rfc3339.to_string(),
        account_id: CLAUDE_LOG_ACCOUNT_ID.to_string(),
        provider: "openai_compatible".to_string(),
        model: model.to_string(),
        usage: TokenUsageBreakdown {
            input_tokens: input,
            output_tokens: output,
            cache_read_tokens: 0,
            cache_write_tokens: 0,
            reasoning_tokens: 0,
            requests: 1,
            reasoning_included_in_output: None,
            extra: BTreeMap::new(),
        },
        estimated_cost: Some("0.001".to_string()),
        cache_saved_cost: None,
        currency: "USD".to_string(),
        pricing_rule_id: None,
        status_code: 200,
        latency_ms: 100,
        source: source.to_string(),
        rid: rid.map(str::to_string),
        host: None,
        extra: BTreeMap::new(),
    }
}

fn make_acct_cfg() -> MeteredAccountConfig {
    MeteredAccountConfig {
        account_id: CLAUDE_LOG_ACCOUNT_ID.to_string(),
        provider: "openai_compatible".to_string(),
        label: CLAUDE_LOG_ACCOUNT_ID.to_string(),
        enabled: true,
        region: "cn-beijing".to_string(),
        base_url: String::new(),
        reuse_plan_credentials: false,
        currency: "USD".to_string(),
        daily_budget: None,
        monthly_budget: None,
        balance_alert_threshold: None,
        spike_10m_threshold: None,
        proxy_inject_key: false,
        refresh_minutes: 15,
        allow_unauthenticated_passthrough: true,
        extra: BTreeMap::new(),
    }
}

#[test]
fn sqlite_readonly_uri_and_poll_handle_chinese_and_special_chars() {
    let dir = make_temp_dir("sqlite-utf8");
    for (db_name, kind, msg_id) in [
        (
            "测试#1 a%20b_opencode.db",
            SqliteAgentKind::OpenCode,
            "oc_u1",
        ),
        ("张三数据_mimocode.db", SqliteAgentKind::MimoCode, "mc_u1"),
    ] {
        let db_path = dir.join(db_name);
        let Ok(conn) = Connection::open(&db_path) else {
            panic!("create db {db_name}");
        };
        let seed_res = conn.execute_batch(&format!(
            "CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT);
             CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, time_created INT, time_updated INT, data TEXT);
             INSERT INTO session VALUES ('s1', 'C:/work/proj');
             INSERT INTO message VALUES ('{msg_id}', 's1', 1797933600000, 1797933601000,
                 '{{\"role\":\"assistant\",\"finish\":\"stop\",\"modelID\":\"claude-sonnet-4-6\",\"time\":{{\"completed\":1797933601000}},\"tokens\":{{\"input\":120,\"output\":30}}}}');"
        ));
        assert!(seed_res.is_ok(), "seed db {db_name}");
        drop(conn);

        let Some(uri) = sqlite_readonly_uri(&db_path) else {
            panic!("sqlite_readonly_uri returned None for {db_name}");
        };
        assert!(uri.starts_with("file:///") || uri.starts_with("file://"));
        assert!(uri.ends_with("?mode=ro"));
        if db_name.contains('#') {
            assert!(uri.contains("%23"), "expected # escaped in {uri}");
            assert!(uri.contains("%2520"), "expected %20 escaped in {uri}");
            assert!(uri.contains("测试"), "expected UTF-8 preserved in {uri}");
        } else {
            assert!(
                uri.contains("张三数据"),
                "expected UTF-8 preserved in {uri}"
            );
        }

        let mut reader = SqliteSessionTokenReader::new();
        let (events, _changed) = reader.poll_db(&db_path, kind, &[], None, false);
        let matched: Vec<_> = events
            .iter()
            .filter(|e| e.rid.as_deref() == Some(msg_id))
            .collect();
        assert_eq!(matched.len(), 1, "expected event from {db_name}");
        assert!(!companion_sqlite_path(&db_path, "-wal").exists());
        assert!(!companion_sqlite_path(&db_path, "-shm").exists());
    }
    let _ = fs::remove_dir_all(&dir);
}

#[test]
fn today_accumulator_handles_dedup_upgrade_rollover_cross_midnight_and_out_of_order() {
    let start_now = ts("2026-12-21T23:59:50Z");
    let sess = Some(ts("2026-12-21T23:59:00Z"));
    let mut acc = TodayTokenAccumulator::new(start_now, sess, 0);

    // Push initial event, duplicate with lower tokens (ignored), upgrade to local_proxy.
    let e1 = make_event(
        "e1",
        "2026-12-21T23:59:52Z",
        "model-a",
        "local_log",
        100,
        20,
        None,
    );
    let e1_worse = make_event(
        "e1",
        "2026-12-21T23:59:52Z",
        "model-a",
        "local_log",
        50,
        10,
        None,
    );
    let e1_proxy = make_event(
        "e1",
        "2026-12-21T23:59:54Z",
        "model-b",
        "local_proxy",
        200,
        50,
        None,
    );
    acc.push_event(&e1);
    acc.push_event(&e1_worse);
    acc.push_event(&e1_proxy);
    let s1 = acc.summary(ts("2026-12-21T23:59:58Z"));
    assert_eq!(s1.today_total, 250);
    assert_eq!(s1.session_total, 250);
    assert_eq!(s1.active_model.as_deref(), Some("model-b"));
    assert_eq!(s1.top_models.len(), 1);
    assert_eq!(s1.top_models[0].model, "model-b");

    // Silent midnight rollover via summary(now) clears today_totals but keeps recent_delta/live_tpm.
    let s_silent = acc.summary(ts("2026-12-22T00:00:02Z"));
    assert_eq!(s_silent.today_total, 0);
    assert!(!s_silent.has_data);
    assert!(s_silent.top_models.is_empty());
    assert_eq!(s_silent.live_tokens_per_min, 250);
    assert_eq!(s_silent.recent_delta, 250);
    assert_eq!(s_silent.session_total, 250);

    // Push today event and out-of-order yesterday event within 15s window.
    let e_today = make_event(
        "e2",
        "2026-12-22T00:00:03Z",
        "model-c",
        "local_log",
        300,
        100,
        None,
    );
    let e_yest_ooo = make_event(
        "e3",
        "2026-12-21T23:59:57Z",
        "model-c",
        "local_log",
        10,
        5,
        None,
    );
    let e_old_ooo = make_event(
        "e4",
        "2026-12-21T23:58:00Z",
        "model-c",
        "local_log",
        40,
        10,
        None,
    );
    acc.push_event(&e_today);
    acc.push_event(&e_yest_ooo);
    acc.push_event(&e_old_ooo);
    let s_after = acc.summary(ts("2026-12-22T00:00:05Z"));
    assert_eq!(s_after.today_total, 400);
    assert_eq!(s_after.live_tokens_per_min, 665); // 250 + 400 + 15 (excludes e_old_ooo)
    assert_eq!(s_after.recent_delta, 665);
    assert_eq!(s_after.top_models[0].model, "model-c");
    assert_eq!(s_after.top_models[0].recent_delta, 400); // only local_today entries

    // Push-triggered rollover to next day rebuilds aggregates cleanly.
    let e_next = make_event(
        "e5",
        "2026-12-23T00:00:01Z",
        "model-d",
        "local_log",
        70,
        30,
        None,
    );
    acc.push_event(&e_next);
    assert_eq!(acc.local_today(), ts("2026-12-23T00:00:00Z").date_naive());
    let s_next = acc.summary(ts("2026-12-23T00:00:05Z"));
    assert_eq!(s_next.today_total, 100);
    assert_eq!(s_next.top_models.len(), 1);
    assert_eq!(s_next.top_models[0].model, "model-d");
    assert_eq!(s_next.recent_delta, 100);
}

#[test]
fn map_http_err_classifies_all_variants_accurately() {
    assert_eq!(
        map_http_err(HttpError::InvalidHeader("bad".into()), "svc").category,
        ErrorCategory::Configuration
    );
    assert_eq!(
        map_http_err(HttpError::InvalidUrl("bad".into()), "svc").category,
        ErrorCategory::Configuration
    );
    assert_eq!(
        map_http_err(HttpError::InsecureNonLoopback("host".into()), "svc").category,
        ErrorCategory::Configuration
    );
    assert_eq!(
        map_http_err(HttpError::ResponseTooLarge { limit: 1024 }, "svc").category,
        ErrorCategory::Parse
    );
    for err in [
        HttpError::Timeout("slow".into()),
        HttpError::Tls("cert".into()),
        HttpError::ConnectionReset("rst".into()),
        HttpError::Transport("io".into()),
    ] {
        assert_eq!(map_http_err(err, "svc").category, ErrorCategory::Network);
    }

    let cfg = make_acct_cfg();
    let transport_cfg =
        MockTransport::from_responses(vec![Err(HttpError::InvalidHeader("crlf".into()))]);
    let Ok(client_cfg) = DeepSeekMeteredClient::new(&cfg, "k", &transport_cfg) else {
        panic!("deepseek client cfg");
    };
    let Err(err_cfg) = client_cfg.fetch_balance(ts("2026-12-22T00:00:00Z")) else {
        panic!("expected cfg err");
    };
    assert_eq!(err_cfg.category, ErrorCategory::Configuration);

    let transport_big =
        MockTransport::from_responses(vec![Err(HttpError::ResponseTooLarge { limit: 100 })]);
    let Ok(client_big) = DeepSeekMeteredClient::new(&cfg, "k", &transport_big) else {
        panic!("deepseek client big");
    };
    let Err(err_big) = client_big.fetch_balance(ts("2026-12-22T00:00:00Z")) else {
        panic!("expected parse err");
    };
    assert_eq!(err_big.category, ErrorCategory::Parse);

    let _ = HttpResponse::json(200, "{}");
}

#[test]
fn hermes_cursor_json_roundtrip_preserves_lru_order_and_evicts_oldest() {
    let mut cursor = HermesDbCursor::default();
    for i in 0..MAX_HERMES_PK_CURSORS {
        cursor.set_watermark(format!("z_key_{i:04}"), [i as i64, 0, 0, 0, 0, 1]);
    }
    // Touch z_key_0000 so z_key_0001 becomes the oldest LRU entry.
    cursor.set_watermark("z_key_0000".to_string(), [9999, 0, 0, 0, 0, 2]);
    let encoded = cursor.to_json();
    let Some(mut decoded) = HermesDbCursor::from_json(&encoded) else {
        panic!("decode cursor");
    };
    assert_eq!(decoded.watermarks.len(), MAX_HERMES_PK_CURSORS);
    assert_eq!(decoded.watermarks[0].0, "z_key_0001");
    assert_eq!(
        decoded.watermarks.last().map(|(k, _)| k.as_str()),
        Some("z_key_0000")
    );

    decoded.set_watermark("a_new".to_string(), [1, 2, 3, 4, 5, 6]);
    assert!(decoded.get_watermark("z_key_0001").is_none());
    assert_eq!(
        decoded.get_watermark("z_key_0000"),
        Some([9999, 0, 0, 0, 0, 2])
    );
    assert_eq!(decoded.get_watermark("a_new"), Some([1, 2, 3, 4, 5, 6]));
}

#[test]
fn same_timestamp_active_model_picks_first_entry() {
    let now = ts("2026-12-22T12:00:00Z");
    let e_first = make_event(
        "a_first",
        "2026-12-22T11:59:55Z",
        "model-alpha",
        "local_log",
        100,
        20,
        None,
    );
    let e_second = make_event(
        "b_second",
        "2026-12-22T11:59:55Z",
        "model-beta",
        "local_log",
        100,
        20,
        None,
    );
    let acct = MeteredAccountState {
        config: make_acct_cfg(),
        status: "ok".to_string(),
        balance: None,
        today_cost: Decimal::ZERO,
        today_status: "ok".to_string(),
        month_cost: Decimal::ZERO,
        month_status: "ok".to_string(),
        month_usage: TokenUsageBreakdown::default(),
        today_usage: TokenUsageBreakdown::default(),
        cache_saved_month: Decimal::ZERO,
        model_breakdown: Vec::new(),
        daily_buckets: Vec::new(),
        last_synced_at: Some(now),
        error: None,
        error_category: None,
        bills_truncated: false,
        display_currency: "USD".to_string(),
    };
    let state = build_view_state(
        &[acct],
        &[e_first.clone(), e_second.clone()],
        &[],
        &BuildViewStateOptions {
            now,
            local_tz_offset_sec: 0,
            ..BuildViewStateOptions::default()
        },
    );
    let stats = build_token_stats(
        &state,
        &TokenStatsOptions {
            now,
            tz_offset_sec: 0,
            ..TokenStatsOptions::default()
        },
    );
    assert_eq!(stats.active_model.as_deref(), Some("model-alpha"));

    let summary = build_token_island_summary(&state, now, None, 0);
    assert_eq!(summary.active_model.as_deref(), Some("model-alpha"));

    let mut acc = TodayTokenAccumulator::new(now, None, 0);
    acc.push_event(&e_first);
    acc.push_event(&e_second);
    assert_eq!(acc.summary(now), summary);
}

#[test]
fn dedup_closest_candidate_uses_exact_microsecond_boundary() {
    // Pass 3: 120.0005s must stay separate; 120.0000s must dedup.
    let p3_proxy = make_event(
        "p3p",
        "2026-12-22T10:00:00.000000Z",
        "gpt-5",
        "local_proxy",
        500,
        100,
        None,
    );
    let p3_out = make_event(
        "p3o",
        "2026-12-22T10:02:00.000500Z",
        "gpt-5",
        "local_log",
        500,
        100,
        None,
    );
    let kept_out = deduplicate_events(&[p3_proxy.clone(), p3_out]);
    assert_eq!(kept_out.len(), 2);

    let p3_in = make_event(
        "p3i",
        "2026-12-22T10:02:00.000000Z",
        "gpt-5",
        "local_log",
        500,
        100,
        None,
    );
    let kept_in = deduplicate_events(&[p3_proxy, p3_in]);
    assert_eq!(kept_in.len(), 1);

    // Pass 2: 600.0005s must stay separate; 600.0000s must dedup.
    let p2_proxy = make_event(
        "p2p",
        "2026-12-22T10:00:00.000000Z",
        "gpt-5",
        "local_proxy",
        500,
        100,
        Some("req-1"),
    );
    let p2_out = make_event(
        "p2o",
        "2026-12-22T10:10:00.000500Z",
        "gpt-5",
        "local_log",
        501,
        102,
        Some("req-1"),
    );
    assert_eq!(deduplicate_events(&[p2_proxy.clone(), p2_out]).len(), 2);

    let p2_in = make_event(
        "p2i",
        "2026-12-22T10:10:00.000000Z",
        "gpt-5",
        "local_log",
        501,
        102,
        Some("req-1"),
    );
    assert_eq!(deduplicate_events(&[p2_proxy, p2_in]).len(), 1);
}

#[test]
fn bailian_extract_kv_model_handles_turkish_dotted_i() {
    let item = json!({
        "InstanceConfig": "İnfo:abc; model = Qwen3-Max"
    });
    let Some(obj) = item.as_object() else {
        panic!("expected object");
    };
    assert_eq!(normalize_bailian_model(obj), "qwen3-max");
}

#[test]
fn sqlite_reader_parses_iso_string_completed_timestamp() {
    let dir = make_temp_dir("sqlite-iso-completed");
    let db_path = dir.join("opencode.db");
    let Ok(conn) = Connection::open(&db_path) else {
        panic!("create db");
    };
    let seed_res = conn.execute_batch(
        "CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT);
         CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, time_created INT, time_updated INT, data TEXT);
         INSERT INTO session VALUES ('s1', 'C:/work/proj');
         INSERT INTO message VALUES ('msg_iso', 's1', 1797933600000, 1797933601000,
             '{\"role\":\"assistant\",\"finish\":\"stop\",\"modelID\":\"claude-sonnet-4-6\",\"time\":{\"completed\":\"2026-12-22T10:15:30Z\"},\"tokens\":{\"input\":10,\"output\":5}}');",
    );
    assert!(seed_res.is_ok(), "seed db");
    drop(conn);

    let mut reader = SqliteSessionTokenReader::new();
    let (events, _changed) = reader.poll_db(&db_path, SqliteAgentKind::OpenCode, &[], None, false);
    assert_eq!(events.len(), 1);
    assert_eq!(events[0].t, "2026-12-22T10:15:30Z");
    let _ = fs::remove_dir_all(&dir);
}
