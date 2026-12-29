"""State matrix, details responsiveness, desktop card modes, rings, and resize checks."""
from __future__ import annotations

from dataclasses import replace
from math import isclose
from types import SimpleNamespace

import AppKit as A
import Foundation as F

from token_plan_monitor.core.appearance import (
    POPUP_RING_COMPACT_SIZE,
    POPUP_RING_SIZE,
    QUOTA_STYLE_LABEL,
    RING_CARD_FOOTER_INSET,
    RING_CARD_MARGIN,
    RING_CARD_MIN_HEIGHT,
    RING_DETAIL_MAX_HEIGHT,
    dynamic_ring_detail_max_height,
)
from token_plan_monitor.core.models import CARD_MIN_HEIGHT, CARD_MIN_WIDTH, CacheError
from token_plan_monitor.core.presentation import (
    card_shows_updated,
    card_title,
    display_remaining,
    headroom_for_reading,
    window_label,
)
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.macos.layout import adaptive_ring_card_layout
from token_plan_monitor.macos.quota_bar import QuotaBar
from token_plan_monitor.macos.quota_ring import QuotaRing
from token_plan_monitor.macos.ui import DESKTOP_CARD_BEHAVIOR, DESKTOP_CARD_LEVEL, FLOATING_CARD_BEHAVIOR, MonitorUI

from .assertions import (
    FakeMouseEvent,
    assert_details_width,
    assert_status_tone,
    capture,
    collect_texts,
)
from .fixtures import FakeMonitor, MemoryKeyring, states


def check_states_and_details(ui, artifacts):
    for name, state in states().items():
        ui.render(state)
        assert_status_tone(ui, state, name)
        ui.details.displayIfNeeded()
        ui.card.displayIfNeeded()
        capture(ui.details, artifacts / f"details-{name}.png")
        capture(ui.card, artifacts / f"card-{name}.png")
        assert ui.make_menu().numberOfItems() >= 8
        progress = [v for v in ui.details_scroll.documentView().subviews() if isinstance(v, QuotaBar)]
        expected = {w.kind: w for w in state.snapshot.windows} if state.snapshot else {}
        assert [v.value_percent for v in progress] == [max(0, min(100, expected[k].remaining_percent)) for k in ("five_hour", "weekly", "monthly") if k in expected]
        assert [v.headroom for v in progress] == [r.headroom for r in ui.display.readings]
        assert all(v.accessibilityLabel().endswith("剩余容量") for v in progress)
        assert {k for k, value in ui.card_values.items() if not value.isHidden()} == set(expected)
        for reading in ui.display.readings:
            assert ui.card_values[reading.kind].stringValue() == reading.value
            assert ui.card_risks[reading.kind].stringValue() == reading.risk
        if name in ("cached", "expired"):
            assert not ui.card_updated.isHidden()
            assert ui.card_updated.stringValue().startswith("上次记录")
            assert not any("预计" in text for text in collect_texts(ui.details_scroll.documentView()))
        if name == "agent":
            assert ui.card_updated.isHidden()
            assert ui.card_status_pill.isHidden()
        assert ui.card_title.stringValue() == card_title(state)
        if not ui.card_status_pill.isHidden():
            assert ui.card_status.frame().size.width >= ui.card_status.cell().cellSizeForBounds_(
                F.NSMakeRect(0, 0, 10000, 10000)).width
        assert_details_width(ui)
        assert_card_refresh_layout(ui)
        assert ui.card_refresh_button.isEnabled() == ui.display.action_enabled
        assert ui.card_refresh_button.accessibilityLabel() == ui.display.action
        if name == "unconfigured":
            refreshes = ui.monitor.refresh_count
            ui.card_refresh_button.performClick_(None)
            assert ui.settings.isVisible()
            ui.settings.orderOut_(None)
            ui.card_refresh_button.keyDown_(SimpleNamespace(charactersIgnoringModifiers=lambda: " "))
            assert ui.settings.isVisible() and ui.monitor.refresh_count == refreshes
            ui.settings.orderOut_(None)
        if name == "error":
            assert ui.primary_button.title() == "检查凭据"
        small_h = 338 + (28 if getattr(ui, "details_hookup_button", None) is not None else 0)
        ui.details.setContentSize_(F.NSMakeSize(480, small_h))
        ui.layout_details()
        ui.render_details_document()
        assert_details_width(ui)
        footer = ui.details_footer.frame()
        visible = ui.details_scroll.documentVisibleRect()
        assert all(F.NSContainsRect(visible, view.frame())
                   for view in ui.details_scroll.documentView().subviews()
                   if isinstance(view, QuotaBar)), (name, visible)
        assert footer.origin.y + footer.size.height <= ui.details_root.bounds().size.height
        assert footer.origin.y >= ui.details_scroll.frame().origin.y + ui.details_scroll.frame().size.height
        ui.details.displayIfNeeded()
        capture(ui.details, artifacts / f"details-{name}-small.png")
        ui.details.setContentSize_(F.NSMakeSize(720, 650))
        ui.layout_details()
        ui.render_details_document()
        assert_details_width(ui)
        ui.details.displayIfNeeded()
        capture(ui.details, artifacts / f"details-{name}-wide.png")
        ui.details.setContentSize_(F.NSMakeSize(480, 650))
        ui.layout_details()
        ui.render_details_document()
        assert_details_width(ui)
    ui.render(states()["trend"])
    ui.render_details_document()
    texts = collect_texts(ui.details_scroll.documentView())
    assert any("预计" in t and "耗尽" in t for t in texts), texts
    assert any("后重置" in t for t in texts), texts
    assert all("仅提供百分比" not in t and "暂无速率记录" not in t and t != "未知" for t in texts), texts
    ui.render(states()["trend_percent_only"])
    texts = collect_texts(ui.details_scroll.documentView())
    assert all("仅提供百分比" not in t and "Credits" not in t and "AFP" not in t for t in texts), texts


def check_card_modes(ui, storage):
    desktop_level = DESKTOP_CARD_LEVEL
    desktop_behavior = DESKTOP_CARD_BEHAVIOR
    for topmost in (False, True):
        ui.preferences = replace(ui.preferences, topmost=topmost)
        ui.command("floating-mode")
        origin = ui.card.frame().origin
        for visible in (False, True):
            if ui.preferences.visible != visible:
                ui.toggle_card()
            ui.command("desktop-mode")
            assert ui.card.level() == desktop_level < A.NSNormalWindowLevel
            assert ui.card.collectionBehavior() == desktop_behavior
            assert ui.card.isVisible() == visible
            assert ui.card.frame().origin == origin
            menu = ui.make_menu()
            assert not menu.itemWithTitle_("卡片置顶").isEnabled()
            assert menu.itemWithTitle_("卡片置顶").state() == int(topmost)
            modes = menu.itemWithTitle_("显示模式").submenu()
            assert modes.itemWithTitle_("桌面组件").state() == A.NSControlStateValueOn
            assert modes.itemWithTitle_("悬浮卡片").state() == A.NSControlStateValueOff
            ui.toggle_topmost()
            assert ui.preferences.topmost == topmost
            assert ui.card.level() == desktop_level
            ui.card_refresh_button.performClick_(None)
            ui.drain_events()
            ui.command("details")
            assert ui.details.isVisible()
            assert ui.card.level() == desktop_level
            assert ui.card.isVisible() == visible
            assert storage.load_widget_preferences() == ui.preferences
            restored = MonitorUI(FakeMonitor(ui.state), Storage(storage.data_dir, MemoryKeyring()))
            try:
                restored.create_card()
                assert restored.preferences == ui.preferences
                assert restored.card.level() == desktop_level
                assert restored.card.collectionBehavior() == desktop_behavior
                assert restored.card.isVisible() == visible
                assert restored.card.frame().origin == origin
                assert restored.card.frame().size.width == ui.card.frame().size.width
                assert restored.card.frame().size.height == ui.card.frame().size.height
            finally:
                restored.card.orderOut_(None)
                restored.card.close()
                ui.app.setDelegate_(ui.actions)
            ui.command("floating-mode")
            assert ui.preferences.topmost == topmost
            assert ui.card.level() == (A.NSFloatingWindowLevel if topmost else A.NSNormalWindowLevel)
            assert ui.card.collectionBehavior() == FLOATING_CARD_BEHAVIOR
            assert ui.card.isVisible() == visible
            assert ui.card.frame().origin == origin
            menu = ui.make_menu()
            assert menu.itemWithTitle_("卡片置顶").isEnabled()
            modes = menu.itemWithTitle_("显示模式").submenu()
            assert modes.itemWithTitle_("悬浮卡片").state() == A.NSControlStateValueOn
            assert modes.itemWithTitle_("桌面组件").state() == A.NSControlStateValueOff
    ui.command("desktop-mode")
    ui.card.setFrameOrigin_(F.NSMakePoint(origin.x - 20, origin.y - 20))
    ui.clamp_and_save_card()
    assert storage.load_widget_preferences() == ui.preferences
    ui.hide_card()
    assert not ui.card.isVisible()
    ui.toggle_card()
    assert ui.card.isVisible() and ui.card.level() == desktop_level
    assert storage.load_widget_preferences() == ui.preferences


def check_quota_rings(ui, storage, artifacts):
    scenarios = states()
    limits = scenarios["limits"]
    windows = limits.snapshot.windows
    edges = replace(limits, snapshot=replace(limits.snapshot, windows=(
        windows[0], replace(windows[1], used_percent=75), replace(windows[2], used_percent=104))))
    ui.render(edges)
    ui.show_details()

    frame = ui.card.frame()
    ui.card.setFrame_display_(F.NSMakeRect(frame.origin.x, frame.origin.y, CARD_MIN_WIDTH, CARD_MIN_HEIGHT), True)
    ui.clamp_and_save_card()
    if ui.settings.isVisible():
        ui.close_settings()
    ui.open_settings("preferences")
    refreshes = ui.monitor.refresh_count
    original = storage.load_appearance()
    assert ui.quota_style_popup.accessibilityLabel() == QUOTA_STYLE_LABEL
    assert ui.quota_style_popup.titleOfSelectedItem() == "默认"
    ui.quota_style_popup.selectItemWithTitle_("圆环")
    assert ui.quota_style == "default"
    ui.close_settings()
    ui.open_settings("preferences")
    assert ui.quota_style_popup.titleOfSelectedItem() == "默认"
    assert storage.load_appearance() == original

    ui.quota_style_popup.selectItemWithTitle_("圆环")
    save_appearance = storage.save_appearance

    def fail_save(preferences):
        raise CacheError("无法写入外观偏好")

    storage.save_appearance = fail_save
    try:
        ui.save_button.performClick_(None)
        assert ui.setting_error.stringValue() == "无法写入外观偏好"
        assert ui.quota_style == "default"
        assert storage.load_appearance() == original
    finally:
        storage.save_appearance = save_appearance
    ui.save_button.performClick_(None)
    assert ui.setting_error.stringValue() == "偏好已保存"
    assert ui.quota_style == "ring"
    assert storage.load_appearance() == replace(original, quota_style="ring")
    assert ui.card.frame().size.height == ui.card.contentMinSize().height == RING_CARD_MIN_HEIGHT
    assert storage.load_widget_preferences().height == RING_CARD_MIN_HEIGHT
    capture(ui.settings, artifacts / "settings-quota-style.png")
    ui.close_settings()
    capture(ui.card, artifacts / "card-quota-rings.png")
    capture(ui.details, artifacts / "details-quota-rings.png")

    two_windows = replace(edges, snapshot=replace(edges.snapshot, windows=edges.snapshot.windows[:2]))
    for state in (edges, limits, two_windows, scenarios["bailian_token"], scenarios["antigravity"],
                  scenarios["alert_low"], scenarios["trend"], scenarios["expired"],
                  scenarios["stale"], scenarios["unconfigured"]):
        ui.render(state)
        ui.details.displayIfNeeded()
        ui.card.displayIfNeeded()
        assert_details_width(ui)
        children = ui.details_scroll.documentView().subviews()
        detail_rings = [child for child in children if isinstance(child, QuotaRing)]
        assert not any(isinstance(child, QuotaBar) for child in children)
        readings = ui.display.readings
        assert len(detail_rings) == len(readings)
        assert sum(not item.isHidden() for item in ui.card_rings.values()) == len(readings)
        assert_card_refresh_layout(ui)
        size = ui.card_view.bounds().size
        show_agents = bool(getattr(ui, "_card_show_agents", False))
        has_footer = (not ui.card_updated.isHidden()) or bool(getattr(ui, "_card_show_text", False))
        layout = adaptive_ring_card_layout(
            size.width, size.height, len(readings),
            has_footer=has_footer, show_agents=show_agents,
            has_any_risk=any(r.risk for r in readings),
        )
        assert ui.card_updated.isHidden() == (not card_shows_updated(state, ui.display))
        if not ui.card_updated.isHidden():
            assert abs(F.NSMidY(ui.card_updated.frame()) - layout.footer_center) <= 2
        for reading, detail, center in zip(readings, detail_rings, layout.centers):
            ring = ui.card_rings[reading.kind]
            assert 52.0 <= ring.frame().size.width <= 74.0
            assert detail.frame().size.width in (POPUP_RING_SIZE, POPUP_RING_COMPACT_SIZE)
            assert isclose(F.NSMidX(ring.frame()), center)
            expected_label = window_label(reading)
            assert ui.card_titles[reading.kind].stringValue() == expected_label
            assert ui.card_slots[reading.kind].border_width == 0.0
            for indicator in (detail, ring):
                percent = display_remaining(reading.window)
                assert isclose(indicator._fill.strokeEnd(), percent / 100, abs_tol=1e-6), (
                    reading.kind, percent, indicator._fill.strokeEnd())
                assert indicator._fill.isHidden() == (percent == 0)
                assert indicator._headroom == headroom_for_reading(reading, state.alert_threshold_percent)
            value = ui.card_values[reading.kind]
            assert value.stringValue() == reading.value
            assert value.accessibilityLabel() == f"{expected_label}剩余容量"
            assert isclose(F.NSMidX(value.frame()), F.NSMidX(ring.frame()))
            assert abs(F.NSMidY(value.frame()) - F.NSMidY(ring.frame())) <= 3
            measured = value.attributedStringValue().size()
            assert measured.width <= ring.frame().size.width - 2 * ring._stroke, (
                reading.value, measured.width, ring.frame().size.width)
            assert F.NSMaxY(ui.card_risks[reading.kind].frame()) <= size.height
        if state.provider == "antigravity":
            capture(ui.card, artifacts / "card-antigravity-rings.png")
            capture(ui.details, artifacts / "details-antigravity-rings.png")
    compact_frame = ui.card.frame()
    ui.card.setFrame_display_(F.NSMakeRect(compact_frame.origin.x, compact_frame.origin.y, 520, 208), True)
    ui.render(scenarios["stale"])
    assert isclose(ui.card_slots["weekly"].frame().size.width, (520 - 32 - 16) / 3, abs_tol=0.5)
    assert isclose(F.NSMidX(ui.card_rings["weekly"].frame()), 260.0, abs_tol=0.5)
    assert_card_refresh_layout(ui)
    capture(ui.card, artifacts / "card-quota-rings-wide.png")
    ui.render(scenarios["missing"])
    assert ui.card_slots["weekly"].frame().size.width == 220
    assert F.NSMidX(ui.card_rings["weekly"].frame()) == 260
    ui.card.setFrame_display_(compact_frame, True)
    ui.render(edges)

    # Clear bar-mode geometry persisted by earlier performClose_ so first-open ring auto-fit is tested.
    storage.geometry_path.unlink(missing_ok=True)
    restored = MonitorUI(FakeMonitor(edges), Storage(storage.data_dir, MemoryKeyring()))
    try:
        restored.create_card()
        assert restored.quota_style == "ring"
        assert restored.card.frame().size.height == RING_CARD_MIN_HEIGHT
        assert not restored.card_rings["weekly"].isHidden()
        restored.show_details()
        height = restored.details.contentView().bounds().size.height
        screen = restored.details.screen() or A.NSScreen.mainScreen()
        work_h = float(screen.visibleFrame().size.height) if screen is not None else 900.0
        expected_cap = max(RING_DETAIL_MAX_HEIGHT, dynamic_ring_detail_max_height(work_h))
        assert 360 <= height <= expected_cap
        capture(restored.details, artifacts / "details-quota-rings-compact.png")
        restored.details.setContentSize_(F.NSMakeSize(520, 500))
        restored.details.orderOut_(None)
        restored.show_details()
        assert restored.details.contentView().bounds().size.height == 500
    finally:
        if restored.details is not None:
            restored.details.orderOut_(None)
        restored.card.orderOut_(None)
        restored.card.close()
        ui.app.setDelegate_(ui.actions)

    ui.open_settings("preferences")
    assert ui.quota_style_popup.titleOfSelectedItem() == "圆环"
    ui.quota_style_popup.selectItemWithTitle_("默认")
    ui.save_button.performClick_(None)
    assert ui.card.contentMinSize().height == CARD_MIN_HEIGHT
    assert ui.card.frame().size.height == RING_CARD_MIN_HEIGHT
    assert all(ring.isHidden() for ring in ui.card_rings.values())
    assert any(isinstance(view, QuotaBar) for view in ui.details_scroll.documentView().subviews())
    assert ui.monitor.refresh_count == refreshes
    ui.close_settings()


def card_hit_test(ui, point):
    native_point = ui.card_view.convertPoint_toView_(point, ui.card_view.superview())
    return ui.card_view.hitTest_(native_point)


def card_refresh_probe_points(ui):
    button = ui.card_refresh_button
    hit = button.hitFrame()
    x, y, width, height = hit.origin.x, hit.origin.y, hit.size.width, hit.size.height
    cx, cy = x + width / 2, y + height / 2
    inside = [
        F.NSMakePoint(cx, cy),
        F.NSMakePoint(x + 0.5, cy), F.NSMakePoint(x + width - 0.5, cy),
        F.NSMakePoint(cx, y + 0.5), F.NSMakePoint(cx, y + height - 0.5),
    ]
    outside = [
        F.NSMakePoint(x - 0.5, cy), F.NSMakePoint(x + width + 0.5, cy),
        F.NSMakePoint(cx, y - 0.5), F.NSMakePoint(cx, y + height + 0.5),
    ]
    card_height = ui.card_view.bounds().size.height
    outside.append(F.NSMakePoint(cx, card_height - cy))
    for px in (x + 1, x + width - 1):
        for py in (y + 1, y + height - 1):
            inside.append(F.NSMakePoint(px, py))
    for label in (ui.card_updated,) if not ui.card_updated.isHidden() else ():
        bounds = label.frame()
        outside.append(F.NSMakePoint(
            bounds.origin.x + bounds.size.width / 2,
            bounds.origin.y + bounds.size.height / 2,
        ))
    return inside, outside


def assert_card_refresh_layout(ui):
    button = ui.card_refresh_button
    frame = button.frame()
    hit = button.hitFrame()
    size = ui.card_view.bounds().size
    show_text = bool(button.title())
    if show_text:
        assert frame.size.width >= 32 and frame.size.height >= 28
        right = RING_CARD_MARGIN if ui.quota_style == "ring" else 12
        bottom = RING_CARD_FOOTER_INSET if ui.quota_style == "ring" else 8
        assert round(size.width - frame.origin.x - frame.size.width) == right
        assert round(size.height - frame.origin.y - frame.size.height) == bottom
        assert button.alphaValue() == 1.0
    else:
        assert frame.size.width >= 24 and frame.size.height >= 24
        margin = RING_CARD_MARGIN if ui.quota_style == "ring" else 14
        assert round(size.width - frame.origin.x - frame.size.width) == margin
        assert frame.origin.y <= 16
        ui.set_card_hovered(False)
        if not ui.state.is_refreshing:
            assert button.alphaValue() == 0.0
        ui.set_card_hovered(True)
        assert button.alphaValue() == 1.0
        ui.set_card_hovered(False)
    assert hit == frame
    inside, outside = card_refresh_probe_points(ui)
    for point in inside:
        assert card_hit_test(ui, point) == button
    for point in outside:
        assert card_hit_test(ui, point) == ui.card_view
    native_center = ui.card_view.convertPoint_toView_(inside[0], ui.card_view.superview())
    assert native_center.y != inside[0].y
    assert ui.card_view.hitTest_(native_center) == button
    right_resize = F.NSMakePoint(size.width - 2, hit.origin.y + hit.size.height / 2)
    bottom_resize = F.NSMakePoint(hit.origin.x + hit.size.width / 2, size.height - 2)
    assert card_hit_test(ui, right_resize) == ui.card_view
    assert ui.card_view._edges_at(right_resize) == frozenset({"right"})
    assert card_hit_test(ui, bottom_resize) == ui.card_view
    assert ui.card_view._edges_at(bottom_resize) == frozenset({"bottom"})
    corner = F.NSMakePoint(size.width - 2, size.height - 2)
    assert card_hit_test(ui, corner) == ui.card_view
    assert ui.card_view._edges_at(corner) == frozenset({"right", "bottom"})
    if show_text and not ui.card_updated.isHidden():
        assert ui.card_updated.frame().origin.x + ui.card_updated.frame().size.width <= frame.origin.x
    expected_tip = ui.display.action
    assert button.toolTip() == expected_tip
    assert button.view_stringForToolTip_point_userData_(
        button, 0, F.NSMakePoint(0, 0), None,
    ) == expected_tip
    return inside, outside


def click_card_at(ui, point):
    target = card_hit_test(ui, point)
    if target == ui.card_refresh_button:
        target.performClick_(None)
    else:
        assert target == ui.card_view
        event = FakeMouseEvent(ui.card_view.convertPoint_toView_(point, None))
        target.mouseDown_(event)
        target.mouseUp_(event)


def assert_card_refresh_activation(ui, should_refresh):
    inside, outside = assert_card_refresh_layout(ui)
    refresh_count = ui.monitor.refresh_count
    frame = ui.card.frame()
    for point in outside:
        click_card_at(ui, point)
    assert ui.monitor.refresh_count == refresh_count
    assert ui.card.frame().origin == frame.origin and ui.card.frame().size == frame.size
    ui.details.orderOut_(None)
    click_card_at(ui, inside[0])
    assert ui.monitor.refresh_count == refresh_count + int(should_refresh)
    assert ui.card.frame().origin == frame.origin and ui.card.frame().size == frame.size
    assert not ui.details.isVisible()


def check_card_interactions_and_resize(ui, storage):
    assert not hasattr(ui, "card_menu_button")
    assert not hasattr(ui, "card_details_button")
    assert ui.make_menu().itemWithTitle_("打开用量详情") is not None
    card_menu = ui.make_menu(include_details=False)
    assert card_menu.itemWithTitle_("打开用量详情") is None
    assert card_menu.itemWithTitle_("立即刷新") is not None
    assert card_menu.itemWithTitle_("显示模式") is not None
    ui.details.orderOut_(None)
    assert_card_refresh_activation(ui, should_refresh=True)
    state = ui.state
    ui.render(replace(state, is_refreshing=True))
    assert not ui.card_refresh_button.isEnabled()
    assert ui.card_refresh_button.accessibilityLabel() == "正在刷新…"
    assert_card_refresh_activation(ui, should_refresh=False)
    ui.render(state)
    assert ui.card_refresh_button.isEnabled()
    assert ui.card_refresh_button.accessibilityLabel() == "立即刷新"
    assert not ui.details.isVisible()
    frame = ui.card.frame()
    current = [F.NSMakePoint(frame.origin.x + 180, frame.origin.y + 80)]
    ui.card_view._mouse_location = lambda: current[0]
    event = FakeMouseEvent(F.NSMakePoint(180, 80))
    ui.card_view.mouseDown_(event)
    ui.card_view.mouseUp_(event)
    assert ui.details.isVisible()
    ui.details.orderOut_(None)
    for point in (F.NSMakePoint(200, 20), F.NSMakePoint(300, 100), F.NSMakePoint(30, 120)):
        assert card_hit_test(ui, point) == ui.card_view
    assert ui.card_view._edges_at(F.NSMakePoint(0, 0)) == frozenset({"left", "top"})
    assert ui.card_view._edges_at(F.NSMakePoint(383, 132)) == frozenset({"right", "bottom"})
    assert ui.card_view._edges_at(F.NSMakePoint(180, 80)) == frozenset()
    assert ui.card.contentMinSize().width == 320
    assert ui.card.contentMinSize().height == CARD_MIN_HEIGHT

    visible = ui.card.screen().visibleFrame()
    ui.card.setFrameOrigin_(F.NSMakePoint(
        visible.origin.x + (visible.size.width - frame.size.width) / 2,
        visible.origin.y + (visible.size.height - frame.size.height) / 2,
    ))
    frame = ui.card.frame()
    width = min(520, round(visible.size.width))
    height = min(240, round(visible.size.height))
    current[0] = F.NSMakePoint(frame.origin.x + frame.size.width - 2, frame.origin.y + 2)
    event = FakeMouseEvent(F.NSMakePoint(frame.size.width - 2, 2))
    ui.card_view.mouseDown_(event)
    assert ui.card_view.resize_edges == frozenset({"right", "bottom"})
    current[0] = F.NSMakePoint(current[0].x + width - frame.size.width, current[0].y - height + frame.size.height)
    ui.card_view.mouseDragged_(event)
    ui.card_view.mouseUp_(event)
    resized = ui.card.frame()
    assert round(resized.size.width) == width
    assert round(resized.size.height) == height

    current[0] = F.NSMakePoint(resized.origin.x + resized.size.width / 2, resized.origin.y + resized.size.height / 2)
    event = FakeMouseEvent(F.NSMakePoint(resized.size.width / 2, resized.size.height / 2))
    ui.card_view.mouseDown_(event)
    assert ui.card_view.resize_edges == frozenset()
    current[0] = F.NSMakePoint(current[0].x + 30, current[0].y + 20)
    ui.card_view.mouseDragged_(event)
    ui.card_view.mouseUp_(event)
    expected = ui.card.frame()
    assert round(expected.origin.x - resized.origin.x) == 30
    assert round(expected.origin.y - resized.origin.y) == 20
    assert round(expected.size.width) == width and round(expected.size.height) == height
    assert storage.load_widget_preferences() == ui.preferences
    assert (ui.preferences.width, ui.preferences.height) == (round(expected.size.width), round(expected.size.height))
    column_widths = {round(view.frame().size.width, 2) for view in ui.card_values.values()}
    assert len(column_widths) == 1
    for view in list(ui.card_values.values()) + [ui.card_title, ui.card_status, ui.card_updated]:
        assert view.frame().origin.x + view.frame().size.width <= ui.card_view.bounds().size.width + 0.01
    assert_card_refresh_layout(ui)
    restored = MonitorUI(FakeMonitor(ui.state), Storage(storage.data_dir, MemoryKeyring()))
    try:
        restored.create_card()
        assert restored.preferences == ui.preferences
        assert restored.card.frame().size.width == expected.size.width
        assert restored.card.frame().size.height == expected.size.height
    finally:
        restored.card.orderOut_(None)
        restored.card.close()
        ui.app.setDelegate_(ui.actions)
