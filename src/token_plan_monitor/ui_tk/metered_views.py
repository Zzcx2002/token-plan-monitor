"""Reusable Windows Tk Canvas/ttk widgets for pay-as-you-go (metered) views."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Callable, Mapping, Sequence
from tkinter import ttk
from typing import Any

from PIL import Image, ImageDraw, ImageTk

from ..metered.models import ModelCostSummary
from ..metered.presentation import format_money
from . import motion as motion_tk
from .metered_chart_view import MeteredChartCanvas
from .tk_surfaces import mix_color, pill_photo
from .win32_display import dpi_scale, work_area_for_point
from .win32_effects import hide_from_taskbar

__all__ = ["CopyPillButton", "MeteredChartCanvas", "SegmentedPill", "StackedBreakdownBar"]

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
        self._font_normal = tkfont.Font(root=master, family=font_family, size=9, weight="normal")
        self._hover_idx: int | None = None
        self._pressed_idx: int | None = None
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
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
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

    def _on_press(self, event: tk.Event) -> str:
        w = max(1, self.winfo_width() or round(self._logical_size[0] * self.scale))
        idx = 0 if event.x < w / 2 else 1
        self.focus_set()
        if self._pressed_idx != idx:
            self._pressed_idx = idx
            self._draw()
        return "break"

    def _on_release(self, event: tk.Event) -> str:
        was_pressed = self._pressed_idx
        self._pressed_idx = None
        w = max(1, self.winfo_width() or round(self._logical_size[0] * self.scale))
        h = max(1, self.winfo_height() or round(self._logical_size[1] * self.scale))
        if was_pressed is not None and 0 <= event.x <= w and 0 <= event.y <= h:
            idx = 0 if event.x < w / 2 else 1
            if idx != self.selected:
                self.selected = idx
                if self.on_select is not None:
                    self.on_select(idx)
                if self.winfo_exists():
                    self._animator.animate_to(float(idx))
                    self._draw()
                    return "break"
        self._draw()
        return "break"

    def _on_motion(self, event: tk.Event) -> None:
        w = max(1, self.winfo_width() or round(self._logical_size[0] * self.scale))
        idx = 0 if event.x < w / 2 else 1
        if idx != self._hover_idx:
            self._hover_idx = idx
            self._draw()

    def _on_leave(self, _event: tk.Event) -> None:
        if self._hover_idx is not None or self._pressed_idx is not None:
            self._hover_idx = None
            self._pressed_idx = None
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
        thumb_fill = (
            mix_color(c["card"], c["pressed"], 0.35)
            if self._pressed_idx == self.selected
            else c["card"]
        )
        thumb_key = (thumb_w, thumb_h, thumb_fill, None)
        if thumb_key != self._thumb_cache_key or self._thumb_photo is None:
            self._thumb_photo = pill_photo(thumb_w, thumb_h, fill=thumb_fill, outline=None, background=None, master=self)
            self._thumb_cache_key = thumb_key

        if self._trough_item is None or self._thumb_item is None or len(self._label_items) != len(self.labels):
            self.delete("all")
            self._trough_item = self.create_image(0, 0, image=self._trough_photo, anchor="nw")
            self._thumb_item = self.create_image(sx1, pad, image=self._thumb_photo, anchor="nw")
            self._label_items = []
            for idx, text in enumerate(self.labels):
                cx = pad + (idx + 0.5) * seg_w
                is_sel = idx == self.selected
                is_prs = idx == self._pressed_idx
                fg = c["text"] if (is_sel or idx == self._hover_idx or is_prs) else c["muted"]
                font = self._font if is_sel else self._font_normal
                self._label_items.append(
                    self.create_text(cx, h / 2 + (1 if is_prs else 0), text=text, font=font, fill=fg, anchor="center")
                )
            return

        self.itemconfigure(self._trough_item, image=self._trough_photo)
        self.itemconfigure(self._thumb_item, image=self._thumb_photo)
        self.coords(self._thumb_item, sx1, pad)
        for idx, item_id in enumerate(self._label_items):
            cx = pad + (idx + 0.5) * seg_w
            is_sel = idx == self.selected
            is_prs = idx == self._pressed_idx
            fg = c["text"] if (is_sel or idx == self._hover_idx or is_prs) else c["muted"]
            font = self._font if is_sel else self._font_normal
            self.coords(item_id, cx, h / 2 + (1 if is_prs else 0))
            self.itemconfigure(item_id, fill=fg, font=font)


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
        self._configure_after: str | None = None
        super().__init__(
            master,
            height=round(height * self.scale),
            bg=colors.get("well_inset", colors["card"]),
            highlightthickness=0,
            borderwidth=0,
        )
        self.bind("<Configure>", self._schedule_configure_draw)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", lambda _e: self.hide_tooltip())
        self.bind("<Destroy>", self._on_destroy)

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            if self._configure_after is not None:
                try:
                    self.after_cancel(self._configure_after)
                except tk.TclError:
                    pass
                self._configure_after = None
            self.hide_tooltip()

    def _schedule_configure_draw(self, _event: tk.Event) -> None:
        if self._configure_after is not None:
            try:
                self.after_cancel(self._configure_after)
            except tk.TclError:
                pass
        self._configure_after = self.after(16, self._flush_configure_draw)

    def _flush_configure_draw(self) -> None:
        self._configure_after = None
        if self.winfo_exists():
            self._draw()

    def set_rows(self, rows: Sequence[ModelCostSummary]) -> None:
        self._rows = tuple(rows)
        self._draw()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
        self.hide_tooltip()
        self.configure(bg=colors.get("well_inset", colors["card"]))
        self._draw()

    def _draw(self) -> None:
        c, s = self.colors, self.scale
        raw_w = self.winfo_width()
        w = max(40, raw_w if raw_w > 1 else round(240 * s))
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
        self._tooltip.update_idletasks()
        tw = max(1, self._tooltip.winfo_reqwidth())
        th = max(1, self._tooltip.winfo_reqheight())
        (left, top, right, bottom), _ = work_area_for_point(self, rx, ry)
        margin = round(6 * self.scale)
        tx = max(left + margin, min(right - tw - margin, rx + round(10 * self.scale)))
        ty = max(top + margin, min(bottom - th - margin, ry - th - round(6 * self.scale)))
        self._tooltip.geometry(f"+{tx}+{ty}")
        self._tooltip.deiconify()

    def hide_tooltip(self) -> None:
        if self._tooltip is not None:
            try:
                self._tooltip.destroy()
            except tk.TclError:
                pass
            self._tooltip = None
            self._tooltip_label = None


class CopyPillButton(ttk.Button):
    """Button that copies text to the clipboard and shows brief confirmation."""

    def __init__(
        self,
        master: tk.Misc,
        title: str,
        copy_text: str,
        *,
        style: str = "CardSecondary.TButton",
        on_copied: Callable[[], None] | None = None,
        **kwargs,
    ) -> None:
        self._base_title = title
        self._copy_text = copy_text
        self._base_style = style
        self._on_copied = on_copied
        self._revert_after: str | None = None
        super().__init__(master, text=title, style=style, command=self._copy, **kwargs)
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
        confirm_style = (
            "CardPrimary.TButton" if "Card" in self._base_style else "Primary.TButton"
        )
        self.configure(text="✓ 已复制", style=confirm_style)
        if self._on_copied is not None:
            self._on_copied()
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
                self.configure(text=self._base_title, style=self._base_style)
        except tk.TclError:
            pass

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self and self._revert_after is not None:
            try:
                self.after_cancel(self._revert_after)
            except tk.TclError:
                pass
            self._revert_after = None
