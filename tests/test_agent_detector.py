from __future__ import annotations

from datetime import UTC, datetime, timedelta

from token_plan_monitor.agent.activity import AGENT_CATALOG, AgentPreferences, parse_custom_patterns
from token_plan_monitor.agent.detector import (
    ProcessActivityTracker,
    ProcessSample,
    _WindowsCpuEstimator,
    match_process,
    parse_ps_output,
)


def test_parse_ps_output_excludes_self_and_handles_commas():
    raw = (
        "  101     1  14,5 /usr/local/bin/claude claude --dangerously-skip-permissions\n"
        "  102     1   0.2 /usr/bin/rg rg claude\n"
        "  999     1   5.0 python3 python3 -m token_plan_monitor\n"
    )
    samples = parse_ps_output(raw, exclude_pid=999)
    assert len(samples) == 2
    assert samples[0].pid == 101
    assert samples[0].cpu_percent == 14.5


def test_tracker_matches_builtin_and_custom_agents_with_ema_smoothing():
    prefs = AgentPreferences(custom_agents=parse_custom_patterns("aider"))
    tracker = ProcessActivityTracker()
    t0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)

    # First sample: high CPU alone does not trigger running immediately (requires 2 samples),
    # and idle resident processes are hidden.
    samples_hot = [
        ProcessSample(10, 1, 12.0, "/usr/local/bin/claude", "claude"),
        ProcessSample(11, 1, 0.3, "/usr/local/bin/codex", "codex"),
        ProcessSample(12, 1, 22.0, "/Applications/Antigravity.app/Contents/MacOS/Antigravity", "Antigravity"),
        ProcessSample(13, 1, 1.0, "/usr/bin/rg", "rg claude codex antigravity"),
        ProcessSample(14, 1, 8.0, "/opt/bin/aider", "aider --model sonnet"),
        ProcessSample(15, 1, 99.0, "python3", "python3 -m token_plan_monitor"),
    ]
    s1, alive = tracker.evaluate(samples_hot, prefs, t0)
    assert alive == {10, 11, 12, 13, 14, 15}
    assert s1 == []

    # Second consecutive hot sample promotes claude, antigravity, and custom:aider to running;
    # idle codex remains hidden.
    s2, _ = tracker.evaluate(samples_hot, prefs, t0 + timedelta(seconds=2))
    by_id2 = {s.agent_id: s for s in s2}
    assert set(by_id2) == {"claude_code", "antigravity", "custom:aider"}
    assert by_id2["claude_code"].phase == "running"
    assert by_id2["claude_code"].source == "process_active"
    assert by_id2["antigravity"].phase == "running"
    assert by_id2["custom:aider"].phase == "running"


def test_tracker_matches_node_wrapped_cli():
    prefs = AgentPreferences()
    tracker = ProcessActivityTracker()
    t0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    samples = [
        ProcessSample(201, 1, 8.0, "/opt/homebrew/bin/node", "node /opt/homebrew/bin/codex"),
    ]
    tracker.evaluate(samples, prefs, t0)
    sessions, _ = tracker.evaluate(samples, prefs, t0 + timedelta(seconds=2))
    assert len(sessions) == 1
    assert sessions[0].agent_id == "codex"
    assert sessions[0].phase == "running"


def test_parse_ps_output_handles_app_paths_with_spaces():
    raw = (
        "  301     1  18.2 /Applications/Antigravity.app/Contents/MacOS/Antigravity --no-sandbox\n"
        "  302     1   2.0 /Applications/Visual Studio Code.app/Contents/MacOS/Electron --type=renderer\n"
    )
    samples = parse_ps_output(raw)
    assert len(samples) == 2
    assert samples[0].comm == "Antigravity"
    assert samples[1].comm == "Electron"


def test_windows_cpu_estimator_computes_percentage_and_prunes():
    est = _WindowsCpuEstimator()
    # First snapshot seeds baseline at 0.0%
    assert est.update(100, 5_000_000, 10.0) == 0.0
    # 2 seconds later, 0.5 seconds (5_000_000 * 100ns) of CPU time -> 25.0%
    pct = est.update(100, 10_000_000, 12.0)
    assert abs(pct - 25.0) < 0.01
    est.prune({200})
    # After pruning pid 100, next reading seeds baseline again
    assert est.update(100, 15_000_000, 14.0) == 0.0


def test_parse_ps_output_and_match_ignore_macos_space_helpers_and_daemons():
    raw = (
        "  285 99795  0.5 /Applications/ChatGPT.app/Contents/Frameworks/Codex Framework.framework/Versions/158.0/Helpers/Codex (Aperitif).app/Contents/MacOS/Codex (Aperitif) --type=utility\n"
        "  286 99795  2.0 /Applications/ChatGPT.app/Contents/Frameworks/Codex Framework.framework/Versions/158.0/Helpers/Codex (Aperitif Renderer).app/Contents/MacOS/Codex (Aperitif Renderer) --type=renderer\n"
        "  295   285  0.1 /Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex -c features.code_mode_host=true app-server\n"
        "  513 99795  0.1 /Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex -c forced_login_method=chatgpt exec-server\n"
        "  514     1  0.1 /usr/local/bin/codex mcp-server\n"
        "  334 99795  0.0 /Users/a12250/.codex/computer-use/Codex Computer Use.app/Contents/MacOS/SkyComputerUseService\n"
        "99822     1  0.0 /Applications/ChatGPT.app/Contents/Frameworks/Codex Framework.framework/Versions/158.0/Helpers/browser_crashpad_handler --monitor-self\n"
        "84863     1  0.0 /Applications/Antigravity.app/Contents/Frameworks/Squirrel.framework/Resources/ShipIt com.google.antigravity.ShipIt /Users/a12250/Library/Caches/com.google.antigravity.ShipIt\n"
        " 2665  2652 25.0 /Applications/Antigravity.app/Contents/Frameworks/Antigravity Helper.app/Contents/MacOS/Antigravity Helper --type=gpu-process\n"
        "22204 22179  1.0 node /Users/a12250/Documents/claude_projects/public/scientific-illustrator/scripts/live-server.mjs\n"
    )
    samples = parse_ps_output(raw)
    assert len(samples) == 10
    for sample in samples:
        assert match_process(sample, AGENT_CATALOG, ()) is None, f"Unexpected match: {sample}"

    # Interactive codex prompts mentioning 'mcp' must still match codex.
    for prompt_sample in (
        ProcessSample(701, 1, 5.0, "codex", 'codex "fix mcp bug"'),
        ProcessSample(702, 1, 5.0, "codex", 'codex exec "check mcp"'),
    ):
        matched = match_process(prompt_sample, AGENT_CATALOG, ())
        assert matched is not None and matched[0] == "codex"


def test_antigravity_language_server_and_descendant_cpu_aggregation():
    prefs = AgentPreferences()
    tracker = ProcessActivityTracker()
    t0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    samples = [
        # Antigravity 2.0 language_server at 6.0% CPU (threshold 4.0)
        ProcessSample(
            2880, 2652, 6.0,
            "language_server",
            "/Applications/Antigravity.app/Contents/Resources/bin/language_server --standalone --override_ide_name antigravity",
        ),
        # Claude CLI parent at 0.0% CPU with wrapper + busy pytest descendant at 15.0% CPU
        ProcessSample(500, 1, 0.0, "npx", "npx @anthropic-ai/claude-code"),
        ProcessSample(501, 500, 0.0, "claude", "claude"),
        ProcessSample(502, 501, 15.0, "pytest", "pytest -q"),
    ]
    assert tracker.evaluate(samples, prefs, t0)[0] == []
    sessions, _ = tracker.evaluate(samples, prefs, t0 + timedelta(seconds=2))
    by_id = {s.agent_id: s for s in sessions}
    assert set(by_id) == {"antigravity", "claude_code"}
    assert by_id["antigravity"].phase == "running"
    assert by_id["claude_code"].phase == "running"
    # npx -> claude wrapper chain produces a single session (pid 500 root)
    assert [s.agent_id for s in sessions].count("claude_code") == 1
    assert by_id["claude_code"].pid == 500


def test_extract_comm_ignores_app_paths_in_arguments():
    raw = (
        "  401     1   1.0 /usr/bin/rg rg /Applications/Cursor.app/Contents/MacOS/Cursor\n"
        "  402     1   8.0 /opt/homebrew/bin/claude claude --editor /Applications/Cursor.app/Contents/MacOS/Cursor\n"
    )
    samples = parse_ps_output(raw)
    assert samples[0].comm == "/usr/bin/rg"
    assert samples[1].comm == "/opt/homebrew/bin/claude"
    assert match_process(samples[0], AGENT_CATALOG, ()) is None
    matched = match_process(samples[1], AGENT_CATALOG, ())
    assert matched is not None and matched[0] == "claude_code"


def test_agent_monitor_sampler_none_preserves_hooks_and_suppresses_startup_notify(tmp_path, monkeypatch):
    import token_plan_monitor.agent.hooks as hooks_mod
    from token_plan_monitor.agent.hooks import write_hook_event
    from token_plan_monitor.agent.monitor import AgentActivityMonitor
    from token_plan_monitor.core.storage import Storage

    monkeypatch.setattr(hooks_mod, "_resolve_ancestor_pid", lambda: None)
    t0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    now = t0
    storage = Storage(tmp_path)
    write_hook_event(
        tmp_path,
        agent_id="claude_code",
        phase="completed",
        session_id="preexisting",
        detail="任务已完成",
        pid=4242,
        now=t0,
    )
    notified = []
    mon = AgentActivityMonitor(
        storage,
        clock=lambda: now,
        process_sampler=lambda: None,
        state_dir=tmp_path / "agent-state",
        on_notify=notified.append,
    )
    snap = mon.poll_once()
    # Transient sampler failure (None) must NOT wipe the live hook file, and initial poll suppresses notify
    assert len(snap.sessions) == 1
    assert snap.sessions[0].pid == 4242
    assert notified == []

    # Disabling preferences mid-flight prevents stale polls from publishing
    mon.update_preferences(AgentPreferences(enabled=False))
    snap_disabled = mon.poll_once()
    assert snap_disabled.sessions == ()


def test_tracker_promotes_explicit_headless_child_cli_as_subagent():
    prefs = AgentPreferences()
    tracker = ProcessActivityTracker()
    t0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    samples = [
        ProcessSample(600, 1, 10.0, "claude", "claude"),
        ProcessSample(601, 600, 12.0, "claude", "claude -p summarize"),
        ProcessSample(700, 1, 9.0, "codex", "codex"),
        ProcessSample(701, 700, 11.0, "codex", "codex exec check"),
    ]
    tracker.evaluate(samples, prefs, t0)
    sessions, _ = tracker.evaluate(samples, prefs, t0 + timedelta(seconds=2))
    mains = [s for s in sessions if not s.is_subagent]
    subs = [s for s in sessions if s.is_subagent]
    assert {s.agent_id for s in mains} == {"claude_code", "codex"}
    assert {s.agent_id for s in subs} == {"claude_code", "codex"}
    by_sub_agent = {s.agent_id: s for s in subs}
    assert by_sub_agent["claude_code"].parent_session_id == "pid:600"
    assert by_sub_agent["claude_code"].subagent_type == "CLI"
    assert by_sub_agent["codex"].parent_session_id == "pid:700"


def test_antigravity_windows_language_server_match_and_renderer_exclusion():
    ls_sample = ProcessSample(
        109232,
        109776,
        6.0,
        "language_server.exe",
        r"C:\Users\demo\AppData\Local\Programs\antigravity\resources\bin\language_server.exe --standalone --override_ide_name antigravity",
    )
    renderer_sample = ProcessSample(
        102296,
        109776,
        25.0,
        "Antigravity.exe",
        r"C:\Users\demo\AppData\Local\Programs\antigravity\Antigravity.exe --type=renderer",
    )
    matched_ls = match_process(ls_sample, AGENT_CATALOG, ())
    assert matched_ls is not None
    assert matched_ls[0] == "antigravity"
    assert matched_ls[2] == 4.0
    assert match_process(renderer_sample, AGENT_CATALOG, ()) is None


def test_read_windows_process_command_lines_does_not_mutate_cpu_estimator():
    import sys

    from token_plan_monitor.agent.detector import (
        _WINDOWS_CPU_ESTIMATOR,
        read_windows_process_command_lines,
    )

    if sys.platform != "win32":
        return
    import os
    before = dict(_WINDOWS_CPU_ESTIMATOR._prev)
    res = read_windows_process_command_lines([os.getpid()])
    assert os.getpid() in res
    assert dict(_WINDOWS_CPU_ESTIMATOR._prev) == before


def test_decode_unicode_string_buffer_bounds_and_embedded_nul():
    import ctypes

    from token_plan_monitor.core.process_utils import (
        _UNICODE_STRING,
        _decode_unicode_string_buffer,
    )

    header_size = ctypes.sizeof(_UNICODE_STRING)
    text = "app.exe\x00--flag"
    encoded = text.encode("utf-16-le")
    buf_len = header_size + len(encoded)
    buf = ctypes.create_string_buffer(buf_len)
    buf_addr = ctypes.addressof(buf)

    # Valid UTF-16LE with embedded NUL
    ctypes.memmove(buf_addr + header_size, encoded, len(encoded))
    ustr = _UNICODE_STRING.from_buffer(buf)
    ustr.Length = len(encoded)
    ustr.MaximumLength = len(encoded)
    ustr.Buffer = buf_addr + header_size
    assert _decode_unicode_string_buffer(buf, buf_len) == text

    # Out-of-bounds Buffer pointer (past end of buffer)
    ustr.Buffer = buf_addr + buf_len - len(encoded) + 2
    assert _decode_unicode_string_buffer(buf, buf_len) is None

    # Out-of-bounds Buffer pointer (before start of buffer)
    ustr.Buffer = buf_addr - 2
    assert _decode_unicode_string_buffer(buf, buf_len) is None

    # Header-overlapping Buffer pointer rejected
    ustr.Buffer = buf_addr + max(0, header_size - 2)
    assert _decode_unicode_string_buffer(buf, buf_len) is None

    # Length > MaximumLength rejected
    ustr.Buffer = buf_addr + header_size
    ustr.Length = len(encoded)
    ustr.MaximumLength = len(encoded) - 2
    assert _decode_unicode_string_buffer(buf, buf_len) is None

    # Odd byte length rejected
    ustr.Buffer = buf_addr + header_size
    ustr.MaximumLength = len(encoded)
    ustr.Length = len(encoded) - 1
    assert _decode_unicode_string_buffer(buf, buf_len) is None

    # Buffer smaller than _UNICODE_STRING rejected
    small = ctypes.create_string_buffer(max(1, header_size - 1))
    assert _decode_unicode_string_buffer(small, len(small)) is None


def test_node_parent_cli_does_not_suppress_explicit_subagent_and_deep_chain():
    tracker = ProcessActivityTracker()
    prefs = AgentPreferences()
    t0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    t1 = t0 + timedelta(seconds=2)

    samples = [
        ProcessSample(100, 1, 10.0, "node", "node /usr/local/bin/claude"),
        ProcessSample(101, 100, 0.2, "bash", "bash -c env"),
        ProcessSample(102, 101, 0.2, "env", "env FOO=1"),
        ProcessSample(103, 102, 0.2, "sh", "sh -c claude"),
        ProcessSample(104, 103, 0.2, "env", "env BAR=1"),
        ProcessSample(105, 104, 12.0, "claude", "claude -p summarize"),
    ]
    tracker.evaluate(samples, prefs, t0)
    sessions, _ = tracker.evaluate(samples, prefs, t1)
    by_pid = {s.pid: s for s in sessions}
    assert 100 in by_pid and by_pid[100].is_subagent is False
    assert 105 in by_pid and by_pid[105].is_subagent is True
    assert by_pid[105].parent_session_id == "pid:100"


def test_custom_interpreter_pattern_uses_tokenized_basename_and_candidate_exes():
    from token_plan_monitor.agent.detector import candidate_exes_for

    specs = parse_custom_patterns("ai, my_bot")
    prefs = AgentPreferences(custom_agents=specs)
    candidates = candidate_exes_for(prefs)
    assert "ai" in candidates and "my_bot" in candidates

    false_pos = ProcessSample(10, 1, 15.0, "python", "python train_daily.py")
    assert match_process(false_pos, (), specs) is None

    true_pos = ProcessSample(11, 1, 15.0, "python", "python /opt/scripts/my_bot.py --run")
    matched = match_process(true_pos, (), specs)
    assert matched is not None and matched[0] == "custom:my_bot"


def test_antigravity_matches_any_language_server_suffix():
    sample = ProcessSample(
        200,
        1,
        8.0,
        "language_server_windows_arm64.exe",
        r"C:\Antigravity\language_server_windows_arm64.exe --standalone --override_ide_name antigravity",
    )
    matched = match_process(sample, AGENT_CATALOG, ())
    assert matched is not None and matched[0] == "antigravity"


def test_windows_cpu_estimator_resets_on_pid_reuse():
    from token_plan_monitor.core.process_utils import WindowsCpuEstimator

    est = WindowsCpuEstimator()
    assert est.update(42, 1_000_000, 10.0, creation_time_100ns=100) == 0.0
    assert est.update(42, 6_000_000, 11.0, creation_time_100ns=100) > 0.0
    # Same PID but different creation_time_100ns -> PID reused, must reset baseline to 0.0
    assert est.update(42, 12_000_000, 12.0, creation_time_100ns=200) == 0.0


def test_new_agent_catalog_defaults_and_cli_vs_ide_matching():
    from token_plan_monitor.agent.models import DEFAULT_ENABLED_AGENTS

    assert len(AGENT_CATALOG) == 14
    for aid in ("hermes", "trae", "qoder", "openclaw"):
        assert aid in DEFAULT_ENABLED_AGENTS
    for aid in ("windsurf", "kiro", "qwen_code"):
        assert aid not in DEFAULT_ENABLED_AGENTS

    # Hermes direct & python -m hermes_cli
    for sample in (
        ProcessSample(1001, 1, 6.0, "hermes.exe", r"C:\Users\demo\.local\bin\hermes.exe"),
        ProcessSample(1002, 1, 6.0, "hermes-acp", "hermes-acp --stdio"),
        ProcessSample(1003, 1, 6.0, "python3", "python3 -m hermes_cli"),
    ):
        m = match_process(sample, AGENT_CATALOG, ())
        assert m == ("hermes", "Hermes", 3.5, False), f"Failed for {sample}: {m}"

    # Trae CLI vs IDE host vs extension-host worker vs GPU/renderer exclusion
    for sample in (
        ProcessSample(1010, 1, 5.0, "traex.exe", r"C:\Users\demo\traex.exe"),
        ProcessSample(1011, 1, 5.0, "trae-cli", "trae-cli run"),
        ProcessSample(1012, 1, 5.0, "traex-code-mode-host", "traex-code-mode-host --type=worker"),
    ):
        m = match_process(sample, AGENT_CATALOG, ())
        assert m == ("trae", "Trae", 3.5, False), f"Failed for {sample}: {m}"

    assert match_process(
        ProcessSample(1013, 1, 15.0, "Trae CN.exe", r"C:\Program Files\Trae CN\Trae CN.exe"),
        AGENT_CATALOG,
        (),
    ) == ("trae", "Trae", 12.0, True)
    assert match_process(
        ProcessSample(1014, 1013, 6.0, "Trae.exe", r"C:\Program Files\Trae\Trae.exe --type=extensionHost"),
        AGENT_CATALOG,
        (),
    ) == ("trae", "Trae", 4.0, True)
    for bad in (
        ProcessSample(1015, 1013, 30.0, "Trae.exe", r"C:\Program Files\Trae\Trae.exe --type=renderer"),
        ProcessSample(1016, 1013, 30.0, "Trae.exe", r"C:\Program Files\Trae\Trae.exe --type=gpu-process"),
        ProcessSample(1017, 1013, 30.0, "Trae.exe", r"C:\Program Files\Trae\Trae.exe --type=crashpad-handler"),
    ):
        assert match_process(bad, AGENT_CATALOG, ()) is None

    # Qoder CLI including versioned binary qoderclicn-1.2.0.exe vs IDE host & renderer exclusion
    for sample in (
        ProcessSample(1020, 1, 5.0, "qodercli.exe", "qodercli.exe"),
        ProcessSample(1021, 1, 5.0, "qoderclicn-1.2.0.exe", r"C:\Users\demo\.qoder\bin\qoderclicn-1.2.0.exe"),
        ProcessSample(1022, 1, 5.0, "qodercli-2.1.0", "/usr/local/bin/qodercli-2.1.0 --chat"),
    ):
        m = match_process(sample, AGENT_CATALOG, ())
        assert m == ("qoder", "Qoder", 3.5, False), f"Failed for {sample}: {m}"

    assert match_process(
        ProcessSample(1023, 1, 14.0, "Qoder CN.exe", r"C:\Program Files\Qoder CN\Qoder CN.exe"),
        AGENT_CATALOG,
        (),
    ) == ("qoder", "Qoder", 12.0, True)
    assert match_process(
        ProcessSample(1024, 1023, 6.0, "Qoder.exe", r"C:\Program Files\Qoder\Qoder.exe --type=extensionHost"),
        AGENT_CATALOG,
        (),
    ) == ("qoder", "Qoder", 4.0, True)
    assert match_process(
        ProcessSample(1025, 1023, 25.0, "Qoder.exe", r"C:\Program Files\Qoder\Qoder.exe --type=renderer"),
        AGENT_CATALOG,
        (),
    ) is None

    # OpenClaw
    for sample in (
        ProcessSample(1030, 1, 5.0, "openclaw", "openclaw agent"),
        ProcessSample(1031, 1, 5.0, "openclaw-gateway.exe", "openclaw-gateway.exe"),
        ProcessSample(1032, 1, 5.0, "node", "node /usr/lib/node_modules/@openclaw/cli/index.js"),
    ):
        m = match_process(sample, AGENT_CATALOG, ())
        assert m == ("openclaw", "OpenClaw", 3.5, False), f"Failed for {sample}: {m}"

    # Windsurf language_server* & IDE worker vs GPU/renderer exclusion
    assert match_process(
        ProcessSample(
            1040, 1, 6.0, "language_server_windows_x64.exe",
            r"C:\Users\demo\AppData\Local\Programs\Windsurf\resources\app\extensions\windsurf\bin\language_server_windows_x64.exe --ide_name windsurf",
        ),
        AGENT_CATALOG,
        (),
    ) == ("windsurf", "Windsurf", 4.0, True)
    assert match_process(
        ProcessSample(1041, 1, 6.0, "Windsurf.exe", r"C:\Windsurf\Windsurf.exe --type=extensionHost"),
        AGENT_CATALOG,
        (),
    ) == ("windsurf", "Windsurf", 4.0, True)
    assert match_process(
        ProcessSample(1042, 1, 20.0, "Windsurf.exe", r"C:\Windsurf\Windsurf.exe --type=gpu-process"),
        AGENT_CATALOG,
        (),
    ) is None

    # Kiro CLI vs IDE host & worker vs renderer exclusion
    assert match_process(
        ProcessSample(1050, 1, 5.0, "kiro-cli", "kiro-cli chat"),
        AGENT_CATALOG,
        (),
    ) == ("kiro", "Kiro", 3.5, False)
    assert match_process(
        ProcessSample(1051, 1, 15.0, "Kiro.exe", r"C:\Program Files\Kiro\Kiro.exe"),
        AGENT_CATALOG,
        (),
    ) == ("kiro", "Kiro", 12.0, True)
    assert match_process(
        ProcessSample(1052, 1051, 6.0, "Kiro.exe", r"C:\Program Files\Kiro\Kiro.exe --type=extensionHost"),
        AGENT_CATALOG,
        (),
    ) == ("kiro", "Kiro", 4.0, True)
    assert match_process(
        ProcessSample(1053, 1051, 20.0, "Kiro.exe", r"C:\Program Files\Kiro\Kiro.exe --type=renderer"),
        AGENT_CATALOG,
        (),
    ) is None

    # Qwen Code
    for sample in (
        ProcessSample(1060, 1, 5.0, "qwen.exe", r"C:\Users\demo\bin\qwen.exe"),
        ProcessSample(1061, 1, 5.0, "node", "node /usr/local/lib/node_modules/@qwen-code/qwen-code/dist/cli.js"),
    ):
        m = match_process(sample, AGENT_CATALOG, ())
        assert m == ("qwen_code", "Qwen Code", 3.5, False), f"Failed for {sample}: {m}"


def test_win_ide_host_exes_and_normalized_cmdline_markers():
    from token_plan_monitor.agent.detector import _CANDIDATE_CMDLINE_MARKERS
    from token_plan_monitor.core.process_utils import _WIN_IDE_HOST_EXES

    expected_hosts = {"trae", "trae cn", "qoder", "qoder cn", "windsurf", "kiro"}
    assert expected_hosts.issubset(_WIN_IDE_HOST_EXES)

    assert {"/hermes.exe", "/openclaw.ps1", "/qwen.exe"}.issubset(_CANDIDATE_CMDLINE_MARKERS)
    assert all("\\" not in marker for marker in _CANDIDATE_CMDLINE_MARKERS)
