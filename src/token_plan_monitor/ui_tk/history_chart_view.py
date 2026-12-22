"""Tk Canvas chart view and hover tooltip for usage history."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Mapping
from typing import Any

from ..core.history_chart import (
    PLOT_HEIGHT,
    SAMPLE_HIT_DISTANCE,
    X_AXIS_HEIGHT,
    Y_AXIS_WIDTH,
    ChartGeometry,
    nearest_sample,
    x_scale,
    y_scale,
)
from ..core.presentation import (
    HISTORY_RESET_LABEL,
    history_axis_time,
    history_threshold_label,
    history_tooltip_lines,
    remaining_percent,
)
from . import motion as motion_tk
from .overlay_utils import HoverTooltip
from .resize_coordinator import get_resize_coordinator, is_live_resizing
from .typography import font_tuple, make_font_bundle, px_size, role_font
from .win32_display import dpi_scale

#: Chart color role -> Tk theme color key. The Tk palette has no dedicated
#: chart tokens, so the roles map onto the existing semantic colors.
_ROLE_KEYS = {
    "series": "accent",
    "area": "chart_area",
    "grid": "chart_grid",
    "reset": "chart_grid",
    "threshold": "warning",
    "crosshair": "muted",
    "ring": "card",
}


def flatten(points: list[tuple[float, float]]) -> list[float]:
    return [coordinate for point in points for coordinate in point]


class HistoryChart(tk.Canvas):
    """One window's used-percent curve, painted from a ``ChartGeometry``.

    The plot origin sits at ``(gutter, 0)`` so the y-axis labels live inside
    the same canvas, mirroring the macOS ``ChartView`` frame layout. The hover
    tooltip is a private override-redirect Toplevel: ``tk_containers.Tooltip``
    is an enter/leave widget with static text, while chart hover needs
    per-position content following the crosshair, the same split macOS uses.
    """

    def __init__(self, master: tk.Misc, colors: Mapping[str, str], font_family: str):
        self.scale = dpi_scale(master)
        self.colors = colors
        self.font_family = font_family
        self.geometry: ChartGeometry | None = None
        self.unit_label = ""
        self._gutter = round(Y_AXIS_WIDTH * self.scale)
        self._hover_tip = HoverTooltip(self)
        self._tooltip: tk.Toplevel | None = None
        self._tooltip_labels: list[tk.Label] = []
        self._hovered_sample_key: Any = None
        self._crosshair_visible = False
        self._crosshair_x: float | None = None
        plot_height = round(PLOT_HEIGHT * self.scale)
        super().__init__(
            master,
            height=plot_height + round(X_AXIS_HEIGHT * self.scale),
            bg=colors["card"],
            highlightthickness=0,
            borderwidth=0,
        )
        self._bundle = make_font_bundle(font_family, master)
        self.numeric_font_family = self._bundle.numeric
        self.axis_font = tkfont.Font(root=master, family=self._bundle.numeric, size=px_size(11, self.scale))
        self.caption_font = role_font(master, self._bundle, "micro", self.scale)
        self.endpoint_font = tkfont.Font(
            root=master, family=self._bundle.numeric, size=px_size(11, self.scale), weight="bold",
        )
        self._crosshair_anim = motion_tk.ValueAnimator(
            self,
            self._on_crosshair_frame,
            duration_ms=85,
            easing=motion_tk.ease_move,
            initial=0.0,
        )
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", lambda event: self.hide_tooltip())
        self.bind("<Destroy>", lambda event: self.hide_tooltip() if event.widget is self else None, add=True)

    # ------------------------------------------------------------- rendering
    def set_chart(self, geometry: ChartGeometry, unit_label: str) -> None:
        self.geometry = geometry
        self.unit_label = unit_label
        self.hide_tooltip()
        if is_live_resizing(self):
            coord = get_resize_coordinator(self, create=False)
            if coord is not None:
                coord.schedule_stage_b(("hist_chart", id(self)), self._draw)
                return
        self._draw()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
        self.hide_tooltip()
        self.configure(bg=colors["card"])
        self._draw()

    def _on_crosshair_frame(self, x: float) -> None:
        self._crosshair_x = x
        if self.geometry is None or not self.winfo_exists():
            return
        try:
            self.coords("crosshair", x, 0, x, self.geometry.plot_height)
        except tk.TclError:
            pass

    def _draw(self) -> None:
        geometry = self.geometry
        if geometry is None:
            return
        self._crosshair_anim.stop()
        self._crosshair_visible = False
        c, s = self.colors, self.scale
        gutter = self._gutter
        plot_width, plot_height = geometry.plot_width, geometry.plot_height
        self.delete("all")
        self.configure(width=max(1, round(gutter + plot_width)))

        def role(name: str) -> str:
            return c[_ROLE_KEYS[name]]

        tick_fg = c.get("text_tertiary", c["muted"])
        for percent, y in geometry.y_ticks:
            self.create_line(
                gutter, y, gutter + plot_width, y, fill=role("grid"), tags="grid",
            )
            self.create_text(
                gutter - 6 * s, y, text=f"{percent:.0f}", anchor="e",
                font=self.axis_font, fill=tick_fg, tags="ytick",
            )
        # One line + area pair per cycle; a reset is always a broken path.
        for cycle in geometry.cycles:
            if len(cycle.points) < 2:
                continue
            points = [(gutter + x, y) for x, y in cycle.points]
            first, last = points[0], points[-1]
            area_points = points + [
                (last[0], plot_height), (first[0], plot_height),
            ]
            self.create_polygon(
                flatten(area_points), fill=role("area"), outline="", tags="area",
            )
            self.create_line(
                flatten(points), fill=role("series"),
                width=max(1, round(2 * s)), capstyle="round",
                joinstyle="round", tags="series",
            )
        # Dashes read "reference line"; the solid grid never dashes.
        self.create_line(
            gutter, geometry.threshold_y, gutter + plot_width, geometry.threshold_y,
            fill=role("threshold"), width=max(1, round(s)),
            dash=(round(5 * s), round(4 * s)), tags="threshold",
        )
        for x, show_caption in geometry.reset_marks:
            self.create_line(
                gutter + x, 0, gutter + x, plot_height,
                fill=role("reset"), width=max(1, round(s)), tags="reset",
            )
            if show_caption:
                # Right-aligned LEFT of the hairline so the new cycle's line
                # never crosses the caption.
                self.create_text(
                    gutter + x - 3 * s, plot_height - 13 * s,
                    text=HISTORY_RESET_LABEL, anchor="e",
                    font=self.caption_font, fill=c["muted"], tags="reset-caption",
                )
        for x, moment in geometry.x_ticks:
            self.create_text(
                gutter + x, plot_height + 3 * s,
                text=history_axis_time(moment, geometry.range_key),
                anchor="n", font=self.axis_font, fill=tick_fg, tags="xtick",
            )

        endpoint_geom: tuple[float, float, float, float, str, str, float] | None = None
        if geometry.latest is not None:
            cx = gutter + x_scale(
                geometry.latest.queried_at, geometry.range_start,
                geometry.range_end, plot_width,
            )
            remaining = remaining_percent(geometry.latest.used_percent)
            cy = y_scale(remaining, plot_height)
            ep_text = f"{remaining:.1f}%"
            ep_w = self.endpoint_font.measure(ep_text)
            left = cx + 8 * s
            anchor = "w"
            if left + ep_w > gutter + plot_width:
                left, anchor = cx - 8 * s, "e"
            top = cy - 16 * s
            if top < 0:
                top = min(cy + 8 * s, plot_height - 12 * s)
            ep_right = (left + ep_w) if anchor == "w" else left
            endpoint_geom = (cx, cy, left, top, anchor, ep_text, max(cx + 6 * s, ep_right))

        thresh_text = history_threshold_label(geometry.threshold_percent)
        thresh_w = self.caption_font.measure(thresh_text)
        above_y = max(0.0, geometry.threshold_y - 14 * s)
        below_y = min(max(0.0, plot_height - 13 * s), geometry.threshold_y + 3 * s)
        thresh_y = above_y
        if endpoint_geom is not None:
            _cx, cy, _left, ep_top, _anchor, _ep_text, ep_right_edge = endpoint_geom
            near_right = ep_right_edge >= gutter + plot_width - thresh_w - 6 * s
            if near_right:
                min_gap = 14 * s
                above_center = above_y + 6 * s
                if abs(above_center - ep_top) < min_gap or abs(above_center - cy) < min_gap:
                    cand_below = min(max(0.0, plot_height - 13 * s), max(below_y, cy + 8 * s))
                    cand_high = max(0.0, min(ep_top, cy) - 18 * s)
                    candidates = (above_y, below_y, cand_below, cand_high)
                    thresh_y = max(
                        candidates,
                        key=lambda y_pos: min(abs((y_pos + 6 * s) - ep_top), abs((y_pos + 6 * s) - cy)),
                    )

        self.create_text(
            gutter + plot_width, thresh_y,
            text=thresh_text,
            anchor="ne", font=self.caption_font, fill=role("threshold"),
            tags="threshold-label",
        )
        if endpoint_geom is not None:
            cx, cy, left, top, anchor, ep_text, _ep_right = endpoint_geom
            self.create_oval(
                cx - 6 * s, cy - 6 * s, cx + 6 * s, cy + 6 * s,
                fill=role("ring"), outline="", tags="endpoint-ring",
            )
            self.create_oval(
                cx - 4 * s, cy - 4 * s, cx + 4 * s, cy + 4 * s,
                fill=role("series"), outline="", tags="endpoint",
            )
            self.create_text(
                left, top, text=ep_text, anchor=anchor, font=self.endpoint_font,
                fill=c["text"], tags="endpoint-label",
            )
        # The crosshair stays hidden until the hover lands on a real sample.
        self.create_line(
            0, 0, 0, plot_height, fill=role("crosshair"),
            width=max(1, round(s)), state="hidden", tags="crosshair",
        )

    # ----------------------------------------------------------------- hover
    def tooltip_lines_at(self, x_plot: float) -> tuple[str, ...] | None:
        """Pure readout for the crosshair position (smokes call this directly)."""
        if self.geometry is None:
            return None
        sample = nearest_sample(self.geometry, x_plot, hit_distance=SAMPLE_HIT_DISTANCE * self.scale)
        if sample is None:
            return None
        return history_tooltip_lines(sample, self.unit_label)

    def _on_motion(self, event: tk.Event) -> None:
        geometry = self.geometry
        if geometry is None:
            return
        x_plot = event.x - self._gutter
        sample = nearest_sample(geometry, x_plot, hit_distance=SAMPLE_HIT_DISTANCE * self.scale)
        if sample is None or not (0 <= event.y <= geometry.plot_height):
            self.hide_tooltip()
            return
        sample_key = (sample.queried_at, getattr(sample, "used_percent", None))
        if (
            sample_key == self._hovered_sample_key
            and self._tooltip is not None
            and self._tooltip.winfo_exists()
        ):
            return
        self._hovered_sample_key = sample_key
        crosshair_x = self._gutter + x_scale(
            sample.queried_at, geometry.range_start, geometry.range_end,
            geometry.plot_width,
        )
        if not self._crosshair_visible:
            self._crosshair_visible = True
            self._crosshair_anim.snap(crosshair_x)
            self.itemconfigure("crosshair", state="normal")
        else:
            self._crosshair_anim.animate_to(crosshair_x)
        lines = history_tooltip_lines(sample, self.unit_label)
        self._show_tooltip(lines, int(self.winfo_rootx() + crosshair_x), event.y_root)

    def _show_tooltip(
        self, lines: tuple[str, ...], anchor_x: int, pointer_y: int
    ) -> None:
        s = self.scale
        self._tooltip = self._hover_tip.show(
            lines,
            colors=self.colors,
            scale=s,
            header_font=font_tuple(self._bundle, "caption_bold", s),
            detail_font=font_tuple(self._bundle, "caption_num", s),
            anchor_x=anchor_x,
            anchor_y=pointer_y,
            holder_padx=max(6, round(10 * s)),
            holder_pady=max(4, round(6 * s)),
            label_padx=max(1, round(2 * s)),
            label_pady=max(1, round(1 * s)),
            margin=round(8 * s),
            offset_x=round(12 * s),
            offset_y=round(10 * s),
            rounded_radius=8,
            fade_ms=90,
            use_effects=True,
        )
        self._tooltip_labels = self._hover_tip.labels

    def hide_tooltip(self) -> None:
        self._hovered_sample_key = None
        self._crosshair_anim.stop()
        self._crosshair_visible = False
        self._hover_tip.hide()
        self._tooltip = None
        self._tooltip_labels = []
        if self.geometry is not None:
            try:
                self.itemconfigure("crosshair", state="hidden")
            except tk.TclError:
                pass
