#![forbid(unsafe_code)]

//! Unit tests for `collector_local_providers` (kept separate so the main file stays <= 600 LOC).

use std::fs;
#[cfg(windows)]
use std::path::Path;
use std::path::PathBuf;
#[cfg(windows)]
use std::time::{Duration, Instant};

use chrono::Utc;

use super::*;

struct Tmp(PathBuf);
impl Drop for Tmp {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[cfg(windows)]
fn cr(b: &Path, ms: u64) -> ProviderResult<Value> {
    let (timeout, max_bytes) = (Duration::from_millis(ms), 65_536);
    CodexAppServerRpc {
        explicit_bin: Some(b.into()),
        timeout,
        max_bytes,
    }
    .read_rate_limits()
}

#[cfg(windows)]
fn ar(b: &Path, ms: u64, max_bytes: u64) -> ProviderResult<UsageSnapshot> {
    let timeout = Duration::from_millis(ms);
    AgyCliQuotaSource {
        explicit_bin: Some(b.into()),
        timeout,
        max_bytes,
    }
    .query(Utc::now())
}

#[cfg(windows)]
fn ec<T>(r: ProviderResult<T>) -> Option<ErrorCategory> {
    r.err().map(|e| e.category)
}

#[test]
fn cache_bounds_and_codex_roots_respect_home() {
    assert!(size_of::<LocalProviderAccountCache>() < 200);
    let mut c = LocalProviderAccountCache::default();
    for i in 1..=6u32 {
        c.remember_plan_name(i, 8000, format!("P{i}"));
    }
    assert_eq!(c.cached_plan_names.len(), MAX_PLANS);
    c.remember_plan_name(6, 8000, "Up".into());
    assert!(c
        .cached_plan_names
        .iter()
        .any(|(k, v)| *k == (6, 8000) && v == "Up"));
    assert_eq!(CODEX_PRIMARY_ARGS.len(), 3);
    assert_eq!(CODEX_FALLBACK_ARGS, &["app-server"]);
    assert_eq!(AGY_USAGE_ARGS.len(), 3);
    let _ = Utc::now();
}

#[cfg(windows)]
#[test]
fn resolver_args_cache_and_mocks() {
    let d = std::env::temp_dir().join(format!("tpm-lp-{}", uuid::Uuid::new_v4().simple()));
    let tmp = Tmp(d);
    let (dc, de, dw) = (tmp.0.join("c"), tmp.0.join("e"), tmp.0.join("w"));
    for p in [&dc, &de, &dw] {
        let _ = fs::create_dir_all(p);
    }
    let (pe, pw) = (de.join("codex.exe"), dw.join("codex.exe"));
    let _ = fs::write(dc.join("codex.cmd"), "@echo off\r\n");
    let _ = fs::write(&pe, "MZ");
    let _ = fs::write(&pw, "MZ");
    let r1 = resolve_windows_cli_in("codex", &[dc.clone(), de], &[]);
    assert_eq!(r1, Some(pe));
    let r2 = resolve_windows_cli_in("codex", &[".".into()], std::slice::from_ref(&pw));
    assert_eq!(r2, Some(pw));
    let r3 = resolve_windows_cli_in("../codex", std::slice::from_ref(&dc), &[]);
    assert_eq!(r3, None);
    let (fb, au, sl, ag) = (
        dc.join("fb.cmd"),
        dc.join("au.cmd"),
        dc.join("sl.cmd"),
        dc.join("ag.cmd"),
    );
    let _ = fs::write(&fb, "@echo off\r\nif \"%1\"==\"-c\" (echo {\"id\":1,\"result\":{}}&echo {\"id\":2,\"error\":{\"code\":-32000,\"message\":\"tmp\"}}) else (echo {\"id\":1,\"result\":{}}&echo {\"id\":2,\"result\":{\"rateLimits\":{\"primary\":{\"used_percent\":25}}}})\r\n");
    let _ = fs::write(&au, "@echo off\r\necho {\"id\":1,\"result\":{}}\r\necho {\"id\":2,\"error\":{\"code\":401,\"message\":\"unauthorized\"}}\r\n");
    let _ = fs::write(&sl, "@echo off\r\nping -n 10 127.0.0.1 >nul\r\n");
    let _ = fs::write(&ag, "@echo off\r\necho {\"status\":\"SUCCESS\",\"command\":{\"data\":{\"groups\":[{\"name\":\"Gemini Models\",\"buckets\":[{\"id\":\"gemini-5h\",\"window\":\"5h\",\"remaining_fraction\":0.75,\"reset_time\":\"2026-12-28T10:00:00Z\"}]}]}}}\r\n");
    assert_eq!(
        cr(&fb, 3000)
            .ok()
            .and_then(|v| v["result"]["rateLimits"]["primary"]["used_percent"].as_u64()),
        Some(25)
    );
    assert_eq!(ec(cr(&au, 3000)), Some(ErrorCategory::Authentication));
    assert_eq!(ec(cr(&sl, 350)), Some(ErrorCategory::Network));
    assert_eq!(
        ar(&ag, 3000, 4096).ok().map(|s| s.windows[0].used_percent),
        Some(25.0)
    );
    assert_eq!(ec(ar(&ag, 3000, 32)), Some(ErrorCategory::Parse));
    assert_eq!(ec(ar(&sl, 350, 4096)), Some(ErrorCategory::Network));
}

#[cfg(windows)]
#[test]
fn burst_stdout_slash_norm_and_empty_codex_home() {
    let d = std::env::temp_dir().join(format!("tpm-lpr2-{}", uuid::Uuid::new_v4().simple()));
    let tmp = Tmp(d);
    let _ = fs::create_dir_all(&tmp.0);
    let (b_ok, b_err) = (tmp.0.join("burst_ok.cmd"), tmp.0.join("burst_err.cmd"));
    let _ = fs::write(tmp.0.join("codex.cmd"), "@echo off\r\n");
    let _ = fs::write(&b_ok, "@echo off\r\necho {\"id\":1,\"result\":{}}\r\necho {\"id\":2,\"result\":{\"rateLimits\":{\"primary\":{\"used_percent\":25}}}}\r\nfor /L %%i in (1,1,100) do echo {\"noise\":%%i}\r\n");
    let _ = fs::write(&b_err, "@echo off\r\nfor /L %%i in (1,1,100) do echo {\"noise\":%%i}\r\nping -n 10 127.0.0.1 >nul\r\n");
    let t0 = Instant::now();
    let ok_v = cr(&b_ok, 3000).ok();
    assert_eq!(
        ok_v.and_then(|v| v["result"]["rateLimits"]["primary"]["used_percent"].as_u64()),
        Some(25)
    );
    assert!(t0.elapsed() < Duration::from_secs(3));
    let t1 = Instant::now();
    assert_eq!(ec(cr(&b_err, 400)), Some(ErrorCategory::Network));
    assert!(t1.elapsed() < Duration::from_secs(3));
    let fwd_dir = PathBuf::from(tmp.0.to_string_lossy().replace('\\', "/"));
    let resolved = resolve_windows_cli_in("codex", &[fwd_dir], &[]);
    let r_str = resolved
        .as_ref()
        .map(|p| p.to_string_lossy().into_owned())
        .unwrap_or_default();
    assert!(!r_str.contains('/') && r_str.ends_with(r"\codex.cmd"));
    let fwd_ok = PathBuf::from(b_ok.to_string_lossy().replace('\\', "/"));
    assert_eq!(
        cr(&fwd_ok, 3000)
            .ok()
            .and_then(|v| v["result"]["rateLimits"]["primary"]["used_percent"].as_u64()),
        Some(25)
    );
    let exp = vec![PathBuf::from(r"C:\Users\demo\.codex\sessions")];
    let up = Some(std::ffi::OsStr::new(r"C:\Users\demo"));
    assert_eq!(
        codex_session_roots_from(Some(std::ffi::OsStr::new("")), up, None),
        exp
    );
    assert_eq!(
        codex_session_roots_from(Some(std::ffi::OsStr::new("  ")), up, None),
        exp
    );
}

#[cfg(unix)]
#[test]
fn unix_resolver_follows_homebrew_style_symlinks_and_codex_home() {
    use std::os::unix::fs::{symlink, PermissionsExt};

    let d = std::env::temp_dir().join(format!("tpm-lp-unix-{}", uuid::Uuid::new_v4().simple()));
    let tmp = Tmp(d);
    let real_dir = tmp.0.join("real");
    let bin_dir = tmp.0.join("opt/homebrew/bin");
    let _ = fs::create_dir_all(&real_dir);
    let _ = fs::create_dir_all(&bin_dir);
    let real_bin = real_dir.join("codex-real");
    let _ = fs::write(&real_bin, "#!/bin/sh\nexit 0\n");
    if let Ok(meta) = fs::metadata(&real_bin) {
        let mut perms = meta.permissions();
        perms.set_mode(0o755);
        let _ = fs::set_permissions(&real_bin, perms);
    }
    let link_bin = bin_dir.join("codex");
    let _ = symlink(&real_bin, &link_bin);
    let resolved = resolve_unix_cli_in("codex", &[bin_dir], &[]);
    assert!(resolved.is_some());
    assert_eq!(resolve_unix_cli_in("../codex", &[], &[]), None);
    let roots = codex_session_roots_from(
        Some(std::ffi::OsStr::new("")),
        Some(std::ffi::OsStr::new("/Users/demo")),
        None,
    );
    assert_eq!(roots, vec![PathBuf::from("/Users/demo/.codex/sessions")]);
}
