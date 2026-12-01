from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from token_plan_monitor.agent_activity import AgentPreferences
from token_plan_monitor.agent_log_watcher import AgentLogWatcher


def _write_jsonl(path: Path, lines: list[dict], *, mtime: datetime) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(obj) for obj in lines) + "\n",
        encoding="utf-8",
    )
    ts = mtime.timestamp()
    os.utime(path, (ts, ts))
    return path


def _watcher(tmp_path: Path) -> AgentLogWatcher:
    return AgentLogWatcher(
        claude_root=tmp_path / "claude",
        codex_root=tmp_path / "codex",
        antigravity_root=tmp_path / "antigravity",
    )


def test_claude_log_states_ignore_trailing_metadata_and_expire(tmp_path: Path):
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    prefs = AgentPreferences()
    watcher = _watcher(tmp_path)
    log_file = tmp_path / "claude" / "proj" / "sess-abc.jsonl"

    # tool_use followed by trailing metadata (ai-title/mode) still reads as tool execution.
    _write_jsonl(
        log_file,
        [
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "stop_reason": "tool_use",
                    "content": [{"type": "tool_use", "name": "Write", "input": {"secret": "x"}}],
                },
            },
            {"type": "ai-title"},
            {"type": "mode"},
        ],
        mtime=now - timedelta(seconds=5),
    )
    sessions = watcher.poll(prefs, now)
    assert len(sessions) == 1
    assert sessions[0].agent_id == "claude_code"
    assert sessions[0].source == "session_log"
    assert sessions[0].phase == "running"
    assert sessions[0].detail == "执行 Write"
    assert "secret" not in sessions[0].detail

    # end_turn / turn_duration within 12s -> completed; beyond 12s -> hidden.
    _write_jsonl(
        log_file,
        [
            {"type": "assistant", "message": {"role": "assistant", "stop_reason": "end_turn"}},
            {"type": "system", "subtype": "turn_duration"},
        ],
        mtime=now - timedelta(seconds=4),
    )
    done_sessions = watcher.poll(prefs, now)
    assert len(done_sessions) == 1
    assert done_sessions[0].phase == "completed"

    assert watcher.poll(prefs, now + timedelta(seconds=15)) == []


def test_codex_log_states_and_cache_reuse(tmp_path: Path, monkeypatch):
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    prefs = AgentPreferences()
    watcher = _watcher(tmp_path)
    log_file = tmp_path / "codex" / "2026" / "rollout-1.jsonl"

    _write_jsonl(
        log_file,
        [
            {"type": "response_item", "payload": {"type": "function_call", "name": "shell_command"}},
            {"type": "token_usage_record"},
        ],
        mtime=now - timedelta(seconds=6),
    )
    sessions = watcher.poll(prefs, now)
    assert len(sessions) == 1
    assert sessions[0].agent_id == "codex"
    assert sessions[0].phase == "running"
    assert sessions[0].detail == "执行 shell_command"

    # Unchanged mtime+size must hit cache without calling _read_tail_dicts again.
    import token_plan_monitor.agent_log_watcher as mod

    def fail_read(*_a, **_kw):
        raise AssertionError("Should not re-read unchanged file")

    monkeypatch.setattr(mod, "_read_tail_dicts", fail_read)
    sessions2 = watcher.poll(prefs, now + timedelta(seconds=2))
    assert len(sessions2) == 1
    assert sessions2[0].started_at == sessions[0].started_at


def test_antigravity_transcript_states_and_corrupt_lines(tmp_path: Path):
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    prefs = AgentPreferences()
    watcher = _watcher(tmp_path)
    transcript = tmp_path / "antigravity" / "conv-1" / ".system_generated" / "logs" / "transcript.jsonl"
    transcript.parent.mkdir(parents=True, exist_ok=True)
    transcript.write_text(
        json.dumps({"type": "PLANNER_RESPONSE", "status": "DONE", "tool_calls": [{"name": "read"}]}) + "\n"
        + "{corrupt-json-line\n",
        encoding="utf-8",
    )
    ts = (now - timedelta(seconds=3)).timestamp()
    os.utime(transcript, (ts, ts))

    sessions = watcher.poll(prefs, now)
    assert len(sessions) == 1
    assert sessions[0].agent_id == "antigravity"
    assert sessions[0].phase == "running"
    assert sessions[0].detail == "执行工具"

    # Final PLANNER_RESPONSE with status=DONE and no tool_calls -> completed for <=10s.
    _write_jsonl(
        transcript,
        [{"type": "PLANNER_RESPONSE", "status": "DONE", "tool_calls": []}],
        mtime=now - timedelta(seconds=2),
    )
    done = watcher.poll(prefs, now)
    assert len(done) == 1
    assert done[0].phase == "completed"
    assert watcher.poll(prefs, now + timedelta(seconds=12)) == []


def test_codex_ignores_user_messages_and_trailing_token_count_and_retries_large_tail(tmp_path: Path, monkeypatch):
    from token_plan_monitor.agent_log_watcher import AgentLogWatcher

    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    prefs = AgentPreferences()
    watcher = _watcher(tmp_path)
    codex_file = tmp_path / "codex" / "2026" / "rollout-2.jsonl"

    # Developer/user context message should not register as assistant "回复中",
    # and trailing token_count after task_complete should keep "completed".
    _write_jsonl(
        codex_file,
        [
            {"type": "response_item", "payload": {"type": "message", "role": "developer", "content": "sys"}},
            {"type": "event_msg", "payload": {"type": "task_complete"}},
            {"type": "event_msg", "payload": {"type": "token_count"}},
        ],
        mtime=now - timedelta(seconds=3),
    )
    sessions = watcher.poll(prefs, now)
    assert len(sessions) == 1
    assert sessions[0].phase == "completed"

    # >TAIL_READ_BYTES single line followed by ignored progress record retries with larger window
    claude_file = tmp_path / "claude" / "proj" / "huge.jsonl"
    _write_jsonl(
        claude_file,
        [
            {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash"}]}},
            {"type": "progress", "padding": "x" * 70000},
        ],
        mtime=now - timedelta(seconds=2),
    )
    sessions2 = watcher.poll(prefs, now)
    assert any(s.agent_id == "claude_code" and s.phase == "running" for s in sessions2)

    # Env vars CLAUDE_CONFIG_DIR and CODEX_HOME are respected for default roots
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "custom-claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "custom-codex"))
    env_watcher = AgentLogWatcher()
    assert env_watcher.claude_root == tmp_path / "custom-claude" / "projects"
    assert env_watcher.codex_root == tmp_path / "custom-codex" / "sessions"
