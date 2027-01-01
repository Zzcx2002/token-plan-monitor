#![forbid(unsafe_code)]

pub mod compact;
pub mod install;
mod install_rollback;
pub mod parsers;

#[cfg(test)]
mod install_tests;

use std::fs;
use std::io::{self, IsTerminal, Write};
use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use chrono::Utc;
use serde::Serialize;
use serde_json::Value;

use crate::atomic_io::{atomic_write_bytes, is_unsafe_path, with_external_config_lock};
use crate::error::CoreResult;
use crate::paths::{data_directory, sha256_prefix12};

pub use compact::{compact_or_bound_str, read_bounded_stdin_from, MAX_HOOK_STDIN_BYTES};
pub use parsers::{
    parse_antigravity_hook, parse_claude_hook, parse_codex_hook, parse_copilot_hook,
    parse_gemini_hook, parse_qwen_hook, ParsedHookEvent,
};

pub const HOOK_SCHEMA_VERSION: u32 = 1;
pub const MAX_STATE_FILE_BYTES: u64 = 4096;
const HOOK_LOCK_TIMEOUT: Duration = Duration::from_millis(2500);
const HOOK_ALIVE_PID_MAX_TTL_SECS: u64 = 7200;

#[derive(Serialize)]
struct HookStateDoc<'a> {
    schema_version: u32,
    agent_id: &'a str,
    session_id: &'a str,
    phase: &'a str,
    source: &'a str,
    detail: &'a str,
    pid: Option<u32>,
    started_at: Option<String>,
    updated_at: String,
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    is_subagent: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    parent_session_id: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    subagent_id: Option<&'a str>,
    #[serde(skip_serializing_if = "str::is_empty")]
    subagent_type: &'a str,
}

/// Lossily convert OS command-line arguments to UTF-8 strings without panicking on non-UTF-8 inputs.
pub fn lossy_os_args<I>(args: I) -> Vec<String>
where
    I: IntoIterator<Item = std::ffi::OsString>,
{
    args.into_iter()
        .map(|a| a.to_string_lossy().into_owned())
        .collect()
}

/// RAII guard guaranteeing JSON-hook agents emit pure `{}\n` even on unwind (`panic=unwind`).
pub(crate) struct JsonStdoutGuard<'a, W: Write> {
    out: &'a mut W,
    pub(crate) needs_json_stdout: bool,
    emitted: bool,
}

impl<'a, W: Write> JsonStdoutGuard<'a, W> {
    pub(crate) fn new(out: &'a mut W, needs_json_stdout: bool) -> Self {
        Self {
            out,
            needs_json_stdout,
            emitted: false,
        }
    }

    pub(crate) fn emit_now(&mut self) {
        if self.needs_json_stdout && !self.emitted {
            let _ = self.out.write_all(b"{}\n");
            let _ = self.out.flush();
            self.emitted = true;
        }
    }
}

impl<W: Write> Drop for JsonStdoutGuard<'_, W> {
    fn drop(&mut self) {
        self.emit_now();
    }
}

/// Fast zero-GUI `agent-hook` CLI dispatcher compatible with Python `agent/hook_cli.py`.
///
/// Guarantees: panic-free core logic (no `catch_unwind` under `panic=abort` release-win;
/// `tpm-ffi` wraps this entry in `ffi_catch_unwind`), exits `0`, and emits pure `{}\n` to
/// stdout for all JSON-hook agents (zero diagnostics mixed into stdout).
pub fn run_hook_cli(args: &[String], stdin_override: Option<&str>) -> i32 {
    run_hook_cli_with_writer(args, stdin_override, &mut io::stdout())
}

/// Testable zero-GUI `agent-hook` dispatcher writing stdout bytes to `out`.
pub fn run_hook_cli_with_writer<W: Write>(
    args: &[String],
    stdin_override: Option<&str>,
    out: &mut W,
) -> i32 {
    let mut guard = JsonStdoutGuard::new(out, argv_needs_json_stdout(args));
    let _ = run_hook_cli_inner(args, stdin_override, &mut guard.needs_json_stdout);
    guard.emit_now();
    0
}

fn run_hook_cli_inner(
    args: &[String],
    stdin_override: Option<&str>,
    needs_json_stdout: &mut bool,
) -> CoreResult<()> {
    let mut agent_raw = String::from("claude_code");
    let mut event_override = String::new();
    let mut phase_override = String::new();
    let mut session_override = String::new();
    let mut detail_override = String::new();
    let mut pid_opt: Option<u32> = None;
    let mut data_dir_override = String::new();
    let mut source = String::from("hook");
    let mut is_subagent = false;
    let mut parent_session = String::new();
    let mut subagent_type = String::new();
    let mut extra: Vec<String> = Vec::new();

    let mut i = 0usize;
    while i < args.len() {
        let arg = &args[i];
        let take_val = |idx: &mut usize| -> Option<String> {
            if let Some((_, v)) = args[*idx].split_once('=') {
                return Some(v.to_string());
            }
            if *idx + 1 < args.len() {
                *idx += 1;
                return Some(args[*idx].clone());
            }
            None
        };
        if arg == "--agent" || arg.starts_with("--agent=") {
            if let Some(v) = take_val(&mut i) {
                agent_raw = v;
            }
        } else if arg == "--event" || arg.starts_with("--event=") {
            if let Some(v) = take_val(&mut i) {
                event_override = v;
            }
        } else if arg == "--phase" || arg.starts_with("--phase=") {
            if let Some(v) = take_val(&mut i) {
                phase_override = v;
            }
        } else if arg == "--session" || arg.starts_with("--session=") {
            if let Some(v) = take_val(&mut i) {
                session_override = v;
            }
        } else if arg == "--detail" || arg.starts_with("--detail=") {
            if let Some(v) = take_val(&mut i) {
                detail_override = v;
            }
        } else if arg == "--pid" || arg.starts_with("--pid=") {
            if let Some(v) = take_val(&mut i) {
                if let Ok(p) = v.trim().parse::<u32>() {
                    if p > 0 {
                        pid_opt = Some(p);
                    }
                }
            }
        } else if arg == "--data-dir" || arg.starts_with("--data-dir=") {
            if let Some(v) = take_val(&mut i) {
                data_dir_override = v;
            }
        } else if arg == "--source" || arg.starts_with("--source=") {
            if let Some(v) = take_val(&mut i) {
                source = v;
            }
        } else if arg == "--marker" || arg.starts_with("--marker=") {
            let _ = take_val(&mut i);
        } else if arg == "--subagent" {
            is_subagent = true;
        } else if arg == "--parent-session" || arg.starts_with("--parent-session=") {
            if let Some(v) = take_val(&mut i) {
                parent_session = v;
            }
        } else if arg == "--subagent-type" || arg.starts_with("--subagent-type=") {
            if let Some(v) = take_val(&mut i) {
                subagent_type = v;
            }
        } else if !arg.starts_with('-') {
            extra.push(arg.clone());
        }
        i += 1;
    }

    let mut agent_id = parsers::sanitize_id(&agent_raw, 64);
    if agent_id.is_empty() || safe_filename_part(&agent_id, "").is_empty() {
        agent_id = "claude_code".to_string();
    }
    if is_json_hook_agent(&agent_id) {
        *needs_json_stdout = true;
    }

    let target_dir = if data_dir_override.trim().is_empty() {
        data_directory()
    } else {
        PathBuf::from(data_dir_override.trim())
    };

    let (raw_stdin, stream_truncated) = match stdin_override {
        Some(s) => compact_or_bound_str(s),
        None if phase_override.trim().is_empty() && !(agent_id == "codex" && !extra.is_empty()) => {
            read_bounded_stdin()
        }
        None => (String::new(), false),
    };

    let mut phase = phase_override.trim().to_string();
    let mut detail = detail_override.trim().to_string();
    let mut session_id = if session_override.trim().is_empty() {
        "default".to_string()
    } else {
        session_override.trim().to_string()
    };
    let mut parent_sid = if parent_session.trim().is_empty() {
        None
    } else {
        Some(parent_session.trim().to_string())
    };
    let mut subagent_id = if is_subagent {
        Some(if session_override.trim().is_empty() {
            "subagent".to_string()
        } else {
            session_override.trim().to_string()
        })
    } else {
        None
    };

    let mut sid_missing_from_truncation = stream_truncated;
    if phase.is_empty() {
        let ev_override = if event_override.trim().is_empty() {
            None
        } else {
            Some(event_override.trim())
        };
        let parsed = if agent_id == "codex" {
            let arg_json = extra.last().map(String::as_str).unwrap_or(&raw_stdin);
            parse_codex_hook(arg_json, ev_override)
        } else if agent_id.eq_ignore_ascii_case("antigravity") {
            parse_antigravity_hook(&raw_stdin, ev_override)
        } else if matches!(
            agent_id.to_ascii_lowercase().as_str(),
            "gemini_cli" | "gemini"
        ) {
            parse_gemini_hook(&raw_stdin, ev_override)
        } else if matches!(agent_id.to_ascii_lowercase().as_str(), "qwen_code" | "qwen") {
            parse_qwen_hook(&raw_stdin, ev_override)
        } else if matches!(
            agent_id.to_ascii_lowercase().as_str(),
            "copilot_cli" | "copilot"
        ) {
            parse_copilot_hook(&raw_stdin, ev_override)
        } else {
            parse_claude_hook(&raw_stdin, ev_override)
        };
        phase = parsed.phase;
        sid_missing_from_truncation = sid_missing_from_truncation || parsed.session_id_missing;
        if detail.is_empty() {
            detail = parsed.detail;
        }
        if session_override.trim().is_empty() {
            session_id = parsed.session_id;
        }
        if parsed.is_subagent {
            is_subagent = true;
            if parent_sid.is_none() {
                parent_sid = parsed.parent_session_id;
            }
            if subagent_id.is_none() || subagent_id.as_deref() == Some("subagent") {
                subagent_id = parsed.subagent_id;
            }
            if subagent_type.trim().is_empty() {
                subagent_type = parsed.subagent_type;
            }
        }
    } else if !is_supported_phase(&phase) {
        return Ok(());
    }

    if sid_missing_from_truncation && session_override.trim().is_empty() && session_id == "default"
    {
        return Ok(());
    }

    let clean_source = if source == "state_file" {
        "state_file"
    } else {
        "hook"
    };

    let _ = write_hook_state_file(
        &target_dir,
        &agent_id,
        &phase,
        &session_id,
        &detail,
        pid_opt,
        clean_source,
        is_subagent,
        parent_sid.as_deref(),
        subagent_id.as_deref(),
        &subagent_type,
    )?;
    Ok(())
}

/// Write or remove `<data_dir>/agent-state/{agent}__{sid}__{hash12}.json` atomically,
/// serialized with `locks/hook-{safe_agent}.lock` and cleaning up child subagent files on `remove`.
#[allow(clippy::too_many_arguments)]
pub fn write_hook_state_file(
    data_dir: &Path,
    agent_id: &str,
    phase: &str,
    session_id: &str,
    detail: &str,
    pid: Option<u32>,
    source: &str,
    is_subagent: bool,
    parent_session_id: Option<&str>,
    subagent_id: Option<&str>,
    subagent_type: &str,
) -> CoreResult<Option<PathBuf>> {
    let logical_agent = parsers::sanitize_id(agent_id, 64);
    let safe_agent = safe_filename_part(&logical_agent, "");
    if logical_agent.is_empty() || safe_agent.is_empty() || !is_supported_phase(phase) {
        return Ok(None);
    }

    let state_dir = data_dir.join("agent-state");
    if is_unsafe_path(&state_dir) {
        return Ok(None);
    }
    fs::create_dir_all(&state_dir)?;

    let clean_sid = {
        let s = parsers::sanitize_id(session_id, 64);
        if s.is_empty() {
            "default".to_string()
        } else {
            s
        }
    };
    let clean_parent = parent_session_id
        .map(|s| parsers::sanitize_id(s, 64))
        .filter(|s| !s.is_empty());
    let clean_sub = subagent_id
        .map(|s| parsers::sanitize_id(s, 64))
        .filter(|s| !s.is_empty());
    let mut clean_sub_type = parsers::sanitize_detail(subagent_type, 28);

    let file_session_key = if is_subagent {
        format!(
            "{}__sub__{}",
            clean_parent.as_deref().unwrap_or("orphan"),
            clean_sub.as_deref().unwrap_or("subagent")
        )
    } else {
        clean_sid.clone()
    };

    let target = state_dir.join(state_filename(&safe_agent, &file_session_key));
    if is_unsafe_path(&target) {
        return Ok(None);
    }

    let lock_target = data_dir
        .join("locks")
        .join(format!("hook-{safe_agent}.lock"));
    with_external_config_lock(data_dir, &lock_target, HOOK_LOCK_TIMEOUT, |_| {
        if phase == "remove" {
            let _ = fs::remove_file(&target);
            if !is_subagent {
                cleanup_child_subagent_files(&state_dir, &logical_agent, &safe_agent, &clean_sid);
            }
            return Ok(None);
        }

        let now_iso = Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Micros, true);
        let mut started_at: Option<String> = None;
        if let Ok(meta) = fs::metadata(&target) {
            if meta.len() <= MAX_STATE_FILE_BYTES {
                if let Ok(text) = fs::read_to_string(&target) {
                    if let Ok(existing) = serde_json::from_str::<Value>(&text) {
                        if let Some(obj) = existing.as_object() {
                            let prev_phase = obj.get("phase").and_then(Value::as_str);
                            if matches!(prev_phase, Some("running" | "waiting_approval")) {
                                started_at = obj
                                    .get("started_at")
                                    .and_then(Value::as_str)
                                    .map(str::to_string);
                            }
                            if is_subagent && clean_sub_type.is_empty() {
                                if let Some(prev_type) =
                                    obj.get("subagent_type").and_then(Value::as_str)
                                {
                                    clean_sub_type = parsers::sanitize_detail(prev_type, 28);
                                }
                            }
                        }
                    }
                }
            }
        }
        if started_at.is_none() && matches!(phase, "running" | "waiting_approval") {
            started_at = Some(now_iso.clone());
        }

        let clean_detail = parsers::sanitize_detail(detail, 60);
        let doc = HookStateDoc {
            schema_version: HOOK_SCHEMA_VERSION,
            agent_id: &logical_agent,
            session_id: &clean_sid,
            phase,
            source,
            detail: &clean_detail,
            pid,
            started_at,
            updated_at: now_iso,
            is_subagent,
            parent_session_id: clean_parent.as_deref(),
            subagent_id: clean_sub.as_deref(),
            subagent_type: &clean_sub_type,
        };
        let mut bytes = serde_json::to_vec(&doc)?;
        bytes.push(b'\n');
        atomic_write_bytes(&target, &bytes, false)?;
        Ok(Some(target))
    })
}

fn cleanup_child_subagent_files(
    state_dir: &Path,
    logical_agent: &str,
    safe_agent: &str,
    clean_sid: &str,
) {
    let prefix = format!("{safe_agent}__");
    let now_secs = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let Ok(entries) = fs::read_dir(state_dir) else {
        return;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        let Some(name) = path.file_name().and_then(|n| n.to_str()) else {
            continue;
        };
        if !name.starts_with(&prefix)
            || !name.ends_with(".json")
            || name.starts_with('.')
            || is_unsafe_path(&path)
        {
            continue;
        }
        let Ok(meta) = fs::metadata(&path) else {
            continue;
        };
        if let Ok(modified) = meta.modified() {
            if let Ok(mod_secs) = modified.duration_since(UNIX_EPOCH) {
                if now_secs.saturating_sub(mod_secs.as_secs()) > HOOK_ALIVE_PID_MAX_TTL_SECS {
                    let _ = fs::remove_file(&path);
                    continue;
                }
            }
        }
        if meta.len() > MAX_STATE_FILE_BYTES {
            continue;
        }
        let Ok(text) = fs::read_to_string(&path) else {
            continue;
        };
        let Ok(Value::Object(doc)) = serde_json::from_str::<Value>(&text) else {
            continue;
        };
        let matches_agent = doc
            .get("agent_id")
            .and_then(Value::as_str)
            .is_some_and(|a| a == logical_agent || a == safe_agent);
        let is_sub = doc.get("is_subagent").and_then(Value::as_bool) == Some(true);
        let same_parent = doc.get("parent_session_id").and_then(Value::as_str) == Some(clean_sid);
        if matches_agent && is_sub && same_parent {
            let _ = fs::remove_file(&path);
        }
    }
}

pub fn state_filename(agent_id: &str, session_key: &str) -> String {
    let safe_agent = safe_filename_part(agent_id, "agent");
    let key = if session_key.is_empty() {
        "default"
    } else {
        session_key
    };
    let digest = sha256_prefix12(key.as_bytes());
    let safe_sess: String = safe_filename_part(key, "default")
        .chars()
        .take(20)
        .collect();
    format!("{safe_agent}__{safe_sess}__{digest}.json")
}

fn read_bounded_stdin() -> (String, bool) {
    let stdin = io::stdin();
    if stdin.is_terminal() {
        return (String::new(), false);
    }
    read_bounded_stdin_from(stdin.lock())
}

fn is_json_hook_agent(raw: &str) -> bool {
    matches!(
        raw.trim().to_ascii_lowercase().as_str(),
        "antigravity"
            | "gemini_cli"
            | "gemini"
            | "claude_code"
            | "claude"
            | "qwen_code"
            | "qwen"
            | "copilot_cli"
            | "copilot"
    )
}

fn argv_needs_json_stdout(args: &[String]) -> bool {
    for (idx, arg) in args.iter().enumerate() {
        let raw_val = if arg == "--agent" {
            args.get(idx + 1).map(String::as_str)
        } else {
            arg.strip_prefix("--agent=")
        };
        if let Some(val) = raw_val {
            let sanitized = parsers::sanitize_id(val, 64);
            let effective = if sanitized.is_empty() || safe_filename_part(&sanitized, "").is_empty()
            {
                "claude_code"
            } else {
                sanitized.as_str()
            };
            return is_json_hook_agent(effective);
        }
    }
    true
}

fn is_supported_phase(phase: &str) -> bool {
    matches!(
        phase,
        "running" | "waiting_approval" | "completed" | "waiting" | "idle" | "remove"
    )
}

fn safe_filename_part(value: &str, fallback: &str) -> String {
    let mut out = String::new();
    let mut prev_dash = false;
    for ch in value.trim().chars() {
        let ok = ch.is_ascii_alphanumeric() || matches!(ch, '.' | '_' | '-');
        if ok {
            out.push(ch);
            prev_dash = false;
        } else if !prev_dash && !out.is_empty() {
            out.push('-');
            prev_dash = true;
        }
    }
    let trimmed = out.trim_matches('-');
    if trimmed.is_empty() {
        fallback.to_string()
    } else {
        trimmed.chars().take(48).collect()
    }
}

#[cfg(test)]
mod tests;
