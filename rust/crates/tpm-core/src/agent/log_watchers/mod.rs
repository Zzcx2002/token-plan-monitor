#![forbid(unsafe_code)]

//! Read-only, zero-thread, zero-timer local log and SQLite WAL watchers for
//! Stage 1A (`Kimi Code`, `ZCode`, `MiniMax Code`, `Qwen Code`, `dsh`) and
//! Stage 1B (`Gemini CLI`, `GitHub Copilot CLI`, process-free `Cline` & `Roo Code`).

pub mod cursors;
pub mod dsh;
pub mod kimi;
pub mod minimax;
pub mod stage1b;
pub mod vscode_ext;
pub(crate) mod watcher_common;
pub mod zcode;

#[cfg(test)]
mod tests;
#[cfg(test)]
mod tests_bounds;
#[cfg(test)]
mod tests_privacy;

use std::collections::HashSet;
use std::path::PathBuf;

use chrono::{DateTime, Utc};

use crate::agent::models::AgentSession;
use crate::schema::metered_ledger::MeteredLedgerEvent;

pub use cursors::{
    SqlitePollOpen, SqliteRoPollCursor, TailCursor, MAX_TAIL_LINE_BYTES, MAX_TAIL_READ_BYTES,
    SQLITE_RO_BUSY_TIMEOUT_MS,
};
pub use dsh::DshWatcherState;
pub use kimi::KimiWatcherState;
pub use minimax::MiniMaxWatcherState;
pub use stage1b::{CopilotWatcherState, GeminiWatcherState, QwenWatcherState};
pub use vscode_ext::{VscodeExtTaskWatcher, CLINE_ROO_POLL_INTERVAL_SECS};
pub use zcode::ZCodeWatcherState;

/// Configurable host roots enabling deterministic isolated `tempdir` testing.
#[derive(Debug, Clone, Default)]
pub struct LogWatcherRoots {
    pub kimi_home: Option<PathBuf>,
    pub zcode_home: Option<PathBuf>,
    pub minimax_home: Option<PathBuf>,
    pub qwen_home: Option<PathBuf>,
    pub dsh_home: Option<PathBuf>,
    pub gemini_home: Option<PathBuf>,
    pub copilot_home: Option<PathBuf>,
    pub cline_storage: Option<PathBuf>,
    pub roo_storage: Option<PathBuf>,
}

fn env_dir(name: &str) -> Option<PathBuf> {
    let raw = std::env::var_os(name)?;
    let s = raw.to_string_lossy();
    let trimmed = s.trim();
    (!trimmed.is_empty()).then(|| PathBuf::from(trimmed))
}

impl LogWatcherRoots {
    /// Resolve default host directories with env overrides (never opens files).
    pub fn default_for_host() -> Self {
        let Some(home) = env_dir("USERPROFILE").or_else(|| env_dir("HOME")) else {
            return Self::default();
        };
        #[cfg(windows)]
        let vscode_global = env_dir("APPDATA")
            .unwrap_or_else(|| home.join("AppData").join("Roaming"))
            .join("Code")
            .join("User")
            .join("globalStorage");
        #[cfg(target_os = "macos")]
        let vscode_global = home
            .join("Library")
            .join("Application Support")
            .join("Code")
            .join("User")
            .join("globalStorage");
        #[cfg(not(any(windows, target_os = "macos")))]
        let vscode_global = env_dir("XDG_CONFIG_HOME")
            .unwrap_or_else(|| home.join(".config"))
            .join("Code")
            .join("User")
            .join("globalStorage");

        Self {
            kimi_home: Some(env_dir("KIMI_CODE_HOME").unwrap_or_else(|| home.join(".kimi-code"))),
            zcode_home: Some(env_dir("ZCODE_DATA_BASE_DIR").unwrap_or_else(|| home.join(".zcode"))),
            minimax_home: Some(
                env_dir("MINIMAX_DATA_DIR")
                    .or_else(|| env_dir("MAVIS_DATA_DIR"))
                    .unwrap_or_else(|| home.join(".minimax")),
            ),
            qwen_home: Some(env_dir("QWEN_HOME").unwrap_or_else(|| home.join(".qwen"))),
            dsh_home: Some(env_dir("DSH_HOME").unwrap_or_else(|| home.join(".dsh"))),
            gemini_home: Some(env_dir("GEMINI_CLI_HOME").unwrap_or_else(|| home.join(".gemini"))),
            copilot_home: Some(env_dir("COPILOT_HOME").unwrap_or_else(|| home.join(".copilot"))),
            cline_storage: Some(vscode_global.join("saoudrizwan.claude-dev")),
            roo_storage: Some(vscode_global.join("rooveterinaryinc.roo-cline")),
        }
    }
}

/// Output emitted by one non-blocking poll cycle across all enabled watchers.
#[derive(Debug, Default)]
pub struct LogWatcherOutput {
    pub sessions: Vec<AgentSession>,
    pub token_events: Vec<MeteredLedgerEvent>,
}

/// Stateful coordinator owning per-watcher incremental cursors (`0` threads, `0` timers).
#[derive(Debug)]
pub struct LogWatcherState {
    pub kimi: KimiWatcherState,
    pub zcode: ZCodeWatcherState,
    pub minimax: MiniMaxWatcherState,
    pub qwen: QwenWatcherState,
    pub dsh: DshWatcherState,
    pub gemini: GeminiWatcherState,
    pub copilot: CopilotWatcherState,
    pub cline: VscodeExtTaskWatcher,
    pub roo: VscodeExtTaskWatcher,
}

impl Default for LogWatcherState {
    fn default() -> Self {
        Self::new()
    }
}

impl LogWatcherState {
    pub fn new() -> Self {
        Self {
            kimi: KimiWatcherState::default(),
            zcode: ZCodeWatcherState::default(),
            minimax: MiniMaxWatcherState::default(),
            qwen: QwenWatcherState::default(),
            dsh: DshWatcherState::default(),
            gemini: GeminiWatcherState::default(),
            copilot: CopilotWatcherState::default(),
            cline: VscodeExtTaskWatcher::cline(),
            roo: VscodeExtTaskWatcher::roo_code(),
        }
    }

    pub fn load_dsh_watermarks_map(
        &mut self,
        map: &std::collections::BTreeMap<String, serde_json::Value>,
    ) {
        self.dsh.load_watermarks_map(map);
    }

    pub fn dump_dsh_watermarks(&self) -> std::collections::BTreeMap<String, serde_json::Value> {
        self.dsh.dump_watermarks()
    }

    pub fn poll(
        &mut self,
        roots: &LogWatcherRoots,
        enabled_agents: &[String],
        alive_pids: Option<&HashSet<u32>>,
        now: DateTime<Utc>,
    ) -> LogWatcherOutput {
        let is_on = |id: &str| enabled_agents.is_empty() || enabled_agents.iter().any(|x| x == id);
        let mut out = LogWatcherOutput::default();
        let mut push = |(s, e): (Vec<AgentSession>, Vec<MeteredLedgerEvent>)| {
            out.sessions.extend(s);
            out.token_events.extend(e);
        };
        if is_on("kimi_code") {
            if let Some(ref p) = roots.kimi_home {
                push(self.kimi.poll(p, alive_pids, now));
            }
        }
        if is_on("zcode") {
            if let Some(ref p) = roots.zcode_home {
                push(self.zcode.poll(p, now));
            }
        }
        if is_on("minimax_code") {
            if let Some(ref p) = roots.minimax_home {
                push(self.minimax.poll(p, now));
            }
        }
        if is_on("qwen_code") {
            if let Some(ref p) = roots.qwen_home {
                push(self.qwen.poll(p, now));
            }
        }
        if is_on("dsh") {
            if let Some(ref p) = roots.dsh_home {
                push(self.dsh.poll(p, now));
            }
        }
        if is_on("gemini_cli") {
            if let Some(ref p) = roots.gemini_home {
                push(self.gemini.poll(p, now));
            }
        }
        if is_on("copilot_cli") {
            if let Some(ref p) = roots.copilot_home {
                push(self.copilot.poll(p, now));
            }
        }
        if is_on("cline") {
            if let Some(ref p) = roots.cline_storage {
                push(self.cline.poll(p, now));
            }
        }
        if is_on("roo_code") {
            if let Some(ref p) = roots.roo_storage {
                push(self.roo.poll(p, now));
            }
        }
        out
    }
}
