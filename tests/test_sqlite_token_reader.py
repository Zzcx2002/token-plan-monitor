"""Tests for SqliteSessionTokenReader (MiMo Code & OpenCode SQLite token logs)."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

import token_plan_monitor.metered.log_reader as mlr
from token_plan_monitor.core.orca_discovery import OrcaDiscoveryCache, OrcaSessionIndex, OrcaSessionInfo
from token_plan_monitor.metered.log_line_parsers import (
    MIMOCODE_LOG_ACCOUNT_ID,
    OPENCODE_LOG_ACCOUNT_ID,
)
from token_plan_monitor.metered.log_reader import MeteredLogReader
from token_plan_monitor.metered.models import MeteredLogReaderConfig
from token_plan_monitor.metered.sqlite_log_reader import SqliteSessionTokenReader


def _init_opencode_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT, time_updated INTEGER)")
    conn.execute(
        "CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER, time_updated INTEGER, data TEXT)"
    )
    conn.commit()
    return conn


def test_sqlite_reader_incremental_idempotent_rollback_and_orca_host(tmp_path: Path) -> None:
    db_path = tmp_path / "mimocode.db"
    conn = _init_opencode_db(db_path)
    t0 = 1797413200000
    conn.execute("INSERT INTO session VALUES (?, ?, ?)", ("ses_orca_1", "C:/Users/demo/orca/workspaces/app/v1", t0))
    conn.execute("INSERT INTO session VALUES (?, ?, ?)", ("ses_direct_1", "C:/Users/demo/work/direct", t0))

    # 1. User message (ignored)
    conn.execute(
        "INSERT INTO message VALUES (?, ?, ?, ?, ?)",
        ("msg_user", "ses_orca_1", t0, t0 + 10, json.dumps({"role": "user"})),
    )
    # 2. Unfinished streaming assistant message (held back)
    conn.execute(
        "INSERT INTO message VALUES (?, ?, ?, ?, ?)",
        (
            "msg_streaming",
            "ses_orca_1",
            t0 + 20,
            t0 + 30,
            json.dumps({
                "role": "assistant",
                "modelID": "mimo-v2.6-flash",
                "tokens": {"input": 100, "output": 5, "reasoning": 0, "cache": {"read": 0, "write": 0}},
            }),
        ),
    )
    # 3. Finalized assistant message
    conn.execute(
        "INSERT INTO message VALUES (?, ?, ?, ?, ?)",
        (
            "msg_done_1",
            "ses_orca_1",
            t0 + 5,
            t0 + 15,
            json.dumps({
                "role": "assistant",
                "modelID": "mimo-v2.6-flash",
                "finish": "stop",
                "time": {"created": t0 + 5, "completed": t0 + 15},
                "tokens": {"input": 800, "output": 200, "reasoning": 50, "cache": {"read": 400, "write": 20}},
            }),
        ),
    )
    conn.commit()

    index = OrcaSessionIndex(
        (OrcaSessionInfo(orca_session_id="o1", agent_id="mimo_code", native_session_ids=("ses_orca_1",)),),
    )
    reader = SqliteSessionTokenReader()

    evs1, dirty1 = reader.poll_db(db_path, kind="mimo_code", overrides=(), orca_index=index)
    assert dirty1 is True
    assert len(evs1) == 1
    ev = evs1[0]
    assert ev.account_id == MIMOCODE_LOG_ACCOUNT_ID
    assert ev.model == "mimo-v2.6-flash"
    assert ev.host == "orca"
    assert ev.usage.input_tokens == 800
    assert ev.usage.output_tokens == 200
    assert ev.usage.reasoning_tokens == 50
    assert ev.usage.cache_read_tokens == 400
    assert ev.usage.cache_write_tokens == 20
    assert ev.usage.reasoning_included_in_output is False

    # Same signature -> zero reopen / zero events
    evs_noop, dirty_noop = reader.poll_db(db_path, kind="mimo_code", overrides=(), orca_index=index)
    assert evs_noop == [] and dirty_noop is False

    # Snapshot cursor before finishing streaming message; test rollback restores replayability
    snap = reader.snapshot_cursors()
    conn.execute(
        "UPDATE message SET time_updated = ?, data = ? WHERE id = ?",
        (
            t0 + 100,
            json.dumps({
                "role": "assistant",
                "modelID": "mimo-v2.6-flash",
                "finish": "stop",
                "time": {"created": t0 + 20, "completed": t0 + 100},
                "tokens": {"input": 500, "output": 90, "reasoning": 10, "cache": {"read": 100, "write": 0}},
            }),
            "msg_streaming",
        ),
    )
    conn.commit()
    evs2, _ = reader.poll_db(db_path, kind="mimo_code", overrides=(), orca_index=index)
    assert len(evs2) == 1 and evs2[0].usage.output_tokens == 90

    reader.restore_cursors(snap)
    evs2_replayed, _ = reader.poll_db(db_path, kind="mimo_code", overrides=(), orca_index=index)
    assert len(evs2_replayed) == 1 and evs2_replayed[0].event_id == evs2[0].event_id

    # Cursor serialization round-trip preserves watermark across restarts
    dumped = reader.dump_cursors()
    reader2 = SqliteSessionTokenReader()
    reader2.load_cursors(dumped)
    conn.execute(
        "INSERT INTO message VALUES (?, ?, ?, ?, ?)",
        (
            "msg_direct",
            "ses_direct_1",
            t0 + 200,
            t0 + 220,
            json.dumps({
                "role": "assistant",
                "modelID": "opencode-sonnet",
                "finish": "stop",
                "tokens": {"input": 120, "output": 30, "reasoning": 0, "cache": {"read": 0, "write": 0}},
            }),
        ),
    )
    conn.commit()
    evs3, _ = reader2.poll_db(db_path, kind="opencode", overrides=(), orca_index=index)
    assert len(evs3) == 1
    assert evs3[0].account_id == OPENCODE_LOG_ACCOUNT_ID
    assert evs3[0].host is None
    conn.close()


def test_sqlite_reader_backlog_unfinished_abandoned_and_non_emitting_rows(tmp_path: Path) -> None:
    db_path = tmp_path / "mimo_backlog.db"
    conn = _init_opencode_db(db_path)
    t0 = 1797413200000
    conn.execute("INSERT INTO session VALUES (?, ?, ?)", ("ses_b", "C:/Users/demo/work/b", t0))

    # Row 1: abandoned unfinished assistant message at T1
    conn.execute(
        "INSERT INTO message VALUES (?, ?, ?, ?, ?)",
        ("msg_abandoned", "ses_b", t0, t0 + 1, json.dumps({"role": "assistant", "tokens": {"input": 10, "output": 1}})),
    )
    # Rows 2..502: 501 user messages followed by 1 finalized assistant message at index 503
    for i in range(501):
        conn.execute(
            "INSERT INTO message VALUES (?, ?, ?, ?, ?)",
            (f"msg_user_{i:04d}", "ses_b", t0 + 2 + i, t0 + 2 + i, json.dumps({"role": "user"})),
        )
    conn.execute(
        "INSERT INTO message VALUES (?, ?, ?, ?, ?)",
        (
            "msg_final_503",
            "ses_b",
            t0 + 600,
            t0 + 600,
            json.dumps({
                "role": "assistant",
                "modelID": "mimo-v2.6-pro",
                "finish": "stop",
                "tokens": {"input": 300, "output": 40, "reasoning": 0, "cache": {"read": 0, "write": 0}},
            }),
        ),
    )
    conn.commit()

    reader = SqliteSessionTokenReader()
    # Poll 1 drains first 500 rows (hits _MAX_ROWS_PER_POLL, stores pending msg_abandoned, advances keyset)
    evs1, _ = reader.poll_db(db_path, kind="mimo_code", overrides=())
    assert evs1 == []

    # Poll 2 drains rows 501..503 (must NOT livelock on msg_abandoned or user rows!)
    evs2, _ = reader.poll_db(db_path, kind="mimo_code", overrides=())
    assert len(evs2) == 1
    assert evs2[0].request_id == "msg_final_503"

    # Subsequent DB touch must NOT re-emit msg_final_503
    conn.execute(
        "INSERT INTO message VALUES (?, ?, ?, ?, ?)",
        ("msg_user_tail", "ses_b", t0 + 700, t0 + 700, json.dumps({"role": "user"})),
    )
    conn.commit()
    evs3, _ = reader.poll_db(db_path, kind="mimo_code", overrides=())
    assert evs3 == []
    conn.close()


def test_metered_log_reader_polls_default_sqlite_when_orca_absent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    mimo_db = tmp_path / "mimocode.db"
    oc_db = tmp_path / "opencode.db"
    conn = _init_opencode_db(mimo_db)
    t0 = 1797413200000
    conn.execute("INSERT INTO session VALUES (?, ?, ?)", ("ses_standalone", "C:/Users/demo/proj", t0))
    conn.execute(
        "INSERT INTO message VALUES (?, ?, ?, ?, ?)",
        (
            "msg_standalone_1",
            "ses_standalone",
            t0,
            t0 + 10,
            json.dumps({
                "role": "assistant",
                "modelID": "mimo-v2.6-pro",
                "finish": "stop",
                "tokens": {"input": 250, "output": 50, "reasoning": 0, "cache": {"read": 0, "write": 0}},
            }),
        ),
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(mlr, "default_sqlite_agent_db_paths", lambda: (mimo_db, oc_db))
    monkeypatch.setattr(mlr, "default_hermes_db_paths", lambda: ())
    monkeypatch.setattr(mlr, "default_openclaw_roots", lambda: ())
    monkeypatch.setattr(
        mlr,
        "default_agent_log_roots",
        lambda: (tmp_path / "missing_cl", tmp_path / "missing_cx", tmp_path / "missing_agy"),
    )
    cache = OrcaDiscoveryCache(user_data_dir=tmp_path / "no_orca")
    reader = MeteredLogReader(cursor_path=tmp_path / "cursors.json", orca_discovery=cache)
    events = reader.poll(MeteredLogReaderConfig())
    assert len(events) == 1
    assert events[0].account_id == MIMOCODE_LOG_ACCOUNT_ID
    assert events[0].host is None
