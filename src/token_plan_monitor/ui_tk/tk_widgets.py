"""Reusable custom Canvas widgets for the Windows Tk shell."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Mapping
from typing import Any

from PIL import ImageTk

from ..core.appearance import DARK, LIGHT, installed_numeric_font
from . import motion as motion_tk
from .aa_text import clear_aa_text_meta, draw_canvas_text, measure_canvas_text, update_canvas_text
from .resize_coordinator import get_resize_coordinator, is_live_resizing
from .tk_icons import dot_image, phase_icon_image
from .tk_surfaces import (
    cached_font_families,
    mix_color,
    pill_photo,
    progress_bar_image,
    quota_ring_image,
    rounded_photo,
)
from .typography import font_tuple, make_font_bundle, role_font
from .win32_display import dpi_scale


class QuotaRing(tk.Canvas):
    def __init__(
        self,
        master: tk.Misc,
        diameter: int,
        stroke: int,
        background: str,
        *,
        bg_key: str = "card",
        value_font: tkfont.Font | None = None,
        unit_font: tkfont.Font | None = None,
        colors: Mapping[str, str] | None = None,
    ):
        super().__init__(
            master, width=diameter, height=diameter, background=background, borderwidth=0, highlightthickness=0,
        )
        self.diameter, self.stroke, self._bg_key, self.colors = diameter, stroke, bg_key, colors
        self._ring_image = self._photo = self._ring_item = self._value_text = self._value_color = self._unit_color = None
        self._value_font, self._unit_font = value_font, unit_font
        self._fit_value_font = self._fit_unit_font = self._value_item = self._unit_item = self._render_args = None
        self._aa_photos: list[Any] = []
        self._has_value = False
        self._animator = motion_tk.ValueAnimator(
            self, self._on_anim_frame, duration_ms=motion_tk.DUR_DATA, easing=motion_tk.ease_enter
        )

    def _ensure_value_fonts(self) -> tuple[tkfont.Font, tkfont.Font]:
        if self._value_font is None or self._unit_font is None:
            numeric = installed_numeric_font(cached_font_families(self))
            v_px = max(10, round(self.diameter * 0.22))
            u_px = max(8, round(self.diameter * 0.145))
            self._value_font = tkfont.Font(root=self, family=numeric, size=-v_px, weight="bold")
            self._unit_font = tkfont.Font(root=self, family=numeric, size=-u_px, weight="normal")
        return self._value_font, self._unit_font

    def resize(self, diameter: int, stroke: int) -> None:
        if diameter == self.diameter and stroke == self.stroke:
            return
        self.diameter, self.stroke = diameter, stroke
        self.configure(width=diameter, height=diameter)
        self._ring_image = None
        if self._value_font is not None and self._unit_font is not None:
            v_px = max(10, round(diameter * 0.22))
            u_px = max(8, round(diameter * 0.145))
            self._value_font.configure(size=-v_px)
            self._unit_font.configure(size=-u_px)
        if self._render_args is not None:
            self._on_anim_frame(self._animator.current)
        self._paint_value_text()

    def set_value_text(self, value: str, value_color: str, unit_color: str | None = None) -> None:
        fallback_unit = (
            self.colors.get("text_tertiary", self.colors["muted"])
            if self.colors is not None
            else value_color
        )
        resolved_unit = unit_color or fallback_unit
        if (
            value == getattr(self, "_value_text", None)
            and value_color == getattr(self, "_value_color", None)
            and resolved_unit == getattr(self, "_unit_color", None)
        ):
            return
        self._value_text = value
        self._value_color = value_color
        self._explicit_unit_color = unit_color
        self._unit_color = resolved_unit
        self._paint_value_text()

    def _paint_value_text(self) -> None:
        meta = getattr(self, "_aa_text_meta", None)
        photos = getattr(self, "_aa_text_photos", None)
        for item in (self._value_item, self._unit_item):
            if item is not None:
                self.delete(item)
                if isinstance(meta, dict):
                    meta.pop(item, None)
                if isinstance(photos, dict):
                    photos.pop(item, None)
        self._value_item = None
        self._unit_item = None
        self._aa_photos = []
        if not self._value_text or not self._value_color:
            return
        base_num_font, base_unit_font = self._ensure_value_fonts()
        text = self._value_text
        number, unit = (text[:-1], "%") if text.endswith("%") else (text, "")
        budget = max(16.0, self.diameter - 2 * (self.stroke + max(4.0, self.diameter * 0.08)))
        num_font, unit_font = base_num_font, base_unit_font
        if measure_canvas_text(self, number, base_num_font) + measure_canvas_text(self, unit, base_unit_font) > budget:
            if self._fit_value_font is None or self._fit_unit_font is None:
                self._fit_value_font = tkfont.Font(root=self, family=base_num_font.actual("family"), size=base_num_font.cget("size"), weight="bold")
                self._fit_unit_font = tkfont.Font(root=self, family=base_unit_font.actual("family"), size=base_unit_font.cget("size"), weight="normal")
            else:
                self._fit_value_font.configure(size=base_num_font.cget("size"))
                self._fit_unit_font.configure(size=base_unit_font.cget("size"))
            num_font, unit_font = self._fit_value_font, self._fit_unit_font
            while measure_canvas_text(self, number, num_font) + measure_canvas_text(self, unit, unit_font) > budget and num_font.cget("size") < -7:
                num_font.configure(size=num_font.cget("size") + 1)
                if unit_font.cget("size") < -6:
                    unit_font.configure(size=unit_font.cget("size") + 1)
        cx = cy = self.diameter / 2.0
        baseline = cy + num_font.metrics("ascent") - num_font.metrics("linespace") / 2.0
        num_w, unit_w = measure_canvas_text(self, number, num_font), measure_canvas_text(self, unit, unit_font)
        left = cx - (num_w + unit_w) / 2.0
        self._value_item = draw_canvas_text(
            self, self._aa_photos, left, baseline - num_font.metrics("ascent"),
            text=number, font=num_font, fill=self._value_color, anchor="nw",
        )
        if unit:
            fallback_unit = self.colors.get("text_tertiary", self.colors["muted"]) if self.colors is not None else self._value_color
            self._unit_item = draw_canvas_text(
                self, self._aa_photos, left + num_w, baseline - unit_font.metrics("ascent"),
                text=unit, font=unit_font, fill=self._unit_color or fallback_unit, anchor="nw",
            )

    def _on_anim_frame(self, val: float) -> None:
        if self._render_args is None:
            return
        draw_val = round(val * 2.0) / 2.0 if self._animator.is_running else val
        track, color, end_color, threshold, show_ticks, show_tip, depleted_track, tick_color, threshold_color = self._render_args
        self._paint(draw_val, track, color, end_color=end_color, threshold=threshold,
                    show_ticks=show_ticks, show_tip=show_tip, depleted_track=depleted_track,
                    tick_color=tick_color, threshold_color=threshold_color)

    def _paint(self, remaining: float, track: str, color: str, *,
               end_color: str | None = None, threshold: float | None = None,
               show_ticks: bool = True, show_tip: bool = True,
               depleted_track: str | None = None, tick_color: str | None = None,
               threshold_color: str | None = None) -> None:
        image = quota_ring_image(
            self.diameter, self.stroke, remaining, track, color,
            end_color=end_color, threshold=threshold, show_ticks=show_ticks,
            show_tip=show_tip, depleted_track=depleted_track,
            tick_color=tick_color, threshold_color=threshold_color,
        )
        if image is not self._ring_image:
            self._ring_image = image
            self._photo = ImageTk.PhotoImage(image, master=self)
            if self._ring_item is None:
                self._ring_item = self.create_image(0, 0, image=self._photo, anchor="nw")
                if self._value_item is not None:
                    self.tag_raise(self._value_item)
                if self._unit_item is not None:
                    self.tag_raise(self._unit_item)
            else:
                self.itemconfigure(self._ring_item, image=self._photo)

    def set(self, remaining: float, track: str, color: str, *,
            end_color: str | None = None, threshold: float | None = None,
            show_ticks: bool = True, show_tip: bool = True,
            depleted_track: str | None = None, tick_color: str | None = None,
            threshold_color: str | None = None) -> None:
        target = min(100.0, max(0.0, float(remaining)))
        self._render_args = (track, color, end_color, threshold, show_ticks, show_tip,
                             depleted_track, tick_color, threshold_color)
        if not self._has_value or not self.winfo_viewable():
            self._has_value = True
            self._animator.snap(target)
        else:
            self._animator.animate_to(target)

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
        self.configure(background=colors.get(self._bg_key, colors["card"]))
        if getattr(self, "_explicit_unit_color", None) is None and self._unit_item is not None:
            fallback_unit = colors.get("text_tertiary", colors["muted"])
            self._unit_color = fallback_unit
            update_canvas_text(self, self._aa_photos, self._unit_item, fill=fallback_unit)


def _is_dark_color(hex_color: str) -> bool:
    return bool(hex_color.startswith("#") and len(hex_color) == 7 and sum(bytes.fromhex(hex_color[1:])) < 384)


class RoundedPanel(tk.Frame):
    def __init__(self, master: tk.Misc, *, radius: int = 14, fill: str,
                 outline: str | None = None, background: str, padding: int | tuple[int,int] = (16,14),
                 fill_key: str = "card", bg_key: str = "surface", shadow: bool | None = None,
                 outline_key: str | None = None):
        super().__init__(master, background=background, borderwidth=0, highlightthickness=0)
        scale = dpi_scale(master)
        self._scale, self._logical_radius, self._logical_padding = scale, radius, padding
        self.radius, self.fill, self._fill_key, self._bg_key = round(radius * scale), fill, fill_key, bg_key
        self._shadow_pref = shadow
        self._shadow = self._resolve_shadow(fill, fill_key, shadow)
        self._explicit_outline = outline
        self._outline_key: str | None = outline_key if outline_key is not None else ("border" if fill_key == "card" else ("border_subtle" if outline is not None else None))
        self.outline, self._image, self._image_size, self._redraw_after = outline, None, (0, 0), None
        self._background = tk.Label(self, background=background, borderwidth=0, highlightthickness=0)
        self._background.place(x=0,y=0,relwidth=1,relheight=1)
        self.content = tk.Frame(self,background=fill,borderwidth=0,highlightthickness=0)
        outer_x, outer_top, outer_bot = self._compute_content_padding(scale)
        self._content_pad_x = outer_x
        self._content_pad_y = (outer_top, outer_bot)
        self.content.pack(fill="both", expand=True, padx=outer_x, pady=(outer_top, outer_bot))
        self.bind("<Configure>", self._schedule_redraw)
        self.bind("<Map>", self._schedule_redraw)
        self.bind("<Destroy>", self._on_destroy)

    @staticmethod
    def _resolve_shadow(fill: str, fill_key: str, shadow_pref: bool | None) -> bool:
        if shadow_pref is not None:
            return bool(shadow_pref)
        if fill_key == "well_inset" or _is_dark_color(fill):
            return False
        return True

    def _compute_content_padding(self, scale: float) -> tuple[int, int, int]:
        padding = getattr(self, "_logical_padding", (16, 14))
        pad_x_raw, pad_y_raw = padding if isinstance(padding, tuple) else (padding, padding)
        pad_x = max(0, round(pad_x_raw * scale))
        pad_y = max(0, round(pad_y_raw * scale))
        sh_x = 7 if self._shadow else 0
        sh_top = 7 if self._shadow else 0
        sh_bot = 9 if self._shadow else 0
        min_edge = max(round(4 * scale), self.radius // 3)
        outer_x = sh_x + max(pad_x, min_edge if pad_x == 0 else pad_x)
        outer_top = sh_top + max(pad_y, min_edge if pad_y == 0 else pad_y)
        outer_bot = sh_bot + max(pad_y, min_edge if pad_y == 0 else pad_y)
        return outer_x, outer_top, outer_bot

    def _sync_content_padding(self) -> None:
        scale = float(getattr(self, "_scale", 1.0))
        outer_x, outer_top, outer_bot = self._compute_content_padding(scale)
        if (outer_x, (outer_top, outer_bot)) != (getattr(self, "_content_pad_x", None), getattr(self, "_content_pad_y", None)):
            self._content_pad_x = outer_x
            self._content_pad_y = (outer_top, outer_bot)
            if hasattr(self, "content") and self.content.winfo_manager() == "pack":
                self.content.pack_configure(padx=outer_x, pady=(outer_top, outer_bot))

    def rescale(self, new_scale: float) -> None:
        """Update corner radius, padding, and cached 9-slice image on DPI change."""
        if not self.winfo_exists():
            return
        scale = max(0.5, float(new_scale))
        if abs(scale - float(getattr(self, "_scale", 1.0))) < 1e-3:
            return
        self._cancel_redraw()
        self._scale = scale
        self.radius = round(int(getattr(self, "_logical_radius", 14)) * scale)
        self._sync_content_padding()
        self._image_size = (0, 0)
        if self.winfo_viewable() and min(self.winfo_width(), self.winfo_height()) > 1:
            self._redraw()
        else:
            self._background.configure(image="")
            self._image = None

    def _cancel_redraw(self) -> None:
        if self._redraw_after is not None:
            try:
                self.after_cancel(self._redraw_after)
            except tk.TclError:
                pass
            self._redraw_after = None

    def _on_destroy(self, event: tk.Event | None = None) -> None:
        if event is None or event.widget is self:
            self._cancel_redraw()
            self._image = None

    def _resolve_edge(self) -> str | None:
        is_dark = _is_dark_color(self.fill)
        fill_key = getattr(self, "_fill_key", "card")
        outline_key = getattr(self, "_outline_key", "border" if fill_key == "card" else None)
        if self.outline:
            return self.outline
        if outline_key == "border":
            return DARK.colors["border_subtle"] if is_dark else LIGHT.colors["border"]
        if outline_key == "border_subtle":
            return DARK.colors["border_subtle"] if is_dark else LIGHT.colors["border_subtle"]
        return None

    def _schedule_redraw(self, event: tk.Event | None = None) -> None:
        size = self.winfo_width(), self.winfo_height()
        if size == self._image_size or min(size) <= 1:
            return
        if is_live_resizing(self):
            self._cancel_redraw()
            edge = self._resolve_edge()
            if not getattr(self, "_stage_a_flat", False):
                self._stage_a_flat = True
                self._background.configure(
                    image="", background=self.fill, highlightthickness=1 if edge else 0, highlightbackground=edge or self.fill,
                )
            if (coord := get_resize_coordinator(self, create=False)) is not None:
                coord.schedule_stage_b(("rpanel", id(self)), self.flush_redraw)
            return
        if self._image is None:
            self._redraw()
            return
        if self._redraw_after is None:
            self._redraw_after = self.after(16, self._redraw)

    def _redraw(self, event: tk.Event | None = None) -> None:
        self._redraw_after = None
        if not self.winfo_exists():
            return
        if getattr(self, "_stage_a_flat", False):
            self._stage_a_flat = False
            self._background.configure(background=str(self.cget("background")), highlightthickness=0)
            self._image_size = (0, 0)
        size = self.winfo_width(), self.winfo_height()
        if size == self._image_size or min(size) <= 1:
            return
        self._image_size = size
        self._image = rounded_photo(
            *size, radius=self.radius, fill=self.fill, outline=self._resolve_edge(),
            shadow=getattr(self, "_shadow", not _is_dark_color(self.fill)),
            background=str(self.cget("background")), master=self,
        )
        self._background.configure(image=self._image)

    def flush_redraw(self) -> None:
        self._cancel_redraw()
        self._redraw()

    def set_theme(self, colors: Mapping[str,str]) -> None:
        self._cancel_redraw()
        fill_key = getattr(self, "_fill_key", "card")
        bg_key = getattr(self, "_bg_key", "surface")
        self.fill = colors.get(fill_key, colors["card"])
        bg = colors.get(bg_key, colors["surface"])
        self._shadow = self._resolve_shadow(self.fill, fill_key, getattr(self, "_shadow_pref", None))
        outline_key = getattr(self, "_outline_key", None)
        if outline_key == "border" and getattr(self, "_explicit_outline", None) is None and _is_dark_color(self.fill):
            self.outline = colors.get("border_subtle", colors["border"])
        elif outline_key:
            self.outline = colors.get(outline_key, colors.get("border_subtle", colors["border"]))
        elif getattr(self, "_explicit_outline", None) is not None:
            self.outline = colors.get("border_subtle", colors["border"])
        else:
            self.outline = None
        self._sync_content_padding()
        self.configure(background=bg)
        self._background.configure(background=bg)
        self.content.configure(background=self.fill)
        self._image_size = (0,0)
        if self.winfo_viewable() and min(self.winfo_width(), self.winfo_height()) > 1:
            self._redraw()
        else:
            self._background.configure(image="")
            self._image = None


class RoundedProgress(tk.Canvas):
    def __init__(self, master: tk.Misc, *, background: str, trough: str, height: int = 6):
        super().__init__(master,height=height,width=1,background=background,borderwidth=0,highlightthickness=0)
        self.trough,self.value,self.color,self.start_color = trough,0.0,"#007AFF","#55B2FF"
        self._display_value = 0.0
        self.threshold: float | None = None
        self.show_ticks = True
        self.show_tip = True
        self.depleted_trough: str | None = None
        self.tick_color: str | None = None
        self.threshold_color: str | None = None
        self._image = None
        self._image_item: int | None = None
        self._key = None
        self._has_value = False
        self._configure_after: str | None = None
        self._animator = motion_tk.ValueAnimator(
            self, self._on_anim_frame, duration_ms=motion_tk.DUR_DATA, easing=motion_tk.ease_enter
        )
        self.bind("<Configure>", self._schedule_configure_redraw)
        self.bind("<Destroy>", self._on_progress_destroy, add=True)

    def _on_progress_destroy(self, event: tk.Event) -> None:
        if event.widget is self and self._configure_after is not None:
            try:
                self.after_cancel(self._configure_after)
            except tk.TclError:
                pass
            self._configure_after = None

    def _schedule_configure_redraw(self, _event: tk.Event) -> None:
        if self._configure_after is None:
            self._configure_after = self.after(16, self._flush_configure_redraw)

    def _stage_b_redraw(self) -> None:
        self._key = None
        self._redraw()

    def _flush_configure_redraw(self) -> None:
        self._configure_after = None
        self._redraw()

    def _on_anim_frame(self, val: float) -> None:
        clamped = min(100.0, max(0.0, val))
        self._display_value = round(clamped * 2.0) / 2.0 if self._animator.is_running else clamped
        self._redraw()

    def set(self, value: float, color: str, start: str | None = None, *,
            threshold: float | None = None, show_ticks: bool = True,
            show_tip: bool = True, depleted_trough: str | None = None,
            tick_color: str | None = None, threshold_color: str | None = None) -> None:
        target = min(100.0, max(0.0, float(value)))
        self.value = target
        self.color,self.start_color = color,start or mix_color(color,"#FFFFFF",0.3)
        self.threshold = threshold
        self.show_ticks = show_ticks
        self.show_tip = show_tip
        self.depleted_trough = depleted_trough
        self.tick_color = tick_color
        self.threshold_color = threshold_color
        if not self._has_value or not self.winfo_viewable():
            self._has_value = True
            self._animator.snap(target)
        else:
            self._animator.animate_to(target)

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.configure(background=colors["card"])
        self.trough = colors["trough"]
        self.depleted_trough = colors.get("depleted_trough")
        self.tick_color = colors.get("headroom_tick")
        self.threshold_color = colors.get("headroom_threshold")
        self._key = None
        self._redraw()

    def _redraw(self) -> None:
        if not self.winfo_exists():
            return
        width,height = self.winfo_width(),self.winfo_height()
        key = (width, height, self._display_value, self.color, self.start_color, self.trough,
               self.threshold, self.show_ticks, self.show_tip, self.depleted_trough,
               self.tick_color, self.threshold_color)
        if min(width, height) <= 1 or key == self._key:
            return
        self._key = key
        if is_live_resizing(self):
            self.delete("all")
            self._image_item = None
            self.create_rectangle(0, 0, width, height, fill=self.trough, outline="")
            fill_w = round(width * (self._display_value / 100.0))
            if fill_w > 0:
                self.create_rectangle(0, 0, fill_w, height, fill=self.color, outline="")
            if (coord := get_resize_coordinator(self, create=False)) is not None:
                coord.schedule_stage_b(("rprog", id(self)), self._stage_b_redraw)
            return
        image = progress_bar_image(
            width, height, self._display_value, self.trough, self.start_color, self.color,
            threshold=self.threshold, show_ticks=self.show_ticks, show_tip=self.show_tip,
            depleted_trough=self.depleted_trough, tick_color=self.tick_color,
            threshold_color=self.threshold_color,
        )
        self._image=ImageTk.PhotoImage(image, master=self)
        if self._image_item is None:
            self._image_item = self.create_image(0, 0, image=self._image, anchor="nw")
        else:
            self.itemconfigure(self._image_item, image=self._image)


class HairlineSeam(tk.Frame):
    """1px macOS-style hairline divider between sections or rows."""

    def __init__(self, master: tk.Misc, colors: Mapping[str, str]):
        super().__init__(master, height=1, background=colors.get("seam", colors["border"]), borderwidth=0, highlightthickness=0)

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.configure(background=colors.get("seam", colors["border"]))


class VerticalSeam(tk.Frame):
    """1px vertical hairline divider separating distinct button or toolbar groups."""

    def __init__(self, master: tk.Misc, colors: Mapping[str, str], *, height: int = 16, seam_key: str = "seam"):
        self._seam_key = seam_key
        super().__init__(
            master, width=1, height=max(8, round(height * dpi_scale(master))),
            background=colors.get(seam_key, colors["border"]), borderwidth=0, highlightthickness=0,
        )

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.configure(background=colors.get(self._seam_key, colors["border"]))


class StatusPill(tk.Canvas):
    """3x supersampled semantic status capsule with dot + text."""

    def __init__(
        self,
        master: tk.Misc,
        colors: Mapping[str, str],
        font_family: str,
        *,
        bg_key: str = "surface",
        height: int = 22,
    ) -> None:
        self.scale = dpi_scale(master)
        self.colors = colors
        self.font_family = font_family
        self._bg_key = bg_key
        self._logical_height = height
        self._font_bundle = make_font_bundle(font_family, master)
        self._font = role_font(master, self._font_bundle, "micro_bold", self.scale)
        self._text = ""
        self._tone = "muted"
        self._pulse_phase = 0.0
        self._dot_key: tuple[int, str, bool] | None = None
        self._dot_photo: ImageTk.PhotoImage | None = None
        self._dot_photos: dict[tuple[int, str, bool], ImageTk.PhotoImage] = {}
        self._dot_item: int | None = None
        self._bg_photo: ImageTk.PhotoImage | None = None
        super().__init__(
            master,
            width=round(64 * self.scale),
            height=round(height * self.scale),
            bg=colors.get(bg_key, colors["surface"]),
            highlightthickness=0,
            borderwidth=0,
        )
        self._pulse = motion_tk.PulseDriver(self, self._on_pulse)

    def _tone_palette(self, role: str) -> tuple[str, str, str]:
        c = self.colors
        key = role if role in ("ok", "warning", "error", "info", "waiting", "muted") else ("info" if role == "neutral" else "muted")
        if role == "subagent":
            return c["subagent_surface"], c["subagent"], c["subagent"]
        tint = c.get(f"status_{key}_tint", c["trough"])
        dot = c.get(f"status_{key}_dot", c["muted"])
        fg = c.get(f"status_{key}_text", c["text"])
        return tint, dot, fg

    def set_status(self, text: str, tone_role: str = "ok") -> None:
        if text == self._text and tone_role == self._tone and self._bg_photo is not None:
            return
        self._text = text
        self._tone = tone_role
        self._draw()

    def set_pulsing(self, active: bool) -> None:
        self._pulse.set_active(active)

    def _on_pulse(self, phase: float) -> None:
        q = round(max(0.0, min(1.0, phase)) * 16) / 16.0
        if q == self._pulse_phase:
            return
        self._pulse_phase = q
        if self._text:
            self._draw_dot()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
        self.configure(bg=colors.get(self._bg_key, colors["surface"]))
        self._draw()

    def rescale(self, new_scale: float) -> None:
        """Update pill font and dimensions when DPI scale changes."""
        if not self.winfo_exists():
            return
        scale = max(0.5, float(new_scale))
        if abs(scale - self.scale) < 1e-3:
            return
        self.scale = scale
        self._font = role_font(self, self._font_bundle, "micro_bold", scale)
        self._dot_photos.clear()
        self._dot_key = None
        self._draw()

    def _draw_dot(self) -> None:
        s = self.scale
        h = round(self._logical_height * s)
        tint, dot, _ = self._tone_palette(self._tone)
        dot_color = mix_color(dot, tint, 0.52 * self._pulse_phase) if self._pulse_phase > 0 else dot
        d = max(5, round(6 * s))
        is_wait = self._tone == "waiting"
        ring_d = max(8, round(8 * s)) if is_wait else d
        key = (ring_d, dot_color, is_wait)
        dot_item = getattr(self, "_dot_item", None)
        if key == self._dot_key and dot_item is not None:
            return
        self._dot_key = key
        dot_photos = getattr(self, "_dot_photos", None)
        if dot_photos is None:
            dot_photos = {}
            self._dot_photos = dot_photos
        photo = dot_photos.get(key)
        if photo is None:
            img = phase_icon_image("waiting", ring_d, dot_color) if is_wait else dot_image(d, dot_color)
            photo = ImageTk.PhotoImage(img, master=self)
            if len(dot_photos) >= 64:
                dot_photos.clear()
            dot_photos[key] = photo
        self._dot_photo = photo
        x1 = round(8 * s)
        if dot_item is not None and hasattr(self, "itemconfigure") and hasattr(self, "coords"):
            self.itemconfigure(dot_item, image=photo)
            self.coords(dot_item, x1 + d / 2, h / 2)
        else:
            self.delete("dot")
            self._dot_item = self.create_image(x1 + d / 2, h / 2, image=photo, anchor="center", tags="dot")

    def _draw(self) -> None:
        s, c = self.scale, self.colors
        h = round(self._logical_height * s)
        tw = measure_canvas_text(self, self._text, self._font) if self._text else 0.0
        w = max(round(36 * s), round(8 * s + 6 * s + 5 * s + tw + 9 * s))
        tint, _dot, fg = self._tone_palette(self._tone)
        bg = c.get(self._bg_key, c["surface"])
        self.configure(width=w, height=h, bg=bg)
        self._bg_photo = pill_photo(w, h, fill=tint, background=bg, master=self)
        self._dot_key = self._dot_item = None
        self._aa_photos = []
        self.delete("all")
        clear_aa_text_meta(self)
        self.create_image(0, 0, image=self._bg_photo, anchor="nw")
        self._draw_dot()
        if self._text:
            draw_canvas_text(self, self._aa_photos, round(19 * s), h / 2, text=self._text, font=self._font, fill=fg, anchor="w")


class FeedbackBanner(tk.Frame):
    """1px-bordered semantic tinted banner frame that re-themes cleanly."""

    _TONE_KEYS = {
        "ok": (("status_ok_tint", "card"), ("status_ok_dot", "success"), ("status_ok_text", "success")),
        "warning": (("status_warning_tint", "warning_surface"), ("status_warning_dot", "warning"), ("status_warning_text", "warning")),
        "neutral": (("status_muted_tint", "card"), ("border_subtle", "border"), ("status_muted_text", "muted")),
        "error": (("status_error_tint", "warning_surface"), ("danger_border", "error"), ("status_error_text", "error")),
    }

    def __init__(
        self, master: tk.Misc, colors: Mapping[str, str], font_family: str,
        wraplength: int, padx: int, pady: int, *, tone: str = "error",
    ) -> None:
        self._colors, self._tone = colors, tone
        bg, border, fg = self._palette(colors, tone)
        super().__init__(master, background=bg, highlightbackground=border, highlightcolor=border, highlightthickness=1, borderwidth=0)
        self.label = tk.Label(
            self, text="", font=font_tuple(make_font_bundle(font_family, master), "caption", dpi_scale(master)),
            background=bg, foreground=fg, wraplength=wraplength, justify="left", anchor="w",
        )
        self.label.pack(fill="x", padx=padx, pady=pady)

    @classmethod
    def _palette(cls, colors: Mapping[str, str], tone: str) -> tuple[str, str, str]:
        bg_k, bd_k, fg_k = cls._TONE_KEYS.get(tone, cls._TONE_KEYS["error"])
        return colors.get(bg_k[0], colors[bg_k[1]]), colors.get(bd_k[0], colors[bd_k[1]]), colors.get(fg_k[0], colors[fg_k[1]])

    def set_tone(self, tone: str) -> None:
        self._tone = tone
        self._apply()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self._colors = colors
        self._apply()

    def _apply(self) -> None:
        bg, border, fg = self._palette(self._colors, self._tone)
        self.configure(background=bg, highlightbackground=border, highlightcolor=border)
        self.label.configure(background=bg, foreground=fg)
