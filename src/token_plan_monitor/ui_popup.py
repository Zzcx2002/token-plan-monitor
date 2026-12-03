"""Popup details window creation and rendering mixin for the Windows Tk UI."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any

from . import motion_tk
from .agent_presentation import (
    agent_summary_pill,
    format_session_meta,
    group_agent_sessions,
    subagent_display_role,
)
from .metered_presentation import format_money, format_tokens, metered_details_view_model
from .metered_views_tk import CopyPillButton, SegmentedPill, StackedBreakdownBar
from .appearance import (
    DETAIL_RING_SIZE,
    DETAIL_RING_STROKE,
    OUTER_PADDING,
    POPUP_BAR_HEIGHT,
    RING_DETAIL_INFO_GAP,
    RING_DETAIL_INFO_MIN_WIDTH,
    RING_DETAIL_MAX_HEIGHT,
    RING_DETAIL_PERIOD_WIDTH,
    RING_DETAIL_ROW_HEIGHT,
    RING_DETAIL_VALUE_WIDTH,
    RING_GAP,
    headroom_palette,
    headroom_threshold_color,
)
from .models import MonitorViewState
from .presentation import (
    WINDOW_LABELS,
    QuotaReading,
    card_title,
    detail_caption,
    display_remaining,
    headroom_for_reading,
)
from .providers import get_provider
from .ui_graphics import (
    HairlineSeam,
    QuotaRing,
    RoundedPanel,
    RoundedProgress,
    ScrollableBody,
    SegmentedBar,
    StatusPill,
    Tooltip,
    apply_window_effects,
    dpi_scale,
    flush_view_layout,
    freeze_widget_redraw,
    install_window_effects,
    window_work_area,
)
from .window_chrome import WindowChrome
from .window_geometry import WindowGeometry

POPUP_WIDTH = 440
UNIFIED_WINDOW_WIDTH = 600
UNIFIED_WINDOW_HEIGHT = 500


class PopupMixin:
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
        HairlineSeam(popup, self.colors).pack(fill="x")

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
        self.theme_button = ttk.Button(
            header, text="◐", style="Toolbar.TButton", width=2, command=self._show_theme_menu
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
            padding=(8, 4),
            fill_key="status_warning_tint",
            bg_key="surface",
            shadow=False,
        )
        self.status_label = ttk.Label(self.status_banner.content, text="", justify="left")
        self.status_label.pack(anchor="w", fill="x")
        self.content_frame = ttk.Frame(container)
        self.content_frame.pack(fill="both", expand=True, pady=(self.px(8), 0))
        self.error_details = ttk.Label(container, wraplength=self.px(290), justify="left")
        self.quota_frame = ttk.Frame(self.content_frame)
        self._create_quota_cards(self.quota_frame)
        self.metered_frame = ttk.Frame(self.content_frame)
        self._create_empty_panel(self.content_frame)
        self._create_agent_panel(self.content_frame)
        HairlineSeam(self._overview_frame, self.colors).pack(fill="x")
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
        self.quota_panel = RoundedPanel(
            parent,
            radius=14,
            fill=self.colors["card"],
            outline=self.colors["border"],
            background=self.colors["surface"],
            padding=(9, 4),
        )
        self.quota_panel.pack(fill="x")
        self.row_seams: dict[str, HairlineSeam] = {}
        for kind in WINDOW_LABELS:
            self.row_seams[kind] = HairlineSeam(self.quota_panel.content, self.colors)
            frame = ttk.Frame(self.quota_panel.content, style="Card.TFrame", padding=(self.px(8), self.px(5)))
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
            progress = RoundedProgress(
                frame,
                background=self.colors["card"],
                trough=self.colors["trough"],
                height=self.px(POPUP_BAR_HEIGHT),
            )
            progress.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(self.px(4), 0))
            widgets = {
                "frame": frame,
                "period": period,
                "remaining": remaining,
                "summary": summary,
                "progress": progress,
                "ring": ring,
                "style": "default",
            }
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
        self.agent_status_pill = StatusPill(top, self.colors, self.font_family, bg_key="card", height=20)
        self.agent_status_pill.pack(side="left", padx=(self.px(8), 0))
        self.agent_status_label = ttk.Label(top, text="空闲", style="CardMuted.TLabel")
        ttk.Button(
            top,
            text="配置…",
            style="Secondary.TButton",
            command=lambda: self.open_settings("agents"),
        ).pack(side="right")
        self.agent_rows_label = ttk.Label(
            frame,
            text="",
            style="CardMuted.TLabel",
            wraplength=self.px(POPUP_WIDTH - 104),
            justify="left",
        )
        self.agent_rows_label.pack(anchor="w", fill="x", pady=(self.px(6), 0))
        self.agent_rows_container = ttk.Frame(frame, style="Card.TFrame")

    def _quota_action(self) -> None:
        if getattr(self, "view_mode", "plan") == "metered":
            if hasattr(self, "metered_monitor"):
                self.metered_monitor.request_refresh()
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

    def _apply_view_size(self, view: str) -> None:
        if self.popup is None or not self.popup_geometry.initialized:
            return
        minimums = {"overview": (360, 340), "history": (480, 420), "settings": (600, 340)}
        min_size = minimums.get(view, (360, 340))
        self.popup_geometry.set_minimum(min_size)
        self.popup_geometry.suspend_save = False
        chrome = getattr(self.popup, "_chrome", None)
        if chrome is not None and not chrome.normal:
            return
        if view == "overview":
            return
        cur_w, cur_h = self.popup.winfo_width(), self.popup.winfo_height()
        if min(cur_w, cur_h) <= 1:
            self.popup.update_idletasks()
            cur_w, cur_h = self.popup.winfo_width(), self.popup.winfo_height()
            if min(cur_w, cur_h) <= 1 and getattr(self.popup_geometry, "pixel_size", None) is not None:
                cur_w, cur_h = self.popup_geometry.pixel_size
        scale = dpi_scale(self.popup)
        target_w, target_h = (round(n * scale) for n in min_size)
        left, top, right, bottom = window_work_area(self.popup)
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
                self._apply_view_size(view)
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

    def _render_popup_agents(self) -> None:
        agent_panel = getattr(self, "agent_panel", None)
        status_lbl = getattr(self, "agent_status_label", None)
        rows_lbl = getattr(self, "agent_rows_label", None)
        container = getattr(self, "agent_rows_container", None)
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
            "subagent": "CardSubagent.TLabel",
        }.get(pill_role, "CardMuted.TLabel")
        status_lbl.configure(text=pill_text, style=style)
        if getattr(self, "agent_status_pill", None) is not None:
            self.agent_status_pill.set_status(pill_text, pill_role)
            self.agent_status_pill.set_pulsing(pill_role in ("info", "subagent"))
        groups = group_agent_sessions(snap, include_idle=False)
        if container is not None:
            for child in container.winfo_children():
                child.destroy()
        if not groups:
            if container is not None:
                container.pack_forget()
            rows_lbl.configure(text="未检测到活跃 Agent · 点击「配置…」可接入 Hook")
            rows_lbl.pack(anchor="w", fill="x", pady=(self.px(6), 0))
        else:
            rows_lbl.pack_forget()
            collapsed = getattr(self, "collapsed_agent_groups", set())
            if container is not None:
                container.pack(fill="x", pady=(self.px(6), 0))
                for g in groups[:6]:
                    if g.parent is None:
                        s = g.subagents[0]
                        meta = format_session_meta(s, include_source=True)
                        row_f = ttk.Frame(container, style="Card.TFrame")
                        row_f.pack(anchor="w", fill="x", pady=(3, 0))
                        tk.Label(
                            row_f, text=subagent_display_role(s),
                            bg=self.colors["subagent_surface"], fg=self.colors["subagent"],
                            font=(self.font_family, 8, "bold"), padx=self.px(5), pady=1,
                        ).pack(side="left", padx=(0, self.px(6)))
                        ttk.Label(
                            row_f, text=f"{s.label} · {meta}",
                            style="CardMuted.TLabel", wraplength=self.px(POPUP_WIDTH - 140),
                        ).pack(side="left", anchor="w")
                        continue
                    s = g.parent
                    is_col = g.group_key in collapsed
                    prefix = ("▸ " if is_col else "▾ ") if g.subagents else "● "
                    parent_lbl = ttk.Label(
                        container,
                        text=f"{prefix}{s.label} · {format_session_meta(s, include_source=True)}",
                        style="Card.TLabel",
                        wraplength=self.px(POPUP_WIDTH - 104),
                        cursor="hand2" if g.subagents else "",
                    )
                    parent_lbl.pack(anchor="w", pady=(4, 0))
                    if g.subagents:
                        parent_lbl.bind(
                            "<Button-1>",
                            lambda _e, gk=g.group_key: self.toggle_agent_group_collapse(gk),
                        )
                        if not is_col:
                            for sub in g.subagents[:4]:
                                sub_meta = format_session_meta(sub, include_source=False)
                                sub_row = ttk.Frame(container, style="Card.TFrame")
                                sub_row.pack(anchor="w", fill="x", padx=(self.px(10), 0), pady=(2, 0))
                                tk.Frame(
                                    sub_row, width=2,
                                    bg=self.colors.get("subagent_rail", self.colors["border"]),
                                ).pack(side="left", fill="y", padx=(0, self.px(6)))
                                tk.Label(
                                    sub_row, text=subagent_display_role(sub),
                                    bg=self.colors["subagent_surface"], fg=self.colors["subagent"],
                                    font=(self.font_family, 8, "bold"), padx=self.px(5), pady=1,
                                ).pack(side="left", padx=(0, self.px(6)))
                                ttk.Label(
                                    sub_row, text=sub_meta,
                                    style="CardMuted.TLabel", wraplength=self.px(POPUP_WIDTH - 150),
                                ).pack(side="left", anchor="w")
                            if len(g.subagents) > 4:
                                ttk.Label(
                                    container,
                                    text=f"另有 {len(g.subagents) - 4} 个子代理",
                                    style="CardCaption.TLabel",
                                ).pack(anchor="w", padx=(self.px(18), 0), pady=(2, 0))
                if len(groups) > 6:
                    ttk.Label(
                        container,
                        text=f"另有 {len(groups) - 6} 组会话未展开",
                        style="CardCaption.TLabel",
                    ).pack(anchor="w", pady=(3, 0))
        agent_panel.pack(fill="x", pady=(self.px(8), 0))

    def _render_popup_metered(self) -> None:
        frame = getattr(self, "metered_frame", None)
        if frame is None:
            return
        freeze_target = (
            self._overview_frame
            if (self.popup is not None and self.popup.winfo_viewable() and getattr(self, "_active_view", "overview") == "overview")
            else None
        )
        with freeze_widget_redraw(freeze_target):
            self._render_popup_metered_inner(frame)
            flush_view_layout(self._overview_frame)

    def _render_popup_metered_inner(self, frame: ttk.Frame) -> None:
        for child in frame.winfo_children():
            child.destroy()
        metered_state = getattr(self, "_metered_state", None)
        vm = metered_details_view_model(metered_state)
        self.plan_label.configure(text="按量用量监控")
        if getattr(self, "header_status_pill", None) is not None:
            if metered_state and metered_state.proxy_error:
                self.header_status_pill.set_status("代理异常", "error")
                self.header_status_pill.set_pulsing(False)
            elif metered_state and metered_state.proxy_running:
                self.header_status_pill.set_status("实时计量", "info")
                self.header_status_pill.set_pulsing(True)
            elif vm.accounts:
                self.header_status_pill.set_status("按量正常", "ok")
                self.header_status_pill.set_pulsing(False)
            else:
                self.header_status_pill.set_status("未配置", "muted")
                self.header_status_pill.set_pulsing(False)
        self.header_status_label.pack_forget()
        if getattr(self, "status_banner", None) is not None:
            self.status_banner.pack_forget()
        self.error_details.pack_forget()
        self.quota_frame.pack_forget()
        self.empty_frame.pack_forget()
        self.updated_label.configure(text="实时按量遥测" if vm.accounts else "尚未配置按量账号")
        self.refresh_button.configure(text="立即刷新", state="normal")

        # 1. Top 3-column KPI Bento row
        kpi_row = ttk.Frame(frame)
        kpi_row.pack(fill="x", pady=(0, self.px(8)))
        for idx, kpi in enumerate(vm.kpis):
            kpi_row.columnconfigure(idx, weight=1)
            card = RoundedPanel(
                kpi_row, radius=12, fill=self.colors["card"],
                outline=self.colors["border"], background=self.colors["surface"],
                padding=(8, 6),
            )
            card.grid(row=0, column=idx, sticky="nsew", padx=(0 if idx == 0 else self.px(6), 0))
            ttk.Label(card.content, text=kpi.title, style="CardCaption.TLabel").pack(anchor="w")
            val_style = {
                "ok": "MetricKPIOk.TLabel",
                "warning": "MetricKPIWarning.TLabel",
                "error": "MetricKPIError.TLabel",
            }.get(kpi.tone, "MetricKPI.TLabel")
            ttk.Label(card.content, text=kpi.value, style=val_style).pack(anchor="w", pady=(2, 1))
            ttk.Label(card.content, text=kpi.subtitle, style="CardCaption.TLabel").pack(anchor="w")

        # 2. Proxy / Passive Log Status Banner + Copy actions
        banner_key = f"status_{vm.proxy_tone}_tint" if vm.proxy_tone in ("info", "ok", "error") else "well_inset"
        banner_bg = self.colors.get(banner_key, self.colors["card"])
        banner = RoundedPanel(
            frame, radius=10, fill=banner_bg,
            outline=None, background=self.colors["surface"],
            padding=(10, 6), fill_key=banner_key, bg_key="surface", shadow=False,
        )
        banner.pack(fill="x", pady=(0, self.px(8)))
        fg_key = f"status_{vm.proxy_tone}_text" if vm.proxy_tone in ("info", "ok", "error") else "muted"
        tk.Label(
            banner.content, text=vm.proxy_banner,
            bg=banner_bg, fg=self.colors.get(fg_key, self.colors["muted"]),
            font=(self.font_family, 9, "bold" if vm.proxy_tone == "error" else "normal"),
            wraplength=self.px(POPUP_WIDTH - 80), justify="left", anchor="w",
        ).pack(anchor="w", fill="x")
        if metered_state is not None and metered_state.proxy_running:
            copy_bar = ttk.Frame(banner.content, style="Card.TFrame")
            copy_bar.pack(fill="x", pady=(self.px(4), 0))
            acct_id = metered_state.accounts[0].config.account_id if metered_state.accounts else "default"
            proxy_url = f"http://127.0.0.1:{metered_state.proxy_port}/p/{acct_id}"
            CopyPillButton(copy_bar, "复制代理地址", proxy_url).pack(side="left", padx=(0, self.px(6)))
            token = self.metered_monitor.get_proxy_token() if hasattr(self, "metered_monitor") else None
            if token:
                CopyPillButton(copy_bar, "复制代理令牌", token).pack(side="left")

        # 3. Empty state or Per-account Cards
        if not vm.accounts:
            empty_card = RoundedPanel(
                frame, radius=14, fill=self.colors["card"],
                outline=self.colors["border"], background=self.colors["surface"],
                padding=(12, 10),
            )
            empty_card.pack(fill="x")
            ttk.Label(
                empty_card.content, text=vm.empty_hint, style="CardMuted.TLabel",
                wraplength=self.px(POPUP_WIDTH - 90), justify="left",
            ).pack(anchor="w")
            ttk.Button(
                empty_card.content, text="前往按量设置…", style="Primary.TButton",
                command=lambda: self.open_settings("metered"),
            ).pack(anchor="w", pady=(self.px(8), 0))
        else:
            expanded = getattr(self, "metered_expanded_accounts", set())
            for acct in vm.accounts:
                acard = RoundedPanel(
                    frame, radius=14, fill=self.colors["card"],
                    outline=self.colors["border"], background=self.colors["surface"],
                    padding=(10, 8),
                )
                acard.pack(fill="x", pady=(0, self.px(6)))
                top = ttk.Frame(acard.content, style="Card.TFrame")
                top.pack(fill="x")
                ttk.Label(top, text=acct.title, style="Section.TLabel").pack(side="left")
                ttk.Label(top, text=acct.balance_value, style="Section.TLabel").pack(side="right")

                sub = ttk.Frame(acard.content, style="Card.TFrame")
                sub.pack(fill="x", pady=(self.px(2), 0))
                ttk.Label(sub, text=f"{acct.provider_label} · {acct.source_badge}", style="CardMuted.TLabel").pack(side="left")
                acct_pill = StatusPill(sub, self.colors, self.font_family, bg_key="card", height=18)
                acct_pill.set_status(acct.status_label, acct.status_tone)
                acct_pill.pack(side="right")

                if acct.balance_breakdown:
                    ttk.Label(acard.content, text=acct.balance_breakdown, style="CardCaption.TLabel").pack(anchor="w", pady=(2, 0))
                if acct.points_chips:
                    chips_row = ttk.Frame(acard.content, style="Card.TFrame")
                    chips_row.pack(fill="x", pady=(self.px(4), 0))
                    for chip_text in acct.points_chips:
                        tk.Label(
                            chips_row, text=chip_text,
                            bg=self.colors["metered_points_tint"], fg=self.colors["metered_points"],
                            font=(self.font_family, 8, "bold"), padx=self.px(6), pady=1,
                        ).pack(side="left", padx=(0, self.px(5)))
                spend_parts = [acct.today_text, acct.month_text]
                if acct.cache_text:
                    spend_parts.append(acct.cache_text)
                ttk.Label(
                    acard.content, text=" · ".join(spend_parts), style="Card.TLabel",
                    wraplength=self.px(POPUP_WIDTH - 90),
                ).pack(anchor="w", pady=(self.px(4), 0))

                if acct.budget_ratio is not None:
                    if acct.budget_text:
                        ttk.Label(acard.content, text=acct.budget_text, style="CardMuted.TLabel").pack(anchor="w", pady=(2, 0))
                    bar = RoundedProgress(
                        acard.content,
                        background=self.colors["card"],
                        trough=self.colors["trough"],
                        height=self.px(POPUP_BAR_HEIGHT),
                    )
                    bar.pack(fill="x", pady=(2, 2))
                    bar_color = self.colors["warning"] if acct.budget_ratio >= 0.8 else self.colors["metered_official"]
                    bar.set(
                        max(0.0, min(100.0, acct.budget_ratio * 100.0)),
                        bar_color,
                        self.colors["accent"],
                        show_ticks=False,
                    )

                if acct.error_text:
                    ttk.Label(
                        acard.content, text=acct.error_text, style="CardError.TLabel",
                        wraplength=self.px(POPUP_WIDTH - 90),
                    ).pack(anchor="w", pady=(2, 0))

                if acct.model_rows:
                    is_open = acct.account_id in expanded
                    toggle_text = f"▾ 收起模型拆解 ({len(acct.model_rows)})" if is_open else f"▸ 按模型拆解 ({len(acct.model_rows)})"
                    ttk.Button(
                        acard.content, text=toggle_text, style="Secondary.TButton",
                        command=lambda aid=acct.account_id: self.toggle_metered_account_expand(aid),
                    ).pack(anchor="w", pady=(self.px(4), 0))
                    if is_open:
                        well = RoundedPanel(
                            acard.content, radius=10,
                            fill=self.colors.get("well_inset", self.colors["surface"]),
                            background=self.colors["card"],
                            padding=(8, 6), fill_key="well_inset", bg_key="card", shadow=False,
                        )
                        well.pack(fill="x", pady=(self.px(4), 0))
                        sbar = StackedBreakdownBar(well.content, self.colors, self.font_family)
                        sbar.pack(fill="x", pady=(0, self.px(6)))
                        sbar.set_rows(acct.model_rows)
                        for mrow in acct.model_rows[:5]:
                            m_row_f = ttk.Frame(well.content, style="Well.TFrame")
                            m_row_f.pack(fill="x", pady=1)
                            ttk.Label(m_row_f, text=mrow.model, style="Well.TLabel").pack(side="left")
                            m_right = f"{format_tokens(mrow.usage.total_tokens)} · {format_money(mrow.cost, mrow.currency)}"
                            ttk.Label(m_row_f, text=m_right, style="WellMuted.TLabel").pack(side="right")

        frame.pack(fill="x")
        self._render_popup_agents()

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
                    mode_pill.pack(side="right")
            elif mode_pill.winfo_manager():
                mode_pill.pack_forget()
        if view_mode == "metered":
            self._render_popup_metered()
            return
        metered_swapping = bool(
            getattr(self, "metered_frame", None) is not None and self.metered_frame.winfo_manager()
        )
        freeze_target = (
            self._overview_frame
            if (metered_swapping and self.popup is not None and self.popup.winfo_viewable() and getattr(self, "_active_view", "overview") == "overview")
            else None
        )
        with freeze_widget_redraw(freeze_target):
            if metered_swapping:
                self.metered_frame.pack_forget()
                self._visible_quota_kinds = None
            self._render_popup_plan()
            if metered_swapping:
                flush_view_layout(self._overview_frame)

    def _render_popup_plan(self) -> None:
        state, display = self._state, self._display
        self.plan_label.config(text=card_title(state))
        status_style = {"error": "Error.TLabel", "warning": "Warning.TLabel"}.get(display.tone, "Muted.TLabel")
        if self.quota_style == "ring":
            status_style = "RingDetail." + status_style
        self.header_status_label.config(text=display.status, style=status_style)
        if getattr(self, "header_status_pill", None) is not None:
            pill_tone = (
                "error" if state.status == "error"
                else "warning" if (state.status == "stale" or state.snapshot_from_cache or display.status == "周期待核验")
                else "info" if state.is_refreshing
                else "ok" if state.status == "ok"
                else "muted"
            )
            self.header_status_pill.set_status(display.status, pill_tone)
            self.header_status_pill.set_pulsing(pill_tone == "info")
        self.header_status_label.pack_forget()
        if state.error:
            reason = " ".join(state.error.split())
            brief = reason if len(reason) <= 32 else reason[:32] + "…"
            banner_key = "status_error_tint" if state.status == "error" else "status_warning_tint"
            banner_fg = self.colors.get("status_error_text" if state.status == "error" else "status_warning_text", self.colors["error"])
            if getattr(self, "status_banner", None) is not None:
                self.status_banner._fill_key = banner_key
                self.status_banner.set_theme(self.colors)
                self.status_label.configure(text=brief, foreground=banner_fg, background=self.colors.get(banner_key, self.colors["surface"]))
                self.status_banner.pack(before=self.content_frame, fill="x", pady=(self.px(6), 0))
            if brief != state.error:
                self.error_details.configure(text=state.error, style=status_style)
                self.error_details.pack(fill="x", pady=(self.px(8), 0))
            else:
                self.error_details.pack_forget()
        else:
            if getattr(self, "status_banner", None) is not None:
                self.status_banner.pack_forget()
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
                for seam in getattr(self, "row_seams", {}).values():
                    seam.pack_forget()
                for kind, row in self.rows.items():
                    row["frame"].pack_forget()
                for idx, kind in enumerate(kinds):
                    if idx > 0 and kind in getattr(self, "row_seams", {}):
                        self.row_seams[kind].pack(fill="x", padx=self.px(8), pady=self.px(2))
                    self.rows[kind]["frame"].pack(fill="x")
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

    def _render_window(self, widgets: dict[str, Any], row: QuotaReading, unit: str) -> None:
        from .presentation import window_label

        window = row.window
        widgets["period"].config(text=window_label(window))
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
        frame.columnconfigure(
            2,
            weight=0 if use_rings else 1,
            minsize=self.px(RING_DETAIL_VALUE_WIDTH) if use_rings else 0,
        )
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
        inner_width = width - 2 * self.px(8) if width > 1 else self.px(340)
        leading = self.px(RING_DETAIL_PERIOD_WIDTH + RING_GAP)
        fixed_width = (
            leading + self.px(DETAIL_RING_SIZE) + self.px(RING_GAP) + self.px(RING_DETAIL_VALUE_WIDTH)
        )
        inline_width = inner_width - fixed_width - 2 * self.px(RING_DETAIL_INFO_GAP)
        inline = inline_width >= self.px(RING_DETAIL_INFO_MIN_WIDTH)
        wrap = inline_width if inline else max(self.px(40), inner_width - leading)
        if int(summary.cget("wraplength")) != wrap:
            summary.configure(wraplength=wrap)
        row, column = (0, 3) if inline else (1, 1)
        current = summary.grid_info()
        if (current.get("row"), current.get("column")) != (row, column):
            summary.grid(
                row=row,
                column=column,
                columnspan=1 if inline else 3,
                padx=self.px(RING_DETAIL_INFO_GAP) if inline else 0,
                sticky="w",
            )
