#![forbid(unsafe_code)]

use std::fs;

use serde_json::Value;

use crate::error::{CoreError, CoreResult};
use crate::hook::{run_hook_cli, state_filename, write_hook_state_file};

#[test]
fn hook_cli_persists_claude_and_antigravity_state_files() -> CoreResult<()> {
    let tmp = std::env::temp_dir().join(format!("tpm-hook-test-{}", uuid::Uuid::new_v4().simple()));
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

#[test]
fn oversized_300kb_payload_compacts_trailing_sid_and_skips_default_when_truncated() -> CoreResult<()>
{
    let tmp = std::env::temp_dir().join(format!("tpm-hook-300k-{}", uuid::Uuid::new_v4().simple()));
    fs::create_dir_all(&tmp)?;
    let args = vec![
        "--agent".to_string(),
        "claude_code".to_string(),
        "--data-dir".to_string(),
        tmp.to_string_lossy().to_string(),
    ];

    // 1. Valid 300 KB JSON with giant string before trailing session_id -> compacted & preserved.
    let big = "x".repeat(300 * 1024);
    let payload = format!(
        r#"{{"hook_event_name":"PostToolUse","tool_response":"{big}","tool_name":"Bash","session_id":"late-sid-300k"}}"#
    );
    assert_eq!(run_hook_cli(&args, Some(&payload)), 0);
    let expected = tmp
        .join("agent-state")
        .join(state_filename("claude_code", "late-sid-300k"));
    assert!(expected.is_file());
    let default_file = tmp
        .join("agent-state")
        .join(state_filename("claude_code", "default"));
    assert!(!default_file.exists());

    // 2. Truncated/unparseable >256 KB non-string garbage missing session_id -> skip default write.
    let garbage = format!("{{{}}}", "1,".repeat(150 * 1024));
    assert_eq!(run_hook_cli(&args, Some(&garbage)), 0);
    assert!(!default_file.exists());

    let _ = fs::remove_dir_all(&tmp);
    Ok(())
}

#[test]
fn session_end_cleans_up_child_subagent_files_and_concurrent_writes_stay_valid() -> CoreResult<()> {
    let tmp = std::env::temp_dir().join(format!(
        "tpm-hook-subagent-{}",
        uuid::Uuid::new_v4().simple()
    ));
    fs::create_dir_all(&tmp)?;

    let parent_file = write_hook_state_file(
        &tmp,
        "claude_code",
        "running",
        "parent-1",
        "思考中",
        None,
        "hook",
        false,
        None,
        None,
        "",
    )?;
    let sub_file = write_hook_state_file(
        &tmp,
        "claude_code",
        "running",
        "parent-1",
        "子代理",
        None,
        "hook",
        true,
        Some("parent-1"),
        Some("sub-1"),
        "research",
    )?;
    let unrelated = write_hook_state_file(
        &tmp,
        "claude_code",
        "running",
        "other-2",
        "思考中",
        None,
        "hook",
        false,
        None,
        None,
        "",
    )?;
    assert!(parent_file.as_ref().is_some_and(|p| p.is_file()));
    assert!(sub_file.as_ref().is_some_and(|p| p.is_file()));
    assert!(unrelated.as_ref().is_some_and(|p| p.is_file()));

    // SessionEnd (`remove`) on parent-1 must delete both parent-1 and its subagent file.
    let _ = write_hook_state_file(
        &tmp,
        "claude_code",
        "remove",
        "parent-1",
        "",
        None,
        "hook",
        false,
        None,
        None,
        "",
    )?;
    assert!(parent_file.as_ref().is_some_and(|p| !p.exists()));
    assert!(sub_file.as_ref().is_some_and(|p| !p.exists()));
    assert!(unrelated.as_ref().is_some_and(|p| p.is_file()));

    // Concurrent RMW writes to the same session stay serialized and produce valid JSON.
    let mut handles = Vec::new();
    for idx in 0..4 {
        let d = tmp.clone();
        handles.push(std::thread::spawn(move || -> CoreResult<()> {
            let _ = write_hook_state_file(
                &d,
                "claude_code",
                "running",
                "concurrent-s",
                &format!("step-{idx}"),
                None,
                "hook",
                false,
                None,
                None,
                "",
            )?;
            Ok(())
        }));
    }
    for h in handles {
        let res = h
            .join()
            .map_err(|_| CoreError::Validation("thread panicked".to_string()))?;
        res?;
    }
    let target = tmp
        .join("agent-state")
        .join(state_filename("claude_code", "concurrent-s"));
    let doc: Value = serde_json::from_str(&fs::read_to_string(&target)?)?;
    assert_eq!(doc["phase"], "running");
    assert!(doc["started_at"].is_string());

    let _ = fs::remove_dir_all(&tmp);
    Ok(())
}
