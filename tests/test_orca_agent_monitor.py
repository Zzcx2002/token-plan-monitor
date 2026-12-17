"""Integration tests for Orca token accounting, source filtering, and agent monitoring fusion."""
from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from token_plan_monitor.agent.activity import merge_agent_signals
from token_plan_monitor.agent.detector import ProcessActivityTracker
from token_plan_monitor.agent.grouping import group_agent_sessions
from token_plan_monitor.agent.log_watcher import AgentLogWatcher
from token_plan_monitor.agent.models import AgentNotificationEvent, AgentPreferences, AgentSession
from token_plan_monitor.agent.presentation import (
    agent_notification_copy,
    format_session_meta,
    island_headline_info,
)
from token_plan_monitor.core.orca_discovery import OrcaDiscoveryCache
from token_plan_monitor.core.process_utils import ProcessSample
from token_plan_monitor.metered.log_reader import MeteredLogReader
from token_plan_monitor.metered.models import (
    MeteredLedgerEvent,
    MeteredLogReaderConfig,
    MeteredViewState,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.storage import _rollup_metered_events
from token_plan_monitor.metered.token_presentation import build_token_stats_view_model
from token_plan_monitor.metered.token_stats import build_token_stats
from token_plan_monitor.ui_tk.popup_agents import _group_shape


def _setup_orca_env(tmp_path: Path, now: datetime) -> tuple[Path, Path, Path, Path, Path, Path]:
    orca_dir = tmp_path / "orca"
    orca_dir.mkdir()
    (orca_dir / "orca-profile-index.json").write_text(json.dumps({"activeProfileId": "p1"}), encoding="utf-8")

    # Profile DB
    prof_db = orca_dir / "profiles" / "p1" / "profile-state.db"
    prof_db.parent.mkdir(parents=True)
    pc = sqlite3.connect(prof_db)
    pc.execute("CREATE TABLE profile_state_documents (domain TEXT PRIMARY KEY, payload TEXT NOT NULL)")
    pc.execute(
        "CREATE TABLE profile_state_document_parts (domain TEXT NOT NULL, part_key TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (domain, part_key))"
    )
    pc.execute(
        "INSERT INTO profile_state_documents VALUES ('bots', ?)",
        (json.dumps([{"id": "b1", "name": "Analyzer-Fudan", "folderWorkspaceId": "fw-1"}]),),
    )
    pc.commit()
    pc.close()

    # Default roots
    claude_root = tmp_path / "home_claude" / "projects"
    codex_root = tmp_path / "home_codex" / "sessions"
    agy_home_root = tmp_path / "home_agy" / "brain"
    for r in (claude_root, codex_root, agy_home_root):
        r.mkdir(parents=True)

    # Direct Antigravity log
    c_direct = agy_home_root / "conv-direct-0001" / ".system_generated" / "logs"
    c_direct.mkdir(parents=True)
    (c_direct / "transcript.jsonl").write_text(
        json.dumps({
            "step_index": 1,
            "type": "PLANNER_RESPONSE",
            "status": "DONE",
            "model": "gemini-4-neon-high",
            "input_tokens": 1000,
            "output_tokens": 200,
            "created_at": now.isoformat(),
        }) + "\n",
        encoding="utf-8",
    )

    # Orca isolated Antigravity log
    agy_orca_dir = orca_dir / "agy-sessions" / "sesshash1" / "brain" / "conv-orca-9999" / ".system_generated" / "logs"
    agy_orca_dir.mkdir(parents=True)
    (agy_orca_dir / "transcript.jsonl").write_text(
        json.dumps({
            "step_index": 2,
            "type": "PLANNER_RESPONSE",
            "status": "DONE",
            "model": "gemini-4-neon-high",
            "input_tokens": 3000,
            "output_tokens": 500,
            "created_at": now.isoformat(),
        }) + "\n",
        encoding="utf-8",
    )

    # Orca managed Claude Code home + subagent log
    managed_claude = tmp_path / "orca_claude_home"
    sub_dir = managed_claude / "projects" / "proj-a" / "cl-sess-8888" / "subagents"
    sub_dir.mkdir(parents=True)
    (sub_dir / "agent-sub1.jsonl").write_text(
        json.dumps({
            "type": "assistant",
            "timestamp": now.isoformat(),
            "requestId": "req_cl_sub_1",
            "message": {
                "role": "assistant",
                "model": "claude-sonnet-4-6",
                "content": [{"type": "tool_use", "name": "Read"}],
                "usage": {"input_tokens": 400, "output_tokens": 80},
            },
        }) + "\n",
        encoding="utf-8",
    )

    # MiMo Code SQLite DB
    mimo_db = tmp_path / "mimocode.db"
    mc = sqlite3.connect(mimo_db)
    mc.execute("CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT, time_updated INTEGER)")
    mc.execute(
        "CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER, time_updated INTEGER, data TEXT)"
    )
    now_ms = int(now.timestamp() * 1000)
    mc.execute("INSERT INTO session VALUES ('ses_mimo_7777', 'C:/Users/demo/orca/workspaces/repo/wt', ?)", (now_ms,))
    mc.execute(
        "INSERT INTO message VALUES ('msg_m1', 'ses_mimo_7777', ?, ?, ?)",
        (
            now_ms - 500,
            now_ms,
            json.dumps({
                "role": "assistant",
                "modelID": "mimo-v2.6-pro",
                "finish": "stop",
                "time": {"created": now_ms - 500, "completed": now_ms},
                "tokens": {"input": 600, "output": 100, "reasoning": 0, "cache": {"read": 0, "write": 0}},
            }),
        ),
    )
    mc.commit()
    mc.close()

    # Orca domain DB
    dom_db = orca_dir / "agent-session-domain.db"
    dc = sqlite3.connect(dom_db)
    dc.execute("CREATE TABLE agent_session_records (session_id TEXT PRIMARY KEY, adopted_native_id TEXT, record_json TEXT NOT NULL)")
    dc.execute(
        "CREATE TABLE journal_items (session_id TEXT NOT NULL, kind TEXT, lifecycle_state TEXT, ordinal INTEGER NOT NULL, turn_completed_at REAL, payload_json TEXT NOT NULL)"
    )
    dc.execute(
        "INSERT INTO agent_session_records VALUES (?, ?, ?)",
        (
            "orca-agy-sess",
            "conv-orca-9999",
            json.dumps({
                "provider": "antigravity",
                "location": {"workspaceId": "folder:fw-1"},
                "lease": {"claimStatus": "live"},
                "lastTurn": {"state": "open", "at": now_ms - 1000},
                "updatedAt": now_ms,
            }),
        ),
    )
    dc.execute(
        "INSERT INTO agent_session_records VALUES (?, ?, ?)",
        (
            "orca-cl-sess",
            "cl-sess-8888",
            json.dumps({
                "provider": "claude",
                "accountHome": {"variable": "CLAUDE_CONFIG_DIR", "path": str(managed_claude)},
                "location": {"workspaceId": "folder:fw-1"},
                "lease": {"claimStatus": "released"},
                "lastTurn": {"state": "settled", "at": now_ms - 5000},
                "updatedAt": now_ms - 5000,
            }),
        ),
    )
    dc.execute(
        "INSERT INTO agent_session_records VALUES (?, ?, ?)",
        (
            "orca-mimo-sess",
            "ses_mimo_7777",
            json.dumps({
                "provider": "mimo-code",
                "location": {"workspaceId": "folder:fw-1"},
                "lease": {"claimStatus": "released"},
                "lastTurn": {"state": "settled", "at": now_ms - 2000},
                "updatedAt": now_ms - 2000,
            }),
        ),
    )
    dc.execute(
        "INSERT INTO journal_items VALUES (?, ?, ?, ?, ?, ?)",
        ("orca-agy-sess", "approval", "pending", 1, None, json.dumps({"body": {"displayName": "Edit", "startedAt": now_ms - 2000}})),
    )
    dc.commit()
    dc.close()

    return orca_dir, claude_root, codex_root, agy_home_root, mimo_db, managed_claude


def test_metered_orca_token_stats_no_double_count_and_cross_filter(tmp_path: Path) -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    orca_dir, claude_root, codex_root, agy_home_root, mimo_db, _ = _setup_orca_env(tmp_path, now)
    cache = OrcaDiscoveryCache(user_data_dir=orca_dir)

    reader = MeteredLogReader(
        claude_root=claude_root,
        codex_root=codex_root,
        antigravity_root=agy_home_root,
        cursor_path=tmp_path / "cursors.json",
        orca_discovery=cache,
        mimocode_db_paths=(mimo_db,),
        opencode_db_paths=(),
    )
    events = reader.poll(MeteredLogReaderConfig())
    assert len(events) == 4  # 1 direct agy + 1 orca agy + 1 orca claude subagent + 1 orca mimo

    state = MeteredViewState(events=tuple(events), log_reader_active=True)

    # All sources: exact sum without double counting
    snap_all = build_token_stats(state, range_key="today", source_filter="all", now=now)
    assert snap_all.totals.total_tokens == (1200 + 3500 + 480 + 700)
    assert "orca" in snap_all.available_sources
    assert "mimo_code" in snap_all.available_sources

    vm_all = build_token_stats_view_model(snap_all)
    neon_card = next(m for m in vm_all.models if m.model == "gemini-4-neon-high")
    assert "Antigravity" in neon_card.sources_text and "Orca" in neon_card.sources_text

    # Cross-filter "orca": strictly excludes direct agy (1200)
    snap_orca = build_token_stats(state, range_key="today", source_filter="orca", now=now)
    assert snap_orca.totals.total_tokens == (3500 + 480 + 700)

    # Agent filter "antigravity": includes both direct + orca agy
    snap_agy = build_token_stats(state, range_key="today", source_filter="antigravity", now=now)
    assert snap_agy.totals.total_tokens == (1200 + 3500)


def test_agent_watcher_and_signal_fusion_deduplicates_orca_sessions(tmp_path: Path) -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    orca_dir, claude_root, codex_root, agy_home_root, mimo_db, _ = _setup_orca_env(tmp_path, now)
    cache = OrcaDiscoveryCache(user_data_dir=orca_dir)
    prefs = AgentPreferences(enabled=True, enabled_agents=("claude_code", "codex", "antigravity", "mimo_code"))

    watcher = AgentLogWatcher(
        claude_root=claude_root,
        codex_root=codex_root,
        antigravity_root=agy_home_root,
        orca_discovery=cache,
        mimocode_db_paths=(mimo_db,),
        opencode_db_paths=(),
    )
    raw_logs = watcher.poll(prefs, now)
    snap = merge_agent_signals((), (), prefs, None, now, log_sessions=raw_logs)

    # Antigravity Orca session (from transcript + orca_session approval) MUST merge into 1 session!
    orca_agy = [s for s in snap.sessions if s.agent_id == "antigravity" and s.host_app == "orca"]
    assert len(orca_agy) == 1
    assert orca_agy[0].phase == "waiting_approval"
    assert orca_agy[0].workspace_label == "Analyzer-Fudan"

    # Direct Antigravity session remains distinct without host_app
    direct_agy = [s for s in snap.sessions if s.agent_id == "antigravity" and not s.host_app]
    assert len(direct_agy) == 1

    # Claude subagent inherited Orca host + workspace
    cl_subs = [s for s in snap.sessions if s.agent_id == "claude_code" and s.is_subagent]
    assert len(cl_subs) == 1
    assert cl_subs[0].host_app == "orca"
    assert cl_subs[0].workspace_label == "Analyzer-Fudan"

    # Grouping & presentation use workspace_label and host_app
    groups = group_agent_sessions(snap, include_idle=True)
    agy_grp = next(g for g in groups if g.agent_id == "antigravity" and g.host_app == "orca")
    assert agy_grp.parent_title() == "Antigravity · Analyzer-Fudan"
    info = island_headline_info(snap, include_idle=True, now=now)
    assert "Analyzer-Fudan" in info.headline
    assert info.host_app == "orca"
    assert "Orca" in format_session_meta(cl_subs[0], include_source=True)
    title, _body = agent_notification_copy(
        AgentNotificationEvent(
            category="agent_waiting_approval",
            agent_id="antigravity",
            label="Antigravity",
            session_key=orca_agy[0].session_key,
            detail=orca_agy[0].detail,
            host_app="orca",
            workspace_label="Analyzer-Fudan",
        )
    )
    assert "Analyzer-Fudan" in title


def test_detector_agy_acp_cli_and_orca_host_detection() -> None:
    prefs = AgentPreferences(enabled=True, enabled_agents=("antigravity", "mimo_code"))
    tracker = ProcessActivityTracker()
    samples = [
        ProcessSample(pid=100, ppid=1, cpu_percent=1.0, comm="Orca.exe", args="C:\\Program Files\\Orca\\Orca.exe"),
        ProcessSample(
            pid=201,
            ppid=100,
            cpu_percent=5.0,
            comm="agy.exe",
            args="agy.exe acp --app-data-dir C:\\Users\\demo\\AppData\\Roaming\\orca\\agy-sessions\\abc",
        ),
        ProcessSample(
            pid=202,
            ppid=100,
            cpu_percent=5.5,
            comm="agy.exe",
            args="agy.exe acp --app-data-dir C:\\Users\\demo\\AppData\\Roaming\\orca\\agy-sessions\\def",
        ),
        ProcessSample(pid=300, ppid=100, cpu_percent=4.5, comm="mimocode.exe", args="mimocode --cwd E:\\proj"),
    ]
    t0 = datetime.now(UTC)
    tracker.evaluate(samples, prefs, t0)
    sessions, _ = tracker.evaluate(samples, prefs, t0 + timedelta(seconds=2))
    by_pid = {s.pid: s for s in sessions}
    assert 201 in by_pid and 202 in by_pid and 300 in by_pid
    assert by_pid[201].session_key == "proc:antigravity:201"
    assert by_pid[202].session_key == "proc:antigravity:202"
    assert by_pid[201].host_app == "orca"
    assert by_pid[300].agent_id == "mimo_code"
    assert by_pid[300].host_app == "orca"

    # Standalone process with "orca" in repo path (no Orca ancestor/marker) stays host_app=""
    standalone = [
        ProcessSample(pid=400, ppid=1, cpu_percent=4.5, comm="claude.exe", args="claude --cwd E:\\work\\orca-cli"),
    ]
    tracker.evaluate(standalone, AgentPreferences(enabled=True, enabled_agents=("claude_code",)), t0 + timedelta(seconds=4))
    standalone_res, _ = tracker.evaluate(
        standalone, AgentPreferences(enabled=True, enabled_agents=("claude_code",)), t0 + timedelta(seconds=6)
    )
    assert len(standalone_res) == 1 and standalone_res[0].host_app == ""


def test_hook_subagent_inherits_orca_context_and_rollup_preserves_host() -> None:
    now = datetime(2026, 12, 17, 12, 0, 0, tzinfo=UTC)
    prefs = AgentPreferences(enabled=True, enabled_agents=("claude_code",))
    main_hook = AgentSession(
        agent_id="claude_code", label="Claude Code", phase="running", source="hook",
        session_key="hook:claude_code:cl-main-1111", updated_at=now, started_at=now,
    )
    sub_hook = AgentSession(
        agent_id="claude_code", label="Claude Code", phase="running", source="hook",
        session_key="hook:claude_code:cl-main-1111:sub:sub-1", updated_at=now, started_at=now,
        is_subagent=True, parent_session_id="cl-main-1111", subagent_id="sub-1", subagent_type="Explore",
    )
    main_log = AgentSession(
        agent_id="claude_code", label="Claude Code", phase="running", source="session_log",
        session_key="log:claude_code:cl-main-1111", updated_at=now, started_at=now,
        host_app="orca", workspace_label="Email-Bot",
    )
    sub_log = AgentSession(
        agent_id="claude_code", label="Claude Code", phase="running", source="session_log",
        session_key="log:claude_code:cl-main-1111:sub:sub-1", updated_at=now, started_at=now,
        is_subagent=True, parent_session_id="cl-main-1111", subagent_id="sub-1",
        host_app="orca", workspace_label="Email-Bot",
    )
    snap = merge_agent_signals((main_hook, sub_hook), (), prefs, None, now, log_sessions=[main_log, sub_log])
    by_key = {s.session_key: s for s in snap.sessions}
    assert by_key[main_hook.session_key].host_app == "orca"
    assert by_key[main_hook.session_key].workspace_label == "Email-Bot"
    assert by_key[sub_hook.session_key].host_app == "orca"
    assert by_key[sub_hook.session_key].workspace_label == "Email-Bot"

    # Rollup preserves host="orca" separately from host=None
    u = TokenUsageBreakdown(input_tokens=100, output_tokens=20)
    e1 = MeteredLedgerEvent(
        event_id="e1", timestamp=now, account_id="local_claude_log",
        provider="openai_compatible", model="claude-sonnet-4-6", usage=u,
        estimated_cost=None, cache_saved_cost=None,
        currency="USD", source="local_log", host="orca",
    )
    e2 = MeteredLedgerEvent(
        event_id="e2", timestamp=now, account_id="local_claude_log",
        provider="openai_compatible", model="claude-sonnet-4-6", usage=u,
        estimated_cost=None, cache_saved_cost=None,
        currency="USD", source="local_log", host=None,
    )
    rolled = _rollup_metered_events([e1, e2])
    assert sorted(r.host or "" for r in rolled) == ["", "orca"]

    # UI _group_shape invalidates cache when host_app flips "" <-> "orca"
    dummy_app = type("A", (), {"colors": {}})()
    g1 = group_agent_sessions(merge_agent_signals((main_hook,), (), prefs, None, now), include_idle=True)[0]
    g2 = group_agent_sessions(merge_agent_signals((), (), prefs, None, now, log_sessions=[main_log]), include_idle=True)[0]
    assert _group_shape(dummy_app, g1, False, scale=1.0) != _group_shape(dummy_app, g2, False, scale=1.0)
