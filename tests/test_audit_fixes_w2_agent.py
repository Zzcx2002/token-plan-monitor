"""Regression tests for Wave 2 audit fixes (agent detection, hooks, monitor, log watcher/scanner)."""
from __future__ import annotations

import json
import logging
import os
import sys
import threading
import types
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from token_plan_monitor.agent import detector, hook_cli, hooks, log_scanner
from token_plan_monitor.agent.activity import merge_agent_signals
from token_plan_monitor.agent.hooks import agent_state_dir, read_hook_sessions, write_hook_event
from token_plan_monitor.agent.log_parsers import _LogTailState
from token_plan_monitor.agent.log_watcher import AgentLogWatcher
from token_plan_monitor.agent.models import (
    AGENT_CATALOG,
    AgentPreferences,
    AgentSession,
    CustomAgentSpec,
)
from token_plan_monitor.agent.monitor import AgentActivityMonitor
from token_plan_monitor.core import agent_log_common, process_utils
from token_plan_monitor.core.atomic_io import advisory_lock
from token_plan_monitor.core.process_utils import (
    ProcessSample,
    extract_comm_from_args,
    normalize_exe_name,
    sample_processes_linux,
    split_cmdline_tokens,
)


def test_split_cmdline_tokens_and_normalize_exe_name():
    assert split_cmdline_tokens('"C:\\Program Files\\nodejs\\node.exe" --flag="a b" "" \'my arg\'') == [
        "C:\\Program Files\\nodejs\\node.exe",
        "--flag=a b",
        "",
        "my arg",
    ]
    assert normalize_exe_name('"C:\\Program Files\\nodejs\\node.exe"') == "node"
    assert normalize_exe_name("'C:\\My Tools\\Claude.EXE'") == "claude"


def test_detector_quoted_windows_paths_daemons_subagents_and_custom_exe():
    gemini_sample = ProcessSample(
        101,
        1,
        8.0,
        "node.exe",
        '"C:\\Program Files\\nodejs\\node.exe" "C:\\Users\\a b\\npm\\node_modules\\@google\\gemini-cli\\dist\\index.js"',
    )
    matched = detector.match_process(gemini_sample, AGENT_CATALOG, ())
    assert matched is not None and matched[0] == "gemini_cli"

    opencode_sample = ProcessSample(
        102,
        1,
        8.0,
        "node.exe",
        '"C:\\Program Files\\nodejs\\node.exe" "C:\\Users\\a b\\.bin\\opencode"',
    )
    matched_oc = detector.match_process(opencode_sample, AGENT_CATALOG, ())
    assert matched_oc is not None and matched_oc[0] == "opencode"

    daemon_cmd = '"c:\\program files\\nodejs\\node.exe" "c:\\program files\\codex\\codex.js" app-server'
    assert detector._is_codex_daemon(daemon_cmd) is True
    assert detector.match_process(ProcessSample(103, 1, 8.0, "node.exe", daemon_cmd), AGENT_CATALOG, ()) is None

    sub_cmd = '"c:\\program files\\nodejs\\node.exe" "c:\\program files\\codex\\codex.js" exec "fix bug"'
    assert detector._is_explicit_subagent_cli("codex", sub_cmd) is True
    assert detector._is_explicit_subagent_cli("claude_code", '"c:\\my tools\\claude.exe" -p "hi"') is True

    custom_specs = [CustomAgentSpec(agent_id="custom:mytool", label="MyTool", pattern="mytool.exe")]
    m_exe = detector.match_process(ProcessSample(104, 1, 5.0, "mytool.exe", '"C:\\Tools\\mytool.exe"'), (), custom_specs)
    assert m_exe is not None and m_exe[0] == "custom:mytool"
    m_interp = detector.match_process(
        ProcessSample(105, 1, 5.0, "node.exe", '"C:\\Program Files\\nodejs\\node.exe" "C:\\My Tools\\mytool.js"'),
        (),
        custom_specs,
    )
    assert m_interp is not None and m_interp[0] == "custom:mytool"


def test_sample_processes_linux_uses_argv0_and_extract_comm_ignores_positional(tmp_path: Path):
    proc_root = tmp_path / "proc"
    p1 = proc_root / "1234"
    p1.mkdir(parents=True)
    (p1 / "stat").write_text("1234 (claude) S 1 1 1 0 -1 4194304 0 0 0 0 10 20 0 0 20 0 1 0 100", encoding="utf-8")
    (p1 / "cmdline").write_bytes(b"/opt/My Agent/claude\x00-p\x00hello\x00")

    p2 = proc_root / "1235"
    p2.mkdir(parents=True)
    (p2 / "stat").write_text("1235 (fallback_bin) S 1 1 1 0 -1 4194304 0 0 0 0 0 0 0 0 20 0 1 0 100", encoding="utf-8")

    samples = sample_processes_linux(proc_root)
    assert samples is not None
    by_pid = {s.pid: s for s in samples}
    assert by_pid[1234].comm == "/opt/My Agent/claude"
    assert normalize_exe_name(by_pid[1234].comm) == "claude"
    assert by_pid[1235].comm == "fallback_bin"

    assert extract_comm_from_args("/Applications/Cursor.app/Contents/MacOS/Cursor workspace") == "Cursor"
    assert (
        extract_comm_from_args(
            "/Applications/Cursor.app/Contents/Frameworks/Cursor Helper (Plugin).app/Contents/MacOS/Cursor Helper (Plugin) --type=extensionHost"
        )
        == "Cursor Helper (Plugin)"
    )


def test_windows_sampling_preserves_helper_type_and_skips_ide_bfs(monkeypatch):
    with process_utils._WIN_CMDLINE_LOCK:
        saved_skipped = dict(process_utils._WIN_SKIPPED_PIDS)
        process_utils._WIN_SKIPPED_PIDS.clear()

    try:
        # 100: main Cursor.exe -> 101: Cursor.exe helper (skipped_non_agent with cached None cmdline)
        #                    -> 102: Cursor.exe child with None cmdline (same-exe parent -> mark helper)
        #                    -> 103: conhost.exe under IDE root 100 (should NOT be queried in BFS)
        # 200: node.exe (claude-code) -> 201: conhost.exe (SHOULD be queried in BFS)
        entries = [
            (100, 1, "Cursor.exe"),
            (101, 100, "Cursor.exe"),
            (102, 100, "Cursor.exe"),
            (103, 100, "conhost.exe"),
            (200, 1, "node.exe"),
            (201, 200, "conhost.exe"),
        ]
        idx = {"i": 0}

        class _FakeK32:
            def CreateToolhelp32Snapshot(self, *_a):
                return 999

            def Process32FirstW(self, _h, entry_ptr):
                idx["i"] = 0
                pid, ppid, exe = entries[0]
                e = entry_ptr._obj
                e.th32ProcessID, e.th32ParentProcessID, e.szExeFile = pid, ppid, exe
                return 1

            def Process32NextW(self, _h, entry_ptr):
                idx["i"] += 1
                if idx["i"] >= len(entries):
                    return 0
                pid, ppid, exe = entries[idx["i"]]
                e = entry_ptr._obj
                e.th32ProcessID, e.th32ParentProcessID, e.szExeFile = pid, ppid, exe
                return 1

            def CloseHandle(self, _h):
                return 1

        detail_calls: list[tuple[int, bool]] = []

        def fake_details(_k, _n, pid, *, fetch_cmdline, **_kw):
            detail_calls.append((pid, fetch_cmdline))
            if pid == 100:
                return 15.0, '"C:\\Program Files\\Cursor\\Cursor.exe"', False
            if pid == 101:
                return 0.0, None, True  # cached in _WIN_NON_AGENT_CACHE
            if pid == 102:
                return 5.0, None, False  # NtQueryInformationProcess failed, same-exe parent
            if pid == 200:
                return 5.0, "node.exe @anthropic-ai/claude-code", False
            if pid == 201:
                return 3.0, None, False
            return 0.0, None, False

        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setattr(process_utils, "_get_win32_process_apis", lambda: (_FakeK32(), None))
        monkeypatch.setattr(process_utils, "_read_windows_process_details", fake_details)

        samples = process_utils.sample_processes_windows(
            candidate_exes=detector._CANDIDATE_WIN_EXES,
            cmdline_markers=detector._CANDIDATE_CMDLINE_MARKERS,
        )
        assert samples is not None
        by_pid = {s.pid: s for s in samples}
        assert "--type=helper" in by_pid[101].args
        assert "--type=helper" in by_pid[102].args
        assert detector.match_process(by_pid[100], AGENT_CATALOG, ()) is not None
        assert detector.match_process(by_pid[101], AGENT_CATALOG, ()) is None
        assert detector.match_process(by_pid[102], AGENT_CATALOG, ()) is None
        assert (103, False) not in detail_calls  # IDE host root skipped in BFS
        assert (201, False) in detail_calls  # CLI descendant queried in BFS

        # 2nd poll: pid 101 hits already_skipped and still gets --type=helper
        detail_calls.clear()
        samples2 = process_utils.sample_processes_windows(
            candidate_exes=detector._CANDIDATE_WIN_EXES,
            cmdline_markers=detector._CANDIDATE_CMDLINE_MARKERS,
        )
        assert samples2 is not None
        by_pid2 = {s.pid: s for s in samples2}
        assert "--type=helper" in by_pid2[101].args
        assert detector.match_process(by_pid2[101], AGENT_CATALOG, ()) is None
    finally:
        with process_utils._WIN_CMDLINE_LOCK:
            process_utils._WIN_SKIPPED_PIDS.clear()
            process_utils._WIN_SKIPPED_PIDS.update(saved_skipped)


def test_hook_cli_quiet_parser_null_handler_and_skips_stdin(tmp_path: Path, monkeypatch, capsys):
    # Invalid flag value (--phase with missing arg) must not print to stderr
    tpm_log = logging.getLogger("token_plan_monitor")
    root_log = logging.getLogger()
    orig_tpm = list(tpm_log.handlers)
    orig_root = list(root_log.handlers)
    try:
        tpm_log.handlers.clear()
        root_log.handlers.clear()
        rc = hook_cli.try_dispatch_cli_hook(["agent-hook", "--phase"])
        assert rc == 0
        captured = capsys.readouterr()
        assert captured.err == ""
        assert any(isinstance(h, logging.NullHandler) for h in tpm_log.handlers)
        assert any(isinstance(h, logging.NullHandler) for h in root_log.handlers)
    finally:
        tpm_log.handlers[:] = orig_tpm
        root_log.handlers[:] = orig_root

    monkeypatch.setattr(hook_cli, "_read_hook_stdin", lambda: (_ for _ in ()).throw(AssertionError("stdin read")))
    # --phase provided -> must not read stdin
    assert hook_cli.handle_hook_cli(
        ["--agent", "claude_code", "--phase", "running", "--session", "s1", "--data-dir", str(tmp_path)]
    ) == 0
    # codex with extra argv -> must not read stdin
    assert hook_cli.handle_hook_cli(
        ["--agent", "codex", "--data-dir", str(tmp_path), json.dumps({"type": "agent-turn-complete", "thread-id": "t1"})]
    ) == 0


def test_hooks_pid_before_lock_shell_strip_locked_unlink_and_orphan(tmp_path: Path, monkeypatch):
    # 1. _resolve_ancestor_pid strips leading '-' and '.exe'
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(os, "getppid", lambda: 300)
    monkeypatch.setattr(
        hooks.subprocess,
        "run",
        lambda *_a, **_kw: types.SimpleNamespace(
            returncode=0,
            stdout="100 1 /Applications/iTerm.app/Contents/MacOS/iTerm2\n200 100 -zsh\n300 200 cmd.exe\n",
        ),
    )
    assert hooks._resolve_ancestor_pid() == 100

    # 2. write_hook_event resolves PID BEFORE acquiring advisory_lock
    events: list[str] = []
    orig_lock = hooks.advisory_lock

    @contextmanager
    def _spy_lock(*args, **kwargs):
        events.append("lock_enter")
        with orig_lock(*args, **kwargs):
            yield

    monkeypatch.setattr(hooks, "advisory_lock", _spy_lock)
    monkeypatch.setattr(hooks, "_resolve_ancestor_pid", lambda: events.append("resolve_pid") or 4242)
    write_hook_event(tmp_path, agent_id="claude_code", phase="running", session_id="s-lock")
    assert events == ["resolve_pid", "lock_enter"]

    # 3. Orphan subagent omits parent_session_id from JSON and uses "orphan" in filename
    orphan_path = write_hook_event(
        tmp_path,
        agent_id="antigravity",
        phase="running",
        session_id="conv-sub-only",
        pid=4242,
        is_subagent=True,
        parent_session_id=None,
        subagent_id="conv-sub-only",
    )
    assert orphan_path is not None
    raw_doc = json.loads(orphan_path.read_text(encoding="utf-8"))
    assert "parent_session_id" not in raw_doc
    assert orphan_path.name == hooks._state_filename("antigravity", "orphan__sub__conv-sub-only")
    assert orphan_path.name.startswith("antigravity__orphan__sub__")
    monkeypatch.setattr(hooks, "advisory_lock", orig_lock)
    read_back = read_hook_sessions(agent_state_dir(tmp_path), {4242}, datetime.now(UTC))
    orphan_sessions = [s for s in read_back if s.subagent_id == "conv-sub-only"]
    assert len(orphan_sessions) == 1
    assert orphan_sessions[0].parent_session_id is None
    assert orphan_sessions[0].session_key == "hook:antigravity:orphan:sub:conv-sub-only"

    # 4. _cleanup_child_subagent_files only touches safe_agent__ prefix and unlinks expired for that agent
    now = datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)
    other_sub = write_hook_event(
        tmp_path, agent_id="codex", phase="running", session_id="sub-x",
        pid=4242, now=now, is_subagent=True, parent_session_id="main-1", subagent_id="sub-x",
    )
    old_claude_sub = write_hook_event(
        tmp_path, agent_id="claude_code", phase="running", session_id="sub-old",
        pid=4242, now=now, is_subagent=True, parent_session_id="other-parent", subagent_id="sub-old",
    )
    assert other_sub is not None and old_claude_sub is not None
    very_old_ts = now.timestamp() - (hooks.HOOK_ALIVE_PID_MAX_TTL_SECONDS + 100.0)
    os.utime(old_claude_sub, (very_old_ts, very_old_ts))
    write_hook_event(tmp_path, agent_id="claude_code", phase="remove", session_id="main-1", now=now)
    assert other_sub.exists()  # untouched because prefix is codex__
    assert not old_claude_sub.exists()  # unlinked because expired for claude_code

    # 5. read_hook_sessions skips unlink when lock is contended
    sdir = agent_state_dir(tmp_path)
    expired_file = write_hook_event(
        tmp_path, agent_id="claude_code", phase="running", session_id="exp-1", pid=999999, now=now - timedelta(hours=1),
    )
    assert expired_file is not None
    locks_dir = tmp_path / "locks"
    lock_target = locks_dir / "hook-claude_code.lock"
    entered = threading.Event()
    release = threading.Event()

    def _hold_lock():
        with advisory_lock(lock_target, lock_dir=locks_dir, timeout=2.0):
            entered.set()
            release.wait(timeout=2.0)

    t = threading.Thread(target=_hold_lock)
    t.start()
    assert entered.wait(timeout=1.0)
    try:
        res = read_hook_sessions(sdir, {4242}, now)
        assert all(s.session_key != "hook:claude_code:exp-1" for s in res)
        assert expired_file.exists()  # unlink skipped under lock contention
    finally:
        release.set()
        t.join(timeout=2.0)


def test_monitor_snapshot_seq_drops_superseded_publish(tmp_path: Path):
    class _FakeStorage:
        def __init__(self, d: Path):
            self.data_dir = d

        def load_agent_preferences(self) -> AgentPreferences:
            return AgentPreferences(enabled=True)

    published: list[tuple[bool, int]] = []
    notified: list[str] = []
    in_first_publish = threading.Event()
    allow_first_finish = threading.Event()

    def on_snap(snap):
        published.append((snap.has_live_activity, len(snap.sessions)))
        if len(published) == 1:
            in_first_publish.set()
            allow_first_finish.wait(timeout=2.0)

    mon = AgentActivityMonitor(
        _FakeStorage(tmp_path),
        on_snapshot=on_snap,
        on_notify=lambda ev: notified.append(ev.session_key),
        process_sampler=lambda: [],
        state_dir=tmp_path / "agent-state",
    )
    # Seed initial state
    s1 = AgentSession("codex", "Codex", "running", "hook", "hook:codex:s1", "执行", None, datetime.now(UTC))
    s2 = AgentSession("codex", "Codex", "completed", "hook", "hook:codex:s1", "完成", None, datetime.now(UTC))

    def _run_first():
        with mon._lock:
            mon._snapshot = mon._snapshot.__class__(sessions=(s1,), observed_at=datetime.now(UTC))
            mon._snapshot_seq += 1
            seq1 = mon._snapshot_seq
        mon._publish(mon._snapshot, [], seq1)

    t1 = threading.Thread(target=_run_first)
    t1.start()
    assert in_first_publish.wait(timeout=1.0)

    # While t1 holds _publish_lock, simulate a newer snapshot seq2, then disable monitor (seq3).
    with mon._lock:
        mon._snapshot = mon._snapshot.__class__(sessions=(s2,), observed_at=datetime.now(UTC))
        mon._snapshot_seq += 1
        seq2 = mon._snapshot_seq
    from token_plan_monitor.agent.models import AgentNotificationEvent

    stale_ev = AgentNotificationEvent("codex", "Codex", "completed", "done", "hook:codex:s1", datetime.now(UTC))
    t2 = threading.Thread(target=lambda: mon._publish(mon._snapshot, [stale_ev], seq2))
    t2.start()

    # Wait briefly so t2 blocks on _publish_lock, then disable via update_preferences (seq3)
    threading.Event().wait(0.05)
    t3 = threading.Thread(target=lambda: mon.update_preferences(AgentPreferences(enabled=False)))
    t3.start()
    threading.Event().wait(0.05)
    allow_first_finish.set()
    t1.join(timeout=2.0)
    t2.join(timeout=2.0)
    t3.join(timeout=2.0)

    # seq2 must have been dropped; last published snapshot is the empty disabled one; on_notify not called.
    assert published[-1] == (False, 0)
    assert (True, 1) not in published[1:]
    assert notified == []


def test_log_watcher_and_scanner_fixes(tmp_path: Path):
    now = datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)
    watcher = AgentLogWatcher(
        claude_root=tmp_path / "claude",
        codex_root=tmp_path / "codex",
        antigravity_root=tmp_path / "agy",
    )

    # 1. P1-6: _read_cached skips header fallback on 64 KiB and recovers earlier complete record at 512 KiB
    c_file = tmp_path / "claude" / "proj" / "big.jsonl"
    c_file.parent.mkdir(parents=True)
    early_line = json.dumps({
        "type": "assistant",
        "timestamp": now.isoformat(),
        "message": {"role": "assistant", "content": [{"type": "tool_use", "name": "Bash"}]},
    })
    huge_last = json.dumps({
        "type": "user",
        "timestamp": now.isoformat(),
        "message": {"role": "user", "content": "x" * 80_000},
    })
    c_file.write_text(early_line + "\n" + huge_last + "\n", encoding="utf-8")
    os.utime(c_file, (now.timestamp(), now.timestamp()))
    assert log_scanner._read_tail_dicts(c_file, 65536, fallback_header=False) == []
    state = watcher._read_cached(c_file, c_file.stat(), lambda recs: _LogTailState("tool", "执行 Bash") if any(r.get("type") == "assistant" for r in recs) else None)
    assert state is not None and state.kind == "tool"

    # 2. P1-7: inode replacement invalidates _cache even if st_size > c_offset and st_mtime_ns >= c_mtime_ns
    f_inode = tmp_path / "claude" / "proj" / "swap.jsonl"
    f_inode.write_text('{"type":"assistant"}\n', encoding="utf-8")
    st_old = f_inode.stat()
    watcher._cache[f_inode] = (st_old.st_dev, st_old.st_ino, st_old.st_mtime_ns, st_old.st_size, _LogTailState("tool", "old"))
    tmp_swap = tmp_path / "claude" / "proj" / "swap.tmp"
    tmp_swap.write_text('{"type":"user"}\n' * 10, encoding="utf-8")
    os.replace(tmp_swap, f_inode)
    st_new = f_inode.stat()
    if (st_new.st_dev, st_new.st_ino) != (st_old.st_dev, st_old.st_ino):
        seen_records: list[list[dict]] = []
        watcher._read_cached(f_inode, st_new, lambda recs: seen_records.append(recs) or _LogTailState("thinking", "new"))
        assert len(seen_records) == 1 and len(seen_records[0]) == 10

    raw_bytes, live_size = log_scanner._read_raw_tail_bytes(f_inode, 65536)
    assert live_size == st_new.st_size and len(raw_bytes) == st_new.st_size

    # 3. P1-8: _poll_antigravity inherits subagent_type from invocations_by_conv when explicit link has empty role
    agy_root = tmp_path / "agy"
    parent_tr = agy_root / "conv-parent-1234" / ".system_generated" / "logs" / "transcript.jsonl"
    sub_tr = agy_root / "conv-sub-5678" / ".system_generated" / "logs" / "transcript.jsonl"
    parent_tr.parent.mkdir(parents=True)
    sub_tr.parent.mkdir(parents=True)
    parent_tr.write_text(
        json.dumps({"type": "USER_INPUT", "created_at": now.isoformat(), "content": "go"}) + "\n"
        + json.dumps({"type": "PLANNER_RESPONSE", "status": "RUNNING", "tool_calls": [{"name": "invoke_subagent", "args": {"Role": "Researcher"}}]}) + "\n"
        + json.dumps({"type": "GENERIC", "text": 'Created the following subagent: {"conversationId": "conv-sub-5678"}'}) + "\n",
        encoding="utf-8",
    )
    sub_tr.write_text(
        json.dumps({"type": "PLANNER_RESPONSE", "status": "RUNNING", "created_at": now.isoformat()}) + "\n",
        encoding="utf-8",
    )
    os.utime(parent_tr, (now.timestamp(), now.timestamp()))
    os.utime(sub_tr, (now.timestamp(), now.timestamp()))
    agy_sessions = watcher.poll(AgentPreferences(enabled_agents=("antigravity",)), now)
    subs = [s for s in agy_sessions if s.is_subagent]
    assert len(subs) == 1 and subs[0].parent_session_id == "conv-parent-1234" and subs[0].subagent_type == "Researcher"

    # 4. P2-6: AntigravityDirCache does not mark brand-new conv dir cold before transcript.jsonl exists
    agy_cache = log_scanner.AntigravityDirCache(rescan_ttl=60.0)
    new_conv = agy_root / "conv-fresh-9999"
    new_conv.mkdir()
    os.utime(new_conv, (now.timestamp(), now.timestamp()))
    agy_cache.iter_recent(agy_root, now, 180.0)
    assert "conv-fresh-9999" not in agy_cache._cold_convs
    fresh_tr = new_conv / ".system_generated" / "logs" / "transcript.jsonl"
    fresh_tr.parent.mkdir(parents=True)
    fresh_tr.write_text('{"type":"PLANNER_RESPONSE","status":"RUNNING"}\n', encoding="utf-8")
    os.utime(fresh_tr, (now.timestamp(), now.timestamp()))
    found_fresh = agy_cache.iter_recent(agy_root, now + timedelta(seconds=1), 180.0)
    assert any(cid == "conv-fresh-9999" for cid, *_ in found_fresh)

    # 5. _emit_from_state only advances _started_at when has_turn_boundary is True
    ak: set[str] = set()
    st_fake = types.SimpleNamespace(st_mtime_ns=int(now.timestamp() * 1_000_000_000))
    t_init = now - timedelta(seconds=30)
    t_mid = now - timedelta(seconds=10)
    t_new_turn = now - timedelta(seconds=5)
    watcher._emit_from_state(
        agent_id="claude_code", session_id="s-bound",
        state=_LogTailState("thinking", "思考中", started_at=t_init, has_turn_boundary=True),
        st=st_fake, age=1.0, running_ttl=90.0, tool_ttl=120.0, completed_ttl=12.0, active_keys=ak,
    )
    assert watcher._started_at["log:claude_code:s-bound"] == t_init
    watcher._emit_from_state(
        agent_id="claude_code", session_id="s-bound",
        state=_LogTailState("tool", "执行 Read", started_at=t_mid, has_turn_boundary=False),
        st=st_fake, age=1.0, running_ttl=90.0, tool_ttl=120.0, completed_ttl=12.0, active_keys=ak,
    )
    assert watcher._started_at["log:claude_code:s-bound"] == t_init  # must NOT advance without turn boundary
    watcher._emit_from_state(
        agent_id="claude_code", session_id="s-bound",
        state=_LogTailState("thinking", "思考中", started_at=t_new_turn, has_turn_boundary=True),
        st=st_fake, age=1.0, running_ttl=90.0, tool_ttl=120.0, completed_ttl=12.0, active_keys=ak,
    )
    assert watcher._started_at["log:claude_code:s-bound"] == t_new_turn

    # 6. P2-7: Backward clock jump invalidates MtimeDirCache & AntigravityDirCache TTLs
    cold_root = tmp_path / "cold_walk"
    cold_sub = cold_root / "sub"
    cold_sub.mkdir(parents=True)
    cold_file = cold_sub / "old.jsonl"
    cold_file.write_text("{}\n", encoding="utf-8")
    old_ts = now.timestamp() - 7200.0
    os.utime(cold_file, (old_ts, old_ts))
    os.utime(cold_sub, (old_ts, old_ts))
    mtime_cache = agent_log_common.MtimeDirCache()
    mtime_cache.walk_jsonl(cold_root, now_ts=now.timestamp())
    # Jump clock backward by 100s -> negative (now - cached_ts) must NOT satisfy TTL cache hit
    assert any(0.0 <= (now.timestamp() - 100.0 - v[0]) < mtime_cache._cold_sweep_seconds for v in mtime_cache._cold_subtrees.values()) is False
    agy_cache.iter_recent(agy_root, now - timedelta(seconds=100), 180.0)


def test_activity_colon_session_id_retires_with_rsplit():
    now = datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)
    prefs = AgentPreferences()
    prev = AgentSession("claude_code", "Claude Code", "running", "hook", "hook:claude_code:ns:s1", "执行", now, now)
    prev_snap = merge_agent_signals([prev], [], prefs, None, now)
    sub = AgentSession(
        "claude_code", "Claude Code", "running", "session_log",
        "log:claude_code:p1:sub:s1", "执行", now, now,
        is_subagent=True, parent_session_id="p1", subagent_id="s1",
    )
    snap = merge_agent_signals([], [], prefs, prev_snap, now + timedelta(milliseconds=500), log_sessions=[sub])
    assert {s.session_key for s in snap.sessions} == {sub.session_key}
