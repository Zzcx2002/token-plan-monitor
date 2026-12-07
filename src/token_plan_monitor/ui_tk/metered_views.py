"""Reusable Windows Tk Canvas/ttk widgets for pay-as-you-go (metered) views."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Callable, Mapping, Sequence
from tkinter import ttk
from typing import Any

from PIL import Image, ImageDraw, ImageTk

from ..core.history_chart import PLOT_HEIGHT, X_AXIS_HEIGHT, Y_AXIS_WIDTH
from ..metered.chart import (
    CostBarGeometry,
    MeteredChartGeometry,
    RatePointGeometry,
    TokenStackBarGeometry,
)
from ..metered.models import ModelCostSummary
from ..metered.presentation import format_money
from . import motion as motion_tk
from .tk_surfaces import pill_photo
from .win32_display import dpi_scale
from .win32_effects import hide_from_taskbar

_MODEL_COLOR_KEYS = (
    "metered_official",
    "metered_cache",
    "metered_estimate",
    "metered_reasoning",
    "metered_points",
)


class SegmentedPill(tk.Canvas):
    """Compact two-option rounded pill toggle (e.g. 套餐 | 按量)."""

    def __init__(
        self,
        master: tk.Misc,
        colors: Mapping[str, str],
        font_family: str,
        labels: tuple[str, str] = ("套餐", "按量"),
        *,
        selected: int = 0,
        on_select: Callable[[int], None] | None = None,
        bg_key: str = "surface",
        width: int = 128,
        height: int = 26,
    ) -> None:
        self.scale = dpi_scale(master)
        self.colors = colors
        self.font_family = font_family
        self.labels = labels
        self.selected = 1 if selected == 1 else 0
        self.on_select = on_select
        self._bg_key = bg_key
        self._logical_size = (width, height)
        self._font = tkfont.Font(root=master, family=font_family, size=9, weight="bold")
        self._hover_idx: int | None = None
        self._thumb_pos = float(self.selected)
        self._trough_photo: ImageTk.PhotoImage | None = None
        self._thumb_photo: ImageTk.PhotoImage | None = None
        self._trough_cache_key: tuple[Any, ...] | None = None
        self._thumb_cache_key: tuple[Any, ...] | None = None
        self._trough_item: int | None = None
        self._thumb_item: int | None = None
        self._label_items: list[int] = []
        super().__init__(
            master,
            width=round(width * self.scale),
            height=round(height * self.scale),
            bg=colors[bg_key],
            highlightthickness=0,
            borderwidth=0,
            takefocus=1,
            cursor="hand2",
        )
        self._animator = motion_tk.ValueAnimator(
            self, self._on_anim_frame, duration_ms=motion_tk.DUR_FAST, easing=motion_tk.ease_enter,
            initial=self._thumb_pos,
        )
        self.bind("<Button-1>", self._on_click)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Left>", lambda _e: self._choose(0))
        self.bind("<Right>", lambda _e: self._choose(1))
        self.bind("<FocusIn>", lambda _e: self._draw())
        self.bind("<FocusOut>", lambda _e: self._draw())
        self._draw()

    def _on_anim_frame(self, pos: float) -> None:
        self._thumb_pos = pos
        self._draw()

    def set_selected(self, index: int) -> None:
        idx = 1 if index == 1 else 0
        if idx != self.selected:
            self.selected = idx
            self._animator.animate_to(float(idx))

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
        self.configure(bg=colors[self._bg_key])
        self._draw()

    def _choose(self, idx: int) -> str:
        if idx != self.selected:
            self.selected = idx
            if self.on_select is not None:
                self.on_select(idx)
            if self.winfo_exists():
                self._animator.animate_to(float(idx))
        return "break"

    def _on_click(self, event: tk.Event) -> str:
        w = max(1, self.winfo_width() or round(self._logical_size[0] * self.scale))
        idx = 0 if event.x < w / 2 else 1
        self.focus_set()
        if idx != self.selected:
            self.selected = idx
            if self.on_select is not None:
                self.on_select(idx)
            if self.winfo_exists():
                self._animator.animate_to(float(idx))
        return "break"

    def _on_motion(self, event: tk.Event) -> None:
        w = max(1, self.winfo_width() or round(self._logical_size[0] * self.scale))
        idx = 0 if event.x < w / 2 else 1
        if idx != self._hover_idx:
            self._hover_idx = idx
            self._draw()

    def _on_leave(self, _event: tk.Event) -> None:
        if self._hover_idx is not None:
            self._hover_idx = None
            self._draw()

    def _draw(self) -> None:
        if not self.winfo_exists():
            return
        c, s = self.colors, self.scale
        w = round(self._logical_size[0] * s)
        h = round(self._logical_size[1] * s)
        pad = round(2 * s)
        focused = False
        try:
            focused = str(self.focus_get()) == str(self)
        except tk.TclError:
            pass
        focus_outline = c["focus"] if focused else None
        bg = c.get(self._bg_key, c["surface"])
        trough_fill = c.get("well_inset", c["trough"]) if self._bg_key == "card" else c["trough"]
        trough_key = (w, h, trough_fill, focus_outline, bg)
        if trough_key != self._trough_cache_key or self._trough_photo is None:
            self._trough_photo = pill_photo(w, h, fill=trough_fill, outline=focus_outline, background=bg, master=self)
            self._trough_cache_key = trough_key

        seg_w = (w - 2 * pad) / 2
        sx1 = pad + self._thumb_pos * seg_w
        thumb_w = max(6, round(seg_w))
        thumb_h = max(6, h - 2 * pad)
        thumb_key = (thumb_w, thumb_h, c["card"], None)
        if thumb_key != self._thumb_cache_key or self._thumb_photo is None:
            self._thumb_photo = pill_photo(thumb_w, thumb_h, fill=c["card"], outline=None, background=None, master=self)
            self._thumb_cache_key = thumb_key

        if self._trough_item is None or self._thumb_item is None or len(self._label_items) != len(self.labels):
            self.delete("all")
            self._trough_item = self.create_image(0, 0, image=self._trough_photo, anchor="nw")
            self._thumb_item = self.create_image(sx1, pad, image=self._thumb_photo, anchor="nw")
            self._label_items = []
            for idx, text in enumerate(self.labels):
                cx = pad + (idx + 0.5) * seg_w
                fg = c["text"] if (idx == self.selected or idx == self._hover_idx) else c["muted"]
                self._label_items.append(
                    self.create_text(cx, h / 2, text=text, font=self._font, fill=fg, anchor="center")
                )
            return

        self.itemconfigure(self._trough_item, image=self._trough_photo)
        self.itemconfigure(self._thumb_item, image=self._thumb_photo)
        self.coords(self._thumb_item, sx1, pad)
        for idx, item_id in enumerate(self._label_items):
            fg = c["text"] if (idx == self.selected or idx == self._hover_idx) else c["muted"]
            self.itemconfigure(item_id, fill=fg)


class StackedBreakdownBar(tk.Canvas):
    """Horizontal stacked cost breakdown bar across top models."""

    def __init__(
        self,
        master: tk.Misc,
        colors: Mapping[str, str],
        font_family: str,
        *,
        height: int = 8,
    ) -> None:
        self.scale = dpi_scale(master)
        self.colors = colors
        self.font_family = font_family
        self._logical_height = height
        self._rows: tuple[ModelCostSummary, ...] = ()
        self._segments: list[tuple[float, float, str]] = []
        self._tip_font = tkfont.Font(root=master, family=font_family, size=8)
        self._tooltip: tk.Toplevel | None = None
        self._tooltip_holder: tk.Frame | None = None
        self._tooltip_label: tk.Label | None = None
        self._photo: ImageTk.PhotoImage | None = None
        super().__init__(
            master,
            height=round(height * self.scale),
            bg=colors.get("well_inset", colors["card"]),
            highlightthickness=0,
            borderwidth=0,
        )
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", lambda _e: self.hide_tooltip())
        self.bind("<Destroy>", lambda _e: self.hide_tooltip())

    def set_rows(self, rows: Sequence[ModelCostSummary]) -> None:
        self._rows = tuple(rows)
        self._draw()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
        self.configure(bg=colors.get("well_inset", colors["card"]))
        self._draw()

    def _draw(self) -> None:
        c, s = self.colors, self.scale
        w = max(40, self.winfo_width() or round(240 * s))
        h = max(4, round(self._logical_height * s))
        self.delete("all")
        self._segments.clear()

        ss = 3
        sw, sh = w * ss, h * ss
        mask = Image.new("L", (sw, sh), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, sw - 1, sh - 1), radius=max(2 * ss, sh // 2), fill=255)
        canvas_img = Image.new("RGBA", (sw, sh), c["trough"])
        draw = ImageDraw.Draw(canvas_img)

        total = sum(float(r.cost) for r in self._rows if float(r.cost) > 0)
        if total > 0:
            x = 0.0
            for idx, row in enumerate(self._rows):
                val = float(row.cost)
                if val <= 0:
                    continue
                seg_w = max(2.0 * s, w * (val / total))
                x2 = min(float(w), x + seg_w)
                color = c[_MODEL_COLOR_KEYS[idx % len(_MODEL_COLOR_KEYS)]]
                draw.rectangle((round(x * ss), 0, round(x2 * ss), sh - 1), fill=color)
                pct = (val / total) * 100.0
                tip = f"{row.model} · {format_money(row.cost, row.currency)} ({pct:.0f}%)"
                self._segments.append((x, x2, tip))
                x = x2

        canvas_img.putalpha(mask)
        bg_hex = str(self.cget("background"))
        backing = Image.new("RGBA", (sw, sh), bg_hex)
        backing.alpha_composite(canvas_img)
        resized = backing.resize((w, h), Image.Resampling.LANCZOS)
        self._photo = ImageTk.PhotoImage(resized, master=self)
        self.create_image(0, 0, image=self._photo, anchor="nw")

    def _on_motion(self, event: tk.Event) -> None:
        for x1, x2, tip in self._segments:
            if x1 <= event.x <= x2:
                self._show_tooltip(event.x_root, event.y_root, tip)
                return
        self.hide_tooltip()

    def _show_tooltip(self, rx: int, ry: int, text: str) -> None:
        c = self.colors
        if self._tooltip is None or not self._tooltip.winfo_exists():
            win = tk.Toplevel(self)
            win.withdraw()
            win.overrideredirect(True)
            hide_from_taskbar(win)
            win.attributes("-topmost", True)
            holder = tk.Frame(
                win, bg=c["card"],
                highlightbackground=c.get("border_subtle", c["border"]), highlightthickness=1, borderwidth=0,
            )
            holder.pack(fill="both", expand=True)
            lbl = tk.Label(
                holder, text=text, font=self._tip_font,
                bg=c["card"], fg=c["text"],
                padx=round(8 * self.scale), pady=round(4 * self.scale),
                borderwidth=0,
            )
            lbl.pack()
            self._tooltip = win
            self._tooltip_holder = holder
            self._tooltip_label = lbl
        else:
            if self._tooltip_holder is not None:
                self._tooltip_holder.configure(bg=c["card"], highlightbackground=c["border"])
            if self._tooltip_label is not None:
                self._tooltip_label.configure(text=text, bg=c["card"], fg=c["text"])
        self._tooltip.geometry(f"+{rx + 10}+{ry - 26}")
        self._tooltip.deiconify()

    def hide_tooltip(self) -> None:
        if self._tooltip is not None:
            try:
                self._tooltip.destroy()
            except tk.TclError:
                pass
            self._tooltip = None
            self._tooltip_label = None


class MeteredChartCanvas(tk.Canvas):
    """Canvas renderer for MeteredChartGeometry (cost, tokens, cache_rate)."""

    def __init__(self, master: tk.Misc, colors: Mapping[str, str], font_family: str) -> None:
        self.scale = dpi_scale(master)
        self.colors = colors
        self.font_family = font_family
        self.caption_font = tkfont.Font(root=master, family=font_family, size=8)
        self.geometry: MeteredChartGeometry | None = None
        self._gutter = round(Y_AXIS_WIDTH * self.scale)
        self._tooltip: tk.Toplevel | None = None
        self._tooltip_holder: tk.Frame | None = None
        self._tooltip_labels: list[tk.Label] = []
        plot_height = round(PLOT_HEIGHT * self.scale)
        super().__init__(
            master,
            height=plot_height + round(X_AXIS_HEIGHT * self.scale),
            bg=colors["card"],
            highlightthickness=0,
            borderwidth=0,
        )
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", lambda _e: self.hide_tooltip())
        self.bind("<Destroy>", lambda _e: self.hide_tooltip())

    def set_chart(self, geometry: MeteredChartGeometry) -> None:
        self.geometry = geometry
        self.hide_tooltip()
        self._draw()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
        self.configure(bg=colors["card"])
        self._draw()

    def _draw(self) -> None:
        geom = self.geometry
        if geom is None:
            return
        c, s = self.colors, self.scale
        gutter = self._gutter
        pw, ph = geom.plot_width, geom.plot_height * s
        # Note: MeteredChartGeometry y coordinates are in logical pixels matching PLOT_HEIGHT.
        # Scale y and height proportionally to canvas height.
        y_scale_f = s
        self.delete("all")
        self.configure(
            width=max(1, round(gutter + pw)),
            height=round((geom.plot_height + X_AXIS_HEIGHT) * s),
        )

        # Y grid & ticks
        grid_color = c.get("chart_grid", c["border"])
        for label_text, ly in geom.y_ticks:
            sy = ly * y_scale_f
            self.create_line(gutter, sy, gutter + pw, sy, fill=grid_color, tags="grid")
            self.create_text(
                gutter - 6 * s, sy, text=label_text, anchor="e",
                font=self.caption_font, fill=c["muted"], tags="ytick",
            )

        # X ticks
        for lx, label_text in geom.x_ticks:
            sx = gutter + lx
            self.create_text(
                sx, ph + 6 * s, text=label_text, anchor="n",
                font=self.caption_font, fill=c["muted"], tags="xtick",
            )

        # Daily budget reference line
        if geom.budget_y is not None:
            by = geom.budget_y * y_scale_f
            self.create_line(
                gutter, by, gutter + pw, by,
                fill=c["warning"], dash=(4, 3), width=max(1, round(s)), tags="budget",
            )
            if geom.budget_label:
                self.create_text(
                    gutter + pw - 2 * s, max(8 * s, by - 4 * s),
                    text=geom.budget_label, anchor="se",
                    font=self.caption_font, fill=c["warning"], tags="budget",
                )

        if geom.metric_key == "cost":
            self._draw_cost_bars(geom.cost_bars, gutter, y_scale_f)
        elif geom.metric_key == "tokens":
            self._draw_token_bars(geom.token_bars, gutter, y_scale_f)
        else:
            self._draw_rate_line(geom.rate_points, gutter, ph, y_scale_f)

    def _draw_cost_bars(self, bars: tuple[CostBarGeometry, ...], gutter: int, ys: float) -> None:
        c, s = self.colors, self.scale
        for bar in bars:
            x1 = gutter + bar.x
            x2 = x1 + max(2.0, bar.width)
            y1 = bar.y * ys
            y2 = y1 + max(1.0, bar.height * ys)
            if bar.style in ("official", "reconciled"):
                self.create_rectangle(x1, y1, x2, y2, fill=c["metered_official"], outline="", tags="bar")
            else:
                self.create_rectangle(
                    x1, y1, x2, y2,
                    fill=c["metered_estimate_tint"],
                    outline=c["metered_estimate"],
                    dash=(3, 2),
                    width=max(1, round(s)),
                    tags="bar",
                )

    def _draw_token_bars(self, bars: tuple[TokenStackBarGeometry, ...], gutter: int, ys: float) -> None:
        c = self.colors
        layer_colors = {
            "input": c["metered_official"],
            "cache": c["metered_cache"],
            "output": c["metered_estimate"],
            "reasoning": c["metered_reasoning"],
        }
        for bar in bars:
            x1 = gutter + bar.x
            x2 = x1 + max(2.0, bar.width)
            for layer_key, ly, lh in bar.segments:
                y1 = ly * ys
                y2 = y1 + max(1.0, lh * ys)
                self.create_rectangle(
                    x1, y1, x2, y2,
                    fill=layer_colors.get(layer_key, c["accent"]),
                    outline="",
                    tags="bar",
                )

    def _draw_rate_line(
        self, points: tuple[RatePointGeometry, ...], gutter: int, ph: float, ys: float
    ) -> None:
        c, s = self.colors, self.scale
        if not points:
            return
        coords: list[float] = []
        for pt in points:
            coords.extend((gutter + pt.x, pt.y * ys))
        if len(points) >= 2:
            poly = [gutter + points[0].x, ph, *coords, gutter + points[-1].x, ph]
            self.create_polygon(poly, fill=c["metered_cache_tint"], outline="", tags="area")
            self.create_line(
                coords, fill=c["metered_cache"], width=max(2, round(1.8 * s)),
                smooth=False, tags="series",
            )
        r = max(2.5, 3 * s)
        for pt in points:
            sx, sy = gutter + pt.x, pt.y * ys
            self.create_oval(sx - r, sy - r, sx + r, sy + r, fill=c["metered_cache"], outline=c["card"], tags="dot")

    def _on_motion(self, event: tk.Event) -> None:
        geom = self.geometry
        if geom is None:
            return
        local_x = event.x - self._gutter
        lines: tuple[str, ...] | None = None
        hit_x: float | None = None
        if geom.metric_key == "cost" and geom.cost_bars:
            bar = min(geom.cost_bars, key=lambda b: abs((b.x + b.width / 2) - local_x))
            if abs((bar.x + bar.width / 2) - local_x) <= max(18.0, bar.width):
                lines = bar.tooltip_lines
                hit_x = self._gutter + bar.x + bar.width / 2
        elif geom.metric_key == "tokens" and geom.token_bars:
            bar = min(geom.token_bars, key=lambda b: abs((b.x + b.width / 2) - local_x))
            if abs((bar.x + bar.width / 2) - local_x) <= max(18.0, bar.width):
                lines = bar.tooltip_lines
                hit_x = self._gutter + bar.x + bar.width / 2
        elif geom.metric_key == "cache_rate" and geom.rate_points:
            pt = min(geom.rate_points, key=lambda p: abs(p.x - local_x))
            if abs(pt.x - local_x) <= 22.0 * self.scale:
                lines = pt.tooltip_lines
                hit_x = self._gutter + pt.x

        self.delete("crosshair")
        if not lines or hit_x is None:
            self.hide_tooltip()
            return
        self.create_line(
            hit_x, 0, hit_x, geom.plot_height * self.scale,
            fill=self.colors["muted"], dash=(2, 2), tags="crosshair",
        )
        self._show_tooltip(event.x_root, event.y_root, lines)

    def _show_tooltip(self, rx: int, ry: int, lines: tuple[str, ...]) -> None:
        c = self.colors
        if self._tooltip is None or not self._tooltip.winfo_exists():
            win = tk.Toplevel(self)
            win.withdraw()
            win.overrideredirect(True)
            hide_from_taskbar(win)
            win.attributes("-topmost", True)
            holder = tk.Frame(win, bg=c["card"], padx=round(8 * self.scale), pady=round(6 * self.scale),
                              highlightthickness=1, highlightbackground=c.get("border_subtle", c["border"]))
            holder.pack()
            self._tooltip = win
            self._tooltip_holder = holder
            self._tooltip_labels = []
        assert self._tooltip_holder is not None
        self._tooltip_holder.configure(bg=c["card"], highlightbackground=c.get("border_subtle", c["border"]))
        while len(self._tooltip_labels) < len(lines):
            lbl = tk.Label(self._tooltip_holder, font=self.caption_font, bg=c["card"], fg=c["text"], anchor="w")
            lbl.pack(anchor="w")
            self._tooltip_labels.append(lbl)
        for idx, lbl in enumerate(self._tooltip_labels):
            if idx < len(lines):
                lbl.configure(text=lines[idx], bg=c["card"], fg=c["text"] if idx == 0 else c["muted"])
                lbl.pack(anchor="w")
            else:
                lbl.pack_forget()
        self._tooltip.geometry(f"+{rx + 12}+{ry - 18}")
        self._tooltip.deiconify()

    def hide_tooltip(self) -> None:
        self.delete("crosshair")
        if self._tooltip is not None:
            try:
                self._tooltip.destroy()
            except tk.TclError:
                pass
            self._tooltip = None
            self._tooltip_holder = None
            self._tooltip_labels.clear()


class CopyPillButton(ttk.Button):
    """Button that copies text to the clipboard and shows brief confirmation."""

    def __init__(self, master: tk.Misc, title: str, copy_text: str, **kwargs) -> None:
        self._base_title = title
        self._copy_text = copy_text
        self._revert_after: str | None = None
        super().__init__(master, text=title, style="Secondary.TButton", command=self._copy, **kwargs)
        self.bind("<Destroy>", self._on_destroy, add=True)

    def configure_copy(self, title: str, copy_text: str) -> None:
        self._base_title = title
        self._copy_text = copy_text
        if self._revert_after is None:
            self.configure(text=title)

    def _copy(self) -> None:
        if not self._copy_text:
            return
        try:
            self.clipboard_clear()
            self.clipboard_append(self._copy_text)
        except tk.TclError:
            return
        self.configure(text="✓ 已复制")
        if self._revert_after is not None:
            try:
                self.after_cancel(self._revert_after)
            except tk.TclError:
                pass
        self._revert_after = self.after(1500, self._revert)

    def _revert(self) -> None:
        self._revert_after = None
        try:
            if self.winfo_exists():
                self.configure(text=self._base_title)
        except tk.TclError:
            pass

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self and self._revert_after is not None:
            try:
                self.after_cancel(self._revert_after)
            except tk.TclError:
                pass
            self._revert_after = None


def _draw_rounded_rect(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    radius: float,
    *,
    fill: str,
    outline: str,
) -> None:
    r = max(0.0, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))
    points = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    canvas.create_polygon(points, smooth=True, fill=fill, outline=outline)
