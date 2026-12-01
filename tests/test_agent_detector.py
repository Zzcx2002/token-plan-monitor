from __future__ import annotations

from datetime import UTC, datetime, timedelta

from token_plan_monitor.agent_activity import AgentPreferences, parse_custom_patterns
from token_plan_monitor.agent_detector import (
    ProcessActivityTracker,
    ProcessSample,
    _WindowsCpuEstimator,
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

    # First sample: high CPU alone does not trigger running immediately (requires 2 samples).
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
    by_id = {s.agent_id: s for s in s1}
    assert set(by_id) == {"claude_code", "codex", "antigravity", "custom:aider"}
    assert all(s.phase == "idle" for s in s1)

    # Second consecutive hot sample promotes claude, antigravity, and custom:aider to running.
    s2, _ = tracker.evaluate(samples_hot, prefs, t0 + timedelta(seconds=2))
    by_id2 = {s.agent_id: s for s in s2}
    assert by_id2["claude_code"].phase == "running"
    assert by_id2["claude_code"].source == "process_active"
    assert by_id2["antigravity"].phase == "running"
    assert by_id2["codex"].phase == "idle"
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
