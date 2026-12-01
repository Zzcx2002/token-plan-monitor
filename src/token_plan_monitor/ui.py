from __future__ import annotations

import logging
import os
import queue
import threading
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from datetime import datetime, UTC
from tkinter import messagebox, ttk
from typing import Any

import pystray

from dataclasses import replace

from . import claude_code
from .agent_activity import AgentActivitySnapshot, AgentNotificationEvent, AgentPreferences
from .agent_island_tk import AgentIslandWindow
from .agent_monitor import AgentActivityMonitor
from .agent_presentation import (
    PHASE_LABELS,
    SOURCE_LABELS,
    agent_menu_lines,
    agent_notification_copy,
    agent_summary_pill,
    format_elapsed,
)
from .assets import make_tray_icon
from .appearance import (
    DETAIL_RING_SIZE, DETAIL_RING_STROKE, OUTER_PADDING, POPUP_BAR_HEIGHT, RING_CARD_FONTS,
    RING_DETAIL_FONTS, RING_DETAIL_INFO_GAP, RING_DETAIL_INFO_MIN_WIDTH, RING_DETAIL_MAX_HEIGHT,
    RING_DETAIL_PERIOD_WIDTH, RING_DETAIL_ROW_HEIGHT, RING_DETAIL_VALUE_WIDTH, RING_GAP,
    THEME_LABELS, AppearancePreferences, headroom_palette, headroom_threshold_color,
    installed_fonts, resolve_theme,
)
from .claude_code import ClaudeConfigError
from .desktop_widget import DesktopWidget
from .history_view import HistoryWindow
from .model_catalog import catalog_origin, fetch_model_ids, merge_model_options, official_catalog
from .ui_graphics import (
    QuotaRing, RoundedPanel, RoundedProgress, ScrollableBody, Tooltip, apply_window_effects,
    configure_rounded_buttons, dpi_scale, install_window_effects, window_work_area,
)
from .models import (
    ClaudeProviderPrefs,
    MonitorViewState,
    QueryError,
    provider_label,
)
from .monitor import UsageMonitor
from .paths import resource_path
from .providers import get_provider
from .settings_rules import resolve_claude_seed
from .settings_view import SettingsDialog
from .presentation import (
    WINDOW_LABELS,
    QuotaReading,
    alert_notification,
    card_title,
    detail_caption,
    display_remaining,
    headroom_for_reading,
    menu_context_line,
    menu_window_line,
    quota_display,
    tray_tooltip,
)
from .storage import Storage
from .window_geometry import WindowGeometry
from .window_chrome import WindowChrome

APP_ICON_PATH = resource_path("assets", "app.ico")
POPUP_WIDTH = 440

logger = logging.getLogger(__name__)


class MonitorUI:
    def __init__(
        self,
        monitor: UsageMonitor,
        storage: Storage,
        *,
        agent_monitor: AgentActivityMonitor | None = None,
    ):
        self.monitor = monitor
        self.storage = storage
        self.monitor.on_state = lambda state: self._events.put(("state", state))
        # Tray toast delivery for quota alerts; the shared monitor already
        # carries the trigger rules, Windows only supplies the channel.
        if getattr(self.monitor, "notifier", None) is None:
            self.monitor.notifier = self._notify_alert
        self._events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._closing = False
        self._state = MonitorViewState()
        self._display = quota_display(self._state)
        self._display_second = None
        self.agent_preferences = storage.load_agent_preferences()
        self._agent_snapshot = AgentActivitySnapshot()
        self.agent_monitor = agent_monitor if agent_monitor is not None else AgentActivityMonitor(
            storage,
            on_snapshot=lambda snap: self._events.put(("agent", snap)),
            on_notify=self._notify_agent,
        )
        self._menu_key: tuple[Any, ...] | None = None
        self._popup_positioned = False
        appearance = storage.load_appearance()
        self.theme_mode = appearance.theme
        self.quota_style = appearance.quota_style
        self.theme = resolve_theme(self.theme_mode)
        self.colors = dict(self.theme.colors)
        self._settings_dialog: SettingsDialog | None = None
        self._theme_poll_after: str | None = None
        self._event_poll_after: str | None = None
        self._tray_icons: dict[tuple[str, str], Any] = {}
        self._icon_key: tuple[str, str] | None = None
        self._alert_lock = threading.Lock()
        self._pending_alerts: list[Any] = []
        self._tooltips = []
        # Claude Code hookup: per-provider form memory so a provider switch
        # never discards typed choices. Non-secret drafts also persist to
        # claude.json; the inference-key draft is memory only and is cleared
        # on shutdown. Mirrors the macOS shell's app-level ownership.
        self._claude_drafts: dict[str, ClaudeProviderPrefs] = {}
        self._claude_key_drafts: dict[str, str] = {}
        self._pending_claude_writes: dict[str, tuple[Any, Any]] = {}
        # Live model catalogue: background threads only hand results back
        # through this queue; every Tk mutation happens in the 100ms drain.
        self._catalog_events: queue.SimpleQueue = queue.SimpleQueue()
        self._catalog_inflight: set[str] = set()
        self._catalog_status: dict[str, tuple[str, str]] = {}
        # Injectable seams so the offline smoke stubs the network call and
        # the confirmation dialog without touching a real ~/.claude.
        self._fetch_model_ids = fetch_model_ids
        self._confirm_override: Any = None
        self.claude_paths_override: tuple[Path, Path] | None = None
        self.inference_key: str | None = None
        # Raised while the Claude write confirmation runs its nested event
        # loop, so a queued provider rebuild cannot detach the form mid-write.
        self._applying_claude = False

        self.root = tk.Tk()
        self.font_family, self.latin_font = installed_fonts(tkfont.families(self.root))
        self.root.option_add("*Font", (self.font_family, 10))
        self.root.withdraw()
        self.root.title("火山方舟用量监控")
        self._apply_icon(self.root, default=True)
        self._configure_style()

        self.popup: tk.Toplevel | None = None
        self.plan_label: ttk.Label | None = None
        self.header_status_label: ttk.Label | None = None
        self.status_label: ttk.Label | None = None
        self.updated_label: ttk.Label | None = None
        self.content_frame: ttk.Frame | None = None
        self.quota_frame: ttk.Frame | None = None
        self.empty_frame: tk.Frame | None = None
        self.empty_title_label: ttk.Label | None = None
        self.empty_text_label: ttk.Label | None = None
        self.refresh_button: ttk.Button | None = None
        self.rows: dict[str, dict[str, Any]] = {}
        self.settings_window: tk.Toplevel | None = None
        self.settings_body: ScrollableBody | None = None
        self.history: HistoryWindow | None = None
        self.desktop_widget: DesktopWidget | None = None
        self.agent_island: AgentIslandWindow | None = None
        self.agent_panel: RoundedPanel | None = None
        self.agent_status_label: ttk.Label | None = None
        self.agent_rows_label: ttk.Label | None = None
        self.icon: pystray.Icon | None = None
        self._theme_poll_after = self.root.after(2000, self._poll_theme)

    @staticmethod
    def _apply_icon(window: tk.Tk | tk.Toplevel, default: bool = False) -> None:
        if not APP_ICON_PATH.exists():
            return
        try:
            if default:
                window.iconbitmap(default=str(APP_ICON_PATH))
            else:
                window.iconbitmap(str(APP_ICON_PATH))
        except tk.TclError:
            pass

    def px(self,value:int) -> int:
        return round(value*dpi_scale(self.root))

    def _configure_style(self) -> None:
        style = ttk.Style(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure(
            ".",
            font=(self.font_family, 10),
            background=self.colors["surface"],
            foreground=self.colors["text"],
        )
        style.configure("TFrame", background=self.colors["surface"])
        style.configure(
            "Card.TFrame",
            background=self.colors["card"],
            bordercolor=self.colors["border"],
            borderwidth=0,
            relief="flat",
        )
        style.configure("TLabel", background=self.colors["surface"], foreground=self.colors["text"])
        style.configure(
            "Card.TLabel", background=self.colors["card"], foreground=self.colors["text"]
        )
        style.configure(
            "Title.TLabel", font=(self.font_family, 15, "bold"), foreground=self.colors["text"]
        )
        style.configure(
            "Section.TLabel",
            font=(self.font_family, 10, "bold"),
            background=self.colors["card"],
            foreground=self.colors["text"],
        )
        style.configure("Muted.TLabel", foreground=self.colors["muted"])
        style.configure("Plan.TLabel", font=(self.latin_font, 10), foreground=self.colors["muted"])
        style.configure(
            "CardMuted.TLabel", background=self.colors["card"], foreground=self.colors["muted"]
        )
        style.configure(
            "CardWarning.TLabel", background=self.colors["card"], foreground=self.colors["warning"]
        )
        style.configure(
            "CardSuccess.TLabel", background=self.colors["card"], foreground=self.colors["success"]
        )
        style.configure("Success.TLabel", foreground=self.colors["success"])
        style.configure("Error.TLabel", foreground=self.colors["error"])
        style.configure("Warning.TLabel", foreground=self.colors["warning"])
        style.configure(
            "Remaining.TLabel",
            font=(self.latin_font, 18, "bold"),
            background=self.colors["card"],
            foreground=self.colors["text"],
        )
        style.configure(
            "WarningRemaining.TLabel",
            font=(self.latin_font, 18, "bold"),
            background=self.colors["card"],
            foreground=self.colors["warning"],
        )
        style.configure("ErrorRemaining.TLabel", font=(self.latin_font, 18, "bold"),
                        background=self.colors["card"], foreground=self.colors["error"])
        style.configure("CardError.TLabel", background=self.colors["card"], foreground=self.colors["error"])
        style.configure(
            "EmptyTitle.TLabel",
            font=(self.font_family, 12, "bold"),
            background=self.colors["card"],
            foreground=self.colors["text"],
        )
        style.configure(
            "WarningBanner.TLabel",
            background=self.colors["warning_surface"],
            foreground=self.colors["warning"],
            padding=(12, 8),
        )
        style.configure(
            "InfoBanner.TLabel",
            background=self.colors["info_surface"],
            foreground=self.colors["accent_active"],
            padding=(12, 8),
        )
        style.configure("TButton", padding=(self.px(12), self.px(8)), borderwidth=0, focusthickness=2)
        style.configure("Toolbar.TButton",padding=(self.px(6),self.px(4)),font=("Segoe UI Symbol",12),
                        background=self.colors["surface"],foreground=self.colors["text"])
        style.configure(
            "Primary.TButton",
            font=(self.font_family, 9, "bold"),
            foreground=self.colors["button_text"],
            background=self.colors["accent"],
            focuscolor=self.colors["accent"],
        )
        style.map(
            "Primary.TButton",
            background=[
                ("disabled", self.colors["button_disabled"]),
                ("pressed", self.colors["accent_active"]),
                ("active", self.colors["accent_active"]),
            ],
            foreground=[("disabled", self.colors["muted"])],
        )
        style.configure(
            "Secondary.TButton",
            background=self.colors["card"],
            foreground=self.colors["text"],
            bordercolor=self.colors["border"],
            borderwidth=0,
        )
        style.map(
            "Secondary.TButton",
            background=[("pressed", self.colors["pressed"]), ("active", self.colors["hover"])],
        )
        configure_rounded_buttons(style, self.theme)
        self._configure_ring_styles(style)
        style.configure("TEntry", fieldbackground=self.colors["card"], padding=self.px(9),
                        bordercolor=self.colors["muted"], lightcolor=self.colors["muted"],
                        darkcolor=self.colors["muted"], foreground=self.colors["text"],
                        insertcolor=self.colors["text"])
        style.map("TEntry", bordercolor=[("focus", self.colors["accent"])],
                  lightcolor=[("focus", self.colors["accent"])],
                  darkcolor=[("focus", self.colors["accent"])])
        style.configure("TCombobox", padding=(self.px(6), self.px(7)))

        style.configure("FieldError.TLabel",background=self.colors["card"],foreground=self.colors["error"])
        style.configure("Theme.TRadiobutton",background=self.colors["card"],foreground=self.colors["text"],
                        padding=(self.px(10),self.px(8)),indicatorcolor=self.colors["card"],focuscolor=self.colors["focus"])
        style.map("Theme.TRadiobutton",background=[("selected",self.colors["info_surface"]),
                                                    ("active",self.colors["hover"])],
                  foreground=[("selected",self.colors["accent"])])
        style.configure("Card.TCheckbutton",background=self.colors["card"],foreground=self.colors["text"],
                        padding=(self.px(4),self.px(4)),indicatorcolor=self.colors["card"],focuscolor=self.colors["focus"])
        style.map("Card.TCheckbutton",background=[("active",self.colors["hover"])],
                  foreground=[("selected",self.colors["accent"])])

    def _configure_ring_styles(self, style: ttk.Style) -> None:
        sizes = RING_DETAIL_FONTS
        style.configure("RingDetail.Title.TLabel", font=(self.font_family, -self.px(sizes.title), "bold"))
        style.configure("RingDetail.Section.TLabel", font=(self.font_family, -self.px(sizes.period)))
        for label in ("Muted", "Error", "Warning", "CardMuted", "CardWarning", "CardError"):
            style.configure(f"RingDetail.{label}.TLabel", font=(self.font_family, -self.px(sizes.caption)))
        for label in ("Remaining", "WarningRemaining", "ErrorRemaining"):
            style.configure(f"RingDetail.{label}.TLabel", font=(self.latin_font, -self.px(sizes.value), "bold"))
        for button, size in (("RingDetail.Primary", sizes.action), ("RingDetail.Secondary", sizes.action),
                             ("RingCard.Primary", RING_CARD_FONTS.action)):
            style.configure(f"{button}.TButton", font=(self.font_family, -self.px(size)),
                            padding=(self.px(10), self.px(4)))

    def _set_theme(self, mode: str, *, persist: bool = False) -> None:
        preferences = AppearancePreferences(mode, self.quota_style)
        if persist:
            self.storage.save_appearance(preferences)
            if self._settings_dialog is not None:
                self._settings_dialog.original_mode=mode
        selected=resolve_theme(mode)
        self.theme_mode=mode
        if self._settings_dialog is not None and self._settings_dialog.theme_var is not None:
            self._settings_dialog.theme_var.set(mode)
        if selected.name==self.theme.name:
            return
        self.theme=selected
        self.colors=dict(selected.colors)
        self._configure_style()
        # Update themed custom widgets explicitly by role instead of remapping
        # hex strings (different semantic keys can share a hex color).
        def visit(widget: tk.Misc) -> None:
            for child in widget.winfo_children():
                visit(child)
            if isinstance(widget, (RoundedPanel, RoundedProgress, QuotaRing, ScrollableBody)):
                widget.set_theme(self.colors)
        visit(self.root)
        for tip in self._tooltips:
            tip.hide()
        history_window = self.history.window if self.history is not None else None
        if self.history is not None and history_window is not None and history_window.winfo_exists():
            for chart in self.history.charts.values():
                chart.set_theme(self.colors)
            self.history._configure_treeview_style()
        for window in (self.popup,self.settings_window,history_window):
            if window is not None and window.winfo_exists():
                window.configure(background=self.colors["surface"])
                window._shadow_opacity=self.theme.shadow_opacity
                apply_window_effects(window,self.colors["surface"])
                window._chrome.set_theme(self.colors)
        if self.desktop_widget is not None:
            self.desktop_widget.set_theme(self.colors,self.theme.shadow_opacity)
        if getattr(self, "agent_island", None) is not None:
            self.agent_island.set_theme(self.colors)
        self._render_state(self._state)

    def _set_quota_style(self, style: str) -> None:
        if style == self.quota_style:
            return
        self.quota_style = style
        if self.desktop_widget is not None:
            self.desktop_widget.set_quota_style(style)
        if self.popup is not None:
            self._style_popup()
            self._render_popup()

    def _poll_theme(self) -> None:
        self._theme_poll_after = None
        if self._closing:
            return
        try:
            if self.theme_mode == "system":
                self._set_theme("system")
        except Exception:
            logger.exception("Theme poll failed")
        finally:
            if not self._closing:
                self._theme_poll_after = self.root.after(2000, self._poll_theme)

    def _show_theme_menu(self) -> None:
        menu=tk.Menu(self.popup,tearoff=False)
        self._theme_menu=menu
        self._theme_var=tk.StringVar(self.root,self.theme_mode)
        def choose(mode: str) -> None:
            try:
                self._set_theme(mode,persist=True)
            except QueryError as exc:
                messagebox.showerror("无法保存外观",exc.message,parent=self.popup)
        for mode,label in THEME_LABELS.items():
            menu.add_radiobutton(label=label,value=mode,variable=self._theme_var,
                                 command=lambda value=mode:choose(value))
        try:
            menu.tk_popup(self.theme_button.winfo_rootx(),
                          self.theme_button.winfo_rooty()+self.theme_button.winfo_height())
        finally:
            menu.grab_release()

    def _tray_icon_for(self, tone: str, agent_activity: str = "none") -> Any:
        key = (tone, agent_activity) if agent_activity != "none" else tone
        icon = self._tray_icons.get(key)
        if icon is None:
            icon = (
                make_tray_icon(tone)
                if agent_activity == "none"
                else make_tray_icon(tone, agent_activity=agent_activity)
            )
            self._tray_icons[key] = icon
        return icon

    def run(self) -> None:
        self.monitor.start()
        self.agent_monitor.start()
        self._state = self.monitor.get_state()
        self._agent_snapshot = self.agent_monitor.get_snapshot()
        self._create_popup()
        self._create_desktop_widget()
        self._create_agent_island()
        self._render_state(self._state)
        self._render_agents(self._agent_snapshot)
        icon = pystray.Icon(
            "token-plan-monitor",
            self._tray_icon_for("unconfigured", "none"),
            "火山方舟用量监控",
            menu=self._create_tray_menu(),
        )
        icon.run_detached()
        with self._alert_lock:
            self.icon = icon
        self._icon_key = ("unconfigured", "none")
        self._flush_pending_alerts()
        self._render_state(self._state)
        self._render_agents(self._agent_snapshot)
        self._event_poll_after = self.root.after(100, self._process_events)
        if self._state.status == "unconfigured":
            self.root.after(200, self.open_settings)
        try:
            self.root.mainloop()
        finally:
            self.shutdown()

    def _create_agent_island(self) -> None:
        self.agent_island = AgentIslandWindow(
            self.root,
            colors=self.colors,
            font_family=self.font_family,
            on_open=self.show_popup,
            on_save_position=self._save_agent_island_position,
            initial_pos=(self.agent_preferences.island_x, self.agent_preferences.island_y),
        )

    def _save_agent_island_position(self, x: int, y: int) -> None:
        self.agent_preferences = replace(self.agent_preferences, island_x=x, island_y=y)
        try:
            self.storage.save_agent_preferences(self.agent_preferences)
        except Exception:
            pass

    def _toggle_agent_island(self) -> None:
        self.agent_preferences = replace(
            self.agent_preferences,
            show_floating_island=not self.agent_preferences.show_floating_island,
        )
        try:
            self.storage.save_agent_preferences(self.agent_preferences)
        except Exception:
            pass
        self.agent_monitor.update_preferences(self.agent_preferences)
        self._render_agents(self._agent_snapshot)

    def _create_desktop_widget(self) -> None:
        self.desktop_widget = DesktopWidget(
            self.root,
            self.storage,
            on_open=self.show_popup,
            on_refresh=self._request_refresh,
            on_settings=lambda: self.open_settings("account"),
            on_exit=self.shutdown,
            on_preferences_changed=self._on_widget_preferences_changed,
            colors=self.colors,
            font_family=self.font_family,
            shadow_opacity=self.theme.shadow_opacity,
            quota_style=self.quota_style,
        )

    def _create_tray_menu(self) -> pystray.Menu:
        def window_text(kind: str) -> str:
            return next((menu_window_line(row) for row in self._display.readings if row.kind == kind), "")

        def widget_checked(item: Any) -> bool:
            return self.desktop_widget.visible if self.desktop_widget else True

        def topmost_checked(item: Any) -> bool:
            return self.desktop_widget.topmost if self.desktop_widget else True

        def island_checked(item: Any) -> bool:
            return self.agent_preferences.show_floating_island

        def agent_line_text() -> str:
            lines = agent_menu_lines(self._agent_snapshot)
            return lines[0] if lines else ""

        return pystray.Menu(
            pystray.MenuItem(
                lambda item: menu_context_line(self._state, self._display), None, enabled=False
            ),
            *(
                pystray.MenuItem(
                    lambda item, chosen=kind: window_text(chosen),
                    None,
                    enabled=False,
                    visible=lambda item, chosen=kind: bool(window_text(chosen)),
                )
                for kind in WINDOW_LABELS
            ),
            pystray.MenuItem(
                lambda item: agent_line_text(),
                None,
                enabled=False,
                visible=lambda item: bool(agent_line_text()),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "打开详细用量",
                self._tray_command("show"),
                default=True,
            ),
            pystray.MenuItem(
                "用量历史",
                self._tray_command("history"),
            ),
            pystray.MenuItem(
                lambda item: self._display.action,
                self._tray_command("quota-action"),
                enabled=lambda item: self._display.action_enabled,
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "桌面卡片",
                self._tray_command("toggle_widget"),
                checked=widget_checked,
            ),
            pystray.MenuItem(
                "Agent 悬浮胶囊",
                self._tray_command("toggle_agent_island"),
                checked=island_checked,
            ),
            pystray.MenuItem(
                "卡片置顶",
                self._tray_command("toggle_topmost"),
                checked=topmost_checked,
            ),
            pystray.MenuItem("设置", self._tray_command("settings")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", self._tray_command("exit")),
        )

    def _on_widget_preferences_changed(self) -> None:
        self._update_tray_menu()

    def _update_tray_menu(self) -> None:
        if self.icon is None:
            return
        agent_snap = getattr(self, "_agent_snapshot", None)
        agent_prefs = getattr(self, "agent_preferences", None)
        key = (
            tray_tooltip(self._state, self._display, agent_snapshot=agent_snap),
            menu_context_line(self._state, self._display),
            agent_menu_lines(agent_snap),
            self._display.action,
            self._display.action_enabled,
            self.desktop_widget.visible if self.desktop_widget else True,
            self.desktop_widget.topmost if self.desktop_widget else True,
            agent_prefs.show_floating_island if agent_prefs is not None else True,
        )
        if key != self._menu_key:
            self._menu_key = key
            self.icon.update_menu()

    def _tray_command(self, command: str) -> Any:
        def callback(icon: Any = None, item: Any = None) -> None:
            self._events.put((command, None))

        return callback

    def _process_events(self) -> None:
        self._event_poll_after = None
        if self._closing:
            return
        try:
            latest_state = None
            latest_agent = None
            commands: list[str] = []
            while True:
                try:
                    command, payload = self._events.get_nowait()
                except queue.Empty:
                    break
                if command == "exit":
                    self.shutdown()
                    return
                if command == "state":
                    latest_state = payload
                elif command == "agent":
                    latest_agent = payload
                elif command == "display_change":
                    if "display_change" not in commands:
                        commands.append(command)
                else:
                    commands.append(command)
            if latest_state is not None:
                try:
                    self._render_state(latest_state)
                    if self._settings_dialog is not None:
                        self._settings_dialog.update_account_query(latest_state)
                except Exception:
                    logger.exception("Failed to render latest monitor state")
            if latest_agent is not None:
                try:
                    self._render_agents(latest_agent)
                except Exception:
                    logger.exception("Failed to render latest agent activity")
            for command in commands:
                try:
                    if command == "show":
                        self.show_popup()
                    elif command == "history":
                        self.open_history()
                    elif command == "refresh":
                        self._request_refresh()
                    elif command == "quota-action":
                        self._quota_action()
                    elif command == "settings":
                        self.open_settings()
                    elif command == "toggle_widget" and self.desktop_widget is not None:
                        self.desktop_widget.set_visible(not self.desktop_widget.visible)
                    elif command == "toggle_topmost" and self.desktop_widget is not None:
                        self.desktop_widget.toggle_topmost()
                    elif command == "toggle_agent_island":
                        self._toggle_agent_island()
                    elif command == "display_change":
                        self._reclamp_visible_windows()
                except Exception:
                    logger.exception("Failed to process tray command: %s", command)
            try:
                now = datetime.now(UTC)
                second = int(now.timestamp())
                if second != self._display_second:
                    self._display_second = second
                    display = quota_display(self._state, now)
                    if display != self._display:
                        self._render_state(self._state)
                    if getattr(self, "agent_island", None) is not None:
                        self.agent_island.tick_clock()
            except Exception:
                logger.exception("Failed to refresh display clock")
            try:
                self._drain_model_catalog()
            except Exception:
                logger.exception("Failed to drain model catalog updates")
        finally:
            if not self._closing:
                self._event_poll_after = self.root.after(100, self._process_events)

    def _create_popup(self) -> None:
        popup=tk.Toplevel(self.root)
        popup.withdraw()
        popup.title("套餐用量")
        popup.configure(background=self.colors["surface"])
        popup.resizable(True,True)
        popup.protocol("WM_DELETE_WINDOW",popup.withdraw)
        popup.bind("<Escape>",lambda event:popup.withdraw())
        popup.bind("<F5>",lambda event:self._request_refresh())
        self._apply_icon(popup)
        install_window_effects(popup,self.colors["surface"])
        self.popup=popup
        self.popup_geometry=WindowGeometry(popup,self.storage,"popup",(360,340))
        popup._geometry=self.popup_geometry
        popup._chrome=WindowChrome(
            popup,"订阅用量",self.colors,self.font_family,popup.withdraw,
            on_display_change=lambda: self._events.put(("display_change", None)),
        )
        self.popup_body=ScrollableBody(popup,self.colors)
        self.popup_body.pack(fill="both",expand=True)
        container=self.popup_body.content
        header=popup._chrome.actions
        self.theme_button=ttk.Button(header,text="◐",style="Toolbar.TButton",width=2,command=self._show_theme_menu)
        self.theme_button.pack(side="left")
        self.popup_secondary_buttons = (
            ttk.Button(header, text="用量历史", command=self.open_history),
            ttk.Button(header, text="设置", command=self.open_settings),
        )
        for button in self.popup_secondary_buttons:
            button.pack(side="left", padx=2)
        self._tooltips.append(Tooltip(self.theme_button,"切换外观：浅色、深色或跟随系统",lambda:self.colors))
        self.plan_label=ttk.Label(container,text="",style="Title.TLabel",wraplength=self.px(292))
        self.plan_label.pack(anchor="w")
        self.header_status_label=ttk.Label(container,text="",style="Muted.TLabel")
        self.header_status_label.pack(anchor="w",pady=(8,0))
        self.status_label=ttk.Label(container,text="",justify="left")
        self.content_frame=ttk.Frame(container)
        self.content_frame.pack(fill="both",expand=True,pady=(6,0))
        self.error_details = ttk.Label(container, wraplength=self.px(290), justify="left")
        self.quota_frame=ttk.Frame(self.content_frame)
        self._create_quota_cards(self.quota_frame)
        self._create_empty_panel(self.content_frame)
        self._create_agent_panel(self.content_frame)
        self.popup_footer=ttk.Frame(popup,padding=(self.px(OUTER_PADDING),0,self.px(OUTER_PADDING),self.px(12)))
        self.popup_footer.pack(fill="x")
        self.updated_label=ttk.Label(self.popup_footer,text="尚未更新",style="Muted.TLabel")
        self.updated_label.pack(side="left")
        self.refresh_button=ttk.Button(self.popup_footer,text="刷新",style="Primary.TButton",command=self._quota_action)
        self.refresh_button.pack(side="right")
        self._style_popup()

    def _style_popup(self) -> None:
        prefix = "RingDetail." if self.quota_style == "ring" else ""
        self.plan_label.configure(style=f"{prefix}Title.TLabel")
        self.updated_label.configure(style=f"{prefix}Muted.TLabel")
        self.refresh_button.configure(style=f"{prefix}Primary.TButton")
        for button in self.popup_secondary_buttons:
            button.configure(style=f"{prefix}Secondary.TButton")

    def _create_quota_cards(self,parent:ttk.Frame) -> None:
        self.quota_panel=RoundedPanel(parent,radius=14,fill=self.colors["card"],
            outline=self.colors["border"],background=self.colors["surface"],padding=(9,3))
        self.quota_panel.pack(fill="x")
        for kind in WINDOW_LABELS:
            frame = ttk.Frame(self.quota_panel.content, style="Card.TFrame", padding=(self.px(8), self.px(4)))
            frame.columnconfigure(2, weight=1)
            period = ttk.Label(frame, text=WINDOW_LABELS[kind], style="Section.TLabel")
            period.grid(row=0, column=0, sticky="w", padx=(0, self.px(12)))
            ring = QuotaRing(frame, self.px(DETAIL_RING_SIZE), self.px(DETAIL_RING_STROKE), self.colors["card"])
            ring.grid(row=0, column=1, padx=(0, self.px(RING_GAP)))
            ring.grid_remove()
            remaining = ttk.Label(frame, text="", style="Remaining.TLabel")
            remaining.grid(row=0, column=2, sticky="w")
            summary = ttk.Label(frame, text="", style="CardMuted.TLabel", wraplength=self.px(268), justify="left")
            summary.grid(row=1, column=0, columnspan=4, sticky="w")
            progress = RoundedProgress(frame, background=self.colors["card"], trough=self.colors["trough"],
                                       height=self.px(POPUP_BAR_HEIGHT))
            progress.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(self.px(4), 0))
            widgets = {"frame": frame, "period": period, "remaining": remaining, "summary": summary,
                       "progress": progress, "ring": ring, "style": "default"}
            self.rows[kind] = widgets
            frame.bind("<Configure>", lambda event, row=widgets: self._layout_ring_summary(row, event.width), add=True)
        self._visible_quota_kinds = None

    def _create_empty_panel(self, parent: ttk.Frame) -> None:
        panel = RoundedPanel(
            parent,
            radius=14,
            fill=self.colors["card"],
            outline=self.colors["border"],
            background=self.colors["surface"],
            padding=(12, 8),
        )
        self.empty_frame = panel
        frame = panel.content
        self.empty_title_label = ttk.Label(
            frame,
            text="尚未配置用量查询",
            style="EmptyTitle.TLabel",
        )
        self.empty_title_label.pack(anchor="w")
        self.empty_text_label = ttk.Label(
            frame,
            text="",
            style="CardMuted.TLabel",
            wraplength=self.px(POPUP_WIDTH - 112),
            justify="left",
        )
        self.empty_text_label.pack(anchor="w", fill="x", pady=(7, 14))
    def _create_agent_panel(self, parent: ttk.Frame) -> None:
        panel = RoundedPanel(
            parent,
            radius=14,
            fill=self.colors["card"],
            outline=self.colors["border"],
            background=self.colors["surface"],
            padding=(12, 8),
        )
        self.agent_panel = panel
        frame = panel.content
        top = ttk.Frame(frame, style="Card.TFrame")
        top.pack(fill="x")
        ttk.Label(top, text="本机 Agent 状态", style="Section.TLabel").pack(side="left")
        self.agent_status_label = ttk.Label(top, text="空闲", style="CardMuted.TLabel")
        self.agent_status_label.pack(side="left", padx=(self.px(8), 0))
        ttk.Button(top, text="配置…", style="Secondary.TButton",
                   command=lambda: self.open_settings("agents")).pack(side="right")
        self.agent_rows_label = ttk.Label(
            frame, text="", style="CardMuted.TLabel",
            wraplength=self.px(POPUP_WIDTH - 104), justify="left",
        )
        self.agent_rows_label.pack(anchor="w", fill="x", pady=(self.px(6), 0))

    def _quota_action(self) -> None:
        if self._display.command == "check-credentials":
            self.open_settings("account")
        else:
            self._request_refresh()

    def _request_refresh(self) -> None:
        if self._state.status != "unconfigured" and not self._state.is_refreshing:
            self.monitor.request_refresh()

    def _reclamp_visible_windows(self) -> None:
        if self.desktop_widget is not None:
            self.desktop_widget.reclamp()
        if (self.popup is not None and self.popup.winfo_exists()
                and self.popup.winfo_viewable()):
            self._clamp_toplevel_to_work_area(self.popup)

    @staticmethod
    def _clamp_toplevel_to_work_area(window: tk.Toplevel) -> None:
        left, top, right, bottom = window_work_area(window)
        width, height = window.winfo_width(), window.winfo_height()
        if min(width, height) <= 1:
            return
        x, y = window.winfo_x(), window.winfo_y()
        new_x = min(max(x, left), max(left, right - width))
        new_y = min(max(y, top), max(top, bottom - height))
        if (new_x, new_y) != (x, y):
            window.geometry(f"+{new_x}+{new_y}")

    def show_popup(self) -> None:
        if self.popup is None:
            return
        self._fit_popup()
        if not self._popup_positioned:
            size = getattr(self.popup_geometry, "pixel_size", None)
            if size is not None:
                width, height = size
            else:
                self.popup.update_idletasks()
                width, height = self.popup.winfo_reqwidth(), self.popup.winfo_reqheight()
            left, top, right, bottom = window_work_area(self.popup)
            x = left + max(0, (right - left - width) // 2)
            y = top + max(0, (bottom - top - height) // 2)
            self.popup.geometry(f"{width}x{height}+{x}+{y}")
            self._popup_positioned = True
        self.popup.deiconify()
        self.popup.lift()
        self.popup.focus_force()

    def _fit_popup(self) -> None:
        if self.popup is None or self.popup_geometry.initialized:
            return
        use_rings = self.quota_style == "ring"
        self.popup.update_idletasks()
        scale=dpi_scale(self.popup)
        width=max(round(POPUP_WIDTH*scale),self.popup_body.content.winfo_reqwidth())
        left,top,right,bottom=window_work_area(self.popup)
        width=min(width,right-left-40)
        footer=self.popup_footer.winfo_reqheight()+self.popup._chrome.header.winfo_reqheight()+self.px(8)
        available=max(180,bottom-top-70-footer)
        if use_rings:
            available = min(available, self.px(RING_DETAIL_MAX_HEIGHT) - footer)
        height=self.popup_body.fit(available)+footer
        self.popup_geometry.fit((width,height))

    def _update_tray_icon(self) -> None:
        if self.icon is None:
            return
        agent_prefs = getattr(self, "agent_preferences", None)
        agent_snap = getattr(self, "_agent_snapshot", None)
        activity = (
            agent_snap.tray_activity
            if (agent_snap is not None and (agent_prefs is None or agent_prefs.enabled))
            else "none"
        )
        key = (self._display.tone, activity)
        if key != getattr(self, "_icon_key", None):
            self.icon.icon = self._tray_icon_for(self._display.tone, activity)
            self._icon_key = key
        self.icon.title = tray_tooltip(
            self._state, self._display, agent_snapshot=agent_snap,
        )
        self._update_tray_menu()

    def _render_agents(self, snapshot: AgentActivitySnapshot) -> None:
        self._agent_snapshot = snapshot
        if self.desktop_widget is not None:
            self.desktop_widget.set_agent_activity(
                snapshot,
                show_on_card=self.agent_preferences.enabled and self.agent_preferences.show_on_card,
            )
        if getattr(self, "agent_island", None) is not None:
            self.agent_island.update_state(
                snapshot,
                enabled=self.agent_preferences.enabled and self.agent_preferences.show_floating_island,
                show_idle=self.agent_preferences.island_show_idle,
            )
        self._update_tray_icon()
        self._render_popup_agents()

    def _render_popup_agents(self) -> None:
        agent_panel = getattr(self, "agent_panel", None)
        status_lbl = getattr(self, "agent_status_label", None)
        rows_lbl = getattr(self, "agent_rows_label", None)
        if agent_panel is None or status_lbl is None or rows_lbl is None:
            return
        agent_prefs = getattr(self, "agent_preferences", None)
        if agent_prefs is not None and not agent_prefs.enabled:
            agent_panel.pack_forget()
            return
        snap = getattr(self, "_agent_snapshot", None)
        pill_text, pill_role = agent_summary_pill(snap)
        style = {
            "warning": "Warning.TLabel",
            "info": "Card.TLabel",
            "ok": "Card.TLabel",
        }.get(pill_role, "CardMuted.TLabel")
        status_lbl.configure(text=pill_text, style=style)
        sessions = snap.sessions if snap is not None else ()
        if not sessions:
            body = "未检测到活跃 Agent · 点击「配置…」可接入 Hook"
        else:
            lines = []
            for s in sessions[:5]:
                phase_text = PHASE_LABELS.get(s.phase, s.phase)
                src_text = SOURCE_LABELS.get(s.source, s.source)
                elapsed = format_elapsed(s.started_at) if s.phase in ("running", "waiting_approval") else ""
                detail_text = s.detail
                if detail_text.startswith(f"{phase_text} · "):
                    detail_text = detail_text[len(phase_text) + 3:]
                parts = [f"{s.label} · {phase_text}"]
                if detail_text and detail_text != phase_text:
                    parts.append(detail_text)
                if elapsed:
                    parts.append(elapsed)
                parts.append(src_text)
                lines.append(" · ".join(parts))
            body = "\n".join(lines)
        rows_lbl.configure(text=body)
        agent_panel.pack(fill="x", pady=(self.px(8), 0))

    def _render_state(self, state: MonitorViewState) -> None:
        self._state = state
        display = self._display = quota_display(state)
        if self.desktop_widget is not None:
            self.desktop_widget.render(state, display)
        self._update_tray_icon()
        if self.history is not None and self.history.window is not None:
            self.history.render(state)
        self._render_popup()

    def _render_popup(self) -> None:
        if self.plan_label is None or self.content_frame is None:
            return
        state, display = self._state, self._display
        self.plan_label.config(text=card_title(state))
        status_style = {"error": "Error.TLabel", "warning": "Warning.TLabel"}.get(display.tone, "Muted.TLabel")
        if self.quota_style == "ring":
            status_style = "RingDetail." + status_style
        self.header_status_label.config(text=display.status, style=status_style)
        if display.status == "数据正常":
            self.header_status_label.pack_forget()
        else:
            self.header_status_label.pack(before=self.content_frame, anchor="w", pady=(4, 0))
        if state.error:
            reason = " ".join(state.error.split())
            brief = reason if len(reason) <= 24 else reason[:24] + "…"
            self.status_label.configure(text=brief, style=status_style)
            self.status_label.pack(before=self.content_frame, fill="x", pady=(4, 0))
            if brief != state.error:
                self.error_details.configure(text=state.error, style=status_style)
                self.error_details.pack(fill="x", pady=(self.px(8), 0))
            else:
                self.error_details.pack_forget()
        else:
            self.status_label.pack_forget()
            self.error_details.pack_forget()
        self.updated_label.config(text=display.updated)
        self.refresh_button.config(text=display.action, state="normal" if display.action_enabled else "disabled")
        unit = get_provider(state.provider).unit_label
        for reading in display.readings:
            self._render_window(self.rows[reading.kind], reading, unit)
        kinds = tuple(reading.kind for reading in display.readings)
        if not kinds:
            self._render_empty_state(state)
        if kinds != self._visible_quota_kinds:
            self._visible_quota_kinds = kinds
            if kinds:
                self.empty_frame.pack_forget()
                self.quota_frame.pack(fill="x")
                for kind, row in self.rows.items():
                    row["frame"].pack_forget()
                    if kind in kinds:
                        row["frame"].pack(fill="x")
            else:
                self.quota_frame.pack_forget()
                self.empty_frame.pack(fill="x")
        self._render_popup_agents()
    def _render_empty_state(self, state: MonitorViewState) -> None:
        if state.status == "unconfigured":
            title = "连接服务商账号"
            text = f"添加{state.provider_label}账号的 AK/SK 后即可查看套餐余量。"
        elif state.status == "error":
            title = "暂时无法获取用量"
            text = "可使用下方操作恢复查询。"
        elif state.is_refreshing:
            title = "正在查询套餐余量"
            text = "查询成功后会在这里显示服务商提供的周期。"
        else:
            title = "尚无套餐余量记录"
            text = "可立即刷新查询。"
        self.empty_title_label.config(text=title)
        self.empty_text_label.config(text=text)

    def _notify_agent(self, event: AgentNotificationEvent) -> None:
        self._notify_alert(event)

    def _notify_alert(self, event) -> None:
        """Quota alert channel: a pystray tray balloon.

        pystray 0.19.5's Windows backend only implements ``notify(message,
        title)`` with no click callback, so the balloon cannot be wired to
        open the details window -- a documented platform limitation. Users
        open the usage popup by clicking the tray icon itself instead.
        """
        with self._alert_lock:
            icon = self.icon
            if icon is None:
                key = (event.category, event.agent_id if isinstance(event, AgentNotificationEvent) else event.kind)
                self._pending_alerts = [
                    queued for queued in self._pending_alerts
                    if (queued.category, queued.agent_id if isinstance(queued, AgentNotificationEvent) else queued.kind) != key
                ]
                self._pending_alerts.append(event)
                if len(self._pending_alerts) > 8:
                    self._pending_alerts = self._pending_alerts[-8:]
                return
        self._deliver_alert(icon, event)

    def _deliver_alert(self, icon: Any, event: Any) -> None:
        if isinstance(event, AgentNotificationEvent):
            title, body = agent_notification_copy(event)
        else:
            title, body = alert_notification(event, provider_label(event.provider))
        try:
            icon.notify(body, title)
        except Exception:
            logger.exception("Tray notification failed")

    def _flush_pending_alerts(self) -> None:
        with self._alert_lock:
            icon = self.icon
            if icon is None or not self._pending_alerts:
                return
            pending = self._pending_alerts
            self._pending_alerts = []
        for event in pending:
            self._deliver_alert(icon, event)

    def _render_window(self, widgets: dict[str, Any], row: QuotaReading, unit: str) -> None:
        window = row.window
        use_rings = self.quota_style == "ring"
        prefix = "RingDetail." if use_rings else ""
        if widgets["style"] != self.quota_style:
            self._style_quota_row(widgets, prefix, use_rings)
        style = {"warning": "WarningRemaining.TLabel", "error": "ErrorRemaining.TLabel"}
        widgets["remaining"].configure(text=row.value, style=prefix + style.get(row.tone, "Remaining.TLabel"))
        summary_style = {"warning": "CardWarning.TLabel", "error": "CardError.TLabel"}
        tone_style = summary_style.get(row.tone, "CardWarning.TLabel" if row.forecast else "CardMuted.TLabel")
        caption = detail_caption(row, unit)
        if use_rings:
            overview = "\n".join(filter(None, (caption, row.forecast)))
        else:
            overview = " · ".join(filter(None, (caption, row.forecast)))
        widgets["summary"].configure(text=overview, style=prefix + tone_style)
        if not use_rings:
            if overview:
                widgets["summary"].grid()
            else:
                widgets["summary"].grid_remove()
        percent = display_remaining(window)
        threshold = float(self._state.alert_threshold_percent)
        headroom = headroom_for_reading(row, threshold)
        start, end = headroom_palette(self.colors, headroom)
        thresh_color = headroom_threshold_color(self.colors, percent, threshold)
        if use_rings:
            widgets["progress"].grid_remove()
            widgets["ring"].set(
                percent, self.colors["trough"], start,
                end_color=end, threshold=threshold, show_ticks=False, show_tip=False,
                depleted_track=self.colors.get("depleted_trough"),
                tick_color=self.colors.get("headroom_tick"),
                threshold_color=thresh_color,
            )
            widgets["ring"].grid()
            self._layout_ring_summary(widgets, widgets["frame"].winfo_width())
        else:
            widgets["ring"].grid_remove()
            widgets["progress"].set(
                percent, end, start,
                threshold=threshold, show_ticks=True, show_tip=True,
                depleted_trough=self.colors.get("depleted_trough"),
                tick_color=self.colors.get("headroom_tick"),
                threshold_color=thresh_color,
            )
            widgets["progress"].grid()

    def _style_quota_row(self, widgets: dict[str, Any], prefix: str, use_rings: bool) -> None:
        widgets["style"] = self.quota_style
        frame = widgets["frame"]
        frame.configure(padding=(self.px(8), 0 if use_rings else self.px(4)))
        frame.rowconfigure(0, minsize=self.px(RING_DETAIL_ROW_HEIGHT) if use_rings else 0)
        frame.columnconfigure(0, minsize=self.px(RING_DETAIL_PERIOD_WIDTH + RING_GAP) if use_rings else 0)
        frame.columnconfigure(2, weight=0 if use_rings else 1,
                              minsize=self.px(RING_DETAIL_VALUE_WIDTH) if use_rings else 0)
        frame.columnconfigure(3, weight=int(use_rings))
        widgets["period"].configure(style=f"{prefix}Section.TLabel")
        widgets["period"].grid_configure(padx=(0, 0 if use_rings else self.px(12)))
        summary = widgets["summary"]
        summary._wrap_to_parent = not use_rings
        if not use_rings:
            summary.configure(wraplength=self.px(268))
            summary.grid(row=1, column=0, columnspan=4, padx=0, sticky="w")

    def _layout_ring_summary(self, widgets: dict[str, Any], width: int) -> None:
        if widgets["style"] != "ring":
            return
        summary = widgets["summary"]
        if not summary.cget("text"):
            summary.grid_remove()
            return
        inner_width = width - 2*self.px(8) if width > 1 else self.px(340)
        leading = self.px(RING_DETAIL_PERIOD_WIDTH + RING_GAP)
        fixed_width = leading + self.px(DETAIL_RING_SIZE) + self.px(RING_GAP) + self.px(RING_DETAIL_VALUE_WIDTH)
        inline_width = inner_width - fixed_width - 2*self.px(RING_DETAIL_INFO_GAP)
        inline = inline_width >= self.px(RING_DETAIL_INFO_MIN_WIDTH)
        wrap = inline_width if inline else max(self.px(40), inner_width - leading)
        if int(summary.cget("wraplength")) != wrap:
            summary.configure(wraplength=wrap)
        row, column = (0, 3) if inline else (1, 1)
        current = summary.grid_info()
        if (current.get("row"), current.get("column")) != (row, column):
            summary.grid(row=row, column=column, columnspan=1 if inline else 3,
                         padx=self.px(RING_DETAIL_INFO_GAP) if inline else 0, sticky="w")

    def open_settings(self, page: str | None = None) -> None:
        if self._settings_dialog is not None and self._settings_dialog.window is not None:
            if page:
                self._settings_dialog.show_page(page)
            self._settings_dialog.focus()
        else:
            dialog = SettingsDialog(self)
            self._settings_dialog = dialog
            self.settings_window = dialog.open(page or "account")
            self.settings_body = dialog.body
        if page == "account":
            self._settings_dialog.focus_account()

    def open_history(self) -> None:
        if self.history is not None and self.history.window is not None:
            self.history.focus()
            return
        window = HistoryWindow(self)
        self.history = window
        window.open(self._state)

    # ------------------------------------------------------- Claude Code hookup
    def claude_seed(self, provider: str) -> dict[str, str]:
        """Initial Claude section values for one provider: draft → live → prefs.

        Mirrors the macOS shell: the layering itself is the pure
        `resolve_claude_seed`; this only gathers the three sources. Falling
        back to the live file rather than to blank keeps a provider switch
        from wiping the base URL and model the user can see they had.
        """
        try:
            prefs = self.storage.load_claude_prefs(provider)
        except QueryError:
            prefs = ClaudeProviderPrefs()
        live_base_url = live_model = live_auto = live_subagent = ""
        try:
            document, _ = claude_code.read_document_at(self.resolve_claude_paths()[0])
        except (ClaudeConfigError, QueryError):
            document = None
        env = document.get("env") if isinstance(document, dict) else None
        if isinstance(env, dict):
            # Only non-secret fields are echoed; the token in the live file is
            # deliberately never surfaced into a text field.
            live_base_url = str(env.get(claude_code.ENV_BASE_URL) or "").strip()
            live_model = str(env.get(claude_code.ENV_MODEL) or "").strip()
            live_auto = str(env.get(claude_code.ENV_AUTO_MODE) or "").strip()
            live_subagent = str(env.get(claude_code.ENV_SUBAGENT) or "").strip()
        return resolve_claude_seed(
            get_provider(provider), self._claude_drafts.get(provider), prefs,
            live_base_url, live_model, live_auto,
            model_options=self.effective_claude_options(provider),
            live_subagent_model=live_subagent,
            restore_optional_draft=True,
        )

    def effective_claude_options(self, provider: str):
        """Static catalogue merged with any cached live models for the provider."""
        spec = get_provider(provider)
        try:
            fetched = self.storage.load_model_catalog(provider)
        except QueryError:
            fetched = ()
        if fetched:
            return merge_model_options(spec.claude_models, fetched)
        return spec.claude_models

    def stored_inference_key(self, provider: str) -> str | None:
        """Best-known inference key for the "leave blank to keep" semantics."""
        dialog = self._settings_dialog
        return self._claude_key_drafts.get(provider) or (
            self.inference_key if dialog is not None and dialog.claude_provider == provider else None)

    def stash_claude_draft(self, provider: str) -> None:
        """Remember the open form's Claude values before a rebuild or save.

        Non-secret fields go to claude.json as well as the session draft; the
        inference key stays in memory only, for as long as this process runs.
        """
        dialog = self._settings_dialog
        if dialog is None or dialog.claude_panel is None or dialog.claude_provider != provider:
            return
        _popup, _custom, _base, key_text, prefs = dialog.claude_form_values()
        self._claude_drafts[provider] = prefs
        if key_text.strip():
            self._claude_key_drafts[provider] = key_text.strip()
        try:
            self.storage.save_claude_prefs(prefs, provider)
        except QueryError:
            pass

    def resolve_claude_paths(self) -> tuple[Path, Path]:
        """Resolve both write targets from the real environment at call time.

        `claude_paths_override` lets the offline smoke point the whole write
        at a temp directory instead of a real `~/.claude`.
        """
        if self.claude_paths_override is not None:
            return self.claude_paths_override
        environ, home = dict(os.environ), Path.home()
        return (claude_code.resolve_settings_path(environ, home),
                claude_code.resolve_onboarding_path(environ, home))

    def confirm_claude_write(self, lines: list[str]) -> bool:
        """The write confirmation, with an injectable seam for the smoke."""
        if self._confirm_override is not None:
            if callable(self._confirm_override):
                return bool(self._confirm_override(lines))
            return bool(self._confirm_override)
        parent = self.settings_window if self.settings_window is not None else self.root
        return messagebox.askyesno(
            "写入 Claude Code 配置？", "\n".join(lines), parent=parent
        )

    # --------------------------------------------------------- model catalogue
    def catalog_status_for(self, provider: str) -> tuple[str, str]:
        if provider in self._catalog_status:
            return self._catalog_status[provider]
        try:
            fetched = self.storage.load_model_catalog(provider)
        except QueryError:
            fetched = ()
        if fetched:
            return (f"已缓存 {len(fetched)} 个在线模型", "neutral")
        return ("使用内置模型清单，可在线刷新", "neutral")

    def set_catalog_status(self, provider: str, text: str, tone: str) -> None:
        self._catalog_status[provider] = (text, tone)
        dialog = self._settings_dialog
        if (dialog is not None and dialog.window is not None
                and dialog.claude_provider == provider and dialog.claude_panel is not None):
            dialog.claude_panel.set_status(text, tone)

    def catalog_fetch_target(self, provider: str) -> tuple[str, str]:
        """Resolve (base_url, key) from the live form, then stored defaults."""
        spec = get_provider(provider)
        dialog = self._settings_dialog
        base_url = key = ""
        on_this_provider = dialog is not None and dialog.claude_provider == provider
        if on_this_provider and dialog.claude_panel is not None:
            base_url = dialog.claude_panel.entries["base_url"].get().strip()
            key = dialog.claude_panel.entries["api_key"].get().strip()
        if not base_url:
            region = ""
            if on_this_provider:
                region = dialog.entries["claude_region"].get().strip()
            base_url = spec.default_claude_base_url(region or spec.default_region)
        if not key:
            key = self.stored_inference_key(provider) or ""
        return base_url, key

    def maybe_auto_fetch(self, provider: str) -> None:
        """Auto-pull on open / provider switch when a key and URL exist."""
        if provider in self._catalog_inflight:
            return
        base_url, key = self.catalog_fetch_target(provider)
        if not key:
            return
        try:
            origin = catalog_origin(base_url)
        except QueryError:
            return
        if official_catalog(provider, base_url, origin):
            self._start_model_fetch(provider, base_url, key)

    def refresh_models(self, provider: str) -> None:
        """Manual refresh button: force a re-pull with the current form values."""
        if provider in self._catalog_inflight:
            return
        base_url, key = self.catalog_fetch_target(provider)
        if not key:
            self.set_catalog_status(provider, "请先填写推理 API Key", "warning")
            return
        try:
            origin = catalog_origin(base_url)
        except QueryError as exc:
            self.set_catalog_status(provider, exc.message, "warning")
            return
        if not official_catalog(provider, base_url, origin):
            if not messagebox.askyesno(
                    "向自定义地址发送推理 Key？",
                    f"获取在线模型会将{get_provider(provider).label}的推理 Key 发送至 {origin}。",
                    parent=self.settings_window):
                self.set_catalog_status(provider, "已取消在线刷新", "neutral")
                return
        self._start_model_fetch(provider, base_url, key)

    def _start_model_fetch(self, provider: str, base_url: str, key: str) -> None:
        self._catalog_inflight.add(provider)
        self.set_catalog_status(provider, "正在在线获取模型列表…", "neutral")
        threading.Thread(
            target=self._fetch_models_worker,
            args=(provider, base_url, key),
            name=f"model-catalog-{provider}",
            daemon=True,
        ).start()

    def _fetch_models_worker(self, provider: str, base_url: str, key: str) -> None:
        try:
            ids = self._fetch_model_ids(base_url, key)
            self._catalog_events.put((provider, ids, None))
        except QueryError as exc:
            self._catalog_events.put((provider, None, exc.message))
        except Exception:
            logger.exception("Unexpected model catalogue fetch failure")
            self._catalog_events.put((provider, None, "模型列表获取失败"))

    def _drain_model_catalog(self) -> None:
        """Apply background fetch results on the Tk thread; never block on it."""
        while True:
            try:
                provider, ids, error = self._catalog_events.get_nowait()
            except queue.Empty:
                return
            self._catalog_inflight.discard(provider)
            if error is not None:
                self.set_catalog_status(
                    provider, f"在线获取失败：{error}，已用内置清单", "warning"
                )
                continue
            try:
                self.storage.save_model_catalog(provider, ids)
            except QueryError:
                pass
            self.set_catalog_status(
                provider, f"已在线更新模型列表（{len(ids)} 个）", "ok"
            )
            dialog = self._settings_dialog
            if (dialog is not None and dialog.window is not None
                    and dialog.claude_provider == provider
                    and not self._applying_claude
                    and dialog.claude_panel is not None):
                options = merge_model_options(get_provider(provider).claude_models, ids)
                dialog.claude_panel.apply_catalog_options(options)

    def _close_settings(self,window:tk.Toplevel|None=None,*,commit:bool=False) -> None:
        # App-level entry point kept for existing callers; SettingsDialog owns
        # the teardown, so the window argument is intentionally unused.
        if self._settings_dialog is not None:
            self._settings_dialog.close(commit=commit)

    # Read-only shims for smoke scripts written before the dialog extraction.
    @property
    def _settings_entries(self) -> dict[str,ttk.Entry]:
        return self._settings_dialog.entries if self._settings_dialog is not None else {}

    @property
    def _settings_errors(self) -> dict[str,ttk.Label]:
        return self._settings_dialog.errors if self._settings_dialog is not None else {}

    @property
    def _settings_alert_reset(self) -> tk.BooleanVar|None:
        return self._settings_dialog.alert_reset if self._settings_dialog is not None else None

    @property
    def _settings_alert_enabled(self) -> tk.BooleanVar|None:
        return self._settings_dialog.alert_enabled if self._settings_dialog is not None else None

    @property
    def _settings_theme_var(self) -> tk.StringVar|None:
        return self._settings_dialog.theme_var if self._settings_dialog is not None else None

    def shutdown(self) -> None:
        if self._closing:
            return
        self._closing = True
        # Never leave a drafted inference key reachable past this process.
        self._claude_key_drafts.clear()
        self._claude_drafts.clear()
        self._pending_claude_writes.clear()
        for handle_attr in ("_theme_poll_after", "_event_poll_after"):
            handle = getattr(self, handle_attr, None)
            if handle is not None:
                try:
                    self.root.after_cancel(handle)
                except tk.TclError:
                    pass
                setattr(self, handle_attr, None)
        history_window = self.history.window if self.history is not None else None
        for window in (self.popup,self.settings_window,history_window):
            if window is not None and window.winfo_exists():
                controller=getattr(window,"_geometry",None) or getattr(self,"popup_geometry",None)
                if controller:
                    controller.flush()
        self.monitor.stop()
        if hasattr(self, "agent_monitor") and self.agent_monitor is not None:
            self.agent_monitor.stop()
        if self.agent_island is not None:
            self.agent_island.close()
        if self.desktop_widget is not None:
            self.desktop_widget.close()
        if self.icon is not None:
            self.icon.stop()
        try:
            self.root.destroy()
        except tk.TclError:
            pass
