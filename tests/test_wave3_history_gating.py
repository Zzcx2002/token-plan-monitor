"""Wave 3 history render gating: Tk per-publish churn and macOS document rebuilds.

The Windows history window used to configure its header widgets and then hit the
signature gate inside ``_rebuild_document``. These tests pin the gate to the top
of ``render`` instead: a second identical render must not reach
``_rebuild_document_inner`` at all, while a revision bump, a view-mode switch,
a disclosure toggle or a local-midnight rollover must.

The macOS side shares the same rule through an AppKit-free signature helper,
which is the only part unit-tested here (AppKit is unavailable on Windows).
"""
from __future__ import annotations

import ast
import inspect
from datetime import UTC, date, datetime, timedelta

import pytest

from token_plan_monitor.macos import history_signature
from token_plan_monitor.macos.history_signature import history_document_signature


# ---------------------------------------------------------------- Tk fixtures
def _make_ui(tmp_path, monkeypatch, tk_root):
    pytest.importorskip("pystray")
    from unittest.mock import MagicMock

    from token_plan_monitor.agent.activity import AgentActivitySnapshot
    from token_plan_monitor.core.models import MonitorViewState
    from token_plan_monitor.core.storage import Storage
    from token_plan_monitor.metered.models import MeteredViewState
    from token_plan_monitor.ui_tk.ui import MonitorUI

    class _MemKeyring:
        def __init__(self) -> None:
            self.data: dict[tuple[str, str], str] = {}

        def get_password(self, service: str, username: str) -> str | None:
            return self.data.get((service, username))

        def set_password(self, service: str, username: str, password: str) -> None:
            self.data[(service, username)] = password

        def delete_password(self, service: str, username: str) -> None:
            self.data.pop((service, username), None)

    monkeypatch.setattr("token_plan_monitor.ui_tk.ui.UsageMonitor", MagicMock())
    monkeypatch.setattr("token_plan_monitor.ui_tk.ui.tk.Tk", lambda: tk_root)
    monkeypatch.setattr(tk_root, "destroy", lambda: None)
    storage = Storage(tmp_path, keyring_backend=_MemKeyring())
    monitor = MagicMock()
    monitor.get_state.return_value = MonitorViewState(status="unconfigured")
    agent_monitor = MagicMock()
    agent_monitor.get_snapshot.return_value = AgentActivitySnapshot()
    metered_monitor = MagicMock()
    metered_monitor.get_state.return_value = MeteredViewState()
    metered_monitor.get_proxy_token.return_value = "tok-local"
    return MonitorUI(monitor, storage, agent_monitor=agent_monitor, metered_monitor=metered_monitor)


@pytest.fixture
def tk_ui(tmp_path, monkeypatch, tk_root):
    ui = _make_ui(tmp_path, monkeypatch, tk_root)
    yield ui
    try:
        ui.shutdown()
    except Exception:
        pass


def _state(*, revision: int = 1, now: datetime | None = None):
    from token_plan_monitor.core.history import HistoryEntry
    from token_plan_monitor.core.models import MonitorViewState, QuotaWindow, UsageSnapshot

    now = now or datetime.now(UTC)
    reset_at = now + timedelta(hours=2)
    snapshot = UsageSnapshot(
        plan_type="agent_plan",
        plan_name="Agent Plan Large",
        queried_at=now,
        windows=(
            QuotaWindow("five_hour", 40.0, reset_at, 1000.0, 400.0),
            QuotaWindow("weekly", 55.0, None, 1000.0, 550.0),
        ),
    )
    entries = tuple(
        HistoryEntry(
            queried_at=now - timedelta(minutes=5 * (11 - index)),
            account="a1b2c3d4e5f6",
            plan_type="agent_plan",
            windows=(
                QuotaWindow("five_hour", 20.0 + index, reset_at, 1000.0, 200.0 + index * 10),
                QuotaWindow("weekly", 30.0 + index, None, 1000.0, 300.0 + index * 10),
            ),
        )
        for index in range(12)
    )
    return MonitorViewState(
        status="ok", snapshot=snapshot, history=entries, revision=revision, provider="volcengine",
    )


def _open_history(ui, state):
    import tkinter as tk

    from token_plan_monitor.ui_tk.history_view import HistoryWindow

    host = tk.Toplevel(ui.root)
    host.withdraw()
    container = tk.Frame(host)
    container.pack(fill="both", expand=True)
    history = HistoryWindow(ui)
    history.open(state, container=container, host_window=host)
    host.update_idletasks()
    # Pin the plot width: the document width can shift when the body scrollbar
    # appears/disappears, which legitimately busts the size part of the
    # signature and would make a same-state assertion flaky.
    history._plot_width = lambda: 360.0
    return history, host


def _spy_rebuild(history):
    calls = []
    original = history._rebuild_document_inner

    def spy(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    history._rebuild_document_inner = spy
    return calls


def test_tk_unchanged_render_returns_before_document_rebuild(tk_ui):
    history, host = _open_history(tk_ui, _state())
    try:
        calls = _spy_rebuild(history)
        history.render(history.state)
        settled = len(calls)
        history.render(history.state)
        assert len(calls) == settled
        assert history.doc is not None and history.doc.winfo_children()
    finally:
        history.close()
        host.destroy()


def test_tk_revision_bump_busts_the_gate(tk_ui):
    from dataclasses import replace

    history, host = _open_history(tk_ui, _state())
    try:
        calls = _spy_rebuild(history)
        history.render(history.state)
        settled = len(calls)
        history.render(replace(history.state, revision=history.state.revision + 1))
        assert len(calls) == settled + 1
    finally:
        history.close()
        host.destroy()


def test_tk_view_mode_switch_forces_rebuild(tk_ui, monkeypatch):
    history, host = _open_history(tk_ui, _state())
    try:
        monkeypatch.setattr(tk_ui, "set_view_mode", lambda mode: None)
        calls = _spy_rebuild(history)
        before = len(calls)
        history.set_view_mode("metered")
        assert len(calls) > before
        before = len(calls)
        history.set_view_mode("plan")
        assert len(calls) > before
    finally:
        history.close()
        host.destroy()


def test_tk_disclosure_toggle_still_rebuilds(tk_ui):
    history, host = _open_history(tk_ui, _state())
    try:
        calls = _spy_rebuild(history)
        before = len(calls)
        history._toggle_table("five_hour")
        assert len(calls) == before + 1
        assert "five_hour" in history.table_expanded
        settled = len(calls)
        history.render(history.state)
        assert len(calls) == settled
    finally:
        history.close()
        host.destroy()


def test_tk_local_midnight_rebuilds_with_fresh_chart_end(tk_ui, monkeypatch):
    import token_plan_monitor.ui_tk.history_view as history_view

    class _Clock:
        current = datetime(2026, 1, 1, 12, tzinfo=UTC)

        @classmethod
        def now(cls, tz=None):
            return cls.current if tz is not None else cls.current.replace(tzinfo=None)

    history, host = _open_history(tk_ui, _state(now=_Clock.current - timedelta(minutes=5)))
    try:
        monkeypatch.setattr(history_view, "datetime", _Clock)
        calls = _spy_rebuild(history)
        history.render(history.state)
        settled = len(calls)
        history.render(history.state)
        assert len(calls) == settled
        _Clock.current = datetime(2026, 1, 2, 12, tzinfo=UTC)
        history.render(history.state)
        assert len(calls) == settled + 1
        assert history.chart_end == _Clock.current
    finally:
        history.close()
        host.destroy()


# ------------------------------------------------------------- macOS helper
def _signature_kwargs() -> dict:
    moment = datetime(2026, 1, 1, 8, tzinfo=UTC)
    return {
        "view_mode": "plan",
        "target": ("target-1", "volcengine", "cn-beijing", 7),
        "status": "ok",
        "error": None,
        "snapshot_plan": "agent_plan",
        "history_tail": (moment, "agent_plan", ("five_hour",)),
        "history_length": 8,
        "alert_threshold": 10,
        "range_key": "24h",
        "plan": "agent_plan",
        "kind": "five_hour",
        "table_expanded": (),
        "metered": (),
        "width": 360,
        "theme": "system",
        "day": date(2026, 1, 1),
    }


def test_macos_signature_is_stable_for_identical_inputs():
    base = _signature_kwargs()
    assert history_document_signature(**base) == history_document_signature(**dict(base))
    assert isinstance(history_document_signature(**base), tuple)


def test_macos_signature_busts_every_document_input():
    base = _signature_kwargs()
    baseline = history_document_signature(**base)
    mutations = {
        "view_mode": "metered",
        "target": ("target-1", "volcengine", "cn-beijing", 8),
        "status": "error",
        "error": "boom",
        "snapshot_plan": "coding_plan",
        "history_tail": None,
        "history_length": 9,
        "alert_threshold": 20,
        "range_key": "7d",
        "plan": "coding_plan",
        "kind": "weekly",
        "table_expanded": ("five_hour",),
        "metered": (2, 1, 4, 6, None, "cost", "CNY"),
        "width": 480,
        "theme": "dark",
        "day": date(2026, 1, 2),
    }
    for field, value in mutations.items():
        changed = dict(base, **{field: value})
        assert history_document_signature(**changed) != baseline, field


def test_macos_signature_helper_imports_without_appkit():
    tree = ast.parse(inspect.getsource(history_signature))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert imported.isdisjoint({"AppKit", "Foundation", "Quartz", "objc"})
