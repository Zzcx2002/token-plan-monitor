"""Fluent popover dropdown list for :class:`FluentSelect`."""
from __future__ import annotations

import ctypes
import time
import tkinter as tk
from collections.abc import Mapping
from contextlib import suppress
from ctypes import wintypes as wt
from typing import TYPE_CHECKING, Any

from PIL import ImageTk

from . import motion as motion_tk
from .popup_menu import (
    _DISMISS_POLL_MS,
    _FOREGROUND_GRACE_SEC,
    FloatingMenu,
    _buttons_state,
    _focus_win32_window,
    _win32_dismiss_api,
    compute_menu_geometry,
)
from .tk_icons import checkmark_image, to_photo
from .tk_scrollbar import FluentScrollbar
from .tk_surfaces import fit_text, mix_color, pill_photo, rounded_photo
from .win32_display import hide_from_taskbar, native_handle, work_area_for_point
from .win32_effects import apply_window_effects, install_window_effects, set_rounded_region

if TYPE_CHECKING:
    from .tk_select import FluentSelect

_HOVER_STEPS = 6


class _SelectPopover:
    """Borderless, DPI-scaled Fluent dropdown list with FluentScrollbar & keyboard nav."""

    def __init__(self, trigger: FluentSelect) -> None:
        self.trigger = trigger
        self.colors: Mapping[str, str] = trigger.colors
        self.scale: float = trigger.scale
        self._values: tuple[str, ...] = trigger._values
        self._selected_idx: int = trigger._selected_idx
        self._active_idx: int | None = (
            self._selected_idx if 0 <= self._selected_idx < len(self._values) else (0 if self._values else None)
        )
        self._pressed_idx: int | None = None
        self._closed = False
        self._window: tk.Toplevel | None = None
        self._list_canvas: tk.Canvas | None = None
        self._scrollbar: FluentScrollbar | None = None
        self._hover_anim: motion_tk.ValueAnimator | None = None
        self._hover_t = 0.0
        self._hover_last_key: tuple[Any, ...] | None = None
        self._hover_item: int | None = None
        self._hover_photo: ImageTk.PhotoImage | None = None
        self._hover_cache: dict[tuple[Any, ...], ImageTk.PhotoImage] = {}
        self._images: list[ImageTk.PhotoImage] = []
        self._row_rects: list[tuple[int, int, int, int]] = []
        self._needs_scroll = False
        self._row_h = max(24, round(32 * self.scale))
        self._pad_x = max(4, round(6 * self.scale))
        self._pad_y = max(4, round(6 * self.scale))
        self._list_w = 0
        self._list_h = 0
        self._x = 0
        self._y = 0
        self._bounds = (0, 0, 0, 0)
        self._opened_above = False
        self._hwnd = 0
        self._opened_at = 0.0
        self._prev_buttons: tuple[bool, ...] = (False, False, False)
        self._initial_fg = 0
        self._had_foreground = False
        self._poll_after: str | None = None
        self._focus_after: str | None = None
        self._prev_grab: tk.Misc | None = None
        self._grab_owned = False
        self._parent_top: tk.Misc | None = None
        self._parent_pos: tuple[int, int] | None = None
        self._type_buf = ""
        self._type_at = 0.0

    def show(self) -> None:
        trig = self.trigger
        if not trig.winfo_exists() or not self._values:
            return
        type(trig).close_active(animate=False)
        FloatingMenu.close_active()

        s, c = self.scale, self.colors
        trig.update_idletasks()
        trig_x = trig.winfo_rootx()
        trig_y = trig.winfo_rooty()
        trig_w = max(1, trig.winfo_width() or trig.winfo_reqwidth())
        trig_h = max(1, trig.winfo_height() or trig.winfo_reqheight())

        area = work_area_for_point(trig, trig_x, trig_y)[0]
        avail_w = max(120, area[2] - area[0] - round(16 * s))
        avail_h = max(96, area[3] - area[1] - round(16 * s))

        max_rows = max(1, trig._max_visible_rows)
        fit_rows = max(1, (avail_h - 2 * self._pad_y) // self._row_h)
        visible_rows = min(len(self._values), max_rows, fit_rows)
        self._needs_scroll = len(self._values) > visible_rows

        sb_reserve = max(12, round(14 * s)) if self._needs_scroll else 0
        max_lbl_w = max((trig._bold_font.measure(v) for v in self._values), default=40)
        desired_w = max(trig_w, max_lbl_w + round(54 * s) + sb_reserve)
        max_popover_w = max(trig_w, min(avail_w, round(460 * s)))
        width = min(avail_w, max(trig_w, min(max_popover_w, desired_w)))
        content_h = len(self._values) * self._row_h
        view_h = visible_rows * self._row_h
        height = view_h + 2 * self._pad_y

        gap = max(2, round(4 * s))
        margin = round(8 * s)
        space_below = (area[3] - margin) - (trig_y + trig_h + gap)
        space_above = (trig_y - gap) - (area[1] + margin)
        self._opened_above = space_below < height and space_above > space_below
        x, y = compute_menu_geometry(
            trig_x,
            trig_y if self._opened_above else (trig_y + trig_h),
            width,
            height,
            area,
            align_x="left",
            align_y="above" if self._opened_above else "below",
            gap=gap,
        )

        self._x, self._y = x, y
        self._bounds = (x, y, x + width, y + height)
        self._list_w = max(1, width - 2 * self._pad_x)
        self._list_h = content_h

        self._parent_top = trig.winfo_toplevel()
        with suppress(tk.TclError):
            self._parent_pos = (self._parent_top.winfo_rootx(), self._parent_top.winfo_rooty())
        with suppress(tk.TclError):
            self._prev_grab = trig.grab_current()

        win = tk.Toplevel(self._parent_top)
        self._window = win
        type(trig)._active_popover = self
        win.withdraw()
        win.overrideredirect(True)
        hide_from_taskbar(win)
        win.attributes("-topmost", True)
        win.resizable(False, False)
        card_bg = c["card"]
        win.configure(background=card_bg)
        radius = round(10 * s)
        win._rounded_radius = radius  # type: ignore[attr-defined]

        outer = tk.Canvas(win, width=width, height=height, bg=card_bg, highlightthickness=0, borderwidth=0)
        outer.pack(fill="both", expand=True)
        bg_photo = rounded_photo(
            width,
            height,
            radius=radius + 1,
            fill=card_bg,
            outline=c["border"],
            background=c["border"],
            shadow=False,
            master=outer,
        )
        self._images.append(bg_photo)
        outer.create_image(0, 0, image=bg_photo, anchor="nw")

        list_host = tk.Frame(win, bg=card_bg, borderwidth=0, highlightthickness=0)
        list_host.place(x=self._pad_x, y=self._pad_y, width=self._list_w, height=view_h)

        list_canvas = tk.Canvas(
            list_host,
            width=self._list_w,
            height=view_h,
            bg=card_bg,
            highlightthickness=0,
            borderwidth=0,
            scrollregion=(0, 0, self._list_w, content_h),
            yscrollincrement=1,
        )
        list_canvas.pack(fill="both", expand=True)
        self._list_canvas = list_canvas

        if self._needs_scroll:
            sb = FluentScrollbar(
                list_host,
                c,
                command=list_canvas.yview,
                bg_key="card",
                overlay=True,
                auto_hide=False,
            )
            list_canvas.configure(yscrollcommand=sb.set)
            sb.place(relx=1.0, rely=0.0, relheight=1.0, anchor="ne")
            sb.tkraise()
            self._scrollbar = sb

        self._hover_anim = motion_tk.ValueAnimator(
            list_canvas,
            self._on_hover_frame,
            duration_ms=motion_tk.DUR_HOVER,
            easing=motion_tk.ease_enter,
            initial=0.0,
        )
        self._render_rows(list_canvas, sb_reserve)
        self._bind_events(win, outer, list_canvas)

        win.geometry(f"{width}x{height}+{x}+{y}")
        win.update_idletasks()
        with suppress(tk.TclError):
            win.attributes("-alpha", 0.0)
        install_window_effects(win, card_bg, radius, glass=False)
        apply_window_effects(win, card_bg, glass=False)
        set_rounded_region(win, radius, width=width, height=height)

        if self._needs_scroll and self._active_idx is not None:
            self._ensure_visible(self._active_idx)

        win.deiconify()
        win.lift()

        if self._prev_grab is not None:
            with suppress(tk.TclError):
                win.grab_set()
                self._grab_owned = True

        slide = round(5 * s) if self._opened_above else -round(5 * s)
        motion_tk.fade_in_overlay(
            win,
            duration_ms=150,
            start_alpha=0.05,
            offset_y=slide,
            target_x=x,
            target_y=y,
        )

        self._hwnd = 0
        with suppress(AttributeError, OSError, tk.TclError):
            self._hwnd = int(native_handle(win) or 0)
        if self._prev_grab is None:
            _focus_win32_window(self._hwnd)
        with suppress(tk.TclError):
            win.focus_force()

        if self._active_idx is not None:
            self._hover_t = 1.0
            self._apply_hover_pill(1.0, pressed=False)

        self._start_dismiss_watcher()

    def _render_rows(self, canvas: tk.Canvas, sb_reserve: int) -> None:
        s, c = self.scale, self.colors
        w = self._list_w
        rh = self._row_h
        rad = max(4, round(6 * s))
        pad_inner = round(10 * s)
        check_sz = max(12, round(13 * s))
        check_right = w - max(round(10 * s), sb_reserve + round(4 * s))
        accent_w = max(3, round(3 * s))
        accent_h = max(12, round(14 * s))

        for idx, label in enumerate(self._values):
            y1 = idx * rh
            y2 = y1 + rh
            cy = (y1 + y2) / 2.0
            is_sel = idx == self._selected_idx
            self._row_rects.append((0, y1, w, y2))

            if is_sel:
                sel_bg = pill_photo(
                    max(1, w),
                    max(1, rh - round(2 * s)),
                    radius=rad,
                    fill=c["info_surface"],
                    background=c["card"],
                    master=canvas,
                )
                self._images.append(sel_bg)
                canvas.create_image(0, y1 + round(1 * s), image=sel_bg, anchor="nw", tags=("sel_bg_layer",))
                bar_photo = pill_photo(
                    accent_w,
                    accent_h,
                    radius=max(1, accent_w // 2),
                    fill=c["accent"],
                    background=None,
                    master=canvas,
                )
                self._images.append(bar_photo)
                canvas.create_image(
                    round(4 * s),
                    round(cy - accent_h / 2.0),
                    image=bar_photo,
                    anchor="nw",
                    tags=("sel_accent_layer",),
                )
                chk = to_photo(checkmark_image(check_sz, c["accent"], background=None), master=canvas)
                self._images.append(chk)
                canvas.create_image(check_right, cy, image=chk, anchor="e", tags=("fg_layer",))

            text_x = pad_inner + round(3 * s)
            max_txt_w = max(16.0, check_right - check_sz - round(8 * s) - text_x)
            font = self.trigger._bold_font if is_sel else self.trigger._font
            txt = fit_text(label, font, max_txt_w)
            canvas.create_text(text_x, cy, text=txt, font=font, fill=c["text"], anchor="w", tags=("fg_layer",))

        with suppress(tk.TclError):
            canvas.tag_raise("sel_bg_layer")
        with suppress(tk.TclError):
            canvas.tag_raise("sel_accent_layer")
        canvas.tag_raise("fg_layer")

    def _bind_events(self, win: tk.Toplevel, outer: tk.Canvas, list_canvas: tk.Canvas) -> None:
        list_canvas.bind("<Motion>", self._on_motion)
        list_canvas.bind("<Leave>", self._on_leave)
        list_canvas.bind("<ButtonPress-1>", self._on_press)
        list_canvas.bind("<B1-Motion>", self._on_press_motion)
        list_canvas.bind("<ButtonRelease-1>", self._on_release)
        outer.bind("<ButtonPress-1>", self._on_outer_press)

        for target in (win, list_canvas):
            target.bind("<MouseWheel>", self._on_wheel)
            target.bind("<Escape>", self._on_escape)
            target.bind("<Tab>", self._on_tab)
            target.bind("<Up>", lambda _e: self._step(-1))
            target.bind("<Down>", lambda _e: self._step(1))
            target.bind("<Home>", lambda _e: self._jump(0))
            target.bind("<End>", lambda _e: self._jump(len(self._values) - 1))
            target.bind("<Prior>", lambda _e: self._step(-self.trigger._max_visible_rows))
            target.bind("<Next>", lambda _e: self._step(self.trigger._max_visible_rows))
            for key in ("<Return>", "<KP_Enter>", "<space>"):
                target.bind(key, self._on_return)
            target.bind("<KeyPress>", self._on_keypress)

        win.bind("<FocusOut>", self._on_focus_out)
        win.bind("<Destroy>", self._on_destroy)

    def _row_at_y(self, canvas_y: float) -> int | None:
        if not self._values:
            return None
        idx = int(canvas_y // self._row_h)
        if 0 <= idx < len(self._values):
            return idx
        return None

    def _on_motion(self, event: tk.Event) -> None:
        if self._list_canvas is None:
            return
        cy = self._list_canvas.canvasy(event.y)
        self._set_active(self._row_at_y(cy), animate=True)

    def _on_leave(self, _event: tk.Event) -> None:
        self._pressed_idx = None

    def _on_outer_press(self, event: tk.Event) -> str:
        # In modal grab mode, clicks outside popover bounds dismiss the popover.
        if self._grab_owned:
            x1, y1, x2, y2 = self._bounds
            if not (x1 <= event.x_root < x2 and y1 <= event.y_root < y2):
                self.close(animate=True, restore_focus=True, from_outside_dismiss=True)
        return "break"

    def _on_press(self, event: tk.Event) -> str:
        if self._list_canvas is None:
            return "break"
        if self._grab_owned:
            x1, y1, x2, y2 = self._bounds
            if not (x1 <= event.x_root < x2 and y1 <= event.y_root < y2):
                self.close(animate=True, restore_focus=True, from_outside_dismiss=True)
                return "break"
        cy = self._list_canvas.canvasy(event.y)
        idx = self._row_at_y(cy)
        if idx is None:
            self._pressed_idx = None
            return "break"
        self._pressed_idx = idx
        self._set_active(idx, animate=False)
        self._hover_t = 1.0
        self._apply_hover_pill(1.0, pressed=True)
        return "break"

    def _on_press_motion(self, event: tk.Event) -> None:
        if self._pressed_idx is None or self._list_canvas is None:
            return
        cy = self._list_canvas.canvasy(event.y)
        idx = self._row_at_y(cy)
        if idx == self._pressed_idx:
            self._apply_hover_pill(1.0, pressed=True)
        else:
            self._set_active(idx, animate=False)

    def _on_release(self, event: tk.Event) -> str:
        pressed = self._pressed_idx
        self._pressed_idx = None
        if pressed is None or self._list_canvas is None:
            return "break"
        cy = self._list_canvas.canvasy(event.y)
        idx = self._row_at_y(cy)
        if idx == pressed:
            self._commit(idx)
            return "break"
        self._set_active(idx, animate=False)
        return "break"

    def _on_wheel(self, event: tk.Event) -> str:
        if self._needs_scroll and self._list_canvas is not None:
            delta = int(getattr(event, "delta", 0) or 0)
            if delta != 0:
                step = -round(delta / 120.0 * self._row_h)
                if step == 0:
                    step = -1 if delta > 0 else 1
                self._list_canvas.yview_scroll(step, "units")
                if self._scrollbar is not None:
                    self._scrollbar.wake()
        return "break"

    def _on_escape(self, _event: tk.Event) -> str:
        self.close(animate=True, restore_focus=True)
        return "break"

    def _on_tab(self, _event: tk.Event) -> str:
        self.close(animate=False, restore_focus=True)
        return "break"

    def _on_return(self, _event: tk.Event) -> str:
        if self._active_idx is not None:
            self._commit(self._active_idx)
        else:
            self.close(animate=True, restore_focus=True)
        return "break"

    def _on_keypress(self, event: tk.Event) -> str | None:
        ch = getattr(event, "char", "") or ""
        if not ch or not ch.isprintable() or ch.isspace():
            return None
        now = time.monotonic()
        if now - self._type_at > 0.7:
            self._type_buf = ""
        self._type_at = now
        self._type_buf += ch.lower()
        n = len(self._values)
        start = (self._active_idx + 1) % n if self._active_idx is not None else 0
        for offset in range(n):
            idx = (start + offset) % n
            if self._values[idx].lower().startswith(self._type_buf):
                self._jump(idx)
                return "break"
        if len(self._type_buf) > 1:
            self._type_buf = ch.lower()
            for offset in range(n):
                idx = (start + offset) % n
                if self._values[idx].lower().startswith(self._type_buf):
                    self._jump(idx)
                    return "break"
        return None

    def _step(self, delta: int) -> str:
        if not self._values:
            return "break"
        if self._active_idx is None:
            nxt = 0 if delta > 0 else len(self._values) - 1
        else:
            nxt = max(0, min(len(self._values) - 1, self._active_idx + delta))
        self._jump(nxt)
        return "break"

    def _jump(self, idx: int) -> str:
        if not self._values:
            return "break"
        clamped = max(0, min(len(self._values) - 1, idx))
        self._set_active(clamped, animate=False)
        self._ensure_visible(clamped)
        return "break"

    def _ensure_visible(self, idx: int) -> None:
        if not self._needs_scroll or self._list_canvas is None or self._list_h <= 0:
            return
        y1 = idx * self._row_h
        y2 = y1 + self._row_h
        top_frac, bot_frac = self._list_canvas.yview()
        view_top = top_frac * self._list_h
        view_bot = bot_frac * self._list_h
        view_h = max(1.0, view_bot - view_top)
        if y1 < view_top:
            self._list_canvas.yview_moveto(max(0.0, y1 / self._list_h))
        elif y2 > view_bot:
            self._list_canvas.yview_moveto(max(0.0, (y2 - view_h) / self._list_h))
        if self._scrollbar is not None:
            self._scrollbar.wake()

    def _set_active(self, idx: int | None, *, animate: bool) -> None:
        if idx == self._active_idx:
            return
        self._active_idx = idx
        self._hover_last_key = None
        if self._hover_anim is not None:
            self._hover_anim.stop()
        if idx is None or self._list_canvas is None or self._closed:
            if self._hover_item is not None and self._list_canvas is not None:
                with suppress(tk.TclError):
                    self._list_canvas.itemconfigure(self._hover_item, state="hidden")
            self._hover_t = 0.0
            return
        if animate and self._hover_anim is not None and not motion_tk.prefers_reduced_motion():
            self._hover_anim.current = self._hover_anim.target = 0.25
            self._hover_anim.animate_to(1.0, duration_ms=motion_tk.DUR_HOVER)
        else:
            self._hover_t = 1.0
            self._apply_hover_pill(1.0, pressed=(self._pressed_idx == idx))

    def _on_hover_frame(self, value: float) -> None:
        q = round(max(0.0, min(1.0, float(value))) * _HOVER_STEPS) / float(_HOVER_STEPS)
        self._hover_t = q
        self._apply_hover_pill(q, pressed=(self._pressed_idx is not None and self._pressed_idx == self._active_idx))

    def _apply_hover_pill(self, t: float, *, pressed: bool) -> None:
        canvas = self._list_canvas
        if canvas is None or self._closed or self._active_idx is None:
            return
        if not (0 <= self._active_idx < len(self._row_rects)):
            return
        q = round(max(0.0, min(1.0, float(t))) * _HOVER_STEPS) / float(_HOVER_STEPS)
        is_sel = self._active_idx == self._selected_idx
        key = (self._active_idx, q, bool(pressed), is_sel)
        if key == self._hover_last_key:
            return
        self._hover_last_key = key

        c, s = self.colors, self.scale
        rx1, ry1, rx2, ry2 = self._row_rects[self._active_idx]
        base = c["info_surface"] if is_sel else c["card"]
        target = mix_color(c["info_surface"], c["hover"], 0.65) if is_sel else c["hover"]
        fill = mix_color(base, target, q)
        if pressed:
            fill = mix_color(fill, c["pressed"], 0.55)
        w = max(1, rx2 - rx1)
        h = max(1, ry2 - ry1 - round(2 * s))
        rad = max(4, round(6 * s))
        ckey = (w, h, fill, rad)
        photo = self._hover_cache.get(ckey)
        if photo is None:
            if len(self._hover_cache) >= 32:
                self._hover_cache.clear()
            photo = pill_photo(w, h, radius=rad, fill=fill, background=None, master=canvas)
            self._hover_cache[ckey] = photo
        self._hover_photo = photo
        with suppress(tk.TclError):
            if self._hover_item is None:
                self._hover_item = canvas.create_image(rx1, ry1 + round(1 * s), image=photo, anchor="nw", tags=("hover_layer",))
            else:
                canvas.coords(self._hover_item, rx1, ry1 + round(1 * s))
                canvas.itemconfigure(self._hover_item, image=photo, state="normal")
            canvas.tag_lower("hover_layer", "fg_layer")
            with suppress(tk.TclError):
                canvas.tag_raise("hover_layer", "sel_bg_layer")
            with suppress(tk.TclError):
                canvas.tag_raise("sel_accent_layer", "hover_layer")

    def _commit(self, idx: int) -> None:
        trig = self.trigger
        trig._apply_selection(idx)
        self.close(animate=True, restore_focus=True)
        if trig.winfo_exists():
            with suppress(tk.TclError):
                trig.event_generate("<<ComboboxSelected>>")

    def _on_focus_out(self, _event: tk.Event) -> None:
        if not self._closed and not self._grab_owned:
            self._cancel_timer("_focus_after")
            with suppress(tk.TclError):
                self._focus_after = self.trigger.after(15, self._check_focus_out)

    def _check_focus_out(self) -> None:
        self._focus_after = None
        if self._closed or self._window is None:
            return
        with suppress(tk.TclError, KeyError):
            focused = self._window.focus_get()
            if focused is not None and focused.winfo_toplevel() == self._window:
                return
        self.close(animate=True, restore_focus=False, from_outside_dismiss=True)

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self._window:
            self._window = None
            if not self._closed:
                self.close(animate=False, restore_focus=False)

    def _start_dismiss_watcher(self) -> None:
        self._opened_at = time.monotonic()
        u32 = _win32_dismiss_api()
        if u32 is not None and not self._grab_owned:
            self._prev_buttons = (False, False, False)
            self._initial_fg, self._had_foreground = 0, False
            with suppress(AttributeError, OSError, TypeError):
                self._prev_buttons = tuple(down for down, _ in _buttons_state(u32))
                self._initial_fg = int(u32.GetForegroundWindow() or 0)
                self._had_foreground = bool(self._hwnd and self._initial_fg == self._hwnd)
        with suppress(tk.TclError):
            self._poll_after = self.trigger.after(_DISMISS_POLL_MS, self._poll_dismiss)

    def _poll_dismiss(self) -> None:
        self._poll_after = None
        if self._closed or self._window is None:
            return
        if not self.trigger.winfo_exists():
            self.close(animate=False, restore_focus=False)
            return
        if self._parent_top is not None:
            try:
                if not self._parent_top.winfo_exists() or not self._parent_top.winfo_viewable():
                    self.close(animate=False, restore_focus=False)
                    return
                cur_pos = (self._parent_top.winfo_rootx(), self._parent_top.winfo_rooty())
                if self._parent_pos is not None and cur_pos != self._parent_pos:
                    self.close(animate=False, restore_focus=False)
                    return
            except tk.TclError:
                self.close(animate=False, restore_focus=False)
                return

        if not self._grab_owned and (u32 := _win32_dismiss_api()) is not None:
            try:
                states = _buttons_state(u32)
                pressed_edge = any(
                    (down and not prev) or bit0 for (down, bit0), prev in zip(states, self._prev_buttons, strict=True)
                )
                self._prev_buttons = tuple(down for down, _ in states)
                if pressed_edge:
                    pt = wt.POINT()
                    if u32.GetCursorPos(ctypes.byref(pt)):
                        x1, y1, x2, y2 = self._bounds
                        if not (x1 <= pt.x < x2 and y1 <= pt.y < y2):
                            self.close(animate=True, restore_focus=False, from_outside_dismiss=True)
                            return
                fg = int(u32.GetForegroundWindow() or 0)
                if self._hwnd and fg == self._hwnd:
                    self._had_foreground = True
                if time.monotonic() - self._opened_at >= _FOREGROUND_GRACE_SEC:
                    if (self._had_foreground and fg != self._hwnd) or (
                        not self._had_foreground and fg and fg != self._initial_fg
                    ):
                        self.close(animate=True, restore_focus=False, from_outside_dismiss=True)
                        return
            except (AttributeError, OSError, TypeError):
                pass

        if not self._closed and self._window is not None:
            with suppress(tk.TclError):
                self._poll_after = self.trigger.after(_DISMISS_POLL_MS, self._poll_dismiss)

    def _cancel_timer(self, attr: str) -> None:
        if (token := getattr(self, attr)) is not None:
            setattr(self, attr, None)
            with suppress(tk.TclError):
                self.trigger.after_cancel(token)

    def _destroy_window(self) -> None:
        win = self._window
        self._window = None
        self._list_canvas = None
        self._scrollbar = None
        self._hover_cache.clear()
        self._images.clear()
        if win is not None:
            motion_tk.cancel_window_fade(win)
            with suppress(tk.TclError):
                if win.winfo_exists():
                    win.destroy()

    def close(self, *, animate: bool = True, restore_focus: bool = True, from_outside_dismiss: bool = False) -> None:
        if self._closed:
            return
        self._closed = True
        self._cancel_timer("_poll_after")
        self._cancel_timer("_focus_after")
        if self._hover_anim is not None:
            self._hover_anim.stop()
        if type(self.trigger)._active_popover is self:
            type(self.trigger)._active_popover = None
        if from_outside_dismiss:
            self.trigger._dismissed_at = time.monotonic()

        win = self._window
        if self._grab_owned and win is not None:
            self._grab_owned = False
            with suppress(tk.TclError):
                win.grab_release()
        if self._prev_grab is not None:
            prev = self._prev_grab
            self._prev_grab = None
            with suppress(tk.TclError):
                if prev.winfo_exists():
                    prev.grab_set()

        trig = self.trigger
        if trig._popover is self:
            trig._popover = None
            if trig.winfo_exists():
                trig._animate_chevron(False)
                trig._draw()

        if restore_focus and trig.winfo_exists():
            with suppress(tk.TclError):
                trig.focus_set()

        if win is None:
            return
        if animate and not motion_tk.prefers_reduced_motion():
            slide = round(4 * self.scale) if self._opened_above else -round(4 * self.scale)
            motion_tk.fade_out_overlay(
                win,
                on_done=self._destroy_window,
                duration_ms=90,
                offset_y=slide,
                start_x=self._x,
                start_y=self._y,
            )
        else:
            motion_tk.cancel_window_fade(win)
            self._destroy_window()
