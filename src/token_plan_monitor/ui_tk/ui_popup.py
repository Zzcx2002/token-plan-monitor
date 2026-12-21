"""Popup details window creation and rendering mixin for the Windows Tk UI."""
from __future__ import annotations

import tkinter as tk
from datetime import UTC, datetime
from tkinter import ttk
from typing import Any

from ..core.appearance import OUTER_PADDING, RING_DETAIL_MAX_HEIGHT
from ..core.brand_icons import provider_brand_icon
from ..core.controller_base import UiController
from ..core.models import MonitorViewState, is_keyless_auth_mode
from ..core.plan_presentation import (
    latest_plan_updated_text,
    plan_aggregate_status_meta,
    plan_display_title,
    resolved_plan_status,
)
from ..core.presentation import QuotaReading, display_remaining
from ..providers import get_provider
from . import motion as motion_tk
from .brand_icons import set_ttk_label_brand_icon
from .metered_views import SegmentedPill
from .popup_agents import _stop_popup_agent_timers, create_agent_panel, render_popup_agents
from .popup_metered import render_popup_metered_inner
from .popup_plans import clear_all_plans_overview, render_all_plans_overview, render_plan_switcher
from .popup_quota import create_quota_cards, layout_ring_grid, render_quota_window
from .tk_containers import ScrollableBody, SegmentedBar, Tooltip
from .tk_widgets import HairlineSeam, RoundedPanel, StatusPill
from .ui_lifecycle import (
    MAIN_VIEW_MINIMUMS,
    main_view_titles,
    pause_token_stats_pulses,
    prepare_focus_metered_account,
    sync_popup_view_switch,
)
from .win32_display import dpi_scale, window_work_area
from .win32_effects import (
    apply_window_effects,
    flush_view_layout,
    freeze_widget_redraw,
    install_window_effects,
)
from .window_chrome import ThemeIconButton, WindowChrome
from .window_geometry import WindowGeometry

POPUP_WIDTH = 440
UNIFIED_WINDOW_WIDTH = 600
UNIFIED_WINDOW_HEIGHT = 500


class PopupController(UiController):
    def _create_popup(self) -> None:
        popup = tk.Toplevel(self._ui.root)
        popup.withdraw()
        popup.title("套餐用量")
        popup.configure(background=self._ui.colors["surface"])
        popup.resizable(True, True)
        popup.protocol("WM_DELETE_WINDOW", self._hide_main_window)
        popup.bind("<Escape>", self._on_popup_escape)
        popup.bind("<Return>", self._on_popup_return)
        popup.bind("<F5>", lambda event: self._ui._request_refresh())
        popup.bind("<Control-r>", lambda event: self._quota_action())
        popup.bind("<Control-comma>", lambda event: self._ui.open_settings())
        popup.bind("<Control-1>", lambda event: self._ui.set_view_mode("plan"))
        popup.bind("<Control-2>", lambda event: self._ui.set_view_mode("metered"))
        popup.bind("<Control-3>", lambda event: self._ui.open_token_stats())
        self._ui._apply_icon(popup)
        install_window_effects(popup, self._ui.colors["surface"], glass=False)
        self._ui.popup = popup
        self._ui.popup_geometry = WindowGeometry(popup, self._ui.storage, "popup", (360, 340))
        popup._geometry = self._ui.popup_geometry
        popup._chrome = WindowChrome(
            popup,
            "订阅用量",
            self._ui.colors,
            self._ui.font_family,
            self._hide_main_window,
            on_display_change=lambda: self._ui._events.put(("display_change", None)),
            on_dpi_change=lambda dpi: self._ui._events.put(("dpi_change", dpi)),
        )
        self._ui._active_view = "overview"
        self._ui._overview_saved_size: tuple[int, int] | None = None
        self._ui._auto_expanded_size: tuple[int, int] | None = None
        self._ui._popup_wrap_width = 0
        popup.bind("<Configure>", self._on_popup_configure, add=True)
        self._ui._nav_var = tk.StringVar(popup, "overview")
        self._ui.nav_bar = ttk.Frame(
            popup,
            padding=(self._ui.px(OUTER_PADDING), self._ui.px(5), self._ui.px(OUTER_PADDING), self._ui.px(5)),
        )
        self._ui.nav_bar.pack(fill="x")
        nav_items = (("overview", "概览"), ("tokens", "Token 统计"), ("history", "用量历史"), ("settings", "设置"))
        self._ui.nav_segment = SegmentedBar(
            self._ui.nav_bar,
            self._ui.colors,
            self._ui.font_family,
            nav_items,
            selected_key="overview",
            on_select=self._navigate_main_view,
            variant="nav",
            bg_key="surface",
            variable=self._ui._nav_var,
            proportional=True,
        )
        self._ui.nav_segment.pack(fill="x")
        self._ui.nav_seam = HairlineSeam(popup, self._ui.colors)
        self._ui.nav_seam.pack(fill="x")

        self._ui._view_stack = ttk.Frame(popup)
        self._ui._view_stack.pack(fill="both", expand=True)
        self._ui._view_stack.grid_rowconfigure(0, weight=1, minsize=2)
        self._ui._view_stack.grid_columnconfigure(0, weight=1, minsize=2)
        self._ui._overview_frame = ttk.Frame(self._ui._view_stack)
        self._ui._tokens_frame = ttk.Frame(self._ui._view_stack)
        self._ui._history_frame = ttk.Frame(self._ui._view_stack)
        self._ui._settings_frame = ttk.Frame(self._ui._view_stack)
        self._ui._overview_frame.grid(row=0, column=0, sticky="nsew")

        self._ui.popup_body = ScrollableBody(self._ui._overview_frame, self._ui.colors)
        self._ui.popup_body.pack(fill="both", expand=True)
        container = self._ui.popup_body.content
        header = popup._chrome.actions
        self._ui.theme_button = ThemeIconButton(
            header, self._ui._show_theme_menu, self._ui.colors, mode=getattr(self._ui, "theme_mode", "system")
        )
        self._ui.theme_button.pack(side="left")
        self._ui.popup_secondary_buttons = ()
        self._ui._tooltips.append(Tooltip(self._ui.theme_button, "切换外观：浅色、深色或跟随系统", lambda: self._ui.colors))
        title_row = ttk.Frame(container)
        title_row.pack(fill="x", padx=self._ui.px(7))
        self._ui.plan_label = ttk.Label(title_row, text="", style="Title.TLabel", wraplength=self._ui.px(230))
        self._ui.plan_label.pack(side="left", anchor="w")
        self._ui.header_status_pill = StatusPill(title_row, self._ui.colors, self._ui.font_family, bg_key="surface", height=22)
        self._ui.header_status_pill.pack(side="right", anchor="e")
        self._ui.popup_mode_pill = SegmentedPill(
            title_row, self._ui.colors, self._ui.font_family,
            labels=("套餐", "按量"), selected=0,
            on_select=lambda idx: self._ui.set_view_mode("metered" if idx == 1 else "plan"),
            width=100, height=22,
        )
        self._ui.header_status_label = ttk.Label(container, text="", style="Muted.TLabel")
        self._ui.status_banner = RoundedPanel(
            container, radius=8, fill=self._ui.colors.get("status_warning_tint", self._ui.colors["warning_surface"]),
            outline=self._ui.colors.get("warning", self._ui.colors["border_subtle"]),
            background=self._ui.colors["surface"], padding=(10, 6),
            fill_key="status_warning_tint", bg_key="surface", shadow=False,
            outline_key="warning",
        )
        self._ui.status_label = ttk.Label(
            self._ui.status_banner.content,
            text="",
            wraplength=self._ui.px(320),
            justify="left",
        )
        self._ui.status_label.pack(anchor="w", fill="x")
        self._ui.content_frame = ttk.Frame(container)
        self._ui.content_frame.pack(fill="both", expand=True, pady=(self._ui.px(6), 0))
        self._ui.error_details_panel = RoundedPanel(
            container,
            radius=8,
            fill=self._ui.colors.get("well_inset", self._ui.colors["surface"]),
            outline=self._ui.colors["border_subtle"],
            background=self._ui.colors["surface"],
            padding=(10, 6),
            fill_key="well_inset",
            bg_key="surface",
            shadow=False,
            outline_key="border_subtle",
        )
        self._ui.error_details = ttk.Label(
            self._ui.error_details_panel.content,
            wraplength=self._ui.px(290),
            justify="left",
        )
        self._ui.error_details.pack(anchor="w", fill="x")
        self._ui.plan_switcher_frame = ttk.Frame(self._ui.content_frame)
        self._ui.all_plans_frame = ttk.Frame(self._ui.content_frame)
        self._ui.quota_frame = ttk.Frame(self._ui.content_frame)
        self._create_quota_cards(self._ui.quota_frame)
        self._ui.metered_frame = ttk.Frame(self._ui.content_frame)
        self._create_empty_panel(self._ui.content_frame)
        self._create_agent_panel(self._ui.content_frame)
        self._ui.footer_seam = HairlineSeam(self._ui._overview_frame, self._ui.colors)
        self._ui.footer_seam.pack(fill="x")
        self._ui.popup_footer = ttk.Frame(
            self._ui._overview_frame, padding=(self._ui.px(OUTER_PADDING), self._ui.px(6), self._ui.px(OUTER_PADDING), self._ui.px(8))
        )
        self._ui.popup_footer.pack(fill="x")
        self._ui.updated_label = ttk.Label(self._ui.popup_footer, text="尚未更新", style="Caption.TLabel")
        self._ui.updated_label.pack(side="left")
        self._ui.refresh_button = ttk.Button(
            self._ui.popup_footer, text="刷新", style="Primary.TButton", command=self._quota_action
        )
        self._ui.refresh_button.pack(side="right")
        self._style_popup()

    def _footer_cta_style(self) -> str:
        prefix = "RingDetail." if getattr(self._ui, "quota_style", "default") == "ring" else ""
        if getattr(self._ui, "view_mode", "plan") == "metered":
            m_state = getattr(self._ui, "_metered_state", None)
            if not (m_state is not None and getattr(m_state, "accounts", ())):
                return f"{prefix}Secondary.TButton"
        return f"{prefix}Primary.TButton"

    def _sync_footer_cta_style(self) -> None:
        btn = getattr(self._ui, "refresh_button", None)
        if btn is not None:
            btn.configure(style=self._footer_cta_style())

    def _style_popup(self) -> None:
        prefix = "RingDetail." if self._ui.quota_style == "ring" else ""
        self._ui.plan_label.configure(style=f"{prefix}Title.TLabel")
        self._ui.updated_label.configure(style=f"{prefix}Muted.TLabel" if prefix else "Caption.TLabel")
        self._ui.refresh_button.configure(style=self._footer_cta_style())
        for button in self._ui.popup_secondary_buttons:
            button.configure(style=f"{prefix}Secondary.TButton")

    def _create_quota_cards(self, parent: ttk.Frame) -> None:
        create_quota_cards(self._ui, parent)

    def _create_empty_panel(self, parent: ttk.Frame) -> None:
        panel = RoundedPanel(
            parent,
            radius=14,
            fill=self._ui.colors["card"],
            outline=None,
            background=self._ui.colors["surface"],
            padding=(12, 8),
        )
        self._ui.empty_frame = panel
        frame = panel.content
        self._ui.empty_title_label = ttk.Label(
            frame,
            text="尚未配置用量查询",
            style="EmptyTitle.TLabel",
        )
        self._ui.empty_title_label.pack(anchor="w")
        self._ui.empty_text_label = ttk.Label(
            frame, text="", style="CardMuted.TLabel",
            wraplength=self._ui.px(POPUP_WIDTH - 112), justify="left",
        )
        self._ui.empty_text_label.pack(anchor="w", fill="x", pady=(self._ui.px(7), self._ui.px(14)))

    def _create_agent_panel(self, container: tk.Misc) -> None:
        create_agent_panel(self._ui, container)

    def _quota_action(self) -> None:
        if getattr(self._ui, "view_mode", "plan") == "metered":
            m_state = getattr(self._ui, "_metered_state", None)
            if not (m_state is not None and getattr(m_state, "accounts", ())):
                self._ui.open_settings("metered")
                return
            if getattr(self._ui, "metered_monitor", None) is not None:
                self._ui.metered_monitor.request_refresh()
            return
        multi = getattr(self._ui, "_multi_state", None)
        overview_mode = getattr(
            self._ui, "_overview_mode",
            multi.overview_mode if multi is not None else "single",
        )
        if multi is not None and multi.has_multiple and overview_mode == "all":
            if any(it.status != "unconfigured" for it in multi.items):
                self._ui._request_refresh()
            else:
                self._ui.open_settings("account")
            return
        if self._ui._display.command == "check-credentials":
            self._ui.open_settings("account")
        else:
            self._ui._request_refresh()

    def _navigate_main_view(self, view: str) -> None:
        if view == "tokens":
            self._ui.open_token_stats(activate=False)
        elif view == "history":
            self._ui.open_history(activate=False)
        elif view == "settings":
            self._ui.open_settings(activate=False)
        else:
            self._show_main_view("overview", show_window=False, activate=False)

    def _on_popup_configure(self, event: tk.Event) -> None:
        popup = getattr(self._ui, "popup", None)
        if popup is None or event.widget is not popup:
            return
        new_w = int(getattr(event, "width", 0) or 0)
        new_h = int(getattr(event, "height", 0) or 0)
        if min(new_w, new_h) <= 1:
            return
        auto_size = getattr(self._ui, "_auto_expanded_size", None)
        if auto_size is not None and (
            abs(new_w - auto_size[0]) > 6 or abs(new_h - auto_size[1]) > 6
        ):
            saved = getattr(self._ui, "_overview_saved_size", None)
            if saved is None or abs(new_w - saved[0]) > 6 or abs(new_h - saved[1]) > 6:
                self._ui._auto_expanded_size = None
                self._ui._overview_saved_size = None
        last_w = getattr(self._ui, "_popup_wrap_width", 0)
        if abs(new_w - last_w) < 4:
            return
        self._ui._popup_wrap_width = new_w
        self._sync_popup_wraplengths(new_w)

    def _sync_popup_wraplengths(self, width: int) -> None:
        px = self._ui.px
        targets = (
            ("plan_label", max(px(180), width - px(180))),
            ("status_label", max(px(220), width - px(68))),
            ("error_details", max(px(220), width - px(68))),
            ("empty_text_label", max(px(220), width - px(72))),
        )
        for attr, wrap in targets:
            label = getattr(self._ui, attr, None)
            if label is None:
                continue
            try:
                if label.winfo_exists():
                    label.configure(wraplength=wrap)
            except (AttributeError, tk.TclError):
                pass

    def _apply_view_size(self, view: str, *, previous: str | None = None) -> None:
        if self._ui.popup is None or not self._ui.popup_geometry.initialized:
            return
        min_size = MAIN_VIEW_MINIMUMS.get(view, (360, 340))
        self._ui.popup_geometry.set_minimum(min_size)
        self._ui.popup_geometry.suspend_save = False
        chrome = getattr(self._ui.popup, "_chrome", None)
        if chrome is not None and not chrome.normal:
            return
        cur_w, cur_h = self._ui.popup.winfo_width(), self._ui.popup.winfo_height()
        if min(cur_w, cur_h) <= 1:
            self._ui.popup.update_idletasks()
            cur_w, cur_h = self._ui.popup.winfo_width(), self._ui.popup.winfo_height()
            if min(cur_w, cur_h) <= 1 and getattr(self._ui.popup_geometry, "pixel_size", None) is not None:
                cur_w, cur_h = self._ui.popup_geometry.pixel_size
        if previous == "overview" and view != "overview" and min(cur_w, cur_h) > 1:
            self._ui._overview_saved_size = (cur_w, cur_h)
        scale = dpi_scale(self._ui.popup)
        left, top, right, bottom = window_work_area(self._ui.popup)
        if view == "overview":
            saved = getattr(self._ui, "_overview_saved_size", None)
            auto_size = getattr(self._ui, "_auto_expanded_size", None)
            self._ui._overview_saved_size = None
            self._ui._auto_expanded_size = None
            if saved is None:
                return
            if auto_size is not None and (
                abs(cur_w - auto_size[0]) > 6 or abs(cur_h - auto_size[1]) > 6
            ):
                return
            min_w, min_h = (round(n * scale) for n in min_size)
            new_w = min(max(saved[0], min_w), right - left - 20)
            new_h = min(max(saved[1], min_h), bottom - top - 60)
        else:
            auto_size = getattr(self._ui, "_auto_expanded_size", None)
            if auto_size is not None and (
                abs(cur_w - auto_size[0]) > 6 or abs(cur_h - auto_size[1]) > 6
            ):
                self._ui._overview_saved_size = None
                self._ui._auto_expanded_size = None
            target_w, target_h = (round(n * scale) for n in min_size)
            new_w = min(max(cur_w, target_w), right - left - 20)
            new_h = min(max(cur_h, target_h), bottom - top - 60)
            if getattr(self._ui, "_overview_saved_size", None) is not None:
                self._ui._auto_expanded_size = (new_w, new_h)
        if (new_w, new_h) != (cur_w, cur_h):
            if self._ui._popup_positioned:
                x = min(max(self._ui.popup.winfo_x(), left), max(left, right - new_w))
                y = min(max(self._ui.popup.winfo_y(), top), max(top, bottom - new_h))
                self._ui.popup.geometry(f"{new_w}x{new_h}+{x}+{y}")
            else:
                self._ui.popup.geometry(f"{new_w}x{new_h}")
            self._ui.popup_geometry.pixel_size = (new_w, new_h)
            if chrome is not None:
                chrome.sync_region(redraw=False)

    def _show_main_view(
        self,
        view: str,
        *,
        show_window: bool = False,
        activate: bool = True,
        before_flush: Any = None,
    ) -> None:
        if self._ui.popup is None or not self._ui.popup.winfo_exists():
            return
        if not self._ui.popup_geometry.initialized:
            self._fit_popup()
        was_visible = bool(self._ui.popup.winfo_viewable())
        hid_alpha = False
        if show_window and not was_visible:
            motion_tk.cancel_window_fade(self._ui.popup)
            if not motion_tk.prefers_reduced_motion():
                try:
                    self._ui.popup.attributes("-alpha", 0.0)
                    hid_alpha = True
                except tk.TclError:
                    pass
        previous = getattr(self._ui, "_active_view", "overview")
        frames = {
            "overview": self._ui._overview_frame,
            "tokens": self._ui._tokens_frame,
            "history": self._ui._history_frame,
            "settings": self._ui._settings_frame,
        }
        titles = main_view_titles(self._ui)
        try:
            with freeze_widget_redraw(self._ui._view_stack if was_visible else None):
                self._ui._active_view = view
                self._ui._nav_var.set(view)
                self._ui.popup._chrome.set_title(titles.get(view, "订阅用量"))
                self._apply_view_size(view, previous=previous)
                target_frame = frames[view]
                if target_frame.winfo_manager() != "grid":
                    target_frame.grid(row=0, column=0, sticky="nsew")
                target_frame.tkraise()
                for key, frame in frames.items():
                    if key != view and frame.winfo_manager():
                        frame.grid_remove()
                if previous == "settings" and view != "settings" and self._ui._settings_dialog is not None:
                    self._ui._settings_dialog.close(commit=False, return_to_overview=False)
                if before_flush is not None:
                    target_frame.update_idletasks()
                sync_popup_view_switch(
                    self._ui, previous, view, before_flush=before_flush,
                    was_visible=was_visible, show_window=show_window,
                )
                flush_view_layout(target_frame)
            if show_window:
                if not was_visible:
                    self._ensure_popup_positioned()
                    self._ui.popup.deiconify()
                    self._ui.popup.update_idletasks()
                    self._ui._clamp_toplevel_to_work_area(self._ui.popup)
                    apply_window_effects(self._ui.popup, self._ui.colors["surface"], glass=False)
                    self._ui.popup._chrome.sync_region(redraw=False)
                    self._ui.popup.lift()
                    self._ui.popup.focus_force()
                    motion_tk.fade_in_window(self._ui.popup)
                    hid_alpha = False
                elif activate:
                    if self._ui.popup.state() == "iconic":
                        self._ui.popup.deiconify()
                        self._ui._clamp_toplevel_to_work_area(self._ui.popup)
                    self._ui.popup.lift()
                    self._ui.popup.focus_force()
        except Exception:
            if hid_alpha and self._ui.popup.winfo_exists():
                try:
                    self._ui.popup.attributes("-alpha", 1.0)
                except tk.TclError:
                    pass
            raise

    def _hide_main_window(self) -> None:
        if self._ui.popup is None or not self._ui.popup.winfo_exists():
            return
        pause_token_stats_pulses(self._ui)
        motion_tk.cancel_window_fade(self._ui.popup)
        self._ui.popup_geometry.flush()
        self._ui.popup.withdraw()
        try:
            self._ui.popup.attributes("-alpha", 1.0)
        except tk.TclError:
            pass
        if self._ui._settings_dialog is not None:
            self._ui._settings_dialog.close(commit=False, return_to_overview=False)
        if getattr(self._ui, "_active_view", "overview") != "overview":
            show_fn = getattr(self._ui, "_show_main_view", self._show_main_view)
            show_fn("overview", show_window=False, activate=False)

    def _on_popup_escape(self, event: tk.Event | None = None) -> None:
        active = getattr(self._ui, "_active_view", "overview")
        if active == "settings" and self._ui._settings_dialog is not None:
            self._ui._settings_dialog.close(commit=False)
            return
        if active in ("history", "tokens"):
            self._show_main_view("overview")
            return
        self._hide_main_window()

    def _on_popup_return(self, event: tk.Event | None = None) -> None:
        active = getattr(self._ui, "_active_view", "overview")
        if active == "settings" and getattr(self._ui, "_settings_dialog", None) is not None:
            self._ui._settings_dialog._on_return_shortcut(event)
            return
        if active == "history" and getattr(self._ui, "history", None) is not None:
            self._ui.history._activate_shortcut(event)

    def _ensure_popup_positioned(self) -> None:
        if self._ui.popup is None or self._ui._popup_positioned:
            return
        size = self._ui._auto_expanded_size or getattr(self._ui.popup_geometry, "pixel_size", None)
        if size is not None:
            width, height = size
        else:
            self._ui.popup.update_idletasks()
            width, height = self._ui.popup.winfo_reqwidth(), self._ui.popup.winfo_reqheight()
        left, top, right, bottom = window_work_area(self._ui.popup)
        x = left + max(0, (right - left - width) // 2)
        y = top + max(0, (bottom - top - height) // 2)
        self._ui.popup.geometry(f"{width}x{height}+{x}+{y}")
        self._ui._popup_positioned = True

    def show_popup(self, *, focus_account_id: str | None = None) -> None:
        if self._ui.popup is None:
            return
        prepare_focus_metered_account(self._ui, focus_account_id)
        self._fit_popup()
        self._show_main_view("overview", show_window=True)
        if focus_account_id is not None:
            self._render_popup()

    def _fit_popup(self) -> None:
        if self._ui.popup is None or self._ui.popup_geometry.initialized:
            return
        use_rings = self._ui.quota_style == "ring"
        self._ui.popup.update_idletasks()
        scale = dpi_scale(self._ui.popup)
        width = max(round(UNIFIED_WINDOW_WIDTH * scale), self._ui.popup_body.content.winfo_reqwidth())
        left, top, right, bottom = window_work_area(self._ui.popup)
        width = min(width, right - left - 40)
        nav_height = self._ui.nav_bar.winfo_reqheight() if hasattr(self._ui, "nav_bar") else 0
        footer = (
            self._ui.popup_footer.winfo_reqheight()
            + self._ui.popup._chrome.header.winfo_reqheight()
            + nav_height
            + self._ui.px(8)
        )
        available = max(180, bottom - top - 70 - footer)
        if use_rings:
            available = min(available, self._ui.px(RING_DETAIL_MAX_HEIGHT) - footer)
            height = self._ui.popup_body.fit(available) + footer
        else:
            height = min(
                bottom - top - 70,
                max(self._ui.popup_body.fit(available) + footer, round(UNIFIED_WINDOW_HEIGHT * scale)),
            )
        self._ui.popup_geometry.fit((width, height))

    def _render_popup_agents(self, *, force: bool = False) -> None:
        if not force and self._ui.popup is not None:
            try:
                if not self._ui.popup.winfo_exists() or not self._ui.popup.winfo_viewable():
                    self._ui._popup_dirty = True
                    _stop_popup_agent_timers(self._ui)
                    return
            except tk.TclError:
                return
        render_popup_agents(self._ui)

    def _render_popup_metered(self) -> None:
        frame = getattr(self._ui, "metered_frame", None)
        if frame is None:
            return
        changed = self._render_popup_metered_inner(frame)
        self._sync_footer_cta_style()
        if changed and self._ui.popup is not None and self._ui.popup.winfo_viewable() and getattr(self._ui, "_active_view", "overview") == "overview":
            flush_view_layout(self._ui._overview_frame)

    def _render_popup_metered_inner(self, frame: ttk.Frame) -> bool:
        return bool(render_popup_metered_inner(self._ui, frame))

    def _render_popup(self) -> None:
        if self._ui.plan_label is None or self._ui.content_frame is None:
            return
        metered_state = getattr(self._ui, "_metered_state", None)
        has_metered = bool(metered_state and metered_state.accounts)
        mode_pill = getattr(self._ui, "popup_mode_pill", None)
        view_mode = getattr(self._ui, "view_mode", "plan")
        if mode_pill is not None:
            if has_metered or view_mode == "metered":
                mode_pill.set_selected(1 if view_mode == "metered" else 0)
                if not mode_pill.winfo_manager():
                    mode_pill.pack(side="right", anchor="e", padx=(0, self._ui.px(8)))
            elif mode_pill.winfo_manager():
                mode_pill.pack_forget()
        if view_mode == "metered":
            for extra in (getattr(self._ui, "plan_switcher_frame", None), getattr(self._ui, "all_plans_frame", None)):
                if extra is not None and extra.winfo_manager():
                    extra.pack_forget()
            clear_all_plans_overview(self._ui)
            ui_colors = getattr(self._ui, "colors", None)
            px_fn = getattr(self._ui, "px", None)
            icon_sz = max(14, px_fn(18)) if callable(px_fn) else 18
            set_ttk_label_brand_icon(self._ui.plan_label, None, icon_sz, colors=ui_colors)
            self._render_popup_metered()
            return
        metered_swapping = bool(
            getattr(self._ui, "metered_frame", None) is not None and self._ui.metered_frame.winfo_manager()
        )
        multi_state = getattr(self._ui, "_multi_state", None)
        overview_mode = getattr(
            self._ui, "_overview_mode",
            multi_state.overview_mode if multi_state is not None else "single",
        )
        want_all = bool(multi_state is not None and multi_state.has_multiple and overview_mode == "all")
        all_frame = getattr(self._ui, "all_plans_frame", None)
        all_mode_swapping = bool(all_frame is not None and want_all != bool(all_frame.winfo_manager()))
        single_layout_changing = False
        if not want_all:
            new_kinds = tuple(r.kind for r in self._ui._display.readings)
            banner = (
                getattr(self._ui, "status_banner", None)
                or getattr(self._ui, "error_details_panel", None)
                or getattr(self._ui, "error_details", None)
            )
            banner_vis = bool(banner is not None and banner.winfo_manager())
            single_layout_changing = bool(
                new_kinds != self._ui._visible_quota_kinds
                or bool(self._ui._state.error) != banner_vis
            )
        structural_swap = metered_swapping or all_mode_swapping or single_layout_changing
        freeze_target = (
            self._ui._overview_frame
            if (structural_swap and self._ui.popup is not None and self._ui.popup.winfo_viewable() and getattr(self._ui, "_active_view", "overview") == "overview")
            else None
        )
        with freeze_widget_redraw(freeze_target):
            if metered_swapping:
                self._ui.metered_frame.pack_forget()
                self._ui._visible_quota_kinds = None
            self._render_popup_plan()
            if freeze_target is not None:
                flush_view_layout(self._ui._overview_frame)

    def _render_popup_plan(self) -> None:
        self._sync_footer_cta_style()
        state, display = self._ui._state, self._ui._display
        multi_state = getattr(self._ui, "_multi_state", None)
        overview_mode = getattr(
            self._ui, "_overview_mode",
            multi_state.overview_mode if multi_state is not None else "single",
        )
        render_plan_switcher(
            self._ui,
            multi_state,
            overview_mode,
            self._ui.set_overview_plan_mode,
            lambda tid: self._ui.select_plan_target(tid, switch_overview_to_single=True),
        )
        all_frame = getattr(self._ui, "all_plans_frame", None)
        agent_panel = getattr(self._ui, "agent_panel", None)
        if multi_state is not None and multi_state.has_multiple and overview_mode == "all" and all_frame is not None:
            self._ui.quota_frame.pack_forget()
            self._ui.empty_frame.pack_forget()
            if getattr(self._ui, "status_banner", None) is not None:
                self._ui.status_banner.pack_forget()
            (getattr(self._ui, "error_details_panel", None) or self._ui.error_details).pack_forget()
            self._ui._visible_quota_kinds = None
            ui_colors = getattr(self._ui, "colors", None)
            px_fn = getattr(self._ui, "px", None)
            icon_sz = max(14, px_fn(18)) if callable(px_fn) else 18
            set_ttk_label_brand_icon(self._ui.plan_label, None, icon_sz, colors=ui_colors)
            self._ui.plan_label.config(text="全部套餐余量")
            now = datetime.now(UTC)
            pill_text, pill_tone = plan_aggregate_status_meta(multi_state, now=now)
            if getattr(self._ui, "header_status_pill", None) is not None:
                self._ui.header_status_pill.set_status(pill_text, pill_tone)
                self._ui.header_status_pill.set_pulsing(pill_tone == "info")
            self._ui.header_status_label.pack_forget()
            # One pass over all plans; never reuse the active plan's older timestamp.
            self._ui.updated_label.config(text=latest_plan_updated_text(multi_state))
            any_cfg = any(it.status != "unconfigured" for it in multi_state.items)
            self._ui.refresh_button.config(
                text="刷新中…" if multi_state.is_refreshing else ("立即刷新" if any_cfg else "连接账号"),
                state="disabled" if multi_state.is_refreshing else "normal",
            )
            render_all_plans_overview(
                self._ui,
                multi_state,
                now,
                quota_style=self._ui.quota_style,
                on_focus_plan=lambda tid: self._ui.select_plan_target(tid, switch_overview_to_single=True),
            )
            if agent_panel is not None and agent_panel.winfo_manager():
                all_frame.pack(before=agent_panel, fill="x")
            else:
                all_frame.pack(fill="x")
            return
        if all_frame is not None and (all_frame.winfo_manager() or all_frame.winfo_children()):
            all_frame.pack_forget()
            clear_all_plans_overview(self._ui)
        ui_colors = getattr(self._ui, "colors", None)
        px_fn = getattr(self._ui, "px", None)
        icon_sz = max(14, px_fn(18)) if callable(px_fn) else 18
        set_ttk_label_brand_icon(
            self._ui.plan_label,
            provider_brand_icon(state.provider),
            icon_sz,
            colors=ui_colors,
        )
        self._ui.plan_label.config(text=plan_display_title(state))
        if getattr(self._ui, "header_status_pill", None) is not None:
            pill_text, pill_tone = resolved_plan_status(state, display)
            self._ui.header_status_pill.set_status(pill_text, pill_tone)
            self._ui.header_status_pill.set_pulsing(pill_tone == "info")
        self._ui.header_status_label.pack_forget()
        if state.error:
            reason = " ".join(state.error.split())
            if state.status == "error":
                banner_key = "status_error_tint"
                outline_key = "error"
                fg_key = "status_error_text"
            elif state.status == "warning":
                banner_key = "status_warning_tint"
                outline_key = "warning"
                fg_key = "status_warning_text"
            else:
                banner_key = "status_warning_tint"
                outline_key = "border_subtle"
                fg_key = "status_warning_text"
            banner_fg = self._ui.colors.get(fg_key, self._ui.colors["error"])
            if getattr(self._ui, "status_banner", None) is not None:
                banner_fill = self._ui.colors.get(banner_key, self._ui.colors["surface"])
                if (
                    self._ui.status_banner._fill_key != banner_key
                    or self._ui.status_banner._outline_key != outline_key
                    or self._ui.status_banner.fill != banner_fill
                ):
                    self._ui.status_banner._fill_key = banner_key
                    self._ui.status_banner._outline_key = outline_key
                    self._ui.status_banner.set_theme(self._ui.colors)
                self._ui.status_label.configure(
                    text=reason,
                    foreground=banner_fg,
                    background=banner_fill,
                )
                self._ui.status_banner.pack(
                    before=self._ui.content_frame, fill="x", padx=self._ui.px(7), pady=(self._ui.px(6), 0)
                )
                (getattr(self._ui, "error_details_panel", None) or self._ui.error_details).pack_forget()
            else:
                status_style = {"error": "Error.TLabel", "warning": "Warning.TLabel"}.get(display.tone, "Muted.TLabel")
                if self._ui.quota_style == "ring":
                    status_style = "RingDetail." + status_style
                self._ui.error_details.configure(text=reason, style=status_style)
                err_panel = getattr(self._ui, "error_details_panel", None)
                if err_panel is not None:
                    self._ui.error_details.configure(
                        background=self._ui.colors.get("well_inset", self._ui.colors["surface"])
                    )
                    err_panel.pack(fill="x", padx=self._ui.px(7), pady=(self._ui.px(6), 0))
                else:
                    self._ui.error_details.pack(fill="x", pady=(self._ui.px(8), 0))
        else:
            if getattr(self._ui, "status_banner", None) is not None:
                self._ui.status_banner.pack_forget()
            (getattr(self._ui, "error_details_panel", None) or self._ui.error_details).pack_forget()
        self._ui.updated_label.config(text=display.updated)
        self._ui.refresh_button.config(text=display.action, state="normal" if display.action_enabled else "disabled")
        unit = get_provider(state.provider).unit_label
        use_rings = self._ui.quota_style == "ring"
        lowest_kind = (
            min(display.readings, key=lambda r: display_remaining(r.window)).kind
            if len(display.readings) > 1 else None
        )
        for reading in display.readings:
            self._render_window(self._ui.rows[reading.kind], reading, unit, is_lowest=(reading.kind == lowest_kind))
        kinds = tuple(reading.kind for reading in display.readings)
        if not kinds:
            self._render_empty_state(state)
        if kinds != self._ui._visible_quota_kinds:
            self._ui._visible_quota_kinds = kinds
            if kinds:
                self._ui.empty_frame.pack_forget()
                if agent_panel is not None and agent_panel.winfo_manager():
                    self._ui.quota_frame.pack(before=agent_panel, fill="x")
                else:
                    self._ui.quota_frame.pack(fill="x")
                for seam in getattr(self._ui, "row_seams", {}).values():
                    seam.pack_forget()
                for _kind, row in self._ui.rows.items():
                    row["frame"].pack_forget()
                    row["ring_tile"].grid_forget()
                if use_rings:
                    self._ui.ring_grid_frame.pack(fill="x")
                    for idx, kind in enumerate(kinds):
                        self._ui.ring_grid_frame.columnconfigure(idx, weight=1, uniform="ring")
                        self._ui.rows[kind]["ring_tile"].grid(
                            row=0, column=idx, sticky="nsew",
                            padx=(0 if idx == 0 else self._ui.px(8), 0),
                        )
                    for col in range(len(kinds), len(self._ui.rows)):
                        self._ui.ring_grid_frame.columnconfigure(col, weight=0, uniform="")
                    grid_w = self._ui.ring_grid_frame.winfo_width()
                    if grid_w > 1:
                        layout_ring_grid(self._ui, grid_w)
                else:
                    self._ui.ring_grid_frame.pack_forget()
                    for idx, kind in enumerate(kinds):
                        if idx > 0 and kind in getattr(self._ui, "row_seams", {}):
                            self._ui.row_seams[kind].pack(fill="x", padx=self._ui.px(12), pady=self._ui.px(2))
                        self._ui.rows[kind]["frame"].pack(fill="x")
            else:
                self._ui.quota_frame.pack_forget()
                if agent_panel is not None and agent_panel.winfo_manager():
                    self._ui.empty_frame.pack(before=agent_panel, fill="x")
                else:
                    self._ui.empty_frame.pack(fill="x")

    def _render_empty_state(self, state: MonitorViewState) -> None:
        if state.status == "unconfigured":
            spec = get_provider(state.provider)
            title = "连接服务商账号"
            if is_keyless_auth_mode(spec.auth_mode):
                text = "确保 Codex CLI 已登录，或点击下方「立即刷新」重新探测。" if spec.auth_mode == "local_cli" else f"确保 {state.provider_label} 本地客户端已运行并登录，或点击下方「立即刷新」重新探测。"
            elif spec.auth_mode == "api_key":
                text = f"添加{state.provider_label}的 Token Plan API Key 后即可查看套餐余量。"
            else:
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
        self._ui.empty_title_label.config(text=title)
        self._ui.empty_text_label.config(text=text)

    def _render_window(self, widgets: dict[str, Any], row: QuotaReading, unit: str, *, is_lowest: bool = False) -> None:
        render_quota_window(self._ui, widgets, row, unit, is_lowest=is_lowest)

    def _layout_ring_grid(self, width: int) -> None:
        layout_ring_grid(self._ui, width)
