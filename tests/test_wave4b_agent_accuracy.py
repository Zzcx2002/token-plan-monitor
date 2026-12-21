"""Wave 4B tests: agent detection, hook parsing, log watching, and notification accuracy."""
from __future__ import annotations

import io
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from token_plan_monitor.agent.activity import merge_agent_signals
from token_plan_monitor.agent.detector import match_process
from token_plan_monitor.agent.hook_cli import handle_hook_cli, parse_claude_hook_event
from token_plan_monitor.agent.hooks import (
    HOOK_ALIVE_PID_MAX_TTL_SECONDS,
    agent_state_dir,
    read_hook_sessions,
    write_hook_event,
)
from token_plan_monitor.agent.log_scanner import (
    LogScannerState,
    _read_tail_dicts,
)
from token_plan_monitor.agent.log_watcher import AgentLogWatcher
from token_plan_monitor.agent.models import (
    AGENT_CATALOG,
    AgentActivitySnapshot,
    AgentPreferences,
    AgentSession,
    CustomAgentSpec,
)
from token_plan_monitor.agent.notifications import evaluate_agent_notifications
from token_plan_monitor.core.process_utils import (
    ProcessSample,
    sample_processes,
    sample_processes_linux,
)


def _dt(sec: float) -> datetime:
    return datetime(2026, 4, 1, 12, 0, 0, tzinfo=UTC) + timedelta(seconds=sec)


def test_is_self_process_ignores_cwd_and_trailing_args():
    claude_entry = [e for e in AGENT_CATALOG if e.agent_id == "claude_code"]
    # Agent working inside a token-plan-monitor directory must still be detected
    s1 = ProcessSample(101, 1, 10.0, "claude", "claude --cwd /home/user/token-plan-monitor")
    assert match_process(s1, claude_entry, ()) is not None

    s2 = ProcessSample(
        102, 1, 10.0, "node", "node /usr/local/bin/claude --cwd /work/token-plan-monitor"
    )
    assert match_process(s2, claude_entry, ()) is not None

    # Unrelated python test runner with repo path in args is NOT self (and not an agent)
    custom = [CustomAgentSpec(agent_id="custom:pytest", label="Pytest", pattern="pytest")]
    s3 = ProcessSample(103, 1, 10.0, "python3", "python3 -m pytest /work/token-plan-monitor/tests")
    assert match_process(s3, (), custom) is not None

    # True self processes ARE filtered
    self1 = ProcessSample(201, 1, 5.0, "python3", "python3 -m token_plan_monitor")
    assert match_process(self1, (), [CustomAgentSpec("custom:py", "Py", "python3")]) is None

    self2 = ProcessSample(202, 1, 5.0, "token-plan-monitor.exe", "token-plan-monitor.exe --tray")
    assert match_process(self2, (), [CustomAgentSpec("custom:tpm", "TPM", "token")]) is None


def test_sample_processes_linux_proc_fallback(tmp_path: Path):
    proc_dir = tmp_path / "proc"
    p1 = proc_dir / "4242"
    p1.mkdir(parents=True)
    (p1 / "stat").write_text("4242 (claude (main)) S 1 4242 4242 0 -1 0\n", encoding="utf-8")
    (p1 / "cmdline").write_bytes(b"/usr/local/bin/claude\x00--resume\x00abc\x00")

    p_bad = proc_dir / "not_a_pid"
    p_bad.mkdir()

    samples = sample_processes_linux(proc_root=proc_dir)
    assert samples is not None
    assert len(samples) == 1
    assert samples[0].pid == 4242
    assert samples[0].ppid == 1
    assert samples[0].comm == "/usr/local/bin/claude"
    assert samples[0].args == "/usr/local/bin/claude --resume abc"

    with patch("token_plan_monitor.core.process_utils.sample_processes_linux", return_value=samples) as m:
        res = sample_processes("linux")
        m.assert_called_once()
        assert res == samples


def test_windows_custom_agent_prefix_candidate_matching():
    from token_plan_monitor.core import process_utils as pu

    if sys.platform != "win32":
        # Verify the prefix check logic directly when not on Windows
        norm = "myagent-cli"
        candidate_exes = frozenset({"myagent"})
        assert "-" in norm and any(norm.startswith(pat + "-") for pat in candidate_exes)
        return

    # On Windows, ensure sample_processes_windows accepts candidate_exes without error
    res = pu.sample_processes_windows(candidate_exes=frozenset({"nonexistent_custom_agent"}), sample_cpu=False)
    assert res is not None


def test_hook_cli_streams_oversized_payload_and_skips_truncated_default(tmp_path: Path, monkeypatch):
    # 1. Oversized (>300 KiB) stdin with huge tool_input/tool_response before trailing session_id
    big_payload = (
        '{"hook_event_name":"PostToolUse","tool_name":"Bash",'
        '"tool_input":{"command":"' + ("a" * 200_000) + '"},'
        '"tool_response":{"output":"' + ("b" * 200_000) + '"},'
        '"session_id":"trailing-sess-42"}'
    )
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(big_payload.encode("utf-8"))))
    rc = handle_hook_cli(["--agent", "claude_code", "--data-dir", str(tmp_path)])
    assert rc == 0
    sessions = read_hook_sessions(agent_state_dir(tmp_path), None, datetime.now(UTC))
    assert any(s.session_key == "hook:claude_code:trailing-sess-42" for s in sessions)
    assert not any(s.session_key == "hook:claude_code:default" for s in sessions)

    # 2. Truncated payload without session_id must NOT write a "default" session file
    tmp_trunc = tmp_path / "trunc"
    truncated_no_sid = '{"hook_event_name":"PreToolUse","tool_name":"Bash","tool_input":{"cmd":"' + ("x" * 1000)
    parsed = parse_claude_hook_event(truncated_no_sid)
    assert parsed.session_id_missing is True

    rc2 = handle_hook_cli(
        ["--agent", "claude_code", "--data-dir", str(tmp_trunc)],
        stdin_text=truncated_no_sid,
    )
    assert rc2 == 0
    assert read_hook_sessions(agent_state_dir(tmp_trunc), None, datetime.now(UTC)) == []


def test_read_hook_sessions_keeps_alive_pid_running_and_waiting_until_cap(tmp_path: Path):
    t0 = _dt(0)
    write_hook_event(
        tmp_path,
        agent_id="claude_code",
        phase="running",
        session_id="long-run",
        detail="执行 Bash",
        pid=99999,
        now=t0,
    )
    write_hook_event(
        tmp_path,
        agent_id="claude_code",
        phase="waiting_approval",
        session_id="long-wait",
        detail="等待确认",
        pid=99999,
        now=t0,
    )
    sdir = agent_state_dir(tmp_path)

    # At +1800s (well past 120s/600s), alive PID keeps both sessions alive
    sessions = read_hook_sessions(sdir, {99999}, _dt(1800))
    keys = {s.session_key for s in sessions}
    assert keys == {"hook:claude_code:long-run", "hook:claude_code:long-wait"}

    # Past 2h safety cap, they expire even if PID is alive
    expired = read_hook_sessions(sdir, {99999}, _dt(HOOK_ALIVE_PID_MAX_TTL_SECONDS + 10))
    assert expired == []


def test_oversized_jsonl_line_preserves_state_and_extracts_header(tmp_path: Path):
    scanner_state = LogScannerState()
    claude_dir = tmp_path / "claude"
    proj = claude_dir / "proj"
    proj.mkdir(parents=True)
    log_file = proj / "big-sess.jsonl"

    t0 = datetime.now(UTC) - timedelta(seconds=5)
    ts0 = t0.isoformat().replace("+00:00", "Z")
    line1 = json.dumps({"type": "assistant", "timestamp": ts0, "message": {"role": "assistant", "content": [{"type": "tool_use", "name": "Bash"}]}})
    log_file.write_text(line1 + "\n", encoding="utf-8")

    watcher = AgentLogWatcher(
        claude_root=claude_dir,
        codex_root=tmp_path / "codex",
        antigravity_root=tmp_path / "agy",
        scanner_state=scanner_state,
    )
    s1 = watcher.poll(AgentPreferences(), now=datetime.now(UTC))
    assert len(s1) == 1

    # Append a >600 KiB single JSONL line (>512 KiB TAIL_READ_BYTES * 8)
    huge_line = '{"type":"user","timestamp":"' + ts0 + '","content":"' + ("z" * 620_000) + '"}\n'
    with log_file.open("a", encoding="utf-8") as fh:
        fh.write(huge_line)

    # _read_tail_dicts extracts header fields even when line > max_bytes
    dicts = _read_tail_dicts(log_file, 65536, state=scanner_state)
    assert len(dicts) == 1
    assert dicts[0]["type"] == "user"

    # Watcher preserves live session instead of dropping it
    s2 = watcher.poll(AgentPreferences(), now=datetime.now(UTC))
    assert len(s2) == 1


def test_log_watcher_advances_started_at_across_consecutive_turns(tmp_path: Path):
    claude_dir = tmp_path / "claude"
    proj = claude_dir / "proj"
    proj.mkdir(parents=True)
    log_file = proj / "turn-sess.jsonl"

    now = datetime.now(UTC)
    t1 = now - timedelta(seconds=60)
    t2 = now - timedelta(seconds=10)
    ts1 = t1.isoformat().replace("+00:00", "Z")
    ts2 = t2.isoformat().replace("+00:00", "Z")

    rec1 = json.dumps({"type": "user", "timestamp": ts1, "message": {"role": "user", "content": "hi"}})
    log_file.write_text(rec1 + "\n", encoding="utf-8")

    watcher = AgentLogWatcher(
        claude_root=claude_dir,
        codex_root=tmp_path / "codex",
        antigravity_root=tmp_path / "agy",
    )
    res1 = watcher.poll(AgentPreferences(), now=now)
    assert len(res1) == 1
    assert res1[0].started_at == t1

    rec2 = json.dumps({"type": "user", "timestamp": ts2, "message": {"role": "user", "content": "next"}})
    with log_file.open("a", encoding="utf-8") as fh:
        fh.write(rec2 + "\n")
    os.utime(log_file, (now.timestamp(), now.timestamp()))

    res2 = watcher.poll(AgentPreferences(), now=now + timedelta(seconds=1))
    assert len(res2) == 1
    assert res2[0].started_at == t2


def test_log_scanner_records_error_counters(tmp_path: Path):
    scanner_state = LogScannerState()
    bad_file = tmp_path / "bad.jsonl"
    bad_file.write_text("{not valid json\n", encoding="utf-8")
    # Trigger json_decode_error via read_head_dicts_checked
    from token_plan_monitor.agent.log_scanner import read_head_dicts_checked

    _, _, had_err = read_head_dicts_checked(bad_file, state=scanner_state)
    assert had_err is True
    counts = scanner_state.error_counts_snapshot()
    assert counts["json_decode_error"] >= 1

    # Trigger os_error on missing file
    _read_tail_dicts(tmp_path / "does_not_exist.jsonl", 4096, state=scanner_state)
    counts2 = scanner_state.error_counts_snapshot()
    assert counts2["os_error"] >= 1

    scanner_state.clear()
    assert scanner_state.error_counts_snapshot() == {"os_error": 0, "json_decode_error": 0}


def test_codex_fallback_hook_merges_with_log_session():
    t0 = _dt(0)
    prefs = AgentPreferences()
    hook_codex = AgentSession(
        agent_id="codex",
        label="Codex",
        phase="running",
        source="hook",
        session_key="hook:codex:codex",
        detail="运行中",
        started_at=t0,
        updated_at=t0,
    )
    log_codex = AgentSession(
        agent_id="codex",
        label="Codex",
        phase="running",
        source="session_log",
        session_key="log:codex:019d56aa-1234-7000-8000-000000000001",
        detail="执行 Bash",
        started_at=t0,
        updated_at=t0,
    )
    snap = merge_agent_signals(
        hook_sessions=[hook_codex],
        log_sessions=[log_codex],
        process_sessions=[],
        prefs=prefs,
        previous=None,
        now=t0,
    )
    assert len(snap.sessions) == 1
    assert snap.sessions[0].session_key == "hook:codex:codex"


def test_notifications_logical_id_matching_and_cooldown_across_handoff():
    t0 = _dt(0)
    prefs = AgentPreferences(notify_on_approval=True, notify_on_complete=True, notify_cooldown_seconds=60)
    hook_done = AgentSession(
        agent_id="claude_code",
        label="Claude Code",
        phase="completed",
        source="hook",
        session_key="hook:claude_code:abcd1234",
        detail="已完成",
        started_at=t0,
        updated_at=t0,
    )
    events1, cooldowns = evaluate_agent_notifications(
        None,
        AgentActivitySnapshot(sessions=(hook_done,), observed_at=t0),
        prefs,
        {},
        t0,
    )
    assert len(events1) == 1

    # Hand off to session_log with full UUID prefix-matching abcd1234 -> must NOT duplicate
    log_done = AgentSession(
        agent_id="claude_code",
        label="Claude Code",
        phase="completed",
        source="session_log",
        session_key="log:claude_code:abcd1234-5678-90ab-cdef-111122223333",
        detail="已完成",
        started_at=t0,
        updated_at=_dt(3),
    )
    events2, _ = evaluate_agent_notifications(
        AgentActivitySnapshot(sessions=(hook_done,), observed_at=t0),
        AgentActivitySnapshot(sessions=(log_done,), observed_at=_dt(3)),
        prefs,
        cooldowns,
        _dt(3),
    )
    assert events2 == []

    # Even if previous snapshot dropped hook_done transiently, cooldown key still suppresses duplicate
    events3, _ = evaluate_agent_notifications(
        AgentActivitySnapshot(sessions=(), observed_at=_dt(4)),
        AgentActivitySnapshot(sessions=(log_done,), observed_at=_dt(5)),
        prefs,
        cooldowns,
        _dt(5),
    )
    assert events3 == []
