from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime, timedelta

from token_plan_monitor.agent.hook_cli import (
    default_hook_command,
    handle_hook_cli,
    parse_claude_hook_payload,
)
from token_plan_monitor.agent.hook_install import (
    apply_claude_hook_install,
    codex_hook_snippet,
    inspect_claude_hooks,
    plan_claude_hook_install,
    remove_claude_hook_install,
)
from token_plan_monitor.agent.hooks import (
    CLAUDE_HOOK_MARKER,
    HOOK_COMPLETED_TTL_SECONDS,
    HOOK_RUNNING_TTL_SECONDS,
    HOOK_WAITING_TTL_SECONDS,
    agent_state_dir,
    hook_ttl_for_phase,
    read_hook_sessions,
    write_hook_event,
)


def test_parse_claude_hook_payload_strips_secrets_and_control_chars():
    payload = json.dumps({
        "session_id": "sess-123",
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash\x1b[31m",
        "tool_input": {"command": "SECRET_TOKEN=sk-secret"},
        "prompt": "do not persist my prompt",
    })
    phase, detail, sid = parse_claude_hook_payload(payload)
    assert phase == "running"
    assert sid == "sess-123"
    assert "Bash" in detail
    assert "sk-secret" not in detail
    assert "prompt" not in detail

    wait_phase, wait_detail, _ = parse_claude_hook_payload(
        json.dumps({"hook_event_name": "PermissionRequest", "tool_name": "Edit"})
    )
    assert wait_phase == "waiting_approval"
    assert "Edit" in wait_detail

    done_phase, _, _ = parse_claude_hook_payload(json.dumps({"hook_event_name": "Stop"}))
    assert done_phase == "completed"


def test_write_and_read_hook_sessions_with_dead_pid_and_ttl(tmp_path):
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    written = write_hook_event(
        tmp_path,
        agent_id="claude_code",
        phase="running",
        session_id="s1",
        detail="执行 Read",
        pid=4321,
        now=now,
    )
    assert written is not None
    assert written.exists()
    if os.name == "posix":
        assert (written.stat().st_mode & 0o777) == 0o600

    state_dir = agent_state_dir(tmp_path)
    sessions = read_hook_sessions(state_dir, {4321}, now + timedelta(seconds=5))
    assert len(sessions) == 1
    assert sessions[0].phase == "running"
    assert sessions[0].detail == "执行 Read"

    # Dead PID cleans up the stale file automatically.
    after_dead = read_hook_sessions(state_dir, {9999}, now + timedelta(seconds=5))
    assert after_dead == []
    assert not written.exists()


def test_write_hook_event_lock_contention_fails_fast(tmp_path):
    import threading
    import time

    import pytest

    from token_plan_monitor.agent.hooks import HOOK_LOCK_TIMEOUT_SECONDS
    from token_plan_monitor.core.atomic_io import advisory_lock

    locks_dir = tmp_path / "locks"
    locks_dir.mkdir(parents=True)
    lock_target = locks_dir / "hook-claude_code.lock"
    held = threading.Event()
    release = threading.Event()

    def hold_lock() -> None:
        with advisory_lock(lock_target, lock_dir=locks_dir, timeout=5):
            held.set()
            release.wait(timeout=10)

    holder = threading.Thread(target=hold_lock)
    holder.start()
    try:
        assert held.wait(timeout=5)
        started = time.monotonic()
        with pytest.raises(OSError):
            write_hook_event(
                tmp_path,
                agent_id="claude_code",
                phase="running",
                session_id="s-lock",
            )
        elapsed = time.monotonic() - started
        # Give up at the short configured timeout, never as late as the host's 5s kill.
        assert HOOK_LOCK_TIMEOUT_SECONDS - 0.25 <= elapsed < 5.0
    finally:
        release.set()
        holder.join(timeout=5)


def test_write_hook_event_rejects_symlinks(tmp_path):
    state_dir = agent_state_dir(tmp_path)
    state_dir.mkdir(parents=True)
    target = tmp_path / "outside.json"
    target.write_text("keep", encoding="utf-8")
    # Even if an unrelated symlink file exists, read_hook_sessions skips it.
    sym = state_dir / "bad__link__000.json"
    try:
        sym.symlink_to(target)
    except OSError:
        return
    assert read_hook_sessions(state_dir, None, datetime.now(UTC)) == []


def test_handle_hook_cli_fast_path(tmp_path):
    payload = json.dumps({
        "session_id": "cli-1",
        "hook_event_name": "PermissionRequest",
        "tool_name": "Write",
    })
    rc = handle_hook_cli(
        ["--agent", "claude_code", "--pid", "777", "--data-dir", str(tmp_path)],
        stdin_text=payload,
    )
    assert rc == 0
    sessions = read_hook_sessions(agent_state_dir(tmp_path), {777}, datetime.now(UTC))
    assert len(sessions) == 1
    assert sessions[0].phase == "waiting_approval"
    assert "Write" in sessions[0].detail


def test_claude_hook_install_preserves_existing_hooks_and_uninstalls_cleanly(tmp_path):
    settings_path = tmp_path / "settings.json"
    settings_path.write_text(
        json.dumps({
            "model": "claude-sonnet-4-5",
            "hooks": {
                "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo user-hook"}]}]
            },
        }),
        encoding="utf-8",
    )
    cmd = default_hook_command("claude_code")
    assert "#" not in cmd
    assert CLAUDE_HOOK_MARKER in cmd
    assert "notify =" in codex_hook_snippet(cmd)
    assert len(plan_claude_hook_install(settings_path, cmd)) >= 4
    assert not inspect_claude_hooks(settings_path)

    backup = apply_claude_hook_install(settings_path, cmd, clock=lambda: 1700000000.0)
    assert backup is not None and backup.exists()
    assert inspect_claude_hooks(settings_path)

    doc = json.loads(settings_path.read_text(encoding="utf-8"))
    assert doc["model"] == "claude-sonnet-4-5"
    pre_tool = doc["hooks"]["PreToolUse"]
    assert any("echo user-hook" in json.dumps(item) for item in pre_tool)
    assert any(CLAUDE_HOOK_MARKER in json.dumps(item) for item in pre_tool)

    # Re-applying is idempotent (no duplicate marker entries).
    apply_claude_hook_install(settings_path, cmd, clock=lambda: 1700000001.0)
    doc2 = json.loads(settings_path.read_text(encoding="utf-8"))
    marker_count = sum(1 for item in doc2["hooks"]["PreToolUse"] if CLAUDE_HOOK_MARKER in json.dumps(item))
    assert marker_count == 1

    # Removal restores user hook without touching unrelated keys.
    rm_backup = remove_claude_hook_install(settings_path, clock=lambda: 1700000002.0)
    assert rm_backup is not None
    assert not inspect_claude_hooks(settings_path)
    doc3 = json.loads(settings_path.read_text(encoding="utf-8"))
    assert doc3["model"] == "claude-sonnet-4-5"
    assert len(doc3["hooks"]["PreToolUse"]) == 1


def test_default_hook_command_prefers_macos_bundle_launcher(tmp_path, monkeypatch):
    import sys

    import token_plan_monitor.agent.hook_cli as hook_cli_mod

    macos_dir = tmp_path / "TokenPlanMonitor.app/Contents/MacOS"
    macos_dir.mkdir(parents=True)
    py_bin = macos_dir / "python"
    launcher = macos_dir / "TokenPlanMonitor"
    py_bin.write_text("", encoding="utf-8")
    launcher.write_text("", encoding="utf-8")

    monkeypatch.setattr(hook_cli_mod, "is_frozen", lambda: True)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "executable", str(py_bin))
    cmd = default_hook_command("claude_code")
    assert str(launcher.resolve()) in cmd
    assert "agent-hook --agent claude_code" in cmd


def test_write_hook_event_omitting_pid_does_not_get_killed_as_dead_subshell(tmp_path, monkeypatch):
    import token_plan_monitor.agent.hooks as hooks_mod

    monkeypatch.setattr(hooks_mod, "_resolve_ancestor_pid", lambda: None)
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    written = write_hook_event(
        tmp_path,
        agent_id="claude_code",
        phase="running",
        session_id="subshell-sess",
        detail="执行 Bash",
        now=now,
    )
    assert written is not None
    sessions = read_hook_sessions(agent_state_dir(tmp_path), {9999}, now + timedelta(seconds=5))
    assert len(sessions) == 1
    assert sessions[0].pid is None
    assert sessions[0].phase == "running"


def test_windows_hook_command_uses_double_quotes_and_preserves_backslashes(monkeypatch):
    import sys

    import token_plan_monitor.agent.hook_cli as hook_cli_mod

    monkeypatch.setattr(hook_cli_mod, "is_frozen", lambda: True)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "executable", r"C:\Program Files\TokenPlanMonitor\TokenPlanMonitor.exe")
    cmd = default_hook_command("claude_code")
    assert "'" not in cmd
    assert cmd.startswith('"')
    assert r'C:\Program Files\TokenPlanMonitor\TokenPlanMonitor.exe"' in cmd

    snippet = codex_hook_snippet()
    assert "TokenPlanMonitor.exe" in snippet
    assert "notify =" in snippet
    custom_snippet = codex_hook_snippet(
        r'"C:\Program Files\TokenPlanMonitor\TokenPlanMonitor.exe" agent-hook --agent codex'
    )
    assert r"C:\\Program Files\\TokenPlanMonitor\\TokenPlanMonitor.exe" in custom_snippet


def test_hook_cli_none_stdin_oversized_payload_venv_symlink_and_posttooluse(tmp_path, monkeypatch):
    import os
    import sys

    import token_plan_monitor.agent.hook_cli as hook_cli_mod
    import token_plan_monitor.agent.hooks as hooks_mod
    from token_plan_monitor.agent.hook_cli import (
        default_hook_argv,
        handle_hook_cli,
        parse_claude_hook_payload,
    )
    from token_plan_monitor.agent.hook_install import CLAUDE_HOOK_EVENTS

    assert any(name == "PostToolUse" for name, _ in CLAUDE_HOOK_EVENTS)

    # 1. sys.stdin is None (Windows --windowed) must not crash
    monkeypatch.setattr(sys, "stdin", None)
    monkeypatch.setattr(hooks_mod, "_resolve_ancestor_pid", lambda: None)
    rc = handle_hook_cli(
        ["--agent", "codex", "--data-dir", str(tmp_path), '{"type":"agent-turn-complete","thread-id":"t1"}']
    )
    assert rc == 0
    sessions = read_hook_sessions(agent_state_dir(tmp_path), None, datetime.now(UTC))
    assert any(s.agent_id == "codex" and s.phase == "completed" for s in sessions)

    # 2. Oversized truncated Claude payload (>8KB) preserves real session_id via partial regex fallback
    big_prefix = (
        '{"session_id":"real-sess-99","hook_event_name":"PreToolUse","tool_name":"Write",'
        '"tool_input":{"content":"' + ("x" * 20000)
    )
    phase, detail, sid = parse_claude_hook_payload(big_prefix)
    assert phase == "running"
    assert sid == "real-sess-99"
    assert "Write" in detail

    # 3. Non-frozen default_hook_argv preserves venv symlink path without dereferencing
    venv_bin = tmp_path / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    host_py = tmp_path / "host-python"
    host_py.write_text("", encoding="utf-8")
    venv_py = venv_bin / "python"
    try:
        os.symlink(host_py, venv_py)
    except OSError:
        venv_py = None
    if venv_py is not None:
        monkeypatch.setattr(hook_cli_mod, "is_frozen", lambda: False)
        monkeypatch.setattr(sys, "executable", str(venv_py))
        argv = default_hook_argv("claude_code")
        assert argv[0] == os.path.abspath(str(venv_py))


def test_claude_subagent_hooks_isolation_and_cli_flags(tmp_path, monkeypatch):
    import token_plan_monitor.agent.hooks as hooks_mod
    from token_plan_monitor.agent.hook_cli import parse_claude_hook_event
    from token_plan_monitor.agent.hook_install import claude_hooks_support_subagents

    monkeypatch.setattr(hooks_mod, "_resolve_ancestor_pid", lambda: None)

    # 1. Legacy hook install lacks SubagentStart/SubagentStop; new install supports both
    legacy_path = tmp_path / "legacy-settings.json"
    legacy_path.write_text(json.dumps({
        "hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": f"echo {CLAUDE_HOOK_MARKER}"}]}]}
    }), encoding="utf-8")
    assert inspect_claude_hooks(legacy_path) is True
    assert claude_hooks_support_subagents(legacy_path) is False

    modern_path = tmp_path / "modern-settings.json"
    apply_claude_hook_install(modern_path, default_hook_command("claude_code"), clock=lambda: 1700000010.0)
    assert claude_hooks_support_subagents(modern_path) is True

    # 2. Main session + SubagentStart + Subagent PreToolUse + SubagentStop never clobber main session
    assert handle_hook_cli(
        ["--agent", "claude_code", "--data-dir", str(tmp_path)],
        stdin_text=json.dumps({"session_id": "main-1", "hook_event_name": "UserPromptSubmit"}),
    ) == 0
    assert handle_hook_cli(
        ["--agent", "claude_code", "--data-dir", str(tmp_path)],
        stdin_text=json.dumps({
            "session_id": "main-1",
            "hook_event_name": "SubagentStart",
            "agent_id": "sub-77",
            "agent_type": "Explore",
        }),
    ) == 0
    assert handle_hook_cli(
        ["--agent", "claude_code", "--data-dir", str(tmp_path)],
        stdin_text=json.dumps({
            "session_id": "main-1",
            "hook_event_name": "PermissionRequest",
            "tool_name": "Bash",
            "agent_id": "sub-77",
            "agent_type": "Explore",
        }),
    ) == 0

    sessions = read_hook_sessions(agent_state_dir(tmp_path), None, datetime.now(UTC))
    mains = [s for s in sessions if not s.is_subagent]
    subs = [s for s in sessions if s.is_subagent]
    assert len(mains) == 1 and mains[0].phase == "running"
    assert len(subs) == 1
    assert subs[0].phase == "waiting_approval"
    assert subs[0].parent_session_id == "main-1"
    assert subs[0].subagent_id == "sub-77"
    assert subs[0].subagent_type == "Explore"

    # SubagentStop marks ONLY sub-77 completed, keeping main-1 running
    assert handle_hook_cli(
        ["--agent", "claude_code", "--data-dir", str(tmp_path)],
        stdin_text=json.dumps({
            "session_id": "main-1",
            "hook_event_name": "SubagentStop",
            "agent_id": "sub-77",
            "agent_type": "Explore",
        }),
    ) == 0
    sessions_after = read_hook_sessions(agent_state_dir(tmp_path), None, datetime.now(UTC))
    mains_after = [s for s in sessions_after if not s.is_subagent]
    subs_after = [s for s in sessions_after if s.is_subagent]
    assert mains_after[0].phase == "running"
    assert subs_after[0].phase == "completed"

    # 3. CLI --subagent flags and oversized payload extraction
    assert handle_hook_cli([
        "--agent", "antigravity",
        "--data-dir", str(tmp_path),
        "--subagent",
        "--parent-session", "conv-main",
        "--session", "conv-sub-1",
        "--subagent-type", "Researcher",
        "--phase", "running",
        "--detail", "搜索代码",
    ]) == 0
    all_sessions = read_hook_sessions(agent_state_dir(tmp_path), None, datetime.now(UTC))
    agy_subs = [s for s in all_sessions if s.agent_id == "antigravity" and s.is_subagent]
    assert len(agy_subs) == 1
    assert agy_subs[0].parent_session_id == "conv-main"
    assert agy_subs[0].subagent_type == "Researcher"

    big_sub = (
        '{"session_id":"main-9","hook_event_name":"PreToolUse","tool_name":"Grep",'
        '"agent_id":"ag-9","agent_type":"Plan","tool_input":{"q":"' + ("a" * 15000)
    )
    parsed = parse_claude_hook_event(big_sub)
    assert parsed.is_subagent is True
    assert parsed.parent_session_id == "main-9"
    assert parsed.subagent_id == "ag-9"
    assert parsed.subagent_type == "Plan"

    # 4. Subsequent PreToolUse/SubagentStop omitting agent_type preserves earlier subagent_type,
    #    and SessionEnd cleans up child subagent state files for that parent_session_id.
    assert handle_hook_cli(
        ["--agent", "claude_code", "--data-dir", str(tmp_path)],
        stdin_text=json.dumps({
            "session_id": "main-1",
            "hook_event_name": "PreToolUse",
            "tool_name": "Read",
            "agent_id": "sub-77",
        }),
    ) == 0
    preserved = [
        s for s in read_hook_sessions(agent_state_dir(tmp_path), None, datetime.now(UTC))
        if s.subagent_id == "sub-77"
    ]
    assert len(preserved) == 1 and preserved[0].subagent_type == "Explore"

    assert handle_hook_cli(
        ["--agent", "claude_code", "--data-dir", str(tmp_path)],
        stdin_text=json.dumps({"session_id": "main-1", "hook_event_name": "SessionEnd"}),
    ) == 0
    remaining_claude = [
        s for s in read_hook_sessions(agent_state_dir(tmp_path), None, datetime.now(UTC))
        if s.agent_id == "claude_code"
    ]
    assert remaining_claude == []


def test_agent_hooks_hot_path_does_not_import_claude_code() -> None:
    import subprocess

    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys, token_plan_monitor.agent.hooks, token_plan_monitor.agent.hook_cli; "
                "assert 'token_plan_monitor.core.claude_code' not in sys.modules"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_antigravity_native_hooks_install_and_cli_emits_empty_json(tmp_path, capsys):
    from token_plan_monitor.agent.hook_cli import parse_antigravity_hook_event
    from token_plan_monitor.agent.hook_install import (
        ANTIGRAVITY_HOOK_GROUP,
        apply_antigravity_hook_install,
        inspect_antigravity_hooks,
        remove_antigravity_hook_install,
    )

    hooks_path = tmp_path / "hooks.json"
    hooks_path.write_text(
        json.dumps({"my-custom-hook": {"PreToolUse": [{"matcher": "run_command", "hooks": []}]}}),
        encoding="utf-8",
    )
    assert inspect_antigravity_hooks(hooks_path) is False

    apply_antigravity_hook_install(hooks_path, "token-plan-monitor agent-hook --agent antigravity", clock=lambda: 100.0)
    assert inspect_antigravity_hooks(hooks_path) is True
    saved = json.loads(hooks_path.read_text(encoding="utf-8"))
    assert "my-custom-hook" in saved
    assert ANTIGRAVITY_HOOK_GROUP in saved
    agy_group = saved[ANTIGRAVITY_HOOK_GROUP]
    assert agy_group["PreInvocation"][0]["type"] == "command"
    assert "hooks" not in agy_group["PreInvocation"][0]
    assert agy_group["Stop"][0]["type"] == "command"
    assert "hooks" not in agy_group["Stop"][0]
    assert agy_group["PreToolUse"][0]["matcher"] == ".*"
    assert agy_group["PreToolUse"][0]["hooks"][0]["type"] == "command"
    assert agy_group["PostToolUse"][0]["matcher"] == ".*"
    assert agy_group["PostToolUse"][0]["hooks"][0]["type"] == "command"

    parsed = parse_antigravity_hook_event(
        json.dumps({
            "hookEventName": "PreToolUse",
            "conversationId": "conv-abc",
            "toolCall": {"name": "read_file", "args": {"Path": "/secret"}},
        })
    )
    assert parsed.phase == "running"
    assert parsed.detail == "执行 read_file"
    assert parsed.session_id == "conv-abc"

    rc = handle_hook_cli(
        ["--agent", "antigravity", "--data-dir", str(tmp_path)],
        stdin_text=json.dumps({"hookEventName": "Stop", "conversationId": "conv-abc"}),
    )
    assert rc == 0
    captured = capsys.readouterr()
    assert captured.out.strip() == "{}"

    remove_antigravity_hook_install(hooks_path, clock=lambda: 200.0)
    assert inspect_antigravity_hooks(hooks_path) is False
    after = json.loads(hooks_path.read_text(encoding="utf-8"))
    assert "my-custom-hook" in after


def test_antigravity_hook_cli_handles_none_stdout(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)
    rc = handle_hook_cli(
        ["--agent", "antigravity", "--event", "Stop", "--data-dir", str(tmp_path)],
        stdin_text="{}",
    )
    assert rc == 0


def test_windows_resolve_ancestor_pid_skips_shell_wrappers_and_guards_loops(monkeypatch):
    import token_plan_monitor.agent.hooks as hooks_mod

    monkeypatch.setattr(hooks_mod.sys, "platform", "win32")
    monkeypatch.setattr(hooks_mod.os, "getppid", lambda: 300)
    monkeypatch.setattr(
        hooks_mod,
        "windows_process_parent_map",
        lambda: {
            300: (200, "cmd.exe"),
            200: (100, "powershell.exe"),
            100: (50, "claude.exe"),
            50: (4, "explorer.exe"),
        },
    )
    assert hooks_mod._resolve_ancestor_pid() == 100

    # Self-parent loop terminates safely without infinite recursion/iteration.
    monkeypatch.setattr(
        hooks_mod,
        "windows_process_parent_map",
        lambda: {300: (300, "cmd.exe")},
    )
    assert hooks_mod._resolve_ancestor_pid() is None

    # Mutual shell cycle and empty process map return None cleanly.
    monkeypatch.setattr(
        hooks_mod,
        "windows_process_parent_map",
        lambda: {300: (200, "cmd.exe"), 200: (300, "powershell.exe")},
    )
    assert hooks_mod._resolve_ancestor_pid() is None

    monkeypatch.setattr(hooks_mod, "windows_process_parent_map", lambda: {})
    assert hooks_mod._resolve_ancestor_pid() is None


def test_windows_git_bash_wrappers_hook_ttl_helper_and_backward_clock_skew(tmp_path, monkeypatch):
    import token_plan_monitor.agent.hooks as hooks_mod

    monkeypatch.setattr(hooks_mod.sys, "platform", "win32")
    monkeypatch.setattr(hooks_mod.os, "getppid", lambda: 600)
    monkeypatch.setattr(
        hooks_mod,
        "windows_process_parent_map",
        lambda: {
            600: (500, "bash.exe"),
            500: (400, "sh.exe"),
            400: (300, "zsh.exe"),
            300: (200, "dash.exe"),
            200: (100, "fish.exe"),
            100: (50, "claude.exe"),
        },
    )
    assert hooks_mod._resolve_ancestor_pid() == 100

    assert hook_ttl_for_phase("waiting_approval") == HOOK_WAITING_TTL_SECONDS
    assert hook_ttl_for_phase("completed") == HOOK_COMPLETED_TTL_SECONDS
    assert hook_ttl_for_phase("running") == HOOK_RUNNING_TTL_SECONDS
    assert hook_ttl_for_phase("idle") == HOOK_RUNNING_TTL_SECONDS

    monkeypatch.setattr(hooks_mod, "_resolve_ancestor_pid", lambda: None)
    t0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    t_future = t0 + timedelta(seconds=60)
    state_file = write_hook_event(
        tmp_path,
        agent_id="claude_code",
        phase="completed",
        session_id="skew-1",
        detail="回合已完成",
        pid=None,
        now=t_future,
    )
    state_dir = agent_state_dir(tmp_path)

    # Heavily future-skewed file (age < -5s) is skipped without deleting the state file.
    assert read_hook_sessions(state_dir, alive_pids=set(), now=t0) == []
    assert state_file.exists()

    # Slight clock jitter within [-5s, 0s] is still accepted.
    within_jitter = read_hook_sessions(state_dir, alive_pids=set(), now=t_future - timedelta(seconds=3))
    assert len(within_jitter) == 1
    assert within_jitter[0].phase == "completed"

    # Once past TTL, the file expires and is pruned.
    expired = read_hook_sessions(
        state_dir,
        alive_pids=set(),
        now=t_future + timedelta(seconds=HOOK_COMPLETED_TTL_SECONDS + 1),
    )
    assert expired == []
    assert not state_file.exists()


def test_antigravity_hook_subagent_fields_and_cli_propagation(tmp_path, capsys, monkeypatch):
    import token_plan_monitor.agent.hooks as hooks_mod
    from token_plan_monitor.agent.hook_cli import parse_antigravity_hook_event

    monkeypatch.setattr(hooks_mod, "_resolve_ancestor_pid", lambda: None)

    parsed_parent = parse_antigravity_hook_event(
        json.dumps({
            "hookEventName": "PreToolUse",
            "conversationId": "conv-sub-7",
            "parentConversationId": "conv-main-7",
            "subagentType": "Researcher",
            "toolCall": {"name": "read_file"},
        })
    )
    assert parsed_parent.is_subagent is True
    assert parsed_parent.parent_session_id == "conv-main-7"
    assert parsed_parent.subagent_id == "conv-sub-7"
    assert parsed_parent.subagent_type == "Researcher"

    parsed_bool = parse_antigravity_hook_event(
        json.dumps({
            "hookEventName": "PreInvocation",
            "conversationId": "conv-sub-8",
            "isSubagent": True,
            "role": "Browser Operator",
        })
    )
    assert parsed_bool.is_subagent is True
    assert parsed_bool.parent_session_id is None
    assert parsed_bool.subagent_id == "conv-sub-8"
    assert parsed_bool.subagent_type == "Browser Operator"

    rc = handle_hook_cli(
        ["--agent", "antigravity", "--data-dir", str(tmp_path)],
        stdin_text=json.dumps({
            "hookEventName": "PreToolUse",
            "conversationId": "conv-sub-7",
            "parent_session_id": "conv-main-7",
            "role": "Wave 1A",
            "toolCall": {"name": "edit_file"},
        }),
    )
    assert rc == 0
    assert capsys.readouterr().out.strip() == "{}"

    sessions = read_hook_sessions(agent_state_dir(tmp_path), None, datetime.now(UTC))
    assert len(sessions) == 1
    assert sessions[0].is_subagent is True
    assert sessions[0].parent_session_id == "conv-main-7"
    assert sessions[0].subagent_id == "conv-sub-7"
    assert sessions[0].subagent_type == "Wave 1A"
    assert sessions[0].detail == "执行 edit_file"


def test_claude_subagent_hook_synthesizes_fallback_id() -> None:
    from token_plan_monitor.agent.hook_cli import parse_claude_hook_event

    with_tool_use = parse_claude_hook_event(
        json.dumps({
            "session_id": "main-1",
            "hook_event_name": "SubagentStart",
            "tool_use_id": "toolu_01XYZ",
            "agent_type": "Explore",
        })
    )
    assert with_tool_use.is_subagent is True
    assert with_tool_use.subagent_id == "toolu_01XYZ"
    assert with_tool_use.subagent_type == "Explore"

    with_type_only = parse_claude_hook_event(
        json.dumps({
            "session_id": "main-1",
            "hook_event_name": "SubagentStop",
            "agent_type": "Plan",
        })
    )
    assert with_type_only.is_subagent is True
    assert with_type_only.phase == "completed"
    assert with_type_only.subagent_id == "Plan"

    bare = parse_claude_hook_event(
        json.dumps({"session_id": "main-1", "hook_event_name": "SubagentStart"})
    )
    assert bare.subagent_id == "subagent"


def test_hook_parsers_tolerate_non_string_event_fields() -> None:
    from token_plan_monitor.agent.hook_cli import (
        parse_antigravity_hook_event,
        parse_claude_hook_event,
        parse_codex_hook_payload,
    )

    for bad_event in (123, ["Stop"], {"name": "Stop"}, True, None):
        claude = parse_claude_hook_event(
            json.dumps({"session_id": "s1", "hook_event_name": bad_event, "notification_type": bad_event})
        )
        assert claude.phase == "running"
        assert claude.session_id == "s1"

        ag = parse_antigravity_hook_event(
            json.dumps({"conversationId": "c1", "hookEventName": bad_event, "hook_event_name": bad_event})
        )
        assert ag.phase == "running"
        assert ag.session_id == "c1"

        codex_phase, _, codex_sid = parse_codex_hook_payload(
            json.dumps({"thread-id": "t1", "type": bad_event})
        )
        assert codex_phase == "running"
        assert codex_sid == "t1"

    # Non-string primary key falls through to valid string fallback key.
    ag_fallback = parse_antigravity_hook_event(
        json.dumps({"conversationId": "c2", "hookEventName": 123, "hook_event_name": "Stop"})
    )
    assert ag_fallback.phase == "completed"
    assert ag_fallback.session_id == "c2"


def test_read_hook_sessions_respects_alive_pids_sampled_at(tmp_path):
    t_sampled = datetime(2026, 12, 1, 12, 0, 10, tzinfo=UTC)
    t_newer = t_sampled + timedelta(seconds=2)
    t_older = t_sampled - timedelta(seconds=2)

    write_hook_event(
        tmp_path,
        agent_id="claude_code",
        phase="running",
        session_id="newer-sess",
        pid=55551,
        now=t_newer,
    )
    write_hook_event(
        tmp_path,
        agent_id="claude_code",
        phase="running",
        session_id="older-sess",
        pid=55552,
        now=t_older,
    )

    state_dir = agent_state_dir(tmp_path)
    sessions = read_hook_sessions(
        state_dir,
        alive_pids={99999},
        now=t_newer + timedelta(seconds=1),
        alive_pids_sampled_at=t_sampled,
    )
    sids = {s.session_key for s in sessions}
    assert "hook:claude_code:newer-sess" in sids
    assert "hook:claude_code:older-sess" not in sids


def test_partial_json_scanner_skips_nested_inputs_and_reads_tool_call_and_bools():
    from token_plan_monitor.agent.hook_cli import (
        _extract_partial_json_fields,
        parse_antigravity_hook_event,
    )

    raw = (
        '{"hookEventName":"PreToolUse",'
        '"conversationId":"conv-scanner-1",'
        '"tool_input":{"tool_name":"SecretTool","prompt":"do not leak"},'
        '"input":{"content":"hidden"},'
        '"content":"also hidden",'
        '"isSubagent":true,'
        '"toolCall":{"name":"run_command","args":{"cmd":"echo secret'
    )
    extracted = _extract_partial_json_fields(raw)
    assert extracted["hookEventName"] == "PreToolUse"
    assert extracted["conversationId"] == "conv-scanner-1"
    assert extracted["isSubagent"] is True
    assert extracted["toolCall"] == {"name": "run_command"}
    assert "tool_name" not in extracted
    assert "tool_input" not in extracted

    parsed = parse_antigravity_hook_event(raw)
    assert parsed.phase == "running"
    assert parsed.detail == "执行 run_command"
    assert parsed.is_subagent is True


def test_handle_hook_cli_preserves_custom_agent_id_and_antigravity_fail_closed(tmp_path, capsys):
    rc = handle_hook_cli(
        ["--agent", "antigravity", "--pid", "notanint", "--data-dir", str(tmp_path)],
        stdin_text="{invalid",
    )
    assert rc == 0
    assert json.loads(capsys.readouterr().out.strip()) == {}

    rc2 = handle_hook_cli(
        ["--agent", "custom:mybot", "--phase", "running", "--session", "s1", "--pid", "1234", "--data-dir", str(tmp_path)],
        stdin_text="{}",
    )
    assert rc2 == 0
    sessions = read_hook_sessions(agent_state_dir(tmp_path), {1234}, datetime.now(UTC))
    assert len(sessions) == 1
    assert sessions[0].agent_id == "custom:mybot"


def test_hook_install_preserves_colocated_hooks_toctou_comments_symlinks_and_notification(tmp_path):
    import pytest

    from token_plan_monitor.agent.hook_install import (
        CLAUDE_HOOK_EVENTS,
        apply_claude_hook_install,
        plan_claude_hook_install,
        remove_claude_hook_install,
    )
    from token_plan_monitor.core.claude_code import ClaudeConfigError, read_document_version

    assert any(ev == "Notification" for ev, _ in CLAUDE_HOOK_EVENTS)

    settings_path = tmp_path / "settings.json"
    settings_path.write_text(
        '{\n  // user comment\n  "hooks": {\n'
        '    "PreToolUse": [{"matcher": "*", "hooks": [\n'
        '      {"type": "command", "command": "user-lint-hook"},\n'
        '      {"type": "command", "command": "old token-plan-monitor-agent-hook --event PreToolUse"}\n'
        '    ]}]\n'
        '  }\n}\n',
        encoding="utf-8",
    )
    cmd = "tpm agent-hook --marker token-plan-monitor-agent-hook"
    preview = plan_claude_hook_install(settings_path, cmd)
    assert any("注释" in line for line in preview)

    _, _, digest = read_document_version(settings_path)
    with pytest.raises(ClaudeConfigError):
        apply_claude_hook_install(settings_path, cmd, expected_version="stale-digest")

    apply_claude_hook_install(settings_path, cmd, expected_version=digest, clock=lambda: 100.0)
    doc_after_apply = json.loads(settings_path.read_text(encoding="utf-8"))
    pre_commands = [
        e["command"]
        for item in doc_after_apply["hooks"]["PreToolUse"]
        for e in item.get("hooks", [])
    ]
    assert "user-lint-hook" in pre_commands

    remove_claude_hook_install(settings_path, clock=lambda: 200.0)
    doc_after_rm = json.loads(settings_path.read_text(encoding="utf-8"))
    assert doc_after_rm["hooks"]["PreToolUse"] == [
        {"matcher": "*", "hooks": [{"type": "command", "command": "user-lint-hook"}]}
    ]

    if hasattr(os, "symlink"):
        link_path = tmp_path / "link-settings.json"
        try:
            os.symlink(settings_path, link_path)
        except OSError:
            pass
        else:
            with pytest.raises(ClaudeConfigError):
                apply_claude_hook_install(link_path, "tpm agent-hook")


def test_read_hook_sessions_unlinks_stale_corrupt_and_empty_files(tmp_path):
    state_dir = agent_state_dir(tmp_path)
    state_dir.mkdir(parents=True, exist_ok=True)
    empty_file = state_dir / "empty.json"
    corrupt_file = state_dir / "corrupt.json"
    empty_file.write_bytes(b"")
    corrupt_file.write_text("{not json", encoding="utf-8")

    now = datetime(2026, 12, 1, 12, 5, 0, tzinfo=UTC)
    old_ts = (now - timedelta(seconds=120)).timestamp()
    os.utime(empty_file, (old_ts, old_ts))
    os.utime(corrupt_file, (old_ts, old_ts))

    assert read_hook_sessions(state_dir, None, now) == []
    assert not empty_file.exists()
    assert not corrupt_file.exists()


def test_hook_cli_reads_utf8_bytes_from_stdin_buffer_and_matcher_is_empty_string(tmp_path, monkeypatch):
    import io

    from token_plan_monitor.agent.hook_install import apply_claude_hook_install

    # Simulate Windows GBK text wrapper over UTF-8 raw bytes
    payload = '{"hook_event_name":"PreToolUse","tool_name":"测试工具","session_id":"中文会话"}'.encode()
    fake_stdin = io.TextIOWrapper(io.BytesIO(payload), encoding="ascii", errors="strict")
    fake_stdin.isatty = lambda: False  # type: ignore[method-assign]
    monkeypatch.setattr(sys, "stdin", fake_stdin)

    rc = handle_hook_cli(["--agent", "claude_code", "--data-dir", str(tmp_path)])
    assert rc == 0
    files = list(agent_state_dir(tmp_path).glob("claude_code__*.json"))
    assert len(files) == 1
    data = json.loads(files[0].read_text(encoding="utf-8"))
    assert "测试工具" in data["detail"]

    settings_path = tmp_path / "settings.json"
    apply_claude_hook_install(settings_path, "tpm agent-hook", clock=lambda: 100.0)
    saved = json.loads(settings_path.read_text(encoding="utf-8"))
    assert saved["hooks"]["PreToolUse"][-1]["matcher"] == ""


def test_main_module_lazy_imports_and_fatal_log_rotation(tmp_path, monkeypatch):
    import subprocess

    from token_plan_monitor import __main__ as main_mod

    # Importing __main__ must NOT eagerly import core.storage / core.instance / logging.handlers
    code = (
        "import sys; "
        "import token_plan_monitor.__main__; "
        "heavy = [m for m in ('token_plan_monitor.core.storage', 'token_plan_monitor.core.instance', 'logging.handlers') if m in sys.modules]; "
        "assert not heavy, heavy"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=10)
    assert proc.returncode == 0, proc.stderr

    # On Windows, calling configure_logging() twice when fatal.log > 512KB rotates cleanly
    monkeypatch.setattr("token_plan_monitor.core.paths.log_directory", lambda: tmp_path)
    fatal_log = tmp_path / "fatal.log"
    fatal_log.write_bytes(b"x" * 600_000)
    main_mod.configure_logging()
    assert (tmp_path / "fatal.log.1").is_file()
    if main_mod._FATAL_LOG_HANDLE is not None:
        fatal_log.write_bytes(b"y" * 600_000)
        main_mod.configure_logging()
        assert (tmp_path / "fatal.log.1").is_file()
        main_mod._release_previous_fatal_handle(main_mod._FATAL_LOG_HANDLE)
        main_mod._FATAL_LOG_HANDLE = None
