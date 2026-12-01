"""Lightweight borderless floating pill for AI Agent activity on Windows Tk."""
from __future__ import annotations

import tkinter as tk
from typing import Callable, Mapping

from PIL import ImageTk

from .agent_activity import AgentActivitySnapshot
from .agent_presentation import island_headline, visible_hud_sessions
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
        headline, phase, elapsed, overflow = island_headline(
            self._last_snapshot, include_idle=self._show_idle,
        )
        if not headline:
            return
        text = headline + (f" +{overflow}" if overflow > 0 else "")
        right = f"  {elapsed}" if elapsed else ""
        w = max(round(168 * s), min(round(290 * s), round((len(text) * 11 + len(right) * 8 + 42) * s)))
        h = round(32 * s)
        self.canvas.configure(width=w, height=h, background=c["surface"])
        self._photo = rounded_photo(w, h, radius=round(16 * s), fill=c["card_top"], end_fill=c["card_bottom"])
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, image=self._photo, anchor="nw")

        dot_color = {
            "waiting_approval": c["warning"],
            "running": c["accent"],
            "completed": c["success"],
        }.get(phase, c["muted"])
        if phase == "idle":
            self.canvas.create_oval(10 * s, 12 * s, 18 * s, 20 * s, outline=dot_color, width=max(1, round(1.5 * s)))
        else:
            self.canvas.create_oval(10 * s, 12 * s, 18 * s, 20 * s, fill=dot_color, outline="")

        self.canvas.create_text(
            24 * s, h / 2, text=text,
            font=(self.font_family, 9, "bold"), fill=c["text"], anchor="w",
        )
        if elapsed:
            self.canvas.create_text(
                w - 10 * s, h / 2, text=elapsed,
                font=(self.font_family, 9), fill=c["muted"], anchor="e",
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
