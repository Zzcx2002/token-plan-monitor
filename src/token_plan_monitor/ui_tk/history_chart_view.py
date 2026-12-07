"""Tk Canvas chart view and hover tooltip for usage history."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Mapping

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
from .win32_display import dpi_scale
from .win32_effects import hide_from_taskbar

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
        self.caption_font = tkfont.Font(root=master, family=font_family, size=8)
        self.endpoint_font = tkfont.Font(root=master, family=font_family, size=8, weight="bold")
        self.geometry: ChartGeometry | None = None
        self.unit_label = ""
        self._gutter = round(Y_AXIS_WIDTH * self.scale)
        self._tooltip: tk.Toplevel | None = None
        self._tooltip_holder: tk.Frame | None = None
        self._tooltip_labels: list[tk.Label] = []
        plot_height = round(PLOT_HEIGHT * self.scale)
        super().__init__(
            master,
            height=plot_height + round(X_AXIS_HEIGHT * self.scale),
            bg=colors["card"],
            highlightthickness=0,
            borderwidth=0,
        )
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", lambda event: self.hide_tooltip())
        self.bind("<Destroy>", lambda event: self.hide_tooltip() if event.widget is self else None, add=True)

    # ------------------------------------------------------------- rendering
    def set_chart(self, geometry: ChartGeometry, unit_label: str) -> None:
        self.geometry = geometry
        self.unit_label = unit_label
        self.hide_tooltip()
        self._draw()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
        self.configure(bg=colors["card"])
        self._draw()

    def _draw(self) -> None:
        geometry = self.geometry
        if geometry is None:
            return
        c, s = self.colors, self.scale
        gutter = self._gutter
        plot_width, plot_height = geometry.plot_width, geometry.plot_height
        self.delete("all")
        self.configure(width=max(1, round(gutter + plot_width)))

        def role(name: str) -> str:
            return c[_ROLE_KEYS[name]]

        for percent, y in geometry.y_ticks:
            self.create_line(
                gutter, y, gutter + plot_width, y, fill=role("grid"), tags="grid",
            )
            self.create_text(
                gutter - 6 * s, y, text=f"{percent:.0f}", anchor="e",
                font=self.caption_font, fill=c["muted"], tags="ytick",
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
                anchor="n", font=self.caption_font, fill=c["muted"], tags="xtick",
            )
        self.create_text(
            gutter + plot_width, max(0, geometry.threshold_y - 14 * s),
            text=history_threshold_label(geometry.threshold_percent),
            anchor="ne", font=self.caption_font, fill=role("threshold"),
            tags="threshold-label",
        )
        if geometry.latest is not None:
            cx = gutter + x_scale(
                geometry.latest.queried_at, geometry.range_start,
                geometry.range_end, plot_width,
            )
            remaining = remaining_percent(geometry.latest.used_percent)
            cy = y_scale(remaining, plot_height)
            self.create_oval(
                cx - 6 * s, cy - 6 * s, cx + 6 * s, cy + 6 * s,
                fill=role("ring"), outline="", tags="endpoint-ring",
            )
            self.create_oval(
                cx - 4 * s, cy - 4 * s, cx + 4 * s, cy + 4 * s,
                fill=role("series"), outline="", tags="endpoint",
            )
            text = f"{remaining:.1f}%"
            left = cx + 8 * s
            anchor = "w"
            if left + self.endpoint_font.measure(text) > gutter + plot_width:
                left, anchor = cx - 8 * s, "e"
            top = cy - 16 * s
            if top < 0:
                top = min(cy + 8 * s, plot_height - 12 * s)
            self.create_text(
                left, top, text=text, anchor=anchor, font=self.endpoint_font,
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
        crosshair_x = self._gutter + x_scale(
            sample.queried_at, geometry.range_start, geometry.range_end,
            geometry.plot_width,
        )
        self.coords(
            "crosshair", crosshair_x, 0, crosshair_x, geometry.plot_height,
        )
        self.itemconfigure("crosshair", state="normal")
        lines = history_tooltip_lines(sample, self.unit_label)
        self._show_tooltip(lines, int(self.winfo_rootx() + crosshair_x), event.y_root)

    def _show_tooltip(
        self, lines: tuple[str, ...], anchor_x: int, pointer_y: int
    ) -> None:
        c = self.colors
        if self._tooltip is None:
            tip = tk.Toplevel(self)
            tip.withdraw()
            tip.overrideredirect(True)
            hide_from_taskbar(tip)
            tip.attributes("-topmost", True)
            tip.configure(background=c["card"])
            border = c.get("border_subtle", c["border"])
            holder = tk.Frame(
                tip, bg=c["card"], highlightthickness=1,
                highlightbackground=border, highlightcolor=border,
                padx=8, pady=5,
            )
            holder.pack(fill="both", expand=True)
            self._tooltip = tip
            self._tooltip_holder = holder
            self._tooltip_labels = []
        # The line count only changes between percent-only and absolute plans;
        # rebuild the labels then, otherwise just re-point the text in place.
        if len(self._tooltip_labels) != len(lines):
            for label in self._tooltip_labels:
                label.destroy()
            self._tooltip_labels = []
            for index, line in enumerate(lines):
                label = tk.Label(
                    self._tooltip_holder, text=line, justify="left",
                    padx=2, pady=1, bg=c["card"],
                    fg=c["text"] if index == 0 else c["muted"],
                    font=(self.font_family, 9,
                          "bold" if index == 0 else "normal"),
                )
                label.pack(anchor="w")
                self._tooltip_labels.append(label)
        else:
            for label, line in zip(self._tooltip_labels, lines):
                label.configure(text=line)
        self._tooltip.update_idletasks()
        width = self._tooltip.winfo_reqwidth()
        x = anchor_x + 12
        screen_width = self.winfo_screenwidth()
        if x + width > screen_width - 8:
            x = max(8, anchor_x - width - 12)
        y = max(8, pointer_y - self._tooltip.winfo_reqheight() - 10)
        self._tooltip.geometry(f"+{int(x)}+{int(y)}")
        self._tooltip.deiconify()

    def hide_tooltip(self) -> None:
        if self._tooltip is not None:
            try:
                self._tooltip.destroy()
            except tk.TclError:
                pass
            self._tooltip = None
            self._tooltip_holder = None
            self._tooltip_labels = []
        if self.geometry is not None:
            try:
                self.itemconfigure("crosshair", state="hidden")
            except tk.TclError:
                pass
