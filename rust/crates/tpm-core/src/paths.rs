#![forbid(unsafe_code)]

use std::env;
use std::fs::OpenOptions;
use std::path::{Component, Path, PathBuf};

use sha2::{Digest, Sha256};

use crate::error::CoreResult;

/// Environment variable overriding the data directory (identical to Python `paths.py`).
pub const ENV_DATA_DIR: &str = "TOKEN_PLAN_MONITOR_DATA_DIR";

/// Resolve the writable data directory with exact Python parity:
/// 1. `TOKEN_PLAN_MONITOR_DATA_DIR` (if non-empty)
/// 2. Portable `<exe_dir>/data` if writable
/// 3. `%LOCALAPPDATA%\TokenPlanMonitor` (Windows) or XDG/HOME fallback
pub fn data_directory() -> PathBuf {
    let env_override = env::var(ENV_DATA_DIR).ok();
    let home = home_directory();
    #[cfg(target_os = "macos")]
    {
        macos_data_directory_with_env(env_override.as_deref(), home.as_deref())
    }
    #[cfg(not(target_os = "macos"))]
    {
        let exe_dir = env::current_exe()
            .ok()
            .and_then(|p| p.parent().map(Path::to_path_buf));
        let local_app_data = env::var("LOCALAPPDATA").ok();
        let xdg_data_home = env::var("XDG_DATA_HOME").ok();
        data_directory_with_env(
            env_override.as_deref(),
            exe_dir.as_deref(),
            local_app_data.as_deref(),
            xdg_data_home.as_deref(),
            home.as_deref(),
        )
    }
}

/// Pure, testable variant of [`data_directory`].
pub fn data_directory_with_env(
    env_override: Option<&str>,
    exe_dir: Option<&Path>,
    local_app_data: Option<&str>,
    xdg_data_home: Option<&str>,
    home: Option<&Path>,
) -> PathBuf {
    if let Some(raw) = env_override.map(str::trim).filter(|s| !s.is_empty()) {
        return expand_tilde(raw, home);
    }
    if let Some(dir) = exe_dir {
        let candidate = dir.join("data");
        if dir_is_writable(&candidate) {
            return candidate;
        }
    }
    user_data_directory(local_app_data, xdg_data_home, home)
}

/// Resolve the writable log directory:
/// 1. Portable `<exe_dir>/logs` if writable
/// 2. `%LOCALAPPDATA%\TokenPlanMonitor\logs`
/// 3. `%TEMP%\TokenPlanMonitor\logs`
pub fn log_directory() -> PathBuf {
    #[cfg(target_os = "macos")]
    {
        let home = home_directory();
        macos_log_directory(home.as_deref())
    }
    #[cfg(not(target_os = "macos"))]
    {
        let exe_dir = env::current_exe()
            .ok()
            .and_then(|p| p.parent().map(Path::to_path_buf));
        let local_app_data = env::var("LOCALAPPDATA").ok();
        let xdg_data_home = env::var("XDG_DATA_HOME").ok();
        let home = home_directory();
        log_directory_with_env(
            exe_dir.as_deref(),
            local_app_data.as_deref(),
            xdg_data_home.as_deref(),
            home.as_deref(),
        )
    }
}

/// macOS data directory: `TOKEN_PLAN_MONITOR_DATA_DIR` highest priority, otherwise
/// `~/Library/Application Support/TokenPlanMonitor` (never inside a read-only `.app`).
#[cfg(target_os = "macos")]
pub fn macos_data_directory_with_env(env_override: Option<&str>, home: Option<&Path>) -> PathBuf {
    if let Some(raw) = env_override.map(str::trim).filter(|s| !s.is_empty()) {
        return expand_tilde(raw, home);
    }
    match home {
        Some(h) => h
            .join("Library")
            .join("Application Support")
            .join("TokenPlanMonitor"),
        None => env::temp_dir().join("TokenPlanMonitor"),
    }
}

/// macOS log directory: `~/Library/Logs/TokenPlanMonitor` (never inside a read-only `.app`).
#[cfg(target_os = "macos")]
pub fn macos_log_directory(home: Option<&Path>) -> PathBuf {
    match home {
        Some(h) => h.join("Library").join("Logs").join("TokenPlanMonitor"),
        None => env::temp_dir().join("TokenPlanMonitor").join("logs"),
    }
}

/// Pure, testable variant of [`log_directory`].
pub fn log_directory_with_env(
    exe_dir: Option<&Path>,
    local_app_data: Option<&str>,
    xdg_data_home: Option<&str>,
    home: Option<&Path>,
) -> PathBuf {
    if let Some(dir) = exe_dir {
        let candidate = dir.join("logs");
        if dir_is_writable(&candidate) {
            return candidate;
        }
    }
    let user_logs = user_data_directory(local_app_data, xdg_data_home, home).join("logs");
    if dir_is_writable(&user_logs) {
        return user_logs;
    }
    env::temp_dir().join("TokenPlanMonitor").join("logs")
}

/// Probe whether `path` (or its nearest existing ancestor directory) is writable.
pub fn dir_is_writable(path: &Path) -> bool {
    let mut probe = path;
    while !probe.exists() {
        match probe.parent() {
            Some(parent) if parent != probe => probe = parent,
            _ => return false,
        }
    }
    if !probe.is_dir() {
        return false;
    }
    let token = uuid::Uuid::new_v4().simple().to_string();
    let temp_file = probe.join(format!(".tpm-write-probe-{token}.tmp"));
    let created = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&temp_file);
    match created {
        Ok(file) => {
            drop(file);
            let _ = std::fs::remove_file(&temp_file);
            true
        }
        Err(_) => false,
    }
}

/// Normalize a data directory path to match Python's `str(path.resolve()).lower()` on Windows:
/// - Resolves symlinks / relative segments on the longest existing prefix
/// - Strips Windows verbatim `\\?\` prefix (`\\?\UNC\` restored to `\\`)
/// - Normalizes separators to `\` and lowercases on Windows
pub fn canonical_scope_path(path: &Path) -> CoreResult<String> {
    let resolved = resolve_best_effort(path)?;
    Ok(normalize_scope_path_str(&resolved.to_string_lossy()))
}

/// Pure string normalizer for [`canonical_scope_path`], also usable in unit tests.
pub fn normalize_scope_path_str(raw: &str) -> String {
    let stripped = strip_windows_verbatim_prefix(raw);
    if cfg!(windows) {
        let mut s = stripped.replace('/', "\\");
        while s.len() > 3 && s.ends_with('\\') && !s.starts_with("\\\\") {
            s.pop();
        }
        if s.starts_with("\\\\") {
            while s.len() > 2 && s.ends_with('\\') {
                s.pop();
            }
        }
        s.to_lowercase()
    } else {
        stripped
    }
}

/// Strip `\\?\UNC\` -> `\\` and `\\?\` -> `` from Windows verbatim paths.
pub fn strip_windows_verbatim_prefix(raw: &str) -> String {
    if let Some(rest) = raw.strip_prefix(r"\\?\UNC\") {
        format!(r"\\{rest}")
    } else if let Some(rest) = raw.strip_prefix(r"\\?\unc\") {
        format!(r"\\{rest}")
    } else if let Some(rest) = raw.strip_prefix(r"\\?\") {
        rest.to_string()
    } else {
        raw.to_string()
    }
}

/// Compute the 16-hex-char SHA-256 scope hash used by Python `core/instance.py`.
pub fn scope_hash(data_dir: &Path) -> CoreResult<String> {
    let normalized = canonical_scope_path(data_dir)?;
    Ok(sha256_prefix16(normalized.as_bytes()))
}

/// Compute lowercase hex SHA-256 prefix of length 16.
pub fn sha256_prefix16(bytes: &[u8]) -> String {
    let digest = Sha256::digest(bytes);
    let mut out = String::with_capacity(16);
    for b in &digest[..8] {
        use std::fmt::Write as _;
        let _ = write!(&mut out, "{b:02x}");
    }
    out
}

/// Compute lowercase hex SHA-256 prefix of length 12 (used by hook filenames & fingerprints).
pub fn sha256_prefix12(bytes: &[u8]) -> String {
    let digest = Sha256::digest(bytes);
    let mut out = String::with_capacity(12);
    for b in &digest[..6] {
        use std::fmt::Write as _;
        let _ = write!(&mut out, "{b:02x}");
    }
    out
}

pub(crate) fn home_directory() -> Option<PathBuf> {
    if cfg!(windows) {
        env::var_os("USERPROFILE").map(PathBuf::from).or_else(|| {
            let drive = env::var_os("HOMEDRIVE")?;
            let path = env::var_os("HOMEPATH")?;
            let mut joined = PathBuf::from(drive);
            joined.push(path);
            Some(joined)
        })
    } else {
        env::var_os("HOME").map(PathBuf::from)
    }
}

fn expand_tilde(raw: &str, home: Option<&Path>) -> PathBuf {
    if raw == "~" {
        if let Some(h) = home {
            return h.to_path_buf();
        }
    }
    if let Some(rest) = raw.strip_prefix("~/").or_else(|| raw.strip_prefix("~\\")) {
        if let Some(h) = home {
            return h.join(rest);
        }
    }
    PathBuf::from(raw)
}

fn user_data_directory(
    local_app_data: Option<&str>,
    xdg_data_home: Option<&str>,
    home: Option<&Path>,
) -> PathBuf {
    if cfg!(windows) {
        if let Some(local) = local_app_data.map(str::trim).filter(|s| !s.is_empty()) {
            return PathBuf::from(local).join("TokenPlanMonitor");
        }
        let base = home
            .map(|h| h.join("AppData").join("Local"))
            .unwrap_or_else(|| PathBuf::from("AppData").join("Local"));
        base.join("TokenPlanMonitor")
    } else {
        if let Some(xdg) = xdg_data_home.map(str::trim).filter(|s| !s.is_empty()) {
            return PathBuf::from(xdg).join("TokenPlanMonitor");
        }
        let base = home
            .map(|h| h.join(".local").join("share"))
            .unwrap_or_else(|| PathBuf::from(".local").join("share"));
        base.join("TokenPlanMonitor")
    }
}

fn resolve_best_effort(path: &Path) -> CoreResult<PathBuf> {
    if let Ok(canon) = std::fs::canonicalize(path) {
        return Ok(canon);
    }
    let abs = if path.is_absolute() {
        path.to_path_buf()
    } else {
        env::current_dir()?.join(path)
    };
    let normalized = lexical_normalize(&abs);
    let mut existing = normalized.as_path();
    let mut tail: Vec<&std::ffi::OsStr> = Vec::new();
    while !existing.exists() {
        if let Some(name) = existing.file_name() {
            tail.push(name);
        }
        match existing.parent() {
            Some(parent) if parent != existing => existing = parent,
            _ => return Ok(normalized),
        }
    }
    let mut base = std::fs::canonicalize(existing).unwrap_or_else(|_| existing.to_path_buf());
    for part in tail.into_iter().rev() {
        base.push(part);
    }
    Ok(base)
}

fn lexical_normalize(path: &Path) -> PathBuf {
    let mut out = PathBuf::new();
    for comp in path.components() {
        match comp {
            Component::CurDir => {}
            Component::ParentDir => {
                out.pop();
            }
            other => out.push(other.as_os_str()),
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strips_windows_verbatim_and_unc_prefixes() {
        assert_eq!(
            strip_windows_verbatim_prefix(r"\\?\C:\Users\Alice\Data"),
            r"C:\Users\Alice\Data"
        );
        assert_eq!(
            strip_windows_verbatim_prefix(r"\\?\UNC\server\share\dir"),
            r"\\server\share\dir"
        );
        assert_eq!(
            strip_windows_verbatim_prefix(r"C:\Normal\Path"),
            r"C:\Normal\Path"
        );
    }

    #[test]
    fn normalize_scope_path_lowercases_and_unifies_slashes_on_windows() {
        let actual = normalize_scope_path_str(r"\\?\C:/Users/Alice/Data/");
        if cfg!(windows) {
            assert_eq!(actual, r"c:\users\alice\data");
        }
    }

    #[test]
    fn data_directory_env_override_wins() -> CoreResult<()> {
        let tmp = env::temp_dir().join(format!("tpm-paths-test-{}", uuid::Uuid::new_v4().simple()));
        let env_target = tmp.join("custom-data");
        let chosen = data_directory_with_env(
            Some(&env_target.to_string_lossy()),
            Some(&tmp),
            Some(r"C:\LocalAppData"),
            None,
            Some(Path::new(r"C:\Users\Test")),
        );
        assert_eq!(chosen, env_target);
        Ok(())
    }

    #[test]
    fn data_directory_prefers_writable_portable_dir() -> CoreResult<()> {
        let tmp = env::temp_dir().join(format!("tpm-portable-{}", uuid::Uuid::new_v4().simple()));
        std::fs::create_dir_all(&tmp)?;
        let chosen = data_directory_with_env(
            None,
            Some(&tmp),
            Some(r"C:\LocalAppData"),
            None,
            Some(Path::new(r"C:\Users\Test")),
        );
        assert_eq!(chosen, tmp.join("data"));
        let _ = std::fs::remove_dir_all(&tmp);
        Ok(())
    }

    #[cfg(target_os = "macos")]
    #[test]
    fn macos_application_support_and_logs_paths() {
        let home = Path::new("/Users/tester");
        assert_eq!(
            macos_data_directory_with_env(None, Some(home)),
            PathBuf::from("/Users/tester/Library/Application Support/TokenPlanMonitor")
        );
        assert_eq!(
            macos_data_directory_with_env(Some("~/custom-data"), Some(home)),
            PathBuf::from("/Users/tester/custom-data")
        );
        assert_eq!(
            macos_data_directory_with_env(Some("/tmp/override"), Some(home)),
            PathBuf::from("/tmp/override")
        );
        assert_eq!(
            macos_log_directory(Some(home)),
            PathBuf::from("/Users/tester/Library/Logs/TokenPlanMonitor")
        );
    }
}
