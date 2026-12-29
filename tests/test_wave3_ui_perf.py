"""Targeted performance & caching regression tests for Wave 3C (Windows & macOS UI)."""
from __future__ import annotations

import importlib
import sys
import tkinter as tk
from datetime import UTC, datetime
from types import ModuleType, SimpleNamespace

import pytest

from token_plan_monitor.agent.models import AgentActivitySnapshot, AgentPreferences, AgentSession
from token_plan_monitor.core.appearance import DARK, LIGHT
from token_plan_monitor.core.models import MonitorViewState, QuotaWindow, UsageSnapshot
from token_plan_monitor.core.presentation import quota_display


def _sample_state() -> MonitorViewState:
    now = datetime.now(UTC)
    snap = UsageSnapshot(
        plan_type="coding_plan",
        queried_at=now,
        windows=(
            QuotaWindow(kind="five_hour", used_percent=25.0, reset_at=None),
            QuotaWindow(kind="weekly", used_percent=40.0, reset_at=None),
        ),
    )
    return MonitorViewState(status="ok", snapshot=snap, last_attempt_at=now)


@pytest.fixture
def macos_stubs(monkeypatch):
    """Provide minimal AppKit/Foundation/Quartz stubs when running on non-macOS hosts."""
    if "AppKit" in sys.modules:
        yield
        return

    class _AnyObj:
        def __call__(self, *_a, **_kw):
            return _AnyObj()

        def __getattr__(self, name):
            if name.startswith("__") and name.endswith("__"):
                raise AttributeError(name)
            return _AnyObj()

        def __add__(self, _other):
            return 0

        def __radd__(self, _other):
            return 0

    class _AnyMeta(type):
        def __getattr__(cls, name):
            if name.startswith("__") and name.endswith("__"):
                raise AttributeError(name)
            return _AnyObj()

    class _AnyClass(metaclass=_AnyMeta):
        def __init__(self, *_a, **_kw):
            pass

        def __add__(self, _other):
            return 0

        def __radd__(self, _other):
            return 0

    class _AnyAttrModule(ModuleType):
        def __getattr__(self, name):
            if name == "__path__":
                raise AttributeError(name)
            val = type(name, (_AnyClass,), {}) if name[:1].isupper() else _AnyObj()
            setattr(self, name, val)
            return val

    before_mods = set(sys.modules)
    for mod_name in ("AppKit", "Foundation", "Quartz", "Cocoa", "objc", "UserNotifications"):
        mod = _AnyAttrModule(mod_name)
        if mod_name == "AppKit":
            mod.NSViewMinXMargin = 1
            mod.NSViewMaxXMargin = 2
            mod.NSViewWidthSizable = 4
            mod.NSControlStateValueOn = 1
            mod.NSControlStateValueOff = 0
            mod.NSStringDrawingUsesLineFragmentOrigin = 1
            mod.NSStringDrawingUsesFontLeading = 2
            mod.NSWindowDidUpdateNotification = "NSWindowDidUpdateNotification"
            mod.NSView = type("NSView", (), {})
            mod.NSPanel = type("NSPanel", (), {})
            mod.NSWindow = type("NSWindow", (), {})
            mod.NSSegmentedControl = type("NSSegmentedControl", (), {})
            mod.NSButton = type("NSButton", (), {})
            mod.NSTextField = type("NSTextField", (), {})
        monkeypatch.setitem(sys.modules, mod_name, mod)
    try:
        yield
    finally:
        macos_pkg = sys.modules.get("token_plan_monitor.macos")
        for mod_name in list(sys.modules):
            if mod_name not in before_mods and mod_name.startswith("token_plan_monitor.macos."):
                sys.modules.pop(mod_name, None)
                if macos_pkg is not None:
                    sub = mod_name.removeprefix("token_plan_monitor.macos.")
                    if "." not in sub and hasattr(macos_pkg, sub):
                        delattr(macos_pkg, sub)
        if "token_plan_monitor.macos" not in before_mods and "token_plan_monitor.macos" in sys.modules:
            sys.modules.pop("token_plan_monitor.macos", None)
            root_pkg = sys.modules.get("token_plan_monitor")
            if root_pkg is not None and hasattr(root_pkg, "macos"):
                delattr(root_pkg, "macos")
        importlib.invalidate_caches()


def test_quota_card_photo_cache_reuse_and_lru_eviction(tk_root, monkeypatch):
    from token_plan_monitor.ui_tk.quota_card import QuotaCard

    card = QuotaCard(tk_root, LIGHT.colors, "Microsoft YaHei UI", quota_style="default")
    card.pack()
    state = _sample_state()
    display = quota_display(state)
    card.state = state
    card.display = display

    monkeypatch.setattr(card, "winfo_width", lambda: 340)
    monkeypatch.setattr(card, "winfo_height", lambda: 140)

    card.draw()
    initial_cache_len = len(card._photo_cache)
    assert initial_cache_len > 0

    alloc_calls = 0
    orig_cached = card.cached_photo

    def counting_cached(kind, width, height, visual_key, builder):
        nonlocal alloc_calls

        def wrapped_builder():
            nonlocal alloc_calls
            alloc_calls += 1
            return builder()

        return orig_cached(kind, width, height, visual_key, wrapped_builder)

    monkeypatch.setattr(card, "cached_photo", counting_cached)

    # Second draw with identical state/size/theme must reuse all cached PhotoImages.
    card.draw()
    assert alloc_calls == 0

    # Theme change must miss cache and allocate new themed PhotoImages.
    card.colors = DARK.colors
    card.draw()
    assert alloc_calls > 0

    # Bounded LRU eviction caps cache at _PHOTO_CACHE_MAX.
    for idx in range(card._PHOTO_CACHE_MAX + 25):
        card.cached_photo("test", 10, 10, idx, lambda: object())
    assert len(card._photo_cache) == card._PHOTO_CACHE_MAX


def test_scrollable_body_incremental_bind_and_debounced_wrap(tk_root, monkeypatch):
    from token_plan_monitor.ui_tk.tk_containers import ScrollableBody

    body = ScrollableBody(tk_root, LIGHT.colors)
    lbl1 = tk.Label(body.content, text="Hello world " * 5, wraplength=100)
    lbl1.pack()
    body._bind_children()

    assert lbl1 in body._bound
    assert lbl1 in body._bound_leaves

    # Subsequent _bind_children skips already-bound leaf widgets without re-binding.
    bind_calls = 0
    orig_bind = lbl1.bind

    def spy_bind(*args, **kwargs):
        nonlocal bind_calls
        bind_calls += 1
        return orig_bind(*args, **kwargs)

    monkeypatch.setattr(lbl1, "bind", spy_bind)
    body._bind_children()
    assert bind_calls == 0

    # Destroy cleans up _bound and _bound_leaves.
    lbl1.destroy()
    assert lbl1 not in body._bound
    assert lbl1 not in body._bound_leaves

    # Debounced _wrap_labels schedules a single timer on rapid <Configure> bursts.
    after_calls = 0
    orig_after = body.after

    def spy_after(ms, func=None, *args):
        nonlocal after_calls
        after_calls += 1
        return orig_after(ms, func, *args)

    monkeypatch.setattr(body, "after", spy_after)
    evt = SimpleNamespace(widget=body.content)
    body._wrap_labels(evt)
    first_id = body._wrap_pending
    body._wrap_labels(evt)
    assert after_calls == 2
    assert body._wrap_pending is not None
    assert body._wrap_pending != first_id

    # _apply_wrap runs at most a single initial update_idletasks() when nothing wraps.
    idle_calls = 0
    monkeypatch.setattr(body.content, "winfo_width", lambda: 300)

    def count_idle():
        nonlocal idle_calls
        idle_calls += 1

    monkeypatch.setattr(body, "update_idletasks", count_idle)
    body._apply_wrap()
    assert idle_calls <= 1


def test_floating_menu_reuses_shared_font_and_dead_ttk_styles_removed(tk_root):
    from token_plan_monitor.ui_tk import tk_ttk_styles
    from token_plan_monitor.ui_tk.popup_menu import FloatingMenu, MenuAction

    menu_a = FloatingMenu(
        tk_root,
        colors=LIGHT.colors,
        font_family="Microsoft YaHei UI",
        items=[MenuAction("a", "Action A", lambda: None)],
    )
    menu_b = FloatingMenu(
        tk_root,
        colors=LIGHT.colors,
        font_family="Microsoft YaHei UI",
        items=[MenuAction("b", "Action B", lambda: None)],
    )
    assert menu_a._title_font is menu_b._title_font
    assert menu_a._item_font is menu_b._item_font
    assert menu_a._value_font is menu_b._value_font

    # Dead ttk combobox helpers were removed, while configure_scrollbars remains intact.
    assert not hasattr(tk_ttk_styles, "configure_combobox")
    assert not hasattr(tk_ttk_styles, "combobox_palette")
    assert hasattr(tk_ttk_styles, "configure_scrollbars")


def test_macos_position_card_skips_unchanged_frame(macos_stubs, monkeypatch):
    from token_plan_monitor.macos import card_layout

    class FakeRect:
        def __init__(self, x, y, w, h):
            self.origin = SimpleNamespace(x=x, y=y)
            self.size = SimpleNamespace(width=w, height=h)

    class FakeCard:
        def __init__(self):
            self._frame = FakeRect(100.0, 200.0, 320.0, 130.0)
            self.set_calls = 0
            self.anim_calls = 0

        def frame(self):
            return self._frame

        def isVisible(self):
            return True

        def setFrame_display_(self, target, display):
            self.set_calls += 1

        def setFrame_display_animate_(self, target, display, anim):
            self.anim_calls += 1

    monkeypatch.setattr(
        card_layout.A,
        "NSScreen",
        SimpleNamespace(screens=lambda: [SimpleNamespace(visibleFrame=lambda: FakeRect(0, 0, 1440, 900))]),
    )
    monkeypatch.setattr(card_layout, "resolve_card_base_height", lambda _self, h, _p: (130, False, False))
    monkeypatch.setattr(card_layout, "fit_card_size", lambda _x, _y, w, h, _s, min_height=0: (320, 130))
    monkeypatch.setattr(card_layout, "clamp_card", lambda _x, _y, _w, _h, _s: (100, 200))
    monkeypatch.setattr(card_layout, "rect", lambda x, y, w, h: FakeRect(x, y, w, h))

    from dataclasses import dataclass

    @dataclass
    class _Prefs:
        x: int
        y: int
        width: int
        height: int

    host = card_layout.CardLayoutMixin()
    host.card = FakeCard()
    host.card_min_height = 130
    host.preferences = _Prefs(x=100, y=200, width=320, height=130)

    host.position_card(animate=False)
    assert host.card.set_calls == 0
    assert host.card.anim_calls == 0


def test_macos_agent_island_signature_guard_skips_redundant_rebuild(macos_stubs):
    from token_plan_monitor.macos.agent_island import AgentIslandController

    session = AgentSession(
        agent_id="claude",
        label="Claude",
        phase="running",
        source="hook",
        session_key="s1",
        detail="working",
    )

    class FakeIsland(AgentIslandController):
        def __init__(self):
            object.__setattr__(self, "_ui", self)
            self.agent_island = SimpleNamespace(isVisible=lambda: True)
            self.island_view = SimpleNamespace(setAccessibilityLabel_=lambda _s: None)
            self.agent_preferences = AgentPreferences(enabled=True, show_floating_island=True)
            self.agent_snapshot = AgentActivitySnapshot(sessions=(session,))
            self._island_expanded = False
            self.theme_mode = "light"
            self.layout_calls = 0
            self.clock_calls = 0

        def _island_sessions(self):
            return self.agent_snapshot.sessions

        def _compute_island_geometry(self, _sessions):
            return 220.0, 32.0

        def _layout_island_contents(self, width, height, sessions, *, visible=None):
            self.layout_calls += 1

        def apply_island_materials(self):
            pass

        def _position_agent_island(self, width, height, *, animate=False, redock=False):
            pass

        def sync_agent_island_visibility(self, *, animate=True, geometry=None):
            pass

        def refresh_agent_island_clock(self):
            self.clock_calls += 1

    island = FakeIsland()
    island.render_agent_island()
    assert island.layout_calls == 1
    assert island.clock_calls == 0

    # Unchanged tick skips _layout_island_contents and refreshes clock only.
    island.render_agent_island()
    assert island.layout_calls == 1
    assert island.clock_calls == 1

    # Phase change invalidates signature and rebuilds.
    island.agent_snapshot = AgentActivitySnapshot(
        sessions=(AgentSession(
            agent_id="claude",
            label="Claude",
            phase="waiting_approval",
            source="hook",
            session_key="s1",
            detail="working",
        ),)
    )
    island.render_agent_island()
    assert island.layout_calls == 2


def test_macos_details_document_signature_guard(macos_stubs, monkeypatch):
    from token_plan_monitor.macos import details_window

    begin_calls = 0
    end_calls = 0

    def fake_begin(_scroll):
        nonlocal begin_calls
        begin_calls += 1
        return SimpleNamespace(), 0, 360, 320

    def fake_end(*_args):
        nonlocal end_calls
        end_calls += 1

    monkeypatch.setattr(details_window, "document_begin", fake_begin)
    monkeypatch.setattr(details_window, "document_end", fake_end)
    monkeypatch.setattr(details_window, "card_surface", lambda *_a, **_kw: None)
    monkeypatch.setattr(details_window, "label", lambda *_a, **_kw: 18)

    class FakeBtn:
        def setNextKeyView_(self, _other):
            pass

    class FakeDetails(details_window.DetailsWindowController):
        def __init__(self):
            object.__setattr__(self, "_ui", self)
            self.agent_details_ctrl = self
            self.details = SimpleNamespace(isVisible=lambda: True)
            self.details_scroll = SimpleNamespace(
                contentView=lambda: SimpleNamespace(bounds=lambda: SimpleNamespace(size=SimpleNamespace(width=380.0))),
                documentView=lambda: object(),
            )
            self.header_reason = SimpleNamespace(stringValue=lambda: "")
            self.provider_spec = SimpleNamespace(id="test", unit_label="%")
            self.quota_style = "default"
            self.theme_mode = "light"
            self.state = MonitorViewState(status="unconfigured")
            self.display = quota_display(self.state)
            self.details_history_button = FakeBtn()
            self.settings_button = FakeBtn()
            self.primary_button = FakeBtn()

        def stop_details_agent_animations(self):
            pass

    ctrl = FakeDetails()
    ctrl.render_details_document()
    assert begin_calls == 1
    assert end_calls == 1

    # Identical state/size/visibility skips full document teardown/rebuild.
    ctrl.render_details_document()
    assert begin_calls == 1
    assert end_calls == 1


def test_macos_settings_window_lazy_tab_construction(macos_stubs, monkeypatch):
    from token_plan_monitor.macos import settings_window

    built_pages: list[str] = []

    class FakeView:
        def setAutoresizingMask_(self, _m):
            pass

        def setHidden_(self, _h):
            pass

        def setSelectable_(self, _s):
            pass

        def setDrawsBackground_(self, _d):
            pass

        def setHasVerticalScroller_(self, _v):
            pass

        def setAutohidesScrollers_(self, _a):
            pass

        def setDocumentView_(self, _v):
            pass

        def addSubview_(self, _v):
            pass

        def setFrame_(self, _r):
            pass

        def setFrameSize_(self, _s):
            pass

        def frame(self):
            return SimpleNamespace(origin=SimpleNamespace(x=0, y=0), size=SimpleNamespace(width=500, height=320))

        def bounds(self):
            return SimpleNamespace(origin=SimpleNamespace(x=0, y=0), size=SimpleNamespace(width=500, height=320))

        def contentView(self):
            return self

        def setNextKeyView_(self, _v):
            pass

        def setStringValue_(self, _s):
            pass

        def stringValue(self):
            return ""

        def setTextColor_(self, _c):
            pass

        def setTitle_(self, _t):
            pass

        def setIdentifier_(self, _i):
            pass

        def setAccessibilityLabel_(self, _a):
            pass

        def setKeyEquivalent_(self, _k):
            pass

        def setEnabled_(self, _e):
            pass

        def setSegmentCount_(self, _c):
            pass

        def setLabel_forSegment_(self, _l, _i):
            pass

        def setWidth_forSegment_(self, _w, _i):
            pass

        def setTarget_(self, _t):
            pass

        def setAction_(self, _a):
            pass

        def setSelectedSegment_(self, _i):
            pass

        def attributedStringValue(self):
            return SimpleNamespace(
                boundingRectWithSize_options_=lambda _s, _o: SimpleNamespace(size=SimpleNamespace(height=16))
            )

    monkeypatch.setattr(settings_window, "window_scaffold", lambda *_a: (FakeView(), FakeView(), FakeView(), FakeView()))
    monkeypatch.setattr(settings_window, "KeyboardSegments", SimpleNamespace(alloc=lambda: SimpleNamespace(initWithFrame_=lambda _r: FakeView())))
    monkeypatch.setattr(settings_window, "FlippedView", SimpleNamespace(alloc=lambda: SimpleNamespace(initWithFrame_=lambda _r: FakeView())))
    monkeypatch.setattr(settings_window, "text_label", lambda *_a, **_kw: FakeView())
    monkeypatch.setattr(settings_window, "button", lambda *_a, **_kw: FakeView())
    monkeypatch.setattr(settings_window, "_stretch", lambda v: v)
    monkeypatch.setattr(settings_window.T, "surface", lambda *_a, **_kw: FakeView())
    monkeypatch.setattr(settings_window, "rect", lambda x, y, w, h: SimpleNamespace(origin=SimpleNamespace(x=x, y=y), size=SimpleNamespace(width=w, height=h)))
    monkeypatch.setattr(settings_window.A, "NSScrollView", SimpleNamespace(alloc=lambda: SimpleNamespace(initWithFrame_=lambda _r: FakeView())))
    monkeypatch.setattr(settings_window.A, "NSScreen", SimpleNamespace(mainScreen=lambda: None))
    monkeypatch.setattr(settings_window.F, "NSMakeSize", lambda w, h: SimpleNamespace(width=w, height=h))

    class FakeWin:
        def setAutorecalculatesKeyViewLoop_(self, _b):
            pass

        def contentView(self):
            return FakeView()

        def setTitle_(self, _t):
            pass

        def setContentMinSize_(self, _s):
            pass

        def setContentSize_(self, _s):
            pass

        def isVisible(self):
            return False

        def makeFirstResponder_(self, _v):
            pass

        def screen(self):
            return None

    class FakeSettings(settings_window.SettingsWindowController):
        def __init__(self):
            object.__setattr__(self, "_ui", self)
            self._account_query = None
            self.settings = FakeWin()
            self.actions = SimpleNamespace()
            self.storage = SimpleNamespace(load_window_size=lambda _k: None)

        def _build_account_page(self, *_a, **_kw):
            built_pages.append("account")
            self.settings_pages["account"] = FakeView()
            self.settings_key_order["account"] = []

        def _build_metered_page(self):
            built_pages.append("metered")
            self.settings_pages["metered"] = FakeView()
            self.settings_key_order["metered"] = []

        def _build_preferences_page(self, _current):
            built_pages.append("preferences")
            self.settings_pages["preferences"] = FakeView()
            self.settings_key_order["preferences"] = []

        def _build_agents_page(self):
            built_pages.append("agents")
            self.settings_pages["agents"] = FakeView()
            self.settings_key_order["agents"] = []

        def _build_claude_page(self, _cp, _current):
            built_pages.append("claude")
            self.settings_pages["claude"] = FakeView()
            self.settings_key_order["claude"] = []

        def refresh_field_focus(self):
            pass

        def _layout_claude_feedback(self, _w):
            return 0

        def _layout_credential_help(self):
            pass

    ctrl = FakeSettings()
    ctrl.claude_ctrl = ctrl
    current = SimpleNamespace(provider="volcengine")
    ctrl.build_settings(current, "account")

    # Only the initial active tab is constructed at build_settings time.
    assert built_pages == ["account"]

    # Selecting an unvisited tab builds it lazily on demand.
    ctrl.show_settings_page("preferences")
    assert built_pages == ["account", "preferences"]

    # Revisiting an already-built tab does not rebuild it.
    ctrl.show_settings_page("account")
    assert built_pages == ["account", "preferences"]
