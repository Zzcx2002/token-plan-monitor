from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from token_plan_monitor.agent.activity import AgentPreferences
from token_plan_monitor.agent.log_watcher import AgentLogWatcher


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
    import token_plan_monitor.agent.log_watcher as mod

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

    # Final PLANNER_RESPONSE with status=DONE and no tool_calls -> completed for <=15s.
    _write_jsonl(
        transcript,
        [{"type": "PLANNER_RESPONSE", "status": "DONE", "tool_calls": []}],
        mtime=now - timedelta(seconds=2),
    )
    done = watcher.poll(prefs, now)
    assert len(done) == 1
    assert done[0].phase == "completed"
    # Still visible at age 14s (<= ANTIGRAVITY_COMPLETED_TTL=15s), expired at 16s.
    still_done = watcher.poll(prefs, now + timedelta(seconds=12))
    assert len(still_done) == 1 and still_done[0].phase == "completed"
    assert watcher.poll(prefs, now + timedelta(seconds=14)) == []


def test_codex_ignores_user_messages_and_trailing_token_count_and_retries_large_tail(tmp_path: Path, monkeypatch):
    from token_plan_monitor.agent.log_watcher import AgentLogWatcher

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


def test_subagent_detection_across_claude_codex_and_antigravity_logs(tmp_path: Path):
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    prefs = AgentPreferences()
    watcher = _watcher(tmp_path)

    # 1. Claude Code subagent under <session>/subagents/agent-<id>.jsonl + .meta.json + sidechain
    claude_sub = tmp_path / "claude" / "proj" / "sess-parent-1" / "subagents" / "agent-a99.jsonl"
    _write_jsonl(
        claude_sub,
        [{
            "type": "assistant",
            "isSidechain": True,
            "sessionId": "sess-parent-1",
            "agentId": "a99",
            "message": {"stop_reason": "tool_use", "content": [{"type": "tool_use", "name": "Grep"}]},
        }],
        mtime=now - timedelta(seconds=2),
    )
    meta_file = claude_sub.with_name("agent-a99.meta.json")
    meta_file.write_text(json.dumps({"agentType": "Explore"}), encoding="utf-8")

    # 2. Codex subagent rollout with session_meta.payload.source.subagent.thread_spawn
    codex_main = tmp_path / "codex" / "2026" / "rollout-main.jsonl"
    _write_jsonl(
        codex_main,
        [
            {"type": "session_meta", "payload": {"id": "thr-main-1", "source": "cli"}},
            {"type": "event_msg", "payload": {"type": "task_started"}},
        ],
        mtime=now - timedelta(seconds=3),
    )
    codex_sub = tmp_path / "codex" / "2026" / "rollout-sub.jsonl"
    _write_jsonl(
        codex_sub,
        [
            {
                "type": "session_meta",
                "payload": {
                    "id": "thr-sub-1",
                    "source": {
                        "subagent": {
                            "thread_spawn": {
                                "parent_thread_id": "thr-main-1",
                                "depth": 1,
                                "agent_role": "worker",
                            }
                        }
                    },
                },
            },
            {"type": "response_item", "payload": {"type": "function_call", "name": "apply_patch"}},
        ],
        mtime=now - timedelta(seconds=2),
    )

    # 3. Antigravity parent transcript referencing sibling subagent conv_id via invoke_subagent
    agy_parent = tmp_path / "antigravity" / "conv-parent" / ".system_generated" / "logs" / "transcript.jsonl"
    _write_jsonl(
        agy_parent,
        [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT"},
            {
                "type": "PLANNER_RESPONSE",
                "status": "RUNNING",
                "tool_calls": [{"name": "invoke_subagent", "args": {"Role": "Codebase Researcher", "Prompt": "secret"}}],
            },
            {"type": "GENERIC", "text": "spawned conv-child-1"},
        ],
        mtime=now - timedelta(seconds=2),
    )
    agy_child = tmp_path / "antigravity" / "conv-child-1" / ".system_generated" / "logs" / "transcript.jsonl"
    _write_jsonl(
        agy_child,
        [
            {"type": "USER_INPUT", "source": "SUBAGENT_DELEGATION"},
            {"type": "PLANNER_RESPONSE", "status": "RUNNING", "tool_calls": [{"name": "read_file"}]},
        ],
        mtime=now - timedelta(seconds=1),
    )

    sessions = watcher.poll(prefs, now)
    claude_subs = [s for s in sessions if s.agent_id == "claude_code" and s.is_subagent]
    assert len(claude_subs) == 1
    assert claude_subs[0].parent_session_id == "sess-parent-1"
    assert claude_subs[0].subagent_id == "a99"
    assert claude_subs[0].subagent_type == "Explore"
    assert claude_subs[0].detail == "执行 Grep"

    codex_mains = [s for s in sessions if s.agent_id == "codex" and not s.is_subagent]
    codex_subs = [s for s in sessions if s.agent_id == "codex" and s.is_subagent]
    assert len(codex_mains) == 1
    assert len(codex_subs) == 1
    assert codex_subs[0].parent_session_id == "thr-main-1"
    assert codex_subs[0].subagent_type == "worker"

    agy_subs = [s for s in sessions if s.agent_id == "antigravity" and s.is_subagent]
    assert len(agy_subs) == 1
    assert agy_subs[0].parent_session_id == "conv-parent"
    assert agy_subs[0].subagent_type == "Codebase Researcher"
    assert "secret" not in agy_subs[0].detail


def test_antigravity_invoke_subagent_strips_json_quoted_role() -> None:
    from token_plan_monitor.agent.log_parsers import parse_antigravity_invocations

    line = json.dumps({
        "type": "PLANNER_RESPONSE",
        "tool_calls": [{"name": "invoke_subagent", "args": {"Role": '"Codebase Researcher"'}}],
    }).encode("utf-8") + b"\n"
    inv = parse_antigravity_invocations(line, skip_first_partial=False)
    assert len(inv) == 1
    assert inv[0][1] == "Codebase Researcher"


def test_antigravity_parallel_subagents_distinct_roles_and_cache(tmp_path: Path, monkeypatch):
    import token_plan_monitor.agent.log_watcher as mod

    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    prefs = AgentPreferences()
    watcher = _watcher(tmp_path)

    agy_parent = tmp_path / "antigravity" / "conv-main-9" / ".system_generated" / "logs" / "transcript.jsonl"
    _write_jsonl(
        agy_parent,
        [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT"},
            {
                "type": "PLANNER_RESPONSE",
                "status": "RUNNING",
                "tool_calls": [{"name": "invoke_subagent", "args": {"Role": "Codebase Researcher"}}],
            },
            {"type": "GENERIC", "text": "spawned conv-sub-alpha"},
            {
                "type": "PLANNER_RESPONSE",
                "status": "RUNNING",
                "tool_calls": [{"name": "invoke_subagent", "args": {"Role": "Browser Operator"}}],
            },
            {"type": "GENERIC", "text": "spawned conv-sub-beta"},
        ],
        mtime=now - timedelta(seconds=3),
    )
    for sub_id in ("conv-sub-alpha", "conv-sub-beta"):
        _write_jsonl(
            tmp_path / "antigravity" / sub_id / ".system_generated" / "logs" / "transcript.jsonl",
            [
                {"type": "USER_INPUT", "source": "SUBAGENT_DELEGATION"},
                {"type": "PLANNER_RESPONSE", "status": "RUNNING", "tool_calls": [{"name": "read_file"}]},
            ],
            mtime=now - timedelta(seconds=1),
        )

    sessions = watcher.poll(prefs, now)
    by_sub = {s.subagent_id: s for s in sessions if s.agent_id == "antigravity" and s.is_subagent}
    assert by_sub["conv-sub-alpha"].subagent_type == "Codebase Researcher"
    assert by_sub["conv-sub-beta"].subagent_type == "Browser Operator"

    # Unchanged files must hit _agy_invoke_cache without re-reading raw tail bytes.
    def fail_raw_read(*_a, **_kw):
        raise AssertionError("Should not re-read unchanged Antigravity transcript")

    monkeypatch.setattr(mod, "_read_raw_tail_bytes", fail_raw_read)
    sessions2 = watcher.poll(prefs, now + timedelta(seconds=1))
    assert len([s for s in sessions2 if s.agent_id == "antigravity" and s.is_subagent]) == 2


def test_log_watcher_extracts_turn_start_timestamp_and_clamps_out_of_range(tmp_path: Path):
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    prefs = AgentPreferences()
    watcher = _watcher(tmp_path)

    # 1. Claude: true turn start after previous end_turn boundary
    claude_turn_start = now - timedelta(seconds=90)
    _write_jsonl(
        tmp_path / "claude" / "proj" / "sess-ts.jsonl",
        [
            {"type": "assistant", "timestamp": (now - timedelta(seconds=300)).isoformat(),
             "message": {"role": "assistant", "stop_reason": "end_turn"}},
            {"type": "user", "timestamp": claude_turn_start.isoformat()},
            {"type": "assistant", "timestamp": (now - timedelta(seconds=5)).isoformat(),
             "message": {"role": "assistant", "stop_reason": "tool_use",
                         "content": [{"type": "tool_use", "name": "Read"}]}},
        ],
        mtime=now - timedelta(seconds=5),
    )

    # 2. Codex: true turn start from task_started after previous task_complete
    codex_turn_start = now - timedelta(seconds=75)
    _write_jsonl(
        tmp_path / "codex" / "2026" / "rollout-ts.jsonl",
        [
            {"type": "event_msg", "timestamp": (now - timedelta(seconds=400)).isoformat(),
             "payload": {"type": "task_complete"}},
            {"type": "event_msg", "timestamp": codex_turn_start.isoformat(),
             "payload": {"type": "task_started"}},
            {"type": "response_item", "timestamp": (now - timedelta(seconds=4)).isoformat(),
             "payload": {"type": "function_call", "name": "shell_command"}},
        ],
        mtime=now - timedelta(seconds=4),
    )

    # 3. Antigravity: true turn start from USER_INPUT after previous DONE response
    agy_turn_start = now - timedelta(seconds=60)
    _write_jsonl(
        tmp_path / "antigravity" / "conv-ts-1" / ".system_generated" / "logs" / "transcript.jsonl",
        [
            {"type": "PLANNER_RESPONSE", "timestamp": (now - timedelta(seconds=500)).isoformat(),
             "status": "DONE", "tool_calls": []},
            {"type": "USER_INPUT", "timestamp": agy_turn_start.isoformat(), "source": "USER_EXPLICIT"},
            {"type": "PLANNER_RESPONSE", "timestamp": (now - timedelta(seconds=3)).isoformat(),
             "status": "RUNNING", "tool_calls": [{"name": "read_file"}]},
        ],
        mtime=now - timedelta(seconds=3),
    )

    # 4. Out-of-range (>2h old) timestamp falls back safely to file mtime
    stale_mtime = now - timedelta(seconds=4)
    _write_jsonl(
        tmp_path / "claude" / "proj" / "sess-old-ts.jsonl",
        [
            {"type": "assistant", "timestamp": (now - timedelta(hours=3)).isoformat(),
             "message": {"role": "assistant", "stop_reason": "tool_use",
                         "content": [{"type": "tool_use", "name": "Grep"}]}},
        ],
        mtime=stale_mtime,
    )

    sessions = watcher.poll(prefs, now)
    by_key = {s.session_key: s for s in sessions}
    assert by_key["log:claude_code:sess-ts"].started_at == claude_turn_start
    assert by_key["log:codex:rollout-ts"].started_at == codex_turn_start
    assert by_key["log:antigravity:conv-ts-1"].started_at == agy_turn_start
    clamped_start = by_key["log:claude_code:sess-old-ts"].started_at
    assert clamped_start is not None
    assert abs((clamped_start - stale_mtime).total_seconds()) < 0.01


def test_antigravity_subagent_cross_link_preserves_original_started_at(tmp_path: Path):
    t0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    t1 = t0 + timedelta(seconds=15)
    prefs = AgentPreferences()
    watcher = _watcher(tmp_path)

    sub_path = tmp_path / "antigravity" / "conv-sub-1234" / ".system_generated" / "logs" / "transcript.jsonl"
    _write_jsonl(
        sub_path,
        [{"type": "PLANNER_RESPONSE", "status": "RUNNING", "tool_calls": [{"name": "read_file"}]}],
        mtime=t0,
    )

    # Poll 1: discovered first as standalone main session at t0
    sessions1 = watcher.poll(prefs, t0)
    assert len(sessions1) == 1
    assert sessions1[0].is_subagent is False
    assert sessions1[0].session_key == "log:antigravity:conv-sub-1234"
    assert sessions1[0].started_at == t0

    # Poll 2 at t1: parent now cross-links conv-sub-1234 and subagent mtime advances to t1
    parent_path = tmp_path / "antigravity" / "conv-main-1234" / ".system_generated" / "logs" / "transcript.jsonl"
    _write_jsonl(
        parent_path,
        [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT"},
            {"type": "PLANNER_RESPONSE", "status": "RUNNING",
             "tool_calls": [{"name": "invoke_subagent", "args": {"Role": "Codebase Researcher"}}]},
            {"type": "GENERIC", "text": "spawned conv-sub-1234"},
        ],
        mtime=t1,
    )
    _write_jsonl(
        sub_path,
        [
            {"type": "PLANNER_RESPONSE", "status": "RUNNING", "tool_calls": [{"name": "read_file"}]},
            {"type": "PLANNER_RESPONSE", "status": "RUNNING", "tool_calls": [{"name": "edit_file"}]},
        ],
        mtime=t1,
    )

    sessions2 = watcher.poll(prefs, t1)
    subs = [s for s in sessions2 if s.agent_id == "antigravity" and s.is_subagent]
    assert len(subs) == 1
    assert subs[0].parent_session_id == "conv-main-1234"
    assert subs[0].subagent_id == "conv-sub-1234"
    assert subs[0].started_at == t0


def test_codex_head_cache_skips_reread_on_append_above_4kb(tmp_path: Path, monkeypatch):
    import token_plan_monitor.agent.log_watcher as mod

    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    prefs = AgentPreferences()
    watcher = _watcher(tmp_path)
    log_file = tmp_path / "codex" / "2026" / "rollout-4kb.jsonl"

    _write_jsonl(
        log_file,
        [
            {"type": "session_meta", "payload": {"id": "thr-4kb-1", "source": "cli"}},
            {"type": "event_msg", "payload": {"type": "task_started", "pad": "x" * 4500}},
        ],
        mtime=now - timedelta(seconds=3),
    )
    assert log_file.stat().st_size >= 4096

    sessions1 = watcher.poll(prefs, now)
    assert len(sessions1) == 1
    assert sessions1[0].session_key == "log:codex:thr-4kb-1"

    def fail_head_read(*_a, **_kw):
        raise AssertionError("Should not re-read head metadata after file exceeds 4KB")

    monkeypatch.setattr(mod, "_read_head_dicts", fail_head_read)

    with log_file.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "response_item", "payload": {"type": "function_call", "name": "shell_command"}}) + "\n")
    t_next = now + timedelta(seconds=2)
    os.utime(log_file, (t_next.timestamp(), t_next.timestamp()))

    sessions2 = watcher.poll(prefs, t_next)
    assert len(sessions2) == 1
    assert sessions2[0].session_key == "log:codex:thr-4kb-1"
    assert sessions2[0].detail == "执行 shell_command"


def test_claude_turn2_ignores_turn1_metadata_and_midturn_tool_result(tmp_path: Path):
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    prefs = AgentPreferences()
    watcher = _watcher(tmp_path)

    t2_start = now - timedelta(seconds=80)
    _write_jsonl(
        tmp_path / "claude" / "proj" / "sess-turn2.jsonl",
        [
            {"type": "assistant", "timestamp": (now - timedelta(seconds=300)).isoformat(),
             "message": {"role": "assistant", "stop_reason": "end_turn"}},
            {"type": "ai-title", "timestamp": (now - timedelta(seconds=295)).isoformat(), "title": "Turn 1"},
            {"type": "cost-state", "timestamp": (now - timedelta(seconds=290)).isoformat(), "cost": 0.01},
            {"type": "user", "timestamp": t2_start.isoformat(),
             "message": {"role": "user", "content": "Fix the bug"}},
            {"type": "assistant", "timestamp": (now - timedelta(seconds=70)).isoformat(),
             "message": {"role": "assistant", "stop_reason": "tool_use",
                         "content": [{"type": "tool_use", "name": "Read"}]}},
            {"type": "user", "timestamp": (now - timedelta(seconds=50)).isoformat(),
             "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1"}]}},
            {"type": "user", "timestamp": (now - timedelta(seconds=40)).isoformat(),
             "toolUseResult": {"stdout": "ok"}},
            {"type": "user", "timestamp": (now - timedelta(seconds=30)).isoformat(),
             "isMeta": True, "message": {"role": "user", "content": "meta note"}},
            {"type": "assistant", "timestamp": (now - timedelta(seconds=5)).isoformat(),
             "message": {"role": "assistant", "stop_reason": "tool_use",
                         "content": [{"type": "tool_use", "name": "Edit"}]}},
            {"type": "progress", "timestamp": (now - timedelta(seconds=2)).isoformat()},
        ],
        mtime=now - timedelta(seconds=2),
    )

    codex_t2_start = now - timedelta(seconds=65)
    _write_jsonl(
        tmp_path / "codex" / "2026" / "rollout-turn2.jsonl",
        [
            {"type": "event_msg", "timestamp": (now - timedelta(seconds=300)).isoformat(),
             "payload": {"type": "task_complete"}},
            {"type": "token_usage_record", "timestamp": (now - timedelta(seconds=250)).isoformat()},
            {"type": "event_msg", "timestamp": codex_t2_start.isoformat(),
             "payload": {"type": "task_started"}},
            {"type": "response_item", "timestamp": (now - timedelta(seconds=4)).isoformat(),
             "payload": {"type": "function_call", "name": "shell_command"}},
            {"type": "token_usage_record", "timestamp": (now - timedelta(seconds=3)).isoformat()},
        ],
        mtime=now - timedelta(seconds=3),
    )

    by_key = {s.session_key: s for s in watcher.poll(prefs, now)}
    assert by_key["log:claude_code:sess-turn2"].started_at == t2_start
    assert by_key["log:codex:rollout-turn2"].started_at == codex_t2_start


def test_antigravity_512kb_fallback_still_cross_links_invoke_subagent(tmp_path: Path):
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    prefs = AgentPreferences()
    watcher = _watcher(tmp_path)

    parent_path = (
        tmp_path / "antigravity" / "conv-parent-512k" / ".system_generated" / "logs" / "transcript.jsonl"
    )
    parent_path.parent.mkdir(parents=True, exist_ok=True)
    # Place invoke_subagent + child conv_id before >70KB of unrecognizable lines so 64KB tail yields state=None.
    header_lines = [
        json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT"}),
        json.dumps({
            "type": "PLANNER_RESPONSE",
            "status": "RUNNING",
            "tool_calls": [{"name": "invoke_subagent", "args": {"Role": "Codebase Researcher"}}],
        }),
        json.dumps({"type": "GENERIC", "text": "spawned conv-sub-512k"}),
    ]
    noise_line = json.dumps({"note": "x" * 1000})  # no "type" -> skipped by classifier
    parent_path.write_text("\n".join(header_lines + [noise_line] * 75) + "\n", encoding="utf-8")
    assert parent_path.stat().st_size > AgentLogWatcher.TAIL_READ_BYTES
    mtime_ts = (now - timedelta(seconds=3)).timestamp()
    os.utime(parent_path, (mtime_ts, mtime_ts))

    _write_jsonl(
        tmp_path / "antigravity" / "conv-sub-512k" / ".system_generated" / "logs" / "transcript.jsonl",
        [{"type": "PLANNER_RESPONSE", "status": "RUNNING", "tool_calls": [{"name": "read_file"}]}],
        mtime=now - timedelta(seconds=2),
    )

    sessions = watcher.poll(prefs, now)
    subs = [s for s in sessions if s.agent_id == "antigravity" and s.is_subagent]
    assert len(subs) == 1
    assert subs[0].parent_session_id == "conv-parent-512k"
    assert subs[0].subagent_id == "conv-sub-512k"
    assert subs[0].subagent_type == "Codebase Researcher"


def test_head_cache_invalidation_unresolved_growth_and_disabled_poll_clears_caches(tmp_path: Path):
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    prefs = AgentPreferences()
    watcher = _watcher(tmp_path)

    # 1. Same-size overwrite with new mtime must invalidate _head_cache.
    ow_file = tmp_path / "codex" / "2026" / "rollout-ow.jsonl"
    _write_jsonl(
        ow_file,
        [
            {"type": "session_meta", "payload": {"id": "thr-alpha-01", "source": "cli"}},
            {"type": "event_msg", "payload": {"type": "task_started"}},
        ],
        mtime=now - timedelta(seconds=4),
    )
    size_before = ow_file.stat().st_size
    s1 = watcher.poll(prefs, now)
    assert [s.session_key for s in s1] == ["log:codex:thr-alpha-01"]

    t_ow = now + timedelta(seconds=2)
    _write_jsonl(
        ow_file,
        [
            {"type": "session_meta", "payload": {"id": "thr-bravo-02", "source": "cli"}},
            {"type": "event_msg", "payload": {"type": "task_started"}},
        ],
        mtime=t_ow,
    )
    assert ow_file.stat().st_size == size_before
    s2 = watcher.poll(prefs, t_ow)
    assert [s.session_key for s in s2] == ["log:codex:thr-bravo-02"]

    # 2. Unresolved file growing between 4KB and 8KB must refresh head metadata.
    grow_file = tmp_path / "codex" / "2026" / "rollout-grow.jsonl"
    prev_dir_st = grow_file.parent.stat()
    _write_jsonl(
        grow_file,
        [{"type": "event_msg", "payload": {"type": "task_started", "pad": "y" * 4500}}],
        mtime=t_ow,
    )
    if grow_file.parent.stat().st_mtime_ns == prev_dir_st.st_mtime_ns:
        os.utime(grow_file.parent, ns=(prev_dir_st.st_atime_ns, prev_dir_st.st_mtime_ns + 1_000_000))
    assert 4096 <= grow_file.stat().st_size < 8192
    s3 = watcher.poll(prefs, t_ow)
    assert any(s.session_key == "log:codex:rollout-grow" for s in s3)

    with grow_file.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "session_meta", "payload": {"id": "thr-late-meta", "source": "cli"}}) + "\n")
    t_grow = t_ow + timedelta(seconds=2)
    os.utime(grow_file, (t_grow.timestamp(), t_grow.timestamp()))
    assert grow_file.stat().st_size < 8192
    s4 = watcher.poll(prefs, t_grow)
    assert any(s.session_key == "log:codex:thr-late-meta" for s in s4)

    # 3. Populate remaining caches (Claude meta + Antigravity), then disabled poll clears all caches.
    sub_jsonl = tmp_path / "claude" / "proj" / "parent-s1" / "subagents" / "agent-a1.jsonl"
    _write_jsonl(
        sub_jsonl,
        [{"type": "assistant", "message": {"role": "assistant", "stop_reason": "tool_use",
                                           "content": [{"type": "tool_use", "name": "Grep"}]}}],
        mtime=t_grow,
    )
    sub_jsonl.with_name("agent-a1.meta.json").write_text(json.dumps({"agentType": "Explore"}), encoding="utf-8")
    _write_jsonl(
        tmp_path / "antigravity" / "conv-cache-1" / ".system_generated" / "logs" / "transcript.jsonl",
        [{"type": "PLANNER_RESPONSE", "status": "RUNNING", "tool_calls": [{"name": "read_file"}]}],
        mtime=t_grow,
    )
    watcher.poll(prefs, t_grow)
    assert watcher._cache and watcher._head_cache and watcher._meta_cache and watcher._agy_invoke_cache

    assert watcher.poll(AgentPreferences(enabled=False), t_grow + timedelta(seconds=1)) == []
    assert watcher._cache == {}
    assert watcher._head_cache == {}
    assert watcher._meta_cache == {}
    assert watcher._agy_invoke_cache == {}
    assert watcher._started_at == {}
    assert watcher._started_at_by_conv == {}
    assert watcher._agy_subagent_links == {}


def test_antigravity_head_meta_system_message_sender_and_main_exclusion() -> None:
    from token_plan_monitor.agent.log_parsers import parse_antigravity_head_meta

    sub_records = [
        {"step_index": 0, "source": "SYSTEM_SDK", "type": "SYSTEM_MESSAGE", "content": "[startup snapshot]"},
        {
            "step_index": 1,
            "source": "SYSTEM",
            "type": "SYSTEM_MESSAGE",
            "content": "[Message] timestamp=2026-12-08T15:06:27Z sender=fbe84f5c-ec5f-4339-ad18-88191e3525cf priority=HIGH content=task",
        },
    ]
    sub_lineage = parse_antigravity_head_meta(sub_records, "conv-sub-9999")
    assert sub_lineage.is_subagent is True
    assert sub_lineage.parent_session_id == "fbe84f5c-ec5f-4339-ad18-88191e3525cf"
    assert sub_lineage.subagent_id == "conv-sub-9999"

    # Main conversation with USER_EXPLICIT + later subagent reply SYSTEM_MESSAGE must stay main.
    main_records = [
        {"step_index": 0, "source": "SYSTEM_SDK", "type": "SYSTEM_MESSAGE", "content": "[startup]"},
        {"step_index": 1, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "hello"},
        {
            "step_index": 2,
            "source": "SYSTEM",
            "type": "SYSTEM_MESSAGE",
            "content": "[Message] timestamp=2026-12-08T15:06:30Z sender=conv-sub-9999 priority=NORMAL content=done",
        },
    ]
    main_lineage = parse_antigravity_head_meta(main_records, "fbe84f5c-ec5f-4339-ad18-88191e3525cf")
    assert main_lineage.is_subagent is False
    assert main_lineage.parent_session_id is None


def test_antigravity_parallel_single_turn_fifo_pairing_and_tail_roll_persistence(tmp_path: Path):
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    prefs = AgentPreferences()
    watcher = _watcher(tmp_path)

    parent_id = "conv-parent-wave1"
    sub_specs = [
        ("conv-sub-wave1a", "Wave 1A Engineer"),
        ("conv-sub-wave1b", "Wave 1B Engineer"),
        ("conv-sub-wave1c", "Wave 1C Engineer"),
    ]
    parent_path = tmp_path / "antigravity" / parent_id / ".system_generated" / "logs" / "transcript.jsonl"
    _write_jsonl(
        parent_path,
        [
            {"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT"},
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "status": "RUNNING",
                "tool_calls": [
                    {"name": "update_focus", "args": {"focus": "Launching wave"}},
                    {"name": "invoke_subagent", "args": {"Role": '"Wave 1A Engineer"', "TypeName": '"self"'}},
                    {"name": "invoke_subagent", "args": {"Role": '"Wave 1B Engineer"', "TypeName": '"self"'}},
                    {"name": "invoke_subagent", "args": {"Role": '"Wave 1C Engineer"', "TypeName": '"self"'}},
                ],
            },
            {"step_index": 2, "type": "GENERIC", "content": "OK"},
            {
                "step_index": 3,
                "type": "GENERIC",
                "content": 'Created the following subagent:\n{\n  "conversationId": "conv-sub-wave1a"\n}',
            },
            {
                "step_index": 4,
                "type": "GENERIC",
                "content": 'Created the following subagent:\n{\n  "conversationId": "conv-sub-wave1b"\n}',
            },
            {
                "step_index": 5,
                "type": "GENERIC",
                "content": 'Created the following subagent:\n{\n  "conversationId": "conv-sub-wave1c"\n}',
            },
        ],
        mtime=now - timedelta(seconds=4),
    )
    for sub_id, _role in sub_specs:
        _write_jsonl(
            tmp_path / "antigravity" / sub_id / ".system_generated" / "logs" / "transcript.jsonl",
            [
                {"step_index": 0, "source": "SYSTEM_SDK", "type": "SYSTEM_MESSAGE", "content": "[snap]"},
                {
                    "step_index": 1,
                    "source": "SYSTEM",
                    "type": "SYSTEM_MESSAGE",
                    "content": f"[Message] timestamp=2026-12-01T12:00:00Z sender={parent_id} priority=HIGH",
                },
                {"step_index": 2, "type": "PLANNER_RESPONSE", "status": "RUNNING", "tool_calls": [{"name": "read_file"}]},
            ],
            mtime=now - timedelta(seconds=2),
        )

    sessions = watcher.poll(prefs, now)
    by_sub = {s.subagent_id: s for s in sessions if s.agent_id == "antigravity" and s.is_subagent}
    assert set(by_sub) == {sid for sid, _ in sub_specs}
    for sub_id, expected_role in sub_specs:
        assert by_sub[sub_id].parent_session_id == parent_id
        assert by_sub[sub_id].subagent_type == expected_role

    # Scroll parent's raw_tail >70KB past the original invoke_subagent lines; cached links must survive.
    t_roll = now + timedelta(seconds=5)
    with parent_path.open("a", encoding="utf-8") as fh:
        for i in range(80):
            fh.write(json.dumps({"step_index": 10 + i, "type": "GENERIC", "content": "z" * 1000}) + "\n")
        fh.write(json.dumps({"step_index": 99, "type": "PLANNER_RESPONSE", "status": "RUNNING", "tool_calls": [{"name": "read_file"}]}) + "\n")
    os.utime(parent_path, (t_roll.timestamp(), t_roll.timestamp()))

    sessions_rolled = watcher.poll(prefs, t_roll)
    by_sub_rolled = {s.subagent_id: s for s in sessions_rolled if s.agent_id == "antigravity" and s.is_subagent}
    for sub_id, expected_role in sub_specs:
        assert by_sub_rolled[sub_id].parent_session_id == parent_id
        assert by_sub_rolled[sub_id].subagent_type == expected_role

    # Once a subagent ages out of MAX_LOOKBACK_SECONDS, its cached link is pruned.
    t_expired = t_roll + timedelta(seconds=AgentLogWatcher.MAX_LOOKBACK_SECONDS + 10)
    watcher.poll(prefs, t_expired)
    assert watcher._agy_subagent_links == {}


def test_claude_sidechain_outside_subagents_dir_reads_meta_json(tmp_path: Path):
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    prefs = AgentPreferences()
    watcher = _watcher(tmp_path)

    sidechain = tmp_path / "claude" / "proj" / "agent-side1.jsonl"
    _write_jsonl(
        sidechain,
        [{
            "type": "assistant",
            "isSidechain": True,
            "sessionId": "sess-root-1",
            "agentId": "side1",
            "message": {"stop_reason": "tool_use", "content": [{"type": "tool_use", "name": "Read"}]},
        }],
        mtime=now - timedelta(seconds=2),
    )
    meta_path = sidechain.with_name("agent-side1.meta.json")
    meta_path.write_text(json.dumps({"agentType": "Plan"}), encoding="utf-8")

    sessions = watcher.poll(prefs, now)
    subs = [s for s in sessions if s.agent_id == "claude_code" and s.is_subagent]
    assert len(subs) == 1
    assert subs[0].parent_session_id == "sess-root-1"
    assert subs[0].subagent_id == "side1"
    assert subs[0].subagent_type == "Plan"
    assert meta_path in watcher._meta_cache


def test_antigravity_false_positive_guards_head_cache_and_generic_role(tmp_path: Path):
    from token_plan_monitor.agent.log_parsers import (
        parse_antigravity_head_meta,
        parse_antigravity_subagent_links,
    )

    # 1. Generic chat roles must not populate subagent_type; mid-line/non-system [Message] must not trigger.
    records = [
        {"type": "GENERIC", "role": "assistant", "content": "quoted [Message] timestamp=2026-12-08Z sender=parent-12345678"},
        {"type": "SYSTEM_MESSAGE", "role": "system", "content": "prose before [Message] timestamp=2026-12-08Z sender=parent-12345678"},
    ]
    lineage = parse_antigravity_head_meta(records, "conv-normal-1")
    assert lineage.is_subagent is False
    assert lineage.subagent_type == ""

    # 2. USER_EXPLICIT past record 8 still marks has_explicit_user and blocks subagent classification.
    late_user_records = [
        {"type": "SYSTEM_MESSAGE", "source": "SYSTEM", "content": "[Message] timestamp=2026-12-08Z sender=parent-12345678"},
        *[{"type": "GENERIC", "content": f"pad-{i}"} for i in range(9)],
        {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "hi"},
    ]
    late_lineage = parse_antigravity_head_meta(late_user_records, "conv-late-user")
    assert late_lineage.has_explicit_user is True
    assert late_lineage.is_subagent is False

    # 3. Anchored Created subagent header rejects file-read snippets, accepts Created At prefix.
    raw = b"\n".join([
        json.dumps({"type": "PLANNER_RESPONSE", "tool_calls": [{"id": "tc-1", "name": "invoke_subagent", "args": {"Role": "Auditor"}}]}).encode(),
        json.dumps({"type": "GENERIC", "content": 'Showing lines 1-5\n"Created the following subagent:\\n{\\"conversationId\\": \\"conv-fake-9999\\"}"'}).encode(),
        json.dumps({"type": "GENERIC", "tool_call_id": "tc-1", "content": 'Created At: 2026-12-08T00:00:00Z\nCompleted At: 2026-12-08T00:00:01Z\nCreated the following subagent:\n{"conversationId": "conv-real-1234"}'}).encode(),
    ])
    _invs, links = parse_antigravity_subagent_links(raw, skip_first_partial=False)
    assert links == {"conv-real-1234": "Auditor"}

    # 4. Tiny Antigravity file does NOT permanently freeze heuristic is_subagent=True before USER_INPUT arrives,
    #    and explicit-user main conv is NEVER hijacked by raw_tail.find()!
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    prefs = AgentPreferences()
    watcher = _watcher(tmp_path)

    main_a = "conv-main-alpha-1111"
    main_b = "conv-main-beta-2222"
    path_a = tmp_path / "antigravity" / main_a / ".system_generated" / "logs" / "transcript.jsonl"
    path_b = tmp_path / "antigravity" / main_b / ".system_generated" / "logs" / "transcript.jsonl"

    _write_jsonl(
        path_a,
        [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT"},
            {"type": "PLANNER_RESPONSE", "status": "RUNNING", "tool_calls": [{"name": "invoke_subagent", "args": {"Role": "Worker"}}]},
            {"type": "GENERIC", "content": f"Mentioning sibling {main_b} in tool output"},
        ],
        mtime=now - timedelta(seconds=3),
    )
    # Poll 1: path_b starts tiny with only a SYSTEM_MESSAGE sender (no USER_INPUT yet)
    _write_jsonl(
        path_b,
        [
            {"type": "SYSTEM_MESSAGE", "source": "SYSTEM", "role": "system", "content": f"[Message] timestamp=2026-12-01Z sender={main_a}"},
            {"type": "PLANNER_RESPONSE", "status": "RUNNING", "tool_calls": [{"name": "read_file"}]},
        ],
        mtime=now - timedelta(seconds=2),
    )
    s1 = {s.subagent_id or s.session_key.rsplit(":", 1)[-1]: s for s in watcher.poll(prefs, now)}
    assert s1[main_b].is_subagent is True
    assert s1[main_b].subagent_type == "Worker"  # generic "system" role did NOT override "Worker"!

    # Poll 2: USER_EXPLICIT arrives in path_b (still < 32KB) -> must re-parse and flip to main!
    t2 = now + timedelta(seconds=2)
    with path_b.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "real user"}) + "\n")
    os.utime(path_b, (t2.timestamp(), t2.timestamp()))
    s2 = watcher.poll(prefs, t2)
    b_sessions = [s for s in s2 if main_b in s.session_key]
    assert len(b_sessions) == 1
    assert b_sessions[0].is_subagent is False


def test_antigravity_role_id_correlation_intermediate_planner_and_link_retention(tmp_path: Path):
    from token_plan_monitor.agent.log_parsers import parse_antigravity_subagent_links

    # Intermediate PLANNER_RESPONSE without invoke_subagent preserves pending_roles;
    # tool_call_id correlates out-of-order GENERIC results; JSON role works without pending_roles.
    raw = b"\n".join([
        json.dumps({
            "type": "PLANNER_RESPONSE",
            "tool_calls": [
                {"id": "call-a", "name": "invoke_subagent", "args": {"Role": "Backend Fixer"}},
                {"id": "call-b", "name": "invoke_subagent", "args": {"Role": "UI Fixer"}},
            ],
        }).encode(),
        json.dumps({"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "read_file"}]}).encode(),
        json.dumps({"type": "GENERIC", "tool_call_id": "call-b", "content": 'Created the following subagent:\n{"conversationId": "conv-sub-ui"}'}).encode(),
        json.dumps({"type": "GENERIC", "tool_call_id": "call-a", "content": 'Created the following subagent:\n{"conversationId": "conv-sub-be"}'}).encode(),
        json.dumps({"type": "GENERIC", "content": 'Created the following subagent:\n{"conversationId": "conv-sub-json", "role": "Reviewer"}'}).encode(),
    ])
    _invs, links = parse_antigravity_subagent_links(raw, skip_first_partial=False)
    assert links == {
        "conv-sub-ui": "UI Fixer",
        "conv-sub-be": "Backend Fixer",
        "conv-sub-json": "Reviewer",
    }

    # _prune_caches keeps link while parent is still in seen_agy_convs even before subagent file appears.
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    prefs = AgentPreferences()
    watcher = _watcher(tmp_path)
    parent_id = "conv-parent-early"
    sub_id = "conv-sub-late-999"
    agy_root = tmp_path / "antigravity"
    parent_path = agy_root / parent_id / ".system_generated" / "logs" / "transcript.jsonl"
    _write_jsonl(
        parent_path,
        [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT"},
            {"type": "PLANNER_RESPONSE", "status": "RUNNING", "tool_calls": [{"name": "invoke_subagent", "args": {"Role": "Early Linker"}}]},
            {"type": "GENERIC", "content": f'Created the following subagent:\n{{"conversationId": "{sub_id}"}}'},
        ],
        mtime=now - timedelta(seconds=2),
    )
    os.utime(agy_root, (now.timestamp(), now.timestamp()))
    watcher.poll(prefs, now)
    assert watcher._agy_subagent_links.get(sub_id) == (parent_id, "Early Linker")

    # Parent tail scrolls past the link before subagent file appears on Poll 2 -> link still applies!
    t2 = now + timedelta(seconds=3)
    with parent_path.open("a", encoding="utf-8") as fh:
        for _i in range(80):
            fh.write(json.dumps({"type": "GENERIC", "content": "x" * 1000}) + "\n")
    os.utime(parent_path, (t2.timestamp(), t2.timestamp()))
    sub_path = agy_root / sub_id / ".system_generated" / "logs" / "transcript.jsonl"
    _write_jsonl(
        sub_path,
        [{"type": "PLANNER_RESPONSE", "status": "RUNNING", "tool_calls": [{"name": "read_file"}]}],
        mtime=t2 - timedelta(seconds=1),
    )
    os.utime(agy_root, (t2.timestamp(), t2.timestamp()))
    sessions = watcher.poll(prefs, t2)
    subs = [s for s in sessions if s.subagent_id == sub_id]
    assert len(subs) == 1
    assert subs[0].parent_session_id == parent_id
    assert subs[0].subagent_type == "Early Linker"


def test_codex_date_prefix_pruning_skips_old_years(tmp_path):
    now = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    old_file = tmp_path / "codex" / "2020" / "01" / "01" / "rollout-old.jsonl"
    today_file = tmp_path / "codex" / "2026" / "12" / "10" / "rollout-today.jsonl"
    _write_jsonl(old_file, [{"type": "session_meta", "payload": {"id": "old-1"}}, {"type": "event_msg", "payload": {"type": "user_message"}}], mtime=now - timedelta(seconds=10))
    _write_jsonl(today_file, [{"type": "session_meta", "payload": {"id": "today-1"}}, {"type": "event_msg", "payload": {"type": "user_message"}}], mtime=now - timedelta(seconds=10))

    watcher = _watcher(tmp_path)
    sessions = watcher.poll(AgentPreferences(), now)
    sids = {s.session_key for s in sessions}
    assert "log:codex:today-1" in sids
    assert "log:codex:old-1" not in sids


def test_head_dicts_extends_past_max_bytes_and_long_session_keys_do_not_collide(tmp_path):
    from token_plan_monitor.agent.log_scanner import read_head_dicts_checked

    now = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    long_a = "sess-12345678901234567890123456789012-alpha"
    long_b = "sess-12345678901234567890123456789012-bravo"
    assert long_a[:36] == long_b[:36]

    path_a = tmp_path / "codex" / "2026" / "12" / "10" / "a.jsonl"
    path_b = tmp_path / "codex" / "2026" / "12" / "10" / "b.jsonl"
    _write_jsonl(path_a, [{"type": "session_meta", "payload": {"id": long_a}}, {"type": "event_msg", "payload": {"type": "user_message"}}], mtime=now - timedelta(seconds=5))
    _write_jsonl(path_b, [{"type": "session_meta", "payload": {"id": long_b}}, {"type": "event_msg", "payload": {"type": "user_message"}}], mtime=now - timedelta(seconds=5))

    watcher = _watcher(tmp_path)
    sessions = watcher.poll(AgentPreferences(), now)
    keys = {s.session_key for s in sessions}
    assert f"log:codex:{long_a}" in keys
    assert f"log:codex:{long_b}" in keys

    big_line_path = tmp_path / "big_head.jsonl"
    big_line_path.write_text(json.dumps({"pad": "x" * 10000}) + "\n", encoding="utf-8")
    recs, _, err = read_head_dicts_checked(big_line_path, max_bytes=1024)
    assert not err and len(recs) == 1 and recs[0]["pad"] == "x" * 10000


def test_antigravity_stale_subagent_link_expires_while_parent_remains_active(tmp_path):
    t0 = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    parent_id = "conv-parent-longlived"
    sub_id = "conv-sub-ephemeral"
    parent_path = tmp_path / "antigravity" / parent_id / ".system_generated" / "logs" / "transcript.jsonl"
    _write_jsonl(
        parent_path,
        [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT"},
            {"type": "PLANNER_RESPONSE", "status": "RUNNING", "tool_calls": [{"name": "invoke_subagent", "args": {"Role": "Scout"}}]},
            {"type": "GENERIC", "content": f'Created the following subagent:\n{{"conversationId": "{sub_id}"}}'},
        ],
        mtime=t0,
    )
    watcher = _watcher(tmp_path)
    watcher.poll(AgentPreferences(), t0)
    assert sub_id in watcher._agy_subagent_links

    t_later = t0 + timedelta(seconds=watcher.MAX_LOOKBACK_SECONDS + 30)
    # Advance parent past the old 64KB tail with new turns so parent stays active
    with parent_path.open("a", encoding="utf-8") as fh:
        for idx in range(900):
            fh.write(json.dumps({"type": "PLANNER_RESPONSE", "status": "RUNNING", "tool_calls": [{"name": "read_file", "args": {"pad": "x" * 60, "i": idx}}]}) + "\n")
    os.utime(parent_path, (t_later.timestamp(), t_later.timestamp()))
    watcher.poll(AgentPreferences(), t_later)
    assert sub_id not in watcher._agy_subagent_links


def test_log_scanner_codex_plus_1d_retains_multiday_and_agy_ttl(tmp_path):
    from token_plan_monitor.agent import log_scanner

    now = datetime(2026, 12, 10, 23, 55, 0, tzinfo=UTC)
    prefixes = log_scanner.codex_date_prefixes(now)
    assert "2026/12/11" in prefixes
    assert "2026/12/10" in prefixes
    assert "2026/12/09" in prefixes

    # Previously discovered Codex path remains visible across day rollover
    scanner_state = log_scanner.LogScannerState()
    codex_root = tmp_path / "codex_rollover"
    day1_file = codex_root / "2026" / "12" / "08" / "rollout-1.jsonl"
    _write_jsonl(day1_file, [{"type": "session_meta", "payload": {"id": "multi-1"}}], mtime=datetime(2026, 12, 8, 12, 0, tzinfo=UTC))
    p1 = log_scanner.codex_date_prefixes(datetime(2026, 12, 8, 12, 0, tzinfo=UTC))
    found1 = log_scanner.iter_recent_jsonl(
        codex_root,
        datetime(2026, 12, 8, 12, 0, tzinfo=UTC),
        3600.0,
        allowed_date_prefixes=p1,
        state=scanner_state,
    )
    assert any(p == day1_file for p, _, _ in found1)

    # 3 days later, file is touched again; retained in scanner_state.known_recent_paths even though 2026/12/08 is outside prefixes
    t_resumed = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
    os.utime(day1_file, (t_resumed.timestamp(), t_resumed.timestamp()))
    p2 = log_scanner.codex_date_prefixes(t_resumed)
    found2 = log_scanner.iter_recent_jsonl(
        codex_root,
        t_resumed,
        3600.0,
        allowed_date_prefixes=p2,
        state=scanner_state,
    )
    assert any(p == day1_file for p, _, _ in found2)

    # AntigravityDirCache rescans after TTL even if root mtime_ns is unchanged
    agy_root = tmp_path / "agy_ttl"
    agy_root.mkdir()
    cache = log_scanner.AntigravityDirCache(rescan_ttl=5.0, state=scanner_state)
    t0 = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    assert cache.iter_recent(agy_root, t0, 300.0) == []
    root_st = agy_root.stat()

    sub_dir = agy_root / "conv-late" / ".system_generated" / "logs"
    sub_dir.mkdir(parents=True)
    tr = sub_dir / "transcript.jsonl"
    tr.write_text("{}\n", encoding="utf-8")
    t_sub = t0 + timedelta(seconds=6)
    os.utime(tr, (t_sub.timestamp(), t_sub.timestamp()))
    # Force root mtime_ns back to original so only TTL can trigger rescan
    os.utime(agy_root, ns=(root_st.st_atime_ns, root_st.st_mtime_ns))

    found_agy = cache.iter_recent(agy_root, t_sub, 300.0)
    assert len(found_agy) == 1 and found_agy[0][0] == "conv-late"


def test_antigravity_parent_stays_waiting_past_completed_ttl_while_subagent_runs(tmp_path: Path):
    t0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    t_parent_done = t0
    t_now = t0 + timedelta(seconds=30)  # Past ANTIGRAVITY_COMPLETED_TTL (15s), within MAX_LOOKBACK_SECONDS
    prefs = AgentPreferences()
    watcher = _watcher(tmp_path)

    parent_path = tmp_path / "antigravity" / "conv-main-99" / ".system_generated" / "logs" / "transcript.jsonl"
    _write_jsonl(
        parent_path,
        [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT"},
            {"type": "PLANNER_RESPONSE", "status": "DONE",
             "tool_calls": [{"name": "invoke_subagent", "args": {"Role": "Researcher"}}]},
            {"type": "PLANNER_RESPONSE", "status": "DONE"},
        ],
        mtime=t_parent_done,
    )
    sub_path = tmp_path / "antigravity" / "conv-sub-99" / ".system_generated" / "logs" / "transcript.jsonl"
    _write_jsonl(
        sub_path,
        [
            {"type": "SYSTEM_MESSAGE", "source": "SYSTEM",
             "content": "[Message] timestamp=2026-12-01T12:00:00Z sender=conv-main-99"},
            {"type": "PLANNER_RESPONSE", "status": "RUNNING", "tool_calls": [{"name": "read_file"}]},
        ],
        mtime=t_now - timedelta(seconds=2),
    )

    sessions = watcher.poll(prefs, t_now)
    by_key = {s.session_key: s for s in sessions}
    assert "log:antigravity:conv-main-99" in by_key
    parent_sess = by_key["log:antigravity:conv-main-99"]
    assert parent_sess.phase == "waiting"
    assert parent_sess.detail == "等待子任务"


def test_antigravity_tool_parent_stays_waiting_past_tool_ttl_while_subagent_runs(tmp_path: Path):
    t0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    t_now = t0 + timedelta(seconds=140)  # Past ANTIGRAVITY_TOOL_TTL (120s), within MAX_LOOKBACK_SECONDS (180s)
    prefs = AgentPreferences()
    watcher = _watcher(tmp_path)

    parent_path = tmp_path / "antigravity" / "conv-tool-77" / ".system_generated" / "logs" / "transcript.jsonl"
    _write_jsonl(
        parent_path,
        [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT"},
            {"type": "PLANNER_RESPONSE", "status": "RUNNING",
             "tool_calls": [{"name": "invoke_subagent", "args": {"Role": "Researcher"}}]},
        ],
        mtime=t0,
    )
    sub_path = tmp_path / "antigravity" / "conv-sub-77" / ".system_generated" / "logs" / "transcript.jsonl"
    _write_jsonl(
        sub_path,
        [
            {"type": "SYSTEM_MESSAGE", "source": "SYSTEM",
             "content": "[Message] timestamp=2026-12-01T12:00:00Z sender=conv-tool-77"},
            {"type": "PLANNER_RESPONSE", "status": "RUNNING", "tool_calls": [{"name": "read_file"}]},
        ],
        mtime=t_now - timedelta(seconds=2),
    )

    sessions = watcher.poll(prefs, t_now)
    by_key = {s.session_key: s for s in sessions}
    assert "log:antigravity:conv-tool-77" in by_key
    assert by_key["log:antigravity:conv-tool-77"].phase == "waiting"
    assert by_key["log:antigravity:conv-tool-77"].detail == "等待子任务"
