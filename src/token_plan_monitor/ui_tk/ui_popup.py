"""Popup details window creation and rendering mixin for the Windows Tk UI."""
from __future__ import annotations

import tkinter as tk
from datetime import UTC, datetime
from tkinter import ttk
from typing import Any

from ..core.appearance import (
    OUTER_PADDING,
    RING_DETAIL_MAX_HEIGHT,
)
from ..core.models import MonitorViewState
from ..core.plan_presentation import aggregate_tray_tone, plan_display_title, resolved_plan_status
from ..core.presentation import (
    QuotaReading,
    display_remaining,
    quota_display,
)
from ..providers import get_provider
from . import motion as motion_tk
from .controller_base import UiController
from .metered_views import SegmentedPill
from .popup_agents import _stop_popup_agent_timers, create_agent_panel, render_popup_agents
from .popup_metered import render_popup_metered_inner
from .popup_plans import clear_all_plans_overview, render_all_plans_overview, render_plan_switcher
from .popup_quota import create_quota_cards, layout_ring_grid, render_quota_window
from .tk_containers import ScrollableBody, SegmentedBar, Tooltip
from .tk_widgets import RoundedPanel, StatusPill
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
        popup = tk.Toplevel(self.root)
        popup.withdraw()
        popup.title("套餐用量")
        popup.configure(background=self.colors["surface"])
        popup.resizable(True, True)
        popup.protocol("WM_DELETE_WINDOW", self._hide_main_window)
        popup.bind("<Escape>", self._on_popup_escape)
        popup.bind("<Return>", self._on_popup_return)
        popup.bind("<F5>", lambda event: self._request_refresh())
        popup.bind("<Control-r>", lambda event: self._quota_action())
        popup.bind("<Control-comma>", lambda event: self.open_settings())
        popup.bind("<Control-1>", lambda event: self.set_view_mode("plan"))
        popup.bind("<Control-2>", lambda event: self.set_view_mode("metered"))
        self._apply_icon(popup)
        install_window_effects(popup, self.colors["surface"], glass=False)
        self.popup = popup
        self.popup_geometry = WindowGeometry(popup, self.storage, "popup", (360, 340))
        popup._geometry = self.popup_geometry
        popup._chrome = WindowChrome(
            popup,
            "订阅用量",
            self.colors,
            self.font_family,
            self._hide_main_window,
            on_display_change=lambda: self._events.put(("display_change", None)),
        )
        self._active_view = "overview"
        self._overview_saved_size: tuple[int, int] | None = None
        self._auto_expanded_size: tuple[int, int] | None = None
        self._nav_var = tk.StringVar(popup, "overview")
        self.nav_bar = ttk.Frame(
            popup,
            padding=(self.px(OUTER_PADDING), self.px(6), self.px(OUTER_PADDING), self.px(6)),
        )
        self.nav_bar.pack(fill="x")
        nav_items = (("overview", "概览"), ("history", "用量历史"), ("settings", "设置"))
        self.nav_segment = SegmentedBar(
            self.nav_bar,
            self.colors,
            self.font_family,
            nav_items,
            selected_key="overview",
            on_select=self._navigate_main_view,
            variant="nav",
            bg_key="surface",
            variable=self._nav_var,
        )
        self.nav_segment.pack(anchor="w")

        self._view_stack = ttk.Frame(popup)
        self._view_stack.pack(fill="both", expand=True)
        self._view_stack.grid_rowconfigure(0, weight=1)
        self._view_stack.grid_columnconfigure(0, weight=1)
        self._overview_frame = ttk.Frame(self._view_stack)
        self._history_frame = ttk.Frame(self._view_stack)
        self._settings_frame = ttk.Frame(self._view_stack)
        self._overview_frame.grid(row=0, column=0, sticky="nsew")

        self.popup_body = ScrollableBody(self._overview_frame, self.colors)
        self.popup_body.pack(fill="both", expand=True)
        container = self.popup_body.content
        header = popup._chrome.actions
        self.theme_button = ThemeIconButton(
            header, self._show_theme_menu, self.colors, mode=getattr(self, "theme_mode", "system")
        )
        self.theme_button.pack(side="left")
        self.popup_secondary_buttons = ()
        self._tooltips.append(Tooltip(self.theme_button, "切换外观：浅色、深色或跟随系统", lambda: self.colors))
        title_row = ttk.Frame(container)
        title_row.pack(fill="x")
        self.plan_label = ttk.Label(title_row, text="", style="Title.TLabel", wraplength=self.px(230))
        self.plan_label.pack(side="left", anchor="w")
        self.header_status_pill = StatusPill(title_row, self.colors, self.font_family, bg_key="surface", height=22)
        self.header_status_pill.pack(side="right", anchor="e")
        self.popup_mode_pill = SegmentedPill(
            title_row, self.colors, self.font_family,
            labels=("套餐", "按量"), selected=0,
            on_select=lambda idx: self.set_view_mode("metered" if idx == 1 else "plan"),
            width=100, height=22,
        )
        self.header_status_label = ttk.Label(container, text="", style="Muted.TLabel")
        self.status_banner = RoundedPanel(
            container,
            radius=8,
            fill=self.colors.get("status_warning_tint", self.colors["warning_surface"]),
            background=self.colors["surface"],
            padding=(10, 6),
            fill_key="status_warning_tint",
            bg_key="surface",
            shadow=False,
        )
        self.status_label = ttk.Label(
            self.status_banner.content,
            text="",
            wraplength=self.px(320),
            justify="left",
        )
        self.status_label.pack(anchor="w", fill="x")
        self.content_frame = ttk.Frame(container)
        self.content_frame.pack(fill="both", expand=True, pady=(self.px(8), 0))
        self.error_details = ttk.Label(container, wraplength=self.px(290), justify="left")
        self.plan_switcher_frame = ttk.Frame(self.content_frame)
        self.all_plans_frame = ttk.Frame(self.content_frame)
        self.quota_frame = ttk.Frame(self.content_frame)
        self._create_quota_cards(self.quota_frame)
        self.metered_frame = ttk.Frame(self.content_frame)
        self._create_empty_panel(self.content_frame)
        self._create_agent_panel(self.content_frame)
        self.popup_footer = ttk.Frame(
            self._overview_frame, padding=(self.px(OUTER_PADDING), self.px(8), self.px(OUTER_PADDING), self.px(10))
        )
        self.popup_footer.pack(fill="x")
        self.updated_label = ttk.Label(self.popup_footer, text="尚未更新", style="Caption.TLabel")
        self.updated_label.pack(side="left")
        self.refresh_button = ttk.Button(
            self.popup_footer, text="刷新", style="Primary.TButton", command=self._quota_action
        )
        self.refresh_button.pack(side="right")
        self._style_popup()

    def _style_popup(self) -> None:
        prefix = "RingDetail." if self.quota_style == "ring" else ""
        self.plan_label.configure(style=f"{prefix}Title.TLabel")
        self.updated_label.configure(style=f"{prefix}Muted.TLabel" if prefix else "Caption.TLabel")
        self.refresh_button.configure(style=f"{prefix}Primary.TButton")
        for button in self.popup_secondary_buttons:
            button.configure(style=f"{prefix}Secondary.TButton")

    def _create_quota_cards(self, parent: ttk.Frame) -> None:
        create_quota_cards(self, parent)

    def _create_empty_panel(self, parent: ttk.Frame) -> None:
        panel = RoundedPanel(
            parent,
            radius=14,
            fill=self.colors["card"],
            outline=None,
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
        self.empty_text_label.pack(anchor="w", fill="x", pady=(self.px(7), self.px(14)))

    def _create_agent_panel(self, container: tk.Misc) -> None:
        create_agent_panel(self, container)

    def _quota_action(self) -> None:
        if getattr(self, "view_mode", "plan") == "metered":
            m_state = getattr(self, "_metered_state", None)
            if not (m_state is not None and getattr(m_state, "accounts", ())):
                self.open_settings("metered")
                return
            if hasattr(self, "metered_monitor"):
                self.metered_monitor.request_refresh()
            return
        multi = getattr(self, "_multi_state", None)
        overview_mode = getattr(
            self, "_overview_mode",
            multi.overview_mode if multi is not None else "single",
        )
        if multi is not None and multi.has_multiple and overview_mode == "all":
            if any(it.status != "unconfigured" for it in multi.items):
                self._request_refresh()
            else:
                self.open_settings("account")
            return
        if self._display.command == "check-credentials":
            self.open_settings("account")
        else:
            self._request_refresh()

    def _navigate_main_view(self, view: str) -> None:
        if view == "history":
            self.open_history(activate=False)
        elif view == "settings":
            self.open_settings(activate=False)
        else:
            self._show_main_view("overview", show_window=False, activate=False)

    def _apply_view_size(self, view: str, *, previous: str | None = None) -> None:
        if self.popup is None or not self.popup_geometry.initialized:
            return
        minimums = {"overview": (360, 340), "history": (480, 420), "settings": (600, 340)}
        min_size = minimums.get(view, (360, 340))
        self.popup_geometry.set_minimum(min_size)
        self.popup_geometry.suspend_save = False
        chrome = getattr(self.popup, "_chrome", None)
        if chrome is not None and not chrome.normal:
            return
        cur_w, cur_h = self.popup.winfo_width(), self.popup.winfo_height()
        if min(cur_w, cur_h) <= 1:
            self.popup.update_idletasks()
            cur_w, cur_h = self.popup.winfo_width(), self.popup.winfo_height()
            if min(cur_w, cur_h) <= 1 and getattr(self.popup_geometry, "pixel_size", None) is not None:
                cur_w, cur_h = self.popup_geometry.pixel_size
        if previous == "overview" and view != "overview" and min(cur_w, cur_h) > 1:
            self._overview_saved_size = (cur_w, cur_h)
        scale = dpi_scale(self.popup)
        left, top, right, bottom = window_work_area(self.popup)
        if view == "overview":
            saved = getattr(self, "_overview_saved_size", None)
            if saved is None:
                return
            self._overview_saved_size = None
            min_w, min_h = (round(n * scale) for n in min_size)
            new_w = min(max(saved[0], min_w), right - left - 20)
            new_h = min(max(saved[1], min_h), bottom - top - 60)
        else:
            target_w, target_h = (round(n * scale) for n in min_size)
            new_w = min(max(cur_w, target_w), right - left - 20)
            new_h = min(max(cur_h, target_h), bottom - top - 60)
        if (new_w, new_h) != (cur_w, cur_h):
            if self._popup_positioned:
                x = min(max(self.popup.winfo_x(), left), max(left, right - new_w))
                y = min(max(self.popup.winfo_y(), top), max(top, bottom - new_h))
                self.popup.geometry(f"{new_w}x{new_h}+{x}+{y}")
            else:
                self.popup.geometry(f"{new_w}x{new_h}")
            self.popup_geometry.pixel_size = (new_w, new_h)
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
        if self.popup is None or not self.popup.winfo_exists():
            return
        if not self.popup_geometry.initialized:
            self._fit_popup()
        was_visible = bool(self.popup.winfo_viewable())
        hid_alpha = False
        if show_window and not was_visible:
            motion_tk.cancel_window_fade(self.popup)
            if not motion_tk.prefers_reduced_motion():
                try:
                    self.popup.attributes("-alpha", 0.0)
                    hid_alpha = True
                except tk.TclError:
                    pass
        previous = getattr(self, "_active_view", "overview")
        frames = {
            "overview": self._overview_frame,
            "history": self._history_frame,
            "settings": self._settings_frame,
        }
        history_title = (
            "按量用量历史"
            if getattr(self, "view_mode", "plan") == "metered"
            else f"{self._state.provider_label} · 用量历史"
        )
        titles = {"overview": "订阅用量", "history": history_title, "settings": "设置"}
        try:
            with freeze_widget_redraw(self._view_stack if was_visible else None):
                self._active_view = view
                self._nav_var.set(view)
                self.popup._chrome.set_title(titles.get(view, "订阅用量"))
                self._apply_view_size(view, previous=previous)
                target_frame = frames[view]
                if target_frame.winfo_manager() != "grid":
                    target_frame.grid(row=0, column=0, sticky="nsew")
                target_frame.tkraise()
                for key, frame in frames.items():
                    if key != view and frame.winfo_manager():
                        frame.grid_remove()
                if previous == "settings" and view != "settings" and self._settings_dialog is not None:
                    self._settings_dialog.close(commit=False, return_to_overview=False)
                if before_flush is not None:
                    target_frame.update_idletasks()
                    before_flush()
                flush_view_layout(target_frame)
            if show_window:
                if not was_visible:
                    self._ensure_popup_positioned()
                    self.popup.deiconify()
                    self.popup.update_idletasks()
                    apply_window_effects(self.popup, self.colors["surface"], glass=False)
                    self.popup._chrome.sync_region(redraw=False)
                    self.popup.lift()
                    self.popup.focus_force()
                    motion_tk.fade_in_window(self.popup)
                    hid_alpha = False
                elif activate:
                    if self.popup.state() == "iconic":
                        self.popup.deiconify()
                    self.popup.lift()
                    self.popup.focus_force()
        except Exception:
            if hid_alpha and self.popup.winfo_exists():
                try:
                    self.popup.attributes("-alpha", 1.0)
                except tk.TclError:
                    pass
            raise

    def _hide_main_window(self) -> None:
        if self.popup is None or not self.popup.winfo_exists():
            return
        motion_tk.cancel_window_fade(self.popup)
        self.popup_geometry.flush()
        self.popup.withdraw()
        try:
            self.popup.attributes("-alpha", 1.0)
        except tk.TclError:
            pass
        if self._settings_dialog is not None:
            self._settings_dialog.close(commit=False, return_to_overview=False)
        if getattr(self, "_active_view", "overview") != "overview":
            self._show_main_view("overview", show_window=False, activate=False)

    def _on_popup_escape(self, event: tk.Event | None = None) -> None:
        active = getattr(self, "_active_view", "overview")
        if active == "settings" and self._settings_dialog is not None:
            self._settings_dialog.close(commit=False)
            return
        if active == "history":
            self._show_main_view("overview")
            return
        self._hide_main_window()

    def _on_popup_return(self, event: tk.Event | None = None) -> None:
        if getattr(self, "_active_view", "overview") == "history" and getattr(self, "history", None) is not None:
            self.history._activate_shortcut(event)

    def _ensure_popup_positioned(self) -> None:
        if self.popup is None or self._popup_positioned:
            return
        size = self._auto_expanded_size or getattr(self.popup_geometry, "pixel_size", None)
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

    def show_popup(self) -> None:
        if self.popup is None:
            return
        self._fit_popup()
        self._show_main_view("overview", show_window=True)

    def _fit_popup(self) -> None:
        if self.popup is None or self.popup_geometry.initialized:
            return
        use_rings = self.quota_style == "ring"
        self.popup.update_idletasks()
        scale = dpi_scale(self.popup)
        width = max(round(UNIFIED_WINDOW_WIDTH * scale), self.popup_body.content.winfo_reqwidth())
        left, top, right, bottom = window_work_area(self.popup)
        width = min(width, right - left - 40)
        nav_height = self.nav_bar.winfo_reqheight() if hasattr(self, "nav_bar") else 0
        footer = (
            self.popup_footer.winfo_reqheight()
            + self.popup._chrome.header.winfo_reqheight()
            + nav_height
            + self.px(8)
        )
        available = max(180, bottom - top - 70 - footer)
        if use_rings:
            available = min(available, self.px(RING_DETAIL_MAX_HEIGHT) - footer)
            height = self.popup_body.fit(available) + footer
        else:
            height = min(
                bottom - top - 70,
                max(self.popup_body.fit(available) + footer, round(UNIFIED_WINDOW_HEIGHT * scale)),
            )
        self.popup_geometry.fit((width, height))

    def _render_popup_agents(self, *, force: bool = False) -> None:
        if not force and self.popup is not None:
            try:
                if not self.popup.winfo_exists() or not self.popup.winfo_viewable():
                    self._ui._popup_dirty = True
                    _stop_popup_agent_timers(self._ui)
                    return
            except tk.TclError:
                return
        render_popup_agents(self._ui)

    def _render_popup_metered(self) -> None:
        frame = getattr(self, "metered_frame", None)
        if frame is None:
            return
        changed = self._render_popup_metered_inner(frame)
        if changed and self.popup is not None and self.popup.winfo_viewable() and getattr(self, "_active_view", "overview") == "overview":
            flush_view_layout(self._overview_frame)

    def _render_popup_metered_inner(self, frame: ttk.Frame) -> bool:
        return bool(render_popup_metered_inner(self._ui, frame))

    def _render_popup(self) -> None:
        if self.plan_label is None or self.content_frame is None:
            return
        metered_state = getattr(self, "_metered_state", None)
        has_metered = bool(metered_state and metered_state.accounts)
        mode_pill = getattr(self, "popup_mode_pill", None)
        view_mode = getattr(self, "view_mode", "plan")
        if mode_pill is not None:
            if has_metered or view_mode == "metered":
                mode_pill.set_selected(1 if view_mode == "metered" else 0)
                if not mode_pill.winfo_manager():
                    mode_pill.pack(side="right", anchor="e", padx=(0, self.px(8)))
            elif mode_pill.winfo_manager():
                mode_pill.pack_forget()
        if view_mode == "metered":
            for extra in (getattr(self, "plan_switcher_frame", None), getattr(self, "all_plans_frame", None)):
                if extra is not None and extra.winfo_manager():
                    extra.pack_forget()
            clear_all_plans_overview(self._ui)
            self._render_popup_metered()
            return
        metered_swapping = bool(
            getattr(self, "metered_frame", None) is not None and self.metered_frame.winfo_manager()
        )
        multi_state = getattr(self, "_multi_state", None)
        overview_mode = getattr(
            self, "_overview_mode",
            multi_state.overview_mode if multi_state is not None else "single",
        )
        want_all = bool(multi_state is not None and multi_state.has_multiple and overview_mode == "all")
        all_frame = getattr(self, "all_plans_frame", None)
        all_mode_swapping = bool(all_frame is not None and want_all != bool(all_frame.winfo_manager()))
        single_layout_changing = False
        if not want_all:
            new_kinds = tuple(r.kind for r in self._display.readings)
            banner = getattr(self, "status_banner", None) or getattr(self, "error_details", None)
            banner_vis = bool(banner is not None and banner.winfo_manager())
            single_layout_changing = bool(
                new_kinds != self._visible_quota_kinds
                or bool(self._state.error) != banner_vis
            )
        structural_swap = metered_swapping or all_mode_swapping or single_layout_changing
        freeze_target = (
            self._overview_frame
            if (structural_swap and self.popup is not None and self.popup.winfo_viewable() and getattr(self, "_active_view", "overview") == "overview")
            else None
        )
        with freeze_widget_redraw(freeze_target):
            if metered_swapping:
                self.metered_frame.pack_forget()
                self._visible_quota_kinds = None
            self._render_popup_plan()
            if freeze_target is not None:
                flush_view_layout(self._overview_frame)

    def _render_popup_plan(self) -> None:
        state, display = self._state, self._display
        multi_state = getattr(self, "_multi_state", None)
        overview_mode = getattr(
            self, "_overview_mode",
            multi_state.overview_mode if multi_state is not None else "single",
        )
        render_plan_switcher(
            self._ui,
            multi_state,
            overview_mode,
            self.set_overview_plan_mode,
            lambda tid: self.select_plan_target(tid, switch_overview_to_single=True),
        )
        all_frame = getattr(self, "all_plans_frame", None)
        agent_panel = getattr(self, "agent_panel", None)
        if multi_state is not None and multi_state.has_multiple and overview_mode == "all" and all_frame is not None:
            self.quota_frame.pack_forget()
            self.empty_frame.pack_forget()
            if getattr(self, "status_banner", None) is not None:
                self.status_banner.pack_forget()
            self.error_details.pack_forget()
            self._visible_quota_kinds = None
            self.plan_label.config(text="全部套餐余量")
            now = datetime.now(UTC)
            agg_tone = aggregate_tray_tone(multi_state, now=now)
            pill_tone = "info" if multi_state.is_refreshing else agg_tone
            pill_text = "刷新中" if multi_state.is_refreshing else f"{len(multi_state.items)} 个套餐"
            if getattr(self, "header_status_pill", None) is not None:
                self.header_status_pill.set_status(pill_text, pill_tone)
                self.header_status_pill.set_pulsing(pill_tone == "info")
            self.header_status_label.pack_forget()
            updated = display.updated or next(
                (quota_display(it, now=now).updated for it in multi_state.items if quota_display(it, now=now).updated),
                "",
            )
            self.updated_label.config(text=updated)
            any_cfg = any(it.status != "unconfigured" for it in multi_state.items)
            self.refresh_button.config(
                text="刷新中…" if multi_state.is_refreshing else ("立即刷新" if any_cfg else "连接账号"),
                state="disabled" if multi_state.is_refreshing else "normal",
            )
            render_all_plans_overview(
                self._ui,
                multi_state,
                now,
                quota_style=self.quota_style,
                on_focus_plan=lambda tid: self.select_plan_target(tid, switch_overview_to_single=True),
            )
            if agent_panel is not None and agent_panel.winfo_manager():
                all_frame.pack(before=agent_panel, fill="x")
            else:
                all_frame.pack(fill="x")
            return
        if all_frame is not None and (all_frame.winfo_manager() or all_frame.winfo_children()):
            all_frame.pack_forget()
            clear_all_plans_overview(self._ui)
        self.plan_label.config(text=plan_display_title(state))
        if getattr(self, "header_status_pill", None) is not None:
            pill_text, pill_tone = resolved_plan_status(state, display)
            self.header_status_pill.set_status(pill_text, pill_tone)
            self.header_status_pill.set_pulsing(pill_tone == "info")
        self.header_status_label.pack_forget()
        if state.error:
            reason = " ".join(state.error.split())
            banner_key = "status_error_tint" if state.status == "error" else "status_warning_tint"
            banner_fg = self.colors.get(
                "status_error_text" if state.status == "error" else "status_warning_text",
                self.colors["error"],
            )
            if getattr(self, "status_banner", None) is not None:
                banner_fill = self.colors.get(banner_key, self.colors["surface"])
                if self.status_banner._fill_key != banner_key or self.status_banner.fill != banner_fill:
                    self.status_banner._fill_key = banner_key
                    self.status_banner.set_theme(self.colors)
                self.status_label.configure(
                    text=reason,
                    foreground=banner_fg,
                    background=banner_fill,
                )
                self.status_banner.pack(
                    before=self.content_frame, fill="x", padx=7, pady=(self.px(6), 0)
                )
                self.error_details.pack_forget()
            else:
                status_style = {"error": "Error.TLabel", "warning": "Warning.TLabel"}.get(display.tone, "Muted.TLabel")
                if self.quota_style == "ring":
                    status_style = "RingDetail." + status_style
                self.error_details.configure(text=reason, style=status_style)
                self.error_details.pack(fill="x", pady=(self.px(8), 0))
        else:
            if getattr(self, "status_banner", None) is not None:
                self.status_banner.pack_forget()
            self.error_details.pack_forget()
        self.updated_label.config(text=display.updated)
        self.refresh_button.config(text=display.action, state="normal" if display.action_enabled else "disabled")
        unit = get_provider(state.provider).unit_label
        use_rings = self.quota_style == "ring"
        lowest_kind = (
            min(display.readings, key=lambda r: display_remaining(r.window)).kind
            if len(display.readings) > 1 else None
        )
        for reading in display.readings:
            self._render_window(self.rows[reading.kind], reading, unit, is_lowest=(reading.kind == lowest_kind))
        kinds = tuple(reading.kind for reading in display.readings)
        if not kinds:
            self._render_empty_state(state)
        if kinds != self._visible_quota_kinds:
            self._visible_quota_kinds = kinds
            if kinds:
                self.empty_frame.pack_forget()
                if agent_panel is not None and agent_panel.winfo_manager():
                    self.quota_frame.pack(before=agent_panel, fill="x")
                else:
                    self.quota_frame.pack(fill="x")
                for seam in getattr(self, "row_seams", {}).values():
                    seam.pack_forget()
                for _kind, row in self.rows.items():
                    row["frame"].pack_forget()
                    row["ring_tile"].grid_forget()
                if use_rings:
                    self.ring_grid_frame.pack(fill="x")
                    for idx, kind in enumerate(kinds):
                        self.ring_grid_frame.columnconfigure(idx, weight=1, uniform="ring")
                        self.rows[kind]["ring_tile"].grid(
                            row=0, column=idx, sticky="nsew",
                            padx=(0 if idx == 0 else self.px(8), 0),
                        )
                    for col in range(len(kinds), len(self.rows)):
                        self.ring_grid_frame.columnconfigure(col, weight=0, uniform="")
                    grid_w = self.ring_grid_frame.winfo_width()
                    if grid_w > 1:
                        layout_ring_grid(self._ui, grid_w)
                else:
                    self.ring_grid_frame.pack_forget()
                    for idx, kind in enumerate(kinds):
                        if idx > 0 and kind in getattr(self, "row_seams", {}):
                            self.row_seams[kind].pack(fill="x", padx=self.px(12), pady=self.px(2))
                        self.rows[kind]["frame"].pack(fill="x")
            else:
                self.quota_frame.pack_forget()
                if agent_panel is not None and agent_panel.winfo_manager():
                    self.empty_frame.pack(before=agent_panel, fill="x")
                else:
                    self.empty_frame.pack(fill="x")

    def _render_empty_state(self, state: MonitorViewState) -> None:
        if state.status == "unconfigured":
            spec = get_provider(state.provider)
            title = "连接服务商账号"
            if spec.auth_mode == "local_ls":
                text = f"确保 {state.provider_label} 本地客户端已运行并登录，或点击下方「立即刷新」重新探测。"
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
        self.empty_title_label.config(text=title)
        self.empty_text_label.config(text=text)

    def _render_window(
        self,
        widgets: dict[str, Any],
        row: QuotaReading,
        unit: str,
        *,
        is_lowest: bool = False,
    ) -> None:
        render_quota_window(self, widgets, row, unit, is_lowest=is_lowest)

    def _layout_ring_grid(self, width: int) -> None:
        layout_ring_grid(self, width)
