"""Animated chart and breakdown bar widgets for Token Usage Statistics."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Mapping, Sequence
from math import sqrt

from PIL import Image, ImageDraw, ImageTk

from ..core.brand_icons import model_brand_icon
from ..core.model_display import format_model_display_name
from ..metered.token_presentation import (
    ModelShareSegmentSpec,
    TokenSegmentSpec,
    format_exact_tokens,
    format_pct,
)
from . import motion as motion_tk
from .brand_icons import attach_legend_brand_icon
from .overlay_utils import HoverTooltip
from .resize_coordinator import get_resize_coordinator, is_live_resizing
from .tk_icons import dot_image
from .tk_surfaces import mix_color
from .token_stats_sparkline import LiveTokenSparkline as LiveTokenSparkline
from .token_stats_sparkline import show_token_tooltip
from .typography import make_font_bundle, role_font
from .win32_display import dpi_scale


def _hex_rgba(color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    c = color.lstrip("#")
    if len(c) == 6:
        return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), alpha
    return 0, 122, 255, alpha


def render_pill_segments_photo(
    master: tk.Misc,
    w: int,
    h: int,
    trough: str,
    bg: str,
    segments: Sequence[tuple[float, float, str]],
) -> ImageTk.PhotoImage:
    """Render a 3x supersampled rounded-pill segmented bar onto a solid background."""
    ss = 3
    sw, sh = w * ss, h * ss
    mask = Image.new("L", (sw, sh), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, sw - 1, sh - 1),
        radius=max(2 * ss, sh // 2),
        fill=255,
    )
    canvas_img = Image.new("RGBA", (sw, sh), _hex_rgba(trough))
    draw = ImageDraw.Draw(canvas_img)
    for x0, x1, fill in segments:
        draw.rectangle((round(x0 * ss), 0, round(x1 * ss), sh - 1), fill=_hex_rgba(fill))
    canvas_img.putalpha(mask)
    backing = Image.new("RGBA", (sw, sh), _hex_rgba(bg))
    backing.alpha_composite(canvas_img)
    resized = backing.resize((w, h), Image.Resampling.LANCZOS)
    return ImageTk.PhotoImage(resized, master=master)


def _capsule_y_bounds(x: float, w: float, h: float, r: float) -> tuple[float, float]:
    """Return exact (y_top, y_bot) of a horizontal capsule [0, w] x [0, h] at x."""
    if x < r:
        dx = r - x
        dy = sqrt(max(0.0, r * r - dx * dx))
        return r - dy, r + dy
    if x > w - r:
        dx = x - (w - r)
        dy = sqrt(max(0.0, r * r - dx * dx))
        return r - dy, r + dy
    return 0.0, float(h)


def _draw_capsule_slice(canvas: tk.Canvas, x0: float, x1: float, w: float, h: float, r: float, fill: str) -> None:
    """Draw a slice [x0, x1] clipped strictly to the capsule boundary."""
    if x0 >= r and x1 <= w - r:
        canvas.create_rectangle(x0, 0.0, x1, float(h), fill=fill, outline="")
        return
    xs: list[float] = [x0]
    if x0 < r:
        end_left = min(x1, r)
        steps = max(2, int(round(end_left - x0)))
        xs.extend(x0 + (end_left - x0) * (i / steps) for i in range(1, steps))
        xs.append(end_left)
    if x1 > r and x0 < w - r:
        mid_end = min(x1, w - r)
        if mid_end > xs[-1] + 1e-6:
            xs.append(mid_end)
    if x1 > w - r:
        start_right = max(x0, w - r)
        steps = max(2, int(round(x1 - start_right)))
        xs.extend(start_right + (x1 - start_right) * (i / steps) for i in range(1, steps))
        if x1 > xs[-1] + 1e-6:
            xs.append(x1)
    top_pts: list[float] = []
    bot_pts: list[float] = []
    for px in xs:
        yt, yb = _capsule_y_bounds(px, w, h, r)
        top_pts.extend((px, yt))
        bot_pts.extend((yb, px))
    bot_pts.reverse()
    canvas.create_polygon(*(top_pts + bot_pts), fill=fill, outline="")


def _draw_native_pill_segments(
    canvas: tk.Canvas, w: int, h: int, trough: str, segments: Sequence[tuple[float, float, str]],
) -> None:
    """Fallback native Canvas primitive bar for headless/stubbed unit tests without a Tk interpreter."""
    if w <= h:
        canvas.create_oval(0, 0, w, h, fill=trough, outline="")
        for x0, x1, fill in segments:
            if x1 > x0:
                canvas.create_oval(0, 0, w, h, fill=fill, outline="")
        return
    r = h / 2.0
    canvas.create_oval(0, 0, h, h, fill=trough, outline="")
    canvas.create_oval(w - h, 0, w, h, fill=trough, outline="")
    canvas.create_rectangle(r, 0, w - r, h, fill=trough, outline="")
    for x0, x1, fill in segments:
        sx0, sx1 = max(0.0, float(x0)), min(float(w), float(x1))
        if sx1 > sx0 + 1e-6:
            _draw_capsule_slice(canvas, sx0, sx1, float(w), float(h), r, fill)


class FourSegmentTokenBar(tk.Canvas):
    """Rounded stacked segment bar with smooth 260ms width transitions and tooltips."""

    def __init__(
        self,
        master: tk.Misc,
        colors: Mapping[str, str],
        *,
        height: int = 8,
        bg_key: str = "card",
        font_family: str = "Segoe UI",
    ) -> None:
        self.scale = dpi_scale(master)
        self._logical_h = height
        px_h = max(4, round(height * self.scale))
        super().__init__(
            master,
            height=px_h,
            bg=colors.get(bg_key, colors["card"]),
            highlightthickness=0,
            borderwidth=0,
        )
        self.colors: dict[str, str] = dict(colors)
        self._bg_key = bg_key
        self._font_family = font_family
        self._segments: tuple[TokenSegmentSpec, ...] = ()
        self._from_ratios: dict[str, float] = {}
        self._to_ratios: dict[str, float] = {}
        self._t = 1.0
        self._bar_photo: ImageTk.PhotoImage | None = None
        self._rects: list[tuple[float, float, TokenSegmentSpec]] = []
        self._hover_idx: int | None = None
        self._cfg_after: str | None = None
        self._tip = HoverTooltip(self)

        self._anim = motion_tk.ValueAnimator(
            self,
            self._on_anim,
            duration_ms=motion_tk.DUR_DATA,
            easing=motion_tk.ease_enter,
            initial=1.0,
        )
        self.bind("<Configure>", self._on_configure)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", lambda _e: self._hide_tooltip())
        self.bind("<Unmap>", lambda _e: self._hide_tooltip())
        self.bind("<Destroy>", self._on_destroy)

    def _on_configure(self, _event: tk.Event) -> None:
        if is_live_resizing(self):
            if (coord := get_resize_coordinator(self, create=False)) is not None:
                coord.schedule_stage_b(("seg4", id(self)), self._stage_b_redraw)
        if self._cfg_after is None:
            try:
                self._cfg_after = self.after(33, self._flush_configure)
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
            self._redraw()

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            if self._cfg_after is not None:
                try:
                    self.after_cancel(self._cfg_after)
                except tk.TclError:
                    pass
                self._cfg_after = None
            self._hide_tooltip()

    def _hide_tooltip(self) -> None:
        self._hover_idx = None
        self._tip.hide()

    def set_segments(self, segments: Sequence[TokenSegmentSpec]) -> None:
        new_segs = tuple(segments)
        if new_segs == self._segments:
            return
        cur_ratios: dict[str, float] = {}
        for s in self._segments:
            cur_ratios[s.key] = self._interp_ratio(s.key)
        self._from_ratios = cur_ratios
        self._segments = new_segs
        self._to_ratios = {s.key: s.ratio for s in new_segs}
        if motion_tk.prefers_reduced_motion() or not self.winfo_viewable():
            self._anim.snap(1.0)
        else:
            self._anim.current = 0.0
            self._anim.animate_to(1.0)

    def _interp_ratio(self, key: str) -> float:
        a = self._from_ratios.get(key, 0.0)
        b = self._to_ratios.get(key, 0.0)
        return a + (b - a) * self._t

    def _on_anim(self, t: float) -> None:
        self._t = t
        self._redraw()

    def _redraw(self) -> None:
        if not self.winfo_exists():
            return
        raw_w = self.winfo_width()
        w = max(12, raw_w if raw_w > 1 else round(240 * self.scale))
        h = max(4, self.winfo_height() if self.winfo_height() > 1 else round(self._logical_h * self.scale))
        trough = self.colors["trough"]
        self.delete("all")
        self._rects.clear()

        draw_segs: list[tuple[float, float, str]] = []
        if self._segments:
            active = [
                (seg, raw)
                for seg in self._segments
                if (raw := max(0.0, self._interp_ratio(seg.key))) > 1e-6
            ]
            total_r = sum(raw for _, raw in active)
            if total_r > 0.0:
                x = 0.0
                last_idx = len(active) - 1
                for idx, (seg, raw) in enumerate(active):
                    if x >= w:
                        break
                    r = raw / total_r
                    seg_w = (w - x) if idx == last_idx else max(2.0, min(w - x, w * r))
                    if seg_w <= 0.5:
                        continue
                    x1 = min(float(w), x + seg_w)
                    fill = self.colors.get(seg.win_color_key, self.colors["accent"])
                    draw_segs.append((x, x1, fill))
                    self._rects.append((x, x1, seg))
                    x = x1

        if not hasattr(self, "tk") or is_live_resizing(self):
            _draw_native_pill_segments(self, w, h, trough, draw_segs)
            return
        bg = self.colors.get(self._bg_key, self.colors["card"])
        self._bar_photo = render_pill_segments_photo(self, w, h, trough, bg, draw_segs)
        self.create_image(0, 0, image=self._bar_photo, anchor="nw")

    def _on_motion(self, event: tk.Event) -> None:
        for idx, (x0, x1, seg) in enumerate(self._rects):
            if x0 <= event.x <= x1:
                if idx == self._hover_idx and self._tip.is_visible():
                    return
                self._hover_idx = idx
                text = f"{seg.label}: {format_exact_tokens(seg.count)} ({format_pct(seg.ratio)})"
                show_token_tooltip(
                    self._tip, text, colors=self.colors, widget=self,
                    x_root=event.x_root, y_root=event.y_root, font_family=self._font_family,
                )
                return
        self._hide_tooltip()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = dict(colors)
        self._hide_tooltip()
        self.configure(bg=colors.get(self._bg_key, colors["card"]))
        self._redraw()


class ModelShareBar(tk.Frame):
    """Clickable per-model share bar with wrapped legend to focus/unfocus a model."""

    def __init__(
        self,
        master: tk.Misc,
        colors: Mapping[str, str],
        font_family: str,
        *,
        on_select_model: Callable[[str], None] | None = None,
        bg_key: str = "card",
    ) -> None:
        bg = colors.get(bg_key, colors["card"])
        super().__init__(master, bg=bg, highlightthickness=0, borderwidth=0)
        self.colors: dict[str, str] = dict(colors)
        self.font_family = font_family
        self._bg_key = bg_key
        self._on_select = on_select_model
        self.scale = dpi_scale(master)
        self._segments: tuple[ModelShareSegmentSpec, ...] = ()
        self._rects: list[tuple[float, float, ModelShareSegmentSpec]] = []
        self._pill_img: ImageTk.PhotoImage | None = None
        self._hover_idx: int | None = None
        self._legend_cols = 0
        self._tip = HoverTooltip(self)

        self.bar = tk.Canvas(
            self,
            height=max(8, round(10 * self.scale)),
            bg=bg,
            highlightthickness=0,
            borderwidth=0,
            cursor="hand2",
        )
        self._bar_cfg_after: str | None = None
        self.bar.pack(fill="x")
        self.bar.bind("<Configure>", self._on_bar_configure)
        self.bar.bind("<Motion>", self._on_motion)
        self.bar.bind("<Leave>", lambda _e: self._hide_tooltip())
        self.bar.bind("<Unmap>", lambda _e: self._hide_tooltip())
        self.bar.bind("<Button-1>", self._on_click)

        self.legend = tk.Frame(self, bg=bg)
        self.legend.pack(fill="x", pady=(max(4, round(5 * self.scale)), 0))
        self.legend.bind("<Configure>", self._on_legend_configure)
        self._bundle = make_font_bundle(font_family, master)
        self._legend_font = role_font(master, self._bundle, "micro", self.scale)
        self._legend_items: list[tuple[tk.Frame, tk.Canvas, tk.Label, ModelShareSegmentSpec]] = []
        self._legend_dot_ids: list[int] = []
        self._legend_dot_photos: list[ImageTk.PhotoImage] = []
        self._legend_brand_photos: list[ImageTk.PhotoImage] = []

        self.bind("<Unmap>", lambda _e: self._hide_tooltip())
        self.bind("<Destroy>", self._on_destroy)

    def _on_bar_configure(self, _event: tk.Event) -> None:
        if is_live_resizing(self):
            if (coord := get_resize_coordinator(self, create=False)) is not None:
                coord.schedule_stage_b(("mshare", id(self)), self._stage_b_bar)
        if self._bar_cfg_after is None:
            try:
                self._bar_cfg_after = self.after(33, self._flush_bar_configure)
            except tk.TclError:
                self._redraw_bar()

    def _flush_bar_configure(self) -> None:
        self._bar_cfg_after = None
        if self.winfo_exists():
            self._redraw_bar()

    def _stage_b_bar(self) -> None:
        if self._bar_cfg_after is not None:
            try:
                self.after_cancel(self._bar_cfg_after)
            except tk.TclError:
                pass
            self._bar_cfg_after = None
        if self.winfo_exists():
            self._redraw_bar()

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            if self._bar_cfg_after is not None:
                try:
                    self.after_cancel(self._bar_cfg_after)
                except tk.TclError:
                    pass
                self._bar_cfg_after = None
            self._hide_tooltip()

    def _hide_tooltip(self) -> None:
        self._hover_idx = None
        self._tip.hide()

    def set_segments(self, segments: Sequence[ModelShareSegmentSpec]) -> bool:
        new_segs = tuple(segments)
        if new_segs == self._segments:
            return False
        self._segments = new_segs
        self._redraw_bar()
        return self._sync_legend()

    def _sync_legend(self) -> bool:
        top = self._segments[:6]
        if (
            len(top) == len(self._legend_items)
            and len(self._legend_dot_ids) == len(self._legend_items)
            and [s.model_key for s in top] == [seg.model_key for _i, _d, _l, seg in self._legend_items]
        ):
            bg = self.colors.get(self._bg_key, self.colors["card"])
            dot_sz = max(7, round(8 * self.scale))
            self._legend_dot_photos.clear()
            for idx, seg in enumerate(top):
                item, dot, lbl, _old = self._legend_items[idx]
                dot_id = self._legend_dot_ids[idx]
                c = self.colors.get(seg.win_color_key, self.colors["accent"])
                dot_photo = ImageTk.PhotoImage(dot_image(dot_sz, c, background=bg), master=dot)
                self._legend_dot_photos.append(dot_photo)
                dot.itemconfigure(dot_id, image=dot_photo)
                fg = self.colors["accent"] if seg.is_focused else self.colors["muted"]
                lbl.configure(text=f"{seg.short_label} {format_pct(seg.ratio)}", fg=fg)
                self._legend_items[idx] = (item, dot, lbl, seg)
            return False
        self._rebuild_legend()
        return True

    def _redraw_bar(self) -> None:
        if not self.bar.winfo_exists():
            return
        raw_w = self.bar.winfo_width()
        w = max(12, raw_w if raw_w > 1 else round(240 * self.scale))
        h = max(6, self.bar.winfo_height() if self.bar.winfo_height() > 1 else round(10 * self.scale))
        bg = self.colors.get(self._bg_key, self.colors["card"])
        trough = self.colors["trough"]
        self.bar.delete("all")
        self._rects.clear()

        draw_segs: list[tuple[float, float, str]] = []
        if self._segments:
            any_focused = any(s.is_focused for s in self._segments)
            x = 0.0
            for idx, seg in enumerate(self._segments):
                if x >= w:
                    break
                seg_w = (w - x) if idx == len(self._segments) - 1 else max(3.0, w * seg.ratio)
                x1 = min(float(w), x + seg_w)
                base_c = self.colors.get(seg.win_color_key, self.colors["accent"])
                fill = mix_color(base_c, trough, 0.55) if (any_focused and not seg.is_focused) else base_c
                draw_segs.append((x, x1, fill))
                self._rects.append((x, x1, seg))
                x = x1

        if is_live_resizing(self):
            _draw_native_pill_segments(self.bar, w, h, trough, draw_segs)
            return
        self._pill_img = render_pill_segments_photo(self.bar, w, h, trough, bg, draw_segs)
        self.bar.create_image(0, 0, image=self._pill_img, anchor="nw")

    def _legend_col_count(self, width: int | None = None) -> int:
        n = min(6, len(self._segments))
        if n <= 1:
            return 1
        if n == 2:
            return 2
        w = width if (width is not None and width > 1) else self.legend.winfo_width()
        if w <= 1:
            w = self.bar.winfo_width()
        if w > 1 and w >= round(420 * self.scale):
            return 3
        return 2

    def _on_legend_configure(self, event: tk.Event) -> None:
        if not self._legend_items or event.width <= 1:
            return
        cols = self._legend_col_count(event.width)
        if cols != self._legend_cols:
            self._layout_legend(cols)

    def _layout_legend(self, cols: int) -> None:
        self._legend_cols = cols
        for col in range(3):
            self.legend.columnconfigure(col, weight=1 if col < cols else 0)
        pad_x = max(6, round(10 * self.scale))
        pad_y = max(2, round(2 * self.scale))
        for idx, (item, _dot, _lbl, _seg) in enumerate(self._legend_items):
            r, c_idx = divmod(idx, cols)
            item.grid(row=r, column=c_idx, sticky="w", padx=(0, pad_x), pady=(0, pad_y))

    def _rebuild_legend(self) -> None:
        for child in self.legend.winfo_children():
            child.destroy()
        self._legend_items.clear()
        self._legend_dot_ids.clear()
        self._legend_dot_photos.clear()
        self._legend_brand_photos.clear()
        self._legend_cols = 0
        bg = self.colors.get(self._bg_key, self.colors["card"])
        dot_sz = max(7, round(8 * self.scale))
        icon_sz = max(10, round(11 * self.scale))
        self._legend_font = role_font(self, self._bundle, "micro", self.scale)
        for seg in self._segments[:6]:
            item = tk.Frame(self.legend, bg=bg, cursor="hand2")
            dot = tk.Canvas(item, width=dot_sz, height=dot_sz, bg=bg, highlightthickness=0)
            dot.pack(side="left", padx=(0, 3))
            c = self.colors.get(seg.win_color_key, self.colors["accent"])
            dot_photo = ImageTk.PhotoImage(dot_image(dot_sz, c, background=bg), master=dot)
            self._legend_dot_photos.append(dot_photo)
            dot_id = dot.create_image(0, 0, image=dot_photo, anchor="nw")
            attach_legend_brand_icon(
                item,
                model_brand_icon(seg.model_key),
                icon_sz,
                colors=self.colors,
                bg_key=self._bg_key,
                on_click=lambda _e, mk=seg.model_key: self._invoke(mk),
                photo_refs=self._legend_brand_photos,
            )
            lbl_txt = f"{seg.short_label} {format_pct(seg.ratio)}"
            fg = self.colors["accent"] if seg.is_focused else self.colors["muted"]
            lbl = tk.Label(item, text=lbl_txt, font=self._legend_font, bg=bg, fg=fg, cursor="hand2", anchor="w")
            lbl.pack(side="left")
            for w_part in (item, dot, lbl):
                w_part.bind("<Button-1>", lambda _e, mk=seg.model_key: self._invoke(mk))
            self._legend_items.append((item, dot, lbl, seg))
            self._legend_dot_ids.append(dot_id)
        if self._legend_items:
            self._layout_legend(self._legend_col_count())

    def _invoke(self, model_key: str) -> None:
        if self._on_select is not None:
            self._on_select(model_key)

    def _on_click(self, event: tk.Event) -> None:
        for x0, x1, seg in self._rects:
            if x0 <= event.x <= x1:
                self._invoke(seg.model_key)
                return

    def _on_motion(self, event: tk.Event) -> None:
        for idx, (x0, x1, seg) in enumerate(self._rects):
            if x0 <= event.x <= x1:
                if idx == self._hover_idx and self._tip.is_visible():
                    return
                self._hover_idx = idx
                shown_name = seg.display_name or format_model_display_name(seg.model)
                tip = f"{shown_name}: {format_exact_tokens(seg.total_tokens)} ({format_pct(seg.ratio)})"
                show_token_tooltip(
                    self._tip, tip, colors=self.colors, widget=self.bar,
                    x_root=event.x_root, y_root=event.y_root, font_family=self.font_family,
                )
                return
        self._hide_tooltip()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = dict(colors)
        self._hide_tooltip()
        bg = colors.get(self._bg_key, colors["card"])
        self.configure(bg=bg)
        self.bar.configure(bg=bg)
        self.legend.configure(bg=bg)
        self._redraw_bar()
        self._rebuild_legend()
