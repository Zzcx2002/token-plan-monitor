"""Live stacked-bar token sparkline and shared tooltip helper for Token Usage Statistics."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Mapping

from ..metered.presentation import format_tokens
from ..metered.token_presentation import (
    TokenSparklineBarGeometry,
    TokenSparklineGeometry,
    build_token_sparkline_geometry,
)
from ..metered.token_stats import TokenStatsSnapshot
from . import motion as motion_tk
from .overlay_utils import HoverTooltip
from .resize_coordinator import get_resize_coordinator, is_live_resizing
from .tk_surfaces import fit_text, mix_color
from .typography import make_font_bundle, role_font
from .win32_display import dpi_scale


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
        self._axis_font_scale = self.scale
        self._cfg_after: str | None = None
        self._tip = HoverTooltip(self)

        self._rise_anim = motion_tk.ValueAnimator(
            self, self._on_rise, duration_ms=motion_tk.DUR_MOVE, easing=motion_tk.ease_enter, initial=1.0,
        )
        self._hover_anim = motion_tk.ValueAnimator(
            self, self._on_hover_anim, duration_ms=85, easing=motion_tk.ease_enter, initial=0.0,
        )
        self.bind("<Configure>", self._on_configure)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Unmap>", self._on_leave)
        self.bind("<Destroy>", self._on_destroy)

    def _on_configure(self, _event: tk.Event) -> None:
        if is_live_resizing(self):
            if self._cfg_after is not None:
                try:
                    self.after_cancel(self._cfg_after)
                except tk.TclError:
                    pass
                self._cfg_after = None
            coord = get_resize_coordinator(self, create=False)
            if coord is not None:
                coord.schedule_stage_b(("sparkline", id(self)), self._stage_b_rebuild)
            return
        if self._cfg_after is None:
            try:
                self._cfg_after = self.after(33, self._flush_configure)
            except tk.TclError:
                self._cfg_after = None

    def _flush_configure(self) -> None:
        self._cfg_after = None
        if self.winfo_exists() and not is_live_resizing(self):
            self._rebuild_and_draw(animate=False)

    def _stage_b_rebuild(self) -> None:
        self._cfg_after = None
        if self.winfo_exists():
            self._rebuild_and_draw(animate=False)

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            if self._cfg_after is not None:
                try:
                    self.after_cancel(self._cfg_after)
                except tk.TclError:
                    pass
                self._cfg_after = None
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
        if self._axis_font is None or abs(getattr(self, "_axis_font_scale", self.scale) - self.scale) >= 1e-3:
            self._axis_font = role_font(self, self._bundle, "micro", self.scale)
            self._axis_font_scale = self.scale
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
