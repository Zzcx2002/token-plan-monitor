from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta

from token_plan_monitor.agent_hooks import (
    CLAUDE_HOOK_MARKER,
    agent_state_dir,
    apply_claude_hook_install,
    codex_hook_snippet,
    default_hook_command,
    handle_hook_cli,
    inspect_claude_hooks,
    parse_claude_hook_payload,
    plan_claude_hook_install,
    read_hook_sessions,
    remove_claude_hook_install,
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
    import token_plan_monitor.agent_hooks as hooks_mod

    macos_dir = tmp_path / "TokenPlanMonitor.app/Contents/MacOS"
    macos_dir.mkdir(parents=True)
    py_bin = macos_dir / "python"
    launcher = macos_dir / "TokenPlanMonitor"
    py_bin.write_text("", encoding="utf-8")
    launcher.write_text("", encoding="utf-8")

    monkeypatch.setattr(hooks_mod, "is_frozen", lambda: True)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "executable", str(py_bin))
    cmd = default_hook_command("claude_code")
    assert str(launcher.resolve()) in cmd
    assert "agent-hook --agent claude_code" in cmd


def test_write_hook_event_omitting_pid_does_not_get_killed_as_dead_subshell(tmp_path, monkeypatch):
    import token_plan_monitor.agent_hooks as hooks_mod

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
    import token_plan_monitor.agent_hooks as hooks_mod

    monkeypatch.setattr(hooks_mod, "is_frozen", lambda: True)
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
    import token_plan_monitor.agent_hooks as hooks_mod
    from token_plan_monitor.agent_hooks import (
        CLAUDE_HOOK_EVENTS,
        default_hook_argv,
        handle_hook_cli,
        parse_claude_hook_payload,
    )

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
        monkeypatch.setattr(hooks_mod, "is_frozen", lambda: False)
        monkeypatch.setattr(sys, "executable", str(venv_py))
        argv = default_hook_argv("claude_code")
        assert argv[0] == os.path.abspath(str(venv_py))
