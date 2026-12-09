"""Segmented bar and tooltip controls for Windows Tk."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from PIL import ImageTk

from . import motion as motion_tk
from .tk_surfaces import mix_color, pill_photo
from .win32_display import dpi_scale, hide_from_taskbar, work_area_for_point
from .win32_effects import apply_window_effects, set_rounded_region


class SegmentedBar(tk.Canvas):
    """macOS-style segmented pill control with sliding thumb and keyboard nav."""

    def __init__(
        self,
        master: tk.Misc,
        colors: Mapping[str, str],
        font_family: str,
        items: Sequence[tuple[str, str]],
        *,
        selected_key: str | None = None,
        on_select: Callable[[str], None] | None = None,
        variant: str = "compact",
        bg_key: str = "surface",
        variable: tk.StringVar | None = None,
        width: int | None = None,
        proportional: bool = False,
    ) -> None:
        self.scale = dpi_scale(master)
        self.colors = colors
        self.font_family = font_family
        self.items = tuple(items)
        self.on_select = on_select
        self._variant = variant
        self._bg_key = bg_key
        self._variable = variable
        self._proportional = bool(proportional)
        self._logical_height = 32 if variant == "nav" else 28
        font_size = 10 if variant == "nav" else 9
        self._font = tkfont.Font(root=master, family=font_family, size=font_size, weight="bold")
        self._font_normal = tkfont.Font(root=master, family=font_family, size=font_size, weight="normal")
        self._hover_idx: int | None = None
        self._pressed_idx: int | None = None
        self._trough_photo: ImageTk.PhotoImage | None = None
        self._thumb_photo: ImageTk.PhotoImage | None = None
        self._thumb_photos: dict[tuple[Any, ...], ImageTk.PhotoImage] = {}
        self._trough_cache_key: tuple[Any, ...] | None = None
        self._thumb_cache_key: tuple[Any, ...] | None = None
        self._trough_item: int | None = None
        self._thumb_item: int | None = None
        self._label_items: list[int] = []
        self._segments: list[tuple[str, float, float]] = []
        self._seg_bounds: list[tuple[float, float]] = []

        keys = [k for k, _ in self.items]
        init_key = selected_key if selected_key in keys else (variable.get() if variable and variable.get() in keys else (keys[0] if keys else ""))
        self._selected_idx = keys.index(init_key) if init_key in keys else 0

        pad = round(3 * self.scale)
        pad_x = 14 if variant == "nav" else 11
        min_seg = round((54 if variant == "compact" else 68) * self.scale)
        if self._proportional and self.items:
            raw_widths = [
                max(min_seg, self._font.measure(lbl) + round(2 * pad_x * self.scale))
                for _, lbl in self.items
            ]
            total_w = round(width * self.scale) if width is not None else (sum(raw_widths) + 2 * pad)
            inner_w = max(1.0, float(total_w - 2 * pad))
            raw_sum = max(1.0, float(sum(raw_widths)))
            cur_x = float(pad)
            for idx, rw in enumerate(raw_widths):
                nxt_x = float(total_w - pad) if idx == len(raw_widths) - 1 else cur_x + inner_w * (rw / raw_sum)
                self._seg_bounds.append((cur_x, nxt_x))
                cur_x = nxt_x
        else:
            max_label = max((self._font.measure(lbl) for _, lbl in self.items), default=40)
            seg_w = max(min_seg, max_label + round(2 * pad_x * self.scale))
            total_w = round(width * self.scale) if width is not None else (seg_w * max(1, len(self.items)) + round(6 * self.scale))
        total_h = round(self._logical_height * self.scale)
        self._total_w = total_w
        self._total_h = total_h

        super().__init__(
            master,
            width=total_w,
            height=total_h,
            bg=colors.get(bg_key, colors["surface"]),
            highlightthickness=0,
            borderwidth=0,
            takefocus=1,
            cursor="hand2",
        )
        self._thumb_pos = float(self._selected_idx)
        self._animator = motion_tk.ValueAnimator(
            self, self._on_anim_frame, duration_ms=motion_tk.DUR_FAST, easing=motion_tk.ease_enter,
            initial=self._thumb_pos,
        )
        self._trace_id: str | None = None
        if variable is not None:
            self._trace_id = variable.trace_add("write", self._on_var_write)
        self.bind("<Destroy>", self._on_destroy, add=True)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Left>", lambda _e: self._step(-1))
        self.bind("<Right>", lambda _e: self._step(1))
        self.bind("<FocusIn>", lambda _e: self._draw())
        self.bind("<FocusOut>", lambda _e: self._draw())
        self._draw()

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            self._animator.stop()
            self._thumb_photos.clear()
            if self._variable is not None and self._trace_id is not None:
                try:
                    self._variable.trace_remove("write", self._trace_id)
                except tk.TclError:
                    pass
                self._trace_id = None

    def _on_var_write(self, *_args: Any) -> None:
        if self._variable is None or not self.winfo_exists():
            return
        val = self._variable.get()
        for idx, (k, _) in enumerate(self.items):
            if k == val and idx != self._selected_idx:
                self._selected_idx = idx
                self._animator.animate_to(float(idx))
                break

    def set_selected(self, key: str, *, animate: bool = True) -> None:
        for idx, (k, _) in enumerate(self.items):
            if k == key:
                if idx != self._selected_idx:
                    self._selected_idx = idx
                    if self._variable is not None and self._variable.get() != key:
                        self._variable.set(key)
                    if animate:
                        self._animator.animate_to(float(idx))
                    else:
                        self._animator.snap(float(idx))
                return

    def invoke_key(self, key: str) -> None:
        """Programmatically select and fire callback (useful for keyboard/test parity)."""
        self.set_selected(key, animate=False)
        if self.on_select is not None:
            self.on_select(key)

    def _step(self, delta: int) -> str:
        if not self.items:
            return "break"
        nxt = max(0, min(len(self.items) - 1, self._selected_idx + delta))
        if nxt != self._selected_idx:
            self._select_index(nxt)
        return "break"

    def _select_index(self, idx: int) -> None:
        if not (0 <= idx < len(self.items)):
            return
        key = self.items[idx][0]
        if idx != self._selected_idx:
            self._selected_idx = idx
            if self.winfo_exists():
                self._animator.animate_to(float(idx))
            if self._variable is not None and self._variable.get() != key:
                self._variable.set(key)
            if self.on_select is not None:
                self.on_select(key)

    def _on_press(self, event: tk.Event) -> str:
        self.focus_set()
        for idx, (_key, x1, x2) in enumerate(self._segments):
            if x1 <= event.x <= x2:
                self._pressed_idx = idx
                self._select_index(idx)
                self._draw()
                break
        return "break"

    def _on_release(self, _event: tk.Event) -> None:
        if self._pressed_idx is not None:
            self._pressed_idx = None
            self._draw()

    def _on_click(self, event: tk.Event) -> str:
        return self._on_press(event)

    def _on_motion(self, event: tk.Event) -> None:
        hovered = None
        for idx, (_key, x1, x2) in enumerate(self._segments):
            if x1 <= event.x <= x2:
                hovered = idx
                break
        if hovered != self._hover_idx:
            self._hover_idx = hovered
            self._draw()

    def _on_leave(self, _event: tk.Event) -> None:
        if self._hover_idx is not None or self._pressed_idx is not None:
            self._hover_idx = None
            self._pressed_idx = None
            self._draw()

    def _on_anim_frame(self, pos: float) -> None:
        self._thumb_pos = pos
        self._draw()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
        self._thumb_photos.clear()
        self._trough_cache_key = None
        self._thumb_cache_key = None
        self.configure(bg=colors.get(self._bg_key, colors["surface"]))
        self._draw()

    def _draw(self) -> None:
        if not self.winfo_exists():
            return
        c, s = self.colors, self.scale
        w, h = self._total_w, self._total_h
        n = max(1, len(self.items))
        pad = round(3 * s)
        bg = c.get(self._bg_key, c["surface"])
        focused = False
        try:
            focused = str(self.focus_get()) == str(self)
        except tk.TclError:
            pass
        outline = c["focus"] if focused else None
        radius = round((10 if self._variant == "nav" else 8) * s)
        trough_fill = c.get("well_inset", c["trough"]) if self._bg_key == "card" else c["trough"]
        trough_key = (w, h, trough_fill, outline, bg, radius)
        if trough_key != self._trough_cache_key or self._trough_photo is None:
            self._trough_photo = pill_photo(
                w, h, fill=trough_fill, outline=outline, background=bg, radius=radius, master=self,
            )
            self._trough_cache_key = trough_key

        seg_w = (w - 2 * pad) / n
        if self._proportional and self._seg_bounds:
            pos = max(0.0, min(float(len(self._seg_bounds) - 1), self._thumb_pos))
            i0 = int(pos)
            i1 = min(len(self._seg_bounds) - 1, i0 + 1)
            frac = pos - i0
            x1_0, x2_0 = self._seg_bounds[i0]
            x1_1, x2_1 = self._seg_bounds[i1]
            tx = x1_0 + (x1_1 - x1_0) * frac
            thumb_w = max(8, round((x2_0 - x1_0) + ((x2_1 - x1_1) - (x2_0 - x1_0)) * frac))
        else:
            tx = pad + self._thumb_pos * seg_w
            thumb_w = max(8, round(seg_w))

        thumb_h = max(8, h - 2 * pad)
        thumb_r = max(4, radius - pad)
        thumb_fill = (
            mix_color(c["card"], c["pressed"], 0.45)
            if self._pressed_idx is not None
            else c["card"]
        )
        thumb_key = (thumb_w, thumb_h, thumb_fill, trough_fill, thumb_r)
        if thumb_key != self._thumb_cache_key or self._thumb_photo is None:
            cached = self._thumb_photos.get(thumb_key)
            if cached is None:
                if len(self._thumb_photos) >= 32:
                    self._thumb_photos.clear()
                cached = pill_photo(
                    thumb_w, thumb_h, fill=thumb_fill, outline=None, background=trough_fill, radius=thumb_r, master=self,
                )
                self._thumb_photos[thumb_key] = cached
            self._thumb_photo = cached
            self._thumb_cache_key = thumb_key

        if self._trough_item is None or self._thumb_item is None or len(self._label_items) != len(self.items):
            self.delete("all")
            self._trough_item = self.create_image(0, 0, image=self._trough_photo, anchor="nw")
            self._thumb_item = self.create_image(tx, pad, image=self._thumb_photo, anchor="nw")
            self._segments = []
            self._label_items = []
            for idx, (key, label) in enumerate(self.items):
                if self._proportional and idx < len(self._seg_bounds):
                    x1, x2 = self._seg_bounds[idx]
                else:
                    x1 = pad + idx * seg_w
                    x2 = x1 + seg_w
                self._segments.append((key, x1, x2))
                is_sel = idx == self._selected_idx
                fg = c["text"] if (is_sel or idx == self._hover_idx) else c["muted"]
                font = self._font if is_sel else self._font_normal
                self._label_items.append(
                    self.create_text((x1 + x2) / 2, h / 2, text=label, font=font, fill=fg, anchor="center")
                )
            return

        self.itemconfigure(self._trough_item, image=self._trough_photo)
        self.itemconfigure(self._thumb_item, image=self._thumb_photo)
        self.coords(self._thumb_item, tx, pad)
        for idx, item_id in enumerate(self._label_items):
            is_sel = idx == self._selected_idx
            fg = c["text"] if (is_sel or idx == self._hover_idx) else c["muted"]
            font = self._font if is_sel else self._font_normal
            self.itemconfigure(item_id, fill=fg, font=font)


class Tooltip:
    """Floating hover tooltip clamped to the active monitor work area."""

    def __init__(
        self,
        widget: tk.Misc,
        text: str,
        colors: Callable[[], Mapping[str, str]],
        *,
        font_family: str | None = None,
    ):
        self.widget, self.text, self.colors = widget, text, colors
        self.font_family = font_family
        self.window: tk.Toplevel | None = None
        self.pending: str | None = None
        widget.bind("<Enter>", self._enter, add=True)
        widget.bind("<Leave>", self.hide, add=True)
        widget.bind("<ButtonPress>", self.hide, add=True)
        widget.bind("<Destroy>", self.hide, add=True)

    def _enter(self, event: tk.Event) -> None:
        self.hide()
        self.pending = self.widget.after(450, self._show)

    def _show(self) -> None:
        self.pending = None
        try:
            if not self.widget.winfo_exists():
                return
        except tk.TclError:
            return
        s = dpi_scale(self.widget)
        family = self.font_family
        if not family:
            try:
                family = tkfont.nametofont("TkDefaultFont", root=self.widget).actual("family")
            except tk.TclError:
                family = "Segoe UI"
        c = self.colors()
        win = tk.Toplevel(self.widget)
        self.window = win
        win.withdraw()
        win.overrideredirect(True)
        hide_from_taskbar(win)
        win.attributes("-topmost", True)
        win.configure(background=c["card"])
        holder = tk.Frame(
            win,
            bg=c["card"],
            highlightbackground=c.get("border_subtle", c["border"]),
            highlightthickness=1,
            borderwidth=0,
        )
        holder.pack(fill="both", expand=True)
        tk.Label(
            holder,
            text=self.text,
            bg=c["card"],
            fg=c["text"],
            font=(family, 9),
            padx=max(6, round(10 * s)),
            pady=max(4, round(6 * s)),
        ).pack()
        win.update_idletasks()
        win_w = max(1, win.winfo_reqwidth())
        win_h = max(1, win.winfo_reqheight())
        anchor_x = self.widget.winfo_rootx()
        anchor_y = self.widget.winfo_rooty()
        (left, top, right, bottom), _ = work_area_for_point(
            self.widget,
            anchor_x + self.widget.winfo_width() // 2,
            anchor_y + self.widget.winfo_height() // 2,
        )
        margin = round(6 * s)
        tx = max(left + margin, min(right - win_w - margin, anchor_x))
        ty = anchor_y + self.widget.winfo_height() + margin
        if ty + win_h + margin > bottom:
            ty = max(top + margin, anchor_y - win_h - margin)
        offset_y = round(3 * s)
        reduced = motion_tk.prefers_reduced_motion()
        if not reduced:
            try:
                win.attributes("-alpha", 0.0)
            except tk.TclError:
                pass
        win.geometry(f"+{tx}+{ty if reduced else ty + offset_y}")
        win.deiconify()
        apply_window_effects(win, c["surface"], glass=False)
        set_rounded_region(win, round(8 * s))
        motion_tk.fade_in_overlay(
            win,
            duration_ms=motion_tk.DUR_TOOLTIP,
            offset_y=offset_y,
            target_x=tx,
            target_y=ty,
        )

    def hide(self, event: tk.Event | None = None) -> None:
        if self.pending:
            try:
                self.widget.after_cancel(self.pending)
            except tk.TclError:
                pass
            self.pending = None
        if self.window:
            motion_tk.cancel_window_fade(self.window)
            try:
                self.window.destroy()
            except tk.TclError:
                pass
            self.window = None
