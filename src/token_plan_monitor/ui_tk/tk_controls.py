"""Segmented bar and tooltip controls for Windows Tk."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from PIL import ImageTk

from . import motion as motion_tk
from .brand_icons import cached_brand_photo, is_dark_colors
from .overlay_utils import HoverTooltip
from .resize_coordinator import get_resize_coordinator, is_live_resizing
from .tk_surfaces import fit_text, mix_color, pill_photo
from .typography import font_tuple, make_font_bundle, role_font
from .win32_display import dpi_scale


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
        icons: Mapping[str, str | None] | None = None,
    ) -> None:
        self.scale = dpi_scale(master)
        self.colors = colors
        self.font_family = font_family
        self.items = tuple(items)
        self.on_select = on_select
        self._variant = variant
        self._bg_key = bg_key
        self._variable = variable
        self._fixed_width = width
        self._proportional = bool(proportional)
        self._icons: dict[str, str | None] = (
            {k: (str(v) if v else None) for k, v in icons.items()} if icons else {}
        )
        self._logical_height = 32 if variant == "nav" else 28
        self._font_bundle = make_font_bundle(font_family, master)
        bold_role = "body_bold" if variant == "nav" else "caption_bold"
        norm_role = "body" if variant == "nav" else "caption"
        self._font = role_font(master, self._font_bundle, bold_role, self.scale)
        self._font_normal = role_font(master, self._font_bundle, norm_role, self.scale)
        self._hover_idx: int | None = None
        self._pressed_idx: int | None = None
        self._trough_photo: ImageTk.PhotoImage | None = None
        self._thumb_photo: ImageTk.PhotoImage | None = None
        self._hover_photo: ImageTk.PhotoImage | None = None
        self._thumb_photos: dict[tuple[Any, ...], ImageTk.PhotoImage] = {}
        self._icon_photos: list[ImageTk.PhotoImage | None] = []
        self._trough_cache_key: tuple[Any, ...] | None = None
        self._thumb_cache_key: tuple[Any, ...] | None = None
        self._hover_cache_key: tuple[Any, ...] | None = None
        self._trough_item: int | None = None
        self._thumb_item: int | None = None
        self._hover_item: int | None = None
        self._sep_items: list[int] = []
        self._label_items: list[int] = []
        self._icon_items: list[int | None] = []
        self._segments: list[tuple[str, float, float]] = []
        self._seg_bounds: list[tuple[float, float]] = []
        self._cfg_after: str | None = None
        self._stage_a_vector = False

        keys = [k for k, _ in self.items]
        init_key = selected_key if selected_key in keys else (variable.get() if variable and variable.get() in keys else (keys[0] if keys else ""))
        self._selected_idx = keys.index(init_key) if init_key in keys else 0

        self._raw_widths: list[int] = []
        self._total_w = 0
        self._total_h = 0
        self._recompute_widths()
        total_w = self._total_w
        total_h = self._total_h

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
        self.bind("<Configure>", self._on_configure, add=True)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Left>", lambda _e: self._step(-1))
        self.bind("<Right>", lambda _e: self._step(1))
        self.bind("<FocusIn>", lambda _e: self._draw())
        self.bind("<FocusOut>", lambda _e: self._draw())
        self._draw()

    def _icon_size(self) -> int:
        return max(11, round((13 if self._variant == "nav" else 12) * self.scale))

    def _recompute_widths(self) -> None:
        pad = round(3 * self.scale)
        pad_x = 14 if self._variant == "nav" else 11
        min_seg = round((54 if self._variant == "compact" else 68) * self.scale)
        icon_extra = self._icon_size() + round(5 * self.scale)
        if self._proportional and self.items:
            self._raw_widths = [
                max(
                    min_seg,
                    self._font.measure(lbl)
                    + (icon_extra if self._icons.get(key) else 0)
                    + round(2 * pad_x * self.scale),
                )
                for key, lbl in self.items
            ]
            total_w = (
                round(self._fixed_width * self.scale)
                if self._fixed_width is not None
                else (sum(self._raw_widths) + 2 * pad)
            )
            self._recompute_seg_bounds(total_w)
        else:
            self._raw_widths = []
            max_label = max(
                (self._font.measure(lbl) + (icon_extra if self._icons.get(k) else 0) for k, lbl in self.items),
                default=40,
            )
            seg_w = max(min_seg, max_label + round(2 * pad_x * self.scale))
            total_w = (
                round(self._fixed_width * self.scale)
                if self._fixed_width is not None
                else (seg_w * max(1, len(self.items)) + round(6 * self.scale))
            )
        self._total_w = total_w
        self._total_h = round(self._logical_height * self.scale)

    def set_icons(self, icons: Mapping[str, str | None] | None) -> None:
        normalized = {k: (str(v) if v else None) for k, v in icons.items()} if icons else {}
        if normalized == self._icons:
            return
        self._icons = normalized
        self._rebuild()

    def rescale(self, new_scale: float) -> None:
        """Update fonts and layout geometry when DPI scale changes."""
        if not self.winfo_exists():
            return
        scale = max(0.5, float(new_scale))
        if abs(scale - self.scale) < 1e-3:
            return
        self.scale = scale
        bundle = getattr(self, "_font_bundle", None) or make_font_bundle(self.font_family, self)
        self._font_bundle = bundle
        bold_role = "body_bold" if self._variant == "nav" else "caption_bold"
        norm_role = "body" if self._variant == "nav" else "caption"
        self._font = role_font(self, bundle, bold_role, scale)
        self._font_normal = role_font(self, bundle, norm_role, scale)
        self._thumb_photos.clear()
        self._rebuild()

    def _rebuild(self) -> None:
        self._recompute_widths()
        self._trough_cache_key = None
        self._thumb_cache_key = None
        self._hover_cache_key = None
        self._label_items = []
        self._icon_items = []
        self._icon_photos.clear()
        if self.winfo_exists():
            super().configure(width=self._total_w, height=self._total_h)
        self._draw()

    def _recompute_seg_bounds(self, total_w: int) -> None:
        self._seg_bounds = []
        if not self._proportional or not self.items:
            return
        pad = round(3 * self.scale)
        inner_w = max(1.0, float(total_w - 2 * pad))
        raw_sum = max(1.0, float(sum(self._raw_widths)))
        cur_x = float(pad)
        for idx, rw in enumerate(self._raw_widths):
            nxt_x = float(total_w - pad) if idx == len(self._raw_widths) - 1 else cur_x + inner_w * (rw / raw_sum)
            self._seg_bounds.append((cur_x, nxt_x))
            cur_x = nxt_x

    def _on_configure(self, event: tk.Event) -> None:
        w = int(getattr(event, "width", 0) or 0)
        if w > 1 and w != self._total_w:
            self._total_w = w
            self._recompute_seg_bounds(w)
            self._trough_cache_key = None
            self._thumb_cache_key = None
            if is_live_resizing(self):
                if self._cfg_after is None:
                    try:
                        self._cfg_after = self.after(16, self._flush_configure)
                    except tk.TclError:
                        self._cfg_after = None
                if (coord := get_resize_coordinator(self, create=False)) is not None:
                    coord.schedule_stage_b(("segbar", id(self)), self._stage_b_draw)
                return
            self._draw()

    def _flush_configure(self) -> None:
        self._cfg_after = None
        if self.winfo_exists():
            self._draw()

    def _stage_b_draw(self) -> None:
        if self._cfg_after is not None:
            try:
                self.after_cancel(self._cfg_after)
            except tk.TclError:
                pass
            self._cfg_after = None
        if self.winfo_exists():
            self._stage_a_vector = False
            self._trough_item = self._thumb_item = self._hover_item = None
            self._trough_cache_key = self._thumb_cache_key = self._hover_cache_key = None
            self._draw()

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            if self._cfg_after is not None:
                try:
                    self.after_cancel(self._cfg_after)
                except tk.TclError:
                    pass
                self._cfg_after = None
            self._animator.stop()
            self._thumb_photos.clear()
            self._icon_photos.clear()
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
        self._icon_photos = [None] * len(self.items)
        self._trough_cache_key = None
        self._thumb_cache_key = None
        self._hover_cache_key = None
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
        track_border = c.get("seg_track_border", c.get("border_subtle", c["border"]))
        outline = c["focus"] if focused else track_border
        radius = round((10 if self._variant == "nav" else 8) * s)
        trough_fill = c.get("seg_track", c["trough"])
        if is_live_resizing(self):
            self._stage_a_vector = True
            self._trough_item = self._thumb_item = self._hover_item = None
            self.delete("all")
            self.create_rectangle(0, 0, max(1, w - 1), max(1, h - 1), fill=trough_fill, outline=outline)
            seg_w = (w - 2 * pad) / n
            if self._proportional and self._seg_bounds:
                i0 = max(0, min(len(self._seg_bounds) - 1, int(self._thumb_pos)))
                tx, tx2 = self._seg_bounds[i0]
            else:
                tx = pad + self._thumb_pos * seg_w
                tx2 = tx + seg_w
            self.create_rectangle(tx, pad, tx2, max(pad + 1, h - pad), fill=c.get("seg_thumb", c["card"]), outline=c.get("seg_thumb_border", c["border"]))
            self._segments = []
            for idx, (key, label) in enumerate(self.items):
                x1, x2 = self._seg_bounds[idx] if (self._proportional and idx < len(self._seg_bounds)) else (pad + idx * seg_w, pad + (idx + 1) * seg_w)
                self._segments.append((key, x1, x2))
                is_sel = idx == self._selected_idx
                self.create_text((x1 + x2) / 2, h / 2, text=label, font=self._font if is_sel else self._font_normal, fill=c["text"] if is_sel else c["muted"], anchor="center")
            return
        if getattr(self, "_stage_a_vector", False):
            self._stage_a_vector = False
            self._trough_item = self._thumb_item = self._hover_item = None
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
        base_thumb = c.get("seg_thumb", c["card"])
        thumb_fill = (
            mix_color(base_thumb, c["pressed"], 0.35)
            if self._pressed_idx is not None
            else base_thumb
        )
        thumb_outline = c.get("seg_thumb_border", c.get("border_subtle", c["border"]))
        thumb_key = (thumb_w, thumb_h, thumb_fill, thumb_outline, trough_fill, thumb_r)
        if thumb_key != self._thumb_cache_key or self._thumb_photo is None:
            cached = self._thumb_photos.get(thumb_key)
            if cached is None:
                if len(self._thumb_photos) >= 32:
                    self._thumb_photos.clear()
                cached = pill_photo(
                    thumb_w, thumb_h, fill=thumb_fill, outline=thumb_outline, background=trough_fill, radius=thumb_r, master=self,
                )
                self._thumb_photos[thumb_key] = cached
            self._thumb_photo = cached
            self._thumb_cache_key = thumb_key

        hover_idx = self._hover_idx if (self._hover_idx is not None and self._hover_idx != self._selected_idx) else None
        hover_x = float(pad)
        hover_w = max(8, round(seg_w))
        if hover_idx is not None:
            if self._proportional and hover_idx < len(self._seg_bounds):
                hx1, hx2 = self._seg_bounds[hover_idx]
            else:
                hx1 = pad + hover_idx * seg_w
                hx2 = hx1 + seg_w
            hover_x = hx1 + 1.0
            hover_w = max(8, round(hx2 - hx1 - 2.0))
        hover_fill = c.get("seg_hover", c["hover"])
        hover_key = (hover_w, thumb_h, hover_fill, trough_fill, thumb_r)
        if hover_key != self._hover_cache_key or self._hover_photo is None:
            self._hover_photo = pill_photo(
                hover_w, thumb_h, fill=hover_fill, outline=None, background=trough_fill, radius=thumb_r, master=self,
            )
            self._hover_cache_key = hover_key

        seam_col = c.get("seam", c["border"])
        sep_inset = max(pad + 3, round(7 * s))
        sep_count = max(0, len(self.items) - 1)
        need_rebuild = (
            self._trough_item is None
            or self._thumb_item is None
            or self._hover_item is None
            or len(self._label_items) != len(self.items)
            or len(self._icon_items) != len(self.items)
            or len(self._icon_photos) != len(self.items)
            or len(self._sep_items) != sep_count
        )
        icon_sz = self._icon_size()
        icon_gap = round(5 * s)
        dark = is_dark_colors(c)
        if need_rebuild:
            self.delete("all")
            self._trough_item = self.create_image(0, 0, image=self._trough_photo, anchor="nw")
            self._sep_items = [
                self.create_line(0, sep_inset, 0, max(sep_inset + 1, h - sep_inset), fill=seam_col, width=1)
                for _ in range(sep_count)
            ]
            self._hover_item = self.create_image(hover_x, pad, image=self._hover_photo, anchor="nw")
            self._thumb_item = self.create_image(tx, pad, image=self._thumb_photo, anchor="nw")
            self._segments = []
            self._label_items = []
            self._icon_items = []
            self._icon_photos = []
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
                icon_id = self._icons.get(key)
                photo = cached_brand_photo(self, icon_id, icon_sz, dark=dark, background=None) if icon_id else None
                self._icon_photos.append(photo)
                if photo is not None:
                    shown_lbl = fit_text(label, self._font, max(8.0, (x2 - x1) - icon_sz - icon_gap - round(8 * s)))
                    group_w = icon_sz + icon_gap + font.measure(shown_lbl)
                    start_x = (x1 + x2) / 2.0 - group_w / 2.0
                    self._icon_items.append(self.create_image(start_x + icon_sz / 2.0, h / 2, image=photo, anchor="center"))
                    self._label_items.append(
                        self.create_text(start_x + icon_sz + icon_gap, h / 2, text=shown_lbl, font=font, fill=fg, anchor="w")
                    )
                else:
                    self._icon_items.append(None)
                    shown_lbl = fit_text(label, self._font, max(8.0, (x2 - x1) - round(8 * s)))
                    self._label_items.append(
                        self.create_text((x1 + x2) / 2, h / 2, text=shown_lbl, font=font, fill=fg, anchor="center")
                    )
        else:
            self.itemconfigure(self._trough_item, image=self._trough_photo)
            self.itemconfigure(self._hover_item, image=self._hover_photo)
            self.coords(self._hover_item, hover_x, pad)
            self.itemconfigure(self._thumb_item, image=self._thumb_photo)
            self.coords(self._thumb_item, tx, pad)
            self._segments = []
            for idx, item_id in enumerate(self._label_items):
                key, label = self.items[idx]
                if self._proportional and idx < len(self._seg_bounds):
                    x1, x2 = self._seg_bounds[idx]
                else:
                    x1 = pad + idx * seg_w
                    x2 = x1 + seg_w
                self._segments.append((key, x1, x2))
                is_sel = idx == self._selected_idx
                fg = c["text"] if (is_sel or idx == self._hover_idx) else c["muted"]
                font = self._font if is_sel else self._font_normal
                icon_id = self._icons.get(key)
                photo = cached_brand_photo(self, icon_id, icon_sz, dark=dark, background=None) if icon_id else None
                self._icon_photos[idx] = photo
                icon_item = self._icon_items[idx]
                if photo is not None:
                    shown_lbl = fit_text(label, self._font, max(8.0, (x2 - x1) - icon_sz - icon_gap - round(8 * s)))
                    group_w = icon_sz + icon_gap + font.measure(shown_lbl)
                    start_x = (x1 + x2) / 2.0 - group_w / 2.0
                    ix = start_x + icon_sz / 2.0
                    if icon_item is None:
                        self._icon_items[idx] = self.create_image(ix, h / 2, image=photo, anchor="center")
                    else:
                        self.coords(icon_item, ix, h / 2)
                        self.itemconfigure(icon_item, image=photo, state="normal")
                    self.coords(item_id, start_x + icon_sz + icon_gap, h / 2)
                    self.itemconfigure(item_id, text=shown_lbl, fill=fg, font=font, anchor="w")
                else:
                    if icon_item is not None:
                        self.itemconfigure(icon_item, state="hidden")
                    shown_lbl = fit_text(label, self._font, max(8.0, (x2 - x1) - round(8 * s)))
                    self.coords(item_id, (x1 + x2) / 2, h / 2)
                    self.itemconfigure(item_id, text=shown_lbl, fill=fg, font=font, anchor="center")

        self.itemconfigure(self._hover_item, state="normal" if hover_idx is not None else "hidden")
        for s_idx, sep_id in enumerate(self._sep_items):
            sx = self._segments[s_idx][2] if s_idx < len(self._segments) else (pad + (s_idx + 1) * seg_w)
            touches_sel = s_idx == self._selected_idx or (s_idx + 1) == self._selected_idx
            touches_hover = hover_idx is not None and (s_idx == hover_idx or (s_idx + 1) == hover_idx)
            self.coords(sep_id, sx, sep_inset, sx, max(sep_inset + 1, h - sep_inset))
            self.itemconfigure(
                sep_id,
                fill=seam_col,
                state="hidden" if (touches_sel or touches_hover) else "normal",
            )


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
        self._hover_tip = HoverTooltip(widget)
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
            top = self.widget.winfo_toplevel()
            if not top.winfo_viewable():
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
        bundle = make_font_bundle(family, self.widget)
        self.window = self._hover_tip.show(
            (self.text,),
            colors=self.colors(),
            scale=s,
            header_font=font_tuple(bundle, "caption", s),
            anchor_x=self.widget.winfo_rootx(),
            anchor_y=self.widget.winfo_rooty(),
            label_padx=max(6, round(10 * s)),
            label_pady=max(4, round(6 * s)),
            anchor_mode="widget",
            anchor_height=self.widget.winfo_height(),
            margin=round(6 * s),
            rounded_radius=8,
            fade_ms=motion_tk.DUR_TOOLTIP,
            slide_offset_y=round(3 * s),
            use_effects=True,
        )

    def hide(self, event: tk.Event | None = None) -> None:
        if self.pending:
            try:
                self.widget.after_cancel(self.pending)
            except tk.TclError:
                pass
            self.pending = None
        self._hover_tip.hide()
        self.window = None
