#![forbid(unsafe_code)]

use std::collections::BTreeMap;
use std::fs;
use std::path::PathBuf;

use chrono::{DateTime, NaiveDate, TimeZone, Utc};
use rusqlite::Connection;
use rust_decimal::Decimal;
use serde_json::json;

use crate::decimal::{decimal_to_str, parse_decimal_str};
use crate::http::{HttpResponse, MockTransport};
use crate::metered::clients::bailian::BailianMeteredClient;
use crate::metered::clients::deepseek::DeepSeekMeteredClient;
use crate::metered::clients::mimo::XiaomiMiMoMeteredClient;
use crate::metered::clients::openai_compat::OpenAiCompatMeteredClient;
use crate::metered::clients::volcengine::VolcengineMeteredClient;
use crate::metered::csv_export::{
    export_metered_daily_buckets_csv, export_metered_events_csv, format_token_stats_csv,
    sanitize_csv_cell,
};
use crate::metered::pricing::{
    builtin_price_rules, compute_cache_saved, compute_cost, estimate_cost, PriceRule,
};
use crate::metered::pricing_catalog::{
    BUILTIN_PRICE_RULE_SPECS, METERED_PROVIDER_BAILIAN, METERED_PROVIDER_DEEPSEEK,
    METERED_PROVIDER_OPENAI_COMPAT, METERED_PROVIDER_VOLCENGINE, METERED_PROVIDER_XIAOMI_MIMO,
};
use crate::metered::readers::hermes_reader::{is_local_proxy_base_url, HermesSqliteTokenReader};
use crate::metered::readers::jsonl_parsers::{
    parse_antigravity_line, parse_claude_line, parse_codex_line_with_state, parse_openclaw_line,
};
use crate::metered::readers::jsonl_reader::{JsonlLogKind, JsonlLogReader};
use crate::metered::readers::sqlite_reader::{SqliteAgentKind, SqliteSessionTokenReader};
use crate::metered::readers::{
    companion_sqlite_path, open_sqlite_readonly, OrcaHintIndex, CLAUDE_LOG_ACCOUNT_ID,
};
use crate::metered::reconciler::{
    approx_converted, build_view_state, deduplicate_events, reconcile_account,
    BuildViewStateOptions, ReconcileAccountOptions,
};
use crate::metered::token_stats::{
    build_token_island_summary, build_token_stats, TodayTokenAccumulator, TokenStatsOptions,
};
use crate::schema::metered::{FxConversionConfig, MeteredAccountConfig};
use crate::schema::metered_ledger::{
    MeteredLedgerEvent, OfficialDailyBill, TokenUsageBreakdown, METERED_LEDGER_VERSION,
};

fn test_temp_dir(tag: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!(
        "tpm-metered-test-{tag}-{}",
        uuid::Uuid::new_v4().simple()
    ));
    let _ = fs::create_dir_all(&dir);
    dir
}

fn utc(y: i32, m: u32, d: u32, h: u32, min: u32, s: u32) -> DateTime<Utc> {
    Utc.with_ymd_and_hms(y, m, d, h, min, s)
        .single()
        .unwrap_or(DateTime::<Utc>::UNIX_EPOCH)
}

fn acct_cfg(id: &str, provider: &str, currency: &str, base_url: &str) -> MeteredAccountConfig {
    MeteredAccountConfig {
        account_id: id.to_string(),
        provider: provider.to_string(),
        label: id.to_string(),
        enabled: true,
        region: "cn-beijing".to_string(),
        base_url: base_url.to_string(),
        reuse_plan_credentials: false,
        currency: currency.to_string(),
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
fn builtin_catalog_has_exact_68_valid_rules() {
    assert_eq!(BUILTIN_PRICE_RULE_SPECS.len(), 68);
    assert_eq!(builtin_price_rules().len(), 68);
}

#[test]
fn pricing_off_peak_deepseek_utc_and_three_state_reasoning() {
    let rule = PriceRule::new(
        "custom.ds",
        METERED_PROVIDER_DEEPSEEK,
        "deepseek-reasoner",
        "CNY",
        Decimal::from(4),
        Decimal::from(16),
        Some(Decimal::from(1)),
        None,
        Some(Decimal::from(8)),
        Some(parse_decimal_str("0.5", "m").ok().unwrap_or(Decimal::ONE)),
        Some("deepseek_utc".to_string()),
        "2026-12-01",
    )
    .ok();
    assert!(rule.is_some());
    let rules = rule.into_iter().collect::<Vec<_>>();

    let usage_inc = TokenUsageBreakdown {
        input_tokens: 1_000_000,
        output_tokens: 500_000,
        cache_read_tokens: 1_000_000,
        reasoning_tokens: 200_000,
        requests: 1,
        reasoning_included_in_output: Some(true),
        ..Default::default()
    };
    let off_peak = estimate_cost(
        METERED_PROVIDER_DEEPSEEK,
        "deepseek-reasoner",
        &usage_inc,
        utc(2026, 12, 10, 17, 0, 0),
        &rules,
        "CNY",
    );
    assert!(off_peak.off_peak_applied);
    // Input 2.0 + pure_out 0.3M*8=2.4 + reasoning 0.2M*4=0.8 + cache_read 0.5 = 5.7
    assert_eq!(off_peak.cost.map(decimal_to_str).as_deref(), Some("5.7"));
    // Cache saved: 1M * (2.0 - 0.5) = 1.5
    assert_eq!(
        off_peak.cache_saved.map(decimal_to_str).as_deref(),
        Some("1.5")
    );

    let peak = compute_cost(
        METERED_PROVIDER_DEEPSEEK,
        "deepseek-reasoner",
        &usage_inc,
        utc(2026, 12, 10, 10, 0, 0),
        &rules,
        "CNY",
    );
    assert_eq!(peak.map(decimal_to_str).as_deref(), Some("11.4"));
    assert_eq!(
        compute_cache_saved(
            METERED_PROVIDER_DEEPSEEK,
            "deepseek-reasoner",
            &usage_inc,
            utc(2026, 12, 10, 10, 0, 0),
            &rules,
            "CNY",
        )
        .map(decimal_to_str)
        .as_deref(),
        Some("3")
    );

    // Honesty rule: unmatched model returns None
    let unknown = estimate_cost(
        METERED_PROVIDER_OPENAI_COMPAT,
        "totally-unknown-model-xyz",
        &usage_inc,
        utc(2026, 12, 10, 10, 0, 0),
        &[],
        "USD",
    );
    assert!(unknown.cost.is_none());
    assert!(unknown.rule_id.is_none());
}

#[test]
fn five_metered_clients_work_offline_with_mock_transport() {
    let now = utc(2026, 12, 22, 10, 0, 0);

    // 1. Volcengine
    let t_volc = MockTransport::new();
    t_volc.push_response(Ok(HttpResponse::json(
        200,
        &json!({
            "Result": {
                "Currency": "CNY",
                "AvailableBalance": "120.50",
                "CashBalance": "100.00",
                "CouponAmount": "20.50"
            }
        })
        .to_string(),
    )));
    let cfg_v = acct_cfg("volc_1", METERED_PROVIDER_VOLCENGINE, "CNY", "");
    let volc = VolcengineMeteredClient::new(&cfg_v, "ak-test", "sk-test", &t_volc);
    let bal_v = volc.fetch_balance(now).ok();
    assert_eq!(
        bal_v.as_ref().and_then(|b| b.total_available.as_deref()),
        Some("120.5")
    );

    // 2. Bailian (ACS3)
    let t_bailian = MockTransport::new();
    t_bailian.push_response(Ok(HttpResponse::json(
        200,
        &json!({
            "Success": true,
            "Data": {
                "Currency": "CNY",
                "AvailableAmount": "1,234.56",
                "AvailableCashAmount": "1,000.00",
                "CreditAmount": "234.56"
            }
        })
        .to_string(),
    )));
    let cfg_b = acct_cfg("bailian_1", METERED_PROVIDER_BAILIAN, "CNY", "");
    let bailian = BailianMeteredClient::new(&cfg_b, "ak-test", "sk-test", &t_bailian);
    let bal_b = bailian.fetch_balance(now).ok();
    assert_eq!(
        bal_b.as_ref().and_then(|b| b.total_available.as_deref()),
        Some("1234.56")
    );

    // 3. DeepSeek
    let t_ds = MockTransport::new();
    t_ds.push_response(Ok(HttpResponse::json(
        200,
        &json!({
            "is_available": true,
            "balance_infos": [
                {"currency": "CNY", "total_balance": "42.00", "granted_balance": "10.00", "topped_up_balance": "32.00"}
            ]
        })
        .to_string(),
    )));
    let cfg_d = acct_cfg("ds_1", METERED_PROVIDER_DEEPSEEK, "CNY", "");
    let ds = DeepSeekMeteredClient::new(&cfg_d, "sk-ds-demo", &t_ds).ok();
    assert!(ds.is_some());
    if let Some(client) = ds {
        let bal = client.fetch_balance(now).ok();
        assert_eq!(
            bal.as_ref().and_then(|b| b.total_available.as_deref()),
            Some("42")
        );
    }

    // 4. Xiaomi MiMo
    let t_mimo = MockTransport::new();
    t_mimo.push_response(Ok(HttpResponse::json(
        200,
        &json!({
            "code": 0,
            "data": {
                "currency": "CNY",
                "total_available": "88.50",
                "cash_balance": "80.00",
                "gift_balance": "8.50",
                "points": "500"
            }
        })
        .to_string(),
    )));
    let cfg_m = acct_cfg("mimo_1", METERED_PROVIDER_XIAOMI_MIMO, "CNY", "");
    let mimo = XiaomiMiMoMeteredClient::new(&cfg_m, "sk-mimo-demo", &t_mimo).ok();
    assert!(mimo.is_some());
    if let Some(client) = mimo {
        let bal = client.fetch_balance(now).ok();
        assert_eq!(
            bal.as_ref().and_then(|b| b.total_available.as_deref()),
            Some("88.5")
        );
    }

    // 5. OpenAI-compatible (OpenRouter credits)
    let t_or = MockTransport::new();
    t_or.push_response(Ok(HttpResponse::json(
        200,
        &json!({"data": {"total_credits": "25.00", "total_usage": "4.25"}}).to_string(),
    )));
    let cfg_o = acct_cfg(
        "or_1",
        METERED_PROVIDER_OPENAI_COMPAT,
        "USD",
        "https://openrouter.ai/api/v1",
    );
    let or_client = OpenAiCompatMeteredClient::new(&cfg_o, "sk-or-demo", &t_or).ok();
    assert!(or_client.is_some());
    if let Some(client) = or_client {
        let bal = client.fetch_balance(now).ok().flatten();
        assert_eq!(
            bal.as_ref().and_then(|b| b.total_available.as_deref()),
            Some("20.75")
        );
    }
}

#[test]
fn readonly_sqlite_creates_zero_wal_shm_and_blocks_writes() {
    let dir = test_temp_dir("ro-sqlite");
    let db_path = dir.join("mimocode.db");
    {
        let conn = Connection::open(&db_path).ok();
        assert!(conn.is_some());
        if let Some(c) = conn {
            let _ = c.execute_batch(
                "CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT);
                 CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, time_created INT, time_updated INT, data TEXT);
                 INSERT INTO session VALUES ('s1', 'C:/work/demo');
                 INSERT INTO message VALUES ('m1', 's1', 1700000000000, 1700000001000, '{\"role\":\"assistant\",\"finish\":\"stop\",\"modelID\":\"mimo-v2-pro\",\"time\":{\"completed\":1700000001000},\"tokens\":{\"input\":100,\"output\":50,\"reasoning\":10,\"cache\":{\"read\":20,\"write\":5}}}');",
            );
        }
    }
    let wal = companion_sqlite_path(&db_path, "-wal");
    let shm = companion_sqlite_path(&db_path, "-shm");
    assert!(!wal.exists());
    assert!(!shm.exists());

    // Verify open_sqlite_readonly enforces NO_MUTEX, ?mode=ro (no immutable=1),
    // query_only=ON, busy_timeout<=250, and rejects unsafe symlink/dir targets.
    let flags = crate::metered::readers::sqlite_ro_open_flags();
    assert!(flags.contains(rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY));
    assert!(flags.contains(rusqlite::OpenFlags::SQLITE_OPEN_URI));
    assert!(flags.contains(rusqlite::OpenFlags::SQLITE_OPEN_NO_MUTEX));
    let uri = crate::metered::readers::sqlite_readonly_uri(&db_path).unwrap_or_default();
    assert!(uri.contains("?mode=ro") && !uri.contains("immutable=1"));
    let ro = open_sqlite_readonly(&db_path, 1500);
    assert!(ro.is_some());
    if let Some(conn) = ro {
        let q_only: i64 = conn
            .query_row("PRAGMA query_only", [], |r| r.get(0))
            .unwrap_or(0);
        let busy: i64 = conn
            .query_row("PRAGMA busy_timeout", [], |r| r.get(0))
            .unwrap_or(0);
        assert_eq!(q_only, 1);
        assert_eq!(busy, 250);
        assert!(conn.execute("CREATE TABLE bad(id INT)", []).is_err());
        assert!(conn
            .execute("INSERT INTO session VALUES ('bad', 'x')", [])
            .is_err());
    }
    assert!(open_sqlite_readonly(&dir, 250).is_none());
    #[cfg(unix)]
    {
        let link_db = dir.join("sym.db");
        if std::os::unix::fs::symlink(&db_path, &link_db).is_ok() {
            assert!(open_sqlite_readonly(&link_db, 250).is_none());
        }
        let link_dir = test_temp_dir("sqlite-sym-anc");
        let anc_link = link_dir.join("anc");
        if std::os::unix::fs::symlink(&dir, &anc_link).is_ok() {
            assert!(open_sqlite_readonly(&anc_link.join("mimocode.db"), 250).is_none());
        }
        let _ = fs::remove_dir_all(&link_dir);
    }
    assert!(!wal.exists());
    assert!(!shm.exists());

    let mut reader = SqliteSessionTokenReader::new();
    let (evs, dirty) = reader.poll_db(&db_path, SqliteAgentKind::MimoCode, &[], None, false);
    assert!(dirty);
    assert_eq!(evs.len(), 1);
    assert_eq!(evs[0].usage.input_tokens, 100);
    assert_eq!(evs[0].usage.output_tokens, 50);
    assert!(!wal.exists());
    assert!(!shm.exists());
    let _ = fs::remove_dir_all(&dir);
}

#[test]
fn hermes_reader_watermark_rollback_and_proxy_self_exclusion() {
    let dir = test_temp_dir("hermes-ro");
    let db_path = dir.join("state.db");
    let now = utc(2026, 12, 22, 12, 0, 0);
    {
        let conn = Connection::open(&db_path).ok();
        assert!(conn.is_some());
        if let Some(c) = conn {
            let _ = c.execute_batch(
                "CREATE TABLE sessions (id TEXT PRIMARY KEY, cwd TEXT, last_activity_at REAL);
                 CREATE TABLE session_model_usage (
                    session_id TEXT, model TEXT, billing_provider TEXT, billing_base_url TEXT,
                    billing_mode TEXT, task TEXT, input_tokens INT, output_tokens INT,
                    cache_read_tokens INT, cache_write_tokens INT, reasoning_tokens INT,
                    requests INT, last_seen REAL
                 );
                 INSERT INTO sessions VALUES ('hs1', 'C:/Users/demo/orca/workspaces/p1', 1797940000);
                 INSERT INTO session_model_usage VALUES ('hs1', 'claude-sonnet-4-6', 'anthropic', 'https://api.anthropic.com', 'api', 'main', 1000, 400, 200, 0, 50, 2, 1797940000);
                 INSERT INTO session_model_usage VALUES ('hs2', 'claude-sonnet-4-6', 'anthropic', 'http://127.0.0.1:18765/v1', 'api', 'main', 999, 999, 0, 0, 0, 1, 1797940000);",
            );
        }
    }

    assert!(is_local_proxy_base_url(
        "http://127.0.0.1:18765/v1",
        &[18765]
    ));
    assert!(!is_local_proxy_base_url(
        "https://api.anthropic.com",
        &[18765]
    ));

    let orca = OrcaHintIndex::default();
    let mut reader = HermesSqliteTokenReader::new();
    let (evs, dirty) = reader.poll_db(&db_path, &[], Some(&orca), false, &[18765], now);
    assert!(dirty);
    assert_eq!(evs.len(), 1);
    assert_eq!(evs[0].host.as_deref(), Some("orca"));
    assert_eq!(evs[0].usage.reasoning_included_in_output, Some(true));
    assert_eq!(evs[0].usage.input_tokens, 1000);
    let _ = fs::remove_dir_all(&dir);
}

#[test]
fn jsonl_readers_and_incremental_accumulator_match_batch() {
    let ts = utc(2026, 12, 22, 11, 59, 50);
    let now = utc(2026, 12, 22, 12, 0, 0);

    let claude_line = r#"{"timestamp":"2026-12-22T11:59:50Z","requestId":"req-1","message":{"model":"claude-sonnet-4-6","usage":{"input_tokens":500,"output_tokens":200,"cache_read_input_tokens":300,"cache_creation_input_tokens":50}}}"#;
    let ev1 = parse_claude_line(claude_line, "s.jsonl", &[], ts, None);
    assert!(ev1.is_some());

    let codex_line = r#"{"timestamp":"2026-12-22T11:59:55Z","payload":{"model":"gpt-5","info":{"last_token_usage":{"input_tokens":400,"cached_input_tokens":100,"output_tokens":150,"reasoning_output_tokens":50},"total_token_usage":{"total_tokens":550}}}}"#;
    let (ev2, m, tot) = parse_codex_line_with_state(codex_line, "c.jsonl", &[], "", -1, ts, None);
    assert!(ev2.is_some());
    assert_eq!(m, "gpt-5");
    assert_eq!(tot, 550);

    let agy_line = r#"{"type":"PLANNER_RESPONSE","status":"DONE","model":"gemini-3-pro","step_index":3,"input_tokens":200,"output_tokens":80,"cache_read_tokens":50,"created_at":"2026-12-22T11:59:58Z"}"#;
    let ev3 = parse_antigravity_line(agy_line, "t.jsonl", "conv-1", &[], ts, None);
    assert!(ev3.is_some());

    let ocl_line = r#"{"type":"message","id":"m1","timestamp":"2026-12-22T11:59:59Z","message":{"role":"assistant","model":"deepseek-chat","responseId":"resp-9","usage":{"input":100,"output":40,"cacheRead":20,"cacheWrite":10}}}"#;
    let ev4 = parse_openclaw_line(ocl_line, "sess.jsonl", &[], ts, None);
    assert!(ev4.is_some());

    let events: Vec<MeteredLedgerEvent> = [ev1, ev2, ev3, ev4].into_iter().flatten().collect();
    assert_eq!(events.len(), 4);

    let cfg = acct_cfg(
        CLAUDE_LOG_ACCOUNT_ID,
        METERED_PROVIDER_OPENAI_COMPAT,
        "USD",
        "",
    );
    let acct_state = reconcile_account(
        &cfg,
        None,
        &[],
        &events,
        &ReconcileAccountOptions {
            now,
            local_tz_offset_sec: 8 * 3600,
            ..Default::default()
        },
    );
    let view = build_view_state(
        &[acct_state],
        &events,
        &[],
        &BuildViewStateOptions {
            log_reader_active: true,
            now,
            local_tz_offset_sec: 8 * 3600,
            ..Default::default()
        },
    );

    let sess_start = utc(2026, 12, 22, 11, 0, 0);
    let batch_island = build_token_island_summary(&view, now, Some(sess_start), 8 * 3600);
    let mut acc = TodayTokenAccumulator::new(now, Some(sess_start), 8 * 3600);
    for ev in &view.events {
        acc.push_event(ev);
    }
    let inc_island = acc.summary(now);
    assert_eq!(inc_island, batch_island);

    let stats = build_token_stats(
        &view,
        &TokenStatsOptions {
            range_key: "today".to_string(),
            now,
            session_started_at: Some(sess_start),
            tz_offset_sec: 8 * 3600,
            ..Default::default()
        },
    );
    assert_eq!(stats.totals.total_tokens(), batch_island.today_total);

    // CSV formula neutralization
    assert_eq!(
        sanitize_csv_cell("=CMD|' /C calc'!A0"),
        "'=CMD|' /C calc'!A0"
    );
    assert_eq!(sanitize_csv_cell("  +1+1"), "'  +1+1");
    assert_eq!(sanitize_csv_cell("-2+3"), "'-2+3");
    assert_eq!(sanitize_csv_cell("@SUM(A1)"), "'@SUM(A1)");
    assert_eq!(sanitize_csv_cell("\t=1"), "'\t=1");
    assert_eq!(sanitize_csv_cell("normal-model"), "normal-model");

    let csv_ev = export_metered_events_csv(&view.events, true);
    assert!(csv_ev.starts_with('\u{feff}'));
    let csv_stats = format_token_stats_csv(&stats);
    assert!(csv_stats.starts_with("model,sources,total_tokens"));
    let csv_b = export_metered_daily_buckets_csv(&view.daily_buckets, "USD");
    assert!(csv_b.starts_with("date,account_id,currency"));

    // Verify JsonlLogReader incremental poll on disk
    let dir = test_temp_dir("jsonl-inc");
    let fp = dir.join("proj.jsonl");
    let _ = fs::write(&fp, format!("{claude_line}\nbad-json-line\n"));
    let mut jr = JsonlLogReader::new();
    let (e_first, d_first) = jr.scan_root(&dir, JsonlLogKind::Claude, &[], None, false);
    assert!(d_first);
    assert_eq!(e_first.len(), 1);
    let (e_second, d_second) = jr.scan_root(&dir, JsonlLogKind::Claude, &[], None, false);
    assert!(!d_second);
    assert!(e_second.is_empty());
    let _ = fs::remove_dir_all(&dir);

    // Quick FX & dedup sanity
    let fx = FxConversionConfig {
        enabled: true,
        target_currency: "CNY".to_string(),
        rates: BTreeMap::from([("USD".to_string(), "7.25".to_string())]),
        extra: BTreeMap::new(),
    };
    let conv = approx_converted(
        &[
            ("CNY".to_string(), Decimal::from(10)),
            ("USD".to_string(), Decimal::from(2)),
        ],
        &fx,
    );
    assert_eq!(
        conv.map(|(c, d)| (c, decimal_to_str(d))),
        Some(("CNY".to_string(), "24.5".to_string()))
    );

    let deduped = deduplicate_events(&events);
    assert_eq!(deduped.len(), 4);
    let _ = OfficialDailyBill {
        date: NaiveDate::from_ymd_opt(2026, 12, 22)
            .map(|d| d.format("%Y-%m-%d").to_string())
            .unwrap_or_default(),
        account_id: "a".to_string(),
        model: "m".to_string(),
        usage: TokenUsageBreakdown::default(),
        actual_cost: "1".to_string(),
        currency: "CNY".to_string(),
        original_cost: None,
        discount_cost: None,
        grant_offset: None,
        source: "official_bill".to_string(),
        extra: BTreeMap::new(),
    };
    let _ = METERED_LEDGER_VERSION;
}
