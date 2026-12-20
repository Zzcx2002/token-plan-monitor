from __future__ import annotations

import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from typing import Any

from ..agent.activity import AgentActivitySnapshot
from ..agent.monitor import AgentActivityMonitor
from ..core.appearance import (
    installed_fonts,
    installed_latin_semibold_font,
    installed_mono_font,
    installed_numeric_font,
    resolve_theme,
)
from ..core.model_catalog import fetch_model_ids
from ..core.models import APP_DISPLAY_TITLE, MonitorViewState
from ..core.monitor import UsageMonitor
from ..core.plan_profiles import MultiPlanViewState
from ..core.presentation import quota_display
from ..core.storage import Storage
from ..metered.models import MeteredViewState
from ..metered.monitor import MeteredMonitor
from ..runtime import AppRuntime
from . import ui_lifecycle as _lifecycle
from .agent_island import AgentIslandWindow
from .desktop_widget import DesktopWidget
from .history_view import HistoryWindow
from .popup_plans import (
    multi_state_render_sig,
    next_plan_target_id,
    select_plan_target_action,
    set_card_metered_mode_action,
    set_card_plan_mode_action,
    set_overview_plan_mode_action,
    sync_multi_state_with_single,
    wrap_multi_state,
)
from .settings_view import SettingsDialog
from .tk_containers import ScrollableBody
from .tk_surfaces import cached_font_families
from .token_stats_view import TokenStatsView
from .typography import apply_default_tk_fonts, make_font_bundle
from .ui_claude import ClaudeUiController
from .ui_codex import CodexUiController
from .ui_events import EventsController
from .ui_lifecycle import (
    LifecycleController,
    dismiss_onboarding,
    maybe_open_first_run_settings,
    should_auto_open_settings_on_startup,
)
from .ui_popup import PopupController
from .ui_theme import ThemeController
from .ui_tray import TrayController
from .win32_display import dpi_scale

# Explicit controller registry: order decides which implementation __getattr__ resolves.
_CONTROLLER_TYPES = (
    ThemeController,
    PopupController,
    ClaudeUiController,
    CodexUiController,
    TrayController,
    EventsController,
    LifecycleController,
)


class MonitorUI:
    def __init__(
        self,
        monitor: UsageMonitor,
        storage: Storage,
        *,
        agent_monitor: AgentActivityMonitor | None = None,
        metered_monitor: MeteredMonitor | None = None,
        runtime: AppRuntime | None = None,
        instance: Any = None,
    ):
        self._events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._instance = instance
        self._closing = False
        self.theme_ctrl, self.popup_ctrl = ThemeController(self), PopupController(self)
        self.claude_ctrl, self.tray_ctrl = ClaudeUiController(self), TrayController(self)
        self.codex_ctrl = CodexUiController(self)
        self.events_ctrl, self.lifecycle_ctrl = EventsController(self), LifecycleController(self)
        self._controllers = (
            self.theme_ctrl, self.popup_ctrl, self.claude_ctrl, self.codex_ctrl,
            self.tray_ctrl, self.events_ctrl, self.lifecycle_ctrl,
        )
        self.runtime = runtime if runtime is not None else AppRuntime(
            storage,
            monitor=monitor,
            agent_monitor=agent_monitor,
            metered_monitor=metered_monitor,
            on_state=lambda state: self._events.put(("state", state)),
            on_multi_state=lambda multi: self._events.put(("multi_state", multi)),
            on_quota_alert=self._notify_alert,
            on_agent=lambda snap: self._events.put(("agent", snap)),
            on_agent_notify=self._notify_agent,
            on_metered=lambda state: self._events.put(("metered", state)),
            on_metered_alert=self._notify_metered,
            fetch_model_ids_fn=fetch_model_ids,
        )
        self.monitor = self.runtime.monitor
        self.storage = self.runtime.storage
        if runtime is not None:
            self.monitor.on_state = lambda state: self._events.put(("state", state))
            if hasattr(self.monitor, "on_multi_state"):
                self.monitor.on_multi_state = lambda multi: self._events.put(("multi_state", multi))
            if getattr(self.monitor, "notifier", None) is None:
                self.monitor.notifier = self._notify_alert
            if self.runtime.agent_monitor is not None:
                self.runtime.bind_agent_callbacks(
                    lambda snap: self._events.put(("agent", snap)),
                    self._notify_agent,
                )
            if self.runtime.metered_monitor is not None:
                self.runtime.metered_monitor.on_state = lambda state: self._events.put(("metered", state))
                self.runtime.metered_monitor.on_alert = self._notify_metered
        self.agent_monitor = self.runtime.agent_monitor
        self.metered_monitor = self.runtime.metered_monitor
        self._state = MonitorViewState()
        self._multi_state: MultiPlanViewState = wrap_multi_state(self.monitor, self._state)
        self._overview_mode: str = self._multi_state.overview_mode
        self._display = quota_display(self._state)
        self._display_second = None
        self.agent_preferences = storage.load_agent_preferences()
        self._agent_snapshot = AgentActivitySnapshot()
        self._metered_state = MeteredViewState()
        self._metered_test_events: queue.SimpleQueue = queue.SimpleQueue()
        self._metered_test_seq = 0
        self._metered_test_inflight = False
        self._menu_key: tuple[Any, ...] | None = None
        self._last_rendered_multi_sig: tuple[Any, ...] | None = None
        self._popup_positioned = False
        self._popup_dirty = False
        self._defer_hidden_popup = False
        appearance = storage.load_appearance()
        self.theme_mode = appearance.theme
        self.quota_style = appearance.quota_style
        self.card_plan_mode = appearance.card_plan_mode
        self.card_metered_mode = appearance.card_metered_mode
        self.theme = resolve_theme(self.theme_mode)
        self.colors = dict(self.theme.colors)
        self._settings_dialog: SettingsDialog | None = None
        self._theme_poll_after: str | None = None
        self._event_poll_after: str | None = None
        self._startup_settings_after: str | None = None
        self._tray_icons: dict[tuple[str, str], Any] = {}
        self._icon_key: tuple[str, str] | None = None
        self._alert_lock = threading.Lock()
        self._pending_alerts: list[Any] = []
        self._tooltips = []
        # Alias AppRuntime's Claude state dicts so tests/callers reading them stay compatible.
        self._claude_drafts = self.runtime.claude_state.drafts
        self._claude_key_drafts = self.runtime.claude_state.key_drafts
        self._pending_claude_writes = self.runtime.claude_state.pending_writes
        self._codex_drafts = self.runtime.codex_state.drafts
        self._codex_key_drafts = self.runtime.codex_state.key_drafts
        self._pending_codex_writes = self.runtime.codex_state.pending_writes
        self.codex_path_override: Path | None = None
        self.codex_inference_key: str | None = None
        self._applying_codex = False
        self._catalog_events = self.runtime.claude_state.catalog_events
        self._catalog_inflight = self.runtime.claude_state.catalog_inflight
        self._catalog_status = self.runtime.claude_state.catalog_status
        self._fetch_model_ids = self.runtime.claude_state.fetch_model_ids_fn
        self._confirm_override: Any = None
        self.claude_paths_override: tuple[Path, Path] | None = None
        self.inference_key: str | None = None
        self._applying_claude = False
        self._first_run_checked = False

        self.root = tk.Tk()
        self.root.report_callback_exception = self._report_callback_exception
        families = cached_font_families(self.root)
        self.font_family, self.latin_font = installed_fonts(families)
        self.numeric_font = installed_numeric_font(families)
        self.mono_font = installed_mono_font(families)
        self.latin_semibold_font = installed_latin_semibold_font(families)
        self.font_bundle = make_font_bundle(self, self.root)
        apply_default_tk_fonts(self.root, self.font_bundle, dpi_scale(self.root))
        self.root.withdraw()
        self.root.title(APP_DISPLAY_TITLE)
        self._apply_icon(self.root, default=True)
        self._configure_style()

        self.popup: tk.Toplevel | None = None
        self.plan_label = self.header_status_label = self.status_label = self.updated_label = None
        self.content_frame = self.quota_frame = self.empty_frame = None
        self.empty_title_label = self.empty_text_label = self.refresh_button = None
        self.rows: dict[str, dict[str, Any]] = {}
        self.settings_window: tk.Toplevel | None = None
        self.settings_body: ScrollableBody | None = None
        self.history: HistoryWindow | None = None
        self.token_stats_view: TokenStatsView | None = None
        self.desktop_widget: DesktopWidget | None = None
        self.agent_island: AgentIslandWindow | None = None
        self.agent_panel: Any = None
        self.icon: Any = None
        self._theme_poll_after = self.root.after(2000, self._poll_theme)

    def __getattr__(self, name: str) -> Any:
        try:
            controllers = object.__getattribute__(self, "_controllers")
        except AttributeError:
            controllers = tuple(cls(self) for cls in _CONTROLLER_TYPES)
            object.__setattr__(self, "_controllers", controllers)
        for ctrl in controllers:
            if hasattr(type(ctrl), name):
                return getattr(ctrl, name)
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")

    @property
    def view_mode(self) -> str:
        return self.runtime.view_mode

    @view_mode.setter
    def view_mode(self, value: str) -> None:
        self.runtime.set_view_mode(value)

    @property
    def metered_expanded_accounts(self) -> set[str]:
        return self.runtime.metered_expanded_accounts

    @property
    def collapsed_agent_groups(self) -> set[str]:
        return self.runtime.collapsed_agent_groups

    def px(self, value: int) -> int:
        scale = getattr(self, "_popup_scale", None)
        if not isinstance(scale, (int, float)) or scale <= 0:
            scale = dpi_scale(self.root)
        return round(value * scale)

    # Startup/settings helpers stay available as MonitorUI methods because smoke
    # scripts and tests call them unbound on lightweight namespace hosts.
    def _maybe_open_first_run_settings(self, *, delay_ms: int = 0) -> None:
        maybe_open_first_run_settings(self, delay_ms=delay_ms)

    def _should_auto_open_settings_on_startup(self) -> bool:
        return should_auto_open_settings_on_startup(self)

    def dismiss_onboarding(self) -> None:
        dismiss_onboarding(self)

    def _popup_view_visible(self, view: str) -> bool:
        return _lifecycle.popup_view_visible(self, view)

    def _create_popup(self) -> None:
        self.popup_ctrl._create_popup()
        if self.popup is not None and self.popup.winfo_exists():
            self.popup.bind("<Map>", self._on_popup_map, add=True)
        overview = getattr(self, "_overview_frame", None)
        if overview is not None and overview.winfo_exists():
            overview.bind("<Map>", self._on_popup_map, add=True)

    def _on_popup_map(self, _event: tk.Event | None = None) -> None:
        _lifecycle.on_popup_map(self)

    def _flush_history_dirty(self) -> None:
        _lifecycle.flush_history_dirty(self)

    def _flush_tokens_dirty(self) -> None:
        _lifecycle.flush_tokens_dirty(self)

    def _flush_popup_dirty(self, *, force: bool = False) -> None:
        if not getattr(self, "_popup_dirty", False):
            return
        if not force and not self._popup_overview_visible():
            return
        self._popup_dirty = False
        self.popup_ctrl._render_popup()
        self.popup_ctrl._render_popup_agents(force=force)

    def show_popup(self, *, account_id: str | None = None) -> None:
        if account_id is not None:
            self.set_view_mode("metered")
            if hasattr(self, "runtime") and self.runtime is not None:
                self.runtime.metered_expanded_accounts.add(account_id)
            self._focus_metered_account_id = account_id
            self._popup_dirty = True
        self._flush_popup_dirty(force=True)
        self.popup_ctrl.show_popup(focus_account_id=account_id)
        self._flush_popup_dirty(force=True)

    def _render_popup(self) -> None:
        if getattr(self, "_defer_hidden_popup", False) and not self._popup_overview_visible():
            self._popup_dirty = True
            return
        self._popup_dirty = False
        self.popup_ctrl._render_popup()

    def _render_popup_agents(self) -> None:
        if getattr(self, "_defer_hidden_popup", False) and not self._popup_overview_visible():
            self._popup_dirty = True
            return
        self.popup_ctrl._render_popup_agents()

    def _request_refresh(self) -> None:
        if callable(getattr(self.monitor, "get_multi_state", None)):
            self.runtime.request_refresh()
        else:
            self.runtime.request_refresh(state=self._state)

    def set_view_mode(self, mode: str) -> None:
        prev = self.view_mode
        mode = self.runtime.set_view_mode(mode)
        if prev == mode:
            return
        if self.desktop_widget is not None:
            self.desktop_widget.set_metered_state(self._metered_state, self.view_mode)
        self._render_popup()
        if self.history is not None and self.history.window is not None:
            if not getattr(self.history, "_embedded", False) or self._popup_view_visible("history"):
                self._history_dirty = False
                self.history.set_view_mode(self.view_mode)
            else:
                self._history_dirty = True

    def open_metered_details(self) -> None:
        self.set_view_mode("metered")
        self.show_popup()

    def toggle_metered_account_expand(self, account_id: str) -> None:
        self.runtime.toggle_metered_account_expand(account_id)
        self._render_popup()

    def toggle_agent_group_collapse(self, group_key: str) -> None:
        self.runtime.toggle_agent_group_collapse(group_key)
        self._render_popup_agents()

    def _render_metered(self, state: MeteredViewState) -> None:
        self._metered_state = state
        if self.desktop_widget is not None:
            self.desktop_widget.set_metered_state(state, self.view_mode)
        self._update_tray_menu()
        if self.history is not None and self.history.window is not None:
            if not getattr(self.history, "_embedded", False) or self._popup_view_visible("history"):
                self._history_dirty = False
                self.history.render_metered(state)
            else:
                self._history_dirty = True
        _lifecycle.sync_token_views(self)
        if getattr(self, "view_mode", "plan") == "metered":
            self._render_popup()
        elif (mode_pill := getattr(self, "popup_mode_pill", None)) is not None:
            has_metered = bool(state and state.accounts)
            if has_metered:
                mode_pill.set_selected(0)
                if not mode_pill.winfo_manager():
                    mode_pill.pack(side="right", anchor="e", padx=(0, self.px(8)))
            elif mode_pill.winfo_manager():
                mode_pill.pack_forget()

    def select_plan_target(self, target_id: str, *, switch_overview_to_single: bool = False) -> None:
        select_plan_target_action(self, target_id, switch_overview_to_single=switch_overview_to_single)

    def cycle_plan_target(self, delta: int) -> None:
        if (target := next_plan_target_id(self._multi_state, delta)) is not None:
            self.select_plan_target(target)

    def set_overview_plan_mode(self, mode: str) -> None:
        set_overview_plan_mode_action(self, mode)

    def set_card_plan_mode(self, mode: str, *, persist: bool = True) -> None:
        set_card_plan_mode_action(self, mode, persist=persist)

    def set_card_metered_mode(self, mode: str, *, persist: bool = True) -> None:
        set_card_metered_mode_action(self, mode, persist=persist)

    _multi_state_render_sig = staticmethod(multi_state_render_sig)

    def _record_multi_state_sig(self, multi: MultiPlanViewState) -> None:
        self._last_rendered_multi_sig = multi_state_render_sig(multi)

    def _render_multi_state(self, multi: MultiPlanViewState) -> None:
        self._multi_state = multi
        self._overview_mode = multi.overview_mode
        self._last_rendered_multi_sig = multi_state_render_sig(multi)
        self.refresh_views(multi.active_state or self._state, multi_state=multi)

    def refresh_views(self, state: MonitorViewState, *, multi_state: MultiPlanViewState | None = None) -> None:
        """The single state fan-out: desktop widget, tray, history, popup, first-run."""
        self._multi_state = (
            multi_state if multi_state is not None
            else sync_multi_state_with_single(getattr(self, "_multi_state", None), state)
        )
        self._state = state
        display = self._display = quota_display(state)
        if self.desktop_widget is not None:
            if hasattr(self.desktop_widget, "set_multi_plan_state"):
                self.desktop_widget.set_multi_plan_state(self._multi_state, getattr(self, "card_plan_mode", "single"))
            self.desktop_widget.render(state, display)
        self._update_tray_icon()
        if self.history is not None and self.history.window is not None:
            if not getattr(self.history, "_embedded", False) or self._popup_view_visible("history"):
                self._history_dirty = False
                if hasattr(self.history, "set_multi_state"):
                    self.history.set_multi_state(self._multi_state)
                self.history.render(state)
            else:
                self._history_dirty = True
        if getattr(self, "view_mode", "plan") == "plan":
            self._render_popup()
        self._maybe_open_first_run_settings()

    def _render_state(self, state: MonitorViewState, *, multi_state: MultiPlanViewState | None = None) -> None:
        """Compatibility alias kept for smoke scripts and tests."""
        self.refresh_views(state, multi_state=multi_state)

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
            if getattr(self, "_island_tokens_dirty", False) and getattr(self.agent_island, "_visible", False):
                _lifecycle.sync_token_views(self)
        self._update_tray_icon()
        self._render_popup_agents()

    def open_settings(self, page: str | None = None, *, activate: bool = True) -> None:
        _lifecycle.open_settings_dialog(self, SettingsDialog, page, activate=activate)

    def open_history(self, *, activate: bool = True) -> None:
        _lifecycle.open_history_window(self, HistoryWindow, activate=activate)

    def open_token_stats(self, model_filter: str | None = None, *, activate: bool = True) -> None:
        _lifecycle.open_token_stats_view(self, TokenStatsView, activate=activate, model_filter=model_filter)

    def _close_settings(self,window:tk.Toplevel|None=None,*,commit:bool=False) -> None:
        # App-level entry point kept for existing callers; SettingsDialog owns
        # the teardown, so the window argument is intentionally unused.
        if self._settings_dialog is not None:
            self._settings_dialog.close(commit=commit)

    # Read-only shims for smoke scripts written before the dialog extraction.
    @property
    def _settings_entries(self) -> dict[str, ttk.Entry]:
        return self._settings_dialog.entries if self._settings_dialog is not None else {}

    @property
    def _settings_errors(self) -> dict[str, ttk.Label]:
        return self._settings_dialog.errors if self._settings_dialog is not None else {}

    @property
    def _settings_alert_reset(self) -> tk.BooleanVar | None:
        return self._settings_dialog.alert_reset if self._settings_dialog is not None else None

    @property
    def _settings_alert_enabled(self) -> tk.BooleanVar | None:
        return self._settings_dialog.alert_enabled if self._settings_dialog is not None else None

    @property
    def _settings_theme_var(self) -> tk.StringVar | None:
        return self._settings_dialog.theme_var if self._settings_dialog is not None else None
