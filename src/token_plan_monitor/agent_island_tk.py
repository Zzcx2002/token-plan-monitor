"""Lightweight borderless floating pill for AI Agent activity on Windows Tk."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from typing import Callable, Mapping

from PIL import ImageTk

from .agent_activity import AgentActivitySnapshot
from .agent_presentation import island_headline_info, visible_hud_sessions
from .ui_graphics import dpi_scale, install_window_effects, rounded_photo, set_rounded_region


class AgentIslandWindow:
    """Top-center borderless floating status pill for Windows."""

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
    ) -> None:
        self.root = root
        self.colors = colors
        self.font_family = font_family
        self.on_open = on_open
        self.on_save_position = on_save_position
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

        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
        self.window.configure(background=colors["surface"])
        if self._visible:
            self._redraw()
            apply_bg = colors["surface"]
            install_window_effects(self.window, apply_bg, round(16 * self.scale))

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

    def hide(self) -> None:
        if self._visible:
            self._visible = False
            self.window.withdraw()

    def close(self) -> None:
        self._closed = True
        try:
            self.window.destroy()
        except tk.TclError:
            pass

    def _ensure_positioned(self) -> None:
        w = self.canvas.winfo_reqwidth()
        h = self.canvas.winfo_reqheight()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        px, py = self._pos
        if px is None or py is None:
            px = max(8, round((sw - w) / 2))
            py = round(10 * self.scale)
        else:
            px = max(0, min(sw - w, px))
            py = max(0, min(sh - h, py))
        self.window.geometry(f"{w}x{h}+{px}+{py}")
        set_rounded_region(self.window, round(16 * self.scale))

    def _redraw(self) -> None:
        s, c = self.scale, self.colors
        info = island_headline_info(
            self._last_snapshot, include_idle=self._show_idle,
        )
        if not info.headline:
            return
        text = info.headline + (f" +{info.overflow}" if info.overflow > 0 else "")
        sub_tag = f"↳{info.subagent_count}" if info.subagent_count > 0 else ""

        bold_font = self._bold_font
        meta_font = self._meta_font
        badge_font = self._badge_font

        elapsed_w = (meta_font.measure(info.elapsed) + 10 * s) if info.elapsed else 0
        pill_w = max(round(26 * s), badge_font.measure(sub_tag) + round(10 * s)) if sub_tag else 0
        sub_extra = (pill_w + 6 * s) if sub_tag else 0
        text_w = bold_font.measure(text)
        w = max(
            round(168 * s),
            min(round(320 * s), round(24 * s + text_w + 8 * s + sub_extra + elapsed_w + 10 * s)),
        )
        h = round(32 * s)
        self.canvas.configure(width=w, height=h, background=c["surface"])
        self._photo = rounded_photo(w, h, radius=round(16 * s), fill=c["card_top"], end_fill=c["card_bottom"])
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, image=self._photo, anchor="nw")

        dot_color = {
            "waiting_approval": c["warning"],
            "running": c["accent"],
            "completed": c["success"],
        }.get(info.phase, c["muted"])
        if info.phase == "idle":
            self.canvas.create_oval(10 * s, 12 * s, 18 * s, 20 * s, outline=dot_color, width=max(1, round(1.5 * s)))
        else:
            self.canvas.create_oval(10 * s, 12 * s, 18 * s, 20 * s, fill=dot_color, outline="")

        right_edge = w - 10 * s
        if info.elapsed:
            self.canvas.create_text(
                right_edge, h / 2, text=info.elapsed,
                font=meta_font, fill=c["muted"], anchor="e",
            )
            right_edge -= elapsed_w
        if sub_tag:
            px1 = right_edge - pill_w
            px2 = right_edge
            py1, py2 = 7 * s, h - 7 * s
            self.canvas.create_rectangle(
                px1, py1, px2, py2,
                fill=c["subagent_surface"], outline=c["subagent"],
            )
            self.canvas.create_text(
                (px1 + px2) / 2, h / 2, text=sub_tag,
                font=badge_font, fill=c["subagent"], anchor="center",
            )
            right_edge = px1 - 6 * s

        max_text_w = max(40 * s, right_edge - 24 * s - 4 * s)
        shown_text = text
        if bold_font.measure(shown_text) > max_text_w:
            while len(shown_text) > 1 and bold_font.measure(shown_text + "…") > max_text_w:
                shown_text = shown_text[:-1]
            shown_text = shown_text.rstrip() + "…"

        self.canvas.create_text(
            24 * s, h / 2, text=shown_text,
            font=bold_font, fill=c["text"], anchor="w",
        )
        self._ensure_positioned()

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
        else:
            self.on_open()
