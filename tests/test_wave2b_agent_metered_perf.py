from __future__ import annotations

import json
import os
import sys
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from token_plan_monitor.agent import hooks, log_scanner
from token_plan_monitor.agent.log_watcher import AgentLogWatcher
from token_plan_monitor.agent.models import AgentPreferences
from token_plan_monitor.agent.monitor import AgentActivityMonitor
from token_plan_monitor.core.models import Credentials
from token_plan_monitor.core.process_utils import (
    _WIN_CMDLINE_LOCK,
    _WIN_NON_AGENT_CACHE,
    _is_electron_helper_cmdline,
    _prune_windows_cmdline_cache,
    extract_comm_from_args,
)
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.metered.clients import create_metered_client
from token_plan_monitor.metered.log_reader import (
    MAX_PERSISTED_CURSORS,
    MeteredLogReader,
    _FileCursor,
)
from token_plan_monitor.metered.models import (
    MeteredAccountConfig,
    MeteredLedgerEvent,
    MeteredLogReaderConfig,
    MeteredPreferences,
    OfficialDailyBill,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.monitor import MeteredMonitor
from token_plan_monitor.metered.proxy_parser import _maybe_inject_stream_usage
from token_plan_monitor.metered.state_builder import compute_rebuilt_state


def test_agent_monitor_skips_merge_when_idle_and_unchanged(tmp_path, monkeypatch):
    import token_plan_monitor.agent.monitor as mon_mod

    now = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    storage = Storage(tmp_path)
    monitor = AgentActivityMonitor(
        storage,
        clock=lambda: now,
        process_sampler=lambda: [],
        state_dir=tmp_path / "agent-state",
    )
    assert not hasattr(monitor, "_last_process_samples")
    assert monitor.HOOK_IDLE_TICK_SECONDS > monitor.HOOK_TICK_SECONDS
    assert monitor.PROCESS_MACOS_IDLE_SECONDS >= 4.0

    merge_calls = 0
    orig_merge = mon_mod.merge_agent_signals

    def spy_merge(*args, **kwargs):
        nonlocal merge_calls
        merge_calls += 1
        return orig_merge(*args, **kwargs)

    monkeypatch.setattr(mon_mod, "merge_agent_signals", spy_merge)
    monitor.poll_once()
    assert merge_calls == 1
    now = now + timedelta(seconds=0.3)
    monitor.poll_once()
    assert merge_calls == 1


def test_agent_monitor_stop_preserves_state_when_thread_alive(tmp_path):
    storage = Storage(tmp_path)
    monitor = AgentActivityMonitor(
        storage,
        process_sampler=lambda: [],
        state_dir=tmp_path / "agent-state",
    )
    sentinel_tracker = monitor._tracker
    monitor._cooldowns[("claude_code", "k")] = datetime.now(UTC)

    class _AliveThread:
        def join(self, timeout=None):
            return None

        def is_alive(self):
            return True

    monitor._thread = _AliveThread()  # type: ignore[assignment]
    monitor.stop(timeout=0.01)
    assert monitor._tracker is sentinel_tracker
    assert ("claude_code", "k") in monitor._cooldowns


def test_hooks_resolve_ancestor_pid_single_ps_snapshot(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(hooks.os, "getppid", lambda: 200)
    ps_calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        ps_calls.append(cmd)
        return SimpleNamespace(
            returncode=0,
            stdout="100 1 claude\n200 100 zsh\n300 200 python\n",
        )

    monkeypatch.setattr(hooks.subprocess, "run", fake_run)
    assert hooks._resolve_ancestor_pid() == 100
    assert len(ps_calls) == 1
    assert ps_calls[0] == ["ps", "-eo", "pid=,ppid=,comm="]


def test_process_utils_space_in_path_and_electron_helper():
    comm = extract_comm_from_args(
        "/Applications/My App.app/Contents/Resources/Some Helper --type=renderer"
    )
    assert comm == "Some Helper"
    assert _is_electron_helper_cmdline("C:\\App\\Code.exe --type=gpu-process --no-sandbox")
    assert not _is_electron_helper_cmdline("C:\\App\\node.exe server.js")

    with _WIN_CMDLINE_LOCK:
        _WIN_NON_AGENT_CACHE[(999999, 12345)] = None
    _prune_windows_cmdline_cache(set())
    with _WIN_CMDLINE_LOCK:
        assert (999999, 12345) not in _WIN_NON_AGENT_CACHE


def test_log_watcher_incremental_tail_and_clear_on_disable(tmp_path, monkeypatch):
    now = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    claude_dir = tmp_path / "claude" / "proj-a"
    claude_dir.mkdir(parents=True)
    jsonl = claude_dir / "sess1.jsonl"
    jsonl.write_text(
        json.dumps({"type": "user", "message": {"role": "user", "content": "hi"}}) + "\n",
        encoding="utf-8",
    )
    os.utime(jsonl, (now.timestamp(), now.timestamp()))

    scanner_state = log_scanner.LogScannerState()
    watcher = AgentLogWatcher(
        claude_root=tmp_path / "claude",
        codex_root=tmp_path / "codex",
        antigravity_root=tmp_path / "agy",
        scanner_state=scanner_state,
    )
    s1 = watcher.poll(AgentPreferences(), now)
    assert len(s1) == 1

    import token_plan_monitor.agent.log_watcher as lw_mod

    full_tail_calls = 0
    orig_tail = lw_mod._read_tail_dicts

    def spy_tail(path, max_bytes):
        nonlocal full_tail_calls
        full_tail_calls += 1
        return orig_tail(path, max_bytes)

    monkeypatch.setattr(lw_mod, "_read_tail_dicts", spy_tail)
    with jsonl.open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {
                    "type": "assistant",
                    "message": {
                        "role": "assistant",
                        "content": [{"type": "tool_use", "name": "Read"}],
                    },
                }
            )
            + "\n"
        )
    t1 = now + timedelta(seconds=1)
    os.utime(jsonl, (t1.timestamp(), t1.timestamp()))
    s2 = watcher.poll(AgentPreferences(), t1)
    assert len(s2) == 1
    assert full_tail_calls == 0

    watcher.poll(AgentPreferences(enabled=False), now + timedelta(seconds=2))
    assert len(scanner_state.claude_proj_dir_cache) == 0
    assert len(scanner_state.known_recent_paths) == 0


def test_metered_log_reader_lru_cursors_and_unsafe_agy_skip(tmp_path, monkeypatch):
    reader = MeteredLogReader(
        claude_root=tmp_path / "claude",
        codex_root=tmp_path / "codex",
        antigravity_root=tmp_path / "agy",
    )
    for idx in range(MAX_PERSISTED_CURSORS + 50):
        reader._set_cursor(Path(f"/tmp/file_{idx}.jsonl"), _FileCursor(idx, idx))
    assert len(reader._cursors) == MAX_PERSISTED_CURSORS
    assert Path("/tmp/file_0.jsonl") not in reader._cursors

    agy_conv = tmp_path / "agy" / "conv-bad"
    (agy_conv / ".system_generated" / "logs").mkdir(parents=True)
    transcript = agy_conv / ".system_generated" / "logs" / "transcript.jsonl"
    transcript.write_text("{}\n", encoding="utf-8")

    import token_plan_monitor.metered.log_reader as lr_mod

    monkeypatch.setattr(lr_mod, "is_unsafe_path", lambda p: p == transcript)
    evs, _dirty = reader._scan_antigravity_root(tmp_path / "agy", overrides=())
    assert evs == []


def test_metered_rebuild_never_holds_lock_and_batch_dedup(tmp_path, monkeypatch):
    storage = Storage(tmp_path)
    now = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    prefs = MeteredPreferences(
        accounts=(
            MeteredAccountConfig(
                account_id="ds",
                provider="deepseek",
                label="DeepSeek",
                currency="CNY",
            ),
        )
    )
    ev = MeteredLedgerEvent(
        event_id="e1",
        timestamp=now,
        account_id="ds",
        provider="deepseek",
        model="deepseek-chat",
        usage=TokenUsageBreakdown(10, 5, 0, 0, 0, 1),
        estimated_cost=Decimal("0.01"),
        cache_saved_cost=None,
        currency="CNY",
    )
    _, view, _, _, _ = compute_rebuilt_state(
        now_dt=now,
        prefs=prefs,
        events=[ev],
        bills_by_id={},
        balances_by_id={},
        errors_by_id={},
        last_sync_by_id={},
        truncated_by_id={},
        armed_alerts={},
        spike_cooldowns={},
        proxy_running=False,
        proxy_port=0,
        proxy_error=None,
        revision=1,
        evaluate_alerts=False,
    )
    assert len(view.accounts) == 1

    monitor = MeteredMonitor(storage, clock=lambda: now)
    lock_held_during_rebuild = False

    def spy_run_rebuild(snap, *, evaluate_alerts):
        nonlocal lock_held_during_rebuild
        acquired = monitor._lock.acquire(blocking=False)
        if acquired:
            monitor._lock.release()
        else:
            lock_held_during_rebuild = True
        monitor._mutation_gen += 1
        return (), view, [], {}, {}

    monkeypatch.setattr(monitor, "_run_rebuild", spy_run_rebuild)
    monitor._rebuild_state(evaluate_alerts=False)
    assert not lock_held_during_rebuild
    assert monitor._dirty_reconcile is True

    # Batch dedup in _poll_local_logs
    ev_low = MeteredLedgerEvent(
        event_id="dup-1",
        timestamp=now,
        account_id="local_claude_log",
        provider="openai_compat",
        model="claude",
        usage=TokenUsageBreakdown(10, 5, 0, 0, 0, 1),
        estimated_cost=Decimal("0.01"),
        cache_saved_cost=None,
        currency="USD",
    )
    ev_high = MeteredLedgerEvent(
        event_id="dup-1",
        timestamp=now,
        account_id="local_claude_log",
        provider="openai_compat",
        model="claude",
        usage=TokenUsageBreakdown(10, 20, 0, 0, 0, 1),
        estimated_cost=Decimal("0.02"),
        cache_saved_cost=None,
        currency="USD",
    )
    batch_sizes: list[int] = []
    orig_batch = storage.append_metered_events_batch

    def spy_batch(evs):
        evs_list = list(evs)
        batch_sizes.append(len(evs_list))
        return orig_batch(evs_list)

    monkeypatch.setattr(storage, "append_metered_events_batch", spy_batch)
    monkeypatch.setattr(monitor._log_reader, "poll", lambda cfg: [ev_low, ev_high])
    monitor._prefs = MeteredPreferences(log_reader=MeteredLogReaderConfig(enabled=True))
    monitor._poll_local_logs()
    assert batch_sizes == [1]


def test_proxy_parser_no_reserialize_and_bill_window_and_filters(tmp_path):
    raw_body = json.dumps({"model": "gpt-4o", "stream": False, "messages": [{"role": "user", "content": "hi"}]}).encode("utf-8")
    out_body, model, is_stream = _maybe_inject_stream_usage(raw_body, "/v1/chat/completions")
    assert out_body is raw_body
    assert model == "gpt-4o"
    assert is_stream is False

    # Volcengine & Bailian single-day server-side date filter
    seen_volc: list[dict] = []
    seen_bailian: list[dict] = []
    creds = Credentials("AK", "SK")

    class _FakeResp:
        def __init__(self, payload):
            self.status_code = 200
            self._payload = payload

        def json(self):
            return self._payload

    class _FakeSess:
        def __init__(self, sink, payload):
            self.sink = sink
            self.payload = payload

        def request(self, **kwargs):
            self.sink.append(kwargs)
            return _FakeResp(self.payload)

        def close(self):
            pass

    v_cfg = MeteredAccountConfig(account_id="vc", provider="volcengine_metered", label="V", currency="CNY")
    v_cli = create_metered_client(v_cfg, credentials=creds, session=_FakeSess(seen_volc, {"Result": {"List": []}}))
    v_cli.fetch_daily_bills(date(2026, 12, 10), date(2026, 12, 10))
    assert json.loads(seen_volc[0]["data"]).get("ExpenseDate") == "2026-12-10"

    b_cfg = MeteredAccountConfig(account_id="bl", provider="bailian_metered", label="B", currency="CNY")
    b_cli = create_metered_client(b_cfg, credentials=creds, session=_FakeSess(seen_bailian, {"Success": True, "Data": {"Items": []}}))
    b_cli.fetch_daily_bills(date(2026, 12, 10), date(2026, 12, 10))
    assert "BillingDate=2026-12-10" in seen_bailian[0]["url"]

    # Routine poll vs manual refresh bill window
    storage = Storage(tmp_path)
    now = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    seen_ranges: list[tuple[date, date]] = []

    class _FakeClient:
        last_bills_truncated = False

        def fetch_balance(self):
            return None

        def fetch_daily_bills(self, start_d, end_d):
            seen_ranges.append((start_d, end_d))
            return (
                OfficialDailyBill(
                    date=start_d.isoformat(),
                    account_id="vc",
                    model="doubao",
                    usage=TokenUsageBreakdown(),
                    actual_cost=Decimal("1.00"),
                    currency="CNY",
                ),
            )

    storage.save_metered_secret("vc", "access_key_id", "AK")
    storage.save_metered_secret("vc", "secret_access_key", "SK")
    mon = MeteredMonitor(
        storage,
        client_factory=lambda *a, **kw: _FakeClient(),
        clock=lambda: now,
    )
    mon._poll_one_account(v_cfg)
    assert seen_ranges[-1] == (date(2026, 12, 1), date(2026, 12, 10))
    mon._poll_one_account(v_cfg)
    assert seen_ranges[-1] == (date(2026, 12, 8), date(2026, 12, 10))
    mon.request_refresh("vc")
    mon._poll_one_account(v_cfg)
    assert seen_ranges[-1] == (date(2026, 12, 1), date(2026, 12, 10))
