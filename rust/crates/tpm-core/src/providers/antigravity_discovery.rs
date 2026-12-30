#![forbid(unsafe_code)]

//! Local Antigravity Language Server daemon-file discovery
//! (`~/.gemini/antigravity*/daemon/*.json`; parity with `providers/antigravity_discovery.py`).

use std::collections::{HashMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::time::SystemTime;

use serde_json::{Map, Value};

use crate::atomic_io::is_unsafe_path;
use crate::paths::home_directory;
use crate::providers::antigravity::LocalServerEndpoint;

const MAX_DAEMON_JSON_BYTES: u64 = 65_536;
/// Lowercase extensionless executable stems matching `process_spi::normalize_win_exe`.
pub const ANTIGRAVITY_EXES: &[&str] = &[
    "language_server",
    "language_server_windows_x64",
    "language_server_windows_arm64",
    "language_server_macos_arm",
    "language_server_macos_arm64",
    "language_server_macos_x64",
    "agy",
    "antigravity",
];
const ANTIGRAVITY_PROCESS_STEMS: &[&str] = &[
    "language_server",
    "language_server_windows_x64",
    "language_server_windows_arm64",
    "language_server_macos_arm",
    "language_server_macos_arm64",
    "language_server_macos_x64",
    "agy",
];

/// Default `~/.gemini/antigravity*/daemon` directories matching Python `antigravity_discovery.py`.
pub fn default_daemon_dirs() -> Vec<PathBuf> {
    let Some(home) = home_directory() else {
        return Vec::new();
    };
    ["antigravity", "antigravity-ide", "antigravity-cli"]
        .into_iter()
        .map(|sub| home.join(".gemini").join(sub).join("daemon"))
        .collect()
}

/// Return true if `(comm, args)` looks like a local Antigravity language server or `agy` process.
pub fn is_antigravity_process(comm: &str, args: &str) -> bool {
    let cleaned = comm.trim().trim_matches('"');
    let stem = Path::new(cleaned)
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    if !ANTIGRAVITY_PROCESS_STEMS.contains(&stem.as_str()) && !stem.starts_with("language_server_")
    {
        return false;
    }
    if stem == "agy" {
        return true;
    }
    let lowered = args.trim().trim_matches('"').to_ascii_lowercase();
    if lowered.is_empty() || lowered == cleaned.to_ascii_lowercase() {
        return true;
    }
    lowered.contains("antigravity") || lowered.contains("agy") || lowered.contains("--csrf_token")
}

fn parse_valid_port(val: Option<&Value>) -> Option<u16> {
    let v = val?;
    let n: u64 = match v {
        Value::Bool(_) => return None,
        Value::Number(num) => num.as_u64()?,
        Value::String(s) => {
            let trimmed = s.trim();
            if trimmed.is_empty() || !trimmed.bytes().all(|b| b.is_ascii_digit()) {
                return None;
            }
            trimmed.parse().ok()?
        }
        _ => return None,
    };
    (1..=65535).contains(&n).then_some(n as u16)
}

fn extract_non_empty<'a>(obj: &'a Map<String, Value>, k1: &str, k2: &str) -> Option<&'a str> {
    [k1, k2].into_iter().find_map(|k| {
        obj.get(k)
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| !s.is_empty())
    })
}

/// Discover local Antigravity servers from daemon JSON files (`~/.gemini/antigravity*/daemon/*.json`).
/// Matches `pid` against live Antigravity processes and rejects symlinks / unsafe reparse points.
pub fn discover_daemon_file_servers(
    live_processes: &[(u32, &str, &str)],
    daemon_dirs: &[PathBuf],
) -> Vec<LocalServerEndpoint> {
    discover_daemon_file_servers_with_ports(live_processes, daemon_dirs, |_| Vec::new())
}

/// Discover local Antigravity servers from daemon JSON files, calling `port_lookup(pid)`
/// only when a matched daemon file omits both explicit HTTPS and HTTP ports.
pub fn discover_daemon_file_servers_with_ports(
    live_processes: &[(u32, &str, &str)],
    daemon_dirs: &[PathBuf],
    port_lookup: impl Fn(u32) -> Vec<u16>,
) -> Vec<LocalServerEndpoint> {
    if live_processes.is_empty() {
        return Vec::new();
    }
    let live_map: HashMap<u32, (&str, &str)> = live_processes
        .iter()
        .map(|&(pid, comm, args)| (pid, (comm, args)))
        .collect();
    let mut candidates: Vec<(SystemTime, PathBuf)> = Vec::new();
    for dir in daemon_dirs
        .iter()
        .filter(|d| !is_unsafe_path(d) && d.is_dir())
    {
        let Ok(entries) = fs::read_dir(dir) else {
            continue;
        };
        for path in entries.flatten().map(|e| e.path()) {
            let is_json = path
                .extension()
                .and_then(|e| e.to_str())
                .is_some_and(|e| e.eq_ignore_ascii_case("json"));
            if !is_json || is_unsafe_path(&path) {
                continue;
            }
            if let Ok(meta) = fs::symlink_metadata(&path) {
                if meta.is_file() && (1..=MAX_DAEMON_JSON_BYTES).contains(&meta.len()) {
                    candidates.push((meta.modified().unwrap_or(SystemTime::UNIX_EPOCH), path));
                }
            }
        }
    }
    crate::small_sort::sort_by_key(&mut candidates, |a| std::cmp::Reverse(a.0));

    let mut seen: HashSet<(u32, String, u16, String)> = HashSet::new();
    let mut port_cache: HashMap<u32, Vec<u16>> = HashMap::new();
    let mut endpoints = Vec::new();
    for (_, path) in candidates {
        let Ok(raw) = fs::read(&path) else {
            continue;
        };
        let Ok(Value::Object(obj)) = serde_json::from_slice::<Value>(&raw) else {
            continue;
        };
        let Some(pid) = obj
            .get("pid")
            .and_then(Value::as_u64)
            .and_then(|n| u32::try_from(n).ok())
            .filter(|&n| n > 0)
        else {
            continue;
        };
        let Some(&(comm, args)) = live_map.get(&pid) else {
            continue;
        };
        if !is_antigravity_process(comm, args) {
            continue;
        }
        let Some(csrf) = extract_non_empty(&obj, "csrfToken", "csrf_token") else {
            continue;
        };
        let https_port = parse_valid_port(obj.get("httpsPort"))
            .or_else(|| parse_valid_port(obj.get("https_port")));
        let http_port = parse_valid_port(obj.get("httpPort"))
            .or_else(|| parse_valid_port(obj.get("http_port")));
        let mut push_ep = |port: u16, scheme: &str| {
            if let Ok(ep) = LocalServerEndpoint::new(pid, "127.0.0.1", port, csrf, scheme) {
                if seen.insert((ep.pid, ep.host.clone(), ep.port, ep.scheme.clone())) {
                    endpoints.push(ep);
                }
            }
        };
        if https_port.is_none() && http_port.is_none() {
            let ports = port_cache.entry(pid).or_insert_with(|| port_lookup(pid));
            for &port in ports.iter().filter(|&&p| p != 0) {
                push_ep(port, "https");
                push_ep(port, "http");
            }
        } else {
            for (port, scheme) in [(https_port, "https"), (http_port, "http")]
                .into_iter()
                .filter_map(|(p, s)| p.map(|v| (v, s)))
            {
                push_ep(port, scheme);
            }
        }
    }
    endpoints
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::Cell;

    #[test]
    fn stems_match_normalized_exes_and_accept_arm64_and_agy() {
        assert_eq!(
            ANTIGRAVITY_EXES,
            &[
                "language_server",
                "language_server_windows_x64",
                "language_server_windows_arm64",
                "language_server_macos_arm",
                "language_server_macos_arm64",
                "language_server_macos_x64",
                "agy",
                "antigravity",
            ]
        );
        for mac_stem in [
            "language_server_macos_arm",
            "language_server_macos_arm64",
            "language_server_macos_x64",
        ] {
            assert!(is_antigravity_process(mac_stem, "--csrf_token abc"));
        }
        assert!(is_antigravity_process(
            "language_server_windows_arm64",
            "--csrf_token abc"
        ));
        assert!(is_antigravity_process(
            "language_server_windows_arm64.exe",
            "--app_data_dir antigravity"
        ));
        assert!(is_antigravity_process("agy", "usage --json"));
        assert!(is_antigravity_process("agy.exe", ""));
        assert!(!is_antigravity_process(
            "language_server.exe",
            "language_server.exe --http_server_port 1234"
        ));
    }

    #[test]
    fn discover_with_ports_uses_lookup_only_when_daemon_omits_ports() {
        let dir =
            std::env::temp_dir().join(format!("tpm-ag-ports-{}", uuid::Uuid::new_v4().simple()));
        let _ = fs::create_dir_all(&dir);
        let _ = fs::write(
            dir.join("missing_ports.json"),
            r#"{"pid":101,"httpsPort":0,"httpPort":0,"csrfToken":"tok-a"}"#,
        );
        let _ = fs::write(
            dir.join("explicit_port.json"),
            r#"{"pid":202,"httpsPort":0,"httpPort":55123,"csrfToken":"tok-b"}"#,
        );
        let _ = fs::write(
            dir.join("stale_pid.json"),
            r#"{"pid":999,"csrfToken":"tok-stale"}"#,
        );
        let live = [
            (101u32, "agy", ""),
            (
                202u32,
                "language_server_windows_arm64",
                "--csrf_token tok-b",
            ),
        ];
        let calls = Cell::new(0usize);
        let eps =
            discover_daemon_file_servers_with_ports(&live, std::slice::from_ref(&dir), |pid| {
                calls.set(calls.get() + 1);
                assert_eq!(pid, 101);
                vec![0, 44123, 44123]
            });
        assert_eq!(calls.get(), 1);
        assert_eq!(eps.len(), 3);
        assert!(eps
            .iter()
            .any(|e| e.pid == 101 && e.port == 44123 && e.scheme == "https"));
        assert!(eps
            .iter()
            .any(|e| e.pid == 101 && e.port == 44123 && e.scheme == "http"));
        assert!(eps
            .iter()
            .any(|e| e.pid == 202 && e.port == 55123 && e.scheme == "http"));
        let _ = fs::remove_dir_all(&dir);
    }
}
