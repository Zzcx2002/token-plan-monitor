#![forbid(unsafe_code)]

use std::fs;
use std::path::PathBuf;

use chrono::{DateTime, Utc};
use serde_json::{json, Value};

use crate::http::{HttpError, HttpResponse, MockTransport};
use crate::providers::antigravity::{
    parse_csrf_and_ports_from_args, AntigravityClient, LocalServerEndpoint, StaticServerDiscovery,
    RPC_GET_MODEL_CONFIGS, RPC_GET_USER_STATUS, RPC_RETRIEVE_QUOTA_SUMMARY,
};
use crate::providers::bailian_client::BailianClient;
use crate::providers::codex::{CodexClient, CodexRpcSource};
use crate::providers::mimo::XiaomiMiMoClient;
use crate::providers::models::{
    api_key_credentials, Credentials, ErrorCategory, ProviderErrorDetail, ProviderResult,
};
use crate::providers::volcengine::VolcengineClient;

fn fixed_now() -> DateTime<Utc> {
    DateTime::parse_from_rfc3339("2026-06-15T12:00:00Z")
        .map(|d| d.with_timezone(&Utc))
        .unwrap_or_else(|_| Utc::now())
}

#[test]
fn volcengine_client_queries_both_plans_symmetrically() -> ProviderResult<()> {
    let mock = MockTransport::from_responses(vec![
        Ok(HttpResponse::json(
            200,
            r#"{"Result":{"PlanType":"pro","AFPFiveHour":{"Quota":100,"Used":25,"ResetTime":1781542800}}}"#,
        )),
        Ok(HttpResponse::json(
            200,
            r#"{"Result":{"QuotaUsage":[{"Level":"5h","Percent":40,"ResetTimestamp":1781542800}]}}"#,
        )),
    ]);
    let creds = Credentials::new("ak-demo", "sk-demo")?;
    let mut client = VolcengineClient::new("cn-beijing", creds, mock.clone());
    let snaps = client.query_all("all", false, fixed_now())?;
    assert_eq!(snaps.len(), 2);
    assert_eq!(snaps[0].plan_type, "agent_plan");
    assert_eq!(snaps[0].plan_name.as_deref(), Some("Agent Plan Pro"));
    assert_eq!(snaps[1].plan_type, "coding_plan");
    assert_eq!(mock.recorded_requests().len(), 2);
    Ok(())
}

#[test]
fn bailian_client_mints_token_and_retries_once_on_not_logined() -> ProviderResult<()> {
    let mock = MockTransport::from_responses(vec![
        // 1. Token mint #1
        Ok(HttpResponse::json(200, r#"{"cliAccessToken":"tok-v1"}"#)),
        // 2. Gateway returns Console.NotLogined -> triggers single re-mint
        Ok(HttpResponse::json(
            200,
            r#"{"data":{"success":false,"errorCode":"Console.NotLogined","errorMsg":"expired"}}"#,
        )),
        // 3. Token mint #2
        Ok(HttpResponse::json(200, r#"{"cliAccessToken":"tok-v2"}"#)),
        // 4. Token plan usage succeeds
        Ok(HttpResponse::json(
            200,
            r#"{"data":{"DataV2":{"data":{"data":{"per5HourPercentage":0.25,"per5HourResetTime":1781542800000}}}}}"#,
        )),
        // 5. Subscription suffix succeeds
        Ok(HttpResponse::json(
            200,
            r#"{"data":{"DataV2":{"data":{"specCode":"pro"}}}}"#,
        )),
    ]);
    let creds = Credentials::new("ltai-demo", "sk-demo")?;
    let client = BailianClient::new("cn-beijing", creds, mock.clone());
    let snap = client.query(fixed_now())?;
    assert_eq!(snap.plan_type, "token_plan");
    assert_eq!(snap.plan_name.as_deref(), Some("Token Plan 个人版 Pro"));
    assert_eq!(snap.windows.len(), 1);
    assert!((snap.windows[0].used_percent - 25.0).abs() < 1e-9);
    assert_eq!(mock.recorded_requests().len(), 5);
    Ok(())
}

#[test]
fn mimo_client_queries_official_region_endpoint_and_rejects_redirect() -> ProviderResult<()> {
    let mock = MockTransport::from_responses(vec![
        Ok(HttpResponse::json(
            200,
            r#"{"code":0,"data":{"plan_code":"lite","quota":{"total_credits":500,"used_credits":125}}}"#,
        )),
        Ok(HttpResponse {
            status: 302,
            headers: vec![("Location".into(), "https://evil.invalid/".into())],
            body: Vec::new(),
        }),
    ]);
    let creds = api_key_credentials("tp-demo-synthetic-key")?;
    let client = XiaomiMiMoClient::new("sgp", Some(creds), mock.clone());
    let snap = client.query(fixed_now())?;
    assert_eq!(snap.plan_name.as_deref(), Some("Token Plan Lite"));
    assert_eq!(
        mock.recorded_requests()[0].url,
        "https://token-plan-sgp.xiaomimimo.com/v1/platform/token_plan"
    );

    let err = client.query(fixed_now());
    assert!(matches!(
        err,
        Err(ref e) if e.category == ErrorCategory::Provider
    ));
    Ok(())
}

#[test]
fn antigravity_client_falls_back_through_tiers_and_sets_loopback_flags() -> ProviderResult<()> {
    let ep = LocalServerEndpoint::new(100, "127.0.0.1", 55443, "csrf-demo", "https")?;
    let mock = MockTransport::with_handler(|req| {
        assert!(req.allow_localhost_insecure);
        assert!(req.bypass_proxy);
        if req.url.ends_with(RPC_RETRIEVE_QUOTA_SUMMARY) {
            return Ok(HttpResponse::json(404, "{}"));
        }
        if req.url.ends_with(RPC_GET_USER_STATUS) {
            return Ok(HttpResponse::json(500, "{}"));
        }
        if req.url.ends_with(RPC_GET_MODEL_CONFIGS) {
            return Ok(HttpResponse::json(
                200,
                r#"{"clientModelConfigs":[{"label":"Gemini 2.5 Pro","quotaInfo":{"remainingFraction":0.6,"resetTime":"2026-06-15T16:00:00Z"}}]}"#,
            ));
        }
        Err(HttpError::Transport("unexpected".to_string()))
    });
    let mut client = AntigravityClient::new(
        mock.clone(),
        StaticServerDiscovery {
            endpoints: vec![ep],
        },
    );
    let snap = client.query(fixed_now())?;
    assert_eq!(snap.plan_type, "antigravity_plan");
    assert_eq!(snap.windows.len(), 1);
    assert!((snap.windows[0].used_percent - 40.0).abs() < 1e-9);
    assert_eq!(mock.recorded_requests().len(), 3);
    Ok(())
}

struct StubCodexRpc(Result<Value, ProviderErrorDetail>);

impl CodexRpcSource for StubCodexRpc {
    fn read_rate_limits(&self) -> ProviderResult<Value> {
        self.0.clone()
    }
}

#[test]
fn codex_client_falls_back_to_sessions_jsonl_without_touching_auth_json() -> ProviderResult<()> {
    let tmp = std::env::temp_dir().join(format!(
        "tpm-codex-fallback-{}",
        uuid::Uuid::new_v4().simple()
    ));
    let sessions = tmp.join("sessions").join("2026").join("06").join("15");
    let _ = fs::create_dir_all(&sessions);
    let log_file = sessions.join("rollout-001.jsonl");
    let line = json!({
        "timestamp": "2026-06-15T11:50:00Z",
        "type": "event_msg",
        "payload": {
            "type": "token_count",
            "rate_limits": {
                "limit_id": "codex",
                "plan_type": "plus",
                "primary": { "used_percent": 33.0, "window_minutes": 300, "resets_at": "2026-06-15T15:00:00Z" }
            }
        }
    });
    let _ = fs::write(&log_file, format!("{line}\n"));

    let mut client = CodexClient::new(
        StubCodexRpc(Err(ProviderErrorDetail::network("codex not installed"))),
        Some(PathBuf::from(&tmp).join("sessions")),
    );
    let snap = client.query(fixed_now())?;
    assert_eq!(snap.plan_type, "codex_plan");
    assert_eq!(snap.plan_name.as_deref(), Some("Codex Plus"));
    assert_eq!(snap.windows.len(), 1);
    assert!((snap.windows[0].used_percent - 33.0).abs() < 1e-9);

    // Auth error from Tier 1 must NOT silently fall back to Tier 2.
    let mut auth_client = CodexClient::new(
        StubCodexRpc(Err(ProviderErrorDetail::authentication("not logged in"))),
        Some(PathBuf::from(&tmp).join("sessions")),
    );
    let auth_res = auth_client.query(fixed_now());
    assert!(matches!(
        auth_res,
        Err(ref e) if e.category == ErrorCategory::Authentication
    ));

    let _ = fs::remove_dir_all(&tmp);
    Ok(())
}

#[test]
fn volcengine_and_bailian_preserve_configuration_error_on_invalid_region_or_creds() {
    let valid_creds = Credentials {
        access_key_id: "ak-demo".to_string(),
        secret_access_key: "sk-demo".to_string(),
    };
    let volc = VolcengineClient::new("", valid_creds, MockTransport::new());
    let volc_err = volc.query(fixed_now());
    assert!(matches!(
        volc_err,
        Err(ref e) if e.category == ErrorCategory::Configuration
    ));

    let empty_creds = Credentials {
        access_key_id: "   ".to_string(),
        secret_access_key: "".to_string(),
    };
    let bailian = BailianClient::new("cn-beijing", empty_creds, MockTransport::new());
    let bailian_err = bailian.query(fixed_now());
    assert!(matches!(
        bailian_err,
        Err(ref e) if e.category == ErrorCategory::Configuration
    ));
}

#[test]
fn antigravity_parse_ports_extracts_leading_digits() {
    let (tok, ports) = parse_csrf_and_ports_from_args(
        "language_server.exe --csrf_token=tok123 --https_server_port=8443,extra --http_server_port 9000;tail",
    );
    assert_eq!(tok.as_deref(), Some("tok123"));
    assert_eq!(ports, vec![8443, 9000]);
}

#[test]
fn antigravity_parse_endpoints_preserves_scheme_and_probes_extension_port() {
    let (tok, eps) = crate::providers::antigravity::parse_csrf_and_endpoints_from_args(
        "language_server.exe --csrf_token=t1 --https_server_port=8443 --http_server_port=9000 --extension_server_port=7777",
    );
    assert_eq!(tok.as_deref(), Some("t1"));
    assert_eq!(
        eps,
        vec![
            (8443, "https"),
            (9000, "http"),
            (7777, "https"),
            (7777, "http")
        ]
    );
}

#[test]
fn antigravity_daemon_discovery_matches_live_pid_and_handles_http_only() {
    use crate::providers::antigravity::{discover_daemon_file_servers, is_antigravity_process};

    let dir = std::env::temp_dir().join(format!("tpm-ag-daemon-{}", uuid::Uuid::new_v4().simple()));
    let _ = fs::create_dir_all(&dir);
    // Live hub_*.json with httpsPort=0 and httpPort=63028 (mirrors live Antigravity standalone LS).
    let _ = fs::write(
        dir.join("hub_63028.json"),
        r#"{"pid":32260,"httpsPort":0,"httpPort":63028,"csrfToken":"tok-unit-test"}"#,
    );
    // Stale file for non-running PID must be ignored.
    let _ = fs::write(
        dir.join("hub_54192.json"),
        r#"{"pid":99999,"httpsPort":54192,"httpPort":0,"csrfToken":"tok-stale"}"#,
    );
    // Malformed / bool port must be ignored.
    let _ = fs::write(
        dir.join("hub_bad.json"),
        r#"{"pid":32260,"httpsPort":true,"httpPort":"0","csrfToken":"tok-bad"}"#,
    );

    let live = [(
        32260u32,
        "language_server.exe",
        "language_server.exe --standalone --app_data_dir antigravity --https_server_port 0 --http_server_port 0",
    )];
    let eps = discover_daemon_file_servers(&live, std::slice::from_ref(&dir));
    assert_eq!(eps.len(), 1);
    assert_eq!(eps[0].pid, 32260);
    assert_eq!(eps[0].port, 63028);
    assert_eq!(eps[0].scheme, "http");
    assert_eq!(eps[0].host, "127.0.0.1");

    // Non-Antigravity language server must not be matched.
    assert!(!is_antigravity_process(
        "language_server.exe",
        "language_server.exe --standalone --http_server_port 63028"
    ));
    let _ = fs::remove_dir_all(&dir);
}

#[test]
fn extract_plan_tier_covers_five_providers_and_negative_guards() {
    use crate::providers::agy_cli::parse_agy_usage_json;
    use crate::providers::models::{
        classify_plan_tier_bucket, extract_plan_tier, sanitize_plan_tier_override, PlanTierBucket,
    };
    use crate::providers::volcengine::parse_coding_snapshot;
    use serde_json::json;

    // Auto-parsed tiers across 5 providers.
    for (name, ptype, expected) in [
        (Some("Agent Plan Pro"), "agent_plan", Some("Pro")),
        (Some("Agent Plan Lite"), "agent_plan", Some("Lite")),
        (Some("Agent Plan Max"), "agent_plan", Some("Max")),
        (
            Some("Token Plan \u{4e2a}\u{4eba}\u{7248} Standard"),
            "token_plan",
            Some("Standard"),
        ),
        (Some("Coding Plan Pro"), "coding_plan", Some("Pro")),
        (Some("Coding Plan Lite"), "coding_plan", Some("Lite")),
        (Some("Google AI Ultra"), "antigravity_plan", Some("Ultra")),
        (Some("Google One AI Pro"), "antigravity_plan", Some("Pro")),
        (Some("g1-pro-tier"), "antigravity_plan", Some("Pro")),
        (Some("g1-ultra-tier"), "antigravity_plan", Some("Ultra")),
        (Some("Token Plan Lite"), "token_plan", Some("Lite")),
        (Some("Token Plan Max"), "token_plan", Some("Max")),
        (Some("Codex Plus"), "codex_plan", Some("Plus")),
        (Some("Codex Free"), "codex_plan", Some("Free")),
        (Some("Codex Enterprise"), "codex_plan", Some("Enterprise")),
        (Some("Codex Go"), "codex_plan", Some("Go")),
        (Some("Codex Edu"), "codex_plan", Some("Edu")),
        (Some("Codex Teams"), "codex_plan", Some("Team")),
        (Some("Codex Custom"), "codex_plan", Some("Custom")),
    ] {
        assert_eq!(
            extract_plan_tier(name, ptype).as_deref(),
            expected,
            "name={name:?} ptype={ptype}"
        );
    }

    // Source-absent / bare generic labels return None.
    for (name, ptype) in [
        (None, "coding_plan"),
        (Some(""), "coding_plan"),
        (Some("   "), "agent_plan"),
        (Some("Coding Plan"), "coding_plan"),
        (Some("Agent Plan"), "agent_plan"),
        (Some("Token Plan"), "token_plan"),
        (Some("Token Plan \u{4e2a}\u{4eba}\u{7248}"), "token_plan"),
        (Some("Antigravity"), "antigravity_plan"),
        (Some("Codex"), "codex_plan"),
        (Some("coding_plan"), "coding_plan"),
        (Some("Unknown"), "agent_plan"),
        // Negative guards for stale/cache strings.
        (Some("cached:Google AI Ultra"), "antigravity_plan"),
        (Some("stale Pro"), "agent_plan"),
        (Some("\u{7f13}\u{5b58} \u{00b7} Ultra"), "antigravity_plan"),
    ] {
        assert_eq!(extract_plan_tier(name, ptype), None, "name={name:?}");
    }

    // Real parser outputs for Volcengine Coding Plan and headless agy CLI.
    let volc_body = json!({
        "Result": {
            "QuotaUsage": [
                {
                    "Level": "five_hour",
                    "Percent": 20.0,
                    "ResetTimestamp": 1_800_000_000
                }
            ]
        }
    });
    let volc_snap = parse_coding_snapshot(&volc_body, fixed_now());
    assert!(matches!(volc_snap, Ok(Some(_))));
    if let Ok(Some(snap)) = volc_snap {
        assert_eq!(
            extract_plan_tier(snap.plan_name.as_deref(), &snap.plan_type),
            None
        );
        let j = snap.to_json_value();
        assert_eq!(j["plan_name"], "Coding Plan");
        assert_eq!(j["plan_type"], "coding_plan");
        assert!(j.get("plan_tier").is_none());
    }

    let agy_raw = r#"{
        "status": "SUCCESS",
        "command": {
            "name": "usage",
            "data": {
                "groups": [
                    {
                        "name": "Gemini Models",
                        "buckets": [
                            { "id": "gemini-5h", "window": "5h", "remaining_fraction": 0.75, "reset_time": "2026-12-30T12:00:00Z" }
                        ]
                    }
                ]
            }
        }
    }"#;
    let agy_snap = parse_agy_usage_json(agy_raw, fixed_now());
    assert!(agy_snap.is_ok());
    if let Ok(snap) = agy_snap {
        assert_eq!(
            extract_plan_tier(snap.plan_name.as_deref(), &snap.plan_type),
            None
        );
        let j = snap.to_json_value();
        assert_eq!(j["plan_name"], "Antigravity");
        assert!(j.get("plan_tier").is_none());
    }

    // Tier buckets & user override sanitization.
    for t in ["Free", "Lite", "Small", "Go", "Basic"] {
        assert_eq!(classify_plan_tier_bucket(t), PlanTierBucket::Entry);
    }
    for t in ["Plus", "Essential", "Standard", "Medium", "Pro", "Edu"] {
        assert_eq!(classify_plan_tier_bucket(t), PlanTierBucket::Standard);
    }
    for t in ["Ultra", "Max", "Large", "Team", "Business", "Enterprise"] {
        assert_eq!(classify_plan_tier_bucket(t), PlanTierBucket::Top);
    }
    assert_eq!(sanitize_plan_tier_override("  pro "), Some("Pro".into()));
    assert_eq!(sanitize_plan_tier_override("   "), None);
    assert_eq!(sanitize_plan_tier_override("_"), None);
    assert_eq!(sanitize_plan_tier_override("A\u{2192}B"), None);
    assert_eq!(
        sanitize_plan_tier_override("CustomX"),
        Some("CustomX".into())
    );
}
