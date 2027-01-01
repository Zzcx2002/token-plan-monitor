#![forbid(unsafe_code)]

//! Wave R10C (`D-52`) unit & gate tests covering the 12-row truth table (`AC-R10C-01..08`):
//! - Codex Tier 1/2 RPC auth/no-plan pass-through, Orca multi-root fallback, partial window expiry
//! - Antigravity Tier 1 extensionless stem + `GetExtendedTcpTable` fallback -> Tier 2 CLI -> Tier 3 cache
//! - `format_reset_after`, `compact_updated_hint_from_plan`, `alerts.rs` suppression without pollution
//! - `FR-R10C-05` `0 -> >0` early refresh + 60s cooldown + `stop_flag` cooperative cancellation
//! - UI §5.4 Overview/DesktopCard stale pills, Pass 2 `stale_hint` tooltip, `page_account.rs` copy, WCAG >= 4.5:1.

use std::fs;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

use chrono::{TimeZone, Utc};
use serde_json::{json, Value};
use tpm_core::http::{HttpError, HttpRequest, HttpResponse, HttpTransport};
use tpm_core::presentation::{parse_hex_rgb, resolve_palette};
use tpm_core::providers::codex::CodexRpcSource;
use tpm_core::providers::models::{ErrorCategory, ProviderErrorDetail, QuotaWindow, UsageSnapshot};
use tpm_core::sys_win::process_spi::SpiProcessRow;

use crate::alerts::{AlertEvaluator, AlertPolicy};
use crate::collector::{
    run_one_cycle, should_trigger_agy_early_refresh, AlertMailbox, CycleState,
    AGY_EARLY_REFRESH_COOLDOWN,
};
use crate::collector_live::{
    has_live_antigravity_process, normalize_exe_stem, query_antigravity_with_cli,
    query_codex_with_rpc, SliceAntigravityDiscovery, ANTIGRAVITY_EXES,
};
use crate::collector_local_providers::LocalProviderAccountCache;
use crate::collector_plan_view::{
    compact_updated_hint_from_plan, format_reset_after, snapshot_to_plan_view,
};
use crate::main_window::controls::HitAction;
use crate::main_window::settings::connectivity::{probe_antigravity_with, probe_codex_with};
use crate::main_window::settings::page_account::render_account_page;
use crate::main_window::settings::{SettingsState, EDIT_ACC_KEY, EDIT_ACC_SK};
use crate::main_window::tab_overview::{render_overview_tab_with_pulse, OverviewTabState};
use crate::render::surface_tokens::{
    AMBER_PILL_BG_DARK, AMBER_PILL_BG_LIGHT, AMBER_PILL_FG_DARK, AMBER_PILL_FG_LIGHT,
};
use crate::state::{
    fixture_view_state, CardPlanMode, CardStyle, CardTabMode, PlanAccountView, SharedStateHandle,
    WindowQuotaView,
};
use crate::surfaces::card_render::format_plan_summary;
use crate::surfaces::SharedRenderer;

type TestRes = Result<(), Box<dyn std::error::Error>>;

struct TempDir(PathBuf);
impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn temp_dir(tag: &str) -> TempDir {
    let d = std::env::temp_dir().join(format!("tpm-r10c-{tag}-{}", uuid::Uuid::new_v4().simple()));
    let _ = fs::create_dir_all(&d);
    TempDir(d)
}

struct StubRpc(Result<Value, ProviderErrorDetail>);
impl CodexRpcSource for StubRpc {
    fn read_rate_limits(&self) -> Result<Value, ProviderErrorDetail> {
        self.0.clone()
    }
}

struct MockAgyHttp;
impl HttpTransport for MockAgyHttp {
    fn send(&self, req: &HttpRequest) -> Result<HttpResponse, HttpError> {
        let body = if req.url.contains("GetQuotaSummary") {
            r#"{"response":{"groups":[{"name":"Gemini Models","buckets":[{"id":"gemini-5h","window":"5h","remainingFraction":0.6,"resetTime":"2026-12-28T12:00:00Z"}]}]}}"#
        } else {
            r#"{"userStatus":{"planStatus":{"planInfo":{"planName":"Pro"}}}}"#
        };
        Ok(HttpResponse::json(200, body))
    }
}

fn spi_row(pid: u32, image_name: &str, args: &str) -> SpiProcessRow {
    SpiProcessRow {
        pid,
        ppid: 0,
        image_name: image_name.to_string(),
        args: args.to_string(),
        create_time: 0,
        kernel_time: 0,
        user_time: 0,
        threads: 0,
        session_id: 0,
        handles: 0,
        cpu_percent: 0.0,
    }
}

fn srgb_to_lin(c: u8) -> f64 {
    let v = f64::from(c) / 255.0;
    if v <= 0.03928 {
        v / 12.92
    } else {
        ((v + 0.055) / 1.055).powf(2.4)
    }
}

fn contrast(a: (u8, u8, u8), b: (u8, u8, u8)) -> f64 {
    let lum = |rgb: (u8, u8, u8)| {
        0.2126 * srgb_to_lin(rgb.0) + 0.7152 * srgb_to_lin(rgb.1) + 0.0722 * srgb_to_lin(rgb.2)
    };
    let (hi, lo) = (lum(a).max(lum(b)), lum(a).min(lum(b)));
    (hi + 0.05) / (lo + 0.05)
}

fn blend_rgba(fg: [u8; 4], bg: (u8, u8, u8)) -> (u8, u8, u8) {
    let a = f64::from(fg[3]) / 255.0;
    let ch = |f: u8, b: u8| (f64::from(f) * a + f64::from(b) * (1.0 - a)).round() as u8;
    (ch(fg[0], bg.0), ch(fg[1], bg.1), ch(fg[2], bg.2))
}

#[test]
fn truth_table_rows_1_to_4_codex_rpc_auth_multiroot_and_partial_expiry() -> TestRes {
    let now = Utc
        .with_ymd_and_hms(2026, 12, 28, 8, 0, 0)
        .single()
        .ok_or("date")?;
    let td = temp_dir("codex");
    let orca_sess = td.0.join("orca").join("sessions");
    fs::create_dir_all(&orca_sess)?;
    let stale_5h = "2026-12-28T07:50:00Z";
    let live_7d = "2026-12-30T08:00:00Z";
    let rl_line = format!(
        "{{\"type\":\"event_msg\",\"timestamp\":\"2026-12-28T07:55:00Z\",\"payload\":{{\"type\":\"token_count\",\"rate_limits\":{{\"primary\":{{\"used_percent\":40,\"window_minutes\":300,\"resets_at\":\"{stale_5h}\"}},\"secondary\":{{\"used_percent\":20,\"window_minutes\":10080,\"resets_at\":\"{live_7d}\"}}}}}}}}\n"
    );
    fs::write(orca_sess.join("rollout.jsonl"), rl_line)?;

    // Row 1: live Tier 1 RPC updates quota and remembers timestamp.
    let mut cache = LocalProviderAccountCache::default();
    let live_val = json!({"result":{"rateLimits":{"primary":{"usedPercent":15,"windowDurationMins":300,"resetsAt":"2026-12-28T11:00:00Z"}}}});
    let snap = query_codex_with_rpc(
        StubRpc(Ok(live_val)),
        vec![orca_sess.clone()],
        "all",
        Some(&mut cache),
        now,
    )?;
    assert_eq!(snap.windows[0].used_percent, 15.0);
    assert!(cache.last_live_queried_at.is_some());

    // Row 2: Auth & NoActivePlan surface directly without falling back to Orca logs.
    for cat in [
        ProviderErrorDetail::authentication("not logged in"),
        ProviderErrorDetail::no_active_plan("no plan"),
    ] {
        let want = cat.category;
        let err =
            query_codex_with_rpc(StubRpc(Err(cat)), vec![orca_sess.clone()], "all", None, now)
                .err()
                .ok_or("expected error")?;
        assert_eq!(err.category, want);
        assert!(probe_codex_with(StubRpc(Err(err)), vec![orca_sess.clone()], now).is_err());
    }

    // Row 3 & 4: transient RPC falls back to Orca root; partial expiry -> 5h "重置待确认", 7d live.
    let fb_snap = query_codex_with_rpc(
        StubRpc(Err(ProviderErrorDetail::configuration("missing codex"))),
        vec![orca_sess],
        "all",
        None,
        now,
    )?;
    let view = snapshot_to_plan_view("c1", "Codex", "codex", &fb_snap, 10.0, now);
    assert_eq!(view.windows[0].risk, "重置待确认");
    assert_eq!(view.windows[0].reset_label, "重置待确认");
    assert_eq!(view.windows[1].risk, "");
    assert_eq!(view.windows[1].reset_label, "2d0h");
    Ok(())
}

#[test]
fn truth_table_rows_5_to_8_antigravity_discovery_cli_fallback_and_cancel() -> TestRes {
    let now = Utc
        .with_ymd_and_hms(2026, 12, 28, 8, 0, 0)
        .single()
        .ok_or("date")?;
    assert_eq!(
        normalize_exe_stem("C:\\bin\\Language_Server_Windows_ARM64.EXE"),
        "language_server_windows_arm64"
    );
    assert_eq!(normalize_exe_stem("agy.exe"), "agy");
    assert!(ANTIGRAVITY_EXES.contains(&"language_server_windows_arm64"));
    assert!(ANTIGRAVITY_EXES.contains(&"agy"));

    // Row 5 & 6: daemon JSON missing ports -> port_lookup fills loopback; arm64/agy stem matches.
    let td = temp_dir("agy-disc");
    fs::write(
        td.0.join("ls.json"),
        r#"{"pid":4242,"httpsPort":0,"httpPort":0,"csrfToken":"tok-mock"}"#,
    )?;
    let rows = vec![spi_row(
        4242,
        "language_server_windows_arm64.exe",
        "--csrf_token tok-mock",
    )];
    assert!(has_live_antigravity_process(&rows));
    let eps = SliceAntigravityDiscovery::new(&rows).discover_with_ports(
        std::slice::from_ref(&td.0),
        |pid| {
            assert_eq!(pid, 4242);
            vec![44555]
        },
    );
    assert!(eps.iter().any(|e| e.pid == 4242 && e.port == 44555));

    // Row 7: no live process -> Tier 2 headless CLI callback runs and caches timestamp.
    let stop_off = AtomicBool::new(false);
    let mut cache = LocalProviderAccountCache::default();
    let cli_snap = UsageSnapshot::new(
        "antigravity_plan",
        Some("Pro".to_string()),
        now,
        vec![QuotaWindow {
            kind: "five_hour".to_string(),
            used_percent: 25.0,
            reset_at: Some(now + chrono::Duration::hours(2)),
            quota: None,
            used: None,
            label: Some("Gemini 5h".to_string()),
        }],
    )?;
    let got = query_antigravity_with_cli(
        MockAgyHttp,
        &[],
        "all",
        Some(&mut cache),
        &stop_off,
        now,
        |_| Ok(cli_snap.clone()),
    )?;
    assert_eq!(got.windows[0].used_percent, 25.0);
    assert_eq!(cache.last_live_queried_at, Some(now));
    assert!(probe_antigravity_with(MockAgyHttp, &[], now, |_| Ok(cli_snap)).is_ok());

    // Row 8: stop_flag cancels before spawning Tier 2 CLI.
    let stop_on = AtomicBool::new(true);
    let cli_called = AtomicBool::new(false);
    let err = query_antigravity_with_cli(MockAgyHttp, &[], "all", None, &stop_on, now, |_| {
        cli_called.store(true, Ordering::Release);
        Err(ProviderErrorDetail::configuration("must not run"))
    })
    .err()
    .ok_or("expected cancelled error")?;
    assert!(!cli_called.load(Ordering::Acquire));
    assert_eq!(err.category, ErrorCategory::Network);

    // Row 8 error preservation in connectivity probe.
    let probe_err = probe_antigravity_with(MockAgyHttp, &[], now, |_| {
        Err(ProviderErrorDetail::authentication(
            "alice@example.invalid secret",
        ))
    })
    .err()
    .ok_or("expected auth err")?;
    assert!(probe_err.contains("未登录") && !probe_err.contains("alice@example.invalid"));
    Ok(())
}

#[test]
fn truth_table_rows_9_to_12_alerts_suppression_early_refresh_and_schedule_gate() -> TestRes {
    let now_utc = Utc
        .with_ymd_and_hms(2026, 12, 28, 8, 0, 0)
        .single()
        .ok_or("date")?;
    let mut ev = AlertEvaluator::new();
    let policy = AlertPolicy::all_enabled(30);

    // Seed live baseline at 92% used -> fires low_quota once and records prev_window_used = 92%.
    let mut st = (*fixture_view_state(true, true)).clone();
    st.accounts = vec![PlanAccountView {
        id: "agy-1".to_string(),
        name: "Antigravity".to_string(),
        brand_id: "antigravity".to_string(),
        tone: "warning".to_string(),
        windows: vec![WindowQuotaView {
            label: "5h".to_string(),
            used_percent: 92.0,
            tone: "warning".to_string(),
            risk: String::new(),
            threshold_percent: 10.0,
            reset_label: "2h".to_string(),
            ..Default::default()
        }],
        ..Default::default()
    }];
    assert_eq!(ev.evaluate_view_state(&st, policy, now_utc).len(), 1);

    // Row 9 & 10: stale account & "重置待确认" window emit 0 alerts and do NOT pollute prev_window_used.
    st.accounts[0].is_stale = true;
    st.accounts[0].windows[0].used_percent = 5.0;
    st.accounts[0].windows[0].reset_label = "10m".to_string();
    assert!(ev.evaluate_view_state(&st, policy, now_utc).is_empty());

    st.accounts[0].is_stale = false;
    st.accounts[0].windows[0].risk = "重置待确认".to_string();
    assert!(ev.evaluate_view_state(&st, policy, now_utc).is_empty());

    // Restoring live fresh reset reading still sees prior 92% baseline -> fires reset alert!
    st.accounts[0].windows[0].risk = String::new();
    let fired = ev.evaluate_view_state(&st, policy, now_utc);
    assert!(fired.iter().any(|a| a.dedup_key.starts_with("reset:agy-1")));

    // Row 11: FR-R10C-05 `0 -> >0` launch early refresh + 60s cooldown.
    let t0 = Instant::now();
    assert!(!should_trigger_agy_early_refresh(
        false, false, true, t0, None
    ));
    assert!(!should_trigger_agy_early_refresh(
        true, true, true, t0, None
    ));
    assert!(!should_trigger_agy_early_refresh(
        true, false, false, t0, None
    ));
    assert!(should_trigger_agy_early_refresh(
        true, false, true, t0, None
    ));
    assert!(!should_trigger_agy_early_refresh(
        true,
        false,
        true,
        t0 + Duration::from_secs(59),
        Some(t0),
    ));
    assert!(should_trigger_agy_early_refresh(
        true,
        false,
        true,
        t0 + AGY_EARLY_REFRESH_COOLDOWN,
        Some(t0),
    ));

    // Row 12: 30s local cycle with !do_plan_poll never overwrites global updated_label.
    let td = temp_dir("cycle-gate");
    fs::write(
        td.0.join("config.json"),
        json!({"schema_version":1,"settings":{"refresh_minutes":15,"accounts":[{"account_id":"c1","provider":"codex","region":"local","label":"Codex","enabled":true,"plan_scope":"all"}]}}).to_string(),
    )?;
    let mailbox = Arc::new(SharedStateHandle::new());
    let alerts = AlertMailbox::default();
    let mut spi = tpm_core::sys_win::process_spi::SpiProcessSampler::new();
    let mut watcher = None;
    let mut ph = None;
    let mut perr = None;
    let mut cs = CycleState::new(&td.0);
    cs.next_plan_poll_at = Some(Instant::now() + Duration::from_secs(900));
    cs.cached_plan_sig = vec![(
        "c1".into(),
        "codex".into(),
        "local".into(),
        "all".into(),
        "".into(),
    )];
    cs.cached_plan_updated_label = Some("14:30".to_string());
    cs.cached_plan_accounts = Some(vec![PlanAccountView {
        id: "c1".into(),
        name: "Codex".into(),
        brand_id: "codex".into(),
        tone: "ok".into(),
        is_stale: true,
        stale_hint: Some("未安装命令行工具，展示最近缓存".into()),
        updated_hint: Some("上次更新 12-28 14:30".into()),
        ..Default::default()
    }]);
    let stop = AtomicBool::new(false);
    run_one_cycle(
        &td.0,
        0,
        &mailbox,
        &alerts,
        &mut ev,
        &mut spi,
        &mut watcher,
        &mut ph,
        &mut perr,
        &mut cs,
        true,
        false,
        false,
        &stop,
    );
    let vs = mailbox.take_latest().ok_or("missing snapshot")?;
    assert_eq!(vs.updated_label, "14:30");
    assert!(vs.accounts[0].is_stale && vs.accounts[0].last_error.is_none());
    Ok(())
}

#[test]
fn ui_s54_reset_format_tooltip_page_account_copy_and_contrast() -> TestRes {
    for (raw, bad_sub) in [("即将重置", "即将重置 后重置"), ("2026-12-28", "后重置")]
    {
        let got = format_reset_after(raw);
        assert!(!got.contains(bad_sub), "{raw} -> {got}");
    }
    let stale_acc = PlanAccountView {
        id: "a1".into(),
        name: "Antigravity".into(),
        brand_id: "antigravity".into(),
        tone: "ok".into(),
        windows: vec![WindowQuotaView {
            label: "5h 窗口".into(),
            used_percent: 38.0,
            tone: "ok".into(),
            risk: "重置待确认".into(),
            threshold_percent: 10.0,
            reset_label: "重置待确认".into(),
            ..Default::default()
        }],
        last_error: None,
        is_stale: true,
        stale_hint: Some("客户端未运行或刷新超时，展示最近缓存".into()),
        updated_hint: Some("上次更新 12-28 14:30".into()),
        ..Default::default()
    };
    assert_eq!(
        compact_updated_hint_from_plan(&stale_acc).as_deref(),
        Some("缓存 · 14:30")
    );
    assert!(!format_plan_summary(&stale_acc, true).contains("(旧)"));
    assert!(!format_plan_summary(&stale_acc, false).contains("· 旧"));

    // Overview Pass 2 tooltip carries stale_hint; zero red dot / zero "数据可能已过期" body banner.
    let _guard = crate::win32_sys::metrics::lock_gui_metrics_test();
    let renderer = SharedRenderer::new();
    let mut pm = tiny_skia::Pixmap::new(920, 640).ok_or("pixmap")?;
    let mut st = (*fixture_view_state(true, false)).clone();
    st.accounts = vec![stale_acc];
    st.card_style = CardStyle::Bar;
    st.card_plan_mode = CardPlanMode::Single;
    st.card_tab_mode = CardTabMode::Plans;
    let ov = OverviewTabState {
        overview_mode: 1,
        ..OverviewTabState::default()
    };
    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    render_overview_tab_with_pulse(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &st,
        &ov,
        renderer.icons,
        16.0,
        32.0,
        704.0,
        620.0,
        0.0,
        1.0,
        resolve_palette(true),
        0.0,
    );
    assert!(texts.iter().any(|t| t.text == "缓存"));
    assert!(texts.iter().any(|t| t.text == "上次更新 12-28 14:30"));
    assert!(texts.iter().any(|t| t.text == "重置待确认"));
    assert!(!texts
        .iter()
        .any(|t| t.text.contains("客户端未运行或刷新超时")));
    assert!(!texts.iter().any(|t| t.text.contains("数据可能已过期")));
    assert!(hits.iter().any(|h| {
        matches!(h.action, HitAction::None)
            && h.tooltip
                .as_ref()
                .is_some_and(|v| v.iter().any(|l| l.contains("客户端未运行或刷新超时")))
    }));

    // page_account.rs keyless copy & hidden EDIT_ACC_KEY / EDIT_ACC_SK.
    for (prov, must_title, must_body_tok) in [
        ("antigravity", "免填密钥 · 自动监控 Antigravity 配额", "agy"),
        (
            "codex",
            "免填密钥 · 自动监控 Codex 配额",
            "codex app-server",
        ),
    ] {
        let cfg = SettingsState {
            acc_provider: prov.into(),
            ..SettingsState::default()
        };
        let (mut t, mut h, mut e) = (Vec::new(), Vec::new(), Vec::new());
        render_account_page(
            &mut pm.as_mut(),
            &mut t,
            &mut h,
            &mut e,
            &cfg,
            Some(renderer.icons),
            false,
            16.0,
            32.0,
            680.0,
            0.0,
            640.0,
            1.0,
            resolve_palette(false),
        );
        assert!(t.iter().any(|x| x.text == must_title));
        assert!(t.iter().any(|x| x.text.contains(must_body_tok)));
        assert!(!e
            .iter()
            .any(|f| f.id == EDIT_ACC_KEY || f.id == EDIT_ACC_SK));
        let btn = h
            .iter()
            .find(|r| matches!(r.action, HitAction::SettingsTestAccountConnectivity))
            .ok_or("missing test button")?;
        let last_body_bot = t
            .iter()
            .filter(|x| x.y + x.max_h < btn.y)
            .map(|x| x.y + x.max_h)
            .fold(0.0_f32, f32::max);
        assert!(
            btn.y - last_body_bot >= 8.0,
            "well clearance < 8dp for {prov}"
        );
    }

    // Soft amber pill WCAG >= 4.5:1 contrast on Light (#FFFFFF) and Dark (#25262B).
    let light_fg = parse_hex_rgb(AMBER_PILL_FG_LIGHT).ok_or("bad light fg")?;
    let dark_fg = parse_hex_rgb(AMBER_PILL_FG_DARK).ok_or("bad dark fg")?;
    let light_bg = blend_rgba(AMBER_PILL_BG_LIGHT, (255, 255, 255));
    let dark_bg = blend_rgba(AMBER_PILL_BG_DARK, (0x25, 0x26, 0x2B));
    assert!(contrast(light_fg, light_bg) >= 4.5);
    assert!(contrast(dark_fg, dark_bg) >= 4.5);
    Ok(())
}
