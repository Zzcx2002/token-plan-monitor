"""Real-PyObjC and pure-Python unit tests for macOS Stage A audit fixes & parity."""
from __future__ import annotations

import ast
import dataclasses
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="Real macOS PyObjC test suite")


def _ensure_nsapp():
    import AppKit as A

    return A.NSApplication.sharedApplication()


def test_notification_delegate_objc_block_signatures():
    from token_plan_monitor.macos.notifications import _NotificationDelegate

    inst = _NotificationDelegate.alloc().initWithOwner_(None)
    assert inst is not None
    for sel_py, sel_objc in (
        (
            "userNotificationCenter_didReceiveNotificationResponse_withCompletionHandler_",
            b"userNotificationCenter:didReceiveNotificationResponse:withCompletionHandler:",
        ),
        (
            "userNotificationCenter_willPresentNotification_withCompletionHandler_",
            b"userNotificationCenter:willPresentNotification:withCompletionHandler:",
        ),
    ):
        method = getattr(_NotificationDelegate, sel_py)
        assert method.signature == b"v@:@@@?"
        objc_sig = inst.methodSignatureForSelector_(sel_objc)
        assert objc_sig is not None
        assert objc_sig.methodReturnType() == b"v"
        assert [objc_sig.getArgumentTypeAtIndex_(i) for i in range(objc_sig.numberOfArguments())] == [
            b"@", b":", b"@", b"@", b"@?",
        ]


def test_monitor_ui_claude_controller_fallback_does_not_pass_unbound_self():
    from token_plan_monitor.macos.claude_settings import ClaudeSettingsController

    stub = SimpleNamespace(
        _applying_claude=True,
        _catalog_inflight={"bailian"},
        claude_provider="bailian",
    )
    ctrl = ClaudeSettingsController(stub)
    assert ctrl.apply_claude_config() is None
    assert ctrl._maybe_auto_fetch("bailian") is None
    assert ctrl.refresh_models() is None


def test_card_hover_preview_data_placement_and_real_panel(tmp_path):
    import AppKit as A

    from token_plan_monitor.core.models import MonitorViewState, QuotaWindow, UsageSnapshot
    from token_plan_monitor.core.presentation import quota_display
    from token_plan_monitor.macos.card_hover import (
        CardHoverPreviewPanel,
        build_card_hover_preview_data,
        compute_hover_preview_frame,
    )
    from token_plan_monitor.metered.models import (
        MeteredAccountConfig,
        MeteredAccountState,
        MeteredViewState,
    )

    _ensure_nsapp()
    now = datetime.now(UTC)
    snap = UsageSnapshot(
        plan_type="coding_plan",
        plan_name="Coding Plan",
        windows=(QuotaWindow(kind="five_hour", used_percent=25.0, reset_at=now + timedelta(hours=2)),),
        queried_at=now,
    )
    state = MonitorViewState(provider="volcengine", status="ok", snapshot=snap)
    ui = SimpleNamespace(
        view_mode="plan",
        state=state,
        display=quota_display(state, now),
        multi_state=SimpleNamespace(has_multiple=False),
        agent_snapshot=None,
        metered_state=MeteredViewState(
            accounts=(
                MeteredAccountState(
                    config=MeteredAccountConfig(account_id="a1", provider="deepseek", label="DeepSeek", enabled=True),
                ),
            ),
        ),
    )
    plan_data = build_card_hover_preview_data(ui)
    assert plan_data.rows and "75.0%" in plan_data.rows[0][1]

    ui.view_mode = "metered"
    m_data = build_card_hover_preview_data(ui)
    assert m_data.title and len(m_data.rows) >= 1

    # Screen placement: places above when room exists, flips below when near top
    above = compute_hover_preview_frame((200.0, 200.0, 320.0, 120.0), (280.0, 100.0), (0.0, 0.0, 1440.0, 900.0))
    assert above[1] == 328.0
    below = compute_hover_preview_frame((200.0, 790.0, 320.0, 100.0), (280.0, 100.0), (0.0, 0.0, 1440.0, 900.0))
    assert below[1] == 682.0
    clamped = compute_hover_preview_frame((0.0, 200.0, 100.0, 100.0), (280.0, 100.0), (0.0, 0.0, 1440.0, 900.0))
    assert clamped[0] >= 8.0

    # Real NSPanel lifecycle
    card = A.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        A.NSMakeRect(200.0, 200.0, 320.0, 120.0),
        A.NSWindowStyleMaskBorderless,
        A.NSBackingStoreBuffered,
        False,
    )
    ui.card = card
    ui._live_ui = False
    card.orderFrontRegardless()
    panel = CardHoverPreviewPanel()
    panel.show_for_card(ui)
    assert panel._panel is not None and panel._panel.isVisible()
    panel.hide(animate=False)
    assert not panel._panel.isVisible()
    panel.teardown()
    card.orderOut_(None)


def test_sortable_table_comparators_and_copyable_table_view():
    import AppKit as A
    import Foundation as F

    from token_plan_monitor.core.history_chart import ChartSample
    from token_plan_monitor.macos.chart import HistoryTableDataSource, parse_sort_key
    from token_plan_monitor.macos.history_window import CopyableTableView
    from token_plan_monitor.macos.metered_views import MeteredTableDataSource

    _ensure_nsapp()
    assert parse_sort_key("1.5K") < parse_sort_key("2.0M")
    assert parse_sort_key("¥12.34") < parse_sort_key("¥100.00")
    assert parse_sort_key("9.5%") < parse_sort_key("45.0%")
    assert parse_sort_key("—")[0] == 2

    now = datetime.now(UTC)
    entries = [
        ChartSample(queried_at=now - timedelta(minutes=10), used_percent=20.0, quota=None, used=None, reset_at=None),
        ChartSample(queried_at=now - timedelta(minutes=5), used_percent=80.0, quota=None, used=None, reset_at=None),
        ChartSample(queried_at=now, used_percent=50.0, quota=None, used=None, reset_at=None),
    ]
    ds = HistoryTableDataSource.alloc().initWithRows_columns_(entries, ("time", "remaining", "percent"))

    table = CopyableTableView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 320, 120))
    for key, title in (("time", "时间"), ("remaining", "剩余"), ("percent", "已用")):
        col = A.NSTableColumn.alloc().initWithIdentifier_(key)
        col.setTitle_(title)
        col.setSortDescriptorPrototype_(F.NSSortDescriptor.sortDescriptorWithKey_ascending_(key, True))
        table.addTableColumn_(col)
    table.setDataSource_(ds)
    table.setAllowsMultipleSelection_(True)

    # Sort by remaining ascending -> 20% remaining (80% used) first
    table.setSortDescriptors_([F.NSSortDescriptor.sortDescriptorWithKey_ascending_("remaining", True)])
    assert ds._rows[0].used_percent == 80.0

    # Copy selected rows as TSV
    idxs = F.NSMutableIndexSet.indexSetWithIndex_(0)
    idxs.addIndex_(1)
    table.selectRowIndexes_byExtendingSelection_(idxs, False)
    tsv = table.selected_tsv()
    assert len(tsv.splitlines()) == 2
    assert "\t" in tsv
    table.copy_(None)
    pb_text = A.NSPasteboard.generalPasteboard().stringForType_(A.NSPasteboardTypeString)
    assert pb_text == tsv

    # MeteredTableDataSource sorting
    m_rows = [
        SimpleNamespace(bucket_label="05-01", source_label="Proxy", cost_text="¥12.50", tokens_text="1.5K", cache_text="10%"),
        SimpleNamespace(bucket_label="05-02", source_label="Proxy", cost_text="¥2.10", tokens_text="2.0M", cache_text="50%"),
    ]
    mds = MeteredTableDataSource.alloc().initWithRows_(m_rows)
    mtable = CopyableTableView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 320, 120))
    for key in ("bucket", "source", "cost", "tokens", "cache"):
        col = A.NSTableColumn.alloc().initWithIdentifier_(key)
        col.setSortDescriptorPrototype_(F.NSSortDescriptor.sortDescriptorWithKey_ascending_(key, True))
        mtable.addTableColumn_(col)
    mtable.setDataSource_(mds)
    mtable.setSortDescriptors_([F.NSSortDescriptor.sortDescriptorWithKey_ascending_("tokens", False)])
    assert mds.rows[0].tokens_text == "2.0M"


def test_history_daily_buckets_export_fallback(monkeypatch, tmp_path):
    import AppKit as A

    from token_plan_monitor.macos.history_window import HistoryWindowController
    from token_plan_monitor.metered.models import MeteredAccountConfig, MeteredAccountState, MeteredViewState

    _ensure_nsapp()
    fake_bucket = SimpleNamespace(date="2026-12-15", account_id="acct1", cost=Decimal("5.0"))
    ui = SimpleNamespace(
        view_mode="metered",
        history_range="7d",
        history_end=datetime.now(UTC),
        metered_history_account=None,
        metered_history_currency="CNY",
        metered_state=MeteredViewState(
            accounts=(MeteredAccountState(config=MeteredAccountConfig(account_id="acct1", provider="deepseek", label="DeepSeek", currency="CNY")),),
            events=(),
            daily_buckets=(fake_bucket,),
        ),
        history_export_csv_button=A.NSButton.alloc().initWithFrame_(A.NSMakeRect(0, 0, 80, 24)),
        history_export_json_button=A.NSButton.alloc().initWithFrame_(A.NSMakeRect(0, 0, 80, 24)),
    )
    monkeypatch.setattr(
        "token_plan_monitor.macos.history_window.core_export.filter_metered_daily_buckets",
        lambda buckets, range_days, account_id=None, now=None: list(buckets),
        raising=False,
    )
    monkeypatch.setattr(
        "token_plan_monitor.macos.history_window.core_export.export_metered_daily_buckets_csv",
        lambda buckets, currency_code="USD": f"date,currency\n2026-12-15,{currency_code}\n",
        raising=False,
    )
    ctrl = HistoryWindowController(ui)
    assert ctrl._update_export_buttons() is True
    assert ui.history_export_csv_button.isEnabled()

    out_csv = tmp_path / "buckets.csv"
    fake_panel = SimpleNamespace(
        setNameFieldStringValue_=lambda _v: None,
        setAllowedFileTypes_=lambda _v: None,
        runModal=lambda: getattr(A, "NSModalResponseOK", 1),
        URL=lambda: SimpleNamespace(path=lambda: str(out_csv)),
    )
    monkeypatch.setattr("token_plan_monitor.macos.history_window.A.NSSavePanel", SimpleNamespace(savePanel=lambda: fake_panel))
    monkeypatch.setattr("token_plan_monitor.macos.history_window.alert", lambda *a, **kw: None)
    ctrl.export_history("csv")
    assert out_csv.read_bytes().startswith(b"\xef\xbb\xbf")
    assert "CNY" in out_csv.read_text(encoding="utf-8-sig")


def test_metered_status_menu_and_card_pills(tmp_path):
    from token_plan_monitor.core.appearance import AppearancePreferences
    from token_plan_monitor.core.models import MonitorViewState, WidgetPreferences
    from token_plan_monitor.core.plan_profiles import MultiPlanViewState
    from token_plan_monitor.core.presentation import quota_display
    from token_plan_monitor.macos.card_window import CardWindowController
    from token_plan_monitor.macos.details_plans import build_status_menu
    from token_plan_monitor.metered.models import (
        MeteredAccountConfig,
        MeteredAccountState,
        MeteredLedgerEvent,
        MeteredViewState,
        TokenUsageBreakdown,
    )

    _ensure_nsapp()
    now = datetime.now(UTC)
    acct1 = MeteredAccountState(config=MeteredAccountConfig(account_id="a1", provider="deepseek", label="DeepSeek", enabled=True))
    acct2 = MeteredAccountState(config=MeteredAccountConfig(account_id="a2", provider="volcengine_metered", label="Volcengine", enabled=True))
    ev = MeteredLedgerEvent(
        event_id="e1", account_id="a1", provider="deepseek", timestamp=now - timedelta(seconds=3),
        model="deepseek-chat", usage=TokenUsageBreakdown(input_tokens=500, output_tokens=200),
        estimated_cost=Decimal("0.01"), cache_saved_cost=None, currency="CNY", source="local_proxy",
    )
    m_state = MeteredViewState(accounts=(acct1, acct2), events=(ev,), proxy_running=True, proxy_port=8787, live_tokens_per_min=1500)
    plan_state = MonitorViewState()

    opened_accts = []
    ui = SimpleNamespace(
        view_mode="plan",
        state=plan_state,
        display=quota_display(plan_state, now),
        multi_state=MultiPlanViewState(items=(plan_state,)),
        agent_snapshot=None,
        agent_preferences=SimpleNamespace(enabled=False, show_on_card=False, show_floating_island=False),
        preferences=WidgetPreferences(),
        card_plan_mode="single",
        card_metered_mode="stacked",
        quota_style="default",
        metered_state=m_state,
        actions=SimpleNamespace(),
        open_metered_details=lambda account_id=None: opened_accts.append(account_id),
        set_view_mode=lambda *_a, **_kw: None,
        show_details=lambda: None,
    )

    menu_plan = build_status_menu(ui)
    cmds_plan = [item.representedObject() for item in menu_plan.itemArray() if item.representedObject()]
    titles_plan = [item.title() for item in menu_plan.itemArray()]
    assert "mode-metered" in cmds_plan
    assert "切换到按量卡片" in titles_plan

    ui.view_mode = "metered"
    menu_metered = build_status_menu(ui)
    cmds_m = [item.representedObject() for item in menu_metered.itemArray() if item.representedObject()]
    titles_m = [item.title() for item in menu_metered.itemArray()]
    assert "mode-plan" in cmds_m and "metered-refresh" in cmds_m
    assert "切换到套餐卡片" in titles_m and "刷新按量数据" in titles_m

    ui.metered_state = dataclasses.replace(m_state, is_refreshing=True)
    assert "刷新中…" in [item.title() for item in build_status_menu(ui).itemArray()]

    ui.metered_state = MeteredViewState(accounts=())
    titles_empty = [item.title() for item in build_status_menu(ui).itemArray()]
    assert "配置按量 API" in titles_empty

    # Card metered pills + row click account_id routing
    ui.metered_state = m_state
    ui.storage = SimpleNamespace(load_appearance=lambda: AppearancePreferences(), save_window_size=lambda *a: None, load_window_size=lambda *a: None)
    card_ctrl = CardWindowController(ui)
    ui.card_ctrl = card_ctrl
    ui.details_ctrl = SimpleNamespace(show_details=ui.show_details)
    for attr in ("card_min_height", "position_card", "layout_card", "_layout_card_header", "_render_metered_card", "update_refresh_visibility", "apply_materials", "sync_card_visibility", "save_preferences"):
        setattr(ui, attr, getattr(card_ctrl, attr))
    card_ctrl.create_card()
    card_ctrl.render_card()
    assert not ui.card_metered_live_rate_pill.isHidden()
    assert not ui.card_metered_count_pill.isHidden()
    assert ui.card_metered_count_pill._label.stringValue() == "2 个"
    ui.card_metered_stacked_rows[0]._on_open_details()
    assert opened_accts == ["a1"]
    ui.card.orderOut_(None)


def test_token_stats_fixes_and_real_pyobjc_views(tmp_path):
    import AppKit as A
    import Foundation as F

    from token_plan_monitor.core.models import MonitorViewState
    from token_plan_monitor.macos.actions import Actions
    from token_plan_monitor.macos.token_stats_views import (
        FourSegmentTokenBarView,
        ModelShareBarView,
        TokenModelCardView,
        TokenSparklineView,
    )
    from token_plan_monitor.macos.token_stats_window import (
        TOKEN_STATS_MIN_WIDTH,
        TokenStatsWindowController,
    )
    from token_plan_monitor.macos.ui import MonitorUI
    from token_plan_monitor.metered.log_reader import CLAUDE_LOG_ACCOUNT_ID
    from token_plan_monitor.metered.models import (
        MeteredAccountConfig,
        MeteredAccountState,
        MeteredLedgerEvent,
        MeteredViewState,
        TokenUsageBreakdown,
    )

    _ensure_nsapp()
    assert TOKEN_STATS_MIN_WIDTH == 520.0

    # AST zero-drawRect / zero-NSBezierPath check runs on real macOS too
    root = Path(__file__).resolve().parent.parent / "src" / "token_plan_monitor" / "macos"
    for name in ("token_stats_views.py", "token_stats_window.py", "agent_island_tokens.py"):
        tree = ast.parse((root / name).read_text(encoding="utf-8"), filename=name)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                assert node.name != "drawRect_"
            elif isinstance(node, ast.Attribute):
                assert node.attr != "NSBezierPath"

    now = datetime.now(UTC)
    ev = MeteredLedgerEvent(
        event_id="ev1",
        account_id=CLAUDE_LOG_ACCOUNT_ID,
        provider="deepseek",
        timestamp=now - timedelta(seconds=2),
        model="claude-sonnet-4",
        usage=TokenUsageBreakdown(input_tokens=1000, output_tokens=300, cache_read_tokens=400),
        estimated_cost=None,
        cache_saved_cost=None,
        currency="USD",
        source="local_log",
    )
    m_state = MeteredViewState(
        accounts=(MeteredAccountState(config=MeteredAccountConfig(account_id=CLAUDE_LOG_ACCOUNT_ID, provider="deepseek", label="Claude")),),
        events=(ev,),
        revision=1,
    )
    storage = SimpleNamespace(
        load_window_size=lambda _k: (520.0, 500.0),
        save_window_size=lambda *a: None,
    )
    actions = Actions.alloc().init()
    ui = SimpleNamespace(
        storage=storage,
        actions=actions,
        metered_state=m_state,
        runtime=SimpleNamespace(session_started_at=now - timedelta(hours=1), reset_token_session=lambda: None),
        state=MonitorViewState(),
        _live_ui=False,
    )
    actions.owner = ui
    ui.window = lambda title, width, height, **kw: MonitorUI.window(ui, title, width, height, **kw)
    ui.activate = lambda win: win.orderFrontRegardless()

    ctrl = TokenStatsWindowController(ui)
    ctrl.show_token_stats()
    # Min width clamping preserves 520px instead of forcing 580px
    assert ui.token_stats_window.frame().size.width == 520.0
    assert ctrl._doc.frame().size.width == 520.0
    # Header live pill & reset button never overlap in session mode
    ctrl.set_range("session")
    ctrl._layout_header_controls(520.0)
    assert F.NSMaxX(ctrl._live_pill.frame()) <= ctrl._reset_btn.frame().origin.x
    # Model cards use fill="card" and border_role="hairline"/"accent"
    card_view = next(iter(ctrl._model_cards.values()))
    assert isinstance(card_view, TokenModelCardView)
    assert card_view.fill == "card" and card_view.border_role == "hairline"
    ctrl.focus_token_model(card_view._model_key)
    focused_view = ctrl._model_cards[card_view._model_key]
    assert focused_view.border_role == "accent"
    # Lazy clipboard provider evaluates on copy
    assert callable(ctrl._copy_btn._copy_text)
    ctrl._copy_btn.copyPressed_(None)
    assert "Token" in (A.NSPasteboard.generalPasteboard().stringForType_(A.NSPasteboardTypeString) or "")
    # Idle badge uses "muted" tone
    ctrl.refresh_token_stats_clock(now + timedelta(seconds=35))
    assert ctrl._live_pill._tone == "muted"
    # Hover tooltips + equality short-circuits on bars/sparkline
    assert isinstance(ctrl._global_dim_bar, FourSegmentTokenBarView)
    assert isinstance(ctrl._share_bar, ModelShareBarView)
    assert isinstance(ctrl._sparkline, TokenSparklineView)
    # Test hover on FourSegmentTokenBarView
    sx0, sx1 = ctrl._global_dim_bar._seg_rects[0][1], ctrl._global_dim_bar._seg_rects[0][2]
    pt_seg = ctrl._global_dim_bar.convertPoint_toView_(F.NSMakePoint((sx0 + sx1) / 2.0, 3.0), None)
    ctrl._global_dim_bar.mouseMoved_(SimpleNamespace(locationInWindow=lambda: pt_seg))
    assert ctrl._global_dim_bar._hover_tooltip is not None
    ctrl._global_dim_bar.mouseExited_(None)
    assert ctrl._global_dim_bar._hover_tooltip is None
    # Short-circuit skips rebuild when segments and width match
    prev_layers = list(ctrl._share_bar._seg_layers)
    ctrl._share_bar.set_segments(ctrl._last_vm.model_share_segments, on_select=ctrl.focus_token_model)
    assert ctrl._share_bar._seg_layers == prev_layers
    ui.token_stats_window.orderOut_(None)


def test_anti_jank_guards_and_minor_fixes(monkeypatch):
    import AppKit as A

    from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentSession
    from token_plan_monitor.core.appearance import AppearancePreferences
    from token_plan_monitor.core.models import (
        AlertSettings,
        MonitorViewState,
        Settings,
    )
    from token_plan_monitor.core.plan_profiles import MultiPlanViewState
    from token_plan_monitor.macos.agent_details import AgentDetailsController
    from token_plan_monitor.macos.agent_settings import AgentSettingsController
    from token_plan_monitor.macos.claude_settings import ClaudeSettingsController
    from token_plan_monitor.macos.codex_settings import CodexSettingsController
    from token_plan_monitor.macos.controls import FlippedView
    from token_plan_monitor.macos.details_metered import render_metered_details_document
    from token_plan_monitor.macos.details_window import DetailsWindowController
    from token_plan_monitor.macos.settings_account_page import build_account_page
    from token_plan_monitor.macos.settings_cache import clear_settings_cred_cache, init_settings_cred_cache
    from token_plan_monitor.macos.settings_window import SettingsWindowController
    from token_plan_monitor.macos.ui import MonitorUI
    from token_plan_monitor.metered.models import MeteredViewState

    _ensure_nsapp()

    # 1. switch_plan_view used with persist_async=True
    monitor = Mock()
    updated_multi = MultiPlanViewState(items=(MonitorViewState(target_id="t1"), MonitorViewState(target_id="t2")))
    monitor.switch_plan_view.return_value = updated_multi
    ui_stub = SimpleNamespace(
        monitor=monitor,
        multi_state=updated_multi,
        details=None,
        render=Mock(),
    )
    MonitorUI.select_plan_target(ui_stub, "t2", switch_overview_to_single=True)
    monitor.switch_plan_view.assert_called_with("t2", overview_mode="single", persist_async=True)
    MonitorUI.set_overview_plan_mode(ui_stub, "all")
    monitor.switch_plan_view.assert_called_with(None, overview_mode="all", persist_async=True)

    # 2. render_agents skips render_card when not show_on_card
    card_mock = SimpleNamespace(isVisible=lambda: True)
    render_card_calls = []
    agent_ui = SimpleNamespace(
        agent_snapshot=None,
        agent_preferences=SimpleNamespace(enabled=True, show_on_card=False),
        card=card_mock,
        details=None,
        _update_status_item=lambda: None,
        render_card=lambda: render_card_calls.append(1),
        card_ctrl=SimpleNamespace(render_card=lambda: render_card_calls.append(1)),
        render_agent_island=lambda animate=True: None,
        island_ctrl=SimpleNamespace(render_agent_island=lambda animate=True: None),
    )
    MonitorUI.render_agents(agent_ui, AgentActivitySnapshot())
    assert render_card_calls == []

    # 3. details_metered reads state.proxy_token without hitting _proxy_sync_lock
    locked_mon = SimpleNamespace(_proxy_sync_lock=object(), get_proxy_token=Mock(side_effect=AssertionError("must not call")))
    m_ctrl = SimpleNamespace(
        metered_state=MeteredViewState(proxy_running=True, proxy_port=8787, proxy_token="tok-fast"),
        metered_monitor=locked_mon,
        details=SimpleNamespace(isVisible=lambda: True),
        actions=SimpleNamespace(),
    )
    content = A.NSView.alloc().initWithFrame_(A.NSMakeRect(0, 0, 440, 400))
    render_metered_details_document(m_ctrl, content, 10.0, 440.0, 400.0, visible=True)
    locked_mon.get_proxy_token.assert_not_called()

    # 4. Antigravity hook confirm title
    titles_seen = []
    ag_ui = SimpleNamespace(
        confirm_claude_write=lambda lines, title="写入 Claude Code 配置？": (titles_seen.append(title), False)[1],
    )
    ag_ui.claude_ctrl = ag_ui
    AgentSettingsController(ag_ui).install_antigravity_hook_action()
    assert titles_seen == ["写入 Antigravity Hook 配置？"]
    # ClaudeSettingsController.confirm_claude_write accepts title=
    c_ui = SimpleNamespace(_confirm_override=True)
    assert ClaudeSettingsController(c_ui).confirm_claude_write(["x"], title="写入 Antigravity Hook 配置？") is True

    # 5. plan_scope_popup hidden when len(provider_plan_scopes(provider)) <= 1
    acct_shell = SimpleNamespace(
        storage=SimpleNamespace(
            load_settings=lambda: Settings(provider="codex", region="local"),
            load_credentials=lambda *a, **kw: None,
        ),
        actions=SimpleNamespace(),
        fields={},
        field_wells={},
        account_drafts={},
        settings_messages={},
        settings_key_order={},
        settings_provider="codex",
        settings_document=lambda _name: (A.NSView.alloc().initWithFrame_(A.NSMakeRect(0, 0, 440, 400)), 440.0, 408.0),
        settings_provider_popup=lambda body, fw, prov, t, cmd, y, inline=True: (y + 32, A.NSPopUpButton.alloc().initWithFrame_pullsDown_(A.NSMakeRect(0, y, 160, 26), False)),
        _layout_credential_help=lambda: None,
    )
    acct_shell.settings_ctrl = acct_shell
    init_settings_cred_cache(acct_shell)
    monkeypatch.setattr("token_plan_monitor.macos.settings_account_page.provider_plan_scopes", lambda _p: ("all",))
    build_account_page(acct_shell, "codex", Settings(provider="codex", region="local"))
    assert acct_shell.plan_scope_popup.isHidden() is True
    monkeypatch.undo()
    clear_settings_cred_cache(acct_shell)

    # 6. save_monitor_preferences skips duplicate load_settings/save_settings
    pref_storage = Mock()
    pref_monitor = Mock()
    pref_ui = SimpleNamespace(
        _settings_current=Settings(refresh_minutes=5, alert=AlertSettings()),
        storage=pref_storage,
        monitor=pref_monitor,
        notifier=Mock(),
        fields={
            "interval": SimpleNamespace(stringValue=lambda: "10"),
            "alert_threshold": SimpleNamespace(stringValue=lambda: "80"),
        },
        alert_enabled_button=SimpleNamespace(state=lambda: A.NSControlStateValueOn),
        alert_reset_button=SimpleNamespace(state=lambda: A.NSControlStateValueOn),
        theme_segments=SimpleNamespace(selectedSegment=lambda: 0),
        quota_style_popup=SimpleNamespace(indexOfSelectedItem=lambda: 0),
        card_plan_mode_segments=None,
        card_metered_mode_segments=None,
        settings_messages={},
        settings_page="preferences",
        setting_error=A.NSTextField.labelWithString_(""),
        settings=None,
        theme_mode="system",
        quota_style="default",
        card_plan_mode="single",
        card_metered_mode="stacked",
        apply_appearance_theme=lambda *a: None,
        _set_quota_style=lambda *a: None,
        set_card_plan_mode=lambda *a, **kw: None,
        set_card_metered_mode=lambda *a, **kw: None,
        show_form_message=lambda *a: None,
    )
    pref_storage.load_appearance.return_value = AppearancePreferences(
        theme="system", quota_style="default", card_plan_mode="single", card_metered_mode="stacked",
    )
    SettingsWindowController(pref_ui).save_monitor_preferences()
    pref_storage.load_settings.assert_not_called()
    pref_storage.save_settings.assert_not_called()
    pref_monitor.update_preferences.assert_called_once()

    # 7. Agent parent "主" badge + in-place detail clock update + signature excludes detail
    now = datetime.now(UTC)
    s_parent = AgentSession(session_key="p1", agent_id="claude", label="Claude", phase="running", detail="Old", source="hook", started_at=now)
    s_sub = AgentSession(session_key="sub1", agent_id="claude", label="Sub", phase="running", detail="", source="hook", is_subagent=True, parent_session_id="p1", subagent_id="sub1", subagent_type="research", started_at=now)
    snap1 = AgentActivitySnapshot(sessions=(s_parent, s_sub))
    snap2 = AgentActivitySnapshot(sessions=(dataclasses.replace(s_parent, detail="New"), s_sub))
    assert AgentDetailsController._agent_details_signature(snap1, set()) == AgentDetailsController._agent_details_signature(snap2, set())

    det_ui = SimpleNamespace(
        details=SimpleNamespace(isVisible=lambda: True),
        actions=SimpleNamespace(),
        agent_snapshot=snap1,
        collapsed_agent_groups=set(),
        _live_ui=False,
        toggle_agent_group_collapse=lambda _k: None,
    )
    ad_ctrl = AgentDetailsController(det_ui)
    doc_view = A.NSView.alloc().initWithFrame_(A.NSMakeRect(0, 0, 440, 400))
    ad_ctrl._render_details_agents_section(doc_view, 10.0, 440.0, 400.0, visible=True)
    # Check "主" badge label exists in doc_view subviews
    def _all_texts(v):
        out = []
        if hasattr(v, "stringValue"):
            out.append(str(v.stringValue()))
        for sv in list(v.subviews()):
            out.extend(_all_texts(sv))
        return out
    assert "主" in _all_texts(doc_view)
    det_ui.agent_snapshot = snap2
    ad_ctrl.refresh_agent_details_clock(now + timedelta(seconds=1))
    assert "New" in str(det_ui._details_agent_meta_bindings[0][0].stringValue())

    # 8. DetailsWindowController 3-option theme popup menu
    dw_ui = SimpleNamespace(
        theme_mode="system",
        storage=SimpleNamespace(load_appearance=lambda: AppearancePreferences(theme="system"), save_appearance=lambda a: None),
        apply_appearance_theme=Mock(),
        details_theme_button=A.NSButton.alloc().initWithFrame_(A.NSMakeRect(0, 0, 26, 22)),
    )
    dw_ctrl = DetailsWindowController(dw_ui)
    dw_ctrl.set_appearance_theme("dark")
    dw_ui.apply_appearance_theme.assert_called_with("dark")

    # 9. CodexSettingsController smoke (including per-session inference key cache)
    codex_load_calls = []
    codex_ui = SimpleNamespace(
        codex_provider="volcengine",
        _codex_options=(),
        codex_inference_key=None,
        runtime=None,
        codex_regions={},
        codex_model_status_label=None,
        state=MonitorViewState(),
        metered_state=MeteredViewState(),
        fields={},
        field_wells={},
        settings_messages={},
        settings_key_order={},
        settings=None,
        settings_provider_popup=lambda body, fw, prov, t, cmd, y, providers=None: (y + 32, A.NSPopUpButton.alloc().initWithFrame_pullsDown_(A.NSMakeRect(0, y, 160, 26), False)),
        actions=SimpleNamespace(),
        storage=SimpleNamespace(
            load_inference_key=lambda p: (codex_load_calls.append(p), "k-codex")[1],
            load_codex_prefs=lambda _p: None,
            load_model_catalog=lambda _p, **_kw: (),
        ),
    )
    codex_ui.settings_ctrl = codex_ui
    init_settings_cred_cache(codex_ui)
    c_ctrl = CodexSettingsController(codex_ui)
    codex_body = FlippedView.alloc().initWithFrame_(A.NSMakeRect(0, 0, 440, 400))
    c_ctrl._build_codex_page("volcengine", Settings(provider="volcengine"), codex_body, 440.0, 408.0, 48.0)
    c_ctrl._build_codex_page("volcengine", Settings(provider="volcengine"), codex_body, 440.0, 408.0, 48.0)
    assert codex_load_calls == ["volcengine"]
    assert c_ctrl.stored_codex_inference_key("volcengine") == "k-codex"
    clear_settings_cred_cache(codex_ui)

    # 10. DetailsWindowController render_details_document skips rebuild on identical sig even with animate_rings=True
    from token_plan_monitor.core.presentation import quota_display
    from token_plan_monitor.macos.actions import Actions
    from token_plan_monitor.macos.agent_island import AgentIslandController
    from token_plan_monitor.macos.agent_island_view import AgentIslandView
    from token_plan_monitor.macos.metered_settings import MeteredSettingsController
    from token_plan_monitor.macos.metered_settings_cards import build_metered_fx_and_pricing_card
    from token_plan_monitor.metered.models import (
        MeteredAccountConfig,
        MeteredPreferences,
    )
    from token_plan_monitor.metered.pricing import ModelPriceRule

    scroll = A.NSScrollView.alloc().initWithFrame_(A.NSMakeRect(0, 0, 440, 300))
    doc_existing = A.NSView.alloc().initWithFrame_(A.NSMakeRect(0, 0, 440, 300))
    scroll.setDocumentView_(doc_existing)
    plan_st = MonitorViewState()
    det_doc_ui = SimpleNamespace(
        details=SimpleNamespace(isVisible=lambda: True),
        details_scroll=scroll,
        view_mode="plan",
        multi_state=MultiPlanViewState(items=(plan_st,)),
        agent_preferences=SimpleNamespace(enabled=False),
        agent_snapshot=None,
        header_reason=SimpleNamespace(stringValue=lambda: ""),
        collapsed_agent_groups=set(),
        quota_style="default",
        theme_mode="system",
        provider_spec=SimpleNamespace(id="volcengine"),
        state=plan_st,
        display=quota_display(plan_st, now),
        metered_expanded_accounts=set(),
        details_history_button=None,
        details_tokens_button=None,
        settings_button=None,
        primary_button=None,
        stop_details_agent_animations=Mock(),
        actions=SimpleNamespace(),
    )
    det_doc_ui.agent_details_ctrl = det_doc_ui
    det_ctrl = DetailsWindowController(det_doc_ui)
    det_ctrl.render_details_document(animate_rings=True, visible=True)
    first_doc = scroll.documentView()
    assert first_doc is not None
    det_ctrl.render_details_document(animate_rings=True, visible=True)
    assert scroll.documentView() is first_doc
    det_doc_ui.stop_details_agent_animations.assert_called_once()

    # 11. Actions.windowDidResize_ passes rebuild_charts=not live to layout_token_stats
    resize_calls = []
    act_owner = SimpleNamespace(
        _live_resizing=True,
        details=None,
        token_stats_window="ts_win",
        layout_token_stats=lambda **kw: resize_calls.append(kw),
        save_window_geometry=lambda _w: None,
    )
    act_owner.token_stats_ctrl = act_owner
    act_owner.details_ctrl = act_owner
    act = Actions.alloc().init()
    act.owner = act_owner
    notif = SimpleNamespace(object=lambda: "ts_win")
    act.windowDidResize_(notif)
    act.windowDidEndLiveResize_(notif)
    assert resize_calls == [{"rebuild_charts": False}, {"rebuild_charts": True}]

    # 12. metered_settings_cards del_btn autoresizing mask + metered_delete_account_action replace()
    rule = ModelPriceRule(
        rule_id="r1", provider="deepseek", model_prefix="deepseek-",
        currency="USD", input_per_m=Decimal("1"), output_per_m=Decimal("2"),
    )
    p_card_ui = SimpleNamespace(
        actions=SimpleNamespace(),
        fields={},
        field_wells={},
        _metered_price_delete_targets=[],
        metered_delete_price_action=lambda *a: None,
        storage=SimpleNamespace(load_pricing_overrides=lambda: (rule,)),
    )
    p_card_ui.settings_ctrl = p_card_ui
    p_body = FlippedView.alloc().initWithFrame_(A.NSMakeRect(0, 0, 440, 400))
    p_prefs = MeteredPreferences(
        accounts=(MeteredAccountConfig(account_id="a1", provider="deepseek", label="DS"),),
        alert_enabled=False,
    )
    build_metered_fx_and_pricing_card(p_card_ui, p_body, 440.0, 408.0, 10.0, p_prefs, "USD")
    def _walk_views(root):
        out = []
        for sub in root.subviews():
            out.append(sub)
            out.extend(_walk_views(sub))
        return out

    del_btns = [v for v in _walk_views(p_body) if isinstance(v, A.NSButton) and str(v.title()) == "删除"]
    assert del_btns and (del_btns[0].autoresizingMask() & A.NSViewMinXMargin)

    del_storage = Mock()
    del_storage.load_metered_preferences.return_value = p_prefs
    del_ui = SimpleNamespace(
        _metered_selected_id="a1",
        _confirm_override=True,
        storage=del_storage,
        metered_monitor=Mock(),
        show_settings_page=lambda _p: None,
        show_form_message=lambda *a: None,
    )
    del_ui.settings_ctrl = del_ui
    del_ctrl = MeteredSettingsController(del_ui)
    del_ctrl.invalidate_metered_test = lambda: None
    del_ctrl._build_metered_page = lambda: None
    del_ctrl.metered_delete_account_action()
    saved_prefs = del_storage.save_metered_preferences.call_args.args[0]
    assert saved_prefs.accounts == () and saved_prefs.alert_enabled is False

    # 13. Agent Island Bento token rows + right-click menu ("显示屏幕" + "Agent 监控设置…")
    from token_plan_monitor.agent.activity import AgentPreferences

    isl_ui = SimpleNamespace(
        actions=act,
        agent_preferences=AgentPreferences(enabled=True, show_floating_island=True),
        agent_snapshot=snap1,
        metered_state=MeteredViewState(),
        runtime=SimpleNamespace(session_started_at=now - timedelta(hours=1)),
        _live_ui=False,
        make_menu=lambda include_details=True: A.NSMenu.alloc().initWithTitle_("T"),
        open_settings=lambda *a: None,
    )
    isl_ctrl = AgentIslandController(isl_ui)
    isl_ctrl.create_agent_island()
    assert len(getattr(isl_ui, "island_token_row_slots", ())) == 3
    isl_ui.agent_island.orderOut_(None)

    # Verify AgentIslandView builds "显示屏幕" submenu & "Agent 监控设置…" menu item
    assert isinstance(isl_ui.island_view, AgentIslandView)
    captured_menus = []
    monkeypatch.setattr(
        "token_plan_monitor.macos.agent_island_view.A",
        SimpleNamespace(
            NSMenu=SimpleNamespace(
                alloc=A.NSMenu.alloc,
                popUpContextMenu_withEvent_forView_=lambda m, e, v: captured_menus.append(m),
            ),
            NSMenuItem=A.NSMenuItem,
            NSControlStateValueOn=A.NSControlStateValueOn,
            NSControlStateValueOff=A.NSControlStateValueOff,
        ),
    )
    isl_ui.island_view.rightMouseDown_(SimpleNamespace())
    assert captured_menus
    assert any(
        item.representedObject() == "open-agents-settings" and item.title() == "Agent 监控设置…"
        for item in captured_menus[0].itemArray()
    )
    assert any(item.title() == "显示屏幕" for item in captured_menus[0].itemArray())


def test_r2_macos_audit_regressions(monkeypatch):
    import AppKit as A

    from token_plan_monitor.core.models import Credentials, PlanAccountConfig, Settings
    from token_plan_monitor.core.plan_profiles import default_account_id
    from token_plan_monitor.macos.card_hover import CardHoverPreviewPanel
    from token_plan_monitor.macos.settings_account_page import save_plan_account_settings
    from token_plan_monitor.macos.settings_cache import cached_cred_get, cached_cred_set
    from token_plan_monitor.macos.token_stats_views import TokenSparklineView, _show_floating_tooltip

    # 1. CardHoverPreviewPanel content view must be flipped (top-down Y layout)
    panel = CardHoverPreviewPanel()
    panel._ensure_panel()
    assert panel._content is not None
    assert panel._content.isFlipped() is True
    panel.teardown()

    # 2. NSMenu popup selector must be popUpMenuPositioningItem_atLocation_inView_
    menu = A.NSMenu.alloc().initWithTitle_("Theme")
    assert hasattr(menu, "popUpMenuPositioningItem_atLocation_inView_")
    assert not hasattr(menu, "popUpMenu_positioningItem_atLocation_inView_")

    # 3. Multi-line sparkline tooltip must not clip at 2 lines
    host = A.NSView.alloc().initWithFrame_(A.NSMakeRect(0, 0, 420, 140))
    spark = TokenSparklineView.alloc().initWithFrame_(A.NSMakeRect(0, 0, 380, 90))
    host.addSubview_(spark)
    _show_floating_tooltip(spark, "2026-12-15\n总计 1.2M\n输入 800K · 输出 400K", 40.0, 20.0)
    assert spark._hover_tooltip is not None
    assert spark._hover_tooltip._label.maximumNumberOfLines() == 0

    # 4. Plan provider switch invalidates old-provider credential cache entries
    old_id = default_account_id("volcengine")
    old_acct = PlanAccountConfig(account_id=old_id, provider="volcengine", label="Volc", enabled=True)
    saved_calls = []

    class _Field:
        def __init__(self, val):
            self._v = val

        def stringValue(self):
            return self._v

    shell = SimpleNamespace(
        _plan_creating_new=False,
        _plan_selected_id=old_id,
        settings_provider="bailian",
        existing=None,
        account_drafts={"draft": 1},
        fields={
            "ak": _Field("ak-new"),
            "sk": _Field("sk-new"),
            "region": _Field("cn-beijing"),
            "plan_label": _Field("Bailian"),
        },
        plan_enabled_btn=SimpleNamespace(state=lambda: A.NSControlStateValueOn),
        plan_scope_popup=None,
        _plan_scope_choices=("all",),
        storage=SimpleNamespace(
            load_settings=lambda: Settings(accounts=(old_acct,)),
        ),
        monitor=SimpleNamespace(
            save_accounts=lambda accounts, **kw: saved_calls.append((accounts, kw)) or "receipt-1",
        ),
        actions=SimpleNamespace(),
        account_popup=None,
        set_account_editable=lambda _e: None,
        _build_account_page=lambda *a, **kw: None,
        show_settings_page=lambda *a, **kw: None,
        show_form_message=lambda *_a: None,
    )
    shell.settings_ctrl = shell
    old_creds = Credentials(access_key_id="old-ak", secret_access_key="old-sk")
    cached_cred_set(shell, ("plan_creds", "volcengine", old_id), old_creds)
    cached_cred_set(shell, ("plan_creds", "volcengine", None), old_creds)

    monkeypatch.setattr(
        "token_plan_monitor.macos.settings_account_page.refresh_plan_account_popup",
        lambda *_a, **_kw: None,
    )
    save_plan_account_settings(shell)
    assert saved_calls
    assert cached_cred_get(shell, ("plan_creds", "volcengine", old_id), lambda: "MISS") == "MISS"
    assert cached_cred_get(shell, ("plan_creds", "volcengine", None), lambda: "MISS") == "MISS"
