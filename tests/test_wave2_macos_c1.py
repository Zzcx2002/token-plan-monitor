"""Targeted unit and static tests for Wave 2C1 macOS fixes (safe on Windows)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

from tests.test_macos import fake_cocoa  # noqa: F401


class _MemKeyring:
    def __init__(self):
        self._data = {}

    def get_password(self, service, account):
        return self._data.get((service, account))

    def set_password(self, service, account, password):
        self._data[(service, account)] = password

    def delete_password(self, service, account):
        self._data.pop((service, account), None)


def _make_ui(tmp_path):
    from token_plan_monitor.core.models import MonitorViewState
    from token_plan_monitor.core.storage import Storage
    from token_plan_monitor.macos.ui import MonitorUI

    mon = SimpleNamespace(
        get_state=lambda: MonitorViewState(),
        refresh_if_due=lambda: None,
        request_refresh=lambda: None,
        stop=lambda: None,
        on_state=None,
        notifier=None,
    )
    storage = Storage(tmp_path, _MemKeyring())
    return MonitorUI(mon, storage)


def test_claude_settings_proxy_button_relayout_and_key_views(fake_cocoa, tmp_path):  # noqa: F811
    from token_plan_monitor.core.models import Settings
    from token_plan_monitor.metered.models import MeteredAccountConfig, MeteredAccountState, MeteredViewState

    ui = _make_ui(tmp_path)
    ui.claude_regions = {}
    ui.fields = {}
    ui.field_wells = {}
    ui.settings_key_order = {}
    ui.settings_messages = {}
    ui._model_popups = {}
    ui.claude_advanced_expanded = False
    ui.settings_ctrl.settings_document = lambda page: (
        fake_cocoa.A.NSView.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 560, 600)),
        560,
        520,
    )
    ui.claude_feedback = fake_cocoa.A.NSTextField.labelWithString_("")
    ui.settings_ctrl.update_settings_key_order = lambda: None
    ui.metered_state = MeteredViewState(accounts=(), proxy_running=False)

    ui._build_claude_page("volcengine", Settings(provider="volcengine"))
    assert ui.claude_proxy_btn.isHidden() is True
    assert ui.claude_proxy_btn not in ui.settings_key_order["claude"]
    card_h_off = ui._claude_conn_card.frame().size.height
    model_y_off = ui.model_popup.frame().origin.y

    # Turn proxy on mid-session: card grows by 28, 主模型 shifts down by 28, button enters key_views.
    ui.metered_state = MeteredViewState(
        accounts=(MeteredAccountState(config=MeteredAccountConfig(account_id="ds", provider="deepseek", label="DS")),),
        proxy_running=True,
    )
    assert ui._refresh_claude_proxy_button() is True
    assert ui.claude_proxy_btn.isHidden() is False
    assert ui.claude_proxy_btn in ui.settings_key_order["claude"]
    assert ui._claude_conn_card.frame().size.height == card_h_off + 28
    assert ui.model_popup.frame().origin.y == model_y_off + 28

    # Turn proxy off mid-session: reverts height, y, and key_views.
    ui.metered_state = MeteredViewState(accounts=(), proxy_running=False)
    assert ui._refresh_claude_proxy_button() is False
    assert ui.claude_proxy_btn.isHidden() is True
    assert ui.claude_proxy_btn not in ui.settings_key_order["claude"]
    assert ui._claude_conn_card.frame().size.height == card_h_off
    assert ui.model_popup.frame().origin.y == model_y_off


def test_agent_island_toggle_enables_and_common_modes_and_no_dup_geometry(fake_cocoa, tmp_path, monkeypatch):  # noqa: F811
    from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentPreferences, AgentSession

    monkeypatch.setattr(fake_cocoa.A, "NSWindowCollectionBehaviorFullScreenAuxiliary", 256, raising=False)

    ui = _make_ui(tmp_path)
    ui.agent_preferences = AgentPreferences(enabled=False, show_floating_island=False)
    ui.agent_monitor = SimpleNamespace(update_preferences=lambda prefs: None)
    ui.render_agent_island = lambda animate=True: None

    ui.toggle_agent_island_pref()
    assert ui.agent_preferences.show_floating_island is True
    assert ui.agent_preferences.enabled is True

    ui.toggle_agent_island_pref()
    assert ui.agent_preferences.show_floating_island is False
    assert ui.agent_preferences.enabled is True

    # Check NSRunLoopCommonModes registration for hover/leave timers.
    added_timers = []

    class _FakeTimer:
        def __init__(self, interval):
            self.interval = interval
            self.invalidated = False

        def invalidate(self):
            self.invalidated = True

    class _FakeRunLoop:
        def addTimer_forMode_(self, timer, mode):
            added_timers.append((timer, mode))

    fake_cocoa.F.NSRunLoopCommonModes = "NSRunLoopCommonModes"
    monkeypatch.setattr(
        fake_cocoa.F,
        "NSRunLoop",
        SimpleNamespace(mainRunLoop=lambda: _FakeRunLoop()),
        raising=False,
    )
    monkeypatch.setattr(
        fake_cocoa.F,
        "NSTimer",
        SimpleNamespace(scheduledTimerWithTimeInterval_repeats_block_=lambda interval, rep, blk: _FakeTimer(interval)),
        raising=False,
    )
    ui._live_ui = True
    ui._island_expanded = False
    ui._on_island_mouse_entered()
    assert added_timers[-1][0].interval == 0.18
    assert added_timers[-1][1] == "NSRunLoopCommonModes"

    ui._island_expanded = True
    ui._island_pinned = False
    ui._on_island_mouse_exited()
    assert added_timers[-1][1] == "NSRunLoopCommonModes"

    # Check no duplicate _compute_island_geometry on initial appearance.
    ui.agent_preferences = AgentPreferences(enabled=True, show_floating_island=True)
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    ui.agent_snapshot = AgentActivitySnapshot(
        sessions=(
            AgentSession(
                agent_id="claude_code",
                label="repo",
                phase="running",
                source="hook",
                session_key="s1",
                started_at=now - timedelta(seconds=5),
                updated_at=now,
            ),
        ),
    )
    ui.create_agent_island()
    ui.agent_island.orderOut_(None)
    calls = []
    orig_compute = ui.island_ctrl._compute_island_geometry

    def _spy(sessions):
        calls.append(len(sessions))
        return orig_compute(sessions)

    monkeypatch.setattr(ui.island_ctrl, "_compute_island_geometry", _spy)
    ui.render_agent_island = ui.island_ctrl.render_agent_island
    ui.render_agent_island(animate=False)
    assert len(calls) == 1


def test_stacked_breakdown_bar_falls_back_to_total_tokens(fake_cocoa):  # noqa: F811
    from token_plan_monitor.macos.metered_views import StackedBreakdownBar
    from token_plan_monitor.metered.models import ModelCostSummary, TokenUsageBreakdown

    bar = StackedBreakdownBar.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 200, 10))
    rows = (
        ModelCostSummary(
            model="unpriced-a",
            usage=TokenUsageBreakdown(300, 100, 400, 0, 0, 1),
            cost=Decimal("0"),
            currency="CNY",
            has_unpriced=True,
        ),
        ModelCostSummary(
            model="unpriced-b",
            usage=TokenUsageBreakdown(100, 100, 200, 0, 0, 1),
            cost=Decimal("0"),
            currency="CNY",
            has_unpriced=True,
        ),
    )
    bar.set_rows(rows)
    assert len(bar._segments) == 2


def test_metered_settings_query_error_alerts_and_in_place_price_count(fake_cocoa, tmp_path, monkeypatch):  # noqa: F811
    from token_plan_monitor.core.models import QueryError
    from token_plan_monitor.metered.models import MeteredAccountConfig, MeteredPreferences

    ui = _make_ui(tmp_path)
    alerts = []
    monkeypatch.setitem(ui.metered_delete_account_action.__globals__, "alert", lambda msg, title="": alerts.append((msg, title)))
    monkeypatch.setitem(ui.metered_add_price_action.__globals__, "alert", lambda msg, title="": alerts.append((msg, title)))

    # 1. metered_delete_account_action catches QueryError
    ui.settings_messages = {}
    ui.settings_page = "metered"
    ui._metered_selected_id = "ds"
    ui._confirm_delete_metered_account = lambda sid: True
    ui.settings_ctrl.show_form_message = lambda msg, tone="neutral": None
    monkeypatch.setattr(ui.storage, "load_metered_preferences", lambda: (_ for _ in ()).throw(QueryError("disk locked")))
    ui.metered_delete_account_action()
    assert alerts and "disk locked" in alerts[-1][0]

    # 2. metered_add_price_action catches QueryError and updates count label in place on success
    ui.fields = {}
    ui.field_wells = {}
    ui.fields["m_price_prefix"] = fake_cocoa.A.NSTextField.labelWithString_("deepseek-chat")
    ui.fields["m_price_in"] = fake_cocoa.A.NSTextField.labelWithString_("2.0")
    ui.fields["m_price_out"] = fake_cocoa.A.NSTextField.labelWithString_("3.0")
    ui.fields["m_currency"] = fake_cocoa.A.NSTextField.labelWithString_("CNY")
    ui._metered_form_provider = "deepseek"
    ui.metered_price_count_label = fake_cocoa.A.NSTextField.labelWithString_("已保存自定义单价：0 条")
    ui.show_form_message = lambda msg, tone="neutral": None
    ui.metered_monitor = SimpleNamespace(update_preferences=lambda prefs, pricing_overrides=None: None)

    monkeypatch.setitem(ui.metered_add_price_action.__globals__, "save_custom_price_rule", lambda s, r: (_ for _ in ()).throw(QueryError("write failed")))
    ui.metered_add_price_action()
    assert alerts and "write failed" in alerts[-1][0]

    rebuilt = []
    monkeypatch.setattr(ui.metered_settings_ctrl, "_build_metered_page", lambda **kw: rebuilt.append(kw))
    monkeypatch.setattr(ui.settings_ctrl, "show_settings_page", lambda page: None)
    monkeypatch.setitem(ui.metered_add_price_action.__globals__, "save_custom_price_rule", lambda s, r: (r,))
    monkeypatch.setattr(ui.storage, "load_metered_preferences", lambda: MeteredPreferences())
    ui.metered_add_price_action()
    assert len(rebuilt) == 1

    # 3. build_metered_proxy_url used in _build_metered_account_card
    acct = MeteredAccountConfig(account_id="ds", provider="deepseek", label="DS", base_url="https://api.deepseek.com/v1")
    prefs = MeteredPreferences(accounts=(acct,))
    ui.storage.save_metered_preferences(prefs)
    body = fake_cocoa.A.NSView.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 560, 600))
    from token_plan_monitor.metered.providers import get_metered_provider
    ui._build_metered_account_card(body, 560, 520, prefs, list(prefs.accounts), acct, "deepseek", get_metered_provider("deepseek"), [])
    assert ui.metered_copy_proxy_btn._copy_text.endswith("/p/ds/v1")


def test_short_drag_5px_sets_card_view_dragged_and_skips_details(fake_cocoa):  # noqa: F811
    from token_plan_monitor.macos.agent_widgets import AgentChipView
    from token_plan_monitor.macos.card_plans import StackedPlanRowView
    from token_plan_monitor.macos.window_views import CardView

    class _Win:
        def __init__(self):
            self._origin = fake_cocoa.Pt(100, 200)

        def frame(self):
            return fake_cocoa.Rect(self._origin.x, self._origin.y, 320, 140)

        def convertPointToScreen_(self, pt):
            return fake_cocoa.Pt(self._origin.x + pt.x, self._origin.y + pt.y)

        def setFrameOrigin_(self, pt):
            self._origin = pt

        def screen(self):
            return None

    win = _Win()
    opened = []
    clamped = []
    owner = SimpleNamespace(
        view_mode="plan",
        state=SimpleNamespace(status="ok"),
        details_ctrl=SimpleNamespace(show_details=lambda: opened.append("details")),
        card_ctrl=SimpleNamespace(
            card_min_height=100,
            clamp_and_save_card=lambda: clamped.append("clamped"),
            hide_hover_preview=lambda animate=False: None,
        ),
    )
    card_view = CardView.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 320, 140))
    card_view.owner = owner
    card_view.window = lambda: win
    # Simulate stale NSEvent.mouseLocation() (same as drag time) to prove CardView uses press event screen pos.
    card_view._mouse_location = lambda: fake_cocoa.Pt(125, 214)

    def _ev(x, y):
        return SimpleNamespace(
            locationInWindow=lambda: fake_cocoa.Pt(x, y),
            modifierFlags=lambda: 0,
            window=lambda: win,
        )

    row = StackedPlanRowView.alloc().initWithFrame_(fake_cocoa.Rect(14, 34, 240, 28))
    card_view.addSubview_(row)
    row._target_id = "p1"
    row._is_active = True
    row._on_open_details = lambda: opened.append("row-details")

    row.mouseDown_(_ev(20, 14))
    row.mouseDragged_(_ev(25, 14))  # exact 5px drag
    assert card_view.dragged is True
    row.mouseUp_(_ev(25, 14))
    assert clamped == ["clamped"]
    assert opened == []

    chip = AgentChipView.alloc().initWithFrame_(fake_cocoa.Rect(14, 100, 100, 22))
    card_view.addSubview_(chip)
    chip._on_click = lambda: opened.append("chip-details")
    chip.mouseDown_(_ev(20, 14))
    chip.mouseDragged_(_ev(25, 14))  # exact 5px drag
    assert card_view.dragged is True
    chip.mouseUp_(_ev(25, 14))
    assert opened == []


def test_appearance_effect_view_and_card_and_island_wiring(fake_cocoa, tmp_path, monkeypatch):  # noqa: F811
    from token_plan_monitor.macos.window_views import AppearanceEffectView

    calls = []
    view = AppearanceEffectView.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 100, 100))
    view._on_appearance_change = lambda: calls.append("applied")

    queued = []
    monkeypatch.setattr(fake_cocoa.F, "NSThread", SimpleNamespace(isMainThread=lambda: True), raising=False)
    view.viewDidChangeEffectiveAppearance()
    assert calls == ["applied"]

    monkeypatch.setattr(fake_cocoa.F, "NSThread", SimpleNamespace(isMainThread=lambda: False), raising=False)
    monkeypatch.setattr(
        fake_cocoa.F,
        "NSOperationQueue",
        SimpleNamespace(mainQueue=lambda: SimpleNamespace(addOperationWithBlock_=lambda blk: queued.append(blk))),
        raising=False,
    )
    view.viewDidChangeEffectiveAppearance()
    assert len(queued) == 1
    queued[0]()
    assert calls == ["applied", "applied"]

    ui = _make_ui(tmp_path)
    monkeypatch.setattr(fake_cocoa.A, "NSWindowCollectionBehaviorFullScreenAuxiliary", 256, raising=False)
    ui.create_card()
    ui._ensure_card_subviews()
    assert isinstance(ui.materials[0], AppearanceEffectView)
    assert ui.materials[0]._on_appearance_change == ui.apply_materials

    ui.create_agent_island()
    assert ui.island_view._shell_layer is not None
    assert ui.island_content_view is ui.island_view.content_view
    assert ui.agent_island.appearance() == fake_cocoa.A.NSAppearanceNameDarkAqua
    ui.apply_island_materials()


def test_motion_preserves_anchor_point_with_transform3d(fake_cocoa, monkeypatch):  # noqa: F811
    from token_plan_monitor.macos import motion as M

    monkeypatch.setattr(M, "prefers_reduced_motion", lambda: False)

    class _Anim:
        def __init__(self, key_path=""):
            self._kp = key_path

        @classmethod
        def animationWithKeyPath_(cls, kp):
            return cls(kp)

        @classmethod
        def animation(cls):
            return cls("group")

        def keyPath(self):
            return self._kp

        def setFromValue_(self, v): pass
        def setToValue_(self, v): pass
        def setDuration_(self, d): pass
        def setTimingFunction_(self, t): pass
        def setRemovedOnCompletion_(self, b): pass
        def setAnimations_(self, a): pass
        def setMass_(self, m): pass
        def setStiffness_(self, s): pass
        def setDamping_(self, d): pass
        def settlingDuration(self): return 0.2
        def setRepeatCount_(self, r): pass

    monkeypatch.setattr(M.Quartz, "CABasicAnimation", _Anim, raising=False)
    monkeypatch.setattr(M.Quartz, "CASpringAnimation", _Anim, raising=False)
    monkeypatch.setattr(M.Quartz, "CAAnimationGroup", _Anim, raising=False)
    monkeypatch.setattr(
        M.Quartz,
        "CAMediaTimingFunction",
        SimpleNamespace(functionWithControlPoints____=lambda *a: ("bezier", a), functionWithName_=lambda n: n),
        raising=False,
    )
    monkeypatch.setattr(M.Quartz, "kCAMediaTimingFunctionLinear", "linear", raising=False)
    monkeypatch.setattr(M.Quartz, "kCAMediaTimingFunctionEaseInEaseOut", "ease", raising=False)
    monkeypatch.setattr(M.Quartz, "CATransform3DMakeTranslation", lambda dx, dy, dz: ("trans", dx, dy), raising=False)
    monkeypatch.setattr(M.Quartz, "CATransform3DScale", lambda t, sx, sy, sz: ("scale", t, sx, sy), raising=False)
    monkeypatch.setattr(M.Quartz, "CATransform3DRotate", lambda t, a, x, y, z: ("rot", t, a), raising=False)
    monkeypatch.setattr(M.Quartz, "CATransform3DTranslate", lambda t, dx, dy, dz: ("trans2", t, dx, dy), raising=False)
    monkeypatch.setattr(M.Quartz, "CATransform3DIdentity", "identity", raising=False)
    monkeypatch.setattr(
        M.F,
        "NSValue",
        SimpleNamespace(valueWithCATransform3D_=lambda v: ("val", v)),
        raising=False,
    )

    class _Layer:
        def __init__(self):
            self._frame = fake_cocoa.Rect(10, 20, 120, 40)
            self._bounds = fake_cocoa.Rect(0, 0, 120, 40)
            self._anchor = fake_cocoa.Pt(0.0, 0.0)
            self._anims = {}
            self._delegate = None

        def frame(self):
            return self._frame

        def setFrame_(self, f):
            self._frame = f

        def bounds(self):
            return self._bounds

        def anchorPoint(self):
            return self._anchor

        def setAnchorPoint_(self, pt):
            self._anchor = pt

        def isGeometryFlipped(self):
            return True

        def addAnimation_forKey_(self, anim, key):
            self._anims[key] = anim

        def animationForKey_(self, key):
            return self._anims.get(key)

        def removeAnimationForKey_(self, key):
            self._anims.pop(key, None)

        def delegate(self):
            return self._delegate

    layer = _Layer()

    M.animate_scale_release(layer, 0.97)
    M.animate_entrance(layer, dx=4.0, dy=-6.0, from_scale=0.95)
    M.animate_spring_scale(layer, from_scale=0.94)
    M.animate_badge_bump(layer)
    M.animate_chevron_rotate(layer, expanded=True)

    ap = layer.anchorPoint()
    assert (ap.x, ap.y) == (0.0, 0.0)
    assert layer.animationForKey_("motion.press").keyPath() == "transform"
    assert layer.animationForKey_("motion.spring-scale").keyPath() == "transform"
    assert layer.animationForKey_("motion.chevron").keyPath() == "transform"

    layer._delegate = object()
    M.set_spin_animation(layer, True)
    assert (layer.anchorPoint().x, layer.anchorPoint().y) == (0.5, 0.5)
    M.set_spin_animation(layer, False)
    assert (layer.anchorPoint().x, layer.anchorPoint().y) == (0.0, 0.0)


def test_view_menu_labels_and_card_min_height_and_updated_font(fake_cocoa, tmp_path, monkeypatch):  # noqa: F811
    from token_plan_monitor.core.models import CARD_MIN_HEIGHT
    from token_plan_monitor.macos.window_views import build_macos_main_menu
    from token_plan_monitor.metered.models import MeteredAccountConfig, MeteredAccountState, MeteredViewState

    class _Menu:
        def __init__(self, title=""):
            self._title = title
            self._items = []

        def addItem_(self, item):
            self._items.append(item)

        def itemArray(self):
            return list(self._items)

    class _MenuItem:
        def __init__(self, title="", action=None, key=""):
            self._title = title
            self._sub = None
            self._sep = False

        @classmethod
        def separatorItem(cls):
            it = cls()
            it._sep = True
            return it

        def setSubmenu_(self, sub):
            self._sub = sub

        def setTarget_(self, target):
            pass

        def setRepresentedObject_(self, obj):
            pass

        def submenu(self):
            return self._sub

        def title(self):
            return self._title

        def isSeparatorItem(self):
            return self._sep

    monkeypatch.setattr(
        fake_cocoa.A,
        "NSMenu",
        SimpleNamespace(alloc=lambda: SimpleNamespace(
            init=lambda: _Menu(),
            initWithTitle_=lambda t: _Menu(t),
        )),
        raising=False,
    )
    monkeypatch.setattr(
        fake_cocoa.A,
        "NSMenuItem",
        SimpleNamespace(
            alloc=lambda: SimpleNamespace(initWithTitle_action_keyEquivalent_=lambda t, a, k: _MenuItem(t, a, k)),
            separatorItem=lambda: _MenuItem.separatorItem(),
        ),
        raising=False,
    )

    ui = _make_ui(tmp_path)
    captured_menu = []
    ui.app = SimpleNamespace(setMainMenu_=lambda m: captured_menu.append(m), mainMenu=lambda: captured_menu[-1])
    build_macos_main_menu(ui)
    menu = ui.app.mainMenu()
    view_sub = next(it.submenu() for it in menu.itemArray() if it.title() == "视图")
    titles = [it.title() for it in view_sub.itemArray() if not it.isSeparatorItem()]
    assert "切换到套餐视图" in titles
    assert "切换到按量视图" in titles
    assert "套餐历史" not in titles
    assert "按量历史" not in titles

    ui.quota_style = "ring"
    ui.view_mode = "metered"
    assert ui.card_min_height == CARD_MIN_HEIGHT

    from token_plan_monitor.macos import theme as T

    ui.create_card()
    ui._ensure_card_subviews()
    ui.card_updated.setFont_(T.sized_font(20, "bold"))
    ui.metered_state = MeteredViewState(
        accounts=(MeteredAccountState(config=MeteredAccountConfig(account_id="ds", provider="deepseek", label="DS")),),
        updated_at=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
    )
    ui.render_card()
    assert ui.card_updated.font() == ui.card_default_fonts[2]


def test_card_plans_and_agent_widgets_dedup_helpers(fake_cocoa, tmp_path, monkeypatch):  # noqa: F811
    from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentSession
    from token_plan_monitor.agent.presentation import agent_chips, format_agent_chip_meta
    from token_plan_monitor.core.models import MonitorViewState
    from token_plan_monitor.core.plan_presentation import plan_aggregate_status_meta
    from token_plan_monitor.core.plan_profiles import MultiPlanViewState
    from token_plan_monitor.macos.agent_widgets import AgentStripView
    from token_plan_monitor.macos.card_plans import render_stacked_card

    ui = _make_ui(tmp_path)
    monkeypatch.setattr(fake_cocoa.A, "NSWindowCollectionBehaviorFullScreenAuxiliary", 256, raising=False)
    ui.create_card()
    ui._ensure_card_subviews()
    items = (
        MonitorViewState(target_id="a", provider="claude", account_label="A", status="error", error="err"),
        MonitorViewState(target_id="b", provider="codex", account_label="B", status="ok"),
    )
    ui.multi_state = MultiPlanViewState(items=items, active_target_id="a")
    render_stacked_card(ui, False)
    expected_text, _ = plan_aggregate_status_meta(ui.multi_state)
    assert ui.card_status.stringValue() == expected_text

    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    snap = AgentActivitySnapshot(
        sessions=(
            AgentSession(
                agent_id="claude_code",
                label="repo",
                phase="running",
                source="hook",
                session_key="s1",
                started_at=now - timedelta(seconds=3),
                updated_at=now,
            ),
        ),
    )
    strip = AgentStripView.alloc().initWithFrame_(fake_cocoa.Rect(0, 0, 300, 24))
    strip.update(snap, visible=True, include_idle=False, animate=False)
    chips, _ = agent_chips(snap, max_visible=2, include_idle=False)
    exp_text, exp_tip = format_agent_chip_meta(chips[0])
    assert strip._chips[0]._label.stringValue() == exp_text
    assert strip._chips[0].toolTip() == exp_tip
