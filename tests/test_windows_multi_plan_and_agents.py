"""Tests for Windows UI subagent parity and multi-plan display/switching."""
from __future__ import annotations

import sys
import tkinter as tk
from datetime import UTC, datetime, timedelta
from tkinter import ttk
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

if sys.platform != "win32":
    pytest.skip("Windows Tk GUI", allow_module_level=True)
pytest.importorskip("pystray")

from tests.tk_test_helpers import canvas_text_items  # noqa: E402

from token_plan_monitor.agent.activity import (  # noqa: E402
    AgentActivitySnapshot,
    AgentNotificationEvent,
    AgentPreferences,
    AgentSession,
)
from token_plan_monitor.core.alerts import AlertEvent  # noqa: E402
from token_plan_monitor.core.appearance import DARK, LIGHT, AppearancePreferences  # noqa: E402
from token_plan_monitor.core.history import HistoryEntry  # noqa: E402
from token_plan_monitor.core.models import (  # noqa: E402
    Credentials,
    MonitorViewState,
    QueryError,
    QuotaWindow,
    Settings,
    UsageSnapshot,
    WidgetPreferences,
)
from token_plan_monitor.core.plan_profiles import MultiPlanViewState, PlanAccountConfig  # noqa: E402
from token_plan_monitor.core.presentation import quota_display  # noqa: E402
from token_plan_monitor.core.storage import Storage  # noqa: E402
from token_plan_monitor.ui_tk.card_hover import CardHoverPreview, build_menu_summary_header  # noqa: E402
from token_plan_monitor.ui_tk.desktop_widget import DesktopWidget  # noqa: E402
from token_plan_monitor.ui_tk.history_view import HistoryWindow  # noqa: E402
from token_plan_monitor.ui_tk.popup_agents import (  # noqa: E402
    _BranchRailCanvas,
    create_agent_panel,
    render_popup_agents,
    tick_popup_agent_clocks,
)
from token_plan_monitor.ui_tk.popup_menu import FloatingMenu, MenuAction  # noqa: E402
from token_plan_monitor.ui_tk.popup_plans import (  # noqa: E402
    build_desktop_widget_menu_items,
    build_plan_menu_items,
    disambiguate_titles,
    render_all_plans_overview,
    render_plan_switcher,
    select_plan_target_action,
    set_card_plan_mode_action,
    set_overview_plan_mode_action,
    sync_history_plan_account_selector,
)
from token_plan_monitor.ui_tk.quota_card import QuotaCard  # noqa: E402
from token_plan_monitor.ui_tk.quota_card_plans import card_is_refreshing  # noqa: E402
from token_plan_monitor.ui_tk.settings_account_page import (  # noqa: E402
    build_account_page,
    delete_selected_account,
    handle_account_provider_change,
    save_account_page,
    update_account_query,
)
from token_plan_monitor.ui_tk.settings_account_page import (  # noqa: E402
    test_account_connection as run_test_account_connection,
)
from token_plan_monitor.ui_tk.settings_view import SettingsDialog  # noqa: E402
from token_plan_monitor.ui_tk.ui import MonitorUI  # noqa: E402
from token_plan_monitor.ui_tk.ui_tray import TrayController  # noqa: E402


@pytest.fixture(autouse=True)
def _close_floating_menu():
    yield
    try:
        FloatingMenu.close_active()
    except Exception:
        pass


def _make_snapshot(
    provider: str = "volcengine",
    plan_type: str = "agent_plan",
    pct_5h: float = 82.0,
    pct_week: float = 64.0,
) -> UsageSnapshot:
    now = datetime.now(UTC).replace(microsecond=0)
    return UsageSnapshot(
        plan_type=plan_type,
        plan_name=plan_type,
        queried_at=now,
        windows=(
            QuotaWindow(
                kind="five_hour",
                used_percent=100.0 - pct_5h,
                quota=1000.0,
                used=10.0 * (100.0 - pct_5h),
                reset_at=now + timedelta(hours=3),
            ),
            QuotaWindow(
                kind="weekly",
                used_percent=100.0 - pct_week,
                quota=1000.0,
                used=10.0 * (100.0 - pct_week),
                reset_at=now + timedelta(days=4),
            ),
        ),
    )


def _make_multi_state(count: int = 2, *, active_index: int = 0, overview_mode: str = "all") -> MultiPlanViewState:
    specs = [
        ("volc_main", "volcengine", "agent_plan", "主力方舟", 84.0, 62.0),
        ("volc_main", "volcengine", "coding_plan", "主力方舟", 42.0, 18.0),
        ("bailian_work", "bailian", "token_plan", "工作百炼", 91.0, 77.0),
        ("ag_local", "antigravity", "antigravity_plan", "本地 AG", 55.0, 48.0),
        ("volc_backup", "volcengine", "agent_plan", "备用方舟", 15.0, 9.0),
    ]
    items: list[MonitorViewState] = []
    seen_accts: dict[str, PlanAccountConfig] = {}
    for aid, prov, ptype, label, p5, pw in specs[:count]:
        tid = f"{aid}:{ptype}"
        region = "local" if prov == "antigravity" else "cn-beijing"
        snap = _make_snapshot(prov, ptype, p5, pw)
        hist = (HistoryEntry(queried_at=snap.queried_at, account="abcdef012345", plan_type=ptype, windows=snap.windows),)
        items.append(
            MonitorViewState(
                status="ok",
                snapshot=snap,
                provider=prov,
                region=region,
                account_id=aid,
                account_label=label,
                target_id=tid,
                plan_type_filter=ptype,
                history=hist,
                revision=1,
            )
        )
        if aid not in seen_accts:
            seen_accts[aid] = PlanAccountConfig(account_id=aid, provider=prov, region=region, label=label)
    return MultiPlanViewState(
        items=tuple(items),
        accounts=tuple(seen_accts.values()),
        active_target_id=items[active_index].target_id if items else "",
        revision=1,
        overview_mode=overview_mode,
    )


def _collect_texts(widget: tk.Misc) -> list[str]:
    texts: list[str] = []
    if isinstance(widget, tk.Canvas):
        for _item, txt in canvas_text_items(widget):
            texts.append(txt)
    else:
        try:
            txt = widget.cget("text")
            if txt:
                texts.append(str(txt))
        except (tk.TclError, TypeError):
            pass
    for child in widget.winfo_children():
        texts.extend(_collect_texts(child))
    return texts


def _collect_widget_types(widget: tk.Misc) -> list[type]:
    found = [type(widget)]
    for child in widget.winfo_children():
        found.extend(_collect_widget_types(child))
    return found


def test_popup_agents_subagent_parity_header_collapse_cap_and_orphan(
    tk_root: tk.Tk, monkeypatch: pytest.MonkeyPatch
) -> None:
    from token_plan_monitor.ui_tk import motion_core

    monkeypatch.setattr(motion_core, "_REDUCED_MOTION_OVERRIDE", False)
    now = datetime.now(UTC)
    started = now - timedelta(seconds=35)
    opened_pages: list[str] = []
    parent = AgentSession(
        agent_id="claude_code",
        label="Claude Code",
        phase="completed",
        source="hook",
        session_key="claude_code:main-1",
        detail="Main done",
        started_at=started,
        updated_at=now,
    )
    subs = tuple(
        AgentSession(
            agent_id="claude_code",
            label="Claude Code",
            phase="waiting_approval" if idx == 0 else "running",
            source="session_log" if idx % 2 else "hook",
            session_key=f"claude_code:sub-{idx}",
            detail=f"Subtask {idx}",
            started_at=started,
            updated_at=now,
            is_subagent=True,
            parent_session_id="main-1",
            subagent_type=f"Worker{idx}",
        )
        for idx in range(13)
    )
    orphan = AgentSession(
        agent_id="codex",
        label="Codex CLI",
        phase="waiting_approval",
        source="hook",
        session_key="codex:orphan-1",
        detail="Approve shell",
        started_at=started,
        updated_at=now,
        is_subagent=True,
        subagent_type="Reviewer",
    )

    container = tk.Frame(tk_root)
    container.pack()
    app = SimpleNamespace(
        popup=tk_root,
        colors=dict(LIGHT.colors),
        font_family="Microsoft YaHei UI",
        px=lambda v: v,
        agent_preferences=AgentPreferences(enabled=True),
        _agent_snapshot=AgentActivitySnapshot(sessions=(parent, *subs, orphan)),
        collapsed_agent_groups=set(),
        open_settings=lambda page="account": opened_pages.append(page),
        toggle_agent_group_collapse=lambda gk: None,
    )
    create_agent_panel(app, container)
    assert not hasattr(app, "agent_status_label")
    assert hasattr(app, "agent_config_btn")
    app.agent_config_btn.invoke()
    assert opened_pages == ["agents"]

    # Expanded: renders 12 child cards + clickable expand button + L-branch rail + source labels + orphan card
    render_popup_agents(app)
    texts = _collect_texts(app.agent_panel)
    assert "主" in texts
    assert "13" in texts
    assert "Worker0" in texts
    assert "Worker11" in texts
    assert "Worker9" not in texts
    assert any("展开其余 1 个子代理" in t for t in texts)
    assert any("Hook 精确" in t for t in texts)
    assert any("会话日志" in t for t in texts)
    assert "Reviewer" in texts
    assert _BranchRailCanvas in _collect_widget_types(app.agent_rows_frame)
    # Waiting warning pulses the header status pill too
    assert app.agent_status_pill._pulse is not None and app.agent_status_pill._pulse.active

    # Collapsed: parent is completed, but hidden waiting subagent elevates parent pulse!
    app.collapsed_agent_groups = {parent.session_key}
    render_popup_agents(app)
    assert len(app._agent_pulse_drivers) >= 2  # elevated parent + orphan
    # Live clock tick includes source
    tk_root.deiconify()
    tk_root.update_idletasks()
    tick_popup_agent_clocks(app, now + timedelta(seconds=5))
    assert any("Hook 精确" in binding[3] for binding in app._agent_elapsed_bindings)
    tk_root.withdraw()
    container.destroy()


def test_quota_card_and_hover_agent_strip_subagent_and_overflow_fixes(tk_root: tk.Tk) -> None:
    now = datetime.now(UTC)
    started = now - timedelta(seconds=20)
    # Parent completed + promoted waiting subagent + second running subagent + orphan completed
    p = AgentSession(
        agent_id="claude_code", label="Claude Code", phase="completed", source="hook",
        session_key="claude_code:m1", started_at=started, updated_at=now,
    )
    s1 = AgentSession(
        agent_id="claude_code", label="Claude Code", phase="waiting_approval", source="hook",
        session_key="claude_code:s1", parent_session_id="m1", is_subagent=True,
        subagent_type="Explore", started_at=started, updated_at=now,
    )
    s2 = AgentSession(
        agent_id="claude_code", label="Claude Code", phase="running", source="hook",
        session_key="claude_code:s2", parent_session_id="m1", is_subagent=True,
        subagent_type="Plan", started_at=started, updated_at=now,
    )
    done_main = AgentSession(
        agent_id="codex", label="Codex", phase="completed", source="hook",
        session_key="codex:m2", started_at=started, updated_at=now,
    )
    snap = AgentActivitySnapshot(sessions=(p, s1, s2, done_main))

    card = QuotaCard(tk_root, LIGHT.colors, "Microsoft YaHei UI")
    card.configure(width=220, height=130)
    card.pack()
    tk_root.update_idletasks()
    state = _make_multi_state(1).items[0]
    card.render(state, quota_display(state), agent_snapshot=snap, show_agents=True)
    card_texts = _collect_texts(card)
    assert any("↳ Explore" in t for t in card_texts)
    assert "2" in card_texts
    # Narrow width forces second chip into overflow count (+1)
    assert "+1" in card_texts

    # Menu summary header reflects promoted lead_is_subagent + warning tone + multi-plan badge
    multi = _make_multi_state(2)
    header = build_menu_summary_header(
        multi.active_state,
        quota_display(multi.active_state),
        agent_snapshot=snap,
        multi_state=multi,
    )
    assert "↳ Explore" in header.agent_line
    assert header.agent_tone == "warning"
    assert "共 2 个套餐" in header.updated

    # CardHoverPreview renders "其他监控套餐" section in light and dark themes
    preview = CardHoverPreview(tk_root, LIGHT.colors, "Microsoft YaHei UI")
    preview.show(
        anchor_rect=(200, 300, 320, 140),
        work_area=(0, 0, 1920, 1080),
        state=multi.active_state,
        display=quota_display(multi.active_state),
        agent_snapshot=snap,
        multi_state=multi,
    )
    assert preview.visible
    hover_texts = _collect_texts(preview._canvas)
    assert "其他监控套餐" in hover_texts
    assert any("Coding Plan" in t for t in hover_texts)
    preview.set_theme(DARK.colors)
    assert preview.visible
    preview.close()
    card.destroy()


def test_tray_agent_disabled_multiline_menu_dedup_and_multi_plan_tooltip(tk_root: tk.Tk) -> None:
    now = datetime.now(UTC)
    started = now - timedelta(seconds=10)
    parent = AgentSession(
        agent_id="claude_code", label="Claude Code", phase="running", source="hook",
        session_key="claude_code:m1", detail="Edit", started_at=started, updated_at=now,
    )
    sub = AgentSession(
        agent_id="claude_code", label="Claude Code", phase="waiting_approval", source="hook",
        session_key="claude_code:s1", parent_session_id="m1", is_subagent=True,
        subagent_type="Explore", detail="Bash", started_at=started, updated_at=now,
    )
    snap = AgentActivitySnapshot(sessions=(parent, sub))
    multi = _make_multi_state(2)
    state = multi.active_state

    class _FakeIcon:
        def __init__(self):
            self.icon = None
            self.title = ""
            self.menu_updates = 0

        def update_menu(self):
            self.menu_updates += 1

    import queue
    import threading

    host = SimpleNamespace(
        root=tk_root,
        colors=dict(LIGHT.colors),
        font_family="Microsoft YaHei UI",
        _state=state,
        _display=quota_display(state),
        _multi_state=multi,
        _metered_state=None,
        _agent_snapshot=snap,
        agent_preferences=AgentPreferences(enabled=True),
        desktop_widget=None,
        icon=_FakeIcon(),
        _tray_ready=True,
        _tray_icons={},
        _icon_key=None,
        _menu_key=None,
        _alert_lock=threading.Lock(),
        _pending_alerts=[],
        _events=queue.Queue(),
        _closing=False,
        card_plan_mode="single",
        show_popup=lambda: None,
        open_metered_details=lambda: None,
        open_history=lambda: None,
        open_settings=lambda page=None: None,
        popup_ctrl=SimpleNamespace(_quota_action=lambda: None),
        shutdown=lambda: None,
        select_plan_target=lambda tid: None,
        set_card_plan_mode=lambda mode: None,
    )
    ctrl = TrayController(host)
    # Multi-plan tooltip includes count & agent line
    ctrl._update_tray_icon()
    assert "已监控 2 个套餐" in host.icon.title
    assert "Agent：" in host.icon.title
    assert len(host.icon.title.encode("utf-16-le")) <= 127 * 2

    # Summary header & agent_menu_lines render subagent info, and disabling strips it
    from token_plan_monitor.agent.presentation import agent_menu_lines
    from token_plan_monitor.ui_tk.card_hover import build_menu_summary_header
    assert any("└─ Explore" in line for line in agent_menu_lines(host._agent_snapshot))
    header = build_menu_summary_header(
        host._state, host._display, agent_snapshot=ctrl._active_agent_snapshot(), multi_state=host._multi_state,
    )
    assert header.agent_line is not None and "Explore" in header.agent_line

    # Disabling agent monitoring strips agent info from tooltip AND summary header
    host.agent_preferences = AgentPreferences(enabled=False)
    ctrl._update_tray_icon()
    assert "Agent：" not in host.icon.title
    header2 = build_menu_summary_header(
        host._state, host._display, agent_snapshot=ctrl._active_agent_snapshot(), multi_state=host._multi_state,
    )
    assert header2.agent_line == ""

    # Dedup key preserves concurrent main + subagent alerts for same agent_id & category
    ev_main = AgentNotificationEvent(
        category="agent_waiting_approval", agent_id="claude_code", label="Claude Code",
        detail="Main", is_subagent=False, session_key="claude_code:m1",
    )
    ev_sub = AgentNotificationEvent(
        category="agent_waiting_approval", agent_id="claude_code", label="Claude Code",
        detail="Sub", is_subagent=True, subagent_type="Explore", session_key="claude_code:s1",
    )
    ctrl._notify_alert(ev_main)
    ctrl._notify_alert(ev_sub)
    assert len(host._pending_alerts) == 2


def test_popup_plans_switcher_and_all_plans_overview_modes(tk_root: tk.Tk) -> None:
    multi2 = _make_multi_state(2, overview_mode="all")
    multi5 = _make_multi_state(5, overview_mode="all")
    picked_modes: list[str] = []
    picked_targets: list[str] = []

    content = tk.Frame(tk_root)
    content.pack()
    switcher_f = tk.Frame(content)
    all_f = tk.Frame(content)
    app = SimpleNamespace(
        colors=dict(LIGHT.colors),
        theme=LIGHT,
        font_family="Microsoft YaHei UI",
        px=lambda v: v,
        content_frame=content,
        plan_switcher_frame=switcher_f,
        all_plans_frame=all_f,
    )

    # Single plan hides switcher
    assert render_plan_switcher(app, _make_multi_state(1), "single", picked_modes.append, picked_targets.append) is False
    assert not switcher_f.winfo_manager()

    # 2 plans -> SegmentedBar
    assert render_plan_switcher(app, multi2, "all", picked_modes.append, picked_targets.append) is True
    assert app.plan_switcher_bar is not None
    assert app.plan_switcher_combo is None
    app.plan_switcher_bar.invoke_key(multi2.items[1].target_id)
    assert picked_targets == [multi2.items[1].target_id]

    # 5 plans -> Combobox
    assert render_plan_switcher(app, multi5, "all", picked_modes.append, picked_targets.append) is True
    assert app.plan_switcher_combo is not None

    # All-plans overview renders both bar and ring styles cleanly
    for style in ("default", "ring"):
        render_all_plans_overview(
            app, multi2, quota_style=style, on_focus_plan=picked_targets.append,
        )
        assert len(app._all_plan_cards) == 2
        texts = _collect_texts(all_f)
        assert "桌面主卡" in texts
        assert "聚焦" in texts
    content.destroy()


def test_desktop_widget_single_switcher_wheel_and_stacked_multi_plan(tk_root: tk.Tk, tmp_path) -> None:
    storage = Storage(tmp_path)
    storage.save_widget_preferences(WidgetPreferences(visible=True, topmost=False))
    multi = _make_multi_state(3)
    cycled: list[int] = []
    selected: list[str] = []
    opened: list[bool] = []
    toggled: list[bool] = []

    widget = DesktopWidget(
        tk_root,
        storage,
        on_open=lambda: opened.append(True),
        on_refresh=lambda: None,
        on_settings=lambda: None,
        on_exit=lambda: None,
        on_preferences_changed=lambda: None,
        on_select_plan=selected.append,
        on_cycle_plan=cycled.append,
        on_toggle_card_plan_mode=lambda: toggled.append(True),
        colors=LIGHT.colors,
        font_family="Microsoft YaHei UI",
        card_plan_mode="single",
    )
    try:
        widget.set_multi_plan_state(multi, "single", redraw=True)
        widget.window.update()
        widget.card.draw()
        # Switcher chip rendered with prev & next hit rects
        assert widget.card._plan_prev_rect is not None
        assert widget.card._plan_next_rect is not None
        px1, py1, px2, py2 = widget.card._plan_next_rect
        cx, cy = (px1 + px2) / 2, (py1 + py2) / 2
        assert widget.card.plan_nav_hit(cx, cy) == 1
        ev = SimpleNamespace(widget=widget.card, x=cx, y=cy, x_root=100, y_root=100)
        widget._on_press(ev)
        widget._on_release(ev)
        assert cycled == [1]
        assert opened == []

        # Mouse wheel cycles plan
        widget._on_mouse_wheel(SimpleNamespace(delta=120))
        assert cycled == [1, -1]

        # Stacked mode increases min_size height and supports row click selection
        single_h = widget.min_size()[1]
        widget.set_card_plan_mode("stacked")
        widget.window.update()
        widget.card.draw()
        assert widget.min_size()[1] > single_h
        assert len(widget.card._plan_row_rects) == 3

        # Clicking inactive row selects it without opening popup
        wx, wy = widget.window.winfo_rootx(), widget.window.winfo_rooty()
        (rx1, ry1, rx2, ry2), target2 = widget.card._plan_row_rects[1]
        assert target2 == multi.items[1].target_id
        rcx, rcy = (rx1 + rx2) / 2, (ry1 + ry2) / 2
        ev_row = SimpleNamespace(widget=widget.card, x=rcx, y=rcy, x_root=wx + int(rcx), y_root=wy + int(rcy))
        widget._on_press(ev_row)
        widget._on_release(ev_row)
        assert selected == [target2]
        assert opened == []

        # Clicking active row opens popup
        (ax1, ay1, ax2, ay2), target0 = widget.card._plan_row_rects[0]
        assert target0 == multi.items[0].target_id
        acx, acy = (ax1 + ax2) / 2, (ay1 + ay2) / 2
        ev_act = SimpleNamespace(widget=widget.card, x=acx, y=acy, x_root=wx + int(acx), y_root=wy + int(acy))
        widget._on_press(ev_act)
        widget._on_release(ev_act)
        assert opened == [True]

        # Shared menu items include radio plan switcher + stacked mode toggle
        menu_items = build_plan_menu_items(
            multi,
            on_select_plan=selected.append,
            card_plan_mode="stacked",
            on_toggle_card_mode=lambda: toggled.append(True),
        )
        actions = [e for e in menu_items if isinstance(e, MenuAction)]
        radio_actions = [a for a in actions if a.radio_selected is not None]
        assert len(radio_actions) == 3
        assert radio_actions[0].radio_selected is True
        assert radio_actions[0].badge != ""
        # FloatingMenu renders radio + badge cleanly together
        fm = FloatingMenu(tk_root, colors=LIGHT.colors, font_family="Microsoft YaHei UI", items=menu_items)
        fm.popup(100, 100)
        fm.close()
    finally:
        widget.close()


class _MemKeyring:
    def __init__(self) -> None:
        self._data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, key: str) -> str | None:
        return self._data.get((service, key))

    def set_password(self, service: str, key: str, value: str) -> None:
        self._data[(service, key)] = value

    def delete_password(self, service: str, key: str) -> None:
        self._data.pop((service, key), None)


def test_settings_multi_account_crud_test_and_card_plan_mode_pref(tk_root: tk.Tk, tmp_path) -> None:
    storage = Storage(tmp_path, keyring_backend=_MemKeyring())
    acct1 = PlanAccountConfig(account_id="volc_1", provider="volcengine", region="cn-beijing", label="主力")
    acct2 = PlanAccountConfig(account_id="bailian_2", provider="bailian", region="cn-beijing", label="百炼", enabled=False)
    storage.save_settings(Settings(provider="volcengine", region="cn-beijing", accounts=(acct1, acct2)))
    storage.save_credentials(Credentials("ak-1", "sk-1"), "volcengine", account_id="volc_1")
    storage.save_credentials(Credentials("ak-2", "sk-2"), "bailian", account_id="bailian_2")

    saved_calls: list[dict] = []

    class _FakeMonitor:
        def get_state(self):
            return _make_multi_state(2).active_state

        def get_multi_state(self):
            return _make_multi_state(2)

        def save_accounts(self, accounts, *, credentials_updates=None, deleted_account_ids=(), active_target_id=None, query_account_id=None):
            saved_calls.append({
                "accounts": tuple(accounts),
                "deleted": tuple(deleted_account_ids),
                "query_account_id": query_account_id,
            })
            cur = storage.load_settings()
            storage.save_settings(Settings(
                provider=accounts[0].provider,
                region=accounts[0].region,
                refresh_minutes=cur.refresh_minutes,
                alert=cur.alert,
                accounts=tuple(accounts),
            ))
            return (2, 1)

        def test_plan_account(self, account, credentials):
            return [
                _make_snapshot("volcengine", "agent_plan"),
                _make_snapshot("volcengine", "coding_plan"),
            ]

        def update_preferences(self, settings):
            pass

    card_modes: list[str] = []
    app = SimpleNamespace(
        root=tk_root,
        storage=storage,
        monitor=_FakeMonitor(),
        colors=dict(LIGHT.colors),
        theme=LIGHT,
        theme_mode="light",
        quota_style="default",
        card_plan_mode="single",
        font_family="Microsoft YaHei UI",
        px=lambda v: v,
        _multi_state=_make_multi_state(2),
        theme_ctrl=SimpleNamespace(_apply_icon=lambda w: None, _set_theme=lambda m: None, _set_quota_style=lambda s: None),
        popup_ctrl=SimpleNamespace(_quota_action=lambda: None, _show_main_view=lambda *_a, **_kw: None),
        set_card_plan_mode=lambda m, persist=True: card_modes.append(m),
        _applying_claude=False,
        _confirm_override=True,
        popup=None,
        settings_window=None,
        settings_body=None,
        _settings_dialog=None,
    )
    dialog = SettingsDialog(app)
    dialog.open("account")
    try:
        # Combobox lists both accounts with (已停用) tag on disabled account
        values = list(dialog.account_combo.cget("values"))
        assert len(values) == 2
        assert any("(已停用)" in v for v in values)
        assert dialog.plan_scope_combo is not None  # Volcengine shows scope selector
        assert dialog.provider_combo is not None

        # Test connection discovers both plans on background thread
        run_test_account_connection(dialog, app)
        deadline = datetime.now(UTC) + timedelta(seconds=3)
        while getattr(dialog, "_plan_test_inflight", False) and datetime.now(UTC) < deadline:
            tk_root.update()
        tk_root.update()
        msg, tone = dialog.messages.get("account", ("", ""))
        assert tone == "ok"
        assert "Agent Plan" in msg and "Coding Plan" in msg

        # Save edited account calls save_accounts
        save_account_page(dialog, app)
        assert len(saved_calls) == 1
        assert saved_calls[0]["query_account_id"] == "volc_1"

        # Reset query state and delete second account -> 1 left
        dialog.account_query = None
        delete_selected_account(dialog, app)
        assert len(saved_calls) == 2
        assert saved_calls[1]["deleted"] == ("volc_1",)
        assert len(saved_calls[1]["accounts"]) == 1

        # Preferences page persists card_plan_mode
        dialog.show_page("preferences")
        assert dialog.card_plan_mode_var is not None
        dialog.card_plan_mode_var.set("stacked")
        dialog._save_preferences()
        assert storage.load_appearance().card_plan_mode == "stacked"
        assert card_modes == ["stacked"]
    finally:
        dialog.close(commit=False)


def test_history_window_multi_plan_account_selector_switches_target(tk_root: tk.Tk, tmp_path) -> None:
    storage = Storage(tmp_path)
    multi = _make_multi_state(2)
    app = SimpleNamespace(
        root=tk_root,
        storage=storage,
        colors=dict(LIGHT.colors),
        theme=LIGHT,
        font_family="Microsoft YaHei UI",
        px=lambda v: v,
        view_mode="plan",
        _multi_state=multi,
        _metered_state=SimpleNamespace(accounts=()),
        theme_ctrl=SimpleNamespace(_apply_icon=lambda w: None),
        popup_ctrl=SimpleNamespace(_quota_action=lambda: None, _show_main_view=lambda *_a, **_kw: None),
        history=None,
    )
    win = HistoryWindow(app)
    host = tk.Frame(tk_root)
    host.pack()
    win.open(multi.items[0], container=host, host_window=tk_root)
    try:
        assert win.plan_account_selector.winfo_manager()
        assert len(win.plan_account_choices) == 2
        assert win.state.target_id == multi.items[0].target_id

        win.plan_account_selector.current(1)
        win.plan_account_selector.event_generate("<<ComboboxSelected>>")
        tk_root.update_idletasks()
        assert win.state.target_id == multi.items[1].target_id
    finally:
        win.close(return_to_overview=False)
        host.destroy()


def test_monitor_ui_multi_plan_methods_and_appearance_persistence(tk_root: tk.Tk, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("token_plan_monitor.ui_tk.ui.tk.Tk", lambda: tk_root)
    monkeypatch.setattr(tk_root, "destroy", lambda: None)
    storage = Storage(tmp_path, keyring_backend=_MemKeyring())
    multi = _make_multi_state(2, overview_mode="all")
    monitor = MagicMock()
    monitor.get_state.return_value = multi.items[0]
    monitor.get_multi_state.return_value = multi
    monitor.set_active_target.side_effect = lambda tid: MultiPlanViewState(
        items=multi.items,
        accounts=multi.accounts,
        active_target_id=tid,
        revision=multi.revision,
        overview_mode=multi.overview_mode,
    )
    monitor.set_overview_mode.return_value = Settings()
    agent_monitor = MagicMock()
    agent_monitor.get_snapshot.return_value = AgentActivitySnapshot()
    metered_monitor = MagicMock()
    metered_monitor.get_state.return_value = SimpleNamespace(accounts=())

    app = MonitorUI(monitor, storage, agent_monitor=agent_monitor, metered_monitor=metered_monitor)
    try:
        app._create_popup()
        app._render_multi_state(multi)
        assert app._overview_mode == "all"
        assert app.plan_label.cget("text") == "全部套餐余量"

        app.cycle_plan_target(1)
        assert app._state.target_id == multi.items[1].target_id

        app.select_plan_target(multi.items[0].target_id, switch_overview_to_single=True)
        assert app._overview_mode == "single"
        assert app._state.target_id == multi.items[0].target_id

        app.set_card_plan_mode("stacked")
        assert app.card_plan_mode == "stacked"
        assert storage.load_appearance() == AppearancePreferences(
            app.theme_mode, app.quota_style, "stacked"
        )
        # Theme switch preserves card_plan_mode!
        app.theme_ctrl._set_theme("dark", persist=True)
        assert storage.load_appearance().card_plan_mode == "stacked"
    finally:
        app.shutdown()


def test_settings_disabled_save_plan_scope_provider_switch_drafts_close_race_and_delete_last(
    tk_root: tk.Tk, tmp_path,
) -> None:
    import threading

    from token_plan_monitor.ui_tk.settings_account_page import _start_new_account

    storage = Storage(tmp_path, keyring_backend=_MemKeyring())
    acct1 = PlanAccountConfig(account_id="volc_1", provider="volcengine", region="cn-beijing", label="主力")
    acct2 = PlanAccountConfig(account_id="volc_2", provider="volcengine", region="cn-shanghai", label="备用")
    storage.save_settings(Settings(provider="volcengine", region="cn-beijing", accounts=(acct1, acct2)))
    storage.save_credentials(Credentials("ak-1", "sk-1"), "volcengine", account_id="volc_1")
    storage.save_credentials(Credentials("ak-2", "sk-2"), "volcengine", account_id="volc_2")

    saved_calls: list[dict] = []
    gate = threading.Event()
    test_started = threading.Event()

    class _FakeMonitor:
        def get_state(self):
            return _make_multi_state(2).active_state

        def get_multi_state(self):
            return _make_multi_state(2)

        def save_accounts(
            self, accounts, *, credentials_updates=None, deleted_account_ids=(),
            active_target_id=None, query_account_id=None,
        ):
            saved_calls.append({
                "accounts": tuple(accounts),
                "deleted": tuple(deleted_account_ids),
                "active_target_id": active_target_id,
                "query_account_id": query_account_id,
            })
            cur = storage.load_settings()
            storage.save_settings(Settings(
                provider=accounts[0].provider if accounts else cur.provider,
                region=accounts[0].region if accounts else cur.region,
                refresh_minutes=cur.refresh_minutes,
                alert=cur.alert,
                accounts=tuple(accounts),
            ))
            return (3, 1)

        def test_plan_account(self, account, credentials):
            test_started.set()
            gate.wait(timeout=2.0)
            return [_make_snapshot("volcengine", "agent_plan")]

    load_cred_calls: list[tuple] = []
    orig_load_creds = storage.load_credentials

    def _spy_load_creds(provider, *, account_id=None):
        load_cred_calls.append((provider, account_id))
        return orig_load_creds(provider, account_id=account_id)

    storage.load_credentials = _spy_load_creds  # type: ignore[method-assign]

    app = SimpleNamespace(
        root=tk_root,
        storage=storage,
        monitor=_FakeMonitor(),
        colors=dict(LIGHT.colors),
        theme=LIGHT,
        theme_mode="light",
        quota_style="default",
        card_plan_mode="single",
        font_family="Microsoft YaHei UI",
        px=lambda v: v,
        _multi_state=_make_multi_state(2),
        theme_ctrl=SimpleNamespace(_apply_icon=lambda w: None, _set_theme=lambda m: None, _set_quota_style=lambda s: None),
        popup_ctrl=SimpleNamespace(_quota_action=lambda: None, _show_main_view=lambda *_a, **_kw: None),
        _applying_claude=False,
        _confirm_override=False,
        popup=None,
        settings_window=None,
        settings_body=None,
        _settings_dialog=None,
    )
    dialog = SettingsDialog(app)
    dialog.open("account")
    try:
        # 1. Save enabled account with coding_plan scope -> target_id includes scope & combo refreshes
        dialog.plan_scope_combo.current(2)  # coding_plan
        dialog.entries["account_label"].delete(0, "end")
        dialog.entries["account_label"].insert(0, "已改名")
        dialog.account_drafts["volcengine"] = ("leak-ak", "leak-sk", "cn-guangzhou")
        save_account_page(dialog, app)
        assert saved_calls[-1]["active_target_id"] == "volc_1:coding_plan"
        assert saved_calls[-1]["query_account_id"] == "volc_1"
        assert dialog.account_drafts == {}
        assert any("已改名" in v for v in dialog.account_combo.cget("values"))
        # Failed query re-enables form and preserves refreshed combo
        update_account_query(
            dialog,
            MonitorViewState(status="error", error="bad ak", account_id="volc_1", revision=3, attempt_id=2),
        )
        assert dialog.account_query is None
        assert any("已改名" in v for v in dialog.account_combo.cget("values"))

        # 2. Save disabled account -> active_target_id/query_account_id None, form NOT locked
        dialog.account_enabled_var.set(False)
        save_account_page(dialog, app)
        assert saved_calls[-1]["active_target_id"] is None
        assert saved_calls[-1]["query_account_id"] is None
        assert dialog.account_query is None
        assert dialog.messages["account"] == ("账号已保存（未启用）", "ok")
        assert str(dialog.save_button.cget("state")) == "normal"

        # 3. Draft isolation across same-provider account switch
        dialog.account_drafts["volcengine"] = ("stale-ak", "stale-sk", "cn-guangzhou")
        dialog.account_combo.current(1)
        dialog.account_combo.event_generate("<<ComboboxSelected>>")
        tk_root.update()
        assert dialog.account_drafts == {}
        assert dialog.entries["access_key"].get() == "ak-2"

        # 4. Creating new account + provider switch preserves label & enabled; Antigravity skips keyring
        from token_plan_monitor.providers import get_provider
        _start_new_account(dialog)
        dialog.entries["account_label"].insert(0, "新别称")
        dialog.account_enabled_var.set(False)
        load_cred_calls.clear()
        dialog.provider_var.set(get_provider("antigravity").label)
        handle_account_provider_change(dialog)
        assert dialog.entries["account_label"].get() == "新别称"
        assert dialog.account_enabled_var.get() is False
        assert load_cred_calls == []

        # 5. Stale test_account_connection dropped after switch AND background-tab result stays on 'account'
        dialog.account_combo.current(0)
        dialog.account_combo.event_generate("<<ComboboxSelected>>")
        tk_root.update()
        gate.clear()
        test_started.clear()
        run_test_account_connection(dialog, app)
        assert test_started.wait(timeout=1.5)
        dialog.show_page("preferences")
        dialog.messages["preferences"] = ("偏好已保存", "ok")
        gate.set()
        deadline = datetime.now(UTC) + timedelta(seconds=3)
        while getattr(dialog, "_plan_test_inflight", False) and datetime.now(UTC) < deadline:
            tk_root.update()
        tk_root.update()
        assert dialog.messages["preferences"] == ("偏好已保存", "ok")
        assert "连接成功" in dialog.messages["account"][0]

        dialog.show_page("account")
        gate.clear()
        test_started.clear()
        run_test_account_connection(dialog, app)
        assert test_started.wait(timeout=1.5)
        seq_before = dialog._plan_test_seq
        _start_new_account(dialog)
        assert dialog._plan_test_seq > seq_before
        gate.set()
        for _ in range(5):
            tk_root.update()
        assert "连接成功" not in dialog.messages.get("account", ("", ""))[0]

        # 6. Delete respects cancel confirmation and allows deleting the LAST account
        dialog.account_combo.current(0)
        dialog.account_combo.event_generate("<<ComboboxSelected>>")
        tk_root.update()
        calls_before = len(saved_calls)
        delete_selected_account(dialog, app)  # _confirm_override=False -> cancelled
        assert len(saved_calls) == calls_before
        app._confirm_override = True
        delete_selected_account(dialog, app)  # 2 -> 1
        assert len(saved_calls[-1]["accounts"]) == 1
        assert str(dialog.delete_account_button.cget("state")) == "normal"
        delete_selected_account(dialog, app)  # 1 -> 0 (last account!)
        assert saved_calls[-1]["accounts"] == ()

        # 7. Close before deferred account-switch callback must not raise KeyError
        storage.save_settings(Settings(provider="volcengine", region="cn-beijing", accounts=(acct1, acct2)))
        dialog._plan_accounts = [acct1, acct2]
        build_account_page(dialog, selected_id="volc_1", creating_new=False)
        dialog.account_combo.current(1)
        dialog.account_combo.event_generate("<<ComboboxSelected>>")
        dialog.close(commit=False)
        tk_root.update()
        build_account_page(dialog, selected_id="volc_2", creating_new=False)
    finally:
        gate.set()
        if dialog.window is not None:
            dialog.close(commit=False)


def test_history_keeps_selected_plan_across_render_and_assign_legacy_region(
    tk_root: tk.Tk, tmp_path,
) -> None:
    storage = Storage(tmp_path)
    multi = _make_multi_state(2)
    t1, t2 = multi.items
    t2_with_legacy = MonitorViewState(
        status="ok",
        provider=t2.provider,
        region=t2.region,
        account_id=t2.account_id,
        target_id=t2.target_id,
        account_label=t2.account_label,
        snapshot=t2.snapshot,
        history=t2.history,
        revision=5,
        unassigned_history=3,
    )
    multi = MultiPlanViewState(
        items=(t1, t2_with_legacy),
        accounts=multi.accounts,
        active_target_id=t1.target_id,
        revision=5,
    )
    assigned: list[tuple] = []

    class _LegacyMonitor:
        def assign_legacy_history(self, region, revision, *, target_id=None):
            assigned.append((region, revision, target_id))

    app = SimpleNamespace(
        root=tk_root,
        storage=storage,
        monitor=_LegacyMonitor(),
        colors=dict(LIGHT.colors),
        theme=LIGHT,
        font_family="Microsoft YaHei UI",
        px=lambda v: v,
        view_mode="plan",
        _multi_state=multi,
        _metered_state=SimpleNamespace(accounts=()),
        theme_ctrl=SimpleNamespace(_apply_icon=lambda w: None),
        popup_ctrl=SimpleNamespace(_quota_action=lambda: None, _show_main_view=lambda *_a, **_kw: None),
        history=None,
    )
    win = HistoryWindow(app)
    host = tk.Frame(tk_root)
    host.pack()
    win.open(t1, container=host, host_window=tk_root)
    try:
        # User selects target 2
        win.plan_account_selector.current(1)
        win.plan_account_selector.event_generate("<<ComboboxSelected>>")
        tk_root.update_idletasks()
        assert win.selected_plan_target_id == t2_with_legacy.target_id
        assert win.state.target_id == t2_with_legacy.target_id

        # Refresh ticks with active target 1 -> HistoryWindow MUST stay on target 2
        t2_updated = MonitorViewState(
            status="ok",
            provider=t2.provider,
            region=t2.region,
            account_id=t2.account_id,
            target_id=t2.target_id,
            account_label=t2.account_label,
            snapshot=t2.snapshot,
            history=t2.history,
            revision=6,
            unassigned_history=3,
        )
        updated_multi = MultiPlanViewState(
            items=(t1, t2_updated),
            accounts=multi.accounts,
            active_target_id=t1.target_id,
            revision=6,
        )
        win.set_multi_state(updated_multi)
        win.render(t1)
        assert win.state.target_id == t2_updated.target_id
        assert win.state.revision == 6

        # 0-arg _assign_legacy_region works and forwards target_id
        before_children = set(tk_root.winfo_children())
        win._assign_legacy_region()
        tk_root.update_idletasks()
        dialogs = [w for w in tk_root.winfo_children() if w not in before_children and isinstance(w, tk.Toplevel)]
        assert len(dialogs) == 1
        confirm_btn = next(
            c for f in dialogs[0].winfo_children() for sub in f.winfo_children()
            for c in (sub.winfo_children() or [sub])
            if isinstance(c, tk.Widget) and getattr(c, "cget", None) and c.winfo_class() == "TButton"
            and c.cget("text") == "确认归入"
        )
        confirm_btn.invoke()
        tk_root.update_idletasks()
        assert assigned == [(t2_updated.region, 6, t2_updated.target_id)]

        # Removing target 2 falls back to active target 1
        shrunk = MultiPlanViewState(items=(t1,), accounts=multi.accounts[:1], active_target_id=t1.target_id, revision=7)
        win.set_multi_state(shrunk)
        win.render(t1)
        assert win.selected_plan_target_id is None
        assert win.state.target_id == t1.target_id
    finally:
        win.close(return_to_overview=False)
        host.destroy()


def test_desktop_widget_stacked_height_restore_agent_sync_and_multi_refreshing(
    tk_root: tk.Tk, tmp_path,
) -> None:
    storage = Storage(tmp_path)
    storage.save_widget_preferences(WidgetPreferences(visible=True, topmost=False))
    multi = _make_multi_state(3)
    widget = DesktopWidget(
        tk_root,
        storage,
        on_open=lambda: None,
        on_refresh=lambda: None,
        on_settings=lambda: None,
        on_exit=lambda: None,
        on_preferences_changed=lambda: None,
        colors=LIGHT.colors,
        font_family="Microsoft YaHei UI",
        card_plan_mode="single",
    )
    try:
        widget.set_multi_plan_state(multi, "single", redraw=True)
        tk_root.update_idletasks()
        single_h = widget._size[1]
        assert single_h > 1

        # Expand single -> stacked
        widget.set_card_plan_mode("stacked")
        tk_root.update_idletasks()
        stacked_h = widget._size[1]
        assert stacked_h > single_h
        assert getattr(widget, "_single_card_height", None) == single_h

        # Adding active agent strip in stacked mode expands min height
        snap = AgentActivitySnapshot(
            sessions=(AgentSession(session_key="s1", agent_id="codex", source="hook", label="Codex", phase="running"),),
        )
        widget.set_agent_activity(snap, show_on_card=True)
        tk_root.update_idletasks()
        assert widget._size[1] >= stacked_h

        # Switch stacked -> single restores single height cleanly
        widget.set_card_plan_mode("single")
        tk_root.update_idletasks()
        assert widget._size[1] == single_h

        # Stacked mode uses multi_state.is_refreshing for reveal/spinner even when active is idle
        idle_active = MonitorViewState(
            status="ok", provider="volcengine", account_id="acct_0", target_id="acct_0:agent_plan",
            snapshot=_make_snapshot(), is_refreshing=False,
        )
        busy_other = MonitorViewState(
            status="ok", provider="bailian", account_id="acct_1", target_id="acct_1:token_plan",
            snapshot=_make_snapshot("bailian", "token_plan"), is_refreshing=True,
        )
        busy_multi = MultiPlanViewState(
            items=(idle_active, busy_other), active_target_id=idle_active.target_id, is_refreshing=True,
        )
        widget.set_multi_plan_state(busy_multi, "stacked", redraw=False)
        widget.render(idle_active)
        assert card_is_refreshing(widget) is True
        assert card_is_refreshing(widget.card) is True
        assert widget.card._refresh_reveal_factor() == 1.0
    finally:
        widget.close()


def test_monitor_ui_unconfigured_active_refresh_startup_theme_mode_and_tray_fallback(
    tk_root: tk.Tk, tmp_path, monkeypatch,
) -> None:
    monkeypatch.setattr("token_plan_monitor.ui_tk.ui.tk.Tk", lambda: tk_root)
    monkeypatch.setattr(tk_root, "destroy", lambda: None)
    storage = Storage(tmp_path, keyring_backend=_MemKeyring())
    unconf = MonitorViewState(status="unconfigured", provider="volcengine", account_id="a1", target_id="a1")
    ok_item = MonitorViewState(
        status="ok", provider="bailian", account_id="a2", target_id="a2:token_plan",
        snapshot=_make_snapshot("bailian", "token_plan"),
    )
    multi = MultiPlanViewState(items=(unconf, ok_item), active_target_id="a1", overview_mode="all")
    monitor = MagicMock()
    monitor.get_state.return_value = unconf
    monitor.get_multi_state.return_value = multi
    agent_monitor = MagicMock()
    agent_monitor.get_snapshot.return_value = AgentActivitySnapshot()
    metered_monitor = MagicMock()
    metered_monitor.get_state.return_value = SimpleNamespace(accounts=())

    app = MonitorUI(monitor, storage, agent_monitor=agent_monitor, metered_monitor=metered_monitor)
    try:
        app._create_popup()
        app._render_multi_state(multi)

        # Startup check: NOT auto-opening settings when another plan is configured or metered exists
        assert app._should_auto_open_settings_on_startup() is False
        app._multi_state = MultiPlanViewState(items=(unconf,), active_target_id="a1")
        app._state = unconf
        assert app._should_auto_open_settings_on_startup() is True
        app._metered_state = SimpleNamespace(accounts=(object(),))
        assert app._should_auto_open_settings_on_startup() is False
        app._metered_state = SimpleNamespace(accounts=())
        app._render_multi_state(multi)

        # _quota_action in 'all' mode refreshes even when active item is unconfigured
        app.popup_ctrl._quota_action()
        monitor.request_refresh.assert_called_once()

        # Switching 'all' -> 'single' clears hidden all_plans_frame children (no zombie PulseDrivers)
        assert len(app.all_plans_frame.winfo_children()) > 0
        app.set_overview_plan_mode("single")
        assert len(app.all_plans_frame.winfo_children()) == 0
        assert app._all_plan_cards == []

        # Theme mode switch keeping same resolved theme still updates theme_button mode
        app.theme_mode = "system"
        app.theme_ctrl._set_theme(app.theme.name, persist=False)
        assert app.theme_button.mode == app.theme.name

        # Tray plan menu items include multi-plan entries when has_multiple
        from token_plan_monitor.ui_tk.popup_menu import MenuAction
        from token_plan_monitor.ui_tk.popup_plans import build_plan_menu_items
        plan_items = build_plan_menu_items(
            app.tray_ctrl._current_multi_state(),
            on_select_plan=None,
            card_plan_mode="single",
            on_toggle_card_mode=None,
        )
        assert any(isinstance(it, MenuAction) for it in plan_items)
    finally:
        app.shutdown()


def test_duplicate_label_combobox_disambiguation_across_surfaces(tk_root: tk.Tk, tmp_path) -> None:
    # Pure helper: unique titles untouched; duplicates disambiguated via hint or #n with collision avoidance
    assert disambiguate_titles(["A", "B"], ["h1", "h2"]) == ["A", "B"]
    assert disambiguate_titles(["方舟", "方舟"], ["acct_1", "acct_2"]) == ["方舟 (acct_1)", "方舟 (acct_2)"]
    assert disambiguate_titles(["方舟", "方舟"], ["same", "same"]) == ["方舟 #1", "方舟 #2"]
    colliding = disambiguate_titles(["方舟", "方舟", "方舟 (acct_1)"], ["acct_1", "acct_2", "acct_3"])
    assert len(set(colliding)) == 3

    # 1) settings_account_page._sync_account_combo with duplicate unlabeled Volcengine accounts
    storage = Storage(tmp_path, keyring_backend=_MemKeyring())
    accts = (
        PlanAccountConfig(account_id="acct_a", provider="volcengine", label="", region="cn-beijing"),
        PlanAccountConfig(account_id="acct_b", provider="volcengine", label="", region="cn-beijing"),
    )
    storage.save_settings(Settings(accounts=accts, active_target_id="acct_a"))
    multi_dup = MultiPlanViewState(
        items=tuple(
            MonitorViewState(
                status="ok", provider="volcengine", account_id=a.account_id,
                target_id=f"{a.account_id}:agent_plan", snapshot=_make_snapshot("volcengine", "agent_plan"),
            )
            for a in accts
        ),
        accounts=accts,
        active_target_id="acct_a:agent_plan",
    )
    app_stub = SimpleNamespace(
        root=tk_root,
        storage=storage,
        monitor=SimpleNamespace(get_state=lambda: multi_dup.items[0], get_multi_state=lambda: multi_dup),
        colors=dict(LIGHT.colors),
        font_family="Microsoft YaHei UI",
        theme=LIGHT,
        theme_mode="light",
        quota_style="default",
        card_plan_mode="single",
        _multi_state=multi_dup,
        px=lambda n: n,
        theme_ctrl=SimpleNamespace(_set_theme=lambda mode, persist=False: None, _set_quota_style=lambda style, persist=False: None, _apply_icon=lambda w: None),
        popup_ctrl=SimpleNamespace(_quota_action=lambda: None, _show_main_view=lambda *_a, **_kw: None),
        set_card_plan_mode=lambda mode, persist=True: None,
        _applying_claude=False,
        popup=None,
        settings_window=None,
        settings_body=None,
        _settings_dialog=None,
        show_popup=lambda: None,
    )
    dlg = SettingsDialog(app_stub)
    try:
        dlg.open("account")
        tk_root.update_idletasks()
        vals = list(dlg.account_combo["values"])
        assert len(vals) == 2 and len(set(vals)) == 2
        dlg.account_combo.current(1)
        assert dlg.account_combo.current() == 1
    finally:
        dlg.close(commit=False, return_to_overview=False)

    # 2) render_plan_switcher (>4 duplicate-label items) combobox selects distinct indices
    dup5 = tuple(
        MonitorViewState(
            status="ok", provider="volcengine", account_id=f"dup_{i}",
            target_id=f"dup_{i}:agent_plan", snapshot=_make_snapshot("volcengine", "agent_plan"),
        )
        for i in range(5)
    )
    multi5 = MultiPlanViewState(items=dup5, active_target_id="dup_3:agent_plan", overview_mode="all")
    content = tk.Frame(tk_root)
    switcher_f = tk.Frame(content)
    sw_app = SimpleNamespace(
        colors=dict(LIGHT.colors), font_family="Microsoft YaHei UI", theme=LIGHT,
        content_frame=content, plan_switcher_frame=switcher_f, px=lambda n: n,
    )
    render_plan_switcher(sw_app, multi5, "all", lambda _m: None, lambda _t: None)
    sw_vals = list(sw_app.plan_switcher_combo["values"])
    assert len(sw_vals) == 5 and len(set(sw_vals)) == 5
    assert sw_app.plan_switcher_combo.current() == 3
    content.destroy()

    # 3) sync_history_plan_account_selector disambiguates identical titles
    h_frame = tk.Frame(tk_root)
    sel = ttk.Combobox(h_frame, state="readonly")
    win_stub = SimpleNamespace(plan_account_selector=sel, state=dup5[2], px=lambda n: n)
    assert sync_history_plan_account_selector(win_stub, multi5) is True
    h_vals = list(sel["values"])
    assert len(h_vals) == 5 and len(set(h_vals)) == 5
    assert sel.current() == 2
    h_frame.destroy()


def test_quota_alert_dedup_key_preserves_distinct_targets_and_providers(tk_root: tk.Tk) -> None:
    import queue
    import threading

    state = _make_multi_state(1).items[0]
    host = SimpleNamespace(
        root=tk_root, _state=state, _display=quota_display(state),
        _alert_lock=threading.Lock(), _pending_alerts=[], _events=queue.Queue(),
    )
    ctrl = TrayController(host)
    ev1 = AlertEvent("low_quota", "five_hour", "volcengine", 8.0, 10, target_id="acct_1:agent_plan")
    ev2 = AlertEvent("low_quota", "five_hour", "volcengine", 7.0, 10, target_id="acct_2:agent_plan")
    ev1_dup = AlertEvent("low_quota", "five_hour", "volcengine", 5.0, 10, target_id="acct_1:agent_plan")
    ctrl._notify_alert(ev1)
    ctrl._notify_alert(ev2)
    assert len(host._pending_alerts) == 2
    ctrl._notify_alert(ev1_dup)
    assert len(host._pending_alerts) == 2
    assert host._pending_alerts[-1] is ev1_dup
    assert TrayController._alert_dedup_key(ev1) != TrayController._alert_dedup_key(ev2)
    ev_prov_a = AlertEvent("low_quota", "five_hour", "volcengine", 8.0, 10)
    ev_prov_b = AlertEvent("low_quota", "five_hour", "bailian", 8.0, 10)
    assert TrayController._alert_dedup_key(ev_prov_a) != TrayController._alert_dedup_key(ev_prov_b)


def test_save_interrupting_inflight_test_resets_test_account_button(tk_root: tk.Tk, tmp_path) -> None:
    import threading

    storage = Storage(tmp_path, keyring_backend=_MemKeyring())
    acct = PlanAccountConfig(account_id="acct_1", provider="volcengine", label="主账号", region="cn-beijing")
    storage.save_settings(Settings(accounts=(acct,), active_target_id="acct_1"))
    storage.save_credentials(Credentials("AK1", "SK1"), "volcengine", account_id="acct_1")
    unblock = threading.Event()
    started = threading.Event()

    class _SlowTestMonitor:
        def get_state(self):
            return MonitorViewState(status="ok", provider="volcengine", account_id="acct_1", target_id="acct_1")

        def get_multi_state(self):
            return MultiPlanViewState(items=(self.get_state(),), accounts=(acct,), active_target_id="acct_1")

        def test_plan_account(self, _cfg, _creds):
            started.set()
            unblock.wait(timeout=3)
            return [_make_snapshot()]

        def save_accounts(self, *_args, **_kwargs):
            raise QueryError("模拟磁盘写入失败")

    app_stub = SimpleNamespace(
        root=tk_root, storage=storage, monitor=_SlowTestMonitor(),
        colors=dict(LIGHT.colors), font_family="Microsoft YaHei UI",
        theme=LIGHT, theme_mode="light", quota_style="default", card_plan_mode="single",
        _multi_state=None, px=lambda n: n,
        theme_ctrl=SimpleNamespace(_set_theme=lambda mode, persist=False: None, _set_quota_style=lambda style, persist=False: None, _apply_icon=lambda w: None),
        popup_ctrl=SimpleNamespace(_quota_action=lambda: None, _show_main_view=lambda *_a, **_kw: None),
        set_card_plan_mode=lambda mode, persist=True: None,
        _applying_claude=False,
        popup=None,
        settings_window=None,
        settings_body=None,
        _settings_dialog=None,
        show_popup=lambda: None,
    )
    dlg = SettingsDialog(app_stub)
    try:
        dlg.open("account")
        tk_root.update_idletasks()
        run_test_account_connection(dlg, app_stub)
        assert started.wait(timeout=2)
        assert str(dlg.test_account_button.cget("text")) == "测试中…"
        assert str(dlg.test_account_button.cget("state")) == "disabled"

        # Save interrupts the in-flight test and fails with QueryError: button must recover cleanly!
        save_account_page(dlg, app_stub)
        assert str(dlg.test_account_button.cget("text")) == "测试连接"
        assert str(dlg.test_account_button.cget("state")) == "normal"
    finally:
        unblock.set()
        dlg.close(commit=False, return_to_overview=False)


def test_stacked_card_active_row_measured_with_title_font_and_hover_fallback(tk_root: tk.Tk, tmp_path) -> None:
    multi = _make_multi_state(2)
    card = QuotaCard(tk_root, LIGHT.colors, "Microsoft YaHei UI")
    card.configure(width=280, height=160)
    card.pack()
    tk_root.update_idletasks()

    seen_fonts: list[tuple[str, object]] = []
    orig_fit = card._fit_title

    def _spy_fit(text: str, max_w: float, font: object) -> str:
        seen_fonts.append((text, font))
        return orig_fit(text, max_w, font)

    card._fit_title = _spy_fit  # type: ignore[method-assign]
    card.render(multi.active_state, quota_display(multi.active_state), multi_state=multi, card_plan_mode="stacked")
    row_calls = [(t, f) for t, f in seen_fonts if t != "全部套餐"]
    assert len(row_calls) == 2
    assert row_calls[0][1] is card.title_font
    assert row_calls[1][1] is card.label_font
    card.destroy()

    # DesktopWidget._sync_button_hover fallback resets plan_nav_hovered and plan_row_hovered
    storage = Storage(tmp_path)
    storage.save_widget_preferences(WidgetPreferences(visible=True, topmost=False))
    widget = DesktopWidget(
        tk_root, storage,
        on_open=lambda: None, on_refresh=lambda: None, on_settings=lambda: None,
        on_exit=lambda: None, on_preferences_changed=lambda: None,
        colors=LIGHT.colors, font_family="Microsoft YaHei UI", card_plan_mode="stacked",
    )
    try:
        widget.set_multi_plan_state(multi, "stacked", redraw=True)
        widget.card.set_plan_nav_hovered(1)
        widget.card.set_plan_row_hovered(multi.items[0].target_id)
        widget._sync_button_hover(SimpleNamespace(widget=None))
        assert widget.card._plan_nav_hovered == 0
        assert widget.card._plan_row_hovered is None
    finally:
        widget.close()


def test_plan_actions_query_error_card_mode_var_sync_and_primary_menu_action(tk_root: tk.Tk, tmp_path) -> None:
    storage = Storage(tmp_path)
    mode_var = tk.StringVar(tk_root, "single")
    shown_errors: list[str] = []
    tray_updates = 0
    widget_modes: list[str] = []

    def _inc_tray() -> None:
        nonlocal tray_updates
        tray_updates += 1

    app_stub = SimpleNamespace(
        card_plan_mode="single",
        theme_mode="light",
        quota_style="default",
        storage=SimpleNamespace(save_appearance=MagicMock(side_effect=QueryError("磁盘只读"))),
        _settings_dialog=SimpleNamespace(card_plan_mode_var=mode_var, show_form_message=shown_errors.append),
        desktop_widget=SimpleNamespace(set_card_plan_mode=widget_modes.append),
        tray_ctrl=SimpleNamespace(_update_tray_menu=_inc_tray),
    )
    # QueryError during save_appearance must NOT mutate card_plan_mode or card_plan_mode_var
    set_card_plan_mode_action(app_stub, "stacked", persist=True)
    assert app_stub.card_plan_mode == "single"
    assert mode_var.get() == "single"
    assert widget_modes == []
    assert tray_updates == 0
    assert shown_errors == ["磁盘只读"]

    # Successful persistence updates card_plan_mode AND syncs open _settings_dialog.card_plan_mode_var
    app_stub.storage = storage
    set_card_plan_mode_action(app_stub, "stacked", persist=True)
    assert app_stub.card_plan_mode == "stacked"
    assert mode_var.get() == "stacked"
    assert widget_modes == ["stacked"]
    assert tray_updates == 1

    # select_plan_target_action & set_overview_plan_mode_action absorb QueryError cleanly
    multi = _make_multi_state(2, overview_mode="all")
    fail_mon = SimpleNamespace(
        set_active_target=MagicMock(side_effect=QueryError("无法写入")),
        set_overview_mode=MagicMock(side_effect=QueryError("无法写入")),
    )
    nav_app = SimpleNamespace(
        monitor=fail_mon, _multi_state=multi, _overview_mode="all",
        _render_multi_state=MagicMock(), _render_popup=MagicMock(),
    )
    select_plan_target_action(nav_app, multi.items[1].target_id, switch_overview_to_single=True)
    assert nav_app._overview_mode == "all"
    nav_app._render_multi_state.assert_not_called()
    set_overview_plan_mode_action(nav_app, "single")
    assert nav_app._overview_mode == "all"
    nav_app._render_popup.assert_not_called()

    # Tray & desktop widget primary action labeled "立即刷新" when overview_mode=="all" and active is unconfigured
    unconf = MonitorViewState(status="unconfigured", provider="volcengine", account_id="a1", target_id="a1")
    ok_item = MonitorViewState(
        status="ok", provider="bailian", account_id="a2", target_id="a2:token_plan",
        snapshot=_make_snapshot("bailian", "token_plan"),
    )
    mixed_multi = MultiPlanViewState(items=(unconf, ok_item), active_target_id="a1", overview_mode="all")
    tray_host = SimpleNamespace(
        root=tk_root, colors=dict(LIGHT.colors), font_family="Microsoft YaHei UI",
        _state=unconf, _display=quota_display(unconf), _multi_state=mixed_multi, _overview_mode="all",
        _metered_state=None, _agent_snapshot=None, agent_preferences=AgentPreferences(enabled=False),
        desktop_widget=None, icon=None, _tray_ready=True, _tray_icons={}, _icon_key=None, _menu_key=None,
        _closing=False, card_plan_mode="single",
        show_popup=lambda: None, open_metered_details=lambda: None, open_history=lambda: None,
        open_settings=lambda page=None: None, popup_ctrl=SimpleNamespace(_quota_action=lambda: None), shutdown=lambda: None,
        select_plan_target=lambda tid: None, set_card_plan_mode=lambda mode: None,
        _events=SimpleNamespace(put=lambda _x: None),
    )
    ctrl = TrayController(tray_host)
    assert ctrl._primary_quota_action(mixed_multi) == ("立即刷新", "refresh", True)

    refreshed = []
    widget_stub = SimpleNamespace(
        _display=quota_display(unconf), _multi_state=mixed_multi, _card_plan_mode="stacked",
        _metered_state=None, _view_mode="plan", topmost=True,
        on_open=lambda: None, on_refresh=lambda: refreshed.append(True),
        on_settings=lambda: None, on_exit=lambda: None, toggle_topmost=lambda: None,
        set_visible=lambda _v: None, _quota_action=lambda: None,
    )
    w_items = build_desktop_widget_menu_items(widget_stub)
    primary_refresh = [it for it in w_items if isinstance(it, MenuAction) and it.label == "立即刷新"]
    assert len(primary_refresh) == 1 and primary_refresh[0].icon == "refresh"
    primary_refresh[0].command()
    assert refreshed == [True]


def test_value_animator_does_not_restart_same_target_and_plan_switcher_preserves_select(tk_root: tk.Tk) -> None:
    from token_plan_monitor.ui_tk import motion as motion_tk
    from token_plan_monitor.ui_tk.popup_plans import render_plan_switcher
    from token_plan_monitor.ui_tk.tk_select import FluentSelect

    motion_tk.set_reduced_motion_override(False)
    try:
        anim = motion_tk.ValueAnimator(tk_root, lambda _v: None, duration_ms=260, initial=0.0)
        anim.animate_to(1.0)
        started_at = anim._started_at
        after_id = anim._after_id
        assert anim.is_running
        anim.animate_to(1.0)
        assert anim._started_at == started_at
        assert anim._after_id == after_id
        anim.stop()
    finally:
        motion_tk.set_reduced_motion_override(None)

    # >4 plans switcher must not destroy/recreate FluentSelect on all <-> single toggle
    host = tk.Frame(tk_root)
    host.pack()
    try:
        multi = _make_multi_state(5, overview_mode="single")
        app = SimpleNamespace(
            plan_switcher_frame=host,
            content_frame=None,
            colors=dict(LIGHT.colors),
            font_family="Microsoft YaHei UI",
            theme=LIGHT,
            px=lambda v: v,
        )
        assert render_plan_switcher(app, multi, "single", lambda _m: None, lambda _t: None) is True
        combo_before = app.plan_switcher_combo
        assert isinstance(combo_before, FluentSelect)
        assert render_plan_switcher(app, multi, "all", lambda _m: None, lambda _t: None) is True
        assert app.plan_switcher_combo is combo_before
        assert combo_before.winfo_exists()
        assert str(app.plan_switcher_all_btn.cget("style")) == "ToggleActive.TButton"
    finally:
        host.destroy()


def test_settings_agents_save_button_label_is_agent_specific() -> None:
    from token_plan_monitor.ui_tk.settings_view import SettingsDialog

    class _SaveButton:
        def __init__(self) -> None:
            self.options: dict = {}

        def configure(self, **kwargs) -> None:
            self.options.update(kwargs)

    for page, expected in (
        ("agents", "保存 Agent 配置"),
        ("preferences", "保存偏好"),
        ("metered", "保存按量配置"),
        ("account", "保存并查询"),
    ):
        dialog = SimpleNamespace(page=page, account_query=None, save_button=_SaveButton())
        SettingsDialog._update_save_button(dialog)
        assert dialog.save_button.options["text"] == expected
        assert dialog.save_button.options["state"] == "normal"


def test_multi_state_render_sig_and_overview_mode_switch_catches_newer_revision() -> None:
    from dataclasses import replace

    from token_plan_monitor.ui_tk.popup_plans import multi_state_render_sig, set_overview_plan_mode_action

    m1 = _make_multi_state(2, overview_mode="single")
    m1_thresh = replace(m1, items=(replace(m1.items[0], alert_threshold_percent=25), m1.items[1]))
    assert multi_state_render_sig(m1) != multi_state_render_sig(m1_thresh)

    # When monitor returns a newer revision during overview mode toggle, full _render_multi_state runs
    m2 = replace(_make_multi_state(2, overview_mode="all"), revision=m1.revision + 1)
    rendered_multi: list[MultiPlanViewState] = []

    class _FakeMonitor:
        def switch_plan_view(self, target_id=None, *, overview_mode=None, persist_async=True):
            return m2

    app = SimpleNamespace(
        monitor=_FakeMonitor(),
        _overview_mode="single",
        _multi_state=m1,
        _render_multi_state=rendered_multi.append,
        _render_popup=lambda: None,
    )
    set_overview_plan_mode_action(app, "all")
    assert rendered_multi == [m2]
