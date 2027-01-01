#![forbid(unsafe_code)]

//! Wave R12B unit & adversarial tests for process matchers, `v2 -> v3` catalog migration,
//! Windows OpenCode path fallbacks, Gemini CLI hook stdout contract, and cross-host remote
//! dispatch synthesis + non-suppression guard.

use std::collections::{BTreeMap, HashMap};
use std::path::Path;

use chrono::{Duration, Utc};
use rusqlite::Connection;
use serde_json::json;

use crate::agent::orca_orchestration::try_load_orchestration_on_conn;
use crate::agent::{
    all_catalog_entries, catalog_entry_for, match_process, merge_agent_signals,
    normalize_orca_provider, sanitize_remote_host, AgentPreferences, AgentSession, MergeConfig,
    OrcaOrchestrationSnapshot, OrcaSessionInfo, ProcessSample, AGENT_CATALOG_VERSION,
    AGENT_CATALOG_VERSION_V3, REMOTE_SESSION_KEY_PREFIX, V3_AUTO_ENABLED_AGENTS,
};
use crate::runtime::collector_orca_remote::{
    build_agent_bundle_with_remotes, synthesize_remote_sessions,
};
use crate::runtime::collector_readers::collector_roots::opencode_db_candidates_from;
use crate::runtime::state_load::{default_agents_file_with_idle, migrate_agents_v2_to_v3};
use crate::schema::agents::AgentsFile;

type TestResult = Result<(), Box<dyn std::error::Error>>;

fn proc_s(pid: u32, comm: &str, args: &str) -> ProcessSample {
    ProcessSample {
        pid,
        ppid: 1,
        cpu_percent: 10.0,
        comm: comm.to_string(),
        args: args.to_string(),
    }
}

#[test]
fn r12b_process_matchers_cover_all_specializations_and_negative_guards() {
    let entries: Vec<_> = all_catalog_entries().collect();

    // MiMo native `mimo.exe` fix.
    let m_mimo = match_process(
        &proc_s(1, "C:\\Users\\u\\.mimocode\\bin\\mimo.exe", "mimo"),
        &entries,
        &[],
    );
    assert_eq!(m_mimo.map(|m| m.agent_id), Some("mimo_code".to_string()));

    // Kimi Code: accepts `.kimi-native-entry.cjs`, rejects bare `node`.
    let m_kimi = match_process(
        &proc_s(
            2,
            "node.exe",
            "node C:\\Users\\u\\.kimi-code\\.kimi-native-entry.cjs",
        ),
        &entries,
        &[],
    );
    assert_eq!(m_kimi.map(|m| m.agent_id), Some("kimi_code".to_string()));
    assert!(match_process(&proc_s(3, "node.exe", "node server.js"), &entries, &[]).is_none());

    // ZCode: delegates to `zcode_probe.rs`, excludes `zcode-*` / `zcode_*` helper shims.
    assert_eq!(
        match_process(&proc_s(4, "ZCode.exe", "ZCode.exe"), &entries, &[]).map(|m| m.agent_id),
        Some("zcode".to_string())
    );
    assert!(match_process(
        &proc_s(5, "zcode-rg.exe", "zcode-rg.exe foo"),
        &entries,
        &[]
    )
    .is_none());
    assert!(match_process(
        &proc_s(6, "zcode_helper.exe", "zcode_helper.exe"),
        &entries,
        &[]
    )
    .is_none());

    // dsh: accepts `dsh`, `dsh.exe`, `dsh.cmd`, `node @deepseek-ai/dsh`,
    // and `DeepSeek Harness.exe --expose-internals ... dsh-desktop-host`.
    for s in [
        proc_s(7, "dsh", "dsh"),
        proc_s(8, "dsh.exe", "dsh.exe"),
        proc_s(9, "cmd.exe", "cmd.exe /c dsh.cmd"),
        proc_s(10, "node.exe", "node /npm/@deepseek-ai/dsh/cli.js"),
        proc_s(
            11,
            "DeepSeek Harness.exe",
            "\"DeepSeek Harness.exe\" --expose-internals app.asar/dsh-desktop-host/lib/cli.js",
        ),
    ] {
        assert_eq!(
            match_process(&s, &entries, &[]).map(|m| m.agent_id),
            Some("dsh".to_string()),
            "expected dsh match for {:?}",
            s
        );
    }
    // Rejects Electron helpers & plain Electron main.
    for bad in [
        proc_s(12, "DeepSeek Harness.exe", "DeepSeek Harness.exe"),
        proc_s(
            13,
            "DeepSeek Harness.exe",
            "DeepSeek Harness.exe --type=gpu-process --expose-internals dsh-desktop-host",
        ),
        proc_s(
            14,
            "DeepSeek Harness.exe",
            "DeepSeek Harness.exe --type=renderer --expose-internals cli.js",
        ),
        proc_s(
            15,
            "DeepSeek Harness.exe",
            "DeepSeek Harness.exe --type=utility --expose-internals dsh-desktop-host",
        ),
    ] {
        assert!(
            match_process(&bad, &entries, &[]).is_none(),
            "must reject {:?}",
            bad
        );
    }

    // GitHub Copilot CLI: `copilot` and `gh copilot`, never bare `gh`.
    assert_eq!(
        match_process(&proc_s(16, "copilot.exe", "copilot"), &entries, &[]).map(|m| m.agent_id),
        Some("copilot_cli".to_string())
    );
    assert_eq!(
        match_process(&proc_s(17, "gh.exe", "gh copilot suggest"), &entries, &[])
            .map(|m| m.agent_id),
        Some("copilot_cli".to_string())
    );
    assert!(match_process(&proc_s(18, "gh.exe", "gh pr list"), &entries, &[]).is_none());

    // Process-free Cline & Roo Code MUST have empty `process_names` and NEVER match `Code.exe`.
    assert!(catalog_entry_for("cline").is_some_and(|e| e.process_names.is_empty()));
    assert!(catalog_entry_for("roo_code").is_some_and(|e| e.process_names.is_empty()));
    assert!(match_process(
        &proc_s(19, "Code.exe", "Code.exe --type=extensionHost"),
        &entries,
        &[]
    )
    .is_none());

    // Orca provider normalization aliases.
    assert_eq!(normalize_orca_provider("dsh"), "dsh");
    assert_eq!(normalize_orca_provider("deepseek-harness"), "dsh");
    assert_eq!(normalize_orca_provider("kimi"), "kimi_code");
    assert_eq!(normalize_orca_provider("mcode"), "minimax_code");
    assert_eq!(normalize_orca_provider("mimo"), "mimo_code");
    assert_eq!(normalize_orca_provider("copilot"), "copilot_cli");
}

#[test]
fn opencode_windows_fallbacks_and_v2_to_v3_migration_preserve_disables_and_custom() {
    let cands = opencode_db_candidates_from(
        Path::new("C:/Users/demo"),
        None,
        None,
        Some(Path::new("C:/Users/demo/AppData/Local")),
        Some(Path::new("C:/Users/demo/AppData/Roaming")),
    );
    let as_strs: Vec<String> = cands
        .iter()
        .map(|p| p.to_string_lossy().replace('\\', "/"))
        .collect();
    assert!(as_strs.contains(&"C:/Users/demo/AppData/Local/opencode/opencode.db".to_string()));
    assert!(as_strs.contains(&"C:/Users/demo/AppData/Roaming/opencode/opencode.db".to_string()));

    assert_eq!(AGENT_CATALOG_VERSION, 2);
    assert_eq!(AGENT_CATALOG_VERSION_V3, 3);

    // v2 user who explicitly disabled `trae` and has a `custom:mybot` spec.
    let v2_raw = json!({
        "schema_version": 1,
        "agents": {
            "enabled": true,
            "catalog_version": 2,
            "enabled_agents": ["claude_code", "codex"],
            "custom_agents": [{"agent_id": "custom:mybot", "label": "MyBot", "pattern": "mybot"}]
        }
    });
    let (mut af, _) = AgentsFile::from_json_with_migration(&v2_raw);
    assert!(migrate_agents_v2_to_v3(&mut af, Some(&v2_raw)));
    assert_eq!(af.agents.catalog_version, 3);
    assert!(!af.agents.enabled_agents.iter().any(|x| x == "trae"));
    for &id in V3_AUTO_ENABLED_AGENTS {
        assert!(af.agents.enabled_agents.iter().any(|x| x == id));
    }
    assert_eq!(af.agents.custom_agents.len(), 1);
    assert_eq!(af.agents.custom_agents[0].agent_id, "custom:mybot");

    // Already v3 user who explicitly disabled `dsh` -> migration MUST NOT re-enable `dsh`.
    let v3_raw = json!({
        "schema_version": 1,
        "agents": {
            "enabled": true,
            "catalog_version": 3,
            "enabled_agents": ["claude_code", "kimi_code"]
        }
    });
    let (mut af3, _) = AgentsFile::from_json_with_migration(&v3_raw);
    assert!(!migrate_agents_v2_to_v3(&mut af3, Some(&v3_raw)));
    assert!(!af3.agents.enabled_agents.iter().any(|x| x == "dsh"));

    let def_af = default_agents_file_with_idle(true);
    assert_eq!(def_af.agents.catalog_version, 3);
    assert!(def_af.agents.enabled_agents.iter().any(|x| x == "dsh"));
}

#[test]
fn remote_dispatches_respect_d24_d27_direction_b_and_never_suppress_local_l3() -> TestResult {
    let now = Utc::now();
    let now_ms = now.timestamp_millis();
    let stale_ms = (now - Duration::seconds(1900)).timestamp_millis();
    let comp_ms = (now - Duration::seconds(5)).timestamp_millis();
    let old_comp_ms = (now - Duration::seconds(20)).timestamp_millis();

    let conn = Connection::open_in_memory()?;
    conn.execute_batch(&format!(
        "CREATE TABLE remote_dispatches (
            dispatch_id TEXT, conversation_id TEXT, run_id TEXT, environment_id TEXT,
            task_id TEXT, status TEXT, worker_state TEXT, agent TEXT,
            created_at INT, updated_at INT, progress_updated_at INT,
            stop_owed INT, task_settled_here INT, creator_orca_session_id TEXT, worktree_id TEXT,
            last_report TEXT, progress_note TEXT, last_failure TEXT
        );
        CREATE TABLE remote_run_links (run_id TEXT, environment_id TEXT, server_name TEXT, state TEXT);
        CREATE TABLE remote_placements (dispatch_id TEXT, state TEXT);
        CREATE TABLE remote_owned_questions (dispatch_id TEXT, ended TEXT);
        INSERT INTO remote_run_links VALUES ('r1', 'e1', 'MacBook-Air' || char(10) || char(9) || '  ', 'open');
        INSERT INTO remote_run_links VALUES ('r2', 'e1', 'ClosedHost', 'closed');
        INSERT INTO remote_placements VALUES ('d-reserved', 'reserved');
        INSERT INTO remote_dispatches VALUES
            ('d-run', 'c1', 'r1', 'e1', 't1', 'dispatched', 'running', 'dsh', {now_ms}, {now_ms}, 0, 0, 0, 'creator-1', 'repo::/Users/u/proj', 'DECOY_REP', 'DECOY_NOTE', 'DECOY_FAIL'),
            ('d-ask', 'c2', 'r1', 'e1', 't2', 'pending', 'running', NULL, {now_ms}, {now_ms}, 0, 0, 0, 'creator-1', 'repo::/Users/u/proj', 'DECOY_REP', '', ''),
            ('d-stale', 'c3', 'r1', 'e1', 't3', 'pending', 'running', 'codex', {stale_ms}, {stale_ms}, 0, 0, 0, 'creator-1', '', '', '', ''),
            ('d-closed', 'c4', 'r2', 'e1', 't4', 'pending', 'running', 'codex', {now_ms}, {now_ms}, 0, 0, 0, 'creator-1', '', '', '', ''),
            ('d-settled', 'c5', 'r1', 'e1', 't5', 'pending', 'running', 'codex', {now_ms}, {now_ms}, 0, 0, 1, 'creator-1', '', '', '', ''),
            ('d-done', 'c6', 'r1', 'e1', 't6', 'completed', 'succeeded', 'claude', {comp_ms}, {comp_ms}, 0, 0, 0, 'creator-1', '', '', '', ''),
            ('d-done-old', 'c7', 'r1', 'e1', 't7', 'completed', 'succeeded', 'claude', {old_comp_ms}, {old_comp_ms}, 0, 0, 0, 'creator-1', '', '', '', '');
        INSERT INTO remote_owned_questions VALUES ('d-ask', NULL);"
    ))?;

    // Missing `remote_dispatch_attachments` degrades gracefully.
    let snap = try_load_orchestration_on_conn(&conn, now)?;
    let creator_info = OrcaSessionInfo {
        orca_session_id: "creator-1".to_string(),
        agent_id: "claude_code".to_string(),
        lease_live: true,
        is_bot: true,
        updated_at_ms: now_ms,
        ..OrcaSessionInfo::default()
    };
    let mut remote_hosts = HashMap::new();
    let (sessions, creators) = synthesize_remote_sessions(
        Some(&snap),
        &[creator_info],
        None,
        &[],
        now,
        &mut remote_hosts,
    );
    assert_eq!(creators, vec!["creator-1"]);
    assert_eq!(sessions.len(), 3, "only d-run, d-ask, d-done should emit");

    let by_key: BTreeMap<_, _> = sessions
        .iter()
        .map(|s| (s.session_key.as_str(), s))
        .collect();
    let run_s = by_key["orca_remote:d-run"];
    assert!(run_s.is_remote_session());
    assert_eq!(run_s.phase, "running");
    assert_eq!(run_s.agent_id, "dsh");
    assert_eq!(run_s.pid, None);
    assert_eq!(remote_hosts["orca_remote:d-run"], "MacBook-Air");

    let ask_s = by_key["orca_remote:d-ask"];
    assert_eq!(ask_s.phase, "waiting_approval");
    assert_eq!(ask_s.agent_id, "claude_code");

    let done_s = by_key["orca_remote:d-done"];
    assert_eq!(done_s.phase, "completed");
    assert!(!format!("{:?}", snap.remote_dispatches).contains("DECOY_REP"));

    assert_eq!(sanitize_remote_host("  \n\t  "), "remote");
    assert_eq!(sanitize_remote_host(&"a".repeat(80)).chars().count(), 64);

    // Direction B `remote_dispatch_attachments` loads when present.
    conn.execute_batch(&format!(
        "CREATE TABLE remote_dispatch_attachments (dispatch_id TEXT, conversation_id TEXT, state TEXT, agent TEXT, created_at INT, updated_at INT, worktree_id TEXT);
         INSERT INTO remote_dispatch_attachments VALUES ('att-1', 'ca1', 'ready', NULL, {now_ms}, {now_ms}, 'r::/Users/mac/ws');"
    ))?;
    let snap2 = try_load_orchestration_on_conn(&conn, now)?;
    let att = snap2
        .remote_dispatches
        .iter()
        .find(|r| r.dispatch_id == "att-1")
        .ok_or("missing att-1")?;
    assert!(att.is_attachment && att.is_active_at(now_ms));
    let mut rh2 = HashMap::new();
    let (s2, _) = synthesize_remote_sessions(
        Some(&OrcaOrchestrationSnapshot::default().with_remote_dispatches(vec![att.clone()])),
        &[],
        None,
        &[],
        now,
        &mut rh2,
    );
    assert_eq!(s2[0].agent_id, "orca", "no creator falls back to orca");

    // CRITICAL non-suppression guard: remote PID-less `dsh` NEVER suppresses local L3 `dsh`.
    let remote_main = AgentSession::try_new(
        "dsh",
        "DeepSeek Harness",
        "running",
        "orca_session",
        format!("{REMOTE_SESSION_KEY_PREFIX}orphan-d1"),
        "远程执行",
        Some(now),
        now,
        None,
        false,
        None,
        None,
        "",
        "orca",
        "ws",
        Some("orphan-d1"),
        None,
    )?;
    let local_l3 = AgentSession::try_new(
        "dsh",
        "DeepSeek Harness",
        "running",
        "process_active",
        "proc:dsh:5555",
        "进程活跃",
        Some(now),
        now,
        Some(5555),
        false,
        None,
        None,
        "",
        "",
        "",
        None,
        None,
    )?;
    let prefs = AgentPreferences {
        enabled: true,
        enabled_agents: vec!["dsh".to_string()],
        ..AgentPreferences::default()
    };
    let fused = merge_agent_signals(
        &[],
        &[local_l3],
        &[remote_main],
        &prefs,
        None,
        now,
        MergeConfig::default(),
    );
    assert_eq!(fused.sessions.len(), 2);
    assert_eq!(fused.structural_key()[0].as_array().map(Vec::len), Some(15));

    // Side-map isolation: local Bot parent gets `remote_host: None`, remote child gets `Some("MacBook-Air")`.
    let local_parent = AgentSession::try_new(
        "claude_code",
        "Claude Code",
        "waiting",
        "orca_session",
        "orca:claude_code:creator-1",
        "等待子任务",
        None,
        now,
        Some(100),
        false,
        None,
        None,
        "",
        "orca",
        "ws",
        Some("creator-1"),
        None,
    )?;
    let combined = crate::agent::AgentActivitySnapshot {
        sessions: vec![local_parent, run_s.clone()],
        observed_at: Some(now),
    };
    let bundle = build_agent_bundle_with_remotes(&combined, None, true, &remote_hosts, now);
    assert_eq!(bundle.overview_groups.len(), 1);
    assert_eq!(bundle.overview_groups[0].parent.remote_host, None);
    assert_eq!(
        bundle.overview_groups[0].subagents[0]
            .remote_host
            .as_deref(),
        Some("MacBook-Air")
    );
    Ok(())
}

#[test]
fn r12b_hook_parsers_qwen_gemini_copilot_and_gemini_json_stdout() {
    use crate::hook::{parse_copilot_hook, parse_gemini_hook, parse_qwen_hook, run_hook_cli};

    let q = parse_qwen_hook(
        r#"{"hook_event_name":"PermissionRequest","session_id":"q1","tool_name":"shell"}"#,
        None,
    );
    assert_eq!(q.phase, "waiting_approval");
    assert_eq!(q.session_id, "q1");

    let g = parse_gemini_hook(
        r#"{"hook_event_name":"BeforeTool","session_id":"g1","tool_name":"read_file"}"#,
        None,
    );
    assert_eq!(g.phase, "running");
    assert_eq!(g.detail, "执行 read_file");
    let g_done = parse_gemini_hook(
        r#"{"hook_event_name":"AfterAgent","session_id":"g1"}"#,
        None,
    );
    assert_eq!(g_done.phase, "completed");

    let c = parse_copilot_hook(
        r#"{"event":"permissionRequest","sessionId":"cp1","toolName":"bash"}"#,
        None,
    );
    assert_eq!(c.phase, "waiting_approval");
    assert_eq!(c.session_id, "cp1");

    let dir =
        std::env::temp_dir().join(format!("tpm-r12b-gmhook-{}", uuid::Uuid::new_v4().simple()));
    let _ = std::fs::create_dir_all(&dir);
    let args = vec![
        "--agent".to_string(),
        "gemini_cli".to_string(),
        "--data-dir".to_string(),
        dir.to_string_lossy().to_string(),
    ];
    let code = run_hook_cli(
        &args,
        Some(r#"{"hook_event_name":"BeforeTool","session_id":"g2"}"#),
    );
    assert_eq!(code, 0);
    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn r12b_interpreter_script_token_precision_and_cmd_echo_guard() {
    let entries: Vec<_> = all_catalog_entries().collect();
    assert!(match_process(&proc_s(30, "cmd.exe", "cmd.exe /c echo dsh"), &entries, &[],).is_none());
    assert!(match_process(
        &proc_s(31, "cmd.exe", "cmd.exe /c echo dsh.cmd"),
        &entries,
        &[],
    )
    .is_none());
    assert_eq!(
        match_process(&proc_s(32, "cmd.exe", "cmd.exe /c dsh.cmd"), &entries, &[])
            .map(|m| m.agent_id),
        Some("dsh".to_string())
    );
    assert!(match_process(
        &proc_s(33, "node.exe", "node foo.js /.bin/kimi"),
        &entries,
        &[],
    )
    .is_none());
    assert!(match_process(
        &proc_s(34, "node.exe", "node -e console.log('@deepseek-ai/dsh')"),
        &entries,
        &[],
    )
    .is_none());
    assert_eq!(
        match_process(
            &proc_s(35, "node.exe", "node /x/.kimi-native-entry.cjs"),
            &entries,
            &[],
        )
        .map(|m| m.agent_id),
        Some("kimi_code".to_string())
    );
    assert_eq!(
        match_process(
            &proc_s(36, "node.exe", "node /x/@deepseek-ai/dsh/cli.js"),
            &entries,
            &[],
        )
        .map(|m| m.agent_id),
        Some("dsh".to_string())
    );
}
