#![forbid(unsafe_code)]

pub mod parsers;

use std::fs;
use std::io::{self, IsTerminal, Read, Write};
use std::path::{Path, PathBuf};

use chrono::Utc;
use serde::Serialize;
use serde_json::Value;

use crate::atomic_io::{atomic_write_bytes, is_unsafe_path};
use crate::error::CoreResult;
use crate::paths::{data_directory, sha256_prefix12};

pub use parsers::{parse_antigravity_hook, parse_claude_hook, parse_codex_hook, ParsedHookEvent};

pub const HOOK_SCHEMA_VERSION: u32 = 1;
pub const MAX_HOOK_STDIN_BYTES: usize = 256 * 1024;
pub const MAX_STATE_FILE_BYTES: u64 = 4096;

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

/// Fast zero-GUI `agent-hook` CLI dispatcher compatible with Python `agent/hook_cli.py`.
///
/// Guarantees: when `--agent antigravity` is specified, stdout ALWAYS receives `{}\n`
/// and the process exits `0` regardless of I/O or parse errors.
pub fn run_hook_cli(args: &[String], stdin_override: Option<&str>) -> i32 {
    let mut is_antigravity = argv_is_antigravity(args);
    let _ = run_hook_cli_inner(args, stdin_override, &mut is_antigravity);
    if is_antigravity {
        let mut out = io::stdout();
        let _ = out.write_all(b"{}\n");
        let _ = out.flush();
    }
    0
}

fn run_hook_cli_inner(
    args: &[String],
    stdin_override: Option<&str>,
    is_antigravity: &mut bool,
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
    if agent_id.eq_ignore_ascii_case("antigravity") {
        *is_antigravity = true;
    }

    let target_dir = if data_dir_override.trim().is_empty() {
        data_directory()
    } else {
        PathBuf::from(data_dir_override.trim())
    };

    let raw_stdin = match stdin_override {
        Some(s) => s.to_string(),
        None if phase_override.trim().is_empty() && !(agent_id == "codex" && !extra.is_empty()) => {
            read_bounded_stdin()
        }
        None => String::new(),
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

    if phase.is_empty() {
        let ev_override = if event_override.trim().is_empty() {
            None
        } else {
            Some(event_override.trim())
        };
        let parsed = if agent_id == "codex" {
            let arg_json = extra.last().map(String::as_str).unwrap_or(&raw_stdin);
            parse_codex_hook(arg_json, ev_override)
        } else if *is_antigravity {
            parse_antigravity_hook(&raw_stdin, ev_override)
        } else {
            parse_claude_hook(&raw_stdin, ev_override)
        };
        phase = parsed.phase;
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

/// Write or remove `<data_dir>/agent-state/{agent}__{sid}__{hash12}.json` atomically.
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
    let clean_sub_type = parsers::sanitize_detail(subagent_type, 28);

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

    if phase == "remove" {
        let _ = fs::remove_file(&target);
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

fn read_bounded_stdin() -> String {
    let stdin = io::stdin();
    if stdin.is_terminal() {
        return String::new();
    }
    let mut buf = Vec::new();
    let _ = stdin
        .lock()
        .take(MAX_HOOK_STDIN_BYTES as u64)
        .read_to_end(&mut buf);
    String::from_utf8_lossy(&buf).into_owned()
}

fn argv_is_antigravity(args: &[String]) -> bool {
    for (idx, arg) in args.iter().enumerate() {
        if arg == "--agent" {
            if let Some(next) = args.get(idx + 1) {
                return next.trim().eq_ignore_ascii_case("antigravity");
            }
        }
        if let Some(val) = arg.strip_prefix("--agent=") {
            return val.trim().eq_ignore_ascii_case("antigravity");
        }
    }
    false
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
mod tests {
    use super::*;

    #[test]
    fn hook_cli_persists_claude_and_antigravity_state_files() -> CoreResult<()> {
        let tmp =
            std::env::temp_dir().join(format!("tpm-hook-test-{}", uuid::Uuid::new_v4().simple()));
        fs::create_dir_all(&tmp)?;

        let args = vec![
            "--agent".to_string(),
            "claude_code".to_string(),
            "--data-dir".to_string(),
            tmp.to_string_lossy().to_string(),
            "--marker".to_string(),
            "token-plan-monitor".to_string(),
        ];
        let code = run_hook_cli(
            &args,
            Some(r#"{"hook_event_name":"PreToolUse","tool_name":"Bash","session_id":"sess-1"}"#),
        );
        assert_eq!(code, 0);

        let expected = tmp
            .join("agent-state")
            .join(state_filename("claude_code", "sess-1"));
        assert!(expected.is_file());
        let doc: Value = serde_json::from_str(&fs::read_to_string(&expected)?)?;
        assert_eq!(doc["agent_id"], "claude_code");
        assert_eq!(doc["phase"], "running");
        assert_eq!(doc["detail"], "执行 Bash");

        let _ = fs::remove_dir_all(&tmp);
        Ok(())
    }
}
