#![forbid(unsafe_code)]

//! Headless local CLI runners (`codex app-server`, `agy --no-server usage --json`).
//! Isolates safe path resolution, cross-platform process-group guards (`sys_win::job_guard`
//! on Windows, `sys_mac::process_mac::ProcessGroupGuard` on macOS), bounded readers, and deadlines.

use std::io::{BufRead, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{ChildStdout, Command, Stdio};
use std::sync::mpsc;
use std::time::{Duration, Instant};

use chrono::{DateTime, Utc};
use serde_json::{json, Value};

use crate::atomic_io::is_unsafe_path;
use crate::providers::agy_cli::parse_agy_usage_json;
use crate::providers::antigravity::LocalServerEndpoint;
use crate::providers::codex::{classify_codex_rpc_error, CodexRpcSource};
use crate::providers::models::{
    ErrorCategory, ProviderErrorDetail as ErrD, ProviderResult, UsageSnapshot,
};

pub(crate) const CODEX_PRIMARY_ARGS: &[&str] = &["-c", "model_provider=openai", "app-server"];
pub(crate) const CODEX_FALLBACK_ARGS: &[&str] = &["app-server"];
pub(crate) const AGY_USAGE_ARGS: &[&str] = &["--no-server", "usage", "--json"];
const MAX_PLANS: usize = 4;

enum ChildGuard {
    #[cfg(windows)]
    Win(crate::sys_win::job_guard::JobGuard),
    #[cfg(target_os = "macos")]
    Mac {
        child: std::process::Child,
        guard: Option<crate::sys_mac::process_mac::ProcessGroupGuard>,
    },
    #[cfg(not(any(windows, target_os = "macos")))]
    Other(std::process::Child),
}

impl ChildGuard {
    fn spawn(cmd: &mut Command) -> std::io::Result<Self> {
        #[cfg(windows)]
        {
            crate::sys_win::job_guard::JobGuard::spawn_no_window(cmd).map(Self::Win)
        }
        #[cfg(target_os = "macos")]
        {
            let (c, g) = crate::sys_mac::process_mac::ProcessGroupGuard::spawn(cmd)?;
            Ok(Self::Mac {
                child: c,
                guard: Some(g),
            })
        }
        #[cfg(not(any(windows, target_os = "macos")))]
        {
            cmd.spawn().map(Self::Other)
        }
    }
    fn mark_err(&mut self) {
        #[cfg(windows)]
        {
            let Self::Win(g) = self;
            g.mark_err();
        }
        #[cfg(not(windows))]
        {
            let _ = self;
        }
    }
    fn take_stdout(&mut self) -> Option<ChildStdout> {
        match self {
            #[cfg(windows)]
            Self::Win(g) => g.take_stdout(),
            #[cfg(target_os = "macos")]
            Self::Mac { child, .. } => child.stdout.take(),
            #[cfg(not(any(windows, target_os = "macos")))]
            Self::Other(c) => c.stdout.take(),
        }
    }
    fn stdin_mut(&mut self) -> Option<&mut std::process::ChildStdin> {
        match self {
            #[cfg(windows)]
            Self::Win(g) => g.stdin_mut(),
            #[cfg(target_os = "macos")]
            Self::Mac { child, .. } => child.stdin.as_mut(),
            #[cfg(not(any(windows, target_os = "macos")))]
            Self::Other(c) => c.stdin.as_mut(),
        }
    }
    fn take_stdin(&mut self) -> Option<std::process::ChildStdin> {
        match self {
            #[cfg(windows)]
            Self::Win(g) => g.take_stdin(),
            #[cfg(target_os = "macos")]
            Self::Mac { child, .. } => child.stdin.take(),
            #[cfg(not(any(windows, target_os = "macos")))]
            Self::Other(c) => c.stdin.take(),
        }
    }
}

#[cfg(not(windows))]
impl Drop for ChildGuard {
    fn drop(&mut self) {
        match self {
            #[cfg(target_os = "macos")]
            Self::Mac { child, guard } => {
                drop(guard.take());
                let _ = child.kill();
                let _ = child.wait();
            }
            #[cfg(not(any(windows, target_os = "macos")))]
            Self::Other(child) => {
                let _ = child.kill();
                let _ = child.wait();
            }
        }
    }
}

#[cfg(windows)]
pub(crate) fn normalize_win_path(p: &Path) -> PathBuf {
    PathBuf::from(p.to_string_lossy().replace('/', "\\"))
}

#[cfg(windows)]
fn system32_exe(name: &str) -> PathBuf {
    let root = std::env::var_os("SystemRoot")
        .filter(|v| !v.to_string_lossy().trim().is_empty())
        .unwrap_or_else(|| r"C:\Windows".into());
    normalize_win_path(&PathBuf::from(root).join("System32").join(name))
}

#[cfg(windows)]
fn has_meta(p: &Path) -> bool {
    p.to_string_lossy()
        .bytes()
        .any(|b| b"&|<>^%!\r\n\"".contains(&b))
}

#[cfg(windows)]
fn abs_file(p: &Path) -> bool {
    p.is_absolute() && p.is_file() && !is_unsafe_path(p)
}

#[cfg(windows)]
fn is_ext(p: &Path, ext: &str) -> bool {
    p.extension()
        .and_then(|e| e.to_str())
        .is_some_and(|e| e.eq_ignore_ascii_case(ext))
}

#[cfg(windows)]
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

fn is_valid_stem(stem: &str) -> bool {
    !stem.is_empty()
        && stem
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
}

/// Resolve an absolute `.exe` (preferred) or `.cmd` path; never resolves CWD-relative binaries.
#[cfg(windows)]
pub(crate) fn resolve_windows_cli_in(
    stem: &str,
    dirs: &[PathBuf],
    wl: &[PathBuf],
) -> Option<PathBuf> {
    if !is_valid_stem(stem) {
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

#[cfg(windows)]
pub(crate) fn resolve_windows_cli(stem: &str) -> Option<PathBuf> {
    let raw = std::env::var_os("PATH").unwrap_or_default();
    let dirs: Vec<_> = std::env::split_paths(&raw)
        .filter(|d| d.is_absolute())
        .collect();
    resolve_windows_cli_in(stem, &dirs, &whitelist(stem))
}

#[cfg(not(windows))]
fn unix_whitelist(stem: &str) -> Vec<PathBuf> {
    if !is_valid_stem(stem) {
        return Vec::new();
    }
    let mut out = vec![
        PathBuf::from("/opt/homebrew/bin").join(stem),
        PathBuf::from("/usr/local/bin").join(stem),
    ];
    if let Some(home) = std::env::var_os("HOME").map(PathBuf::from) {
        out.push(home.join(".local").join("bin").join(stem));
        out.push(home.join(".npm-global").join("bin").join(stem));
    }
    if stem == "agy" {
        out.push(PathBuf::from(
            "/Applications/Antigravity.app/Contents/Resources/app/bin/agy",
        ));
    }
    out
}

#[cfg(unix)]
fn is_executable_unix_target(p: &Path) -> Option<PathBuf> {
    use std::os::unix::fs::PermissionsExt;
    if !p.is_absolute()
        || p.components()
            .any(|c| matches!(c, std::path::Component::ParentDir))
    {
        return None;
    }
    // Legitimate Homebrew/npm symlinks (e.g. `/opt/homebrew/bin/codex`) are allowed for
    // external CLI resolution; config writes continue to enforce `guard_safe_config_path`.
    let resolved = std::fs::canonicalize(p).ok()?;
    let meta = std::fs::metadata(&resolved).ok()?;
    if meta.is_file() && (meta.permissions().mode() & 0o111 != 0) {
        Some(resolved)
    } else {
        None
    }
}

/// Resolve an absolute executable on macOS/Unix, following legitimate symlinks such as
/// `/opt/homebrew/bin/codex` and `/opt/homebrew/bin/agy`.
#[cfg(unix)]
pub fn resolve_unix_cli_in(stem: &str, dirs: &[PathBuf], wl: &[PathBuf]) -> Option<PathBuf> {
    if !is_valid_stem(stem) {
        return None;
    }
    for d in dirs {
        if d.is_absolute() {
            let candidate = d.join(stem);
            if let Some(resolved) = is_executable_unix_target(&candidate) {
                return Some(resolved);
            }
        }
    }
    for candidate in wl {
        if let Some(resolved) = is_executable_unix_target(candidate) {
            return Some(resolved);
        }
    }
    None
}

#[cfg(unix)]
pub fn resolve_unix_cli(stem: &str) -> Option<PathBuf> {
    let raw = std::env::var_os("PATH").unwrap_or_default();
    let dirs: Vec<_> = std::env::split_paths(&raw)
        .filter(|d| d.is_absolute())
        .collect();
    resolve_unix_cli_in(stem, &dirs, &unix_whitelist(stem))
}

fn spawn_guarded(
    exe: &Path,
    args: &'static [&'static str],
    pipe_in: bool,
) -> ProviderResult<(ChildGuard, ChildStdout)> {
    #[cfg(windows)]
    let mut cmd = {
        let exe = normalize_win_path(exe);
        if abs_file(&exe) && is_ext(&exe, "exe") {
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
        }
    };
    #[cfg(unix)]
    let mut cmd = {
        let resolved = is_executable_unix_target(exe)
            .ok_or_else(|| ErrD::configuration("命令路径未通过安全校验"))?;
        Command::new(resolved)
    };
    cmd.args(args)
        .stdin(if pipe_in {
            Stdio::piped()
        } else {
            Stdio::null()
        })
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    let mut g = ChildGuard::spawn(&mut cmd).map_err(|_| ErrD::network("无法启动本机命令"))?;
    let Some(out) = g.take_stdout() else {
        g.mark_err();
        return Err(ErrD::network("命令输出管道不可用"));
    };
    Ok((g, out))
}

fn send_rpc(g: &mut ChildGuard, val: &Value) -> ProviderResult<()> {
    let stdin = g
        .stdin_mut()
        .ok_or_else(|| ErrD::network("codex 标准输入不可用"))?;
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
    #[cfg(windows)]
    {
        resolve_windows_cli(stem).ok_or_else(|| ErrD::configuration("未找到本机命令行工具"))
    }
    #[cfg(unix)]
    {
        resolve_unix_cli(stem).ok_or_else(|| ErrD::configuration("未找到本机命令行工具"))
    }
}

/// Tier 1 headless `codex app-server` JSON-RPC client.
pub struct CodexAppServerRpc {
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
            drop(g.take_stdin());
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
pub struct AgyCliQuotaSource {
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
    pub fn query(&self, now: DateTime<Utc>) -> ProviderResult<UsageSnapshot> {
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
pub struct LocalProviderAccountCache {
    pub last_live_queried_at: Option<DateTime<Utc>>,
    pub cached_endpoint: Option<LocalServerEndpoint>,
    pub cached_plan_names: Vec<((u32, u16), String)>,
}

impl LocalProviderAccountCache {
    pub fn remember_plan_name(&mut self, pid: u32, port: u16, name: String) {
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
    let p = PathBuf::from(raw);
    if raw.to_string_lossy().trim().is_empty() {
        return None;
    }
    #[cfg(windows)]
    {
        Some(normalize_win_path(&p))
    }
    #[cfg(not(windows))]
    {
        Some(p)
    }
}

fn codex_session_roots_from(
    codex_home: Option<&std::ffi::OsStr>,
    home_dir: Option<&std::ffi::OsStr>,
    orca_dir: Option<PathBuf>,
) -> Vec<PathBuf> {
    let base = nonempty_os_path(codex_home)
        .or_else(|| nonempty_os_path(home_dir).map(|h| h.join(".codex")));
    let orca = orca_dir.map(|d| {
        let joined = d.join("codex-runtime-home").join("sessions");
        #[cfg(windows)]
        {
            normalize_win_path(&joined)
        }
        #[cfg(not(windows))]
        {
            joined
        }
    });
    [base.map(|b| b.join("sessions")), orca]
        .into_iter()
        .flatten()
        .filter(|p| !is_unsafe_path(p))
        .collect()
}

/// Read-only Codex session roots: `~/.codex/sessions` plus Orca managed runtime sessions.
pub fn codex_session_roots() -> Vec<PathBuf> {
    let ch = std::env::var_os("CODEX_HOME");
    let home = if cfg!(windows) {
        std::env::var_os("USERPROFILE").or_else(|| std::env::var_os("HOME"))
    } else {
        std::env::var_os("HOME")
    };
    let orca = crate::runtime::collector_orca_agents::default_orca_user_data_dir();
    codex_session_roots_from(ch.as_deref(), home.as_deref(), orca)
}

#[cfg(test)]
#[path = "collector_local_providers_tests.rs"]
mod tests;
