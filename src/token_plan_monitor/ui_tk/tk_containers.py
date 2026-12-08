"""Segmented bar, tooltip, and scrollable body Canvas containers for Windows Tk."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
import weakref
from collections.abc import Callable, Mapping, Sequence
from tkinter import ttk
from typing import Any

from PIL import ImageTk

from . import motion as motion_tk
from .tk_scrollbar import FluentScrollbar
from .tk_surfaces import mix_color, pill_photo
from .win32_display import dpi_scale, hide_from_taskbar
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
            if self._variable is not None and self._variable.get() != key:
                self._variable.set(key)
            if self.on_select is not None:
                self.on_select(key)
            if self.winfo_exists():
                self._animator.animate_to(float(idx))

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
        thumb_key = (thumb_w, thumb_h, thumb_fill, None, thumb_r)
        if thumb_key != self._thumb_cache_key or self._thumb_photo is None:
            cached = self._thumb_photos.get(thumb_key)
            if cached is None:
                if len(self._thumb_photos) >= 32:
                    self._thumb_photos.clear()
                cached = pill_photo(
                    thumb_w, thumb_h, fill=thumb_fill, outline=None, background=None, radius=thumb_r, master=self,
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
        tx = self.widget.winfo_rootx()
        ty = self.widget.winfo_rooty() + self.widget.winfo_height() + round(6 * s)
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


class ScrollableBody(tk.Frame):
    """Only the body scrolls; window actions are packed separately."""

    def __init__(self, master: tk.Misc, colors: Mapping[str, str]):
        super().__init__(master, bg=colors["surface"])
        self.canvas = tk.Canvas(
            self,
            bg=colors["surface"],
            highlightthickness=0,
            height=1,
            yscrollincrement=1,
        )
        self.bar = FluentScrollbar(
            self,
            colors,
            command=self.canvas.yview,
            bg_key="surface",
            overlay=True,
        )
        self.canvas.pack(side="left", fill="both", expand=True)
        self.content = ttk.Frame(self.canvas, padding=round(16 * dpi_scale(master)))
        self.item = self.canvas.create_window(0, 0, window=self.content, anchor="nw")
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.canvas.bind("<Configure>", self._resize)
        self.content.bind("<Configure>", self._content_changed)
        self._wrap_pending = None
        self._wrapping = False
        self._wheel_accum = 0.0
        self._tree_wheel_accum: dict[int, float] = {}
        self._bound: weakref.WeakSet[tk.Misc] = weakref.WeakSet()
        self.bar.bind("<MouseWheel>", self._wheel, add=True)
        self._bound.add(self.bar)
        self.content.bind("<Configure>", self._wrap_labels, add=True)
        self.bind("<Destroy>", self._cancel_wrap, add=True)

    def _cancel_wrap(self, event: tk.Event) -> None:
        if event.widget == self:
            if self._wrap_pending is not None:
                try:
                    self.after_cancel(self._wrap_pending)
                except tk.TclError:
                    pass
                self._wrap_pending = None
            self._tree_wheel_accum.clear()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.configure(bg=colors["surface"])
        self.canvas.configure(bg=colors["surface"])
        self.bar.set_theme(colors)

    def flush_wrap(self) -> None:
        if self._wrap_pending is not None:
            try:
                self.after_cancel(self._wrap_pending)
            except tk.TclError:
                pass
            self._wrap_pending = None
        self._apply_wrap()
        self._bind_children()

    def _wrap_labels(self, event: tk.Event) -> None:
        if not self._wrapping and self._wrap_pending is None:
            self._wrap_pending = self.after_idle(self._apply_wrap)

    def _apply_wrap(self) -> None:
        self._wrap_pending = None
        if self._wrapping or not self.winfo_exists():
            return
        self._wrapping = True
        try:
            try:
                self.update_idletasks()
            except tk.TclError:
                return
            if not self.winfo_exists():
                return
            scale = dpi_scale(self)

            def _hpad(widget: tk.Misc, manager: str) -> int:
                try:
                    info = widget.pack_info() if manager == "pack" else widget.grid_info()
                    raw = info.get("padx", 0)
                    if isinstance(raw, (tuple, list)):
                        return sum(int(v) for v in raw[:2])
                    if isinstance(raw, str) and " " in raw:
                        return sum(int(v) for v in raw.split()[:2])
                    return 2 * int(raw or 0)
                except (tk.TclError, TypeError, ValueError):
                    return 0

            changed = False

            def visit(parent: tk.Misc) -> None:
                nonlocal changed
                for child in parent.winfo_children():
                    if not child.winfo_manager():
                        continue
                    if (
                        isinstance(child, (tk.Label, ttk.Label))
                        and getattr(child, "_wrap_to_parent", True)
                        and float(child.cget("wraplength") or 0) > 0
                    ):
                        master_w = child.master.winfo_width()
                        if master_w < 100:
                            continue
                        inset = 64 if child.master == self.content else 24
                        available = max(40, master_w - round(inset * scale))
                        grid_info = child.grid_info()
                        allocated = child.winfo_width()
                        sticky = str(grid_info.get("sticky", ""))
                        if allocated > 1 and "e" in sticky and "w" in sticky:
                            available = min(available, allocated)
                        else:
                            managed = [w for w in child.master.winfo_children() if w.winfo_manager()]
                            if len(managed) > 1:
                                mgr = child.winfo_manager()
                                row_siblings: list[tk.Misc] = []
                                side_by_side = False
                                if mgr == "pack":
                                    if str(child.pack_info().get("side", "top")) in ("left", "right"):
                                        row_siblings = [
                                            w for w in managed
                                            if w is not child
                                            and w.winfo_manager() == "pack"
                                            and str(w.pack_info().get("side", "top")) in ("left", "right")
                                        ]
                                        side_by_side = bool(row_siblings)
                                elif mgr == "grid":
                                    row = grid_info.get("row")
                                    row_siblings = [
                                        w for w in managed
                                        if w is not child
                                        and w.winfo_manager() == "grid"
                                        and w.grid_info().get("row") == row
                                    ]
                                    side_by_side = bool(row_siblings)
                                if side_by_side:
                                    sib_w = sum(
                                        max(w.winfo_width(), w.winfo_reqwidth()) + _hpad(w, mgr)
                                        for w in row_siblings
                                    ) + _hpad(child, mgr)
                                    row_room = max(40, master_w - sib_w - round(4 * scale))
                                    available = min(available, row_room)
                        if int(float(child.cget("wraplength"))) != available:
                            child.configure(wraplength=available)
                            changed = True
                    visit(child)

            visit(self.content)
            if changed and self.winfo_exists():
                try:
                    self.update_idletasks()
                    self.canvas.configure(scrollregion=self.canvas.bbox("all"))
                    self._update_scrollbar()
                except tk.TclError:
                    pass
        finally:
            self._wrapping = False

    def _resize(self, event: tk.Event) -> None:
        self.canvas.itemconfigure(self.item, width=event.width)
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self._update_scrollbar()
        self._wrap_labels(event)

    def _show_overlay_bar(self) -> None:
        if self.bar.winfo_manager() != "place":
            self.bar.place(
                relx=1.0,
                rely=0.0,
                relheight=1.0,
                anchor="ne",
                width=self.bar.track_width,
            )
        tk.Misc.tkraise(self.bar)

    def _update_scrollbar(self) -> None:
        ch = self.canvas.winfo_height()
        if ch <= 2 or not self.winfo_viewable():
            return
        need = self.content.winfo_reqheight() > ch
        if need:
            self._show_overlay_bar()
        else:
            if self.bar.winfo_manager():
                self.bar.place_forget()
            self.canvas.yview_moveto(0)

    def _bind_children(self) -> None:
        def visit(widget: tk.Misc) -> None:
            if (
                widget is not self
                and widget is not self.canvas
                and widget is not self.content
                and widget is not self.bar
                and getattr(widget, "_scroll_target", None) is None
                and not widget.winfo_manager()
            ):
                return
            if widget not in self._bound:
                widget.bind("<MouseWheel>", self._wheel, add=True)
                widget.bind("<FocusIn>", self._reveal_focus, add=True)
                self._bound.add(widget)
            for child in widget.winfo_children():
                visit(child)
        visit(self)

    def _content_changed(self, event: tk.Event) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self._update_scrollbar()
        self._bind_children()

    def _reveal_focus(self, event: tk.Event) -> None:
        if self.content.winfo_height() <= self.canvas.winfo_height():
            return
        y = event.widget.winfo_rooty() - self.canvas.winfo_rooty()
        bottom = y + event.widget.winfo_height()
        visible = self.canvas.winfo_height()
        start = self.canvas.canvasy(0)
        if y < 0:
            self.canvas.yview_moveto(max(0, (start + y - 12) / self.content.winfo_height()))
        elif bottom > visible:
            self.canvas.yview_moveto((start + bottom - visible + 12) / self.content.winfo_height())

    def _scroll_canvas_pixels(self, delta: int) -> bool:
        if self.content.winfo_reqheight() <= self.canvas.winfo_height():
            self._wheel_accum = 0.0
            return False
        step = -(delta / 120.0) * (42.0 * dpi_scale(self))
        if step * self._wheel_accum < 0:
            self._wheel_accum = 0.0
        self._wheel_accum += step
        pixels = int(self._wheel_accum)
        if pixels != 0:
            self._wheel_accum -= pixels
            first, last = self.canvas.yview()
            if (pixels < 0 and first <= 0.0001) or (pixels > 0 and last >= 0.9999):
                self._wheel_accum = 0.0
            else:
                self.canvas.yview_scroll(pixels, "units")
                self.bar.wake()
        return True

    def _consume_tree_wheel_steps(self, tree: ttk.Treeview, delta: int) -> int:
        key = id(tree)
        prev = self._tree_wheel_accum.get(key, 0.0)
        if prev * delta < 0:
            prev = 0.0
        accum = prev + float(delta)
        notches = int(accum / 120.0)
        if notches != 0:
            accum -= notches * 120.0
            steps = -notches
        elif abs(delta) >= 60:
            accum = 0.0
            steps = -1 if delta > 0 else 1
        else:
            steps = 0
        if accum == 0.0:
            self._tree_wheel_accum.pop(key, None)
        else:
            self._tree_wheel_accum[key] = accum
        return steps

    def _wheel(self, event: tk.Event) -> str | None:
        widget: tk.Misc | None = getattr(event, "widget", None)
        delta = int(getattr(event, "delta", 0) or 0)
        if delta == 0:
            return None

        if isinstance(widget, ttk.Combobox):
            self._scroll_canvas_pixels(delta)
            return "break"

        target = getattr(widget, "_scroll_target", None)
        cur = target if isinstance(target, tk.Misc) else widget
        while cur is not None and cur is not self.content and cur is not self:
            if isinstance(cur, ttk.Treeview):
                first, last = cur.yview()
                can_up = delta > 0 and first > 0.0001
                can_down = delta < 0 and last < 0.9999
                if can_up or can_down:
                    steps = self._consume_tree_wheel_steps(cur, delta)
                    if steps != 0:
                        cur.yview_scroll(steps, "units")
                        sb = getattr(cur, "_fluent_scrollbar", None)
                        if sb is not None and hasattr(sb, "wake"):
                            sb.wake()
                    return "break"
                self._tree_wheel_accum.pop(id(cur), None)
                break
            cur = getattr(cur, "master", None)

        if self._scroll_canvas_pixels(delta):
            return "break"
        return None

    def fit(self, max_height: int) -> int:
        self.update_idletasks()
        desired = self.content.winfo_reqheight()
        height = min(desired, max_height)
        if desired > height:
            self._show_overlay_bar()
        else:
            if self.bar.winfo_manager():
                self.bar.place_forget()
            self.canvas.yview_moveto(0)
        self.canvas.configure(height=max(1, height))
        return height
