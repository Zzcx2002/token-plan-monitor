"""Regression tests for Wave 4 macOS AppKit audit fixes (P0/P1/P2)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentPreferences, AgentSession
from token_plan_monitor.core.models import (
    Credentials,
    MonitorViewState,
    QuotaWindow,
    UsageSnapshot,
)
from token_plan_monitor.core.plan_profiles import MultiPlanViewState
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.metered.models import (
    MeteredAccountConfig,
    MeteredPreferences,
)
from token_plan_monitor.metered.state_builder import MeteredViewState

A = pytest.importorskip("AppKit")
F = pytest.importorskip("Foundation")


def _memory_storage(tmp_path):
    from tests.macos_preview.fixtures import MemoryKeyring

    return Storage(tmp_path, MemoryKeyring())


def _make_real_ui(tmp_path):
    from tests.macos_preview.fixtures import FakeAgentMonitor, FakeMonitor, states

    from token_plan_monitor.macos.ui import MonitorUI

    storage = _memory_storage(tmp_path)
    storage.save_credentials(Credentials("ak", "sk"))
    ui = MonitorUI(FakeMonitor(states()["agent"], storage), storage, agent_monitor=FakeAgentMonitor())
    ui.notifier = SimpleNamespace(
        authorization_status=lambda: "unavailable",
        request_authorization=lambda: None,
        notify=lambda event: None,
        notify_agent=lambda event: None,
    )
    return ui, storage


def test_p0_1_claude_codex_switch_clears_widgets_and_guards_catalog(tmp_path):
    ui, _storage = _make_real_ui(tmp_path)
    ui.open_settings("claude")
    assert ui.model_popup is not None
    assert "model" in ui.fields

    ui.hookup_target = "codex"
    ui._build_claude_page("volcengine", ui.storage.load_settings())
    assert ui.model_popup is None
    assert ui.auto_popup is None
    assert ui.subagent_popup is None
    assert ui.model_status_label is None
    assert "model" not in ui.fields

    apply_calls = []
    ui.claude_ctrl._apply_catalog_options = lambda opts: apply_calls.append(opts)
    ui.claude_ctrl._claude_ctrl().drain_catalog_events = lambda: [("volcengine", ["m-1", "m-2"], None)]
    ui.drain_model_catalog()
    assert apply_calls == []
    assert ui._catalog_status["volcengine"][1] == "ok"

    ui._set_catalog_status("volcengine", "测试状态", "warning")
    assert ui._catalog_status["volcengine"] == ("测试状态", "warning")
    ui.shutdown()


def test_p0_2_claude_proxy_button_disambiguates_identical_labels(tmp_path):
    ui, _storage = _make_real_ui(tmp_path)
    ui.open_settings("claude")
    acct1 = MeteredAccountConfig(account_id="a1", provider="deepseek", label="Shared", base_url="https://api.deepseek.com/v1", enabled=False)
    acct2 = MeteredAccountConfig(account_id="a2", provider="deepseek", label="Shared", base_url="https://api.deepseek.com/v1", enabled=True)
    ui.metered_state = MeteredViewState(
        proxy_running=True,
        proxy_port=8787,
        accounts=(SimpleNamespace(config=acct1), SimpleNamespace(config=acct2)),
    )
    visible = ui.claude_ctrl._refresh_claude_proxy_button()
    assert visible is True
    popup = ui.claude_proxy_account_popup
    assert popup.numberOfItems() == 2
    titles = [str(popup.itemTitleAtIndex_(i)) for i in range(popup.numberOfItems())]
    assert len(set(titles)) == 2
    assert popup.indexOfSelectedItem() == 1
    ui.shutdown()


def test_p1_3_stop_details_invalidates_doc_sig_without_breaking_render_cache(tmp_path):
    ui, _storage = _make_real_ui(tmp_path)
    ui.show_details()
    assert ui._details_doc_sig is not None

    # Repeat render with unchanged state hits cache
    ui.render_details_document()
    sig = ui._details_doc_sig
    assert sig is not None

    ui.stop_details_agent_animations()
    assert ui._details_doc_sig is None

    ui.render_details_document()
    assert ui._details_doc_sig is not None
    ui.stop_details_pills()
    assert ui._details_doc_sig is None

    ui.render_details_document()
    assert ui._details_doc_sig is not None
    ui.actions.windowShouldClose_(ui.details)
    assert ui._details_doc_sig is None
    ui.shutdown()


def test_p1_4_screen_changed_repositions_custom_island(tmp_path, monkeypatch):
    ui, _storage = _make_real_ui(tmp_path)
    ui.island_ctrl.create_agent_island()
    ui.agent_preferences = AgentPreferences(enabled=True, show_floating_island=True)
    now = datetime.now(UTC)
    ui.agent_snapshot = AgentActivitySnapshot(
        sessions=(AgentSession(
            session_key="s1", agent_id="claude", label="Claude",
            phase="running", detail="Working", source="session_log", started_at=now,
        ),),
    )
    ui.render_agent_island(animate=False)
    assert ui.agent_island.isVisible()

    # Force an off-screen frame and verify screenChanged_ re-anchors flush to top bezel
    ui.agent_island.setFrameOrigin_(F.NSMakePoint(99999.0, 99999.0))
    pos_calls = []
    orig_pos = ui.island_ctrl._position_agent_island

    def wrapped_pos(w, h, *, animate=False, redock=False):
        pos_calls.append((w, h, animate, redock))
        return orig_pos(w, h, animate=animate, redock=redock)

    monkeypatch.setattr(ui.island_ctrl, "_position_agent_island", wrapped_pos)
    ui.actions.screenChanged_(None)
    assert len(pos_calls) == 1
    assert pos_calls[0][3] is True
    screens = A.NSScreen.screens()
    if screens:
        sf = screens[0].frame()
        frame = ui.agent_island.frame()
        assert abs(F.NSMaxY(frame) - F.NSMaxY(sf)) < 1.0
        assert frame.origin.x <= sf.origin.x + sf.size.width
    ui.shutdown()


def test_p1_5_reduced_motion_in_island_and_chip_signatures(tmp_path, monkeypatch):
    from token_plan_monitor.macos import motion as M
    from token_plan_monitor.macos.agent_widgets import AgentChipView

    ui, _storage = _make_real_ui(tmp_path)
    ui.island_ctrl.create_agent_island()
    ui.agent_preferences = AgentPreferences(enabled=True, show_floating_island=True)
    now = datetime.now(UTC)
    ui.agent_snapshot = AgentActivitySnapshot(
        sessions=(AgentSession(
            session_key="s1", agent_id="claude", label="Claude",
            phase="running", detail="Working", source="session_log", started_at=now,
        ),),
    )
    monkeypatch.setattr(M, "prefers_reduced_motion", lambda: False)
    ui.render_agent_island(animate=False)
    sig_false = ui._island_rows_sig

    monkeypatch.setattr(M, "prefers_reduced_motion", lambda: True)
    ui.render_agent_island(animate=False)
    sig_true = ui._island_rows_sig
    assert sig_false != sig_true

    chip = AgentChipView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 80, 22))
    monkeypatch.setattr(M, "prefers_reduced_motion", lambda: False)
    chip.set_chip("Claude", "running", visible=True)
    k1 = chip._last_chip_key
    monkeypatch.setattr(M, "prefers_reduced_motion", lambda: True)
    chip.set_chip("Claude", "running", visible=True)
    k2 = chip._last_chip_key
    assert k1 != k2
    ui.shutdown()


def test_p1_6_token_stats_relayout_uses_last_vm_model_order(tmp_path):
    from token_plan_monitor.macos.token_stats_card import TokenModelCardView

    ui, _storage = _make_real_ui(tmp_path)
    ctrl = ui.token_stats_ctrl
    ctrl.show_token_stats()

    card_a = TokenModelCardView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 200, 100))
    card_b = TokenModelCardView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 200, 100))
    # Insertion order is ["a", "b"], whereas _last_vm.models is ["b", "a"]
    ctrl._model_cards = {"a": card_a, "b": card_b}
    ctrl._last_vm = SimpleNamespace(
        models=(SimpleNamespace(model_key="b"), SimpleNamespace(model_key="a")),
    )
    ctrl._last_snapshot = None
    ctrl._relayout_document(640.0, ordered_keys=None, rebuild_charts=False)
    assert card_b.frame().origin.y < card_a.frame().origin.y
    ui.shutdown()


def test_p1_7_metered_unsaved_drafts_preserved_across_rebuilds(tmp_path):
    ui, storage = _make_real_ui(tmp_path)
    acct = MeteredAccountConfig(
        account_id="ds-main", provider="deepseek", label="DeepSeek",
        base_url="https://api.deepseek.com/v1", currency="CNY",
    )
    storage.save_metered_preferences(MeteredPreferences(accounts=(acct,)))
    ui.open_settings("metered")

    ui.fields["m_label"].setStringValue_("Unsaved Label")
    ui.fields["m_daily_budget"].setStringValue_("42.5")
    ui.fields["m_proxy_port"].setStringValue_("9091")
    ui.fields["m_fx_usd"].setStringValue_("7.35")
    ui.metered_proxy_enabled_btn.setState_(A.NSControlStateValueOn)
    ui.metered_log_codex_btn.setState_(A.NSControlStateValueOff)
    ui.metered_fx_enabled_btn.setState_(A.NSControlStateValueOn)

    # 1. Add custom price rule preserves account + pipeline + FX, clears price inputs
    ui.fields["m_price_prefix"].setStringValue_("deepseek-chat")
    ui.fields["m_price_in"].setStringValue_("1.5")
    ui.fields["m_price_out"].setStringValue_("3.0")
    ui.metered_add_price_action()
    assert str(ui.fields["m_label"].stringValue()) == "Unsaved Label"
    assert str(ui.fields["m_daily_budget"].stringValue()) == "42.5"
    assert str(ui.fields["m_proxy_port"].stringValue()) == "9091"
    assert str(ui.fields["m_fx_usd"].stringValue()) == "7.35"
    assert ui.metered_proxy_enabled_btn.state() == A.NSControlStateValueOn
    assert ui.metered_log_codex_btn.state() == A.NSControlStateValueOff
    assert ui.metered_fx_enabled_btn.state() == A.NSControlStateValueOn
    assert str(ui.fields["m_price_prefix"].stringValue()) == ""

    # 2. Delete custom price rule preserves account + pipeline + FX + in-progress price input
    rules = storage.load_pricing_overrides()
    assert len(rules) == 1
    ui.fields["m_price_prefix"].setStringValue_("pending-prefix")
    ui.metered_delete_price_action(rules[0].rule_id, rules[0].model_prefix)
    assert str(ui.fields["m_label"].stringValue()) == "Unsaved Label"
    assert str(ui.fields["m_proxy_port"].stringValue()) == "9091"
    assert str(ui.fields["m_price_prefix"].stringValue()) == "pending-prefix"

    # 3. Switching provider preserves unrelated Pipeline/FX inputs
    ui.metered_provider_popup.selectItemAtIndex_(0)
    ui.metered_settings_ctrl._handle_metered_popup_rebuild("metered-provider")
    assert str(ui.fields["m_proxy_port"].stringValue()) == "9091"
    assert str(ui.fields["m_fx_usd"].stringValue()) == "7.35"
    assert ui.metered_proxy_enabled_btn.state() == A.NSControlStateValueOn
    assert ui.metered_fx_enabled_btn.state() == A.NSControlStateValueOn
    ui.shutdown()


def test_p1_8_all_plans_sig_and_visible_flag(tmp_path, monkeypatch):
    from token_plan_monitor.macos import details_plans

    ui, _storage = _make_real_ui(tmp_path)
    now = datetime.now(UTC)
    snap1 = UsageSnapshot(
        plan_type="coding_plan", queried_at=now,
        windows=(QuotaWindow(kind="five_hour", used_percent=10.0, reset_at=now + timedelta(minutes=20)),),
    )
    snap2 = UsageSnapshot(
        plan_type="coding_plan", queried_at=now,
        windows=(QuotaWindow(kind="five_hour", used_percent=20.0, reset_at=now + timedelta(minutes=45)),),
    )
    item1 = MonitorViewState(target_id="t1", account_id="a1", account_label="A1", provider="volcengine", status="ok", snapshot=snap1)
    item2 = MonitorViewState(target_id="t2", account_id="a2", account_label="A2", provider="bailian", status="ok", snapshot=snap2)
    multi = MultiPlanViewState(
        items=(item1, item2),
        active_target_id="t1",
        overview_mode="all",
    )
    ui.multi_state = multi
    ui.state = item1
    ui.show_details()
    sig1 = ui._details_doc_sig

    # Simulate non-active plan's countdown changing while active plan stays identical
    monkeypatch.setattr(
        "token_plan_monitor.macos.details_window.quota_display",
        lambda item: SimpleNamespace(
            updated="刚刚",
            readings=(SimpleNamespace(kind="five_hour", value="80%", tone="ok", risk="", window="", reset="44m 后", forecast="", trend="", headroom=""),),
        ) if item.target_id == "t2" else SimpleNamespace(
            updated="刚刚",
            readings=(SimpleNamespace(kind="five_hour", value="90%", tone="ok", risk="", window="", reset="20m 后", forecast="", trend="", headroom=""),),
        ),
    )
    ui.render_details_document(visible=True)
    sig2 = ui._details_doc_sig
    assert sig2 != sig1

    # render_all_plans_document respects visible=False even if ctrl.details.isVisible() is True
    pulsing_calls = []
    orig_status_pill = details_plans.StatusPill

    from objc import super as objc_super

    class SpyPill(orig_status_pill):
        def set_pulsing(self, active):
            pulsing_calls.append(active)
            return objc_super(SpyPill, self).set_pulsing(active)

    monkeypatch.setattr(details_plans, "StatusPill", SpyPill)
    refreshing_item = MonitorViewState(
        target_id="t3", account_id="a3", account_label="A3", provider="volcengine",
        status="ok", is_refreshing=True, snapshot=snap1,
    )
    content = A.NSView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 440, 400))
    details_plans.render_all_plans_document(
        ui, content, 440.0, 400.0, 10.0,
        MultiPlanViewState(items=(refreshing_item,), active_target_id="t3", overview_mode="all"),
        visible=False,
    )
    assert pulsing_calls and all(not c for c in pulsing_calls)
    ui.shutdown()


def test_p1_9_codex_catalog_drain_guards_visibility_and_target(tmp_path):
    ui, _storage = _make_real_ui(tmp_path)
    ui.open_settings("claude")
    ui.hookup_target = "codex"
    ui._build_claude_page("volcengine", ui.storage.load_settings())
    assert ui.codex_status_label is not None

    # 1. Hidden settings does not mutate UI
    ui.settings.orderOut_(None)
    ui.codex_status_label.setStringValue_("before")
    ui.codex_ctrl._codex_ctrl().drain_catalog_events = lambda: [(ui.codex_provider, ["gpt-5"], None)]
    ui.drain_codex_model_catalog()
    assert str(ui.codex_status_label.stringValue()) == "before"
    assert ui.codex_ctrl._codex_ctrl().catalog_status[ui.codex_provider][1] == "ok"

    # 2. Wrong hookup_target does not mutate UI
    ui.settings.makeKeyAndOrderFront_(None)
    ui.hookup_target = "claude"
    ui.codex_ctrl._codex_ctrl().drain_catalog_events = lambda: [(ui.codex_provider, ["gpt-5"], None)]
    ui.drain_codex_model_catalog()
    assert str(ui.codex_status_label.stringValue()) == "before"

    # 3. _applying_codex=True does not mutate UI
    ui.hookup_target = "codex"
    ui._applying_codex = True
    ui.codex_ctrl._codex_ctrl().drain_catalog_events = lambda: [(ui.codex_provider, ["gpt-5"], None)]
    ui.drain_codex_model_catalog()
    assert str(ui.codex_status_label.stringValue()) == "before"

    # 4. Active + visible + codex + not applying updates UI
    ui._applying_codex = False
    ui.codex_ctrl._codex_ctrl().drain_catalog_events = lambda: [(ui.codex_provider, ["gpt-5-codex"], None)]
    ui.drain_codex_model_catalog()
    assert "1 个在线模型" in str(ui.codex_status_label.stringValue())
    ui.shutdown()


def test_p1_10_cleanup_and_shutdown_break_cycles_and_clear_codex_drafts(tmp_path):
    from token_plan_monitor.macos.metered_views import CopyPillButton

    ui, _storage = _make_real_ui(tmp_path)
    ui.show_details()
    assert ui.app.delegate() is not None
    assert ui._details_theme_target._ctrl is not None

    timer_proxy = Mock()
    timer_tok = Mock()
    timer_hook = Mock()
    timer_doc = Mock()
    ui.metered_copy_proxy_btn = SimpleNamespace(_timer=timer_proxy)
    ui.metered_copy_token_btn = SimpleNamespace(_timer=timer_tok)
    ui.agent_copy_hook_btn = SimpleNamespace(_timer=timer_hook)
    doc_btn = CopyPillButton.alloc().initWithFrame_(F.NSMakeRect(0, 0, 80, 20))
    doc_btn._timer = timer_doc
    ui.details_scroll.documentView().addSubview_(doc_btn)

    del_target = SimpleNamespace(_callback=lambda *a: None)
    ui._metered_price_delete_targets = [del_target]

    cstate = ui.codex_ctrl._codex_ctrl()
    cstate.key_drafts["volcengine"] = "secret"
    cstate.drafts["volcengine"] = {"x": 1}
    cstate.pending_writes["volcengine"] = object()

    ui.shutdown()
    assert ui.app.delegate() is None
    assert ui._details_theme_target._ctrl is None
    assert del_target._callback is None
    assert ui._metered_price_delete_targets == []
    timer_proxy.invalidate.assert_called_once()
    timer_tok.invalidate.assert_called_once()
    timer_hook.invalidate.assert_called_once()
    timer_doc.invalidate.assert_called_once()
    assert doc_btn._timer is None
    assert cstate.key_drafts == {}
    assert cstate.drafts == {}
    assert cstate.pending_writes == {}


def test_p2_11_to_p2_18_polish_and_safety_fixes(tmp_path, monkeypatch):
    from token_plan_monitor.macos import card_metered, window_views
    from token_plan_monitor.macos.card_hover import CardHoverPreviewPanel

    # P2-11: hide count_pill when avail < cw + 48.0
    title_lbl = A.NSTextField.labelWithString_("按量费用")
    title_lbl.setFrame_(F.NSMakeRect(14, 10, 60, 18))  # avail = 60 < 50 + 48
    count_pill = SimpleNamespace(
        _hidden=False,
        isHidden=lambda: count_pill._hidden,
        setHidden_=lambda v: setattr(count_pill, "_hidden", v),
        frame=lambda: F.NSMakeRect(0, 0, 50, 18),
    )
    upd_lbl = A.NSTextField.labelWithString_("upd")
    shell = SimpleNamespace(
        card_metered_count_pill=count_pill,
        card_title=title_lbl,
        card_metered_live_rate_pill=None,
        card_updated=upd_lbl,
    )
    card_metered._layout_metered_footer_and_header_pills(shell, F.NSMakeSize(220, 120), 14.0, 14.0)
    assert count_pill._hidden is True

    # P2-12: CardView.mouseDragged_ passes min_height + 26 when _card_show_agents is True
    captured_min_h = []
    monkeypatch.setattr(
        window_views, "resize_card_frame",
        lambda init, dx, dy, edges, scr, *, min_height: (captured_min_h.append(min_height), (0, 0, 260, min_height))[1],
    )
    cv = window_views.CardView.alloc().initWithFrame_(F.NSMakeRect(0, 0, 260, 140))
    win = A.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        F.NSMakeRect(0, 0, 260, 140), A.NSWindowStyleMaskBorderless, A.NSBackingStoreBuffered, False,
    )
    win.setContentView_(cv)
    cv.owner = SimpleNamespace(
        card_min_height=96,
        card_ctrl=SimpleNamespace(card_min_height=96),
        _card_show_agents=True,
    )
    cv.context_click = False
    cv.press = F.NSMakePoint(0, 0)
    cv.initial_frame = (0, 0, 260, 140)
    cv.resize_edges = frozenset({"bottom"})
    cv.dragged = False
    cv._event_screen_location = lambda ev: F.NSMakePoint(20, 20)
    cv.mouseDragged_(None)
    assert captured_min_h == [122]

    # P2-13: CardHoverPreviewController syncs collectionBehavior and caps badge width
    ui, storage = _make_real_ui(tmp_path)
    ui.create_card()
    ui.render_card()
    ui.card.setCollectionBehavior_(A.NSWindowCollectionBehaviorCanJoinAllSpaces)
    hover = CardHoverPreviewPanel()
    monkeypatch.setattr(
        "token_plan_monitor.macos.card_hover.build_card_hover_preview_data",
        lambda _ui: SimpleNamespace(
            title="Very Long Provider Plan Title",
            badge="Extremely Long Status Badge Overflowing Card Preview Header",
            badge_tone="info",
            rows=[("5h", "88%", "1h")],
            footer="Updated",
        ),
    )
    hover.show_for_card(ui)
    assert hover._panel.collectionBehavior() == ui.card.collectionBehavior()
    pills = [v for v in hover._content.subviews() if hasattr(v, "_label")]
    assert len(pills) == 1
    assert pills[0].frame().size.width <= 300.0 - 24.0 - 80.0 + 0.1
    assert pills[0].frame().origin.x >= 12.0 + 46.0 - 0.1
    assert pills[0]._label.frame().size.width <= pills[0].frame().size.width - 28.0 + 0.1
    hover.teardown()

    # P2-14: agent_island defaults to CanJoinAllSpaces | Stationary | IgnoresCycle | FullScreenAuxiliary
    if ui.agent_island is None:
        ui.island_ctrl.create_agent_island()
    expected_beh = (
        A.NSWindowCollectionBehaviorCanJoinAllSpaces
        | A.NSWindowCollectionBehaviorStationary
        | A.NSWindowCollectionBehaviorIgnoresCycle
        | A.NSWindowCollectionBehaviorFullScreenAuxiliary
    )
    assert (ui.agent_island.collectionBehavior() & expected_beh) == expected_beh

    # P2-15: _settings_current refreshed on plan save/delete & focus_settings_field guard
    from dataclasses import replace as dc_replace

    def fake_save_accounts(accounts, *, credentials_updates=None, deleted_account_ids=(), active_target_id=None, query_account_id=None):
        cur = storage.load_settings()
        storage.save_settings(dc_replace(cur, accounts=tuple(accounts)))
        return None

    ui.monitor.save_accounts = fake_save_accounts
    ui.open_settings("account")
    ui.focus_settings_field("nonexistent_key", shake=True)
    ui.fields["plan_label"].setStringValue_("Plan A")
    ui.fields["ak"].setStringValue_("ak-new")
    ui.fields["sk"].setStringValue_("sk-new")
    ui.plan_enabled_btn.setState_(A.NSControlStateValueOff)
    ui.settings_ctrl.save_settings()
    assert any(a.label == "Plan A" for a in ui._settings_current.effective_accounts())
    ui._confirm_delete_plan_account = lambda title: True
    ui.settings_ctrl.plan_delete_account_action()
    assert not any(a.label == "Plan A" for a in ui._settings_current.effective_accounts())

    # P2-16: apply_appearance_theme syncs button; open_metered_details does not set _just_expanded when already expanded
    sync_calls = []
    ui.details_ctrl._sync_details_theme_button = lambda: sync_calls.append(1)
    ui.apply_appearance_theme("dark")
    assert sync_calls == [1]

    ui.metered_expanded_accounts.add("m1")
    ui.show_details()
    ui.set_view_mode("metered", animate=False)
    ui.details_ctrl.render_details_document = lambda *a, **kw: None  # simulate skipped rebuild
    ui.open_metered_details("m1")
    assert ui._just_expanded_metered_account is None
    assert ui._focus_metered_account_id is None

    # P2-17/18: render_history_document detaches old_table dataSource before clearing sources
    ui.show_history()
    old_table = ui.history_data_table
    if old_table is not None:
        detached = []
        orig_set_ds = old_table.setDataSource_
        old_table.setDataSource_ = lambda ds: (detached.append(ds), orig_set_ds(ds))[1]
        ui.render_history_document()
        assert None in detached

    ui.shutdown()


def test_macos_catalog_parity_env_key_demotion_proxy_protection_and_draft_cleanup(tmp_path, monkeypatch):
    from tests.macos_preview.fixtures import FakeAgentMonitor, FakeMonitor, states

    from token_plan_monitor.core.models import Settings
    from token_plan_monitor.macos.ui import MonitorUI
    from token_plan_monitor.runtime import AppRuntime

    def custom_fetcher(_url, _key):
        return ("fetched-x",)
    storage = _memory_storage(tmp_path)
    storage.save_credentials(Credentials("ak", "sk"))
    storage.save_settings(Settings(provider="volcengine", region="cn-beijing"))
    storage.save_inference_key("real-cloud-key", "volcengine")
    mon = FakeMonitor(states()["agent"], storage)
    rt = AppRuntime(
        storage=storage,
        monitor=mon,
        agent_monitor=FakeAgentMonitor(),
        fetch_model_ids_fn=custom_fetcher,
    )
    ui = MonitorUI(mon, storage, runtime=rt)
    assert ui._fetch_model_ids is custom_fetcher

    ui.open_settings("claude")
    ui.hookup_target = "codex"
    ui._build_claude_page("volcengine", storage.load_settings())
    ui.settings.makeKeyAndOrderFront_(None)

    # 1. Codex env_key refresh resolves os.environ[env_key]
    monkeypatch.setenv("ARK_API_KEY", "sk-env-ark")
    ui.codex_auth_segments.setSelectedSegment_(1)
    ui.codex_ctrl.sync_codex_auth_style()
    ui.fields["codex_base_url"].setStringValue_("https://ark.cn-beijing.volces.com/api/plan/v3")
    started = []
    ui.codex_ctrl._codex_ctrl().start_model_fetch = lambda p, u, k, **_kw: started.append((p, u, k)) or True
    ui.codex_ctrl.refresh_codex_models()
    assert started == [("volcengine", "https://ark.cn-beijing.volces.com/api/plan/v3", "sk-env-ark")]

    # 2. Retired Codex model selection demotes to custom model field instead of index 0 overwrite
    from token_plan_monitor.providers import ClaudeModelOption
    ui._codex_options = (ClaudeModelOption("old-codex-model", "old"),)
    from token_plan_monitor.macos.widgets import set_popup_titles
    set_popup_titles(ui.codex_model_popup, ["old-codex-model"], 0)
    ui.fields["codex_model"].setStringValue_("")
    ui.codex_ctrl._codex_ctrl().drain_catalog_events = lambda: [("volcengine", ("new-codex-1",), None)]
    ui.codex_ctrl._codex_ctrl().last_fetched_url["volcengine"] = "https://ark.cn-beijing.volces.com/api/plan/v3"
    ui.drain_codex_model_catalog()
    assert str(ui.fields["codex_model"].stringValue()) == "old-codex-model"

    # 3. Local proxy token does NOT overwrite real provider keyring key on apply
    from dataclasses import replace as dc_replace
    ui.metered_state = dc_replace(ui.metered_state, proxy_running=True, proxy_port=18123)
    ui.metered_monitor.get_proxy_token = lambda: "local-proxy-tok"
    ui.codex_auth_segments.setSelectedSegment_(0)
    ui.codex_ctrl.sync_codex_auth_style()
    ui.fields["codex_base_url"].setStringValue_("http://127.0.0.1:18123/p/acct1/v1")
    ui.fields["codex_api_key"].setStringValue_("local-proxy-tok")
    ui.fields["codex_model"].setStringValue_("gpt-5-codex")
    ui.codex_path_override = tmp_path / "codex.toml"
    ui._confirm_override = True
    ui.codex_ctrl.apply_codex_config()
    assert storage.load_inference_key("volcengine") == "real-cloud-key"

    # 4. Closing settings clears key_drafts for both Claude and Codex
    ui.runtime.claude_state.key_drafts["bailian"] = "unsaved-claude"
    ui.runtime.codex_state.key_drafts["bailian"] = "unsaved-codex"
    ui.close_settings()
    assert ui.runtime.claude_state.key_drafts == {}
    assert ui.runtime.codex_state.key_drafts == {}

    # 5. NSEventTrackingRunLoopMode defers popup mutation until normal mode & skips stale URL status overwrite
    ui.open_settings("claude")
    ui.hookup_target = "codex"
    ui._build_claude_page("volcengine", storage.load_settings())
    ui.settings.makeKeyAndOrderFront_(None)
    ui.fields["codex_base_url"].setStringValue_("https://ark.cn-beijing.volces.com/api/plan/v3")
    ui.codex_status_label.setStringValue_("current-url-status")
    ui.codex_ctrl._codex_ctrl().drain_catalog_events = lambda: [("volcengine", ("stale-coding-m",), None)]
    ui.codex_ctrl._codex_ctrl().last_fetched_url["volcengine"] = "https://ark.cn-beijing.volces.com/api/coding/v3"
    ui.drain_codex_model_catalog()
    assert str(ui.codex_status_label.stringValue()) == "current-url-status"

    # Tracking-mode deferral on Claude popup
    ui.hookup_target = "claude"
    ui._build_claude_page("bailian", storage.load_settings())
    monkeypatch.setattr("token_plan_monitor.macos.claude_catalog._is_event_tracking_mode", lambda: True)
    ui.claude_ctrl._claude_ctrl().drain_catalog_events = lambda: [("bailian", ("qwen4-deferred",), None)]
    ui.claude_ctrl._claude_ctrl().last_fetched_url["bailian"] = ""
    ui.drain_model_catalog()
    assert getattr(ui, "_pending_claude_popup_apply", None) is not None
    assert "qwen4-deferred" not in [o.id for o in ui._claude_options]
    monkeypatch.setattr("token_plan_monitor.macos.claude_catalog._is_event_tracking_mode", lambda: False)
    ui.claude_ctrl._claude_ctrl().drain_catalog_events = lambda: []
    ui.drain_model_catalog()
    assert getattr(ui, "_pending_claude_popup_apply", None) is None
    assert "qwen4-deferred" in [o.id for o in ui._claude_options]

    # Volcengine Agent Plan manual refresh proceeds without inference api_key or confirm prompt
    ui.hookup_target = "claude"
    ui._build_claude_page("volcengine", storage.load_settings())
    ui.fields["base_url"].setStringValue_("https://ark.cn-beijing.volces.com/api/plan")
    ui.fields["api_key"].setStringValue_("")
    ui.inference_key = None
    ui._claude_key_drafts.pop("volcengine", None)
    ui._confirm_override = lambda _o: (_ for _ in ()).throw(AssertionError("unexpected confirm"))
    cl_started = []
    ui.claude_ctrl._claude_ctrl().start_model_fetch = (
        lambda p, u, k, **kw: cl_started.append((p, u, k, kw.get("manual"), kw.get("proxy_token"))) or True
    )
    ui.claude_ctrl.refresh_models()
    assert cl_started == [("volcengine", "https://ark.cn-beijing.volces.com/api/plan", "", True, "")]

    # Blank base_url warns about URL instead of inference API Key
    ui.fields["base_url"].setStringValue_("")
    ui.ark_plan_popup.selectItemAtIndex_(0)
    ui.claude_ctrl.refresh_models()
    assert "Base URL" in str(ui.model_status_label.stringValue())

    # Claude maybe_auto_fetch without inference key requires active Volcengine snapshot
    ui.fields["base_url"].setStringValue_("https://ark.cn-beijing.volces.com/api/plan")
    ui.ark_plan_popup.selectItemAtIndex_(1)
    cl_started.clear()
    orig_state = ui.state
    ui.state = None
    ui.multi_state = None
    ui.claude_ctrl._maybe_auto_fetch("volcengine")
    assert cl_started == []
    ui.state = orig_state
    ui.claude_ctrl._claude_ctrl().should_auto_fetch = lambda *_a, **_kw: True
    ui.claude_ctrl._maybe_auto_fetch("volcengine")
    assert len(cl_started) == 1

    # Codex manual refresh & auto-fetch without inference key / unset env_key
    monkeypatch.delenv("ARK_API_KEY", raising=False)
    ui.hookup_target = "codex"
    ui._build_claude_page("volcengine", storage.load_settings())
    ui.codex_auth_segments.setSelectedSegment_(1)
    ui.codex_ctrl.sync_codex_auth_style()
    ui.fields["codex_base_url"].setStringValue_("https://ark.cn-beijing.volces.com/api/plan/v3")
    codex_started = []
    ui.codex_ctrl._codex_ctrl().start_model_fetch = (
        lambda p, u, k, **kw: codex_started.append((p, u, k, kw.get("manual"))) or True
    )
    ui.codex_ctrl._codex_ctrl().should_auto_fetch = lambda *_a, **_kw: True
    ui.codex_ctrl.refresh_codex_models()
    assert codex_started == [("volcengine", "https://ark.cn-beijing.volces.com/api/plan/v3", "", True)]
    codex_started.clear()
    ui.codex_ctrl.maybe_auto_fetch_codex("volcengine")
    assert codex_started == [("volcengine", "https://ark.cn-beijing.volces.com/api/plan/v3", "", False)]

    ui.shutdown()
