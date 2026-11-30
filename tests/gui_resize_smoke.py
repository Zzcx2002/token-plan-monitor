"""Offline mouse-resize, minimum-layout and restart checks at three DPI scales."""
import ctypes
import tempfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import gui_smoke
from gui_preview import ARTIFACTS, EmptyKeyring, FakeMonitor, scenarios
from gui_theme_preview import assert_layout, capture_screen, pump
from token_plan_monitor.appearance import (
    DETAIL_RING_SIZE, DETAIL_RING_STROKE, RING_ACTION_HEIGHT, RING_CARD_MIN_HEIGHT,
    RING_CARD_VALUE_WIDTH, RING_DETAIL_MAX_HEIGHT, AppearancePreferences, headroom_palette,
    headroom_threshold_color, ring_card_layout,
)
from token_plan_monitor.desktop_widget import BAR_CARD_MIN_HEIGHT
from token_plan_monitor.models import CARD_MIN_WIDTH, CacheError
from token_plan_monitor.presentation import display_remaining, headroom_for_reading
from token_plan_monitor.storage import Storage
from token_plan_monitor.ui import MonitorUI
from token_plan_monitor.ui_graphics import dpi_scale, quota_ring_image


def check_quota_rings(app, storage, mode):
    card = app.desktop_widget
    app._set_theme(mode)
    scenarios_by_name = dict(scenarios())
    base = scenarios_by_name["agent"]
    windows = tuple(replace(window, used_percent=used, used=used * 10)
                    for window, used in zip(base.snapshot.windows, (0, 75, 104)))
    edges = replace(base, snapshot=replace(base.snapshot, windows=windows))
    app._render_state(edges)
    app.popup.geometry(f"{app.px(360)}x{app.px(340)}+40+40")
    app._details_expanded.clear()
    app.rows["weekly"]["disclosure"].invoke()
    width, height = app.px(CARD_MIN_WIDTH), app.px(BAR_CARD_MIN_HEIGHT)
    x = card.window.winfo_x()
    _, _, _, bottom = card._work_area(x, card.window.winfo_y(), width, height)
    card.window.geometry(f"{width}x{height}+{x}+{bottom-height}")
    pump(app)

    original = storage.load_appearance()
    app.monitor.request_refresh = Mock()
    app.monitor.update_preferences = Mock()
    app.open_settings("preferences")
    dialog = app._settings_dialog
    dialog.quota_style_var.set("ring")
    assert app.quota_style == "default"
    dialog.cancel_button.invoke()
    assert storage.load_appearance() == original

    app.open_settings("preferences")
    dialog = app._settings_dialog
    assert dialog.quota_style_var.get() == "default"
    dialog.quota_style_var.set("ring")
    with patch.object(storage, "save_appearance", side_effect=CacheError("无法写入外观偏好")):
        dialog.save_button.invoke()
        assert dialog.messages["preferences"] == ("无法写入外观偏好", "error")
        assert app.quota_style == "default"
        assert storage.load_appearance() == original
    dialog.save_button.invoke()
    assert dialog.messages["preferences"] == ("偏好已保存", "ok")
    dialog.cancel_button.invoke()
    pump(app)
    assert app._details_expanded == {"weekly"}
    assert "已用 75.0%" in app.rows["weekly"]["details"].cget("text")
    assert app.quota_style == "ring"
    assert storage.load_appearance() == replace(original, quota_style="ring")
    assert card._size == (width, app.px(RING_CARD_MIN_HEIGHT))
    assert card.window.winfo_y() + card._size[1] <= bottom
    assert app.rows["weekly"]["summary"].grid_info()["row"] == 1
    assert (card.card.ring_value_font.measure("100.0") + card.card.ring_percent_font.measure("%")
            <= RING_CARD_VALUE_WIDTH * card.card.scale)
    card.geometry.flush()
    assert abs(storage.load_window_size("widget")[1] - RING_CARD_MIN_HEIGHT) < 1

    counts = [replace(edges, snapshot=replace(edges.snapshot, windows=windows[:count]))
              for count in (1, 2, 3)]
    for state in (*counts, scenarios_by_name["low"], scenarios_by_name["stale"],
                  scenarios_by_name["unconfigured"]):
        app._render_state(state)
        pump(app)
        assert_layout(app.popup, app.popup_body)
        readings = app._display.readings
        rings = card.card.find_withtag("quota-ring")
        assert len(rings) == len(readings)
        scale = card.card.scale
        layout = ring_card_layout(card.card.winfo_width()/scale, card.card.winfo_height()/scale, len(readings))
        assert all(abs(card.card.coords(item)[0] - center*scale) <= 1 for item, center in zip(rings, layout.centers))
        for reading in readings:
            row = app.rows[reading.kind]
            assert row["ring"].winfo_ismapped()
            assert not row["progress"].winfo_ismapped()
            assert row["remaining"].cget("text") == reading.value
            percent = display_remaining(reading.window)
            threshold = float(app._state.alert_threshold_percent)
            start, end = headroom_palette(app.colors, headroom_for_reading(reading, threshold))
            thresh_color = headroom_threshold_color(app.colors, percent, threshold)
            expected = quota_ring_image(
                app.px(DETAIL_RING_SIZE), app.px(DETAIL_RING_STROKE),
                percent, app.colors["trough"], start,
                end_color=end, threshold=threshold, show_ticks=False, show_tip=False,
                depleted_track=app.colors.get("depleted_trough"),
                tick_color=app.colors.get("headroom_tick"),
                threshold_color=thresh_color,
            )
            assert row["ring"]._ring_image.tobytes() == expected.tobytes()
            ring_center_y = row["ring"].winfo_y() + row["ring"].winfo_height() / 2
            assert row["disclosure"].winfo_height() == app.px(RING_ACTION_HEIGHT)
            for item in (row["period"], row["remaining"], row["disclosure"]):
                assert abs(item.winfo_y() + item.winfo_height() / 2 - ring_center_y) <= 1
        for item in card.card.find_all():
            if card.card.type(item) == "text" or item in rings:
                left, top, right, bottom = card.card.bbox(item)
                assert min(left, top) >= 0 and right <= card.card.winfo_width() and bottom <= card.card.winfo_height()

    app._render_state(edges)
    pump(app)
    disclosure = app.rows["weekly"]["disclosure"]
    disclosure.focus_force()
    app.popup.geometry(f"{app.px(640)}x{app.px(420)}+40+40")
    pump(app)
    assert app.rows["weekly"]["summary"].grid_info()["row"] == 0
    assert app.popup.focus_get() is disclosure
    assert_layout(app.popup, app.popup_body)
    other = "dark" if mode == "light" else "light"
    app._set_theme(other, persist=True)
    assert app.popup.focus_get() is disclosure
    assert storage.load_appearance() == AppearancePreferences(other, "ring")
    assert app.rows["weekly"]["ring"].winfo_ismapped()
    app.monitor.request_refresh.assert_not_called()
    app.monitor.update_preferences.assert_not_called()


def check_initial_ring_popup(storage, mode, scale):
    storage.save_appearance(AppearancePreferences(mode))
    app = MonitorUI(FakeMonitor(), storage)
    app.root.tk.call("tk", "scaling", (96/72)*scale)
    try:
        app._configure_style()
        app._create_popup()
        app._render_state(scenarios()[0][1])
        app._set_quota_style("ring")
        assert not app.popup_geometry.initialized
        app.show_popup()
        pump(app)
        assert app.px(340) <= app.popup.winfo_height() <= app.px(RING_DETAIL_MAX_HEIGHT)
        assert app.refresh_button.winfo_height() == app.px(RING_ACTION_HEIGHT)
        assert_layout(app.popup, app.popup_body)
    finally:
        app.shutdown()


def run(mode, scale):
    with tempfile.TemporaryDirectory(dir=ARTIFACTS) as temporary:
        storage = Storage(Path(temporary), EmptyKeyring())
        storage.save_appearance(AppearancePreferences(mode))
        app = MonitorUI(FakeMonitor(), storage)
        app.claude_paths_override = (storage.data_dir / "settings.json", storage.data_dir / "onboarding.json")
        app.root.tk.call("tk", "scaling", (96/72)*scale)
        app._configure_style()
        failures = []
        app.root.report_callback_exception = lambda *error: failures.append(error)
        try:
            app._create_popup()
            app._create_desktop_widget()
            app._state = scenarios()[0][1]
            app._render_state(app._state)
            app.show_popup()
            pump(app)
            factor = dpi_scale(app.popup)
            for width, height in ((360, 340), (640, 650)):
                app.popup.geometry(f"{round(width*factor)}x{round(height*factor)}+40+40")
                pump(app)
                assert_layout(app.popup, app.popup_body)
                if width == 360:
                    viewport = app.popup_body.canvas
                    top = viewport.winfo_rooty()
                    bottom = top + viewport.winfo_height()
                    for row in app.rows.values():
                        frame = row["frame"]
                        assert top <= frame.winfo_rooty() and frame.winfo_rooty() + frame.winfo_height() <= bottom
                size = app.popup.winfo_width(), app.popup.winfo_height()
                app._toggle_details()
                app._render_state(app._state)
                app._set_theme("dark" if mode == "light" else "light")
                pump(app)
                assert size == (app.popup.winfo_width(), app.popup.winfo_height())
            app.open_settings()
            pump(app)
            app.settings_window.geometry(f"{round(400*factor)}x{round(350*factor)}+40+40")
            pump(app)
            assert_layout(app.settings_window, app.settings_body)
            app._close_settings(app.settings_window)
            card = app.desktop_widget
            card.on_open = Mock()
            x, y = card.window.winfo_rootx(), card.window.winfo_rooty()
            w, h = card._size
            press = SimpleNamespace(x_root=x+w-2, y_root=y+h-2, widget=card.card)
            card._on_press(press)
            card._on_drag(SimpleNamespace(x_root=x+w+round(120*factor),
                                          y_root=y+h+round(60*factor)))
            pump(app)
            card._on_release(press)
            assert not card.on_open.called
            enlarged = card._size
            card.render(app._state)
            pump(app)
            assert card._size == enlarged
            assert not hasattr(card.window, "_material_shadow")
            # 280 is a legacy v0.2.0 geometry forced below the new 320 minimum:
            # the three columns must still stay inside the card. 320 is the real
            # minimum the drag floor and WindowGeometry now enforce.
            for width, height in ((280, 124), (320, 124), (520, 240)):
                card.window.geometry(f"{round(width*factor)}x{round(height*factor)}+700+40")
                pump(app)
                for item in card.card.find_all():
                    if card.card.type(item) == "text":
                        x1, y1, x2, y2 = card.card.bbox(item)
                        assert min(x1, y1) >= 0
                        assert x2 <= card.card.winfo_width() and y2 <= card.card.winfo_height()
            card.geometry.flush()
            app.popup_geometry.flush()
            expected = storage.load_window_size("widget")
            if scale == 1:
                app.popup.withdraw()
                capture_screen(card.card, f"resize-{mode}-widget.png")
                app.show_popup()
            check_quota_rings(app, storage, mode)
            card.window.geometry(f"{app.px(expected[0])}x{app.px(expected[1])}")
            pump(app)
            card.geometry.flush()
            expected = storage.load_window_size("widget")
            assert not failures, failures
        finally:
            app.shutdown()
        restarted = MonitorUI(FakeMonitor(), storage)
        restarted.claude_paths_override = app.claude_paths_override
        restarted.root.tk.call("tk", "scaling", (96/72)*scale)
        try:
            restarted._create_desktop_widget()
            restarted._create_popup()
            restarted._render_state(scenarios()[0][1])
            restarted.show_popup()
            pump(restarted)
            card = restarted.desktop_widget
            actual = tuple(n/dpi_scale(card.window) for n in card._size)
            assert all(abs(a-b) < 2 for a, b in zip(actual, expected)), (actual, expected)
            assert restarted.quota_style == "ring"
            assert len(card.card.find_withtag("quota-ring")) == 3
            ring_height = card._size[1]
            restarted.open_settings("preferences")
            dialog = restarted._settings_dialog
            assert dialog.quota_style_var.get() == "ring"
            dialog.quota_style_var.set("default")
            dialog.save_button.invoke()
            pump(restarted)
            assert card.geometry.minimum == (CARD_MIN_WIDTH, BAR_CARD_MIN_HEIGHT)
            assert card._size[1] == ring_height
            assert not card.card.find_withtag("quota-ring")
            assert restarted.rows["weekly"]["progress"].winfo_ismapped()
        finally:
            restarted.shutdown()
        check_initial_ring_popup(Storage(storage.data_dir / "first-open", EmptyKeyring()), mode, scale)
        print(f"PASS resize {mode} {scale:.0%}: minimum, mouse, refresh, theme, quota rings, persistence")


if __name__ == "__main__":
    ARTIFACTS.mkdir(exist_ok=True)
    gui_smoke.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    for mode in ("light", "dark"):
        for scale in (1.0, 1.5, 2.0):
            run(mode, scale)
