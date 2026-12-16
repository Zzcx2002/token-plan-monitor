"""Tests for the hardware-notch-integrated macOS Dynamic Island."""
from __future__ import annotations

import ast
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from token_plan_monitor.agent.activity import AgentActivitySnapshot, AgentPreferences, AgentSession
from token_plan_monitor.core.models import Settings
from token_plan_monitor.core.monitor import UsageMonitor
from token_plan_monitor.core.storage import Storage

MACOS_DIR = Path(__file__).resolve().parents[1] / "src" / "token_plan_monitor" / "macos"


class _MemKeyring:
    def __init__(self):
        self._data = {}

    def get_password(self, service, key):
        return self._data.get((service, key))

    def set_password(self, service, key, val):
        self._data[(service, key)] = val

    def delete_password(self, service, key):
        self._data.pop((service, key), None)


def _fake_screen(
    *,
    name: str,
    screen_id: int,
    frame: tuple[float, float, float, float],
    visible: tuple[float, float, float, float],
    safe_top: float = 0.0,
    aux_left: tuple[float, float, float, float] | None = None,
    aux_right: tuple[float, float, float, float] | None = None,
):
    def _rect(vals):
        x, y, w, h = vals
        return SimpleNamespace(origin=SimpleNamespace(x=x, y=y), size=SimpleNamespace(width=w, height=h))

    return SimpleNamespace(
        localizedName=lambda: name,
        deviceDescription=lambda: {"NSScreenNumber": screen_id},
        frame=lambda: _rect(frame),
        visibleFrame=lambda: _rect(visible),
        safeAreaInsets=lambda: SimpleNamespace(top=safe_top, left=0.0, bottom=0.0, right=0.0),
        auxiliaryTopLeftArea=lambda: _rect(aux_left or (0.0, 0.0, 0.0, 0.0)),
        auxiliaryTopRightArea=lambda: _rect(aux_right or (0.0, 0.0, 0.0, 0.0)),
    )


def test_agent_island_modules_have_zero_drawrect_or_bezier():
    """All macOS Dynamic Island modules must use CAShapeLayer/CGPath, never drawRect_/NSBezierPath."""
    for path in sorted(MACOS_DIR.glob("agent_island*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                assert node.name != "drawRect_", f"Forbidden drawRect_ in {path.name}:{node.lineno}"
            elif isinstance(node, ast.Attribute):
                assert node.attr != "NSBezierPath", f"Forbidden NSBezierPath in {path.name}:{node.lineno}"
            elif isinstance(node, ast.Name):
                assert node.id != "NSBezierPath", f"Forbidden NSBezierPath in {path.name}:{node.lineno}"


def test_agent_preferences_notch_fields_round_trip():
    prefs = AgentPreferences(
        enabled=True,
        show_floating_island=True,
        island_display=" 1:Built-in Retina Display ",
        island_follow_active_space=False,
        island_hide_in_fullscreen=True,
    )
    assert prefs.island_display == "1:Built-in Retina Display"
    assert prefs.island_follow_active_space is False
    assert prefs.island_hide_in_fullscreen is True

    raw = prefs.to_dict()
    assert raw["island_display"] == "1:Built-in Retina Display"
    assert raw["island_follow_active_space"] is False
    assert raw["island_hide_in_fullscreen"] is True

    restored = AgentPreferences.from_dict(raw)
    assert restored == prefs

    # Defensive defaults for corrupt/legacy values (default: follow Spaces ON, hide in fullscreen OFF)
    fallback = AgentPreferences.from_dict({
        "island_display": "   ",
        "island_follow_active_space": "bad",
        "island_hide_in_fullscreen": "not-a-bool",
    })
    assert fallback.island_display is None
    assert fallback.island_follow_active_space is True
    assert fallback.island_hide_in_fullscreen is False


@pytest.mark.skipif(sys.platform != "darwin", reason="Imports macOS Quartz/AppKit wrappers")
def test_notch_geometry_screen_resolution_and_fullscreen_detection():
    from token_plan_monitor.macos.agent_island_notch import (
        NotchScreenMetrics,
        compute_notch_layout,
        extract_screen_metrics,
        is_borderless_fullscreen_on_screen,
        point_in_rect,
        resolve_island_screen,
        screen_display_key,
    )

    mbp = _fake_screen(
        name="Built-in Retina Display",
        screen_id=1,
        frame=(0.0, 0.0, 1470.0, 956.0),
        visible=(0.0, 58.0, 1470.0, 865.0),
        safe_top=32.0,
        aux_left=(0.0, 924.0, 645.5, 32.0),
        aux_right=(824.5, 924.0, 645.5, 32.0),
    )
    ext = _fake_screen(
        name="DELL U2723QE",
        screen_id=2,
        frame=(1470.0, 0.0, 2560.0, 1440.0),
        visible=(1470.0, 0.0, 2560.0, 1415.0),
    )

    m_mbp = extract_screen_metrics(mbp)
    m_ext = extract_screen_metrics(ext)
    assert m_mbp.has_notch is True
    assert abs(m_mbp.notch_width - 179.0) < 0.1
    assert abs(m_mbp.notch_height - 32.0) < 0.1
    assert abs(m_mbp.notch_center_x - 735.0) < 0.1

    assert m_ext.has_notch is False
    assert m_ext.notch_width == 0.0
    assert abs(m_ext.notch_center_x - (1470.0 + 1280.0)) < 0.1

    # Auto prefers notched display even if external monitor is listed first
    assert resolve_island_screen([m_ext, m_mbp], None) == m_mbp
    # Explicit display selection chooses external monitor
    assert resolve_island_screen([m_ext, m_mbp], screen_display_key(m_ext)) == m_ext
    # Disconnected display gracefully falls back without mutating preference
    assert resolve_island_screen([m_mbp], screen_display_key(m_ext)) == m_mbp

    # Split-wing compact layout leaves camera dead zone completely clear
    compact = compute_notch_layout(
        m_mbp, "compact",
        left_wing_need=110.0, right_wing_need=120.0,
        compact_single_need=240.0, expanded_content_h=160.0,
    )
    assert compact.left_wing_rect[0] + compact.left_wing_rect[2] <= compact.notch_dead_x0 + 0.01
    assert compact.right_wing_rect[0] >= compact.notch_dead_x1 - 0.01
    # Top of overscan canvas aligns flush with screen.frame.maxY (956.0)
    assert abs((compact.canvas_frame[1] + compact.canvas_frame[3]) - 956.0) < 0.1
    assert point_in_rect(735.0, 940.0, compact.wake_screen_rect)

    # Non-notched dormant has 0-height shape & 8pt top wake strip
    dormant_ext = compute_notch_layout(
        m_ext, "dormant",
        left_wing_need=90.0, right_wing_need=90.0,
        compact_single_need=200.0, expanded_content_h=160.0,
    )
    assert dormant_ext.shape.height == 0.0
    assert abs((dormant_ext.wake_screen_rect[1] + dormant_ext.wake_screen_rect[3]) - 1440.0) < 0.1

    # Borderless fullscreen detection ignores normal maximized windows, English & Chinese system layers
    normal_max = [
        {"kCGWindowOwnerPID": 999, "kCGWindowOwnerName": "Code", "kCGWindowLayer": 0, "kCGWindowAlpha": 1.0,
         "kCGWindowBounds": {"X": 0.0, "Y": 33.0, "Width": 1470.0, "Height": 923.0}},
        {"kCGWindowOwnerPID": 1, "kCGWindowOwnerName": "Window Server", "kCGWindowLayer": 24, "kCGWindowAlpha": 1.0,
         "kCGWindowBounds": {"X": 0.0, "Y": 0.0, "Width": 1470.0, "Height": 33.0}},
        {"kCGWindowOwnerPID": 2, "kCGWindowOwnerName": "墙纸", "kCGWindowLayer": 0, "kCGWindowAlpha": 1.0,
         "kCGWindowBounds": {"X": 0.0, "Y": 0.0, "Width": 1470.0, "Height": 956.0}},
        {"kCGWindowOwnerPID": 3, "kCGWindowOwnerName": "访达", "kCGWindowLayer": 0, "kCGWindowAlpha": 1.0,
         "kCGWindowBounds": {"X": 0.0, "Y": 0.0, "Width": 1470.0, "Height": 956.0}},
        {"kCGWindowOwnerPID": 4, "kCGWindowOwnerName": "控制中心", "kCGWindowLayer": 24, "kCGWindowAlpha": 1.0,
         "kCGWindowBounds": {"X": 0.0, "Y": 0.0, "Width": 1470.0, "Height": 956.0}},
    ]
    assert is_borderless_fullscreen_on_screen(m_mbp, normal_max, own_pid=12345, primary_top=956.0) is False

    borderless_fs = [
        {"kCGWindowOwnerPID": 999, "kCGWindowOwnerName": "VLC", "kCGWindowLayer": 0, "kCGWindowAlpha": 1.0,
         "kCGWindowBounds": {"X": 0.0, "Y": 0.0, "Width": 1470.0, "Height": 956.0}},
    ]
    assert is_borderless_fullscreen_on_screen(m_mbp, borderless_fs, own_pid=12345, primary_top=956.0) is True
    assert isinstance(NotchScreenMetrics, type)


@pytest.mark.skipif(sys.platform != "darwin", reason="Requires real AppKit/Quartz on macOS")
def test_real_appkit_dynamic_island_notch_wings_wake_clickthrough_and_menu(tmp_path, monkeypatch):
    import AppKit as A
    import Foundation as F

    from token_plan_monitor.macos import ui as ui_mod
    from token_plan_monitor.macos.agent_island_notch import (
        ISLAND_WINDOW_LEVEL_OFFSET,
        IslandShapeSpec,
        build_notch_cgpath,
        extract_screen_metrics,
    )

    # Verify CGPath builder works across all states + 0-height collapsed state
    for spec in (
        IslandShapeSpec(cx=260.0, width=179.0, height=32.0, r_top=6.0, r_bot=10.0, shadow_opacity=0.0, rim_opacity=0.0),
        IslandShapeSpec(cx=260.0, width=420.0, height=32.0, r_top=8.0, r_bot=12.0, shadow_opacity=0.22, rim_opacity=0.08),
        IslandShapeSpec(cx=260.0, width=420.0, height=220.0, r_top=14.0, r_bot=22.0, shadow_opacity=0.44, rim_opacity=0.12),
        IslandShapeSpec(cx=260.0, width=160.0, height=0.0, r_top=0.0, r_bot=0.0, shadow_opacity=0.0, rim_opacity=0.0),
    ):
        assert build_notch_cgpath(spec, closed=True) is not None
        assert build_notch_cgpath(spec, closed=False) is not None

    mbp = _fake_screen(
        name="Built-in Retina Display",
        screen_id=1,
        frame=(0.0, 0.0, 1470.0, 956.0),
        visible=(0.0, 58.0, 1470.0, 865.0),
        safe_top=32.0,
        aux_left=(0.0, 924.0, 645.5, 32.0),
        aux_right=(824.5, 924.0, 645.5, 32.0),
    )
    ext = _fake_screen(
        name="DELL U2723QE",
        screen_id=2,
        frame=(1470.0, 0.0, 2560.0, 1440.0),
        visible=(1470.0, 0.0, 2560.0, 1415.0),
    )
    storage = Storage(tmp_path, _MemKeyring())
    storage.save_settings(Settings())
    mon = UsageMonitor(storage)
    ui = ui_mod.MonitorUI(mon, storage)
    monkeypatch.setattr(
        ui.island_ctrl,
        "_all_screen_metrics",
        lambda: [extract_screen_metrics(mbp), extract_screen_metrics(ext)],
    )
    ui.create_agent_island()

    # Window level, DarkAqua lock, no window shadow, canHide=False, constrainFrameRect passthrough
    assert ui.agent_island.level() == A.NSStatusWindowLevel + ISLAND_WINDOW_LEVEL_OFFSET
    assert ui.agent_island.hasShadow() is False
    assert ui.agent_island.canHide() is False
    assert ui.agent_island.appearance().name() == A.NSAppearanceNameDarkAqua
    raw_top = F.NSMakeRect(400.0, 956.0 - 340.0, 520.0, 340.0)
    assert ui.agent_island.constrainFrameRect_toScreen_(raw_top, A.NSScreen.mainScreen()) == raw_top

    # Default collectionBehavior follows all desktops + fullscreen auxiliary spaces
    beh_default = ui.agent_island.collectionBehavior()
    assert (beh_default & A.NSWindowCollectionBehaviorCanJoinAllSpaces) != 0
    assert (beh_default & A.NSWindowCollectionBehaviorStationary) != 0
    assert (beh_default & A.NSWindowCollectionBehaviorIgnoresCycle) != 0
    assert (beh_default & A.NSWindowCollectionBehaviorFullScreenAuxiliary) != 0
    assert (beh_default & A.NSWindowCollectionBehaviorFullScreenNone) == 0

    # Verify all 4 (follow_active_space, hide_in_fullscreen) bitmasks + idempotency
    beh_calls = []
    orig_set_beh = ui.agent_island.setCollectionBehavior_
    monkeypatch.setattr(
        ui.agent_island,
        "setCollectionBehavior_",
        lambda b: (beh_calls.append(b), orig_set_beh(b)),
    )
    ui.island_ctrl._sync_island_collection_behavior()
    assert beh_calls == []  # unchanged -> idempotent no-op

    ui.toggle_island_hide_fullscreen_pref()
    assert ui.agent_preferences.island_hide_in_fullscreen is True
    beh_fs_hide = ui.agent_island.collectionBehavior()
    assert (beh_fs_hide & A.NSWindowCollectionBehaviorCanJoinAllSpaces) != 0
    assert (beh_fs_hide & A.NSWindowCollectionBehaviorFullScreenNone) != 0
    assert (beh_fs_hide & A.NSWindowCollectionBehaviorFullScreenAuxiliary) == 0

    ui.toggle_island_follow_space_pref()
    assert ui.agent_preferences.island_follow_active_space is False
    beh_pin_fs_hide = ui.agent_island.collectionBehavior()
    assert (beh_pin_fs_hide & A.NSWindowCollectionBehaviorCanJoinAllSpaces) == 0
    assert (beh_pin_fs_hide & A.NSWindowCollectionBehaviorFullScreenNone) != 0

    ui.toggle_island_hide_fullscreen_pref()
    assert ui.agent_preferences.island_hide_in_fullscreen is False
    beh_pin_fs_show = ui.agent_island.collectionBehavior()
    assert (beh_pin_fs_show & A.NSWindowCollectionBehaviorCanJoinAllSpaces) == 0
    assert (beh_pin_fs_show & A.NSWindowCollectionBehaviorFullScreenAuxiliary) != 0

    ui.toggle_island_follow_space_pref()
    assert ui.agent_preferences.island_follow_active_space is True
    assert ui.agent_island.collectionBehavior() == beh_default
    assert len(beh_calls) == 4
    monkeypatch.setattr(ui.agent_island, "setCollectionBehavior_", orig_set_beh)

    # Idle dormant state -> hidden off-screen
    assert not ui.agent_island.isVisible()
    assert ui._island_state == "dormant"

    # Dormant hover-wake opens expanded idle view with Bento Token / idle row
    ui.toggle_agent_island_expanded(True, dormant_wake=True)
    assert ui.agent_island.isVisible()
    assert ui._island_state == "expanded"
    assert not ui.island_rows_container.isHidden()
    assert ui.island_rows_container.frame().origin.y >= 32.0
    ui.toggle_agent_island_expanded(False)
    assert not ui.agent_island.isVisible()

    # Active session with subagents on notched MacBook -> strictly clear of physical notch dead zone
    now = datetime.now(UTC)
    ui.agent_snapshot = AgentActivitySnapshot(
        sessions=(
            AgentSession(
                session_key="s1", agent_id="claude_code", label="Claude Code",
                phase="running", detail="Editing", source="hook", started_at=now - timedelta(seconds=12),
            ),
            AgentSession(
                session_key="sub1", agent_id="claude_code", label="Explore",
                phase="running", detail="Reading", source="hook",
                started_at=now - timedelta(seconds=4), is_subagent=True,
                parent_session_id="s1", subagent_id="sub1", subagent_type="Explore",
            ),
        ),
    )
    ui.render_agent_island(animate=False)
    assert ui.agent_island.isVisible()
    plan = ui._island_layout_plan
    assert plan is not None and plan.has_notch is True
    assert abs(F.NSMaxY(ui.agent_island.frame()) - 956.0) < 0.5

    # Left wing widgets stay strictly left of camera dead zone
    assert F.NSMaxX(ui.island_indicator.frame()) <= plan.notch_dead_x0 + 0.5
    assert F.NSMaxX(ui.island_headline.frame()) <= plan.notch_dead_x0 + 0.5
    # Right wing widgets stay strictly right of camera dead zone
    for w in (ui.island_elapsed, ui.island_subagent_badge, ui.island_overflow, ui.island_compact_token):
        if not w.isHidden():
            assert w.frame().origin.x >= plan.notch_dead_x1 - 0.5

    # Click-through: outside active rect sets ignoresMouseEvents=True & hitTest_=None; inside sets False
    ui.poll_island_hover_state(F.NSMakePoint(plan.canvas_frame[0] + 4.0, plan.canvas_frame[1] + 4.0))
    assert ui.agent_island.ignoresMouseEvents() is True
    assert ui.island_view.hitTest_(F.NSMakePoint(2.0, 2.0)) is None

    cx_screen = plan.active_screen_rect[0] + plan.active_screen_rect[2] * 0.5
    cy_screen = plan.active_screen_rect[1] + plan.active_screen_rect[3] * 0.5
    ui.poll_island_hover_state(F.NSMakePoint(cx_screen, cy_screen))
    assert ui.agent_island.ignoresMouseEvents() is False

    # Switch display via set_island_display -> centers on external display top edge
    ui.set_island_display("2:DELL U2723QE")
    assert ui.agent_preferences.island_display == "2:DELL U2723QE"
    assert abs(F.NSMaxY(ui.agent_island.frame()) - 1440.0) < 0.5
    assert ui._island_layout_plan.has_notch is False

    # Right-click menu exposes "显示屏幕" submenu and "Agent 监控设置…"
    captured_menus = []
    with monkeypatch.context() as mp:
        mp.setattr(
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
        ui.island_view.rightMouseDown_(SimpleNamespace())
    assert captured_menus
    top_titles = [it.title() for it in captured_menus[0].itemArray()]
    assert "显示屏幕" in top_titles
    assert "切换桌面时跟随显示" in top_titles
    assert "全屏时自动隐藏" in top_titles
    assert "Agent 监控设置…" in top_titles
    disp_item = next(it for it in captured_menus[0].itemArray() if it.title() == "显示屏幕")
    assert disp_item.submenu().numberOfItems() >= 3  # Auto + sep + 2 displays

    # Status bar menu also exposes "灵动岛选项" submenu
    status_menu = ui.make_menu()
    opt_item = status_menu.itemWithTitle_("灵动岛选项")
    assert opt_item is not None and opt_item.submenu() is not None
    opt_titles = [it.title() for it in opt_item.submenu().itemArray()]
    assert "切换桌面时跟随显示" in opt_titles
    assert "全屏时自动隐藏" in opt_titles
    assert "显示屏幕" in opt_titles

    # Dormant display switch clears stale plan and updates wake_screen_rect; background render keeps active hover timer
    ui.agent_snapshot = AgentActivitySnapshot()
    ui.render_agent_island(animate=False)
    assert ui._island_state == "dormant"
    assert ui._island_layout_plan is None
    ui.set_island_display(None)
    ui._island_hovered = True
    dummy_timer = SimpleNamespace(invalidate=lambda: None)
    ui._island_hover_timer = dummy_timer
    ui.render_agent_island(animate=False)
    assert ui._island_hovered is True
    assert ui._island_hover_timer is dummy_timer
    ui.poll_island_hover_state(F.NSMakePoint(735.0, 940.0))
    assert ui._island_hovered is True

    # Global/local mouse monitors install cleanly when _live_ui=True and clean up on remove
    ui._live_ui = True
    ui.island_ctrl._install_island_mouse_monitors()
    assert ui._island_global_monitor is not None
    assert ui._island_local_monitor is not None
    ui.island_ctrl._remove_island_mouse_monitors()
    assert ui._island_global_monitor is None
    assert ui._island_local_monitor is None
    ui._live_ui = False

    # Verify expanded_w >= compact_w even at max wing demand on 14" notched MacBook
    from token_plan_monitor.macos.agent_island_notch import (
        NOTCH_WING_MAX_W,
        compute_notch_layout,
    )
    mbp_m = extract_screen_metrics(mbp)
    max_compact = compute_notch_layout(
        mbp_m, "compact",
        left_wing_need=NOTCH_WING_MAX_W + 40.0,
        right_wing_need=NOTCH_WING_MAX_W + 40.0,
        compact_single_need=340.0, expanded_content_h=160.0,
    )
    max_expanded = compute_notch_layout(
        mbp_m, "expanded",
        left_wing_need=NOTCH_WING_MAX_W + 40.0,
        right_wing_need=NOTCH_WING_MAX_W + 40.0,
        compact_single_need=340.0, expanded_content_h=160.0,
    )
    assert max_expanded.body_width >= max_compact.body_width

    # Regression: _on_island_mouse_exited during open context menu preserves hover; poll collapses after menu closes
    ui.agent_snapshot = AgentActivitySnapshot(
        sessions=(
            AgentSession(
                session_key="s_menu", agent_id="claude_code", label="Claude Code",
                phase="running", detail="Editing", source="hook", started_at=now - timedelta(seconds=5),
            ),
        ),
    )
    ui.render_agent_island(animate=False)
    ui.toggle_agent_island_expanded(True)
    ui._island_hovered = True
    ui._island_menu_open = True
    ui._on_island_mouse_exited()
    assert ui._island_hovered is True
    assert ui._island_expanded is True
    ui._island_menu_open = False
    ui.poll_island_hover_state(F.NSMakePoint(0.0, 0.0))
    assert ui._island_expanded is False

    # Regression: _cancel_island_hover_timer never invalidates _island_retract_timer
    retract_cancelled = []
    ui._island_retract_timer = SimpleNamespace(invalidate=lambda: retract_cancelled.append(True))
    ui._cancel_island_hover_timer()
    assert retract_cancelled == []
    assert ui._island_retract_timer is not None
    ui._cancel_retract_timer()
    assert retract_cancelled == [True]

    # Regression: when pinned to another Space (isOnActiveSpace() == False), poll ignores mouse without hiding
    ui.agent_snapshot = AgentActivitySnapshot(
        sessions=(
            AgentSession(
                session_key="s_space", agent_id="claude_code", label="Claude Code",
                phase="running", detail="Editing", source="hook", started_at=now - timedelta(seconds=5),
            ),
        ),
    )
    ui.agent_preferences = AgentPreferences(
        enabled=True, show_floating_island=True, island_follow_active_space=False, island_hide_in_fullscreen=False,
    )
    ui.render_agent_island(animate=False)
    ui.toggle_agent_island_expanded(True)
    orig_is_on_active = ui.agent_island.isOnActiveSpace
    monkeypatch.setattr(ui.agent_island, "isOnActiveSpace", lambda: False)
    ui.poll_island_hover_state(F.NSMakePoint(735.0, 940.0))
    assert ui.agent_island.ignoresMouseEvents() is True
    assert ui.agent_island.isVisible() is True
    assert ui._island_expanded is True

    # Pinned on another Space: toggling hide_in_fullscreen must NOT teleport/orderFrontRegardless onto active Space
    order_calls = []
    orig_order_front = ui.agent_island.orderFrontRegardless
    monkeypatch.setattr(
        ui.agent_island,
        "orderFrontRegardless",
        lambda: (order_calls.append(True), orig_order_front()),
    )
    ui.toggle_island_hide_fullscreen_pref()
    assert order_calls == []
    monkeypatch.setattr(ui.agent_island, "orderFrontRegardless", orig_order_front)
    monkeypatch.setattr(ui.agent_island, "isOnActiveSpace", orig_is_on_active)

    # Space switch re-orders visible following panel and schedules/clears _island_space_timer
    ui.toggle_island_follow_space_pref()
    ui.toggle_island_hide_fullscreen_pref()
    ui._live_ui = True
    ui.island_ctrl.on_island_space_changed()
    assert ui._island_space_timer is not None
    ui.island_ctrl._reassert_island_space_order()
    assert ui._island_space_timer is None
    ui._live_ui = False

    # Settings checkboxes stay synced with menu toggles
    ui.open_settings("agents")
    assert ui.agent_island_follow_space_btn.state() == A.NSControlStateValueOn
    ui.toggle_island_follow_space_pref()
    assert ui.agent_island_follow_space_btn.state() == A.NSControlStateValueOff
    ui.toggle_island_follow_space_pref()
    assert ui.agent_island_follow_space_btn.state() == A.NSControlStateValueOn
    ui.close_settings()

    ui.shutdown()
