#![forbid(unsafe_code)]

//! Default passive local agent log-root discovery sharing `OrcaSqliteCache`.

use std::collections::HashSet;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};

use crate::atomic_io::is_unsafe_path;
use crate::metered::readers::norm_path_key;
use chrono::{DateTime, Utc};

use super::LocalLogRoots;
use crate::runtime::collector::collector_perf::OrcaSqliteCache;
use crate::runtime::collector_orca_agents::resolve_orca_db_dir;

fn env_path(var: &str) -> Option<PathBuf> {
    let raw = std::env::var_os(var)?;
    let s = raw.to_string_lossy();
    let trimmed = s.trim();
    if trimmed.is_empty() {
        None
    } else {
        Some(PathBuf::from(trimmed))
    }
}

fn home_dir() -> Option<PathBuf> {
    env_path("USERPROFILE").or_else(|| env_path("HOME"))
}

fn dedup_tagged_paths(items: Vec<(PathBuf, bool)>) -> Vec<(PathBuf, bool)> {
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    for (p, is_orca) in items {
        let key = norm_path_key(&p);
        if !key.is_empty() && seen.insert(key) {
            out.push((p, is_orca));
        }
    }
    out
}

/// Resolve candidate `opencode.db` paths including Windows `%LOCALAPPDATA%`/`%APPDATA%` fallbacks.
pub(crate) fn opencode_db_candidates_from(
    home: &Path,
    opencode_env: Option<&Path>,
    xdg_env: Option<&Path>,
    local_app: Option<&Path>,
    roaming_app: Option<&Path>,
) -> Vec<PathBuf> {
    let xdg = xdg_env
        .map(Path::to_path_buf)
        .unwrap_or_else(|| home.join(".local").join("share"));
    let primary_dir = opencode_env
        .map(Path::to_path_buf)
        .unwrap_or_else(|| xdg.join("opencode"));
    let mut raw = vec![(primary_dir.join("opencode.db"), false)];
    if let Some(local) = local_app {
        raw.push((local.join("opencode").join("opencode.db"), false));
    }
    if let Some(roaming) = roaming_app {
        raw.push((roaming.join("opencode").join("opencode.db"), false));
    }
    raw.push((xdg.join("opencode").join("opencode.db"), false));
    dedup_tagged_paths(raw)
        .into_iter()
        .map(|(p, _)| p)
        .collect()
}

/// Discover default passive local agent roots sharing `OrcaSqliteCache` with cooperative cancel.
#[inline(never)]
pub(crate) fn discover_default_roots_cached_with_cancel(
    data_dir: &Path,
    orca_enabled: bool,
    orca_cache: &mut OrcaSqliteCache,
    now: DateTime<Utc>,
    stop_flag: &AtomicBool,
) -> Option<LocalLogRoots> {
    if stop_flag.load(Ordering::Acquire) {
        return None;
    }
    let mut roots = LocalLogRoots::default();
    let Some(home) = home_dir() else {
        return Some(roots);
    };
    let claude_base = env_path("CLAUDE_CONFIG_DIR").unwrap_or_else(|| home.join(".claude"));
    roots
        .claude_roots
        .push((claude_base.join("projects"), false));
    let codex_base = env_path("CODEX_HOME").unwrap_or_else(|| home.join(".codex"));
    roots.codex_roots.push((codex_base.join("sessions"), false));
    let agy_root = env_path("ANTIGRAVITY_BRAIN_DIR")
        .unwrap_or_else(|| home.join(".gemini").join("antigravity").join("brain"));
    roots.antigravity_roots.push((agy_root, false));
    let openclaw_base = env_path("OPENCLAW_HOME").unwrap_or_else(|| home.join(".openclaw"));
    roots
        .openclaw_roots
        .push((openclaw_base.join("agents"), false));
    let xdg_env = env_path("XDG_DATA_HOME");
    let xdg = xdg_env
        .clone()
        .unwrap_or_else(|| home.join(".local").join("share"));
    let mimo_dir = env_path("MIMOCODE_DATA_DIR").unwrap_or_else(|| xdg.join("mimocode"));
    let oc_env = env_path("OPENCODE_DATA_DIR");
    roots
        .mimocode_dbs
        .push((mimo_dir.join("mimocode.db"), false));
    #[cfg(windows)]
    let (win_local, win_roaming) = (
        Some(env_path("LOCALAPPDATA").unwrap_or_else(|| home.join("AppData").join("Local"))),
        Some(env_path("APPDATA").unwrap_or_else(|| home.join("AppData").join("Roaming"))),
    );
    #[cfg(not(windows))]
    let (win_local, win_roaming): (Option<PathBuf>, Option<PathBuf>) = (None, None);
    for db in opencode_db_candidates_from(
        &home,
        oc_env.as_deref(),
        xdg_env.as_deref(),
        win_local.as_deref(),
        win_roaming.as_deref(),
    ) {
        roots.opencode_dbs.push((db, false));
    }
    if let Some(hermes_env) = env_path("HERMES_HOME") {
        roots.hermes_dbs.push((hermes_env.join("state.db"), false));
    }
    #[cfg(windows)]
    {
        let local_app =
            env_path("LOCALAPPDATA").unwrap_or_else(|| home.join("AppData").join("Local"));
        roots
            .hermes_dbs
            .push((local_app.join("hermes").join("state.db"), false));
    }
    roots
        .hermes_dbs
        .push((home.join(".hermes").join("state.db"), false));
    if stop_flag.load(Ordering::Acquire) {
        return None;
    }
    if orca_enabled {
        if let Some(orca_dir) = resolve_orca_db_dir(data_dir) {
            if !append_orca_roots_cached(&orca_dir, &mut roots, orca_cache, now, stop_flag) {
                return None;
            }
        }
    }
    roots.claude_roots = dedup_tagged_paths(roots.claude_roots);
    roots.codex_roots = dedup_tagged_paths(roots.codex_roots);
    roots.antigravity_roots = dedup_tagged_paths(roots.antigravity_roots);
    roots.openclaw_roots = dedup_tagged_paths(roots.openclaw_roots);
    roots.mimocode_dbs = dedup_tagged_paths(roots.mimocode_dbs);
    roots.opencode_dbs = dedup_tagged_paths(roots.opencode_dbs);
    roots.hermes_dbs = dedup_tagged_paths(roots.hermes_dbs);
    Some(roots)
}

#[inline(never)]
fn append_orca_roots_cached(
    orca_dir: &Path,
    roots: &mut LocalLogRoots,
    orca_cache: &mut OrcaSqliteCache,
    now: DateTime<Utc>,
    stop_flag: &AtomicBool,
) -> bool {
    if stop_flag.load(Ordering::Acquire) {
        return false;
    }
    if is_unsafe_path(orca_dir) || !orca_dir.is_dir() {
        return true;
    }
    let agy_sessions = orca_dir.join("agy-sessions");
    if !is_unsafe_path(&agy_sessions) && agy_sessions.is_dir() {
        if let Ok(entries) = fs::read_dir(&agy_sessions) {
            for entry in entries.flatten() {
                if stop_flag.load(Ordering::Acquire) {
                    return false;
                }
                let p = entry.path();
                if is_unsafe_path(&p) || !p.is_dir() {
                    continue;
                }
                let brain = p.join("brain");
                if !is_unsafe_path(&brain) && brain.is_dir() {
                    roots.antigravity_roots.push((brain, true));
                }
            }
        }
    }
    let codex_rt = orca_dir.join("codex-runtime-home").join("sessions");
    if !is_unsafe_path(&codex_rt) && codex_rt.is_dir() {
        roots.codex_roots.push((codex_rt, true));
    }
    if stop_flag.load(Ordering::Acquire) {
        return false;
    }
    orca_cache.refresh_domain(orca_dir, now);
    roots.orca_index = orca_cache.hint_index().cloned();
    true
}
