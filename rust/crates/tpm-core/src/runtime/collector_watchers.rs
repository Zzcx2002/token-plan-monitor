#![forbid(unsafe_code)]

//! Recursive `WinDirWatcher` manager for external passive agent log roots on Windows,
//! with polling fallback via `RootScanTierState` metadata signatures on macOS/Unix
//! (`0` new crates).

use std::path::{Path, PathBuf};
#[cfg(windows)]
use std::time::Duration;

use crate::atomic_io::is_unsafe_path;
use crate::metered::readers::norm_path_key;
use crate::schema::metered::MeteredLogReaderConfig;
#[cfg(windows)]
use crate::sys_win::dir_watch::WinDirWatcher;

use super::LocalLogRoots;

/// Persistent set of recursive directory watchers pruned when roots change.
#[derive(Default)]
pub(crate) struct RootWatcherSet {
    #[cfg(windows)]
    watchers: Vec<(String, WinDirWatcher, bool)>,
    fallback_dirty: Vec<String>,
}

impl RootWatcherSet {
    pub(crate) fn new() -> Self {
        Self::default()
    }

    #[cfg(all(test, windows))]
    pub(crate) fn watcher_count(&self) -> usize {
        self.watchers.len()
    }

    #[inline(never)]
    pub(crate) fn sync_and_poll_roots(
        &mut self,
        roots: &LocalLogRoots,
        cfg: &MeteredLogReaderConfig,
    ) {
        let mut desired: Vec<(String, PathBuf)> = Vec::new();
        for (enabled, items) in [
            (cfg.claude_enabled, &roots.claude_roots),
            (cfg.codex_enabled, &roots.codex_roots),
            (cfg.antigravity_enabled, &roots.antigravity_roots),
            (cfg.openclaw_enabled, &roots.openclaw_roots),
        ] {
            if !enabled {
                continue;
            }
            for (p, is_orca) in items {
                let target = collapse_orca_brain(p, *is_orca);
                if is_unsafe_path(&target) || !target.is_dir() {
                    continue;
                }
                let k = norm_path_key(&target);
                if !k.is_empty() && !desired.iter().any(|(ek, _)| ek == &k) {
                    desired.push((k, target));
                }
            }
        }
        self.fallback_dirty.clear();
        let snap_keys: Vec<String> = desired.iter().map(|(k, _)| k.clone()).collect();
        desired.retain(|(k, _)| {
            !snap_keys
                .iter()
                .any(|anc| anc != k && is_same_or_under(k, anc))
        });
        drop(snap_keys);
        #[cfg(windows)]
        {
            let fallback = &mut self.fallback_dirty;
            self.watchers.retain_mut(|(key, watcher, is_dirty)| {
                if !desired.iter().any(|(dk, _)| dk == key) {
                    return false;
                }
                *is_dirty = false;
                for _ in 0..16 {
                    match watcher.poll_dirty() {
                        Ok(true) => *is_dirty = true,
                        Ok(false) => break,
                        Err(_) => {
                            crate::runtime::runtime_log_warn(
                                "collector_readers",
                                "root watcher poll failed",
                            );
                            fallback.push(key.clone());
                            return false;
                        }
                    }
                }
                true
            });
            for (key, dir) in desired {
                if self.watchers.iter().any(|(k, _, _)| k == &key) {
                    continue;
                }
                match WinDirWatcher::watch(&dir, true, Duration::ZERO) {
                    Ok(watcher) => self.watchers.push((key, watcher, true)),
                    Err(_) => {
                        crate::runtime::runtime_log_warn(
                            "collector_readers",
                            "root watcher attach failed",
                        );
                        self.fallback_dirty.push(key);
                    }
                }
            }
        }
        #[cfg(not(windows))]
        {
            // Polling fallback: `RootScanTierState` compares each root's metadata signature
            // every cycle (and scans on cold interval), so unchanged roots stay cold instead
            // of being force-marked dirty on every poll.
            drop(desired);
        }
    }

    pub(crate) fn is_dirty(&self, path_key: &str) -> bool {
        #[cfg(windows)]
        let watched = self
            .watchers
            .iter()
            .any(|(p, _, d)| *d && is_same_or_under(path_key, p));
        #[cfg(not(windows))]
        let watched = false;
        watched
            || self
                .fallback_dirty
                .iter()
                .any(|p| is_same_or_under(path_key, p))
    }

    #[cfg(all(test, windows))]
    pub(crate) fn derive_watch_dirs(
        roots: &LocalLogRoots,
        cfg: &MeteredLogReaderConfig,
    ) -> Vec<PathBuf> {
        let mut s = Self::new();
        s.sync_and_poll_roots(roots, cfg);
        s.watchers
            .into_iter()
            .map(|(k, _, _)| PathBuf::from(k))
            .collect()
    }
}

fn collapse_orca_brain(p: &Path, is_orca: bool) -> PathBuf {
    if is_orca && p.file_name().and_then(|n| n.to_str()) == Some("brain") {
        if let Some(agy_sessions) = p.parent().and_then(Path::parent) {
            if agy_sessions.file_name().and_then(|n| n.to_str()) == Some("agy-sessions") {
                return agy_sessions.to_path_buf();
            }
        }
    }
    p.to_path_buf()
}

pub(crate) fn is_same_or_under(path_key: &str, prefix: &str) -> bool {
    path_key == prefix
        || (path_key.starts_with(prefix) && path_key.as_bytes().get(prefix.len()) == Some(&b'/'))
}
