"""Tests for AppRuntime lifecycle, view-mode routing, and refresh coordination."""
from __future__ import annotations

from types import SimpleNamespace

from token_plan_monitor.core.storage import Storage
from token_plan_monitor.runtime import AppRuntime


class _MemoryKeyring:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, value: str) -> None:
        self.values[(service, username)] = value

    def delete_password(self, service: str, username: str) -> None:
        self.values.pop((service, username), None)


class _FakeUsageMonitor:
    def __init__(self, *, multi_items: list[SimpleNamespace] | None = None, multi_refreshing: bool = False) -> None:
        self.on_state = None
        self.on_multi_state = None
        self.notifier = None
        self.started = False
        self.stop_calls: list[float | None] = []
        self.refresh_calls: list[str | None] = []
        self._single_state = SimpleNamespace(status="ok", is_refreshing=False)
        self._multi_items = multi_items
        self._multi_refreshing = multi_refreshing

    def start(self) -> None:
        self.started = True

    def stop(self, timeout: float | None = None) -> None:
        self.stop_calls.append(timeout)

    def request_refresh(self, target_id: str | None = None) -> None:
        self.refresh_calls.append(target_id)

    def get_state(self) -> SimpleNamespace:
        return self._single_state

    def get_multi_state(self) -> SimpleNamespace:
        if self._multi_items is None:
            return SimpleNamespace(items=[self._single_state], is_refreshing=self._multi_refreshing)
        return SimpleNamespace(items=self._multi_items, is_refreshing=self._multi_refreshing)


class _FakeAgentMonitor:
    def __init__(self) -> None:
        self.on_snapshot = None
        self.on_notify = None
        self.started = False
        self.stop_calls = 0

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stop_calls += 1


class _FakeMeteredMonitor:
    def __init__(self) -> None:
        self.on_state = None
        self.on_alert = None
        self.started = False
        self.stop_calls: list[float | None] = []
        self.refresh_calls = 0

    def start(self) -> None:
        self.started = True

    def stop(self, timeout: float | None = None) -> None:
        self.stop_calls.append(timeout)

    def request_refresh(self) -> None:
        self.refresh_calls += 1


def _make_runtime(
    tmp_path,
    *,
    monitor: _FakeUsageMonitor | None = None,
    agent_monitor: _FakeAgentMonitor | None = None,
    metered_monitor: _FakeMeteredMonitor | None = None,
) -> tuple[AppRuntime, _FakeUsageMonitor, _FakeAgentMonitor, _FakeMeteredMonitor]:
    storage = Storage(tmp_path, _MemoryKeyring())
    mon = monitor or _FakeUsageMonitor()
    agent = agent_monitor or _FakeAgentMonitor()
    metered = metered_monitor or _FakeMeteredMonitor()
    agent.on_snapshot = lambda _s: None
    agent.on_notify = lambda _n: None
    metered.on_state = lambda _m: None
    metered.on_alert = lambda _a: None
    runtime = AppRuntime(
        storage,
        monitor=mon,
        agent_monitor=agent,
        metered_monitor=metered,
        on_state=lambda _s: None,
        on_multi_state=lambda _m: None,
        on_quota_alert=lambda _a: None,
        on_agent=lambda _s: None,
        on_agent_notify=lambda _n: None,
        on_metered=lambda _m: None,
        on_metered_alert=lambda _a: None,
    )
    return runtime, mon, agent, metered


def test_runtime_start_all_and_stop_all_clears_callbacks_and_secrets(tmp_path) -> None:
    runtime, mon, agent, metered = _make_runtime(tmp_path)
    runtime.claude_state.key_drafts["volcengine"] = "sk-secret-draft"
    assert mon.on_state is not None
    assert mon.on_multi_state is not None
    assert mon.notifier is not None
    assert agent.on_snapshot is not None
    assert agent.on_notify is not None
    assert metered.on_state is not None
    assert metered.on_alert is not None

    runtime.start_all()
    assert mon.started is True
    assert agent.started is True
    assert metered.started is True

    runtime.stop_all()
    assert mon.on_state is None
    assert mon.on_multi_state is None
    assert mon.notifier is None
    assert agent.on_snapshot is None
    assert agent.on_notify is None
    assert metered.on_state is None
    assert metered.on_alert is None
    assert mon.stop_calls == [0.0, None]
    assert agent.stop_calls == 1
    assert metered.stop_calls == [0.0, None]
    assert runtime.claude_state.key_drafts == {}


def test_runtime_set_view_mode_and_ui_toggles(tmp_path) -> None:
    runtime, _, _, _ = _make_runtime(tmp_path)
    assert runtime.view_mode == "plan"
    assert runtime.set_view_mode("metered") == "metered"
    assert runtime.view_mode == "metered"
    assert runtime.set_view_mode("unknown") == "plan"
    assert runtime.view_mode == "plan"

    assert runtime.toggle_metered_account_expand("acc-1") is True
    assert runtime.toggle_metered_account_expand("acc-1") is False

    assert runtime.toggle_agent_group_collapse("claude_code") is True
    assert runtime.toggle_agent_group_collapse("codex") is True
    runtime.prune_collapsed_agent_groups(["claude_code"])
    assert runtime.collapsed_agent_groups == {"claude_code"}
    assert runtime.toggle_agent_group_collapse("claude_code") is False


def test_runtime_request_refresh_across_plan_metered_and_target(tmp_path) -> None:
    mon = _FakeUsageMonitor(
        multi_items=[SimpleNamespace(status="ok", is_refreshing=False)],
        multi_refreshing=False,
    )
    runtime, _, _, metered = _make_runtime(tmp_path, monitor=mon)

    # Plan mode: refreshes plan monitor only.
    runtime.request_refresh()
    assert mon.refresh_calls == [None]
    assert metered.refresh_calls == 0

    # Metered mode: refreshes both configured plan monitor and metered monitor.
    runtime.set_view_mode("metered")
    runtime.request_refresh()
    assert mon.refresh_calls == [None, None]
    assert metered.refresh_calls == 1

    # Explicit target_id only refreshes that target, not metered_monitor.
    runtime.request_refresh(target_id="volc_1:agent_plan")
    assert mon.refresh_calls == [None, None, "volc_1:agent_plan"]
    assert metered.refresh_calls == 1

    # Explicit state gating: unconfigured or already-refreshing skips monitor.request_refresh().
    runtime.set_view_mode("plan")
    runtime.request_refresh(state=SimpleNamespace(status="unconfigured", is_refreshing=False))
    runtime.request_refresh(state=SimpleNamespace(status="ok", is_refreshing=True))
    assert len(mon.refresh_calls) == 3

    runtime.request_refresh(state=SimpleNamespace(status="ok", is_refreshing=False))
    assert len(mon.refresh_calls) == 4


def test_runtime_request_refresh_single_state_fallback(tmp_path) -> None:
    class _SingleOnlyMonitor(_FakeUsageMonitor):
        get_multi_state = None

    mon = _SingleOnlyMonitor()
    mon._single_state = SimpleNamespace(status="unconfigured", is_refreshing=False)
    runtime, _, _, metered = _make_runtime(tmp_path, monitor=mon)
    runtime.set_view_mode("metered")
    runtime.request_refresh()
    assert mon.refresh_calls == []
    assert metered.refresh_calls == 1

    mon._single_state = SimpleNamespace(status="ok", is_refreshing=False)
    runtime.request_refresh()
    assert mon.refresh_calls == [None]
    assert metered.refresh_calls == 2
