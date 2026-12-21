"""Tests for passive read-only watchers (Hermes, Trae CLI, Qoder, OpenClaw) and Orca integration."""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from token_plan_monitor.agent.extra_watchers import ExtraAgentWatchers
from token_plan_monitor.agent.log_watcher import AgentLogWatcher
from token_plan_monitor.agent.models import AgentPreferences
from token_plan_monitor.core.agent_log_common import (
    default_hermes_db_paths,
    default_openclaw_roots,
    default_qoder_log_roots,
    default_trae_db_paths,
)
from token_plan_monitor.core.orca_discovery import OrcaDiscoveryCache
from token_plan_monitor.core.orca_sqlite import normalize_orca_provider


def _set_mtime(path: Path, dt: datetime) -> None:
    ts = dt.timestamp()
    os.utime(path, (ts, ts))


def _create_hermes_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE sessions (
            id TEXT PRIMARY KEY,
            source TEXT,
            parent_session_id TEXT,
            started_at REAL,
            ended_at REAL,
            end_reason TEXT,
            cwd TEXT,
            last_activity_at REAL,
            last_activity_description TEXT
        );
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT,
            role TEXT,
            content TEXT,
            tool_name TEXT,
            finish_reason TEXT,
            timestamp REAL
        );
        CREATE TABLE session_turn_leases (
            conversation_id TEXT PRIMARY KEY,
            expires_at REAL
        );
        CREATE TABLE async_delegations (
            delegation_id TEXT PRIMARY KEY,
            origin_session_id TEXT,
            parent_session_id TEXT,
            state TEXT,
            dispatched_at REAL,
            completed_at REAL,
            updated_at REAL
        );
        """
    )
    return conn


def test_orca_provider_normalization_covers_new_agents() -> None:
    expected = {
        "hermes": "hermes",
        "hermes-agent": "hermes",
        "hermes-acp": "hermes",
        "trae": "trae",
        "trae-cli": "trae",
        "traex": "trae",
        "qoder": "qoder",
        "qodercli": "qoder",
        "qoderclicn": "qoder",
        "openclaw": "openclaw",
        "windsurf": "windsurf",
        "kiro": "kiro",
        "qwen": "qwen_code",
        "qwen-code": "qwen_code",
        "qwen_code": "qwen_code",
    }
    for raw, canonical in expected.items():
        assert normalize_orca_provider(raw) == canonical


def test_default_path_resolvers_honor_env_overrides(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    h_dir = tmp_path / "hermes_custom"
    t_dir = tmp_path / "trae_custom"
    q_dir = tmp_path / "qoder_custom"
    o_dir = tmp_path / "openclaw_custom"

    monkeypatch.setenv("HERMES_HOME", str(h_dir))
    monkeypatch.setenv("TRAE_HOME", str(t_dir))
    monkeypatch.setenv("QODER_HOME", str(q_dir))
    monkeypatch.setenv("OPENCLAW_HOME", str(o_dir))

    hermes_paths = default_hermes_db_paths()
    assert hermes_paths[0] == h_dir / "state.db"
    assert default_trae_db_paths() == (t_dir / "cli" / "state_5.sqlite",)
    assert default_qoder_log_roots() == (q_dir / "logs" / "sessions",)
    assert default_openclaw_roots() == (o_dir / "agents",)


def test_hermes_watcher_sessions_leases_delegations_and_privacy(tmp_path: Path) -> None:
    now = datetime(2026, 12, 21, 10, 0, 0, tzinfo=UTC)
    now_ts = now.timestamp()
    db_path = tmp_path / "hermes" / "state.db"
    secret_prompt = "TOP_SECRET_USER_PROMPT_9911"

    conn = _create_hermes_db(db_path)
    try:
        # 1. Active tool call session (recent last_activity_at, ended_at NULL)
        conn.execute(
            "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("sess-tool", "cli", None, now_ts - 40, None, None, str(tmp_path), now_ts - 5, secret_prompt),
        )
        conn.execute(
            "INSERT INTO messages (session_id, role, content, tool_name, finish_reason, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
            ("sess-tool", "assistant", secret_prompt, "terminal", "tool_calls", now_ts - 5),
        )
        # 2. Lease-active session even if last message was old
        conn.execute(
            "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("sess-lease", "acp", None, now_ts - 120, None, None, str(tmp_path), now_ts - 110, secret_prompt),
        )
        conn.execute(
            "INSERT INTO messages (session_id, role, content, tool_name, finish_reason, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
            ("sess-lease", "assistant", secret_prompt, None, "stop", now_ts - 110),
        )
        conn.execute("INSERT INTO session_turn_leases VALUES (?, ?)", ("sess-lease", now_ts + 30))
        # 3. Recently completed session (within 15s)
        conn.execute(
            "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("sess-done", "cli", None, now_ts - 60, now_ts - 6, "stop", str(tmp_path), now_ts - 6, secret_prompt),
        )
        conn.execute(
            "INSERT INTO messages (session_id, role, content, tool_name, finish_reason, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
            ("sess-done", "assistant", secret_prompt, None, "stop", now_ts - 6),
        )
        # 4. Expired completed session (>15s)
        conn.execute(
            "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("sess-old", "cli", None, now_ts - 90, now_ts - 30, "stop", str(tmp_path), now_ts - 30, secret_prompt),
        )
        # 5. Active & recently completed async delegations
        conn.execute(
            "INSERT INTO async_delegations VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("del-active", "sess-tool", "sess-tool", "running", now_ts - 20, None, now_ts - 3),
        )
        conn.execute(
            "INSERT INTO async_delegations VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("del-done", "sess-tool", "sess-tool", "completed", now_ts - 30, now_ts - 4, now_ts - 4),
        )
        conn.execute(
            "INSERT INTO async_delegations VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("del-old", "sess-tool", "sess-tool", "completed", now_ts - 90, now_ts - 40, now_ts - 40),
        )
        conn.commit()
    finally:
        conn.close()

    watcher = ExtraAgentWatchers(hermes_db_paths=(db_path,))
    prefs = AgentPreferences(enabled_agents=("hermes",))
    sessions = watcher.poll(prefs, now)
    by_key = {s.session_key: s for s in sessions}

    assert set(by_key) == {
        "log:hermes:sess-tool",
        "log:hermes:sess-lease",
        "log:hermes:sess-done",
        "log:hermes:sess-tool:sub:del-active",
        "log:hermes:sess-tool:sub:del-done",
    }
    assert by_key["log:hermes:sess-tool"].phase == "running"
    assert by_key["log:hermes:sess-tool"].detail == "执行 terminal"
    assert by_key["log:hermes:sess-lease"].phase == "running"
    assert by_key["log:hermes:sess-lease"].detail == "思考中"
    assert by_key["log:hermes:sess-done"].phase == "completed"
    assert by_key["log:hermes:sess-done"].detail == "回合已完成"

    sub_active = by_key["log:hermes:sess-tool:sub:del-active"]
    assert sub_active.is_subagent is True
    assert sub_active.parent_session_id == "sess-tool"
    assert sub_active.subagent_id == "del-active"
    assert sub_active.phase == "running"

    sub_done = by_key["log:hermes:sess-tool:sub:del-done"]
    assert sub_done.is_subagent is True
    assert sub_done.phase == "completed"

    # Privacy invariant: prompt text must never leak into any field
    for sess in sessions:
        assert secret_prompt not in sess.detail
        assert secret_prompt not in sess.label
        assert secret_prompt not in sess.session_key


def test_hermes_watcher_handles_missing_optional_tables(tmp_path: Path) -> None:
    now = datetime(2026, 12, 21, 10, 0, 0, tzinfo=UTC)
    now_ts = now.timestamp()
    db_path = tmp_path / "minimal_hermes.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, ended_at REAL, last_activity_at REAL)")
        conn.execute("INSERT INTO sessions VALUES (?, ?, ?)", ("s1", None, now_ts - 10))
        conn.commit()
    finally:
        conn.close()

    watcher = ExtraAgentWatchers(hermes_db_paths=(db_path,))
    sessions = watcher.poll(AgentPreferences(enabled_agents=("hermes",)), now)
    assert len(sessions) == 1
    assert sessions[0].agent_id == "hermes"
    assert sessions[0].phase == "running"
    assert sessions[0].detail == "思考中"


def test_hermes_watcher_turn_started_at_and_tool_vs_assistant_detail(tmp_path: Path) -> None:
    now = datetime(2026, 12, 21, 10, 0, 0, tzinfo=UTC)
    now_ts = now.timestamp()
    db_path = tmp_path / "hermes_turn.db"
    conn = _create_hermes_db(db_path)
    try:
        # 1. Multi-hour session whose latest message is a returned tool result
        conn.execute(
            "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("sess-long-tool", "feishu", None, now_ts - 7200, None, None, str(tmp_path), now_ts - 3, ""),
        )
        conn.execute(
            "INSERT INTO messages (session_id, role, content, tool_name, finish_reason, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
            ("sess-long-tool", "tool", "ok", "terminal", None, now_ts - 4),
        )
        # 2. Multi-hour session whose latest message is an assistant tool call
        conn.execute(
            "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("sess-long-asst", "acp", None, now_ts - 3600, None, None, str(tmp_path), now_ts - 2, ""),
        )
        conn.execute(
            "INSERT INTO messages (session_id, role, content, tool_name, finish_reason, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
            ("sess-long-asst", "assistant", "", "web_search", "tool_calls", now_ts - 5),
        )
        # 3. Fresh session started within lookback window keeps row.started_at
        conn.execute(
            "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("sess-fresh", "cli", None, now_ts - 30, None, None, str(tmp_path), now_ts - 2, ""),
        )
        conn.execute(
            "INSERT INTO messages (session_id, role, content, tool_name, finish_reason, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
            ("sess-fresh", "assistant", "", None, "tool_calls", now_ts - 3),
        )
        conn.commit()
    finally:
        conn.close()

    watcher = ExtraAgentWatchers(hermes_db_paths=(db_path,))
    sessions = watcher.poll(AgentPreferences(enabled_agents=("hermes",)), now)
    by_key = {s.session_key: s for s in sessions}

    long_tool = by_key["log:hermes:sess-long-tool"]
    assert long_tool.phase == "running"
    assert long_tool.detail == "思考中"
    assert long_tool.started_at == datetime.fromtimestamp(now_ts - 4, tz=UTC)

    long_asst = by_key["log:hermes:sess-long-asst"]
    assert long_asst.phase == "running"
    assert long_asst.detail == "执行 web_search"
    assert long_asst.started_at == datetime.fromtimestamp(now_ts - 5, tz=UTC)

    fresh = by_key["log:hermes:sess-fresh"]
    assert fresh.phase == "running"
    assert fresh.detail == "执行工具"
    assert fresh.started_at == datetime.fromtimestamp(now_ts - 30, tz=UTC)


def test_orca_discovery_discovers_hermes_home_and_enriches_session(tmp_path: Path) -> None:
    now = datetime(2026, 12, 21, 10, 0, 0, tzinfo=UTC)
    now_ts = now.timestamp()
    orca_dir = tmp_path / "orca"
    orca_dir.mkdir(parents=True)
    hermes_home = tmp_path / "hermes-home"
    hermes_db = hermes_home / "state.db"
    ws_path = tmp_path / "orca" / "workspaces" / "repo-a" / "w-hermes"
    ws_path.mkdir(parents=True)

    hconn = _create_hermes_db(hermes_db)
    try:
        hconn.execute(
            "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("hermes-native-1234", "acp", None, now_ts - 30, None, None, str(ws_path), now_ts - 4, ""),
        )
        hconn.execute(
            "INSERT INTO messages (session_id, role, content, tool_name, finish_reason, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
            ("hermes-native-1234", "user", "hi", None, None, now_ts - 4),
        )
        hconn.commit()
    finally:
        hconn.close()

    domain_db = orca_dir / "agent-session-domain.db"
    oconn = sqlite3.connect(domain_db)
    try:
        oconn.execute(
            "CREATE TABLE agent_session_records (session_id TEXT PRIMARY KEY, adopted_native_id TEXT, record_json TEXT)"
        )
        record = {
            "provider": "hermes-acp",
            "location": {"workspaceId": f"wt::{ws_path}"},
            "launchedAccount": {"accountHome": {"variable": "HERMES_HOME", "path": str(hermes_home)}},
            "updatedAt": int(now_ts * 1000),
        }
        oconn.execute(
            "INSERT INTO agent_session_records VALUES (?, ?, ?)",
            ("orca-s1", "hermes-native-1234", json.dumps(record)),
        )
        oconn.commit()
    finally:
        oconn.close()

    discovery = OrcaDiscoveryCache(user_data_dir=orca_dir)
    roots, _ = discovery.refresh_index()
    assert hermes_db in roots.hermes_db_paths

    watcher = AgentLogWatcher(
        claude_root=tmp_path / "empty_c",
        codex_root=tmp_path / "empty_x",
        antigravity_root=tmp_path / "empty_a",
        orca_discovery=discovery,
    )
    prefs = AgentPreferences(enabled_agents=("hermes",), monitor_orca_sessions=True)
    sessions = watcher.poll(prefs, now)
    hermes_sessions = [s for s in sessions if s.agent_id == "hermes"]
    assert len(hermes_sessions) == 1
    assert hermes_sessions[0].host_app == "orca"
    assert hermes_sessions[0].workspace_label == "w-hermes"
    assert hermes_sessions[0].phase == "running"


def test_trae_cli_watcher_threads_and_workflow_runs(tmp_path: Path) -> None:
    now = datetime(2026, 12, 21, 10, 0, 0, tzinfo=UTC)
    now_ts = now.timestamp()
    db_path = tmp_path / ".trae" / "cli" / "state_5.sqlite"
    db_path.parent.mkdir(parents=True)

    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE threads (
                id TEXT PRIMARY KEY,
                updated_at_ms INTEGER,
                cwd TEXT,
                attached_thread_parent_id TEXT
            );
            CREATE TABLE workflow_runs (
                run_id TEXT PRIMARY KEY,
                owner_thread_id TEXT,
                status TEXT,
                current_phase TEXT,
                updated_at REAL
            );
            """
        )
        # Active workflow run
        conn.execute("INSERT INTO threads VALUES (?, ?, ?, ?)", ("th-wf", int((now_ts - 10) * 1000), str(tmp_path), None))
        conn.execute("INSERT INTO workflow_runs VALUES (?, ?, ?, ?, ?)", ("wf-1", "th-wf", "running", "patching", now_ts - 8))
        # Recently completed workflow run
        conn.execute("INSERT INTO workflow_runs VALUES (?, ?, ?, ?, ?)", ("wf-2", "th-done", "succeeded", "verify", now_ts - 5))
        # Expired completed workflow run (>15s)
        conn.execute("INSERT INTO workflow_runs VALUES (?, ?, ?, ?, ?)", ("wf-old", "th-old-wf", "completed", "done", now_ts - 30))
        # Active standalone thread (within 60s)
        conn.execute("INSERT INTO threads VALUES (?, ?, ?, ?)", ("th-active", int((now_ts - 25) * 1000), str(tmp_path), None))
        # Active child thread (attached_thread_parent_id)
        conn.execute("INSERT INTO threads VALUES (?, ?, ?, ?)", ("th-child", int((now_ts - 12) * 1000), str(tmp_path), "th-active"))
        # Stale thread (>60s)
        conn.execute("INSERT INTO threads VALUES (?, ?, ?, ?)", ("th-stale", int((now_ts - 80) * 1000), str(tmp_path), None))
        conn.commit()
    finally:
        conn.close()

    watcher = ExtraAgentWatchers(trae_db_paths=(db_path,))
    sessions = watcher.poll(AgentPreferences(enabled_agents=("trae",)), now)
    by_key = {s.session_key: s for s in sessions}

    assert set(by_key) == {
        "log:trae:th-wf",
        "log:trae:th-done",
        "log:trae:th-active",
        "log:trae:th-active:sub:th-child",
    }
    assert by_key["log:trae:th-wf"].phase == "running"
    assert by_key["log:trae:th-wf"].detail == "执行 patching"
    assert by_key["log:trae:th-done"].phase == "completed"
    assert by_key["log:trae:th-active"].phase == "running"
    assert by_key["log:trae:th-active"].detail == "思考中"
    assert by_key["log:trae:th-active:sub:th-child"].is_subagent is True
    assert by_key["log:trae:th-active:sub:th-child"].parent_session_id == "th-active"


def test_trae_cli_watcher_handles_empty_db(tmp_path: Path) -> None:
    now = datetime(2026, 12, 21, 10, 0, 0, tzinfo=UTC)
    db_path = tmp_path / "empty_trae.sqlite"
    sqlite3.connect(db_path).close()

    watcher = ExtraAgentWatchers(trae_db_paths=(db_path,))
    assert watcher.poll(AgentPreferences(enabled_agents=("trae",)), now) == []


def test_qoder_jsonl_watcher_segments_and_privacy(tmp_path: Path) -> None:
    now = datetime(2026, 12, 21, 10, 0, 0, tzinfo=UTC)
    root = tmp_path / "sessions"
    secret = "SECRET_QODER_PAYLOAD_XYZ"

    # Active tool.started segment
    seg1 = root / "projA" / "q-sess-1" / "segments" / "seg001.jsonl"
    seg1.parent.mkdir(parents=True)
    seg1.write_text(
        json.dumps({"type": "turn.started", "turn_id": "t1", "ts": now.timestamp() - 10, "data": secret}) + "\n"
        + json.dumps({"type": "tool.started", "turn_id": "t1", "ts": now.timestamp() - 4, "data": secret}) + "\n",
        encoding="utf-8",
    )
    _set_mtime(seg1, now - timedelta(seconds=4))

    # Recently finished segment
    seg2 = root / "projA" / "q-sess-2" / "segments" / "seg002.jsonl"
    seg2.parent.mkdir(parents=True)
    seg2.write_text(
        json.dumps({"type": "turn.finished", "turn_id": "t2", "ts": now.timestamp() - 5, "content": secret}) + "\n",
        encoding="utf-8",
    )
    _set_mtime(seg2, now - timedelta(seconds=5))

    # Expired finished segment (>15s)
    seg3 = root / "projA" / "q-sess-3" / "segments" / "seg003.jsonl"
    seg3.parent.mkdir(parents=True)
    seg3.write_text(
        json.dumps({"type": "session.phase.finished", "turn_id": "t3", "ts": now.timestamp() - 25}) + "\n",
        encoding="utf-8",
    )
    _set_mtime(seg3, now - timedelta(seconds=25))

    # Non-segment jsonl ignored
    other = root / "projA" / "q-sess-4" / "metadata.jsonl"
    other.parent.mkdir(parents=True)
    other.write_text(json.dumps({"type": "turn.started"}) + "\n", encoding="utf-8")
    _set_mtime(other, now - timedelta(seconds=2))

    watcher = ExtraAgentWatchers(qoder_log_roots=(root,))
    sessions = watcher.poll(AgentPreferences(enabled_agents=("qoder",)), now)
    by_key = {s.session_key: s for s in sessions}

    assert set(by_key) == {"log:qoder:q-sess-1", "log:qoder:q-sess-2"}
    assert by_key["log:qoder:q-sess-1"].phase == "running"
    assert by_key["log:qoder:q-sess-1"].detail == "执行工具"
    assert by_key["log:qoder:q-sess-2"].phase == "completed"
    assert by_key["log:qoder:q-sess-2"].detail == "回合已完成"
    for sess in sessions:
        assert secret not in sess.detail


def test_openclaw_watcher_trajectory_and_session_jsonl(tmp_path: Path) -> None:
    now = datetime(2026, 12, 21, 10, 0, 0, tzinfo=UTC)
    root = tmp_path / "agents"
    sess_dir = root / "default" / "sessions"
    sess_dir.mkdir(parents=True)
    secret = "SECRET_OPENCLAW_TEXT_777"

    # 1. Trajectory running
    traj_run = sess_dir / "oc-traj-run.trajectory.jsonl"
    traj_run.write_text(
        json.dumps({"type": "prompt.submitted", "prompt": secret}) + "\n",
        encoding="utf-8",
    )
    _set_mtime(traj_run, now - timedelta(seconds=6))

    # 2. Trajectory completed (within 15s)
    traj_done = sess_dir / "oc-traj-done.trajectory.jsonl"
    traj_done.write_text(
        json.dumps({"type": "context.compiled"}) + "\n"
        + json.dumps({"type": "model.completed"}) + "\n",
        encoding="utf-8",
    )
    _set_mtime(traj_done, now - timedelta(seconds=5))

    # 3. Session JSONL with toolUse -> running ("执行工具")
    sess_tool = sess_dir / "oc-tool.jsonl"
    sess_tool.write_text(
        json.dumps({"type": "message", "message": {"role": "user", "content": secret}}) + "\n"
        + json.dumps({"type": "message", "message": {"role": "assistant", "stopReason": "toolUse", "content": secret}}) + "\n",
        encoding="utf-8",
    )
    _set_mtime(sess_tool, now - timedelta(seconds=3))

    # 4. Session JSONL with toolResult -> running ("思考中")
    sess_tr = sess_dir / "oc-toolres.jsonl"
    sess_tr.write_text(
        json.dumps({"type": "message", "message": {"role": "toolResult", "content": secret}}) + "\n",
        encoding="utf-8",
    )
    _set_mtime(sess_tr, now - timedelta(seconds=4))

    # 5. Session JSONL with stop -> completed (within 15s)
    sess_stop = sess_dir / "oc-stop.jsonl"
    sess_stop.write_text(
        json.dumps({"type": "message", "message": {"role": "assistant", "stopReason": "stop", "content": secret}}) + "\n",
        encoding="utf-8",
    )
    _set_mtime(sess_stop, now - timedelta(seconds=4))

    # 6. Session JSONL with expired stop (>15s) -> omitted
    sess_old = sess_dir / "oc-old.jsonl"
    sess_old.write_text(
        json.dumps({"type": "message", "message": {"role": "assistant", "stopReason": "stop"}}) + "\n",
        encoding="utf-8",
    )
    _set_mtime(sess_old, now - timedelta(seconds=30))

    watcher = ExtraAgentWatchers(openclaw_roots=(root,))
    sessions = watcher.poll(AgentPreferences(enabled_agents=("openclaw",)), now)
    by_key = {s.session_key: s for s in sessions}

    assert set(by_key) == {
        "log:openclaw:oc-traj-run",
        "log:openclaw:oc-traj-done",
        "log:openclaw:oc-tool",
        "log:openclaw:oc-toolres",
        "log:openclaw:oc-stop",
    }
    assert by_key["log:openclaw:oc-traj-run"].phase == "running"
    assert by_key["log:openclaw:oc-traj-run"].detail == "思考中"
    assert by_key["log:openclaw:oc-traj-done"].phase == "completed"
    assert by_key["log:openclaw:oc-tool"].phase == "running"
    assert by_key["log:openclaw:oc-tool"].detail == "执行工具"
    assert by_key["log:openclaw:oc-toolres"].phase == "running"
    assert by_key["log:openclaw:oc-toolres"].detail == "思考中"
    assert by_key["log:openclaw:oc-stop"].phase == "completed"
    for sess in sessions:
        assert secret not in sess.detail


def test_extra_watchers_skip_unsafe_paths(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    now = datetime(2026, 12, 21, 10, 0, 0, tzinfo=UTC)
    now_ts = now.timestamp()
    hermes_db = tmp_path / "hermes.db"
    conn = _create_hermes_db(hermes_db)
    conn.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", ("s1", "cli", None, now_ts - 5, None, None, "", now_ts - 2, ""))
    conn.commit()
    conn.close()

    qoder_root = tmp_path / "qoder"
    seg = qoder_root / "p" / "s1" / "segments" / "a.jsonl"
    seg.parent.mkdir(parents=True)
    seg.write_text(json.dumps({"type": "turn.started"}) + "\n", encoding="utf-8")
    _set_mtime(seg, now - timedelta(seconds=2))

    import token_plan_monitor.agent.extra_watchers as ew_mod

    monkeypatch.setattr(ew_mod, "is_unsafe_path", lambda p: p in (hermes_db, qoder_root))
    watcher = ExtraAgentWatchers(hermes_db_paths=(hermes_db,), qoder_log_roots=(qoder_root,))
    assert watcher.poll(AgentPreferences(enabled_agents=("hermes", "qoder")), now) == []


def test_log_watcher_test_isolation_skips_default_extra_roots(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import token_plan_monitor.agent.extra_watchers as ew_mod

    called = {"count": 0}

    def _boom() -> tuple[Path, ...]:
        called["count"] += 1
        return (tmp_path / "should_not_be_used",)

    monkeypatch.setattr(ew_mod, "default_hermes_db_paths", _boom)
    monkeypatch.setattr(ew_mod, "default_trae_db_paths", _boom)
    monkeypatch.setattr(ew_mod, "default_qoder_log_roots", _boom)
    monkeypatch.setattr(ew_mod, "default_openclaw_roots", _boom)

    watcher = AgentLogWatcher(
        claude_root=tmp_path / "claude",
        codex_root=tmp_path / "codex",
        antigravity_root=tmp_path / "agy",
    )
    assert called["count"] == 0
    assert watcher._extra_watchers._hermes_db_paths == ()
    assert watcher._extra_watchers._trae_db_paths == ()
    assert watcher._extra_watchers._qoder_log_roots == ()
    assert watcher._extra_watchers._openclaw_roots == ()
