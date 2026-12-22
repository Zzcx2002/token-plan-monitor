"""Windows Fluent-style rounded overlay scrollbar for Tk Canvas and Treeview."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Mapping
from typing import Any

from PIL import ImageTk

from . import motion as motion_tk
from .resize_coordinator import get_resize_coordinator, is_live_resizing
from .tk_surfaces import mix_color, pill_photo
from .win32_display import dpi_scale

_QUANT_STEPS = 8
_MAX_PHOTO_CACHE = 48


class FluentScrollbar(tk.Canvas):
    """Minimal arrowless rounded-pill vertical scrollbar with hover widen & idle fade."""

    def __init__(
        self,
        master: tk.Misc,
        colors: Mapping[str, str],
        *,
        command: Callable[..., Any] | None = None,
        bg_key: str = "surface",
        overlay: bool = True,
        auto_hide: bool = True,
        idle_fade_ms: int = 1100,
    ) -> None:
        self.scale = dpi_scale(master)
        self.colors = colors
        self._command = command
        self._bg_key = bg_key
        self._overlay = bool(overlay)
        self._auto_hide = bool(auto_hide)
        self._idle_fade_ms = max(0, int(idle_fade_ms))
        self.track_width = max(10, round(12 * self.scale))

        self._first = 0.0
        self._last = 1.0
        self._hovered = False
        self._dragging = False
        self._drag_offset = 0.0
        self._hover_t = 0.0
        self._opacity = 1.0
        self._idle_after: str | None = None
        self._cfg_after: str | None = None
        self._stage_a_vector = False

        self._photo_cache: dict[tuple[Any, ...], ImageTk.PhotoImage] = {}
        self._track_photo: ImageTk.PhotoImage | None = None
        self._thumb_photo: ImageTk.PhotoImage | None = None
        self._track_item: int | None = None
        self._thumb_item: int | None = None
        self._track_photo_key: tuple[Any, ...] | None = None
        self._thumb_photo_key: tuple[Any, ...] | None = None
        self._thumb_rect: tuple[float, float] = (0.0, 0.0)

        bg = colors.get(bg_key, colors["surface"])
        super().__init__(
            master,
            width=self.track_width,
            bg=bg,
            highlightthickness=0,
            borderwidth=0,
            takefocus=0,
        )

        self._hover_anim = motion_tk.ValueAnimator(
            self,
            self._on_hover_frame,
            duration_ms=motion_tk.DUR_HOVER,
            easing=motion_tk.ease_enter,
            initial=0.0,
        )
        self._fade_anim = motion_tk.ValueAnimator(
            self,
            self._on_fade_frame,
            duration_ms=220,
            easing=motion_tk.ease_exit,
            initial=1.0,
        )

        self.bind("<Configure>", self._on_configure)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Map>", self._on_map, add=True)
        self.bind("<Destroy>", self._on_destroy, add=True)

    # -------------------------------------------------------------- protocol
    def tkraise(self, aboveThis: tk.Misc | None = None) -> None:
        """Raise the scrollbar widget in stacking order (not Canvas.tag_raise)."""
        tk.Misc.tkraise(self, aboveThis)

    lift = tkraise

    @property
    def is_scrollable(self) -> bool:
        return self._first > 0.0001 or self._last < 0.9999

    def get(self) -> tuple[float, float]:
        return (self._first, self._last)

    def set(self, first: float | str, last: float | str) -> None:
        try:
            lo = max(0.0, min(1.0, float(first)))
            hi = max(lo, min(1.0, float(last)))
        except (TypeError, ValueError):
            return
        changed = abs(lo - self._first) > 1e-5 or abs(hi - self._last) > 1e-5
        self._first = lo
        self._last = hi

        if self._auto_hide and not self._overlay:
            if self.is_scrollable:
                if not self.winfo_manager():
                    self.pack(side="right", fill="y", padx=(max(1, round(2 * self.scale)), 0))
            elif self.winfo_manager():
                self.pack_forget()

        if changed and self.is_scrollable:
            self.wake()
        elif not self.is_scrollable:
            self._cancel_idle_timer()
        self._redraw()

    def wake(self) -> None:
        """Immediately reveal the overlay thumb and reset its idle fade timer."""
        self._cancel_idle_timer()
        if not self.winfo_exists():
            return
        if self._overlay and self._idle_fade_ms > 0:
            if self._opacity < 0.999 or self._fade_anim.target < 0.999:
                self._fade_anim.easing = motion_tk.ease_enter
                self._fade_anim.animate_to(1.0, duration_ms=90)
            if not self._hovered and not self._dragging and self.is_scrollable:
                self._schedule_idle_fade()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
        bg = colors.get(self._bg_key, colors["surface"])
        if self.winfo_exists():
            self.configure(bg=bg)
        self._photo_cache.clear()
        self._track_photo_key = None
        self._thumb_photo_key = None
        self._redraw()

    # ------------------------------------------------------------- lifecycle
    def _cancel_idle_timer(self) -> None:
        if self._idle_after is not None:
            try:
                self.after_cancel(self._idle_after)
            except tk.TclError:
                pass
            self._idle_after = None

    def _schedule_idle_fade(self) -> None:
        self._cancel_idle_timer()
        if not self.winfo_exists() or not self.winfo_viewable():
            return
        if (
            not self._overlay
            or self._idle_fade_ms <= 0
            or self._hovered
            or self._dragging
            or not self.is_scrollable
        ):
            return
        try:
            self._idle_after = self.after(self._idle_fade_ms, self._on_idle_timeout)
        except tk.TclError:
            self._idle_after = None

    def _on_map(self, _event: tk.Event) -> None:
        if self.is_scrollable:
            self.wake()

    def _on_idle_timeout(self) -> None:
        self._idle_after = None
        if (
            self._hovered
            or self._dragging
            or not self._overlay
            or self._idle_fade_ms <= 0
            or not self.winfo_exists()
            or not self.winfo_viewable()
        ):
            return
        self._fade_anim.easing = motion_tk.ease_exit
        self._fade_anim.animate_to(0.0, duration_ms=220)

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            if self._cfg_after is not None:
                try:
                    self.after_cancel(self._cfg_after)
                except tk.TclError:
                    pass
                self._cfg_after = None
            self._cancel_idle_timer()
            self._hover_anim.stop()
            self._fade_anim.stop()
            self._photo_cache.clear()
            self._track_photo = None
            self._thumb_photo = None

    # --------------------------------------------------------------- pointer
    def _metrics(self) -> tuple[int, int, int, int, int]:
        h = self.winfo_height()
        pad_y = max(2, round(3 * self.scale))
        usable_h = max(1, h - 2 * pad_y)
        span = max(0.0, min(1.0, self._last - self._first))
        min_thumb = max(24, round(28 * self.scale))
        thumb_h = min(usable_h, max(min_thumb, round(usable_h * span)))
        travel = max(0, usable_h - thumb_h)
        pos_ratio = max(0.0, min(1.0, self._first / max(1e-6, 1.0 - span)))
        thumb_y = pad_y + round(pos_ratio * travel)
        return pad_y, usable_h, thumb_y, thumb_h, travel

    def _moveto_from_top(self, top_y: float) -> None:
        if self._command is None or not self.is_scrollable:
            return
        pad_y, _usable_h, _thumb_y, _thumb_h, travel = self._metrics()
        if travel <= 0:
            return
        pos_ratio = max(0.0, min(1.0, (top_y - pad_y) / float(travel)))
        span = max(0.0, min(1.0, self._last - self._first))
        frac = max(0.0, min(1.0, pos_ratio * max(0.0, 1.0 - span)))
        self._command("moveto", frac)

    def _on_configure(self, _event: tk.Event) -> None:
        if is_live_resizing(self):
            if (coord := get_resize_coordinator(self, create=False)) is not None:
                coord.schedule_stage_b(("fscroll", id(self)), self._stage_b_redraw)
        if self._cfg_after is None:
            try:
                self._cfg_after = self.after(16, self._flush_configure)
            except tk.TclError:
                self._redraw()

    def _flush_configure(self) -> None:
        self._cfg_after = None
        if self.winfo_exists():
            self._redraw()

    def _stage_b_redraw(self) -> None:
        if self._cfg_after is not None:
            try:
                self.after_cancel(self._cfg_after)
            except tk.TclError:
                pass
            self._cfg_after = None
        if self.winfo_exists():
            self._stage_a_vector = False
            self._track_item = self._thumb_item = None
            self._track_photo_key = self._thumb_photo_key = None
            self._redraw()

    def _on_enter(self, _event: tk.Event) -> None:
        self._hovered = True
        self._cancel_idle_timer()
        if self._overlay and self._idle_fade_ms > 0:
            self._fade_anim.easing = motion_tk.ease_enter
            self._fade_anim.animate_to(1.0, duration_ms=90)
        self._hover_anim.easing = motion_tk.ease_enter
        self._hover_anim.animate_to(1.0, duration_ms=motion_tk.DUR_HOVER)

    def _on_leave(self, _event: tk.Event) -> None:
        self._hovered = False
        if not self._dragging:
            self._hover_anim.easing = motion_tk.ease_exit
            self._hover_anim.animate_to(0.0, duration_ms=motion_tk.DUR_HOVER_EXIT)
            self._schedule_idle_fade()

    def _on_press(self, event: tk.Event) -> str:
        if not self.is_scrollable:
            return "break"
        self._cancel_idle_timer()
        self.wake()
        _pad_y, _usable_h, thumb_y, thumb_h, _travel = self._metrics()
        if thumb_y <= event.y <= thumb_y + thumb_h:
            self._dragging = True
            self._drag_offset = float(event.y - thumb_y)
            self._hover_anim.snap(1.0)
            self._redraw()
        else:
            self._moveto_from_top(event.y - thumb_h / 2.0)
        return "break"

    def _on_drag(self, event: tk.Event) -> str:
        if not self._dragging or not self.is_scrollable:
            return "break"
        self._moveto_from_top(event.y - self._drag_offset)
        return "break"

    def _on_release(self, event: tk.Event) -> None:
        if not self._dragging:
            return
        self._dragging = False
        inside = (
            0 <= event.x <= self.winfo_width()
            and 0 <= event.y <= self.winfo_height()
        )
        if not inside:
            self._hovered = False
            self._hover_anim.easing = motion_tk.ease_exit
            self._hover_anim.animate_to(0.0, duration_ms=motion_tk.DUR_HOVER_EXIT)
            self._schedule_idle_fade()
        self._redraw()

    def _on_hover_frame(self, value: float) -> None:
        self._hover_t = max(0.0, min(1.0, float(value)))
        self._redraw()

    def _on_fade_frame(self, value: float) -> None:
        self._opacity = max(0.0, min(1.0, float(value)))
        self._redraw()

    # --------------------------------------------------------------- drawing
    def _get_pill(self, width: int, height: int, fill: str, background: str) -> ImageTk.PhotoImage:
        radius = max(1, min(width, height) // 2)
        key = (width, height, radius, fill, background)
        cached = self._photo_cache.get(key)
        if cached is not None:
            return cached
        if len(self._photo_cache) >= _MAX_PHOTO_CACHE:
            keep = {k for k in (self._track_photo_key, self._thumb_photo_key) if k is not None}
            for k in list(self._photo_cache):
                if k not in keep:
                    del self._photo_cache[k]
                    if len(self._photo_cache) < _MAX_PHOTO_CACHE // 2:
                        break
        photo = pill_photo(
            width,
            height,
            fill=fill,
            outline=None,
            background=background,
            radius=radius,
            master=self,
        )
        self._photo_cache[key] = photo
        return photo

    def _redraw(self) -> None:
        if not self.winfo_exists():
            return
        h = self.winfo_height()
        if h <= 2 or not self.is_scrollable:
            if self._track_item is not None:
                self.itemconfigure(self._track_item, state="hidden")
            if self._thumb_item is not None:
                self.itemconfigure(self._thumb_item, state="hidden")
            self._thumb_rect = (0.0, 0.0)
            return

        pad_y, usable_h, thumb_y, thumb_h, _travel = self._metrics()
        self._thumb_rect = (float(thumb_y), float(thumb_y + thumb_h))

        bg = self.colors.get(self._bg_key, self.colors["surface"])
        muted = self.colors["muted"]
        trough = self.colors["trough"]
        if is_live_resizing(self):
            self._stage_a_vector = True
            self._track_item = self._thumb_item = None
            self._track_photo_key = self._thumb_photo_key = None
            self.delete("all")
            rest_w = max(3, round(4 * self.scale))
            thumb_x = round((self.track_width - rest_w) / 2.0)
            self.create_rectangle(
                thumb_x, thumb_y, thumb_x + rest_w, thumb_y + thumb_h,
                fill=mix_color(bg, muted, 0.5), outline="",
            )
            return
        if getattr(self, "_stage_a_vector", False):
            self._stage_a_vector = False
            self._track_item = self._thumb_item = None
            self.delete("all")

        eff_hover = 1.0 if self._dragging else round(self._hover_t * _QUANT_STEPS) / float(_QUANT_STEPS)
        if self._dragging or self._hovered or not self._overlay or self._idle_fade_ms <= 0:
            eff_opacity = 1.0
        else:
            eff_opacity = round(self._opacity * _QUANT_STEPS) / float(_QUANT_STEPS)

        show_track = eff_hover > 0.01
        track_fill = mix_color(bg, trough, 0.55 * eff_hover) if show_track else bg
        if show_track:
            track_pill_w = max(8, self.track_width - max(2, round(2 * self.scale)))
            track_x = round((self.track_width - track_pill_w) / 2.0)
            track_r = max(1, min(track_pill_w, usable_h) // 2)
            track_key = (track_pill_w, usable_h, track_r, track_fill, bg)
            track_photo = self._get_pill(track_pill_w, usable_h, track_fill, bg)
            if self._track_item is None:
                self._track_item = self.create_image(track_x, pad_y, image=track_photo, anchor="nw")
                if self._thumb_item is not None:
                    self.tag_lower(self._track_item, self._thumb_item)
            else:
                if track_key != self._track_photo_key or self._track_photo is not track_photo:
                    self.itemconfigure(self._track_item, image=track_photo)
                self.coords(self._track_item, track_x, pad_y)
                self.itemconfigure(self._track_item, state="normal")
            self._track_photo = track_photo
            self._track_photo_key = track_key
        elif self._track_item is not None:
            self.itemconfigure(self._track_item, state="hidden")
            self._track_photo_key = None

        if eff_opacity <= 0.01 and not show_track:
            if self._thumb_item is not None:
                self.itemconfigure(self._thumb_item, state="hidden")
            self._thumb_photo_key = None
            return

        rest_w = max(3, round(4 * self.scale))
        hover_w = max(rest_w + 2, round(7 * self.scale))
        thumb_w = round(rest_w + (hover_w - rest_w) * eff_hover)
        thumb_x = round((self.track_width - thumb_w) / 2.0)

        if self._dragging:
            base_thumb = muted
        else:
            base_thumb = mix_color(bg, muted, 0.44 + (0.78 - 0.44) * eff_hover)
        thumb_bg = track_fill if show_track else bg
        thumb_color = mix_color(thumb_bg, base_thumb, eff_opacity)
        thumb_r = max(1, min(thumb_w, thumb_h) // 2)
        thumb_key = (thumb_w, thumb_h, thumb_r, thumb_color, thumb_bg)
        thumb_photo = self._get_pill(thumb_w, thumb_h, thumb_color, thumb_bg)

        if self._thumb_item is None:
            self._thumb_item = self.create_image(thumb_x, thumb_y, image=thumb_photo, anchor="nw")
        else:
            if thumb_key != self._thumb_photo_key or self._thumb_photo is not thumb_photo:
                self.itemconfigure(self._thumb_item, image=thumb_photo)
            self.coords(self._thumb_item, thumb_x, thumb_y)
            self.itemconfigure(self._thumb_item, state="normal")
        self._thumb_photo = thumb_photo
        self._thumb_photo_key = thumb_key
