"""Tests for read-only Orca local discovery, workspace mapping, and live activity probing."""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from token_plan_monitor.core import orca_discovery as od
from token_plan_monitor.core import orca_sqlite as osql


def _create_profile_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute(
        "CREATE TABLE profile_state_documents (domain TEXT PRIMARY KEY, payload TEXT NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE profile_state_document_parts (domain TEXT NOT NULL, part_key TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY (domain, part_key))"
    )
    conn.execute(
        "INSERT INTO profile_state_documents VALUES (?, ?)",
        (
            "folderWorkspaces",
            json.dumps([
                {"id": "fw-1", "name": "FallbackFolder", "folderPath": "C:/Users/demo/.orca/bots/b1"},
                {"id": "fw-2", "name": "PlainWorkspace", "folderPath": "C:/Users/demo/work/ws2"},
                {"id": "fw-home", "name": "HomeDir", "folderPath": str(Path.home())},
            ]),
        ),
    )
    conn.execute(
        "INSERT INTO profile_state_documents VALUES (?, ?)",
        (
            "bots",
            json.dumps([{"id": "b1", "name": "Analyzer-Fudan", "folderWorkspaceId": "fw-1"}]),
        ),
    )
    conn.execute(
        "INSERT INTO profile_state_documents VALUES (?, ?)",
        ("worktreeMeta", json.dumps({"repo1::E:/proj/wt1": {"displayName": "OldName"}})),
    )
    conn.execute(
        "INSERT INTO profile_state_document_parts VALUES (?, ?, ?)",
        ("worktreeMeta", json.dumps(["repo1::E:/proj/wt1"]), json.dumps({"displayName": "Audit Fix Branch"})),
    )
    conn.commit()
    conn.close()


def _create_domain_db(
    db_path: Path,
    *,
    sessions: list[tuple[str, str | None, dict]],
    journal_rows: list[tuple[str, str, str, int, float | None, dict]],
) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute(
        "CREATE TABLE agent_session_records (session_id TEXT PRIMARY KEY, adopted_native_id TEXT, record_json TEXT NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE journal_items ("
        "session_id TEXT NOT NULL, kind TEXT, lifecycle_state TEXT, ordinal INTEGER NOT NULL, "
        "turn_completed_at REAL, payload_json TEXT NOT NULL)"
    )
    for sid, native_id, rec in sessions:
        conn.execute(
            "INSERT INTO agent_session_records VALUES (?, ?, ?)",
            (sid, native_id, json.dumps(rec)),
        )
    for sid, kind, state, ordinal, completed_at, payload in journal_rows:
        conn.execute(
            "INSERT INTO journal_items VALUES (?, ?, ?, ?, ?, ?)",
            (sid, kind, state, ordinal, completed_at, json.dumps(payload)),
        )
    conn.commit()
    conn.close()


def test_default_orca_user_data_dir_platforms_and_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    custom = tmp_path / "custom-orca"
    custom.mkdir()
    monkeypatch.setenv("ORCA_USER_DATA_DIR", str(custom))
    assert od.default_orca_user_data_dir() == custom

    monkeypatch.delenv("ORCA_USER_DATA_DIR", raising=False)
    monkeypatch.setattr(sys, "platform", "darwin")
    assert od.default_orca_user_data_dir() == Path.home() / "Library" / "Application Support" / "orca"

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert od.default_orca_user_data_dir() == tmp_path / "xdg" / "orca"

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    assert od.default_orca_user_data_dir() == tmp_path / "appdata" / "orca"

    monkeypatch.setattr(osql, "is_unsafe_path", lambda _p: True)
    assert od.default_orca_user_data_dir() is None


def test_orca_discovery_roots_workspace_labels_live_activities_and_privacy(tmp_path: Path) -> None:
    orca_dir = tmp_path / "orca"
    orca_dir.mkdir()
    (orca_dir / "orca-profile-index.json").write_text(
        json.dumps({"activeProfileId": "prof-1"}), encoding="utf-8"
    )
    _create_profile_db(orca_dir / "profiles" / "prof-1" / "profile-state.db")

    # Isolated agy-sessions/*/brain + managed claude/codex homes + codex-runtime-home
    agy_brain = orca_dir / "agy-sessions" / "abc123" / "brain"
    agy_brain.mkdir(parents=True)
    claude_home = tmp_path / "managed-claude"
    (claude_home / "projects").mkdir(parents=True)
    codex_rt = orca_dir / "codex-runtime-home" / "home" / "sessions"
    codex_rt.mkdir(parents=True)

    now = datetime(2026, 12, 17, 12, 0, 0, tzinfo=UTC)
    now_ms = int(now.timestamp() * 1000)

    secret_prompt = "TOP_SECRET_USER_PROMPT_NEVER_LEAK"
    secret_plan = "SECRET_APPROVAL_PLAN_TEXT"

    sessions = [
        (
            "orca-agy-1",
            "conv-agy-11111111",
            {
                "provider": "antigravity",
                "location": {"workspaceId": "folder:fw-1"},
                "lease": {"claimStatus": "live"},
                "lastTurn": {"state": "open", "at": now_ms - 5000, "prompt": secret_prompt},
                "updatedAt": now_ms - 1000,
            },
        ),
        (
            "orca-claude-1",
            "cl-native-22222222",
            {
                "provider": "claude",
                "location": {"workspaceId": "repo1::E:/proj/wt1"},
                "accountHome": {"variable": "CLAUDE_CONFIG_DIR", "path": str(claude_home)},
                "lease": {"claimStatus": "live"},
                "lastTurn": {"state": "settled", "at": now_ms - 2000},
                "updatedAt": now_ms - 2000,
            },
        ),
        (
            "orca-mimo-1",
            "ses_mimo_33333333",
            {
                "provider": "mimo-code",
                "location": {"workspaceId": "folder:fw-2"},
                "lease": {"claimStatus": "released"},
                "lastTurn": {"state": "settled", "at": now_ms - 5000},
                "updatedAt": now_ms - 5000,
            },
        ),
    ]
    journal_rows = [
        (
            "orca-agy-1",
            "approval",
            "pending",
            10,
            None,
            {"body": {"displayName": "Bash", "subject": {"text": secret_plan}, "startedAt": now_ms - 4000}},
        ),
        (
            "orca-claude-1",
            "tool-call",
            "running",
            12,
            None,
            {"body": {"name": "Read", "input": {"file_path": secret_prompt}, "startedAt": now_ms - 3000}},
        ),
        (
            "orca-mimo-1",
            "turn",
            "completed",
            15,
            float(now_ms - 3000),
            {"body": {"startedAt": now_ms - 8000, "completedAt": now_ms - 3000}},
        ),
    ]
    _create_domain_db(orca_dir / "agent-session-domain.db", sessions=sessions, journal_rows=journal_rows)

    cache = od.OrcaDiscoveryCache(user_data_dir=orca_dir, index_ttl_seconds=60.0)
    roots, index = cache.refresh_index(now_mono=10.0)

    assert agy_brain in roots.antigravity_brain_roots
    assert (claude_home / "projects") in roots.claude_project_roots
    assert codex_rt in roots.codex_session_roots

    agy_info = index.lookup_by_native_id("antigravity", "conv-agy-11111111")
    assert agy_info is not None and agy_info.workspace_label == "Analyzer-Fudan"
    cl_info = index.lookup_by_native_id("claude_code", "cl-native")
    assert cl_info is not None and cl_info.workspace_label == "Audit Fix Branch"
    mc_info = index.lookup_by_native_id("mimo_code", "ses_mimo_33333333")
    assert mc_info is not None and mc_info.workspace_label == "PlainWorkspace"
    assert index.is_orca_managed_path(Path("C:/Users/demo/.orca/bots/b1"))
    assert not index.is_orca_managed_path(Path("C:/Users/demo/work/ws2"))
    assert not index.is_orca_managed_path(Path.home() / ".claude" / "projects" / "abc.jsonl")

    acts = {a.orca_session_id: a for a in cache.poll_live_activities(now)}
    assert acts["orca-agy-1"].phase == "waiting_approval"
    assert "Bash" in acts["orca-agy-1"].detail
    assert acts["orca-claude-1"].phase == "running"
    assert acts["orca-claude-1"].detail == "执行 Read"
    assert acts["orca-mimo-1"].phase == "completed"

    # Privacy check: no prompt/plan secrets anywhere in returned objects
    serialized = repr(acts) + repr(index.sessions_by_id)
    assert secret_prompt not in serialized
    assert secret_plan not in serialized

    # Expired completed turn (>15s) disappears; mtime cache skips redundant DB reopen
    later = now + timedelta(seconds=20)
    acts_later = {a.orca_session_id: a for a in cache.poll_live_activities(later)}
    assert "orca-mimo-1" not in acts_later


def test_orca_discovery_graceful_on_corrupt_db(tmp_path: Path) -> None:
    orca_dir = tmp_path / "orca-bad"
    orca_dir.mkdir()
    (orca_dir / "agent-session-domain.db").write_bytes(b"not-a-sqlite-db")
    cache = od.OrcaDiscoveryCache(user_data_dir=orca_dir)
    roots, index = cache.refresh_index(now_mono=1.0)
    assert roots.antigravity_brain_roots == ()
    assert index.sessions_by_id == {}
    assert cache.poll_live_activities(datetime.now(UTC)) == []


def test_orca_discovery_hardening_guards(tmp_path: Path) -> None:
    orca_dir = tmp_path / "orca"
    orca_dir.mkdir()
    # Path traversal in activeProfileId falls back safely
    (orca_dir / "orca-profile-index.json").write_text(
        json.dumps({"activeProfileId": "../../etc"}), encoding="utf-8"
    )
    assert od.OrcaDiscoveryCache(user_data_dir=orca_dir).refresh_index()[1].sessions_by_id == {}

    (orca_dir / "orca-profile-index.json").write_text(json.dumps({"activeProfileId": "p1"}), encoding="utf-8")
    _create_profile_db(orca_dir / "profiles" / "p1" / "profile-state.db")

    now = datetime(2026, 12, 17, 12, 0, 0, tzinfo=UTC)
    now_ms = int(now.timestamp() * 1000)
    dom_db = orca_dir / "agent-session-domain.db"
    sessions = [
        (
            "orca-chain",
            "new_handle_1234",
            {
                "provider": "claude",
                "providerHandleChain": [
                    {"handle": {"nativeId": "old_handle_0000"}},
                    {"handle": {"nativeId": "new_handle_1234"}},
                ],
                "location": {"workspaceId": "repo1::E:/my-non-orca-repo"},
                "lease": {"claimStatus": "released"},
                "lastTurn": {"state": "settled", "at": now_ms - 5000},
                "updatedAt": now_ms - 1000,
            },
        ),
        (
            "orca-stale-app",
            "conv-stale-99999999",
            {
                "provider": "antigravity",
                "lease": {"claimStatus": "live"},
                "lastTurn": {"state": "open", "at": now_ms - 2000},
                "updatedAt": now_ms - 1000,
            },
        ),
    ]
    journal_rows = [
        # Old approval before completed turn AND approved terminal approval must NOT yield waiting_approval
        ("orca-stale-app", "approval", "pending", 5, None, {"body": {"name": "Bash", "startedAt": now_ms - 4000}}),
        ("orca-stale-app", "turn", "completed", 10, float(now_ms - 1000), {"body": {"startedAt": now_ms - 5000}}),
        ("orca-stale-app", "approval", "approved", 12, None, {"body": {"name": "Edit", "startedAt": now_ms - 500}}),
    ]
    _create_domain_db(dom_db, sessions=sessions, journal_rows=journal_rows)

    cache = od.OrcaDiscoveryCache(user_data_dir=orca_dir)
    _roots, index = cache.refresh_index(now_mono=1.0)
    # Regular repo opened in Orca is NOT treated as exclusively Orca-managed path
    assert not index.is_orca_managed_path(Path("E:/my-non-orca-repo"))
    # Strict prefix delimiter avoids session-1 colliding with session-12
    strict_idx = od.OrcaSessionIndex(
        (od.OrcaSessionInfo(orca_session_id="o1", agent_id="claude_code", native_session_ids=("session-1234",)),)
    )
    assert strict_idx.lookup_by_native_id("claude_code", "session-1") is None
    assert strict_idx.lookup_by_native_id("claude_code", "session-1234") is not None

    acts = {a.orca_session_id: a for a in cache.poll_live_activities(now)}
    assert acts.get("orca-stale-app") is None or acts["orca-stale-app"].phase != "waiting_approval"
