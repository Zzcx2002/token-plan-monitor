"""Animated Tk widgets for per-model Token Usage Statistics."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Mapping

from PIL import Image, ImageDraw, ImageTk

from ..metered.presentation import format_tokens
from . import motion as motion_tk
from .tk_surfaces import mix_color, shared_font
from .token_stats_charts import (
    FourSegmentTokenBar as FourSegmentTokenBar,
)
from .token_stats_charts import (
    LiveTokenSparkline as LiveTokenSparkline,
)
from .token_stats_charts import (
    ModelShareBar as ModelShareBar,
)
from .token_stats_charts import (
    _hex_rgba,
)
from .win32_display import dpi_scale

_PILL_PAD_X = 6


class AnimatedTokenCounter(tk.Frame):
    """Tabular numeric token counter with interruptible count-up and +Δ pill."""

    def __init__(
        self,
        master: tk.Misc,
        colors: Mapping[str, str],
        font_family: str,
        *,
        size: int = 16,
        bg_key: str = "card",
        fg_key: str = "text",
        formatter: Callable[[int], str] = format_tokens,
    ) -> None:
        bg = colors.get(bg_key, colors["card"])
        super().__init__(master, bg=bg, highlightthickness=0, borderwidth=0)
        self.colors: dict[str, str] = dict(colors)
        self.font_family = font_family
        self._bg_key = bg_key
        self._fg_key = fg_key
        self._formatter = formatter
        self.scale = dpi_scale(master)
        self.current_value = 0
        self.target_value = 0
        self._display_override: str | None = None
        self._delta_text = ""

        num_family = "Segoe UI" if "Segoe" in font_family else font_family
        self._font = shared_font(master, num_family, size, "bold")
        self._delta_font = shared_font(master, num_family, max(8, size - 6), "bold")

        self.value_label = tk.Label(
            self,
            text=formatter(0),
            font=self._font,
            bg=bg,
            fg=colors.get(fg_key, colors["text"]),
            anchor="w",
        )
        self.value_label.pack(side="left")

        self.delta_label = tk.Label(
            self,
            text="",
            font=self._delta_font,
            bg=colors.get("status_ok_tint", colors["card"]),
            fg=colors.get("status_ok_text", colors["success"]),
            padx=max(4, round(_PILL_PAD_X * self.scale)),
            pady=1,
        )

        self._anim = motion_tk.ValueAnimator(
            self,
            self._on_anim_frame,
            duration_ms=motion_tk.DUR_DATA,
            easing=motion_tk.ease_enter,
            initial=0.0,
        )
        self._delta_anim = motion_tk.ValueAnimator(
            self,
            self._on_delta_frame,
            duration_ms=motion_tk.DUR_FAST,
            easing=motion_tk.ease_enter,
            initial=0.0,
        )

    @property
    def display_text(self) -> str:
        return str(self.value_label.cget("text"))

    def set_value(
        self,
        raw_value: int,
        *,
        display_text: str | None = None,
        delta_text: str = "",
    ) -> None:
        target = max(0, int(raw_value))
        self.target_value = target
        self._display_override = display_text
        if motion_tk.prefers_reduced_motion() or not self.winfo_viewable():
            self._anim.snap(float(target))
        else:
            self._anim.animate_to(float(target))

        if delta_text != self._delta_text:
            self._delta_text = delta_text
            if delta_text:
                self.delta_label.configure(text=delta_text)
                if not self.delta_label.winfo_manager():
                    self.delta_label.pack(side="left", padx=(max(4, round(6 * self.scale)), 0))
                if motion_tk.prefers_reduced_motion() or not self.winfo_viewable():
                    self._delta_anim.snap(1.0)
                else:
                    self._delta_anim.animate_to(1.0)
            else:
                if motion_tk.prefers_reduced_motion() or not self.winfo_viewable():
                    self._delta_anim.snap(0.0)
                else:
                    self._delta_anim.animate_to(0.0)

    def _on_anim_frame(self, val: float) -> None:
        if not self.winfo_exists():
            return
        cur = round(val)
        self.current_value = cur
        if cur == self.target_value and self._display_override is not None:
            txt = self._display_override
        else:
            txt = self._formatter(cur)
        try:
            self.value_label.configure(text=txt)
        except tk.TclError:
            pass

    def _on_delta_frame(self, t: float) -> None:
        if not self.winfo_exists():
            return
        if t <= 0.02 and not self._delta_text:
            if self.delta_label.winfo_manager():
                self.delta_label.pack_forget()
            return
        bg_card = self.colors.get(self._bg_key, self.colors["card"])
        ok_tint = self.colors.get("status_ok_tint", bg_card)
        ok_fg = self.colors.get("status_ok_text", self.colors["success"])
        try:
            self.delta_label.configure(
                bg=mix_color(bg_card, ok_tint, t),
                fg=mix_color(bg_card, ok_fg, t),
            )
        except tk.TclError:
            pass

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = dict(colors)
        bg = colors.get(self._bg_key, colors["card"])
        fg = colors.get(self._fg_key, colors["text"])
        try:
            self.configure(bg=bg)
            self.value_label.configure(bg=bg, fg=fg)
            if self._delta_text:
                self.delta_label.configure(
                    bg=colors.get("status_ok_tint", bg),
                    fg=colors.get("status_ok_text", colors["success"]),
                )
        except tk.TclError:
            pass


class CacheHitRingBadge(tk.Canvas):
    """3x supersampled Pillow arc gauge for cache hit ratio."""

    def __init__(
        self,
        master: tk.Misc,
        colors: Mapping[str, str],
        font_family: str,
        *,
        size: int = 40,
        stroke: int = 4,
        bg_key: str = "card",
    ) -> None:
        self.scale = dpi_scale(master)
        self._px_size = max(28, round(size * self.scale))
        self._stroke = max(2, round(stroke * self.scale))
        super().__init__(
            master,
            width=self._px_size,
            height=self._px_size,
            bg=colors.get(bg_key, colors["card"]),
            highlightthickness=0,
            borderwidth=0,
        )
        self.colors: dict[str, str] = dict(colors)
        self._bg_key = bg_key
        self._ratio = 0.0
        self._photo: ImageTk.PhotoImage | None = None
        self._font = shared_font(master, font_family, 8, "bold")
        self._anim = motion_tk.ValueAnimator(
            self,
            self._on_frame,
            duration_ms=motion_tk.DUR_DATA,
            easing=motion_tk.ease_enter,
            initial=0.0,
        )
        self._draw(0.0)

    def set_ratio(self, ratio: float) -> None:
        clamped = max(0.0, min(1.0, float(ratio)))
        if abs(clamped - self._anim.target) < 1e-4 and not self._anim.is_running:
            return
        if motion_tk.prefers_reduced_motion() or not self.winfo_viewable():
            self._anim.snap(clamped)
        else:
            self._anim.animate_to(clamped)

    def _on_frame(self, val: float) -> None:
        self._ratio = val
        self._draw(val)

    def _draw(self, ratio: float) -> None:
        if not self.winfo_exists():
            return
        bg = self.colors.get(self._bg_key, self.colors["card"])
        self.delete("all")
        ss = 3
        sz = self._px_size * ss
        st = self._stroke * ss
        pad = st // 2 + 2
        img = Image.new("RGBA", (sz, sz), _hex_rgba(bg, 0))
        draw = ImageDraw.Draw(img)
        bbox = (pad, pad, sz - pad - 1, sz - pad - 1)
        draw.arc(bbox, start=0, end=360, fill=_hex_rgba(self.colors["trough"]), width=st)
        if ratio > 0.005:
            extent = max(4.0, 360.0 * min(1.0, ratio))
            arc_c = self.colors.get("metered_cache", self.colors["success"])
            draw.arc(bbox, start=-90, end=-90 + extent, fill=_hex_rgba(arc_c), width=st)
        down = img.resize((self._px_size, self._px_size), Image.Resampling.LANCZOS)
        self._photo = ImageTk.PhotoImage(down, master=self)
        self.create_image(0, 0, image=self._photo, anchor="nw")
        self.create_text(
            self._px_size / 2.0,
            self._px_size / 2.0,
            text=f"{round(ratio * 100)}%",
            font=self._font,
            fill=self.colors["text"],
            anchor="center",
        )

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = dict(colors)
        self.configure(bg=colors.get(self._bg_key, colors["card"]))
        self._draw(self._ratio)
