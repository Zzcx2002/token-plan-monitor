"""Exercise isolated Windows UI behaviour without touching the running monitor."""
import ctypes
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from dataclasses import replace
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace
from unittest.mock import patch

from gui_preview import ARTIFACTS, FakeMonitor, snapshot
from token_plan_monitor.models import MonitorViewState, WindowTrend
from token_plan_monitor.presentation import WINDOW_LABELS, card_title
from token_plan_monitor.providers import get_provider
from token_plan_monitor.storage import Storage
from token_plan_monitor.ui import MonitorUI
from token_plan_monitor.ui_graphics import native_handle


class MemoryKeyring:
    def __init__(self):
        self.values = {}
        self.writes = 0

    def get_password(self, service, username):
        return self.values.get((service, username))

    def set_password(self, service, username, value):
        self.values[service, username] = value
        self.writes += 1


class Monitor(FakeMonitor):
    def __init__(self):
        super().__init__()
        self.configuration_updates=0
        self.refreshes=0

    def request_refresh(self):
        self.refreshes+=1

    def update_configuration(self, settings, credentials, *, query=False):
        self.saved = (settings, credentials)
        self.configuration_updates += 1
        return super().update_configuration(settings, credentials, query=query)


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


def finish_connection(app, monitor):
    state = monitor.finish_query()
    app._render_state(state)
    app._settings_dialog.update_account_query(state)


def main():
    with tempfile.TemporaryDirectory(dir=ARTIFACTS) as temporary:
        monitor = Monitor()
        app = MonitorUI(monitor, Storage(Path(temporary), MemoryKeyring()))
        try:
            app._create_popup()
            app._create_desktop_widget()
            state = MonitorViewState(status='ok', snapshot=snapshot('agent_plan'))
            app._state = monitor.state = state
            app._render_state(state)
            card = app.desktop_widget
            app.root.after(80, app.root.quit)
            app.root.mainloop()
            # Desktop card: all three quota windows in WINDOW_ORDER, the single
            # lowest-remaining column carries the "· 最低" marker, the title
            # names the provider plus plan/tier, and values come from the snapshot.
            canvas = card.card
            texts = [canvas.itemcget(item, "text") for item in canvas.find_all()
                     if canvas.type(item) == "text"]
            joined = "|".join(texts)
            assert card_title(state) in texts
            for kind in ("five_hour", "weekly", "monthly"):
                assert WINDOW_LABELS[kind] + "剩余" in joined
            assert "75.4%" in texts and "41.8%" in texts and "61.4%" in texts
            # Only returned quota windows appear on the card.
            partial = replace(
                state,
                snapshot=replace(
                    state.snapshot,
                    windows=tuple(w for w in state.snapshot.windows
                                  if w.kind != "monthly"),
                ),
            )
            app._render_state(partial)
            partial_texts = [canvas.itemcget(item, "text") for item in canvas.find_all()
                             if canvas.type(item) == "text"]
            assert "每月剩余" not in partial_texts and "—" not in partial_texts
            app._render_state(state)
            from token_plan_monitor.history import QuotaSource
            source = QuotaSource(state.provider, "cn-beijing", "0" * 12)
            app.storage.save_snapshot(state.snapshot, source)
            cache_before=app.storage.snapshot_path(source).read_bytes()
            initial_card=card.window
            initial_popup=app.popup
            initial_position=(card.window.winfo_x(),card.window.winfo_y())
            app._toggle_details()
            app._render_state(replace(state,is_refreshing=True))
            app._render_state(state)
            assert app._details_expanded
            app._set_theme("dark",persist=True)
            app.root.after(80,app.root.quit)
            app.root.mainloop()
            assert app.theme.name=="dark" and app._details_expanded
            assert app.popup is initial_popup and card.window is initial_card
            assert (card.window.winfo_x(),card.window.winfo_y())==initial_position
            assert app._state.snapshot is state.snapshot
            assert app.storage.snapshot_path(source).read_bytes()==cache_before
            assert monitor.refreshes==0 and monitor.configuration_updates==0
            # Trends use the same shared meanings in collapsed and expanded rows.
            normal = WindowTrend(kind="five_hour", sample_count=6,
                                 span_seconds=10800, percent_per_hour=2.5,
                                 absolute_per_hour=123.4)
            exhausting = WindowTrend(
                kind="weekly", sample_count=6, span_seconds=10800,
                percent_per_hour=4.0,
                exhausted_at=datetime.now(UTC) + timedelta(hours=5),
                resets_before_exhaustion=False,
            )
            thin = WindowTrend(kind="monthly", sample_count=2,
                               span_seconds=60, percent_per_hour=None)
            trending = replace(state, trends=(normal, exhausting, thin))
            app._render_state(trending)
            five_hour = app.rows["five_hour"]["details"]
            assert "消耗约 2.5%/小时" in five_hour.cget("text")
            assert "约 123.4 AFP/小时" in five_hour.cget("text")
            weekly = app.rows["weekly"]["summary"]
            assert "耗尽" in weekly.cget("text")
            assert weekly.cget("style") == "CardWarning.TLabel"
            assert "记录不足，持续使用后可预测" in app.rows["monthly"]["details"].cget("text")
            app._render_state(state)
            assert "消耗约" not in five_hour.cget("text")
            app.open_settings("preferences")
            app.root.after(80,app.root.quit)
            app.root.mainloop()
            light=next(w for w in descendants(app.settings_window)
                       if isinstance(w,ttk.Radiobutton) and w.cget("text")=="浅色")
            light.invoke()
            assert app.theme.name=="light"
            assert app.storage.load_appearance().theme=="dark"
            cancel=next(w for w in descendants(app.settings_window)
                        if isinstance(w,ttk.Button) and w.cget("text")=="取消")
            cancel.invoke()
            assert app.theme_mode=="dark" and app.theme.name=="dark"
            assert app._details_expanded
            with patch("token_plan_monitor.appearance.system_theme",return_value="light"):
                app._set_theme("system",persist=True)
                assert app.theme.name=="light"
                with patch("token_plan_monitor.appearance.system_theme",return_value="dark"):
                    app.root.after_cancel(app._theme_poll_after)
                    app._poll_theme()
                    assert app.theme.name=="dark" and app.theme_mode=="system"
            assert monitor.refreshes==0 and monitor.configuration_updates==0
            app._set_theme("light",persist=True)
            opened = []
            card.on_open = lambda: opened.append(True)
            x, y = card.window.winfo_x(), card.window.winfo_y()
            card._on_press(SimpleNamespace(x_root=x+40, y_root=y+40))
            card._on_release(SimpleNamespace())
            assert len(opened) == 1
            card._on_press(SimpleNamespace(x_root=x+40, y_root=y+40))
            card._on_drag(SimpleNamespace(x_root=x+10, y_root=y+10))
            app.root.after(80, app.root.quit)
            app.root.mainloop()
            card._on_release(SimpleNamespace())
            assert len(opened) == 1, 'Dragging must not open the popup'
            assert app.storage.load_widget_preferences().x == card.window.winfo_x()
            card.toggle_topmost()
            app.root.after(80, app.root.quit)
            app.root.mainloop()
            assert not card.topmost
            get_style = ctypes.windll.user32.GetWindowLongW
            get_style.argtypes = [ctypes.c_void_p, ctypes.c_int]
            assert not get_style(native_handle(card.window), -20) & 8
            card._show_hover()
            app.root.after(80, app.root.quit)
            app.root.mainloop()
            assert card._hover.winfo_viewable()
            card.set_visible(False)
            app.root.after(80, app.root.quit)
            app.root.mainloop()
            assert not card.window.winfo_viewable() and not card._hover.winfo_viewable()
            card.set_visible(True)
            app.root.after(80, app.root.quit)
            app.root.mainloop()
            assert card.window.winfo_viewable()

            assert not hasattr(card.window,"_material_shadow")
            assert not card.window._window_effects.shadow

            app.show_popup()
            app.root.after(80, app.root.quit)
            app.root.mainloop()
            app.popup.event_generate('<Escape>')
            app.root.after(80, app.root.quit)
            app.root.mainloop()
            assert not app.popup.winfo_viewable()
            app.open_settings()
            app.root.after(80, app.root.quit)
            app.root.mainloop()
            buttons = [w for w in descendants(app.settings_window) if isinstance(w, ttk.Button)]
            save = next(w for w in buttons if w.cget('text') == '保存并查询')
            save.invoke()
            app.root.after(80,app.root.quit)
            app.root.mainloop()
            assert app._settings_entries["access_key"].instate(["invalid"])
            assert app._settings_errors["access_key"].cget("text")
            # ttk.Combobox subclasses ttk.Entry in this Tk build; the provider
            # selector must not be mistaken for a credential field.
            app._settings_entries["access_key"].insert(0, "offline-test-access-key")
            app._settings_entries["secret_key"].insert(0, "offline-test-secret")
            save.invoke()
            app.root.after(80, app.root.quit)
            app.root.mainloop()
            assert app.settings_window is not None
            finish_connection(app, monitor)
            assert app.settings_window is None
            assert monitor.saved[0].refresh_minutes == 15
            assert app.storage.load_credentials().access_key_id == 'offline-test-access-key'
            # Preferences validate and save independently of the account.
            app.open_settings("preferences")
            app.root.after(80, app.root.quit)
            app.root.mainloop()
            save = next(w for w in descendants(app.settings_window)
                        if isinstance(w, ttk.Button) and w.cget('text') == '保存偏好')
            app._settings_entries["alert_threshold"].delete(0, "end")
            app._settings_entries["alert_threshold"].insert(0, "0")
            save.invoke()
            app.root.after(80, app.root.quit)
            app.root.mainloop()
            assert app.settings_window is not None
            assert app._settings_entries["alert_threshold"].instate(["invalid"])
            app._settings_entries["alert_threshold"].delete(0, "end")
            app._settings_entries["alert_threshold"].insert(0, "25")
            app._settings_alert_reset.set(True)
            save.invoke()
            app._settings_dialog.show_page("account")
            # Real provider switch: an unsupported region falls back to the
            # provider default, interval and alert values carry over, and the
            # form shows the new provider's own (empty) vault pair.
            app._settings_entries["region"].delete(0, "end")
            app._settings_entries["region"].insert(0, "us-east-1")
            dialog = app._settings_dialog
            dialog.provider_var.set(get_provider("bailian").label)
            dialog._schedule_rebuild()
            app.root.after(80, app.root.quit)
            app.root.mainloop()
            assert dialog.provider == "bailian"
            assert app._settings_entries["region"].get() == "cn-beijing"
            assert app._settings_entries["refresh"].get() == "15"
            assert app._settings_entries["alert_threshold"].get() == "25"
            assert app._settings_alert_reset.get() is True
            assert app._settings_entries["access_key"].get() == ""
            app._settings_entries["access_key"].insert(0, "bailian-test-ak")
            app._settings_entries["secret_key"].insert(0, "bailian-test-sk")
            save = next(w for w in descendants(app.settings_window)
                        if isinstance(w, ttk.Button) and w.cget('text') == '保存并查询')
            save.invoke()
            app.root.after(80, app.root.quit)
            app.root.mainloop()
            finish_connection(app, monitor)
            assert app.settings_window is None
            saved_alert = app.storage.load_settings().alert
            assert saved_alert.threshold_percent == 25 and saved_alert.notify_on_reset
            assert monitor.saved[0].alert == saved_alert
            assert app.storage.load_settings().provider == "bailian"
            assert monitor.saved[0].provider == "bailian"
            # Each provider owns its vault pair: the switch never overwrites
            # the previous provider's secret and the new one lands separately.
            assert app.storage.load_credentials("volcengine").access_key_id == "offline-test-access-key"
            assert app.storage.load_credentials("bailian").secret_access_key == "bailian-test-sk"
            # Tray toast channel: copy comes from the shared presentation layer.
            from token_plan_monitor.alerts import AlertEvent
            recorded = []
            app.icon = SimpleNamespace(notify=lambda body, title: recorded.append((title, body)))
            app._notify_alert(AlertEvent("low_quota", "five_hour", "volcengine", 8.0, 10))
            assert recorded and "额度偏低" in recorded[0][0] and "8.0%" in recorded[0][1]
            app.icon = None
            app.open_settings()
            app.root.after(80, app.root.quit)
            app.root.mainloop()
            cancel = next(w for w in descendants(app.settings_window)
                          if isinstance(w, ttk.Button) and w.cget('text') == '取消')
            cancel.invoke()
            assert app.settings_window is None
            updates=monitor.configuration_updates
            writes=app.storage._keyring.writes
            app.open_settings("preferences")
            app.root.after(80,app.root.quit)
            app.root.mainloop()
            dark=next(w for w in descendants(app.settings_window)
                      if isinstance(w,ttk.Radiobutton) and w.cget("text")=="深色")
            dark.invoke()
            save=next(w for w in descendants(app.settings_window)
                      if isinstance(w,ttk.Button) and w.cget("text")=="保存偏好")
            save.invoke()
            assert app.settings_window is not None
            app._settings_dialog.close()
            assert app.storage.load_appearance().theme=="dark"
            assert monitor.configuration_updates==updates and monitor.refreshes==0
            assert app.storage._keyring.writes==writes
            assert not app._details_expanded
            card.close()
            app.root.after(80, app.root.quit)
            app.root.mainloop()
            print('PASS: theme switching, system changes, persistence, rollback, no quota/keyring writes, details retention, trend captions, click, drag, topmost, hover, no outer shadow, Escape, validation, save, cancel, alert panel, tray toast')
        finally:
            app.shutdown()
        restarted=MonitorUI(Monitor(),Storage(Path(temporary),MemoryKeyring()))
        try:
            assert restarted.theme_mode=="dark" and restarted.theme.name=="dark"
        finally:
            restarted.shutdown()


if __name__ == '__main__':
    main()
