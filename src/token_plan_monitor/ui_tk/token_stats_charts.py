"""Animated chart and breakdown bar widgets for Token Usage Statistics."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Mapping, Sequence
from math import sqrt

from PIL import Image, ImageDraw, ImageTk

from ..core.brand_icons import model_brand_icon
from ..core.model_display import format_model_display_name
from ..metered.presentation import format_tokens
from ..metered.token_presentation import (
    ModelShareSegmentSpec,
    TokenSegmentSpec,
    TokenSparklineBarGeometry,
    TokenSparklineGeometry,
    build_token_sparkline_geometry,
    format_exact_tokens,
    format_pct,
)
from ..metered.token_stats import TokenStatsSnapshot
from . import motion as motion_tk
from .brand_icons import attach_legend_brand_icon
from .overlay_utils import HoverTooltip
from .tk_icons import dot_image
from .tk_surfaces import fit_text, mix_color
from .typography import make_font_bundle, role_font
from .win32_display import dpi_scale


def _hex_rgba(color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    c = color.lstrip("#")
    if len(c) == 6:
        return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), alpha
    return 0, 122, 255, alpha


def show_token_tooltip(
    tip: HoverTooltip,
    text: str,
    *,
    colors: Mapping[str, str],
    widget: tk.Misc,
    x_root: int,
    y_root: int,
    font_family: str,
) -> tk.Toplevel | None:
    """Show a themed token tooltip anchored to the pointer using HoverTooltip's API."""
    scale = dpi_scale(widget)
    bundle = make_font_bundle(font_family, widget)
    return tip.show(
        (text,),
        colors=colors,
        scale=scale,
        header_font=role_font(widget, bundle, "micro", scale),
        anchor_x=x_root,
        anchor_y=y_root,
        label_padx=round(8 * scale),
        label_pady=round(4 * scale),
        fade_ms=0,
        use_effects=False,
    )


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
        self._tip = HoverTooltip(self)

        self._anim = motion_tk.ValueAnimator(
            self,
            self._on_anim,
            duration_ms=motion_tk.DUR_DATA,
            easing=motion_tk.ease_enter,
            initial=1.0,
        )
        self.bind("<Configure>", lambda _e: self._redraw())
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", lambda _e: self._hide_tooltip())
        self.bind("<Unmap>", lambda _e: self._hide_tooltip())
        self.bind("<Destroy>", self._on_destroy)

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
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

        if not hasattr(self, "tk"):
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
        self.bar.pack(fill="x")
        self.bar.bind("<Configure>", lambda _e: self._redraw_bar())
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

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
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


class LiveTokenSparkline(tk.Canvas):
    """Dual-mode stacked bar sparkline with 220ms rise animation and 85ms hover crosshair."""

    def __init__(
        self,
        master: tk.Misc,
        colors: Mapping[str, str],
        font_family: str,
        *,
        height: int = 104,
        bg_key: str = "card",
    ) -> None:
        self.scale = dpi_scale(master)
        super().__init__(
            master,
            height=max(72, round(height * self.scale)),
            bg=colors.get(bg_key, colors["card"]),
            highlightthickness=0,
            borderwidth=0,
        )
        self.colors: dict[str, str] = dict(colors)
        self.font_family = font_family
        self._bg_key = bg_key
        self._mode = "dimension"
        self._snap: TokenStatsSnapshot | None = None
        self._geom: TokenSparklineGeometry | None = None
        self._rise = 1.0
        self._hover_idx: int | None = None
        self._crosshair_x = 0.0
        self._last_crosshair_x: float | None = None
        self._crosshair_alpha = 0.0
        self._bundle = make_font_bundle(font_family, master)
        self._axis_font = role_font(master, self._bundle, "micro", self.scale)
        self._tip = HoverTooltip(self)

        self._rise_anim = motion_tk.ValueAnimator(
            self, self._on_rise, duration_ms=motion_tk.DUR_MOVE, easing=motion_tk.ease_enter, initial=1.0,
        )
        self._hover_anim = motion_tk.ValueAnimator(
            self, self._on_hover_anim, duration_ms=85, easing=motion_tk.ease_enter, initial=0.0,
        )
        self.bind("<Configure>", lambda _e: self._rebuild_and_draw(animate=False))
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Unmap>", self._on_leave)
        self.bind("<Destroy>", self._on_destroy)

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            self._hover_idx = None
            self._last_crosshair_x = None
            self._tip.hide()

    def set_mode(self, mode: str) -> None:
        m = "model" if mode == "model" else "dimension"
        if m == self._mode:
            return
        self._mode = m
        self._rebuild_and_draw(animate=True)

    def set_snapshot(self, snap: TokenStatsSnapshot | None, *, mode: str | None = None) -> None:
        next_mode = ("model" if mode == "model" else "dimension") if mode is not None else self._mode
        if snap is None and self._snap is None and next_mode == self._mode:
            return
        if (
            snap is not None
            and self._snap is not None
            and next_mode == self._mode
            and (snap.buckets, snap.range_key, snap.model_filter, snap.source_filter)
            == (self._snap.buckets, self._snap.range_key, self._snap.model_filter, self._snap.source_filter)
        ):
            return
        animate = self._snap is None or next_mode != self._mode or (
            snap is not None
            and (snap.range_key, snap.model_filter, snap.source_filter)
            != (self._snap.range_key, self._snap.model_filter, self._snap.source_filter)
        )
        self._mode = next_mode
        self._snap = snap
        self._rebuild_and_draw(animate=animate)

    def _rebuild_and_draw(self, *, animate: bool) -> None:
        if not self.winfo_exists():
            return
        w = max(120, self.winfo_width())
        h = max(72, self.winfo_height())
        if self._snap is None:
            self._geom = None
            self._draw()
            return
        self._geom = build_token_sparkline_geometry(self._snap, float(w), float(h), mode=self._mode)
        if animate and not motion_tk.prefers_reduced_motion() and self.winfo_viewable():
            self._rise_anim.current = 0.0
            self._rise_anim.animate_to(1.0)
        else:
            self._rise_anim.snap(1.0)

    def _on_rise(self, val: float) -> None:
        self._rise = val
        self._draw()

    def _on_hover_anim(self, val: float) -> None:
        self._crosshair_alpha = val
        self._draw_crosshair()

    def _draw(self) -> None:
        if not self.winfo_exists():
            return
        self._axis_font = role_font(self, self._bundle, "micro", self.scale)
        self.delete("all")
        geom = self._geom
        if geom is None or not geom.bars:
            return
        grid_c = self.colors.get("chart_grid", self.colors["border_subtle"])
        mid_y = (geom.plot_top + geom.plot_bottom) / 2.0
        self.create_line(geom.plot_left, geom.plot_bottom, geom.plot_right, geom.plot_bottom, fill=grid_c)
        self.create_line(geom.plot_left, mid_y, geom.plot_right, mid_y, fill=grid_c, dash=(2, 3))

        rise = self._rise
        for bar in geom.bars:
            if not bar.slices:
                self.create_rectangle(
                    bar.x0, geom.plot_bottom - 1.5, bar.x1, geom.plot_bottom,
                    fill=self.colors["trough"], outline="",
                )
                continue
            for sl in bar.slices:
                y1 = geom.plot_bottom - (geom.plot_bottom - sl.y1) * rise
                y0 = geom.plot_bottom - (geom.plot_bottom - sl.y0) * rise
                fill = self.colors.get(sl.win_color_key, self.colors["accent"])
                self.create_rectangle(bar.x0, y0, bar.x1, y1, fill=fill, outline="")

        n = len(geom.bars)
        tick_fg = self.colors.get("text_tertiary", self.colors["muted"])
        label_indices = sorted({0, n // 2, n - 1}) if n >= 3 else list(range(n))
        for idx in label_indices:
            bar = geom.bars[idx]
            anchor = "w" if idx == 0 else ("e" if idx == n - 1 else "center")
            lx = bar.x0 if idx == 0 else (bar.x1 if idx == n - 1 else (bar.x0 + bar.x1) / 2.0)
            self.create_text(
                lx, geom.plot_bottom + 4, text=fit_text(bar.label, self._axis_font, 54.0 * self.scale),
                font=self._axis_font, fill=tick_fg, anchor=f"n{anchor}" if anchor != "center" else "n",
            )
        if geom.max_value > 0:
            s = self.scale
            max_txt = format_tokens(geom.max_value)
            pad_x, pad_y = 3.0 * s, 1.0 * s
            tw = self._axis_font.measure(max_txt)
            th = self._axis_font.metrics("linespace")
            tx = geom.plot_left + 1.0 * s
            ty = max(1.0 * s, geom.plot_top - 1.0 * s)
            bg_c = self.colors.get(self._bg_key, self.colors["card"])
            self.create_rectangle(
                tx - pad_x, ty, tx + tw + pad_x, ty + th + pad_y,
                fill=bg_c, outline="",
            )
            self.create_text(
                tx, ty, text=max_txt,
                font=self._axis_font, fill=tick_fg, anchor="nw",
            )
        self._draw_crosshair()

    def _draw_crosshair(self) -> None:
        self.delete("crosshair")
        geom = self._geom
        if self._crosshair_alpha <= 0.02:
            if self._hover_anim.target <= 0.02:
                self._hover_idx = None
                self._last_crosshair_x = None
            return
        x = self._last_crosshair_x if self._last_crosshair_x is not None else self._crosshair_x
        if geom is None or (self._hover_idx is None and self._last_crosshair_x is None):
            return
        bg = self.colors.get(self._bg_key, self.colors["card"])
        line_c = mix_color(bg, self.colors["accent"], 0.65 * self._crosshair_alpha)
        self.create_line(
            x, geom.plot_top, x, geom.plot_bottom,
            fill=line_c, width=1, tags=("crosshair",),
        )

    def _hit_bar(self, x: float) -> TokenSparklineBarGeometry | None:
        geom = self._geom
        if geom is None or not geom.bars:
            return None
        return min(geom.bars, key=lambda b: abs(((b.x0 + b.x1) / 2.0) - x))

    def _on_motion(self, event: tk.Event) -> None:
        bar = self._hit_bar(float(event.x))
        if bar is None:
            self._on_leave(event)
            return
        if bar.index == self._hover_idx and self._tip.is_visible():
            return
        self._hover_idx = bar.index
        self._crosshair_x = (bar.x0 + bar.x1) / 2.0
        self._last_crosshair_x = self._crosshair_x
        if motion_tk.prefers_reduced_motion():
            self._hover_anim.snap(1.0)
        else:
            self._hover_anim.animate_to(1.0)
        show_token_tooltip(
            self._tip, bar.tooltip_text, colors=self.colors, widget=self,
            x_root=event.x_root, y_root=event.y_root, font_family=self.font_family,
        )

    def _on_leave(self, _event: tk.Event | None = None) -> None:
        self._tip.hide()
        if motion_tk.prefers_reduced_motion():
            self._hover_anim.snap(0.0)
        else:
            self._hover_anim.animate_to(0.0)

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = dict(colors)
        self._hover_idx = None
        self._last_crosshair_x = None
        self._crosshair_alpha = 0.0
        self._hover_anim.stop()
        self._tip.hide()
        self.configure(bg=colors.get(self._bg_key, colors["card"]))
        self._draw()
