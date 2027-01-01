#![forbid(unsafe_code)]

//! Passive read-only local agent log and SQLite token readers (7 sources):
//! - JSONL (4): Claude Code, Codex, Antigravity, OpenClaw
//! - Read-only SQLite (3): MiMo Code (`mimocode.db`), OpenCode (`opencode.db`),
//!   Hermes (`state.db`).
//!
//! Strict safety invariants:
//! - All external SQLite DBs open with `SQLITE_OPEN_READ_ONLY | SQLITE_OPEN_URI`
//!   (`file:<path>?mode=ro`) + `PRAGMA query_only = ON` + `PRAGMA busy_timeout`.
//! - Zero `-wal`/`-shm` creation side effects; never reads message/prompt body text.
//! - Rejects symlinks and Windows NTFS junctions via `is_unsafe_path`.

pub mod hermes_reader;
pub mod jsonl_parsers;
pub mod jsonl_reader;
pub mod sqlite_reader;

use std::collections::{BTreeMap, HashMap};
use std::fs;
use std::path::{Path, PathBuf};
use std::time::UNIX_EPOCH;

use chrono::{DateTime, TimeZone, Utc};
use rusqlite::{Connection, OpenFlags};
use serde_json::Value;
use sha2::{Digest, Sha256};

use crate::atomic_io::{is_unsafe_path, is_unsafe_path_tree};
use crate::decimal::optional_decimal_to_str;
use crate::metered::datetime_from_iso;
use crate::metered::pricing::PriceEstimate;
use crate::paths::strip_windows_verbatim_prefix;
use crate::providers::models::datetime_to_iso;
use crate::providers::signing::hex_lower;
use crate::schema::metered::normalize_currency;
use crate::schema::metered_ledger::{
    MeteredLedgerEvent, TokenUsageBreakdown, METERED_LEDGER_VERSION,
};

pub const CLAUDE_LOG_ACCOUNT_ID: &str = "local_claude_log";
pub const CODEX_LOG_ACCOUNT_ID: &str = "local_codex_log";
pub const ANTIGRAVITY_LOG_ACCOUNT_ID: &str = "local_antigravity_log";
pub const MIMOCODE_LOG_ACCOUNT_ID: &str = "local_mimocode_log";
pub const OPENCODE_LOG_ACCOUNT_ID: &str = "local_opencode_log";
pub const HERMES_LOG_ACCOUNT_ID: &str = "local_hermes_log";
pub const OPENCLAW_LOG_ACCOUNT_ID: &str = "local_openclaw_log";
pub const KIMI_LOG_ACCOUNT_ID: &str = "local_kimi_log";
pub const ZCODE_LOG_ACCOUNT_ID: &str = "local_zcode_log";
pub const MINIMAX_LOG_ACCOUNT_ID: &str = "local_minimax_log";
pub const QWEN_LOG_ACCOUNT_ID: &str = "local_qwen_log";
pub const DSH_LOG_ACCOUNT_ID: &str = "local_dsh_log";
pub const GEMINI_LOG_ACCOUNT_ID: &str = "local_gemini_log";
pub const COPILOT_LOG_ACCOUNT_ID: &str = "local_copilot_log";
pub const CLINE_LOG_ACCOUNT_ID: &str = "local_cline_log";
pub const ROO_LOG_ACCOUNT_ID: &str = "local_roo_log";

pub const METERED_RETENTION_DAYS: i64 = 90;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LogSourceSpec {
    pub source_key: &'static str,
    pub account_id: &'static str,
    pub label: &'static str,
    pub short_source_hint: &'static str,
    pub config_flag: &'static str,
    pub brand_icon: &'static str,
    pub reader_kind: &'static str,
}

/// Declarative catalog of all 16 passive local agent token-log sources.
pub const LOG_SOURCES: &[LogSourceSpec] = &[
    LogSourceSpec {
        source_key: "claude_code",
        account_id: CLAUDE_LOG_ACCOUNT_ID,
        label: "Claude Code",
        short_source_hint: "projects/*.jsonl",
        config_flag: "claude_enabled",
        brand_icon: "claude_code",
        reader_kind: "jsonl",
    },
    LogSourceSpec {
        source_key: "codex",
        account_id: CODEX_LOG_ACCOUNT_ID,
        label: "Codex",
        short_source_hint: "sessions/*.jsonl",
        config_flag: "codex_enabled",
        brand_icon: "codex",
        reader_kind: "jsonl",
    },
    LogSourceSpec {
        source_key: "antigravity",
        account_id: ANTIGRAVITY_LOG_ACCOUNT_ID,
        label: "Antigravity",
        short_source_hint: "transcript.jsonl",
        config_flag: "antigravity_enabled",
        brand_icon: "antigravity",
        reader_kind: "jsonl",
    },
    LogSourceSpec {
        source_key: "mimo_code",
        account_id: MIMOCODE_LOG_ACCOUNT_ID,
        label: "MiMo Code",
        short_source_hint: "mimocode.db",
        config_flag: "mimocode_enabled",
        brand_icon: "xiaomi_mimo",
        reader_kind: "sqlite",
    },
    LogSourceSpec {
        source_key: "opencode",
        account_id: OPENCODE_LOG_ACCOUNT_ID,
        label: "OpenCode",
        short_source_hint: "opencode.db",
        config_flag: "opencode_enabled",
        brand_icon: "opencode",
        reader_kind: "sqlite",
    },
    LogSourceSpec {
        source_key: "hermes",
        account_id: HERMES_LOG_ACCOUNT_ID,
        label: "Hermes",
        short_source_hint: "state.db",
        config_flag: "hermes_enabled",
        brand_icon: "hermes",
        reader_kind: "hermes_sqlite",
    },
    LogSourceSpec {
        source_key: "openclaw",
        account_id: OPENCLAW_LOG_ACCOUNT_ID,
        label: "OpenClaw",
        short_source_hint: "sessions/*.jsonl",
        config_flag: "openclaw_enabled",
        brand_icon: "openclaw",
        reader_kind: "jsonl",
    },
    LogSourceSpec {
        source_key: "kimi_code",
        account_id: KIMI_LOG_ACCOUNT_ID,
        label: "Kimi Code",
        short_source_hint: "wire.jsonl",
        config_flag: "kimi_enabled",
        brand_icon: "kimi",
        reader_kind: "jsonl",
    },
    LogSourceSpec {
        source_key: "zcode",
        account_id: ZCODE_LOG_ACCOUNT_ID,
        label: "ZCode",
        short_source_hint: "db.sqlite",
        config_flag: "zcode_enabled",
        brand_icon: "zcode",
        reader_kind: "sqlite",
    },
    LogSourceSpec {
        source_key: "minimax_code",
        account_id: MINIMAX_LOG_ACCOUNT_ID,
        label: "MiniMax Code",
        short_source_hint: "runtime-state.sqlite",
        config_flag: "minimax_enabled",
        brand_icon: "minimax",
        reader_kind: "sqlite",
    },
    LogSourceSpec {
        source_key: "qwen_code",
        account_id: QWEN_LOG_ACCOUNT_ID,
        label: "Qwen Code",
        short_source_hint: "chats/*.jsonl",
        config_flag: "qwen_enabled",
        brand_icon: "qwen",
        reader_kind: "jsonl",
    },
    LogSourceSpec {
        source_key: "dsh",
        account_id: DSH_LOG_ACCOUNT_ID,
        label: "DeepSeek Harness",
        short_source_hint: "session-*.json",
        config_flag: "dsh_enabled",
        brand_icon: "deepseek",
        reader_kind: "json",
    },
    LogSourceSpec {
        source_key: "gemini_cli",
        account_id: GEMINI_LOG_ACCOUNT_ID,
        label: "Gemini CLI",
        short_source_hint: "chats/*.json",
        config_flag: "gemini_enabled",
        brand_icon: "gemini_cli",
        reader_kind: "jsonl",
    },
    LogSourceSpec {
        source_key: "copilot_cli",
        account_id: COPILOT_LOG_ACCOUNT_ID,
        label: "GitHub Copilot CLI",
        short_source_hint: "events.jsonl",
        config_flag: "copilot_enabled",
        brand_icon: "github_copilot",
        reader_kind: "jsonl",
    },
    LogSourceSpec {
        source_key: "cline",
        account_id: CLINE_LOG_ACCOUNT_ID,
        label: "Cline",
        short_source_hint: "ui_messages.json",
        config_flag: "cline_enabled",
        brand_icon: "cline",
        reader_kind: "json",
    },
    LogSourceSpec {
        source_key: "roo_code",
        account_id: ROO_LOG_ACCOUNT_ID,
        label: "Roo Code",
        short_source_hint: "ui_messages.json",
        config_flag: "roo_enabled",
        brand_icon: "roo_code",
        reader_kind: "json",
    },
];

pub fn is_local_log_account_id(account_id: &str) -> bool {
    LOG_SOURCES.iter().any(|s| s.account_id == account_id)
}

pub fn log_source_key_by_account_id(account_id: &str) -> Option<&'static str> {
    LOG_SOURCES
        .iter()
        .find(|s| s.account_id == account_id)
        .map(|s| s.source_key)
}

/// Canonical lowercase forward-slash path key (parity with `orca_sqlite.py::norm_path_key`).
pub fn norm_path_key(path: &Path) -> String {
    strip_windows_verbatim_prefix(&path.to_string_lossy())
        .replace('\\', "/")
        .trim_end_matches('/')
        .to_lowercase()
}

/// Lightweight Orca session/workspace attribution index for log & SQLite readers.
#[derive(Debug, Clone, Default)]
pub struct OrcaHintIndex {
    orca_data_norm: String,
    workspace_norms: Vec<String>,
    by_native_id: HashMap<(String, String), String>,
}

impl OrcaHintIndex {
    pub fn new(
        orca_user_data_dir: Option<&Path>,
        workspace_roots: &[PathBuf],
        native_entries: &[(String, String, String)],
    ) -> Self {
        let orca_data_norm = orca_user_data_dir.map(norm_path_key).unwrap_or_default();
        let workspace_norms = workspace_roots
            .iter()
            .map(|p| norm_path_key(p))
            .filter(|s| !s.is_empty())
            .collect();
        let mut by_native_id = HashMap::new();
        for (agent_id, native_id, orca_sid) in native_entries {
            let clean_nid = native_id.trim();
            if !clean_nid.is_empty() {
                by_native_id.insert(
                    (agent_id.trim().to_string(), clean_nid.to_string()),
                    orca_sid.clone(),
                );
            }
        }
        Self {
            orca_data_norm,
            workspace_norms,
            by_native_id,
        }
    }

    pub fn lookup_by_native_id(&self, agent_id: &str, native_id: &str) -> Option<&str> {
        let clean = native_id.trim();
        if clean.is_empty() {
            return None;
        }
        if let Some(found) = self
            .by_native_id
            .get(&(agent_id.to_string(), clean.to_string()))
        {
            return Some(found.as_str());
        }
        if clean.len() < 8 {
            return None;
        }
        let clean_hex = is_hex_uuid(clean);
        for ((s_agent, s_nid), orca_sid) in &self.by_native_id {
            if s_agent != agent_id || s_nid.len() < 8 {
                continue;
            }
            let (shorter, longer) = if clean.len() <= s_nid.len() {
                (clean, s_nid.as_str())
            } else {
                (s_nid.as_str(), clean)
            };
            if !longer.starts_with(shorter) {
                continue;
            }
            let next_delim = longer
                .strip_prefix(shorter)
                .and_then(|rest| rest.chars().next())
                .is_some_and(|c| matches!(c, '-' | '_' | ':'));
            if (clean_hex && is_hex_uuid(s_nid)) || next_delim {
                return Some(orca_sid.as_str());
            }
        }
        None
    }

    pub fn is_orca_managed_path(&self, path: &Path) -> bool {
        let norm = norm_path_key(path);
        if norm.is_empty() {
            return false;
        }
        if !self.orca_data_norm.is_empty()
            && (norm == self.orca_data_norm
                || norm
                    .strip_prefix(&self.orca_data_norm)
                    .is_some_and(|r| r.starts_with('/')))
        {
            return true;
        }
        if norm.contains("/.orca/")
            || norm.ends_with("/.orca")
            || norm.contains("/orca/workspaces/")
            || norm.contains("-orca-workspaces-")
        {
            return true;
        }
        self.workspace_norms
            .iter()
            .any(|ws| norm == *ws || norm.strip_prefix(ws).is_some_and(|r| r.starts_with('/')))
    }
}

fn is_hex_uuid(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_hexdigit() || b == b'-')
}

/// SHA-256 hex digest of a raw JSONL line (matches Python `content_fingerprint`).
pub fn content_fingerprint(line: &str) -> String {
    let digest = Sha256::digest(line.as_bytes());
    hex_lower(&digest)
}

/// First `hex_chars` lowercase hex characters of SHA-256 of `input`.
pub fn sha256_hex_prefix(input: &str, hex_chars: usize) -> String {
    let digest = Sha256::digest(input.as_bytes());
    hex_lower(&digest).chars().take(hex_chars).collect()
}

/// Coerce a JSON integer field to a non-negative `i64` (rejects bools, floats, negatives).
pub fn non_neg(value: Option<&Value>) -> i64 {
    match value {
        Some(Value::Number(n)) => n.as_i64().filter(|&v| v >= 0).unwrap_or(0),
        _ => 0,
    }
}

/// Parse an ISO-8601 or epoch (seconds / milliseconds) timestamp from a log record.
pub fn parse_log_timestamp(raw: Option<&Value>, fallback_ts: DateTime<Utc>) -> DateTime<Utc> {
    match raw {
        Some(Value::Number(n)) => {
            if let Some(mut val) = n.as_f64() {
                if val.is_finite() {
                    if val > 1e12 {
                        val /= 1000.0;
                    }
                    if val > 0.0 {
                        let secs = val.trunc() as i64;
                        let nanos =
                            ((val.fract() * 1_000_000_000.0).round() as u32).min(999_999_999);
                        if let Some(dt) = Utc.timestamp_opt(secs, nanos).single() {
                            return dt;
                        }
                    }
                }
            }
            fallback_ts
        }
        Some(Value::String(s)) => {
            let trimmed = s.trim();
            if !trimmed.is_empty() {
                if let Some(parsed) = datetime_from_iso(trimmed) {
                    return parsed;
                }
            }
            fallback_ts
        }
        _ => fallback_ts,
    }
}

/// Construct a normalized `MeteredLedgerEvent` matching Python `MeteredLedgerEvent.__post_init__`.
#[allow(clippy::too_many_arguments)]
pub fn build_local_log_event(
    event_id: String,
    timestamp: DateTime<Utc>,
    account_id: &str,
    provider: &str,
    model: &str,
    usage: TokenUsageBreakdown,
    estimate: &PriceEstimate,
    request_id: Option<&str>,
    host: Option<&str>,
) -> MeteredLedgerEvent {
    let clean_model: String = {
        let trimmed = model.trim();
        let chosen = if trimmed.is_empty() {
            "unknown"
        } else {
            trimmed
        };
        chosen.chars().take(120).collect()
    };
    let clean_rid = request_id
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(|s| s.chars().take(128).collect());
    let clean_host = host
        .map(|s| s.trim().to_ascii_lowercase())
        .filter(|s| !s.is_empty())
        .map(|s| s.chars().take(32).collect());

    MeteredLedgerEvent {
        v: METERED_LEDGER_VERSION,
        id: event_id,
        t: datetime_to_iso(timestamp),
        account_id: account_id.to_string(),
        provider: provider.to_string(),
        model: clean_model,
        usage,
        estimated_cost: optional_decimal_to_str(estimate.cost),
        cache_saved_cost: optional_decimal_to_str(estimate.cache_saved),
        currency: normalize_currency(Some(&estimate.currency), "CNY"),
        pricing_rule_id: estimate.rule_id.clone(),
        status_code: 200,
        latency_ms: 0,
        source: "local_log".to_string(),
        rid: clean_rid,
        host: clean_host,
        extra: BTreeMap::new(),
    }
}

/// Return `(mtime_ns, size)` of a regular non-symlink file, or `(0, 0)` on error.
pub fn file_mtime_ns_and_size(path: &Path) -> Option<(i64, u64)> {
    if is_unsafe_path(path) {
        return None;
    }
    let meta = fs::symlink_metadata(path).ok()?;
    if !meta.is_file() {
        return None;
    }
    let mtime_ns = meta
        .modified()
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .and_then(|d| i64::try_from(d.as_nanos()).ok())
        .unwrap_or(0);
    Some((mtime_ns, meta.len()))
}

/// Return dual-file `(db_mtime_ns, db_size, wal_mtime_ns, wal_size)` without opening SQLite.
pub fn sqlite_mtime_signature(db_path: &Path) -> (i64, u64, i64, u64) {
    let Some((db_mtime, db_size)) = file_mtime_ns_and_size(db_path) else {
        return (0, 0, 0, 0);
    };
    let wal_path = companion_sqlite_path(db_path, "-wal");
    let (wal_mtime, wal_size) = file_mtime_ns_and_size(&wal_path).unwrap_or((0, 0));
    (db_mtime, db_size, wal_mtime, wal_size)
}

pub fn companion_sqlite_path(db_path: &Path, suffix: &str) -> PathBuf {
    let mut os = db_path.as_os_str().to_os_string();
    os.push(suffix);
    PathBuf::from(os)
}

/// Encode a filesystem path into a SQLite `file:<path>?mode=ro` URI.
pub fn sqlite_readonly_uri(db_path: &Path) -> Option<String> {
    let canonical = fs::canonicalize(db_path).ok()?;
    let stripped = strip_windows_verbatim_prefix(&canonical.to_string_lossy());
    let forward = stripped.replace('\\', "/");
    let mut encoded = String::with_capacity(forward.len() + 24);
    if forward.starts_with("//") {
        encoded.push_str("file:");
    } else if forward.starts_with('/') {
        encoded.push_str("file://");
    } else {
        encoded.push_str("file:///");
    }
    for ch in forward.chars() {
        match ch {
            '%' => encoded.push_str("%25"),
            '?' => encoded.push_str("%3F"),
            '#' => encoded.push_str("%23"),
            ' ' => encoded.push_str("%20"),
            other => encoded.push(other),
        }
    }
    encoded.push_str("?mode=ro");
    Some(encoded)
}

pub const SQLITE_RO_BUSY_TIMEOUT_MS: u32 = 250;

pub const fn sqlite_ro_open_flags() -> OpenFlags {
    OpenFlags::SQLITE_OPEN_READ_ONLY
        .union(OpenFlags::SQLITE_OPEN_URI)
        .union(OpenFlags::SQLITE_OPEN_NO_MUTEX)
}

/// Open an external SQLite database strictly read-only
/// (`SQLITE_OPEN_READ_ONLY | SQLITE_OPEN_URI | SQLITE_OPEN_NO_MUTEX`,
/// `file:<path>?mode=ro`, `PRAGMA query_only = ON`, `PRAGMA busy_timeout <= 250`).
/// Rejects symlinks / NTFS junctions on ancestor dirs, db, `-wal`, and `-shm` files.
pub fn open_sqlite_readonly(db_path: &Path, timeout_ms: u32) -> Option<Connection> {
    let wal_path = companion_sqlite_path(db_path, "-wal");
    let shm_path = companion_sqlite_path(db_path, "-shm");
    if is_unsafe_path_tree(db_path)
        || is_unsafe_path_tree(&wal_path)
        || is_unsafe_path_tree(&shm_path)
    {
        return None;
    }
    let meta = fs::symlink_metadata(db_path).ok()?;
    if !meta.is_file() {
        return None;
    }
    let uri = sqlite_readonly_uri(db_path)?;
    let conn = Connection::open_with_flags(uri, sqlite_ro_open_flags()).ok()?;
    let busy = timeout_ms.clamp(50, SQLITE_RO_BUSY_TIMEOUT_MS);
    if conn
        .execute_batch(&format!(
            "PRAGMA query_only = ON; PRAGMA busy_timeout = {busy};"
        ))
        .is_err()
    {
        return None;
    }
    Some(conn)
}
