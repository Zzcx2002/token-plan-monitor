"""Lightweight borderless floating pill for AI Agent activity on Windows Tk."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from typing import Callable, Mapping

from PIL import ImageTk

from .agent_activity import AgentActivitySnapshot
from .agent_presentation import (
    format_elapsed,
    format_session_meta,
    group_agent_sessions,
    island_headline_info,
    subagent_display_role,
    visible_hud_sessions,
)
from .ui_graphics import (
    dpi_scale,
    install_window_effects,
    rounded_photo,
    set_rounded_region,
    window_work_area,
)

ISLAND_MAX_ROWS = 6


def _plan_island_rows(groups, max_rows: int = ISLAND_MAX_ROWS):
    """Allocate expanded island row budget across parent groups and their subagents."""
    if not groups:
        return [], 0
    selected_groups = list(groups[:max_rows])
    remaining = max_rows - len(selected_groups)
    sub_alloc = [0] * len(selected_groups)
    while remaining > 0:
        progressed = False
        for idx, grp in enumerate(selected_groups):
            if grp.parent is not None and sub_alloc[idx] < len(grp.subagents):
                sub_alloc[idx] += 1
                remaining -= 1
                progressed = True
                if remaining == 0:
                    break
        if not progressed:
            break

    rows = []
    for idx, grp in enumerate(selected_groups):
        if grp.parent is not None:
            rows.append(("parent", grp, grp.parent, False))
            subs = grp.subagents[: sub_alloc[idx]]
            for s_idx, sub in enumerate(subs):
                rows.append(("sub", grp, sub, s_idx < len(subs) - 1))
        else:
            rows.append(("orphan", grp, grp.subagents[0], False))

    total_sessions = sum((1 if g.parent is not None else 0) + len(g.subagents) for g in groups)
    return rows, max(0, total_sessions - len(rows))


class AgentIslandWindow:
    """Top-center borderless floating status pill with hover/click expansion."""

    DRAG_THRESHOLD = 5

    def __init__(
        self,
        root: tk.Tk,
        *,
        colors: Mapping[str, str],
        font_family: str,
        on_open: Callable[[], None],
        on_save_position: Callable[[int, int], None],
        initial_pos: tuple[int | None, int | None] = (None, None),
        on_open_settings: Callable[[], None] | None = None,
        on_hide: Callable[[], None] | None = None,
    ) -> None:
        self.root = root
        self.colors = colors
        self.font_family = font_family
        self.on_open = on_open
        self.on_save_position = on_save_position
        self.on_open_settings = on_open_settings
        self.on_hide = on_hide
        self.scale = dpi_scale(root)
        self._bold_font = tkfont.Font(root=root, family=font_family, size=9, weight="bold")
        self._meta_font = tkfont.Font(root=root, family=font_family, size=9)
        self._badge_font = tkfont.Font(root=root, family=font_family, size=8, weight="bold")
        self._pos = initial_pos
        self._drag_press: tuple[int, int, int, int] | None = None
        self._dragged = False
        self._photo: ImageTk.PhotoImage | None = None
        self._visible = False
        self._closed = False
        self._menu_open = False
        self._context_menu: tk.Menu | None = None
        self._expanded = False
        self._pinned = False
        self._hover_enter_after: str | None = None
        self._hover_leave_after: str | None = None
        self._action_rects: dict[str, tuple[float, float, float, float]] = {}
        self._last_snapshot = AgentActivitySnapshot()
        self._show_enabled = True
        self._show_idle = False

        self.window = tk.Toplevel(root)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.resizable(False, False)
        self.window.attributes("-topmost", True)
        self.window.configure(background=colors["surface"])

        w = round(210 * self.scale)
        h = round(32 * self.scale)
        self.canvas = tk.Canvas(
            self.window, width=w, height=h, bg=colors["surface"],
            highlightthickness=0, borderwidth=0,
        )
        self.canvas.pack(fill="both", expand=True)
        install_window_effects(self.window, colors["surface"], round(16 * self.scale))

        self.canvas.bind("<Enter>", self._on_enter)
        self.canvas.bind("<Leave>", self._on_leave)
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Button-3>", self._show_menu)

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
        self.window.configure(background=colors["surface"])
        if self._visible:
            self._redraw()
            radius = round((14 if self._expanded else 16) * self.scale)
            install_window_effects(self.window, colors["surface"], radius)

    def update_state(
        self,
        snapshot: AgentActivitySnapshot,
        *,
        enabled: bool,
        show_idle: bool,
    ) -> None:
        if self._closed:
            return
        self._last_snapshot = snapshot
        self._show_enabled = bool(enabled)
        self._show_idle = bool(show_idle)
        sessions = visible_hud_sessions(snapshot, include_idle=show_idle) if enabled else ()
        if not sessions:
            self.hide()
            return
        self._redraw()
        self._ensure_positioned()
        if not self._visible:
            self._visible = True
            self.window.deiconify()
            self.window.attributes("-topmost", True)

    def tick_clock(self) -> None:
        if self._visible and not self._closed:
            self._redraw()

    def _cancel_hover_timers(self) -> None:
        for attr in ("_hover_enter_after", "_hover_leave_after"):
            handle = getattr(self, attr, None)
            if handle is not None:
                try:
                    self.root.after_cancel(handle)
                except tk.TclError:
                    pass
                setattr(self, attr, None)

    def hide(self) -> None:
        self._cancel_hover_timers()
        self._expanded = False
        self._pinned = False
        if self._visible:
            self._visible = False
            self.window.withdraw()

    def close(self) -> None:
        self._closed = True
        self._cancel_hover_timers()
        self._destroy_context_menu()
        try:
            self.window.destroy()
        except tk.TclError:
            pass

    def _ensure_positioned(self) -> None:
        w = self.canvas.winfo_reqwidth()
        h = self.canvas.winfo_reqheight()
        left, top, right, bottom = window_work_area(self.window)
        px, py = self._pos
        if px is None or py is None:
            px = max(left + 8, round((left + right - w) / 2))
            py = top + round(10 * self.scale)
        else:
            px = max(left, min(max(left, right - w), px))
            py = max(top, min(max(top, bottom - h), py))
        self.window.geometry(f"{w}x{h}+{px}+{py}")
        radius = round((14 if self._expanded else 16) * self.scale)
        set_rounded_region(self.window, radius)

    def _phase_color(self, phase: str) -> str:
        c = self.colors
        return {
            "waiting_approval": c["warning"],
            "running": c["accent"],
            "completed": c["success"],
        }.get(phase, c["muted"])

    def _fit_text(self, text: str, font: tkfont.Font, max_w: float) -> str:
        if max_w <= 0:
            return ""
        if font.measure(text) <= max_w:
            return text
        if font.measure("…") > max_w:
            return ""
        while len(text) > 1 and font.measure(text + "…") > max_w:
            text = text[:-1]
        return text.rstrip() + "…"

    def _redraw(self) -> None:
        if self._expanded:
            self._redraw_expanded()
        else:
            self._redraw_collapsed()

    def _redraw_collapsed(self) -> None:
        s, c = self.scale, self.colors
        self._action_rects.clear()
        info = island_headline_info(self._last_snapshot, include_idle=self._show_idle)
        if not info.headline:
            return
        text = info.headline + (f" +{info.overflow}" if info.overflow > 0 else "")
        sub_tag = f"↳{info.subagent_count}" if info.subagent_count > 0 else ""

        elapsed_w = (self._meta_font.measure(info.elapsed) + 10 * s) if info.elapsed else 0
        pill_w = max(round(26 * s), self._badge_font.measure(sub_tag) + round(10 * s)) if sub_tag else 0
        sub_extra = (pill_w + 6 * s) if sub_tag else 0
        text_w = self._bold_font.measure(text)
        w = max(
            round(168 * s),
            min(round(320 * s), round(24 * s + text_w + 8 * s + sub_extra + elapsed_w + 10 * s)),
        )
        h = round(32 * s)
        self.canvas.configure(width=w, height=h, background=c["surface"])
        self._photo = rounded_photo(w, h, radius=round(16 * s), fill=c["card_top"], end_fill=c["card_bottom"])
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, image=self._photo, anchor="nw")

        dot_color = self._phase_color(info.phase)
        if info.phase == "idle":
            self.canvas.create_oval(10 * s, 12 * s, 18 * s, 20 * s, outline=dot_color, width=max(1, round(1.5 * s)))
        else:
            self.canvas.create_oval(10 * s, 12 * s, 18 * s, 20 * s, fill=dot_color, outline="")

        right_edge = w - 10 * s
        if info.elapsed:
            self.canvas.create_text(
                right_edge, h / 2, text=info.elapsed,
                font=self._meta_font, fill=c["muted"], anchor="e",
            )
            right_edge -= elapsed_w
        if sub_tag:
            px1, px2 = right_edge - pill_w, right_edge
            py1, py2 = 7 * s, h - 7 * s
            self.canvas.create_rectangle(px1, py1, px2, py2, fill=c["subagent_surface"], outline=c["subagent"])
            self.canvas.create_text(
                (px1 + px2) / 2, h / 2, text=sub_tag,
                font=self._badge_font, fill=c["subagent"], anchor="center",
            )
            right_edge = px1 - 6 * s

        shown = self._fit_text(text, self._bold_font, max(40 * s, right_edge - 24 * s - 4 * s))
        self.canvas.create_text(24 * s, h / 2, text=shown, font=self._bold_font, fill=c["text"], anchor="w")
        self._ensure_positioned()

    def _redraw_expanded(self) -> None:
        s, c = self.scale, self.colors
        self._action_rects.clear()
        groups = group_agent_sessions(self._last_snapshot, include_idle=self._show_idle)
        if not groups:
            self._expanded = False
            self._redraw_collapsed()
            return
        rows, overflow = _plan_island_rows(groups, ISLAND_MAX_ROWS)
        w = round(312 * s)
        pad_x = 12 * s
        pad_y = 10 * s
        row_h = 24 * s
        overflow_h = (16 * s) if overflow > 0 else 0
        footer_h = 26 * s
        h = round(pad_y * 2 + len(rows) * row_h + overflow_h + footer_h)

        self.canvas.configure(width=w, height=h, background=c["surface"])
        self._photo = rounded_photo(w, h, radius=round(14 * s), fill=c["card_top"], end_fill=c["card_bottom"])
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, image=self._photo, anchor="nw")

        ry = pad_y
        for kind, _grp, session, has_next in rows:
            cy = ry + row_h / 2
            elapsed = format_elapsed(session.started_at)
            elapsed_w = (self._meta_font.measure(elapsed) + 8 * s) if elapsed else 0
            if elapsed:
                self.canvas.create_text(
                    w - pad_x, cy, text=elapsed,
                    font=self._meta_font, fill=c["muted"], anchor="e",
                )
            right_limit = w - pad_x - elapsed_w

            if kind == "sub":
                rail_x = pad_x + 6 * s
                # Vertical + horizontal tree branch rail
                y_bottom = (ry + row_h) if has_next else cy
                self.canvas.create_line(rail_x, ry, rail_x, y_bottom, fill=c["border"], width=max(1, round(s)))
                self.canvas.create_line(rail_x, cy, rail_x + 10 * s, cy, fill=c["border"], width=max(1, round(s)))
                role = subagent_display_role(session)
                badge_w = self._badge_font.measure(role) + 10 * s
                bx1 = rail_x + 13 * s
                bx2 = bx1 + badge_w
                self.canvas.create_rectangle(bx1, cy - 8 * s, bx2, cy + 8 * s,
                                             fill=c["subagent_surface"], outline=c["subagent"])
                self.canvas.create_text((bx1 + bx2) / 2, cy, text=role,
                                        font=self._badge_font, fill=c["subagent"], anchor="center")
                detail_x = bx2 + 6 * s
                detail = session.detail or format_session_meta(session, include_source=False)
                shown = self._fit_text(detail, self._meta_font, right_limit - detail_x)
                self.canvas.create_text(detail_x, cy, text=shown, font=self._meta_font, fill=c["text"], anchor="w")
            elif kind == "orphan":
                dot_c = c["warning"] if session.phase == "waiting_approval" else c["subagent"]
                self.canvas.create_oval(pad_x, cy - 3 * s, pad_x + 6 * s, cy + 3 * s, fill=dot_c, outline="")
                title = f"{session.label} ↳ {subagent_display_role(session)}"
                shown = self._fit_text(title, self._bold_font, right_limit - (pad_x + 12 * s))
                self.canvas.create_text(pad_x + 12 * s, cy, text=shown, font=self._bold_font, fill=c["text"], anchor="w")
            else:
                dot_c = self._phase_color(session.phase)
                self.canvas.create_oval(pad_x, cy - 3.5 * s, pad_x + 7 * s, cy + 3.5 * s, fill=dot_c, outline="")
                meta = format_session_meta(session, include_source=False)
                title = f"{session.label} · {meta}" if meta else session.label
                shown = self._fit_text(title, self._bold_font, right_limit - (pad_x + 13 * s))
                self.canvas.create_text(pad_x + 13 * s, cy, text=shown, font=self._bold_font, fill=c["text"], anchor="w")
            ry += row_h

        if overflow > 0:
            self.canvas.create_text(
                pad_x, ry + 7 * s, text=f"另有 {overflow} 个会话未展开",
                font=self._badge_font, fill=c["muted"], anchor="w",
            )
            ry += overflow_h

        self.canvas.create_line(pad_x, ry + 2 * s, w - pad_x, ry + 2 * s, fill=c["border"])
        fy = ry + footer_h / 2 + 2 * s
        det_w = self._meta_font.measure("查看详情") + 12 * s
        self.canvas.create_text(pad_x + 2 * s, fy, text="查看详情", font=self._meta_font, fill=c["accent"], anchor="w")
        self._action_rects["details"] = (pad_x, ry + 2 * s, pad_x + det_w, h)

        if self.on_open_settings is not None:
            cfg_w = self._meta_font.measure("配置…") + 12 * s
            self.canvas.create_text(w - pad_x - 2 * s, fy, text="配置…", font=self._meta_font, fill=c["muted"], anchor="e")
            self._action_rects["settings"] = (w - pad_x - cfg_w, ry + 2 * s, w - pad_x, h)
        self._ensure_positioned()

    def _on_enter(self, _event: tk.Event) -> None:
        if self._hover_leave_after is not None:
            try:
                self.root.after_cancel(self._hover_leave_after)
            except tk.TclError:
                pass
            self._hover_leave_after = None
        if not self._expanded and self._hover_enter_after is None:
            self._hover_enter_after = self.root.after(350, self._hover_expand)

    def _on_leave(self, _event: tk.Event) -> None:
        if self._hover_enter_after is not None:
            try:
                self.root.after_cancel(self._hover_enter_after)
            except tk.TclError:
                pass
            self._hover_enter_after = None
        if self._expanded and not self._pinned and self._hover_leave_after is None:
            self._hover_leave_after = self.root.after(400, self._hover_collapse)

    def _hover_expand(self) -> None:
        self._hover_enter_after = None
        if not self._closed and self._visible and not self._expanded:
            self._expanded = True
            self._redraw()

    def _hover_collapse(self) -> None:
        self._hover_leave_after = None
        if not self._closed and self._visible and self._expanded and not self._pinned:
            self._expanded = False
            self._redraw()

    def _on_press(self, event: tk.Event) -> None:
        self._drag_press = (event.x_root, event.y_root, self.window.winfo_x(), self.window.winfo_y())
        self._dragged = False

    def _on_drag(self, event: tk.Event) -> None:
        if self._drag_press is None:
            return
        sx, sy, wx, wy = self._drag_press
        dx, dy = event.x_root - sx, event.y_root - sy
        if not self._dragged and abs(dx) + abs(dy) < self.DRAG_THRESHOLD:
            return
        self._dragged = True
        self.window.geometry(f"+{wx + dx}+{wy + dy}")

    def _on_release(self, event: tk.Event) -> None:
        was_dragged = self._dragged
        self._drag_press = None
        self._dragged = False
        if was_dragged:
            x, y = self.window.winfo_x(), self.window.winfo_y()
            self._pos = (x, y)
            self.on_save_position(x, y)
            return
        if self._expanded:
            for action, (x1, y1, x2, y2) in self._action_rects.items():
                if x1 <= event.x <= x2 and y1 <= event.y <= y2:
                    self._cancel_hover_timers()
                    self._pinned = False
                    self._expanded = False
                    self._redraw()
                    if action == "details":
                        self._defer_action(self.on_open)()
                    elif action == "settings" and self.on_open_settings is not None:
                        self._defer_action(self.on_open_settings)()
                    return
            self._pinned = False
            self._expanded = False
            self._redraw()
        else:
            self._pinned = True
            self._expanded = True
            self._redraw()

    def _defer_action(self, callback: Callable[[], None]) -> Callable[[], None]:
        def dispatch() -> None:
            def run() -> None:
                if not self._closed:
                    callback()

            try:
                self.root.after(0, run)
            except tk.TclError:
                pass

        return dispatch

    def _destroy_context_menu(self) -> None:
        if self._context_menu is not None:
            try:
                self._context_menu.destroy()
            except tk.TclError:
                pass
            self._context_menu = None

    def _show_menu(self, event: tk.Event) -> str:
        if self._closed or self._menu_open:
            return "break"
        self._cancel_hover_timers()
        self._destroy_context_menu()
        menu = tk.Menu(self.window, tearoff=False, font=(self.font_family, 9))
        self._context_menu = menu
        menu.add_command(label="打开详细用量", command=self._defer_action(self.on_open))
        if self.on_open_settings is not None:
            menu.add_command(label="Agent 监控设置…", command=self._defer_action(self.on_open_settings))
        if self.on_hide is not None:
            menu.add_separator()
            menu.add_command(label="隐藏悬浮胶囊", command=self._defer_action(self.on_hide))
        self._menu_open = True
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._menu_open = False
            menu.grab_release()
        return "break"
