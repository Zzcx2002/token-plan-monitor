"""Canvas renderer for MeteredChartGeometry (cost, tokens, cache_rate)."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Mapping
from typing import Any

from ..core.appearance import installed_numeric_font
from ..core.history_chart import PLOT_HEIGHT, X_AXIS_HEIGHT, Y_AXIS_WIDTH
from ..metered.chart import (
    CostBarGeometry,
    MeteredChartGeometry,
    RatePointGeometry,
    TokenStackBarGeometry,
)
from . import motion as motion_tk
from .tk_surfaces import cached_font_families
from .win32_display import dpi_scale, work_area_for_point
from .win32_effects import apply_window_effects, hide_from_taskbar, set_rounded_region


class MeteredChartCanvas(tk.Canvas):
    """Canvas renderer for MeteredChartGeometry (cost, tokens, cache_rate)."""

    def __init__(self, master: tk.Misc, colors: Mapping[str, str], font_family: str) -> None:
        self.scale = dpi_scale(master)
        self.colors = colors
        self.font_family = font_family
        self.numeric_font = installed_numeric_font(cached_font_families(master))
        self.caption_font = tkfont.Font(root=master, family=self.numeric_font, size=8)
        self._tip_header_font = tkfont.Font(root=master, family=font_family, size=9, weight="bold")
        self._tip_detail_font = tkfont.Font(root=master, family=self.numeric_font, size=9)
        self.geometry: MeteredChartGeometry | None = None
        self._gutter = round(Y_AXIS_WIDTH * self.scale)
        self._x_scale = 1.0
        self._tooltip: tk.Toplevel | None = None
        self._tooltip_holder: tk.Frame | None = None
        self._tooltip_labels: list[tk.Label] = []
        self._crosshair_item: int | None = None
        self._crosshair_visible = False
        self._bar_targets: list[tuple[int, float, float, float, float]] = []
        self._bar_baseline = 0.0
        self._chart_sig: Any = None
        plot_height = round(PLOT_HEIGHT * self.scale)
        super().__init__(
            master,
            height=plot_height + round(X_AXIS_HEIGHT * self.scale),
            bg=colors["card"],
            highlightthickness=0,
            borderwidth=0,
        )
        self._crosshair_anim = motion_tk.ValueAnimator(
            self,
            self._on_crosshair_frame,
            duration_ms=85,
            easing=motion_tk.ease_move,
            initial=0.0,
        )
        self._bar_anim = motion_tk.ValueAnimator(
            self,
            self._on_bar_anim_frame,
            duration_ms=220,
            easing=motion_tk.ease_enter,
            initial=1.0,
        )
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", lambda _e: self.hide_tooltip())
        self.bind("<Destroy>", self._on_destroy, add=True)

    @staticmethod
    def _chart_signature(geom: MeteredChartGeometry) -> Any:
        return (
            geom.metric_key,
            geom.y_ticks,
            geom.x_ticks,
            tuple((b.y, b.height) for b in geom.cost_bars),
            tuple(b.segments for b in geom.token_bars),
            tuple((p.x, p.y) for p in geom.rate_points),
        )

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self:
            self._crosshair_anim.stop()
            self._bar_anim.stop()
            self.hide_tooltip()

    def _on_crosshair_frame(self, x: float) -> None:
        if self._crosshair_item is None or self.geometry is None or not self.winfo_exists():
            return
        ph = self.geometry.plot_height * self.scale
        try:
            self.coords(self._crosshair_item, x, 0, x, ph)
        except tk.TclError:
            pass

    def _on_bar_anim_frame(self, progress: float) -> None:
        if not self._bar_targets or not self.winfo_exists():
            return
        base = self._bar_baseline
        t = max(0.0, min(1.0, float(progress)))
        for item_id, x1, y1, x2, y2 in self._bar_targets:
            cy1 = base - (base - y1) * t
            cy2 = base - (base - y2) * t
            try:
                self.coords(item_id, x1, cy1, x2, cy2)
            except tk.TclError:
                return

    def set_chart(self, geometry: MeteredChartGeometry) -> None:
        new_sig = self._chart_signature(geometry)
        should_animate = new_sig != self._chart_sig
        self._chart_sig = new_sig
        self.geometry = geometry
        self.hide_tooltip()
        self._draw(animate_bars=should_animate)

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
        self.hide_tooltip()
        self.configure(bg=colors["card"])
        self._draw(animate_bars=False)

    def _draw(self, *, animate_bars: bool = False) -> None:
        geom = self.geometry
        if geom is None:
            return
        c, s = self.colors, self.scale
        max_tick_w = max(
            (self.caption_font.measure(label_text) for label_text, _ly in geom.y_ticks),
            default=0,
        )
        base_gutter = round(Y_AXIS_WIDTH * s)
        gutter = max(round(34 * s), max_tick_w + round(10 * s))
        self._gutter = gutter
        total_w = round(Y_AXIS_WIDTH * s + geom.plot_width)
        eff_pw = max(24.0, total_w - gutter) if gutter > base_gutter else geom.plot_width
        x_scale = eff_pw / geom.plot_width if geom.plot_width > 0 else 1.0
        self._x_scale = x_scale
        ph = geom.plot_height * s
        y_scale_f = s
        self._bar_anim.stop()
        self._crosshair_anim.stop()
        self._bar_targets.clear()
        self._bar_baseline = ph
        self._crosshair_item = None
        self._crosshair_visible = False
        self.delete("all")
        self.configure(
            width=max(1, round(gutter + eff_pw)),
            height=round((geom.plot_height + X_AXIS_HEIGHT) * s),
        )

        grid_color = c.get("chart_grid", c["border"])
        for label_text, ly in geom.y_ticks:
            sy = ly * y_scale_f
            self.create_line(gutter, sy, gutter + eff_pw, sy, fill=grid_color, tags="grid")
            self.create_text(
                gutter - 6 * s, sy, text=label_text, anchor="e",
                font=self.caption_font, fill=c["muted"], tags="ytick",
            )

        for lx, label_text in geom.x_ticks:
            sx = gutter + lx * x_scale
            self.create_text(
                sx, ph + 6 * s, text=label_text, anchor="n",
                font=self.caption_font, fill=c["muted"], tags="xtick",
            )

        if geom.budget_y is not None:
            by = geom.budget_y * y_scale_f
            self.create_line(
                gutter, by, gutter + eff_pw, by,
                fill=c["warning"], dash=(4, 3), width=max(1, round(s)), tags="budget",
            )
            if geom.budget_label:
                self.create_text(
                    gutter + eff_pw - 2 * s, max(8 * s, by - 4 * s),
                    text=geom.budget_label, anchor="se",
                    font=self.caption_font, fill=c["warning"], tags="budget",
                )

        if geom.metric_key == "cost":
            self._draw_cost_bars(geom.cost_bars, gutter, y_scale_f, x_scale)
        elif geom.metric_key == "tokens":
            self._draw_token_bars(geom.token_bars, gutter, y_scale_f, x_scale)
        else:
            self._draw_rate_line(geom.rate_points, gutter, ph, y_scale_f, x_scale)

        self._crosshair_item = self.create_line(
            0, 0, 0, ph,
            fill=c.get("crosshair", c["muted"]),
            dash=(2, 2),
            width=max(1, round(s)),
            state="hidden",
            tags="crosshair",
        )

        if (
            animate_bars
            and self._bar_targets
            and not motion_tk.prefers_reduced_motion()
            and self.winfo_viewable()
        ):
            self._bar_anim.snap(0.0)
            self._bar_anim.animate_to(1.0, duration_ms=220)
        else:
            self._bar_anim.current = self._bar_anim.target = 1.0

    def _draw_cost_bars(
        self, bars: tuple[CostBarGeometry, ...], gutter: int, ys: float, xs: float = 1.0
    ) -> None:
        c, s = self.colors, self.scale
        for bar in bars:
            x1 = gutter + bar.x * xs
            x2 = x1 + max(2.0, bar.width * xs)
            y1 = bar.y * ys
            y2 = y1 + max(1.0, bar.height * ys)
            if bar.style in ("official", "reconciled"):
                item_id = self.create_rectangle(
                    x1, y1, x2, y2, fill=c["metered_official"], outline="", tags="bar",
                )
            else:
                item_id = self.create_rectangle(
                    x1, y1, x2, y2,
                    fill=c["metered_estimate_tint"],
                    outline=c["metered_estimate"],
                    dash=(3, 2),
                    width=max(1, round(s)),
                    tags="bar",
                )
            self._bar_targets.append((item_id, x1, y1, x2, y2))

    def _draw_token_bars(
        self, bars: tuple[TokenStackBarGeometry, ...], gutter: int, ys: float, xs: float = 1.0
    ) -> None:
        c = self.colors
        layer_colors = {
            "input": c["metered_official"],
            "cache": c["metered_cache"],
            "output": c["metered_estimate"],
            "reasoning": c["metered_reasoning"],
        }
        for bar in bars:
            x1 = gutter + bar.x * xs
            x2 = x1 + max(2.0, bar.width * xs)
            for layer_key, ly, lh in bar.segments:
                y1 = ly * ys
                y2 = y1 + max(1.0, lh * ys)
                item_id = self.create_rectangle(
                    x1, y1, x2, y2,
                    fill=layer_colors.get(layer_key, c["accent"]),
                    outline="",
                    tags="bar",
                )
                self._bar_targets.append((item_id, x1, y1, x2, y2))

    def _draw_rate_line(
        self,
        points: tuple[RatePointGeometry, ...],
        gutter: int,
        ph: float,
        ys: float,
        xs: float = 1.0,
    ) -> None:
        c, s = self.colors, self.scale
        if not points:
            return
        coords: list[float] = []
        for pt in points:
            coords.extend((gutter + pt.x * xs, pt.y * ys))
        if len(points) >= 2:
            poly = [gutter + points[0].x * xs, ph, *coords, gutter + points[-1].x * xs, ph]
            self.create_polygon(poly, fill=c["metered_cache_tint"], outline="", tags="area")
            self.create_line(
                coords, fill=c["metered_cache"], width=max(2, round(1.8 * s)),
                smooth=False, tags="series",
            )
        r = max(2.5, 3 * s)
        for pt in points:
            sx, sy = gutter + pt.x * xs, pt.y * ys
            self.create_oval(sx - r, sy - r, sx + r, sy + r, fill=c["metered_cache"], outline=c["card"], tags="dot")

    def _on_motion(self, event: tk.Event) -> None:
        geom = self.geometry
        if geom is None:
            return
        local_x = event.x - self._gutter
        xs = self._x_scale
        lines: tuple[str, ...] | None = None
        hit_x: float | None = None
        if geom.metric_key == "cost" and geom.cost_bars:
            bar = min(geom.cost_bars, key=lambda b: abs((b.x + b.width / 2) * xs - local_x))
            center_x = (bar.x + bar.width / 2) * xs
            if abs(center_x - local_x) <= max(18.0, bar.width * xs):
                lines = bar.tooltip_lines
                hit_x = self._gutter + center_x
        elif geom.metric_key == "tokens" and geom.token_bars:
            bar = min(geom.token_bars, key=lambda b: abs((b.x + b.width / 2) * xs - local_x))
            center_x = (bar.x + bar.width / 2) * xs
            if abs(center_x - local_x) <= max(18.0, bar.width * xs):
                lines = bar.tooltip_lines
                hit_x = self._gutter + center_x
        elif geom.metric_key == "cache_rate" and geom.rate_points:
            pt = min(geom.rate_points, key=lambda p: abs(p.x * xs - local_x))
            pt_x = pt.x * xs
            if abs(pt_x - local_x) <= 22.0 * self.scale:
                lines = pt.tooltip_lines
                hit_x = self._gutter + pt_x

        if not lines or hit_x is None:
            self.hide_tooltip()
            return
        if self._crosshair_item is not None:
            if not self._crosshair_visible:
                self._crosshair_visible = True
                self.itemconfigure(self._crosshair_item, state="normal")
                self._crosshair_anim.snap(hit_x)
            else:
                self._crosshair_anim.animate_to(hit_x)
        self._show_tooltip(event.x_root, event.y_root, lines)

    def _show_tooltip(self, rx: int, ry: int, lines: tuple[str, ...]) -> None:
        c, s = self.colors, self.scale
        border = c.get("border_subtle", c["border"])
        try:
            newly_created = self._tooltip is None or not self._tooltip.winfo_exists()
        except tk.TclError:
            newly_created = True
        if newly_created:
            win = tk.Toplevel(self)
            win.withdraw()
            win.overrideredirect(True)
            hide_from_taskbar(win)
            win.attributes("-topmost", True)
            win.configure(background=c["card"])
            holder = tk.Frame(
                win, bg=c["card"], padx=round(8 * s), pady=round(5 * s),
                highlightthickness=1, highlightbackground=border, highlightcolor=border,
            )
            holder.pack(fill="both", expand=True)
            self._tooltip = win
            self._tooltip_holder = holder
            self._tooltip_labels = []
        tip = self._tooltip
        assert tip is not None and self._tooltip_holder is not None
        tip.configure(background=c["card"])
        self._tooltip_holder.configure(bg=c["card"], highlightbackground=border, highlightcolor=border)
        while len(self._tooltip_labels) < len(lines):
            idx = len(self._tooltip_labels)
            lbl = tk.Label(
                self._tooltip_holder,
                font=self._tip_header_font if idx == 0 else self._tip_detail_font,
                bg=c["card"],
                fg=c["text"] if idx == 0 else c["muted"],
                padx=round(2 * s),
                pady=round(1 * s),
                justify="left",
                anchor="w",
            )
            lbl.pack(anchor="w")
            self._tooltip_labels.append(lbl)
        for idx, lbl in enumerate(self._tooltip_labels):
            if idx < len(lines):
                lbl.configure(
                    text=lines[idx],
                    font=self._tip_header_font if idx == 0 else self._tip_detail_font,
                    bg=c["card"],
                    fg=c["text"] if idx == 0 else c["muted"],
                )
                if not lbl.winfo_manager():
                    lbl.pack(anchor="w")
            else:
                lbl.pack_forget()
        tip.update_idletasks()
        tw = tip.winfo_reqwidth()
        th = tip.winfo_reqheight()
        (left, top, right, bottom), _ = work_area_for_point(self, rx, ry)
        margin = round(8 * s)
        x = rx + round(12 * s)
        if x + tw > right - margin:
            x = max(left + margin, rx - tw - round(12 * s))
        x = max(left + margin, min(right - tw - margin, x))
        y = max(top + margin, min(bottom - th - margin, ry - th - round(10 * s)))
        tip.geometry(f"+{int(x)}+{int(y)}")
        if newly_created:
            if not motion_tk.prefers_reduced_motion():
                try:
                    tip.attributes("-alpha", 0.0)
                except tk.TclError:
                    pass
            tip.deiconify()
            apply_window_effects(tip, c["surface"], glass=False)
            set_rounded_region(tip, round(8 * s), width=tw, height=th)
            motion_tk.fade_in_overlay(tip, duration_ms=90)
        else:
            tip.deiconify()
            set_rounded_region(tip, round(8 * s), width=tw, height=th)

    def hide_tooltip(self) -> None:
        self._crosshair_anim.stop()
        self._crosshair_visible = False
        if self._crosshair_item is not None:
            try:
                if self.winfo_exists():
                    self.itemconfigure(self._crosshair_item, state="hidden")
            except tk.TclError:
                pass
        if self._tooltip is not None:
            motion_tk.cancel_window_fade(self._tooltip)
            try:
                self._tooltip.destroy()
            except tk.TclError:
                pass
            self._tooltip = None
            self._tooltip_holder = None
            self._tooltip_labels.clear()
