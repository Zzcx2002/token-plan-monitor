"""Popup details window creation and rendering mixin for the Windows Tk UI."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any

from .agent_presentation import (
    agent_summary_pill,
    format_session_meta,
    group_agent_sessions,
    subagent_display_role,
)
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
    QuotaRing,
    RoundedPanel,
    RoundedProgress,
    ScrollableBody,
    Tooltip,
    dpi_scale,
    install_window_effects,
    window_work_area,
)
from .window_chrome import WindowChrome
from .window_geometry import WindowGeometry

POPUP_WIDTH = 440


class PopupMixin:
    def _create_popup(self) -> None:
        popup = tk.Toplevel(self.root)
        popup.withdraw()
        popup.title("套餐用量")
        popup.configure(background=self.colors["surface"])
        popup.resizable(True, True)
        popup.protocol("WM_DELETE_WINDOW", popup.withdraw)
        popup.bind("<Escape>", lambda event: popup.withdraw())
        popup.bind("<F5>", lambda event: self._request_refresh())
        self._apply_icon(popup)
        install_window_effects(popup, self.colors["surface"])
        self.popup = popup
        self.popup_geometry = WindowGeometry(popup, self.storage, "popup", (360, 340))
        popup._geometry = self.popup_geometry
        popup._chrome = WindowChrome(
            popup,
            "订阅用量",
            self.colors,
            self.font_family,
            popup.withdraw,
            on_display_change=lambda: self._events.put(("display_change", None)),
        )
        self.popup_body = ScrollableBody(popup, self.colors)
        self.popup_body.pack(fill="both", expand=True)
        container = self.popup_body.content
        header = popup._chrome.actions
        self.theme_button = ttk.Button(
            header, text="◐", style="Toolbar.TButton", width=2, command=self._show_theme_menu
        )
        self.theme_button.pack(side="left")
        self.popup_secondary_buttons = (
            ttk.Button(header, text="用量历史", command=self.open_history),
            ttk.Button(header, text="设置", command=self.open_settings),
        )
        for button in self.popup_secondary_buttons:
            button.pack(side="left", padx=2)
        self._tooltips.append(Tooltip(self.theme_button, "切换外观：浅色、深色或跟随系统", lambda: self.colors))
        self.plan_label = ttk.Label(container, text="", style="Title.TLabel", wraplength=self.px(292))
        self.plan_label.pack(anchor="w")
        self.header_status_label = ttk.Label(container, text="", style="Muted.TLabel")
        self.header_status_label.pack(anchor="w", pady=(8, 0))
        self.status_label = ttk.Label(container, text="", justify="left")
        self.content_frame = ttk.Frame(container)
        self.content_frame.pack(fill="both", expand=True, pady=(6, 0))
        self.error_details = ttk.Label(container, wraplength=self.px(290), justify="left")
        self.quota_frame = ttk.Frame(self.content_frame)
        self._create_quota_cards(self.quota_frame)
        self._create_empty_panel(self.content_frame)
        self._create_agent_panel(self.content_frame)
        self.popup_footer = ttk.Frame(
            popup, padding=(self.px(OUTER_PADDING), 0, self.px(OUTER_PADDING), self.px(12))
        )
        self.popup_footer.pack(fill="x")
        self.updated_label = ttk.Label(self.popup_footer, text="尚未更新", style="Muted.TLabel")
        self.updated_label.pack(side="left")
        self.refresh_button = ttk.Button(
            self.popup_footer, text="刷新", style="Primary.TButton", command=self._quota_action
        )
        self.refresh_button.pack(side="right")
        self._style_popup()

    def _style_popup(self) -> None:
        prefix = "RingDetail." if self.quota_style == "ring" else ""
        self.plan_label.configure(style=f"{prefix}Title.TLabel")
        self.updated_label.configure(style=f"{prefix}Muted.TLabel")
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
            padding=(9, 3),
        )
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
        self.agent_status_label = ttk.Label(top, text="空闲", style="CardMuted.TLabel")
        self.agent_status_label.pack(side="left", padx=(self.px(8), 0))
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

    def _quota_action(self) -> None:
        if self._display.command == "check-credentials":
            self.open_settings("account")
        else:
            self._request_refresh()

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
        scale = dpi_scale(self.popup)
        width = max(round(POPUP_WIDTH * scale), self.popup_body.content.winfo_reqwidth())
        left, top, right, bottom = window_work_area(self.popup)
        width = min(width, right - left - 40)
        footer = self.popup_footer.winfo_reqheight() + self.popup._chrome.header.winfo_reqheight() + self.px(8)
        available = max(180, bottom - top - 70 - footer)
        if use_rings:
            available = min(available, self.px(RING_DETAIL_MAX_HEIGHT) - footer)
        height = self.popup_body.fit(available) + footer
        self.popup_geometry.fit((width, height))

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
            "subagent": "CardSubagent.TLabel",
        }.get(pill_role, "CardMuted.TLabel")
        status_lbl.configure(text=pill_text, style=style)
        groups = group_agent_sessions(snap, include_idle=False)
        if not groups:
            body = "未检测到活跃 Agent · 点击「配置…」可接入 Hook"
        else:
            lines = []
            for g in groups[:5]:
                if g.parent is None:
                    s = g.subagents[0]
                    meta = format_session_meta(s, include_source=True)
                    lines.append(f"{s.label} ↳ {subagent_display_role(s)} · {meta}")
                    continue

                s = g.parent
                lines.append(f"{s.label} · {format_session_meta(s, include_source=True)}")
                for sub in g.subagents[:4]:
                    sub_meta = format_session_meta(sub, include_source=False)
                    lines.append(f"  └─ [{subagent_display_role(sub)}] {sub_meta}")
                if len(g.subagents) > 4:
                    lines.append(f"  └─ 另有 {len(g.subagents) - 4} 个子代理")
            body = "\n".join(lines)
        rows_lbl.configure(text=body)
        agent_panel.pack(fill="x", pady=(self.px(8), 0))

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
