#![forbid(unsafe_code)]

//! Zero-dependency DeepSeek Harness (`dsh`) plain JSON watcher.
//!
//! Reads ONLY `<dsh_home>/storages/session_projcache/sessions/session-*.json`
//! (defers `.zstd` compressed logs to preserve `D-42` binary budget).
//! Strictly deserializes ONLY whitelisted structural/numeric keys; text-bearing keys
//! (`turnOutline`, `title*`, `systemSections`, `todos`) are ignored by serde without allocation.
//! Strictly NEVER touches `.credentials.yaml` or `settings.yaml.imported`.

use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};

use chrono::{DateTime, Utc};
use serde::Deserialize;

use crate::agent::log_watchers::cursors::{
    file_sig_if_safe, is_fresh_within, make_3cat_ledger_event, read_file_text_bounded,
    sql_epoch_to_utc, workspace_leaf, MAX_TAIL_READ_BYTES, WATCHER_ACTIVE_LOOKBACK_SECS,
    WATCHER_COMPLETED_TTL_SECS,
};
use crate::agent::models::AgentSession;
use crate::atomic_io::is_unsafe_path;
use crate::metered::readers::{sha256_hex_prefix, DSH_LOG_ACCOUNT_ID};
use crate::schema::metered_ledger::MeteredLedgerEvent;

#[derive(Debug, Default, Deserialize)]
struct DshProjCacheFile {
    #[serde(default)]
    identity: DshIdentity,
    #[serde(default)]
    rows: DshRows,
}

#[derive(Debug, Default, Deserialize)]
#[serde(rename_all = "camelCase")]
struct DshIdentity {
    #[serde(default)]
    created_at: Option<i64>,
    #[serde(default)]
    cwd: Option<String>,
}

#[derive(Debug, Default, Deserialize)]
#[serde(rename_all = "camelCase")]
struct DshRows {
    #[serde(default)]
    turn_boundary: Option<DshValWrap<DshTurnBoundaryVal>>,
    #[serde(default)]
    approval_state: Option<DshValWrap<DshApprovalStateVal>>,
    #[serde(default)]
    user_questions: Option<DshValWrap<DshUserQuestionsVal>>,
    #[serde(default)]
    session_stats: Option<DshValWrap<DshSessionStatsVal>>,
    #[serde(default)]
    time_context: Option<DshValWrap<DshTimeContextVal>>,
    #[serde(default)]
    working_directory: Option<DshValWrap<String>>,
    #[serde(default)]
    model_selection: Option<DshValWrap<DshModelSelectionVal>>,
    #[serde(default)]
    compaction_answered_route: Option<DshValWrap<DshRouteVal>>,
    #[serde(default)]
    token_usage: Option<DshValWrap<DshTokenUsageVal>>,
}

#[derive(Debug, Default, Deserialize)]
struct DshValWrap<T> {
    val: Option<T>,
}

#[derive(Debug, Default, Deserialize)]
#[serde(rename_all = "camelCase")]
struct DshTurnBoundaryVal {
    #[serde(default)]
    open_turn_start_seq: Option<i64>,
}

#[derive(Debug, Default, Deserialize)]
#[serde(rename_all = "camelCase")]
struct DshApprovalStateVal {
    #[serde(default)]
    turn_open: Option<bool>,
}

#[derive(Debug, Default, Deserialize)]
struct DshUserQuestionsVal {
    #[serde(default)]
    questions: Option<DshQuestionsBucket>,
}

#[derive(Debug, Default, Deserialize)]
struct DshQuestionsBucket {
    #[serde(default)]
    active: Vec<serde::de::IgnoredAny>,
}

#[derive(Debug, Default, Deserialize)]
#[serde(rename_all = "camelCase")]
struct DshSessionStatsVal {
    #[serde(default)]
    open_step: Option<bool>,
    #[serde(default)]
    pending_calls: Option<i64>,
}

#[derive(Debug, Default, Deserialize)]
#[serde(rename_all = "camelCase")]
struct DshTimeContextVal {
    #[serde(default)]
    last_message_time: Option<i64>,
}

#[derive(Debug, Default, Deserialize)]
#[serde(rename_all = "camelCase")]
struct DshModelSelectionVal {
    #[serde(default)]
    last_used: Option<DshRouteVal>,
}

#[derive(Debug, Default, Deserialize)]
struct DshRouteVal {
    #[serde(default)]
    model: Option<String>,
}

#[derive(Debug, Default, Deserialize)]
struct DshTokenUsageVal {
    #[serde(default)]
    totals: Option<DshTokenTotals>,
}

/// Strictly whitelist D-28 3-category token counters; any 4th upstream key is discarded.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "camelCase")]
struct DshTokenTotals {
    #[serde(default)]
    uncached_input_tokens: i64,
    #[serde(default)]
    output_tokens: i64,
    #[serde(default)]
    cache_read_tokens: i64,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
struct DshWatermark {
    uncached_input: i64,
    output: i64,
    cache_read: i64,
}

#[derive(Debug, Default)]
pub struct DshWatcherState {
    file_sigs: BTreeMap<PathBuf, (i64, u64)>,
    watermarks: BTreeMap<String, DshWatermark>,
    cached_sessions: BTreeMap<String, AgentSession>,
}

impl DshWatcherState {
    pub fn load_watermarks_value(&mut self, val: &serde_json::Value) {
        let Some(obj) = val.as_object() else {
            return;
        };
        for (uuid, entry) in obj {
            let Some(m) = entry.as_object() else {
                continue;
            };
            let get = |k: &str| {
                m.get(k)
                    .and_then(serde_json::Value::as_i64)
                    .unwrap_or(0)
                    .max(0)
            };
            self.watermarks.insert(
                uuid.clone(),
                DshWatermark {
                    uncached_input: get("uncached_input"),
                    output: get("output"),
                    cache_read: get("cache_read"),
                },
            );
        }
    }

    pub fn load_watermarks_map(&mut self, map: &BTreeMap<String, serde_json::Value>) {
        for (uuid, entry) in map {
            let Some(m) = entry.as_object() else {
                continue;
            };
            let get = |k: &str| {
                m.get(k)
                    .and_then(serde_json::Value::as_i64)
                    .unwrap_or(0)
                    .max(0)
            };
            self.watermarks.insert(
                uuid.clone(),
                DshWatermark {
                    uncached_input: get("uncached_input"),
                    output: get("output"),
                    cache_read: get("cache_read"),
                },
            );
        }
    }

    pub fn dump_watermarks(&self) -> BTreeMap<String, serde_json::Value> {
        self.watermarks
            .iter()
            .map(|(uuid, w)| {
                (
                    uuid.clone(),
                    serde_json::json!({
                        "uncached_input": w.uncached_input,
                        "output": w.output,
                        "cache_read": w.cache_read,
                    }),
                )
            })
            .collect()
    }

    pub fn poll(
        &mut self,
        dsh_home: &Path,
        now: DateTime<Utc>,
    ) -> (Vec<AgentSession>, Vec<MeteredLedgerEvent>) {
        let dir = dsh_home
            .join("storages")
            .join("session_projcache")
            .join("sessions");
        if is_unsafe_path(dsh_home) || is_unsafe_path(&dir) || !dir.is_dir() {
            self.cached_sessions.clear();
            return (Vec::new(), Vec::new());
        }
        let Ok(entries) = fs::read_dir(&dir) else {
            return (self.cached_sessions.values().cloned().collect(), Vec::new());
        };
        let mut events = Vec::new();
        let mut live_ids = std::collections::HashSet::new();
        let mut live_paths = std::collections::HashSet::new();
        for entry in entries.flatten() {
            let fname = entry.file_name().to_string_lossy().to_string();
            // Strictly accept plain `session-*.json` only; defer `.zstd`.
            let Some(uuid) = fname
                .strip_prefix("session-")
                .and_then(|s| s.strip_suffix(".json"))
            else {
                continue;
            };
            if uuid.is_empty() {
                continue;
            }
            live_ids.insert(uuid.to_string());
            let path = entry.path();
            live_paths.insert(path.clone());
            let Some(sig) = file_sig_if_safe(&path) else {
                self.cached_sessions.remove(uuid);
                continue;
            };
            if self.file_sigs.get(&path) == Some(&sig) {
                continue;
            }
            let Some(text) = read_file_text_bounded(&path, MAX_TAIL_READ_BYTES) else {
                continue;
            };
            let Ok(parsed) = serde_json::from_str::<DshProjCacheFile>(&text) else {
                self.file_sigs.insert(path, sig);
                continue;
            };
            self.file_sigs.insert(path, sig);
            self.ingest_session(uuid, &parsed, now, &mut events);
        }
        self.cached_sessions.retain(|k, _| live_ids.contains(k));
        self.file_sigs.retain(|p, _| live_paths.contains(p));
        if self.watermarks.len() > crate::agent::log_watchers::watcher_common::WATCHER_SEEN_CAP {
            self.watermarks.retain(|k, _| live_ids.contains(k));
            while self.watermarks.len()
                > crate::agent::log_watchers::watcher_common::WATCHER_SEEN_CAP
            {
                if let Some(first) = self.watermarks.keys().next().cloned() {
                    self.watermarks.remove(&first);
                } else {
                    break;
                }
            }
        }
        let sessions = self
            .cached_sessions
            .values()
            .filter(|s| {
                let ttl = if s.phase == "completed" {
                    WATCHER_COMPLETED_TTL_SECS
                } else {
                    WATCHER_ACTIVE_LOOKBACK_SECS
                };
                s.phase == "waiting_approval" || is_fresh_within(now, s.updated_at, ttl)
            })
            .cloned()
            .collect();
        (sessions, events)
    }

    fn ingest_session(
        &mut self,
        uuid: &str,
        doc: &DshProjCacheFile,
        now: DateTime<Utc>,
        events: &mut Vec<MeteredLedgerEvent>,
    ) {
        let model = doc
            .rows
            .model_selection
            .as_ref()
            .and_then(|w| w.val.as_ref())
            .and_then(|m| m.last_used.as_ref())
            .and_then(|r| r.model.as_deref())
            .or_else(|| {
                doc.rows
                    .compaction_answered_route
                    .as_ref()
                    .and_then(|w| w.val.as_ref())
                    .and_then(|r| r.model.as_deref())
            })
            .unwrap_or("deepseek");

        let updated_at = doc
            .rows
            .time_context
            .as_ref()
            .and_then(|w| w.val.as_ref())
            .and_then(|t| t.last_message_time)
            .and_then(sql_epoch_to_utc)
            .unwrap_or(now);
        let started_at = doc.identity.created_at.and_then(sql_epoch_to_utc);

        if let Some(totals) = doc
            .rows
            .token_usage
            .as_ref()
            .and_then(|w| w.val.as_ref())
            .and_then(|t| t.totals)
        {
            self.apply_token_watermark(uuid, model, totals, updated_at, events);
        }

        let has_active_question = doc
            .rows
            .user_questions
            .as_ref()
            .and_then(|w| w.val.as_ref())
            .and_then(|u| u.questions.as_ref())
            .is_some_and(|q| !q.active.is_empty());
        let stats = doc.rows.session_stats.as_ref().and_then(|w| w.val.as_ref());
        let open_step = stats.and_then(|s| s.open_step).unwrap_or(false);
        let pending_calls = stats.and_then(|s| s.pending_calls).unwrap_or(0);
        let turn_open = doc
            .rows
            .approval_state
            .as_ref()
            .and_then(|w| w.val.as_ref())
            .and_then(|a| a.turn_open)
            .unwrap_or(false);
        let has_open_turn_seq = doc
            .rows
            .turn_boundary
            .as_ref()
            .and_then(|w| w.val.as_ref())
            .is_some_and(|tb| tb.open_turn_start_seq.is_some());

        let (phase, detail) = if has_active_question {
            ("waiting_approval", "等待回答问题")
        } else if (open_step || pending_calls > 0 || turn_open || has_open_turn_seq)
            && is_fresh_within(now, updated_at, WATCHER_ACTIVE_LOOKBACK_SECS)
        {
            ("running", "运行中")
        } else if is_fresh_within(now, updated_at, WATCHER_COMPLETED_TTL_SECS) {
            ("completed", "回合已完成")
        } else {
            self.cached_sessions.remove(uuid);
            return;
        };

        let cwd = doc
            .rows
            .working_directory
            .as_ref()
            .and_then(|w| w.val.as_deref())
            .or(doc.identity.cwd.as_deref())
            .unwrap_or("");
        if let Ok(sess) = AgentSession::try_new(
            "dsh",
            "DeepSeek Harness",
            phase,
            "session_log",
            format!("log:dsh:{uuid}"),
            detail,
            started_at,
            updated_at,
            None,
            false,
            None,
            None,
            "",
            "",
            workspace_leaf(cwd),
            None,
            None,
        ) {
            self.cached_sessions.insert(uuid.to_string(), sess);
        }
    }

    /// Monotonic cumulative watermark per session UUID.
    /// Resets baseline without emitting delta when any counter regresses.
    fn apply_token_watermark(
        &mut self,
        uuid: &str,
        model: &str,
        totals: DshTokenTotals,
        ts: DateTime<Utc>,
        events: &mut Vec<MeteredLedgerEvent>,
    ) {
        let cur = DshWatermark {
            uncached_input: totals.uncached_input_tokens.max(0),
            output: totals.output_tokens.max(0),
            cache_read: totals.cache_read_tokens.max(0),
        };
        let prev = self.watermarks.get(uuid).copied().unwrap_or_default();
        if cur.uncached_input < prev.uncached_input
            || cur.output < prev.output
            || cur.cache_read < prev.cache_read
        {
            self.watermarks.insert(uuid.to_string(), cur);
            return;
        }
        let d_in = cur.uncached_input - prev.uncached_input;
        let d_out = cur.output - prev.output;
        let d_cr = cur.cache_read - prev.cache_read;
        self.watermarks.insert(uuid.to_string(), cur);
        if d_in == 0 && d_out == 0 && d_cr == 0 {
            return;
        }
        let seed = format!(
            "{uuid}:{}:{}:{}",
            cur.uncached_input, cur.output, cur.cache_read
        );
        let eid = format!("dsh-{}", sha256_hex_prefix(&seed, 24));
        if let Some(ev) = make_3cat_ledger_event(
            eid,
            ts,
            DSH_LOG_ACCOUNT_ID,
            model,
            d_in,
            d_out,
            d_cr,
            0,
            None,
        ) {
            events.push(ev);
        }
    }
}
