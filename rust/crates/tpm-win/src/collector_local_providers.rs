//! Headless local CLI runners (`codex app-server`, `agy --no-server usage --json`).
//! Isolates safe path resolution, Win32 `JobGuard` cleanup, bounded readers, and deadlines.
use chrono::{DateTime, Utc};
use serde_json::{json, Value};
use std::ffi::c_void;
use std::io::{BufRead, BufReader, Read, Write};
use std::os::windows::{io::AsRawHandle, process::CommandExt};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdout, Command, Stdio};
use std::sync::mpsc;
use std::time::{Duration, Instant};
use tpm_core::atomic_io::is_unsafe_path;
use tpm_core::providers::agy_cli::parse_agy_usage_json;
use tpm_core::providers::antigravity::LocalServerEndpoint;
use tpm_core::providers::codex::{classify_codex_rpc_error, CodexRpcSource};
use tpm_core::providers::models::{
    ErrorCategory, ProviderErrorDetail as ErrD, ProviderResult, UsageSnapshot,
};
use windows_sys::Win32::Foundation::{CloseHandle, GetLastError, ERROR_ACCESS_DENIED, HANDLE};

pub(crate) const CODEX_PRIMARY_ARGS: &[&str] = &["-c", "model_provider=openai", "app-server"];
pub(crate) const CODEX_FALLBACK_ARGS: &[&str] = &["app-server"];
pub(crate) const AGY_USAGE_ARGS: &[&str] = &["--no-server", "usage", "--json"];
const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const JOB_KILL_CLOSE: u32 = 0x0000_2000;
const MAX_PLANS: usize = 4;

#[repr(C)]
#[derive(Clone, Copy, Default)]
struct JobExtLimits {
    _t: [i64; 2],
    flags: u32,
    _ws: [usize; 2],
    _a: u32,
    _af: usize,
    _ps: [u32; 2],
    _io: [u64; 6],
    _m: [usize; 4],
}
#[cfg(target_pointer_width = "64")]
const _: () = assert!(size_of::<JobExtLimits>() == 144);

#[link(name = "kernel32")]
extern "system" {
    fn CreateJobObjectW(attr: *const c_void, name: *const u16) -> HANDLE;
    fn SetInformationJobObject(job: HANDLE, cls: i32, info: *const c_void, len: u32) -> i32;
    fn AssignProcessToJobObject(job: HANDLE, proc_h: HANDLE) -> i32;
}

/// RAII Win32 Job Object guard ensuring zero orphan process trees and zero handle leaks.
struct JobGuard {
    job: HANDLE,
    child: Child,
    denied: bool,
    fallback: bool,
}
impl JobGuard {
    fn attach(child: Child) -> Self {
        // SAFETY: Null attributes/name creates a fresh anonymous job object.
        let mut job = unsafe { CreateJobObjectW(std::ptr::null(), std::ptr::null()) };
        let mut denied = false;
        if !job.is_null() {
            let info = JobExtLimits {
                flags: JOB_KILL_CLOSE,
                ..Default::default()
            };
            let p = (&info as *const JobExtLimits).cast::<c_void>();
            // SAFETY: `job` is live and `info` matches Win32 class 9 layout.
            let ok =
                unsafe { SetInformationJobObject(job, 9, p, size_of::<JobExtLimits>() as u32) };
            let h = child.as_raw_handle() as HANDLE;
            // SAFETY: `job` and `h` are valid live handles.
            if ok == 0 || unsafe { AssignProcessToJobObject(job, h) } == 0 {
                // SAFETY: Reads thread-local error code of the failed job call.
                denied = unsafe { GetLastError() } == ERROR_ACCESS_DENIED;
                // SAFETY: `job` is valid and closed on failure.
                unsafe { CloseHandle(job) };
                job = std::ptr::null_mut();
            }
        }
        Self {
            job,
            child,
            denied,
            fallback: false,
        }
    }
    fn mark_err(&mut self) {
        self.fallback = self.job.is_null();
    }
}
impl Drop for JobGuard {
    fn drop(&mut self) {
        if !self.job.is_null() {
            // SAFETY: `self.job` is uniquely owned and closed once.
            unsafe { CloseHandle(self.job) };
            self.job = std::ptr::null_mut();
        } else if self.fallback && matches!(self.child.try_wait(), Ok(None)) {
            if self.denied {
                let tk_path = system32_exe("taskkill.exe");
                if abs_file(&tk_path) {
                    let mut tk = Command::new(&tk_path);
                    tk.args(["/F", "/T", "/PID", &self.child.id().to_string()]);
                    tk.stdin(Stdio::null())
                        .stdout(Stdio::null())
                        .stderr(Stdio::null());
                    let _ = tk.creation_flags(CREATE_NO_WINDOW).status();
                }
            }
            let _ = self.child.kill();
        }
        let _ = self.child.wait();
    }
}

pub(crate) fn normalize_win_path(p: &Path) -> PathBuf {
    PathBuf::from(p.to_string_lossy().replace('/', "\\"))
}
fn system32_exe(name: &str) -> PathBuf {
    let root = std::env::var_os("SystemRoot")
        .filter(|v| !v.to_string_lossy().trim().is_empty())
        .unwrap_or_else(|| r"C:\Windows".into());
    normalize_win_path(&PathBuf::from(root).join("System32").join(name))
}
fn has_meta(p: &Path) -> bool {
    p.to_string_lossy()
        .bytes()
        .any(|b| b"&|<>^%!\r\n\"".contains(&b))
}
fn abs_file(p: &Path) -> bool {
    p.is_absolute() && p.is_file() && !is_unsafe_path(p)
}
fn is_ext(p: &Path, ext: &str) -> bool {
    p.extension()
        .and_then(|e| e.to_str())
        .is_some_and(|e| e.eq_ignore_ascii_case(ext))
}
fn whitelist(stem: &str) -> Vec<PathBuf> {
    let (v, r) = match stem {
        "agy" => ("LOCALAPPDATA", r"agy\bin\agy.exe"),
        "codex" => ("APPDATA", r"npm\codex.cmd"),
        _ => return Vec::new(),
    };
    std::env::var_os(v)
        .map(|d| vec![PathBuf::from(d).join(r)])
        .unwrap_or_default()
}

/// Resolve an absolute `.exe` (preferred) or `.cmd` path; never resolves CWD-relative binaries.
pub(crate) fn resolve_windows_cli_in(
    stem: &str,
    dirs: &[PathBuf],
    wl: &[PathBuf],
) -> Option<PathBuf> {
    if stem.is_empty()
        || !stem
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
    {
        return None;
    }
    for ext in ["exe", "cmd"] {
        let name = format!("{stem}.{ext}");
        let ok = |p: &Path| abs_file(p) && (ext != "cmd" || !has_meta(p));
        for d in dirs {
            if d.is_absolute() && !is_unsafe_path(d) {
                let c = d.join(&name);
                if ok(&c) {
                    return Some(normalize_win_path(&c));
                }
            }
        }
        for c in wl {
            if is_ext(c, ext) && ok(c) {
                return Some(normalize_win_path(c));
            }
        }
    }
    None
}

pub(crate) fn resolve_windows_cli(stem: &str) -> Option<PathBuf> {
    let raw = std::env::var_os("PATH").unwrap_or_default();
    let dirs: Vec<_> = std::env::split_paths(&raw)
        .filter(|d| d.is_absolute())
        .collect();
    resolve_windows_cli_in(stem, &dirs, &whitelist(stem))
}

fn spawn_guarded(
    exe: &Path,
    args: &'static [&'static str],
    pipe_in: bool,
) -> ProviderResult<(JobGuard, ChildStdout)> {
    let exe = normalize_win_path(exe);
    let mut cmd = if abs_file(&exe) && is_ext(&exe, "exe") {
        Command::new(&exe)
    } else if abs_file(&exe) && is_ext(&exe, "cmd") && !has_meta(&exe) {
        let sh = std::env::var_os("ComSpec")
            .map(|v| normalize_win_path(&PathBuf::from(v)))
            .filter(|p| abs_file(p))
            .unwrap_or_else(|| system32_exe("cmd.exe"));
        let mut c = Command::new(sh);
        c.args(["/d", "/c"]).arg(&exe);
        c
    } else {
        return Err(ErrD::configuration("命令路径未通过安全校验"));
    };
    cmd.args(args).stdin(if pipe_in {
        Stdio::piped()
    } else {
        Stdio::null()
    });
    let child = cmd
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .creation_flags(CREATE_NO_WINDOW)
        .spawn()
        .map_err(|_| ErrD::network("无法启动本机命令"))?;
    let mut g = JobGuard::attach(child);
    let Some(out) = g.child.stdout.take() else {
        g.mark_err();
        return Err(ErrD::network("命令输出管道不可用"));
    };
    Ok((g, out))
}

fn send_rpc(g: &mut JobGuard, val: &Value) -> ProviderResult<()> {
    let stdin = g.child.stdin.as_mut();
    let stdin = stdin.ok_or_else(|| ErrD::network("codex 标准输入不可用"))?;
    let mut raw = serde_json::to_vec(val).map_err(|_| ErrD::parse("codex 请求序列化失败"))?;
    raw.push(b'\n');
    let res = stdin.write_all(&raw).and_then(|()| stdin.flush());
    res.map_err(|_| ErrD::provider("codex app-server 提前退出"))
}

fn wait_rpc(
    rx: &mpsc::Receiver<Option<Result<String, ()>>>,
    id: u64,
    dl: Instant,
) -> ProviderResult<Value> {
    loop {
        let Some(rem) = dl.checked_duration_since(Instant::now()) else {
            return Err(ErrD::network("codex app-server 查询超时"));
        };
        if rem.is_zero() {
            return Err(ErrD::network("codex app-server 查询超时"));
        }
        let msg = rx.recv_timeout(rem);
        let Ok(opt) = msg else {
            return Err(match msg {
                Err(mpsc::RecvTimeoutError::Timeout) => ErrD::network("codex app-server 查询超时"),
                _ => ErrD::provider("codex app-server 提前退出"),
            });
        };
        match opt {
            Some(Ok(l)) => {
                if let Ok(v) = serde_json::from_str::<Value>(l.trim()) {
                    if v.get("id").and_then(Value::as_u64) == Some(id) {
                        return Ok(v);
                    }
                }
            }
            Some(Err(())) => return Err(ErrD::parse("codex app-server 响应超出大小限制")),
            None => return Err(ErrD::provider("codex app-server 提前退出")),
        }
    }
}

fn resolve_bin(opt: &Option<PathBuf>, stem: &str) -> ProviderResult<PathBuf> {
    if let Some(p) = opt {
        return Ok(p.clone());
    }
    resolve_windows_cli(stem).ok_or_else(|| ErrD::configuration("未找到本机命令行工具"))
}

/// Tier 1 headless `codex app-server` JSON-RPC client.
pub(crate) struct CodexAppServerRpc {
    explicit_bin: Option<PathBuf>,
    timeout: Duration,
    max_bytes: u64,
}
impl Default for CodexAppServerRpc {
    fn default() -> Self {
        Self {
            explicit_bin: None,
            timeout: Duration::from_secs(6),
            max_bytes: 4 * 1024 * 1024,
        }
    }
}
impl CodexAppServerRpc {
    fn rpc_once(
        &self,
        exe: &Path,
        args: &'static [&'static str],
        dl: Instant,
    ) -> ProviderResult<Value> {
        if Instant::now() >= dl {
            return Err(ErrD::network("codex app-server 查询超时"));
        }
        let (mut g, stdout) = spawn_guarded(exe, args, true)?;
        let max_b = self.max_bytes;
        std::thread::scope(|s| {
            let (tx, rx) = mpsc::sync_channel::<Option<Result<String, ()>>>(64);
            s.spawn(move || {
                let (mut rdr, mut seen, mut line) =
                    (BufReader::new(stdout.take(max_b + 1)), 0u64, String::new());
                while matches!(rdr.read_line(&mut line), Ok(n) if n > 0) {
                    seen = seen.saturating_add(line.len() as u64);
                    if seen > max_b {
                        let _ = tx.send(Some(Err(())));
                        return;
                    }
                    if tx.send(Some(Ok(std::mem::take(&mut line)))).is_err() {
                        return;
                    }
                }
                let _ = tx.send(None);
            });
            let init = json!({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"clientInfo":{"name":"token-plan-monitor","version":"1.0.0"}}});
            let out = (|| {
                send_rpc(&mut g, &init)?;
                if wait_rpc(&rx, 1, dl)?.get("error").is_some() {
                    return Err(ErrD::provider("codex app-server 初始化失败"));
                }
                send_rpc(
                    &mut g,
                    &json!({"jsonrpc":"2.0","method":"notifications/initialized"}),
                )?;
                send_rpc(
                    &mut g,
                    &json!({"jsonrpc":"2.0","id":2,"method":"account/rateLimits/read","params":{}}),
                )?;
                let resp = wait_rpc(&rx, 2, dl)?;
                classify_codex_rpc_error(&resp)?;
                Ok(resp)
            })();
            drop(rx);
            drop(g.child.stdin.take());
            if out.is_err() {
                g.mark_err();
            }
            drop(g);
            out
        })
    }
}
impl CodexRpcSource for CodexAppServerRpc {
    fn read_rate_limits(&self) -> ProviderResult<Value> {
        let exe = resolve_bin(&self.explicit_bin, "codex")?;
        let dl = Instant::now() + self.timeout;
        match self.rpc_once(&exe, CODEX_PRIMARY_ARGS, dl) {
            Err(e) if e.category == ErrorCategory::Provider => {
                self.rpc_once(&exe, CODEX_FALLBACK_ARGS, dl)
            }
            other => other,
        }
    }
}

/// Tier 2 headless `agy --no-server usage --json` quota source (never logs raw stdout or PII).
pub(crate) struct AgyCliQuotaSource {
    explicit_bin: Option<PathBuf>,
    timeout: Duration,
    max_bytes: u64,
}
impl Default for AgyCliQuotaSource {
    fn default() -> Self {
        Self {
            explicit_bin: None,
            timeout: Duration::from_secs(15),
            max_bytes: 1024 * 1024,
        }
    }
}
impl AgyCliQuotaSource {
    pub(crate) fn query(&self, now: DateTime<Utc>) -> ProviderResult<UsageSnapshot> {
        let exe = resolve_bin(&self.explicit_bin, "agy")?;
        let (mut g, stdout) = spawn_guarded(&exe, AGY_USAGE_ARGS, false)?;
        let (max_b, to) = (self.max_bytes, self.timeout);
        let raw = std::thread::scope(|s| {
            let (tx, rx) = mpsc::sync_channel::<Result<Vec<u8>, ()>>(1);
            s.spawn(move || {
                let mut b = Vec::new();
                let r = stdout.take(max_b + 1).read_to_end(&mut b);
                let _ = tx.send(r.map(|_| b).map_err(|_| ()));
            });
            let out = match rx.recv_timeout(to) {
                Ok(Ok(b)) if (b.len() as u64) > max_b => Err(ErrD::parse("CLI 输出超出大小限制")),
                Ok(Ok(b)) => Ok(b),
                Err(mpsc::RecvTimeoutError::Timeout) => Err(ErrD::network("CLI 查询超时")),
                _ => Err(ErrD::network("CLI 输出读取失败")),
            };
            drop(rx);
            if out.is_err() {
                g.mark_err();
            }
            drop(g);
            out
        })?;
        parse_agy_usage_json(&String::from_utf8_lossy(&raw), now)
    }
}

/// Lightweight cross-cycle cache for local providers (`< 200 B` stack footprint per account).
#[derive(Debug, Clone, Default)]
pub(crate) struct LocalProviderAccountCache {
    pub(crate) last_live_queried_at: Option<DateTime<Utc>>,
    pub(crate) cached_endpoint: Option<LocalServerEndpoint>,
    pub(crate) cached_plan_names: Vec<((u32, u16), String)>,
}
impl LocalProviderAccountCache {
    pub(crate) fn remember_plan_name(&mut self, pid: u32, port: u16, name: String) {
        let key = (pid, port);
        if let Some((_, s)) = self.cached_plan_names.iter_mut().find(|(k, _)| *k == key) {
            *s = name;
            return;
        }
        if self.cached_plan_names.len() >= MAX_PLANS {
            self.cached_plan_names.remove(0);
        }
        self.cached_plan_names.push((key, name));
    }
}

fn nonempty_os_path(v: Option<&std::ffi::OsStr>) -> Option<PathBuf> {
    let raw = v?;
    (!raw.to_string_lossy().trim().is_empty()).then(|| normalize_win_path(&PathBuf::from(raw)))
}

fn codex_session_roots_from(
    codex_home: Option<&std::ffi::OsStr>,
    userprofile: Option<&std::ffi::OsStr>,
    orca_dir: Option<PathBuf>,
) -> Vec<PathBuf> {
    let base = nonempty_os_path(codex_home)
        .or_else(|| nonempty_os_path(userprofile).map(|h| h.join(".codex")));
    let orca = orca_dir.map(|d| normalize_win_path(&d.join(r"codex-runtime-home\sessions")));
    [base.map(|b| b.join("sessions")), orca]
        .into_iter()
        .flatten()
        .filter(|p| !is_unsafe_path(p))
        .collect()
}

/// Read-only Codex session roots: `~/.codex/sessions` plus Orca managed runtime sessions.
pub(crate) fn codex_session_roots() -> Vec<PathBuf> {
    let ch = std::env::var_os("CODEX_HOME");
    let up = std::env::var_os("USERPROFILE");
    let orca = crate::collector_orca_agents::default_orca_user_data_dir();
    codex_session_roots_from(ch.as_deref(), up.as_deref(), orca)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    struct Tmp(PathBuf);
    impl Drop for Tmp {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }
    fn cr(b: &Path, ms: u64) -> ProviderResult<Value> {
        let (timeout, max_bytes) = (Duration::from_millis(ms), 65_536);
        CodexAppServerRpc {
            explicit_bin: Some(b.into()),
            timeout,
            max_bytes,
        }
        .read_rate_limits()
    }
    fn ar(b: &Path, ms: u64, max_bytes: u64) -> ProviderResult<UsageSnapshot> {
        let timeout = Duration::from_millis(ms);
        AgyCliQuotaSource {
            explicit_bin: Some(b.into()),
            timeout,
            max_bytes,
        }
        .query(Utc::now())
    }
    fn ec<T>(r: ProviderResult<T>) -> Option<ErrorCategory> {
        r.err().map(|e| e.category)
    }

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
        assert_eq!(CODEX_PRIMARY_ARGS.len(), 3);
        assert_eq!(CODEX_FALLBACK_ARGS, &["app-server"]);
        assert_eq!(AGY_USAGE_ARGS.len(), 3);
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
}
