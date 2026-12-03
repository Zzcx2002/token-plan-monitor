from __future__ import annotations

from contextlib import contextmanager
import ctypes
from ctypes import wintypes as wt
from math import cos, radians, sin
import sys
import tkinter as tk
try:
    import winreg
except ModuleNotFoundError:
    winreg = None
from dataclasses import dataclass
from functools import lru_cache
from tkinter import ttk
import tkinter.font as tkfont
from typing import Any, Callable, Iterator, Mapping, Sequence

from PIL import Image, ImageDraw, ImageFilter, ImageTk
from . import motion_tk
from .appearance import LIGHT, RING_ACTION_HEIGHT, Theme


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("size", wt.DWORD),
        ("monitor", wt.RECT),
        ("work", wt.RECT),
        ("flags", wt.DWORD),
    ]


_WORK_AREA_USER: Any = None


def dpi_scale(widget: tk.Misc) -> float:
    return max(0.75, float(widget.tk.call("tk", "scaling")) / (96 / 72))


def work_area_for_hwnd(hwnd: int) -> tuple[int, int, int, int] | None:
    """Return monitor work area for a native HWND without calling into Tcl."""
    global _WORK_AREA_USER
    if not hwnd:
        return None
    try:
        user = ctypes.windll.user32
        if user is not _WORK_AREA_USER:
            user.MonitorFromWindow.argtypes = [ctypes.c_void_p, wt.DWORD]
            user.MonitorFromWindow.restype = ctypes.c_void_p
            user.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            _WORK_AREA_USER = user
        monitor = user.MonitorFromWindow(hwnd, 2)
        info = _MONITORINFO()
        info.size = ctypes.sizeof(info)
        if monitor and user.GetMonitorInfoW(monitor, ctypes.byref(info)):
            rect = info.work
            return rect.left, rect.top, rect.right, rect.bottom
    except (AttributeError, OSError):
        return None
    return None


def window_work_area(window: tk.Misc) -> tuple[int, int, int, int]:
    try:
        area = work_area_for_hwnd(native_handle(window))
        if area is not None:
            return area
    except (AttributeError, OSError, tk.TclError):
        pass
    return 0, 0, window.winfo_screenwidth(), window.winfo_screenheight()


def mix_color(first: str, second: str, amount: float) -> str:
    a, b = tuple(bytes.fromhex(first[1:])), tuple(bytes.fromhex(second[1:]))
    return "#" + "".join(f"{round(x+(y-x)*amount):02x}" for x, y in zip(a, b))


@lru_cache(maxsize=96)
def _gradient_strip(length: int, start: str, end: str, horizontal: bool) -> Image.Image:
    strip = Image.new("RGBA", (length, 1) if horizontal else (1, length))
    strip.putdata([tuple(bytes.fromhex(mix_color(start, end, i/max(1, length-1))[1:])) + (255,)
                   for i in range(length)])
    return strip


def gradient_image(width: int, height: int, start: str, end: str, horizontal: bool = False) -> Image.Image:
    return _gradient_strip(width if horizontal else height,start,end,horizontal).resize((width,height))


@lru_cache(maxsize=128)
def _render_rounded_direct(width: int, height: int, radius: int, fill: str,
                           end_fill: str | None = None, outline: str | None = None,
                           shadow: bool = False) -> Image.Image:
    scale = 3
    size = (max(1, width) * scale, max(1, height) * scale)
    inset = 7 * scale if shadow else 0
    bottom = size[1] - 1 - (9 * scale if shadow else 0)
    box = (inset, inset, size[0] - 1 - inset, bottom)
    mask = Image.new("L", size)
    ImageDraw.Draw(mask).rounded_rectangle(box, radius=radius * scale, fill=255)
    if end_fill is None or end_fill == fill:
        image = Image.new("RGBA", size, fill)
    else:
        image = gradient_image(*size, fill, end_fill).copy()
    image.putalpha(mask)
    if outline:
        ImageDraw.Draw(image).rounded_rectangle(box, radius=radius * scale,
                                               outline=outline, width=scale)
    if shadow:
        under = Image.new("RGBA", size)
        ImageDraw.Draw(under).rounded_rectangle((box[0], box[1] + 2 * scale, box[2], box[3] + 2 * scale),
                                               radius=radius * scale, fill=(0, 0, 0, 16))
        under = under.filter(ImageFilter.GaussianBlur(3 * scale))
        under.alpha_composite(image)
        image = under
    return image.resize((max(1, width), max(1, height)), Image.Resampling.LANCZOS)


def _rounded_tile_spec(
    width: int, height: int, radius: int, shadow: bool
) -> tuple[int, int, int, int, int, int] | None:
    cap_x = radius + (17 if shadow else 2)
    cap_top = radius + (17 if shadow else 2)
    cap_bot = radius + (20 if shadow else 2)
    if width <= 2 * cap_x + 2 and height <= cap_top + cap_bot + 2:
        return None
    if shadow and (width < 2 * cap_x + 4 or height < cap_top + cap_bot + 4):
        return None
    tile_w = min(width, 2 * cap_x + 4)
    tile_h = min(height, cap_top + cap_bot + 4)
    lx = min(cap_x, tile_w // 2)
    rx = min(cap_x, tile_w - lx)
    ty = min(cap_top, tile_h // 2)
    by = min(cap_bot, tile_h - ty)
    return tile_w, tile_h, lx, rx, ty, by


def _assemble_9slice(
    tile: Image.Image, width: int, height: int, lx: int, rx: int, ty: int, by: int, fill: str
) -> Image.Image:
    tile_w, tile_h = tile.size
    out = Image.new(tile.mode, (width, height), fill)
    out.paste(tile.crop((0, 0, lx, ty)), (0, 0))
    out.paste(tile.crop((tile_w - rx, 0, tile_w, ty)), (width - rx, 0))
    out.paste(tile.crop((0, tile_h - by, lx, tile_h)), (0, height - by))
    out.paste(tile.crop((tile_w - rx, tile_h - by, tile_w, tile_h)), (width - rx, height - by))
    inner_w = width - lx - rx
    inner_h = height - ty - by
    if inner_w > 0:
        out.paste(tile.crop((lx, 0, lx + 1, ty)).resize((inner_w, ty), Image.Resampling.NEAREST), (lx, 0))
        out.paste(
            tile.crop((lx, tile_h - by, lx + 1, tile_h)).resize((inner_w, by), Image.Resampling.NEAREST),
            (lx, height - by),
        )
    if inner_h > 0:
        out.paste(tile.crop((0, ty, lx, ty + 1)).resize((lx, inner_h), Image.Resampling.NEAREST), (0, ty))
        out.paste(
            tile.crop((tile_w - rx, ty, tile_w, ty + 1)).resize((rx, inner_h), Image.Resampling.NEAREST),
            (width - rx, ty),
        )
    return out


@lru_cache(maxsize=64)
def _rounded_tile_rgb(
    tile_w: int, tile_h: int, radius: int, fill: str, outline: str | None, shadow: bool, background: str
) -> Image.Image:
    tile = _render_rounded_direct(tile_w, tile_h, radius, fill, None, outline, shadow)
    backing = Image.new("RGBA", tile.size, background)
    backing.alpha_composite(tile)
    return backing.convert("RGB")


@lru_cache(maxsize=128)
def rounded_image(width: int, height: int, radius: int, fill: str,
                  end_fill: str | None = None, outline: str | None = None,
                  shadow: bool = False) -> Image.Image:
    w, h = max(1, width), max(1, height)
    if end_fill is None or end_fill == fill:
        spec = _rounded_tile_spec(w, h, radius, shadow)
        if spec is not None:
            tile_w, tile_h, lx, rx, ty, by = spec
            tile = _render_rounded_direct(tile_w, tile_h, radius, fill, None, outline, shadow)
            return _assemble_9slice(tile, w, h, lx, rx, ty, by, fill)
    return _render_rounded_direct(w, h, radius, fill, end_fill, outline, shadow)


def rounded_photo(width: int, height: int, *, radius: int, fill: str,
                  outline: str | None = None, background: str | None = None,
                  end_fill: str | None = None, shadow: bool = False) -> ImageTk.PhotoImage:
    w, h = max(1, width), max(1, height)
    if background is not None and (end_fill is None or end_fill == fill):
        spec = _rounded_tile_spec(w, h, radius, shadow)
        if spec is not None:
            tile_w, tile_h, lx, rx, ty, by = spec
            tile = _rounded_tile_rgb(tile_w, tile_h, radius, fill, outline, shadow, background)
            return ImageTk.PhotoImage(_assemble_9slice(tile, w, h, lx, rx, ty, by, fill))
    image = rounded_image(w, h, radius, fill, end_fill, outline, shadow)
    if background is not None:
        backing = Image.new("RGBA", image.size, background)
        backing.alpha_composite(image)
        image = backing
    return ImageTk.PhotoImage(image)


def pill_photo(width: int, height: int, *, fill: str,
               outline: str | None = None, background: str | None = None,
               radius: int | None = None, shadow: bool = False) -> ImageTk.PhotoImage:
    """Render a 3x supersampled anti-aliased capsule/pill PhotoImage."""
    r = max(1, height // 2) if radius is None else max(1, radius)
    return rounded_photo(
        max(1, width), max(1, height), radius=r, fill=fill,
        outline=outline, background=background, shadow=shadow,
    )


@lru_cache(maxsize=96)
def quota_ring_image(diameter: int, stroke: int, remaining: float, track: str,
                     color: str, *, end_color: str | None = None,
                     threshold: float | None = None, show_ticks: bool = True,
                     show_tip: bool = True, depleted_track: str | None = None,
                     tick_color: str | None = None,
                     threshold_color: str | None = None) -> Image.Image:
    scale = 3
    size = diameter * scale
    inset = scale
    box = (inset, inset, size - inset - 1, size - inset - 1)
    cx = (size - 1) / 2.0
    radius = (size - 2 * inset - 1) / 2.0
    stroke_px = stroke * scale
    image = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(image)
    clamped = min(100.0, max(0.0, remaining))
    active_track = depleted_track if (clamped <= 0.0 and depleted_track) else track
    draw.ellipse(box, outline=active_track, width=stroke_px)

    if show_ticks and diameter >= 40:
        tick_rgb = tick_color or mix_color(active_track, "#808590", 0.35)
        inner_r = radius - stroke_px / 2.0
        outer_r = radius + stroke_px / 2.0
        for frac in (0.0, 0.25, 0.50, 0.75):
            rad = radians(-90.0 + frac * 360.0)
            draw.line(
                (cx + inner_r * cos(rad), cx + inner_r * sin(rad),
                 cx + outer_r * cos(rad), cx + outer_r * sin(rad)),
                fill=tick_rgb,
                width=max(1, scale),
            )

    if clamped >= 100.0 and (end_color is None or end_color == color):
        draw.ellipse(box, outline=color, width=stroke_px)
    elif clamped > 0.0:
        if end_color is None or end_color == color:
            draw.arc(box, -90.0, -90.0 + clamped * 3.6, fill=color, width=stroke_px)
        else:
            steps = max(8, min(36, round(clamped * 0.36)))
            total_deg = clamped * 3.6
            for idx in range(steps):
                t0 = idx / steps
                t1 = (idx + 1) / steps
                a0 = -90.0 + t0 * total_deg
                a1 = -90.0 + min(total_deg, t1 * total_deg + 1.0)
                seg_color = mix_color(color, end_color, (t0 + t1) * 0.5)
                draw.arc(box, a0, a1, fill=seg_color, width=stroke_px)
        if show_tip and diameter >= 40 and clamped < 100.0:
            tip_rad = radians(-90.0 + clamped * 3.6)
            tx = cx + radius * cos(tip_rad)
            ty = cx + radius * sin(tip_rad)
            bead_r = max(2.0, stroke_px * 0.42)
            tip_fill = mix_color(end_color or color, "#FFFFFF", 0.68)
            draw.ellipse((tx - bead_r, ty - bead_r, tx + bead_r, ty + bead_r), fill=tip_fill)

    if threshold is not None and 0.0 < threshold < 100.0 and diameter >= 40:
        rad = radians(-90.0 + threshold * 3.6)
        inner_r = radius - stroke_px * 0.65
        outer_r = radius + stroke_px * 0.65
        t_color = threshold_color or "#F59E0B"
        draw.line(
            (cx + inner_r * cos(rad), cx + inner_r * sin(rad),
             cx + outer_r * cos(rad), cx + outer_r * sin(rad)),
            fill=t_color,
            width=max(2, round(1.5 * scale)),
        )
    return image.resize((diameter, diameter), Image.Resampling.LANCZOS)


class QuotaRing(tk.Label):
    def __init__(self, master: tk.Misc, diameter: int, stroke: int, background: str):
        super().__init__(master, background=background, borderwidth=0, highlightthickness=0,
                         padx=0, pady=0)
        self.diameter, self.stroke = diameter, stroke
        self._ring_image = None
        self._photo = None
        self._has_value = False
        self._render_args: tuple[Any, ...] | None = None
        self._animator = motion_tk.ValueAnimator(
            self, self._on_anim_frame, duration_ms=motion_tk.DUR_DATA, easing=motion_tk.ease_enter
        )

    def _on_anim_frame(self, val: float) -> None:
        if self._render_args is None:
            return
        track, color, end_color, threshold, show_ticks, show_tip, depleted_track, tick_color, threshold_color = self._render_args
        self._paint(val, track, color, end_color=end_color, threshold=threshold,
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
            self.configure(image=self._photo)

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
        self.configure(background=colors["card"])


def progress_bar_image(width: int, height: int, value: float, trough: str,
                       start: str, end: str, *, threshold: float | None = None,
                       show_ticks: bool = True, show_tip: bool = True,
                       depleted_trough: str | None = None, tick_color: str | None = None,
                       threshold_color: str | None = None) -> Image.Image:
    """Render a rounded horizontal progress bar image with 3x supersampling."""
    clamped = min(100.0, max(0.0, value))
    width, height = max(1, width), max(1, height)
    scale = 3
    active_trough = depleted_trough if (clamped <= 0.0 and depleted_trough) else trough
    image = rounded_image(width, height, height // 2, active_trough).resize((width * scale, height * scale))
    draw = ImageDraw.Draw(image)
    if show_ticks and width >= 48 and height >= 4:
        tick_rgb = tick_color or mix_color(active_trough, "#808590", 0.35)
        pad = max(scale, round(height * scale * 0.18))
        for frac in (0.25, 0.50, 0.75):
            tx = round(width * scale * frac)
            draw.line((tx, pad, tx, height * scale - 1 - pad), fill=tick_rgb, width=scale)

    filled = round(width * scale * clamped / 100)
    if filled > 0:
        mask = Image.new("L", image.size)
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, max(height * scale, filled) - 1, height * scale - 1),
            radius=height * scale // 2,
            fill=255,
        )
        # Crop after rounding so a tiny positive quota never overstates its width.
        ImageDraw.Draw(mask).rectangle((filled, 0, width * scale, height * scale), fill=0)
        overlay = Image.new("RGBA", image.size)
        overlay.paste(gradient_image(filled, image.height, start, end, True), (0, 0))
        if show_tip and clamped < 100.0 and filled >= 6 * scale and height >= 4:
            tip_w = 2 * scale
            tip_x = max(scale, filled - tip_w - scale)
            tip_pad = scale
            tip_fill = mix_color(end, "#FFFFFF", 0.68)
            ImageDraw.Draw(overlay).rounded_rectangle(
                (tip_x, tip_pad, tip_x + tip_w - 1, height * scale - 1 - tip_pad),
                radius=scale,
                fill=tip_fill,
            )
        image.paste(overlay, (0, 0), mask)

    if threshold is not None and 0.0 < threshold < 100.0 and width >= 24:
        tx = max(scale, min(width * scale - scale - 1, round(width * scale * threshold / 100.0)))
        t_color = threshold_color or "#F59E0B"
        draw.line((tx, 0, tx, height * scale - 1), fill=t_color, width=max(2, round(1.5 * scale)))
    return image.resize((width, height), Image.Resampling.LANCZOS)


class RoundedPanel(tk.Frame):
    def __init__(self, master: tk.Misc, *, radius: int = 14, fill: str,
                 outline: str | None = None, background: str, padding: int | tuple[int,int] = (16,14),
                 fill_key: str = "card", bg_key: str = "surface", shadow: bool | None = None):
        super().__init__(master, background=background, borderwidth=0, highlightthickness=0)
        self.radius, self.fill, self.outline = round(radius*dpi_scale(master)), fill, None
        self._fill_key = fill_key
        self._bg_key = bg_key
        self._shadow = (fill_key != "well_inset") if shadow is None else shadow
        self._image = None
        self._image_size = (0,0)
        self._redraw_after: str | None = None
        self._background = tk.Label(self, background=background, borderwidth=0, highlightthickness=0)
        self._background.place(x=0,y=0,relwidth=1,relheight=1)
        self.content = tk.Frame(self,background=fill,borderwidth=0,highlightthickness=0)
        base_inset = 14 if self._shadow else 4
        inset = max(round(base_inset*dpi_scale(master)),self.radius//2)
        self.content.pack(fill="both",expand=True,padx=inset,pady=inset,
                          ipadx=round((padding[0] if isinstance(padding,tuple) else padding)*dpi_scale(master)),
                          ipady=round((padding[1] if isinstance(padding,tuple) else padding)*dpi_scale(master)))
        self.bind("<Configure>", self._schedule_redraw)
        self.bind("<Destroy>", self._on_destroy)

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

    def _schedule_redraw(self, event: tk.Event | None = None) -> None:
        size = self.winfo_width(), self.winfo_height()
        if size == self._image_size or min(size) <= 1:
            return
        if self._image is None:
            self._redraw()
            return
        self._cancel_redraw()
        self._redraw_after = self.after(50, self._redraw)

    def _redraw(self, event: tk.Event | None = None) -> None:
        self._redraw_after = None
        if not self.winfo_exists():
            return
        size = self.winfo_width(), self.winfo_height()
        if size == self._image_size or min(size)<=1:
            return
        self._image_size = size
        is_dark = sum(bytes.fromhex(self.fill[1:])) < 384 if self.fill.startswith("#") and len(self.fill) == 7 else False
        fill_key = getattr(self, "_fill_key", "card")
        edge = self.outline or (mix_color(self.fill, "#FFFFFF", 0.08) if is_dark and fill_key == "card" else None)
        self._image = rounded_photo(*size,radius=self.radius,fill=self.fill,outline=edge,
                                    shadow=getattr(self, "_shadow", True),
                                    background=str(self.cget("background")))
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
        self.outline = None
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
        self.threshold: float | None = None
        self.show_ticks = True
        self.show_tip = True
        self.depleted_trough: str | None = None
        self.tick_color: str | None = None
        self.threshold_color: str | None = None
        self._image = None
        self._key = None
        self._has_value = False
        self._animator = motion_tk.ValueAnimator(
            self, self._on_anim_frame, duration_ms=motion_tk.DUR_DATA, easing=motion_tk.ease_enter
        )
        self.bind("<Configure>",lambda event:self._redraw())

    def _on_anim_frame(self, val: float) -> None:
        self.value = min(100.0, max(0.0, val))
        self._redraw()

    def set(self, value: float, color: str, start: str | None = None, *,
            threshold: float | None = None, show_ticks: bool = True,
            show_tip: bool = True, depleted_trough: str | None = None,
            tick_color: str | None = None, threshold_color: str | None = None) -> None:
        target = min(100.0, max(0.0, float(value)))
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
        width,height = self.winfo_width(),self.winfo_height()
        key = (width, height, self.value, self.color, self.start_color, self.trough,
               self.threshold, self.show_ticks, self.show_tip, self.depleted_trough,
               self.tick_color, self.threshold_color)
        if min(width,height)<=1 or key==self._key:
            return
        self._key = key
        image = progress_bar_image(
            width, height, self.value, self.trough, self.start_color, self.color,
            threshold=self.threshold, show_ticks=self.show_ticks, show_tip=self.show_tip,
            depleted_trough=self.depleted_trough, tick_color=self.tick_color,
            threshold_color=self.threshold_color,
        )
        self._image=ImageTk.PhotoImage(image)
        self.delete("all")
        self.create_image(0,0,image=self._image,anchor="nw")


class HairlineSeam(tk.Frame):
    """1px macOS-style hairline divider between sections or rows."""

    def __init__(self, master: tk.Misc, colors: Mapping[str, str]):
        super().__init__(
            master,
            height=1,
            background=colors.get("seam", colors["border"]),
            borderwidth=0,
            highlightthickness=0,
        )

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.configure(background=colors.get("seam", colors["border"]))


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
        self._font = tkfont.Font(root=master, family=font_family, size=8, weight="bold")
        self._text = ""
        self._tone = "muted"
        self._pulse_phase = 0.0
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
        key = role if role in ("ok", "warning", "error", "info", "muted") else ("info" if role == "neutral" else "muted")
        if role == "subagent":
            return c["subagent_surface"], c["subagent"], c["subagent"]
        tint = c.get(f"status_{key}_tint", c["trough"])
        dot = c.get(f"status_{key}_dot", c["muted"])
        fg = c.get(f"status_{key}_text", c["text"])
        return tint, dot, fg

    def set_status(self, text: str, tone_role: str = "ok") -> None:
        self._text = text
        self._tone = tone_role
        self._draw()

    def set_pulsing(self, active: bool) -> None:
        self._pulse.set_active(active)

    def _on_pulse(self, phase: float) -> None:
        self._pulse_phase = phase
        if self._text:
            self._draw_dot()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
        self.configure(bg=colors.get(self._bg_key, colors["surface"]))
        self._draw()

    def _draw_dot(self) -> None:
        s = self.scale
        h = round(self._logical_height * s)
        tint, dot, _ = self._tone_palette(self._tone)
        dot_color = mix_color(dot, tint, 0.52 * self._pulse_phase) if self._pulse_phase > 0 else dot
        self.delete("dot")
        d = max(5, round(6 * s))
        x1 = round(8 * s)
        y1 = (h - d) / 2
        self.create_oval(x1, y1, x1 + d, y1 + d, fill=dot_color, outline="", tags="dot")

    def _draw(self) -> None:
        s = self.scale
        c = self.colors
        h = round(self._logical_height * s)
        tw = self._font.measure(self._text) if self._text else 0
        w = max(round(36 * s), round(8 * s + 6 * s + 5 * s + tw + 9 * s))
        tint, _dot, fg = self._tone_palette(self._tone)
        bg = c.get(self._bg_key, c["surface"])
        self.configure(width=w, height=h, bg=bg)
        self._bg_photo = pill_photo(w, h, fill=tint, background=bg)
        self.delete("all")
        self.create_image(0, 0, image=self._bg_photo, anchor="nw")
        self._draw_dot()
        self.create_text(
            round(19 * s), h / 2, text=self._text,
            font=self._font, fill=fg, anchor="w",
        )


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
    ) -> None:
        self.scale = dpi_scale(master)
        self.colors = colors
        self.font_family = font_family
        self.items = tuple(items)
        self.on_select = on_select
        self._variant = variant
        self._bg_key = bg_key
        self._variable = variable
        self._logical_height = 32 if variant == "nav" else 28
        font_size = 10 if variant == "nav" else 9
        self._font = tkfont.Font(root=master, family=font_family, size=font_size, weight="bold")
        self._hover_idx: int | None = None
        self._trough_photo: ImageTk.PhotoImage | None = None
        self._thumb_photo: ImageTk.PhotoImage | None = None
        self._trough_cache_key: tuple[Any, ...] | None = None
        self._thumb_cache_key: tuple[Any, ...] | None = None
        self._trough_item: int | None = None
        self._thumb_item: int | None = None
        self._label_items: list[int] = []
        self._segments: list[tuple[str, float, float]] = []

        keys = [k for k, _ in self.items]
        init_key = selected_key if selected_key in keys else (variable.get() if variable and variable.get() in keys else (keys[0] if keys else ""))
        self._selected_idx = keys.index(init_key) if init_key in keys else 0

        pad_x = 14 if variant == "nav" else 11
        max_label = max((self._font.measure(lbl) for _, lbl in self.items), default=40)
        seg_w = max(round((54 if variant == "compact" else 68) * self.scale), max_label + round(2 * pad_x * self.scale))
        total_w = round(width * self.scale) if width is not None else (seg_w * max(1, len(self.items)) + round(6 * self.scale))
        total_h = round(self._logical_height * self.scale)
        self._total_w = total_w
        self._total_h = total_h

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
        self.bind("<Button-1>", self._on_click)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Left>", lambda _e: self._step(-1))
        self.bind("<Right>", lambda _e: self._step(1))
        self.bind("<FocusIn>", lambda _e: self._draw())
        self.bind("<FocusOut>", lambda _e: self._draw())
        self._draw()

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self and self._variable is not None and self._trace_id is not None:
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
            if self._variable is not None and self._variable.get() != key:
                self._variable.set(key)
            if self.on_select is not None:
                self.on_select(key)
            if self.winfo_exists():
                self._animator.animate_to(float(idx))

    def _on_click(self, event: tk.Event) -> str:
        self.focus_set()
        for idx, (_key, x1, x2) in enumerate(self._segments):
            if x1 <= event.x <= x2:
                self._select_index(idx)
                break
        return "break"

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
        if self._hover_idx is not None:
            self._hover_idx = None
            self._draw()

    def _on_anim_frame(self, pos: float) -> None:
        self._thumb_pos = pos
        self._draw()

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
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
        outline = c["focus"] if focused else c["border"]
        radius = round((10 if self._variant == "nav" else 8) * s)
        trough_fill = c.get("well_inset", c["trough"]) if self._bg_key == "card" else c["trough"]
        trough_key = (w, h, trough_fill, outline, bg, radius)
        if trough_key != self._trough_cache_key or self._trough_photo is None:
            self._trough_photo = pill_photo(
                w, h, fill=trough_fill, outline=outline, background=bg, radius=radius,
            )
            self._trough_cache_key = trough_key

        seg_w = (w - 2 * pad) / n
        thumb_w = max(8, round(seg_w))
        thumb_h = max(8, h - 2 * pad)
        thumb_r = max(4, radius - pad)
        thumb_key = (thumb_w, thumb_h, c["card"], c["border"], thumb_r)
        if thumb_key != self._thumb_cache_key or self._thumb_photo is None:
            self._thumb_photo = pill_photo(
                thumb_w, thumb_h, fill=c["card"], outline=c["border"], background=None, radius=thumb_r,
            )
            self._thumb_cache_key = thumb_key

        tx = pad + self._thumb_pos * seg_w
        if self._trough_item is None or self._thumb_item is None or len(self._label_items) != len(self.items):
            self.delete("all")
            self._trough_item = self.create_image(0, 0, image=self._trough_photo, anchor="nw")
            self._thumb_item = self.create_image(tx, pad, image=self._thumb_photo, anchor="nw")
            self._segments = []
            self._label_items = []
            for idx, (key, label) in enumerate(self.items):
                x1 = pad + idx * seg_w
                x2 = x1 + seg_w
                self._segments.append((key, x1, x2))
                fg = c["text"] if (idx == self._selected_idx or idx == self._hover_idx) else c["muted"]
                self._label_items.append(
                    self.create_text((x1 + x2) / 2, h / 2, text=label, font=self._font, fill=fg, anchor="center")
                )
            return

        self.itemconfigure(self._trough_item, image=self._trough_photo)
        self.itemconfigure(self._thumb_item, image=self._thumb_photo)
        self.coords(self._thumb_item, tx, pad)
        for idx, item_id in enumerate(self._label_items):
            fg = c["text"] if (idx == self._selected_idx or idx == self._hover_idx) else c["muted"]
            self.itemconfigure(item_id, fill=fg)


def configure_rounded_buttons(style: ttk.Style, theme: Theme = LIGHT) -> None:
    colors=theme.colors
    scale=dpi_scale(style.master)
    px=lambda value:max(1,round(value*scale))
    tag=f"{theme.name}{round(scale*100)}"
    cache=getattr(style.master,"_mac_button_images",{})
    button_heights = {"Primary": 32, "Secondary": 32, "RingCard.Primary": RING_ACTION_HEIGHT,
                      "RingDetail.Primary": RING_ACTION_HEIGHT, "RingDetail.Secondary": RING_ACTION_HEIGHT}
    for name, height in button_heights.items():
        element=f"Mac{tag}{name}.background"
        if element not in style.element_names():
            images=[]
            for state in ("normal","disabled","pressed","active","focus"):
                if name.endswith("Primary"):
                    top=colors[{"normal":"button_top","focus":"button_top","active":"button_hover",
                                "pressed":"button_pressed","disabled":"button_disabled"}[state]]
                    bottom=colors["button_bottom"] if state in ("normal","focus","active") else top
                else:
                    top=bottom=colors[{"normal":"card","focus":"card","active":"hover",
                                       "pressed":"pressed","disabled":"surface"}[state]]
                images.append(rounded_photo(px(88),px(height),radius=px(8),fill=top,end_fill=bottom,
                    outline=colors["focus"] if state=="focus" else (colors["border"] if not name.endswith("Primary") and state in ("normal", "active") else None),
                    background=colors["surface"],shadow=False))
            style.element_create(element,"image",images[0],("disabled",images[1]),
                                 ("pressed",images[2]),("active",images[3]),("focus",images[4]),
                                 border=px(12),padding=0,sticky="nsew")
            cache[element]=images
        style.layout(f"{name}.TButton",[(element,{"sticky":"nsew","children":[
            ("Button.padding",{"sticky":"nsew","children":[("Button.label",{"sticky":"nsew"})]})]})])
    # No raster backing: its baked corners form a halo over acrylic surfaces.
    style.layout("Toolbar.TButton",[("Button.padding",{"sticky":"nsew","children":[
        ("Button.label",{"sticky":"nsew"})]})])
    style.map("Toolbar.TButton", background=[("pressed",colors["pressed"]),
              ("active",colors["hover"]), ("focus",colors["info_surface"])])
    entry=f"Mac{tag}.entry"
    if entry not in style.element_names():
        field_bg = colors.get("field", colors["hover"])
        field_outline = colors.get("field_outline", colors["border"])
        images=[rounded_photo(px(80),px(32),radius=px(7),fill=field_bg,
                              outline=field_outline if key=="border" else colors[key],
                              background=colors["card"]) for key in ("border","focus","error")]
        style.element_create(entry,"image",images[0],("invalid",images[2]),("focus",images[1]),border=px(10),padding=0,sticky="nsew")
        cache[entry]=images
    style.layout("TEntry",[(entry,{"sticky":"nsew","children":[
        ("Entry.padding",{"sticky":"nsew","children":[("Entry.textarea",{"sticky":"nsew"})]})]})])
    segment=f"Mac{tag}.segment"
    if segment not in style.element_names():
        images=[rounded_photo(px(90),px(34),radius=px(8),fill=colors[fill],outline=colors[border] if border=="focus" else None,
                              background=colors["card"])
                for fill,border in (("card","border"),("info_surface","accent"),("hover","border"),("card","focus"))]
        style.element_create(segment,"image",images[0],("focus",images[3]),
                             ("selected",images[1]),("active",images[2]),border=px(10),padding=0,sticky="nsew")
        cache[segment]=images
    style.layout("Theme.TRadiobutton",[(segment,{"sticky":"nsew","children":[
        ("Radiobutton.padding",{"sticky":"nsew","children":[("Radiobutton.label",{"sticky":"nsew"})]})]})])
    style.master._mac_button_images=cache


@lru_cache(maxsize=128)
def _render_checkbox_indicator(
    box_px: int,
    pad_px: int,
    gap_px: int,
    radius_px: int,
    stroke_px: int,
    check_px: int,
    focus_px: int,
    *,
    fill: str,
    outline: str | None,
    check_color: str | None,
    focus_color: str | None,
    background: str,
) -> Image.Image:
    total_w = box_px + 2 * pad_px + gap_px
    total_h = box_px + 2 * pad_px
    ss = 3
    img = Image.new("RGBA", (total_w * ss, total_h * ss), background)
    draw = ImageDraw.Draw(img)
    if focus_color:
        outer_r = (radius_px + pad_px) * ss
        draw.rounded_rectangle(
            (0, 0, (box_px + 2 * pad_px) * ss - 1, total_h * ss - 1),
            radius=outer_r,
            outline=focus_color,
            width=max(1, focus_px * ss),
        )
    x0 = pad_px * ss
    y0 = pad_px * ss
    bw = box_px * ss
    bh = box_px * ss
    draw.rounded_rectangle(
        (x0, y0, x0 + bw - 1, y0 + bh - 1),
        radius=radius_px * ss,
        fill=fill,
        outline=outline,
        width=max(1, stroke_px * ss) if outline else 0,
    )
    if check_color:
        p1 = (x0 + bw * 0.25, y0 + bh * 0.52)
        p2 = (x0 + bw * 0.43, y0 + bh * 0.70)
        p3 = (x0 + bw * 0.76, y0 + bh * 0.33)
        w = max(2, check_px * ss)
        draw.line([p1, p2, p3], fill=check_color, width=w, joint="curve")
        r = w / 2.0
        for px, py in (p1, p2, p3):
            draw.ellipse((px - r, py - r, px + r, py + r), fill=check_color)
    return img.resize((total_w, total_h), Image.Resampling.LANCZOS).convert("RGB")


def checkbox_indicator_image(
    scale: float,
    *,
    checked: bool,
    hovered: bool = False,
    pressed: bool = False,
    focused: bool = False,
    disabled: bool = False,
    colors: Mapping[str, str],
    background: str,
) -> Image.Image:
    """Render a 3x supersampled rounded checkbox indicator for Windows Tk."""
    box_px = max(12, round(16 * scale))
    pad_px = max(2, round(2 * scale))
    gap_px = max(5, round(7 * scale))
    radius_px = max(3, round(4.5 * scale))
    stroke_px = max(1, round(1.5 * scale))
    check_px = max(2, round(2.1 * scale))
    focus_px = max(1, round(1.5 * scale))

    outline: str | None = None
    check_color: str | None = None
    if disabled and checked:
        fill = colors["button_disabled"]
        check_color = mix_color(colors["button_text"], colors["button_disabled"], 0.35)
    elif disabled:
        fill = colors["trough"]
        outline = colors["border"]
    elif checked:
        if pressed:
            fill = colors["button_pressed"]
        elif hovered:
            fill = colors["accent_active"]
        else:
            fill = colors["accent"]
        check_color = colors["button_text"]
    else:
        field_outline = colors.get("field_outline", colors["muted"])
        if pressed:
            fill = colors["pressed"]
            outline = colors["accent"]
        elif hovered:
            fill = colors["hover"]
            outline = mix_color(colors["accent"], field_outline, 0.35)
        else:
            fill = colors.get("field", colors["card"])
            outline = field_outline

    focus_color = colors["focus"] if (focused and not disabled) else None
    return _render_checkbox_indicator(
        box_px,
        pad_px,
        gap_px,
        radius_px,
        stroke_px,
        check_px,
        focus_px,
        fill=fill,
        outline=outline,
        check_color=check_color,
        focus_color=focus_color,
        background=background,
    )


def configure_checkbuttons(style: ttk.Style, theme: Theme = LIGHT) -> None:
    """Replace clam's 'x' Checkbutton indicator with 3x supersampled theme sprites."""
    colors = theme.colors
    scale = dpi_scale(style.master)
    tag = f"{theme.name}{round(scale * 100)}"
    cache = getattr(style.master, "_mac_button_images", {})
    state_specs: tuple[tuple[str, ...], ...] = (
        ("disabled", "selected"),
        ("disabled",),
        ("selected", "pressed"),
        ("selected", "active"),
        ("selected", "focus"),
        ("selected",),
        ("pressed",),
        ("active",),
        ("focus",),
    )
    for style_name, bg_key in (("TCheckbutton", "surface"), ("Card.TCheckbutton", "card")):
        element = f"Mac{tag}{bg_key}.checkindicator"
        if element not in style.element_names():
            bg = colors[bg_key]
            base = ImageTk.PhotoImage(
                checkbox_indicator_image(scale, checked=False, colors=colors, background=bg),
                master=style.master,
            )
            photos = [base]
            for spec in state_specs:
                img = checkbox_indicator_image(
                    scale,
                    checked="selected" in spec,
                    hovered="active" in spec,
                    pressed="pressed" in spec,
                    focused="focus" in spec,
                    disabled="disabled" in spec,
                    colors=colors,
                    background=bg,
                )
                photos.append(ImageTk.PhotoImage(img, master=style.master))
            style.element_create(
                element,
                "image",
                photos[0],
                *((spec, photo) for spec, photo in zip(state_specs, photos[1:])),
                sticky="w",
            )
            cache[element] = photos
        style.layout(
            style_name,
            [
                (
                    "Checkbutton.padding",
                    {
                        "sticky": "nswe",
                        "children": [
                            (element, {"side": "left", "sticky": ""}),
                            ("Checkbutton.label", {"sticky": "nswe"}),
                        ],
                    },
                )
            ],
        )
    style.master._mac_button_images = cache


def combobox_palette(theme: Theme) -> dict[str, str]:
    """Pure colour derivation for themed ttk comboboxes and their popdown."""
    colors = theme.colors
    return {
        "field": colors["card"],
        "background": colors["card"],
        "foreground": colors["text"],
        "border": colors["border"],
        "arrow": colors["text"],
        "muted": colors["muted"],
        "hover": colors["hover"],
        "pressed": colors["pressed"],
        "disabled_field": colors["trough"],
        "select_background": colors["accent"],
        "select_foreground": colors["button_text"],
    }


def configure_combobox(style: ttk.Style, theme: Theme = LIGHT) -> None:
    """Restyle clam's TCombobox and its classic popdown Listbox per theme."""
    palette = combobox_palette(theme)
    style.configure(
        "TCombobox",
        fieldbackground=palette["field"],
        background=palette["background"],
        foreground=palette["foreground"],
        bordercolor=palette["border"],
        lightcolor=palette["border"],
        darkcolor=palette["border"],
        arrowcolor=palette["arrow"],
        insertcolor=palette["foreground"],
        selectbackground=palette["select_background"],
        selectforeground=palette["select_foreground"],
        relief="flat",
    )
    style.map(
        "TCombobox",
        fieldbackground=[
            ("disabled", palette["disabled_field"]),
            (("readonly", "focus"), palette["field"]),
            ("readonly", palette["field"]),
        ],
        foreground=[
            ("disabled", palette["muted"]),
            (("readonly", "focus"), palette["foreground"]),
            ("readonly", palette["foreground"]),
        ],
        background=[
            ("disabled", palette["field"]),
            ("pressed", palette["pressed"]),
            ("active", palette["hover"]),
        ],
        bordercolor=[("focus", palette["select_background"])],
        arrowcolor=[("disabled", palette["muted"])],
    )
    master = style.master
    if master is not None:
        master.option_add("*TCombobox*Listbox.background", palette["field"])
        master.option_add("*TCombobox*Listbox.foreground", palette["foreground"])
        master.option_add("*TCombobox*Listbox.selectBackground", palette["select_background"])
        master.option_add("*TCombobox*Listbox.selectForeground", palette["select_foreground"])


def recolor_combobox_popdown(combo: ttk.Combobox, palette: Mapping[str, str]) -> None:
    """Re-theme a popdown Listbox that already exists."""
    listbox_path = f"{combo}.popdown.f.l"
    try:
        if not combo.tk.call("winfo", "exists", listbox_path):
            return
        combo.tk.call(
            listbox_path, "configure",
            "-background", palette["field"],
            "-foreground", palette["foreground"],
            "-selectbackground", palette["select_background"],
            "-selectforeground", palette["select_foreground"],
        )
    except tk.TclError:
        pass


class Tooltip:
    def __init__(self, widget: tk.Misc, text: str, colors: Callable[[],Mapping[str,str]]):
        self.widget,self.text,self.colors=widget,text,colors
        self.window=None
        self.pending=None
        widget.bind("<Enter>",self._enter,add=True)
        widget.bind("<Leave>",self.hide,add=True)
        widget.bind("<ButtonPress>",self.hide,add=True)
        widget.bind("<Destroy>",self.hide,add=True)

    def _enter(self, event: tk.Event) -> None:
        self.hide()
        self.pending=self.widget.after(450,self._show)

    def _show(self) -> None:
        self.pending=None
        c=self.colors()
        self.window=tk.Toplevel(self.widget)
        self.window.withdraw()
        self.window.overrideredirect(True)
        hide_from_taskbar(self.window)
        self.window.attributes("-topmost",True)
        self.window.configure(background=c["card"])
        holder = tk.Frame(
            self.window, bg=c["card"],
            highlightbackground=c["border"], highlightthickness=1, borderwidth=0,
        )
        holder.pack(fill="both", expand=True)
        tk.Label(holder,text=self.text,bg=c["card"],fg=c["text"],padx=10,pady=6).pack()
        self.window.update_idletasks()
        self.window.geometry(f"+{self.widget.winfo_rootx()}+{self.widget.winfo_rooty()+self.widget.winfo_height()+6}")
        self.window.deiconify()
        apply_window_effects(self.window, c["surface"], glass=False)
        set_rounded_region(self.window, 8)

    def hide(self, event: tk.Event | None = None) -> None:
        if self.pending:
            self.widget.after_cancel(self.pending)
            self.pending=None
        if self.window:
            self.window.destroy()
            self.window=None


class ScrollableBody(tk.Frame):
    """Only the body scrolls; window actions are packed separately."""
    def __init__(self,master:tk.Misc,colors:Mapping[str,str]):
        super().__init__(master,bg=colors["surface"])
        self.canvas=tk.Canvas(self,bg=colors["surface"],highlightthickness=0,height=1)
        self.bar=ttk.Scrollbar(self,orient="vertical",command=self.canvas.yview)
        self.canvas.pack(side="left",fill="both",expand=True)
        self.content=ttk.Frame(self.canvas,padding=round(16*dpi_scale(master)))
        self.item=self.canvas.create_window(0,0,window=self.content,anchor="nw")
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.canvas.bind("<Configure>",self._resize)
        self.content.bind("<Configure>",self._content_changed)
        self._wrap_pending=None
        self._bound=set()
        self.content.bind("<Configure>",self._wrap_labels,add=True)
        self.bind("<Destroy>",self._cancel_wrap,add=True)

    def _cancel_wrap(self,event:tk.Event) -> None:
        if event.widget==self and self._wrap_pending is not None:
            self.after_cancel(self._wrap_pending)
            self._wrap_pending=None

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.configure(bg=colors["surface"])
        self.canvas.configure(bg=colors["surface"])

    def flush_wrap(self) -> None:
        if self._wrap_pending is not None:
            try:
                self.after_cancel(self._wrap_pending)
            except tk.TclError:
                pass
            self._wrap_pending = None
        self._apply_wrap()
        self._bind_children()

    def _wrap_labels(self,event:tk.Event) -> None:
        if self._wrap_pending is None:
            self._wrap_pending=self.after_idle(self._apply_wrap)

    def _apply_wrap(self) -> None:
        self._wrap_pending=None
        if not self.winfo_exists():
            return
        def visit(parent:tk.Misc) -> None:
            for child in parent.winfo_children():
                if not child.winfo_manager():
                    continue
                if (isinstance(child, (tk.Label, ttk.Label)) and getattr(child, "_wrap_to_parent", True)
                        and float(child.cget("wraplength") or 0) > 0):
                    if child.master.winfo_width()<100:
                        continue
                    inset=64 if child.master==self.content else 24
                    available=max(40,child.master.winfo_width()-round(inset*dpi_scale(self)))
                    grid_info=child.grid_info()
                    allocated=child.winfo_width()
                    sticky=str(grid_info.get("sticky",""))
                    if allocated>1 and "e" in sticky and "w" in sticky:
                        available=min(available,allocated)
                    if int(float(child.cget("wraplength")))!=available:
                        child.configure(wraplength=available)
                visit(child)
        visit(self.content)

    def _resize(self,event:tk.Event) -> None:
        self.canvas.itemconfigure(self.item,width=event.width)
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self._update_scrollbar()

    def _update_scrollbar(self) -> None:
        ch = self.canvas.winfo_height()
        if ch <= 2 or not self.winfo_viewable():
            return
        need = self.content.winfo_reqheight() > ch
        if need:
            if not self.bar.winfo_manager():
                self.bar.pack(side="right", fill="y")
        else:
            if self.bar.winfo_manager():
                self.bar.pack_forget()
            self.canvas.yview_moveto(0)

    def _bind_children(self) -> None:
        def visit(widget:tk.Misc) -> None:
            if widget is not self and widget is not self.canvas and widget is not self.content and not widget.winfo_manager():
                return
            if str(widget) not in self._bound:
                widget.bind("<MouseWheel>",self._wheel,add=True)
                widget.bind("<FocusIn>",self._reveal_focus,add=True)
                self._bound.add(str(widget))
            for child in widget.winfo_children():
                visit(child)
        visit(self)

    def _content_changed(self,event:tk.Event) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self._update_scrollbar()
        self._bind_children()

    def _reveal_focus(self,event:tk.Event) -> None:
        if self.content.winfo_height()<=self.canvas.winfo_height():
            return
        y=event.widget.winfo_rooty()-self.canvas.winfo_rooty()
        bottom=y+event.widget.winfo_height()
        visible=self.canvas.winfo_height()
        start=self.canvas.canvasy(0)
        if y<0:
            self.canvas.yview_moveto(max(0,(start+y-12)/self.content.winfo_height()))
        elif bottom>visible:
            self.canvas.yview_moveto((start+bottom-visible+12)/self.content.winfo_height())

    def _wheel(self,event:tk.Event) -> str | None:
        if self.content.winfo_reqheight()>self.canvas.winfo_height():
            self.canvas.yview_scroll(-(int(event.delta/120) or (1 if event.delta>0 else -1)),"units")
            return "break"
        return None

    def fit(self,max_height:int) -> int:
        self.update_idletasks()
        desired=self.content.winfo_reqheight()
        height=min(desired,max_height)
        if desired>height:
            self.bar.pack(side="right",fill="y")
        else:
            self.bar.pack_forget()
            self.canvas.yview_moveto(0)
        self.canvas.configure(height=max(1,height))
        return height


def set_rounded_region(
    window: tk.Toplevel,
    radius: int,
    *,
    width: int | None = None,
    height: int | None = None,
    redraw: bool = True,
) -> None:
    """Clip a borderless window to a native rounded region without color-key halos."""
    try:
        w = int(window.winfo_width() if width is None else width)
        h = int(window.winfo_height() if height is None else height)
        if w <= 1 or h <= 1:
            return
        hwnd_val = native_handle(window)
        rad = int(radius)
        region_key = (hwnd_val, w, h, rad)
        if getattr(window, "_rounded_region_key", None) == region_key:
            return
        gdi32 = ctypes.windll.gdi32
        user32 = ctypes.windll.user32
        gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
        gdi32.CreateRoundRectRgn.restype = ctypes.c_void_p
        user32.SetWindowRgn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
        user32.SetWindowRgn.restype = ctypes.c_int
        region = gdi32.CreateRoundRectRgn(
            0, 0, w + 1, h + 1, rad * 2, rad * 2
        )
        if region:
            result = user32.SetWindowRgn(
                ctypes.c_void_p(hwnd_val), region, 1 if redraw else 0
            )
            if result:
                window._rounded_region_key = region_key
            else:
                gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
                gdi32.DeleteObject(region)
    except (AttributeError, OSError, tk.TclError):
        return


def enable_rounded_corners(window: tk.Toplevel | tk.Tk) -> bool:
    """Request native Windows 11 rounded corners; older versions simply ignore it."""
    try:
        window.update_idletasks()
        dwmapi = ctypes.windll.dwmapi
        function: Any = dwmapi.DwmSetWindowAttribute
        function.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_uint32,
        ]
        function.restype = ctypes.c_long
        preference = ctypes.c_uint32(2)  # DWMWCP_ROUND
        hwnd = ctypes.c_void_p(native_handle(window))
        return function(hwnd, 33, ctypes.byref(preference), ctypes.sizeof(preference)) == 0
    except (AttributeError, OSError, tk.TclError):
        return False


@dataclass(frozen=True)
class WindowEffects:
    rounded: bool = False
    glass: bool = False
    shadow: bool = False


_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_APPWINDOW = 0x00040000


def hide_from_taskbar(window: tk.Toplevel) -> None:
    """Keep a withdrawn borderless overlay out of the Windows taskbar and Alt+Tab."""
    try:
        window.attributes("-toolwindow", True)
    except tk.TclError:
        pass


def _preserve_toolwindow_style(window: tk.Toplevel, hwnd_val: int) -> None:
    """Restore WS_EX_TOOLWINDOW if Tk attribute changes stripped it from an overlay."""
    override = getattr(window, "overrideredirect", None)
    if not callable(override):
        return
    try:
        if not override():
            return
        hwnd = hwnd_val or native_handle(window)
        if not hwnd:
            return
        user32 = ctypes.windll.user32
        get_long, set_long = user32.GetWindowLongPtrW, user32.SetWindowLongPtrW
        get_long.argtypes = [ctypes.c_void_p, ctypes.c_int]
        get_long.restype = ctypes.c_ssize_t
        set_long.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
        set_long.restype = ctypes.c_ssize_t
        exstyle = get_long(ctypes.c_void_p(hwnd), _GWL_EXSTYLE)
        desired = (exstyle | _WS_EX_TOOLWINDOW) & ~_WS_EX_APPWINDOW
        if desired != exstyle:
            set_long(ctypes.c_void_p(hwnd), _GWL_EXSTYLE, desired)
            try:
                set_pos = user32.SetWindowPos
                set_pos.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_void_p,
                    ctypes.c_int,
                    ctypes.c_int,
                    ctypes.c_int,
                    ctypes.c_int,
                    ctypes.c_uint,
                ]
                set_pos.restype = ctypes.c_int
                set_pos(ctypes.c_void_p(hwnd), None, 0, 0, 0, 0, 0x0037)
            except (AttributeError, OSError):
                pass
    except (AttributeError, OSError, tk.TclError):
        return


def native_handle(window: tk.Misc) -> int:
    """Tk exposes the client HWND; DWM needs its outer top-level wrapper."""
    user32 = ctypes.windll.user32
    user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    user32.GetAncestor.restype = ctypes.c_void_p
    return user32.GetAncestor(window.winfo_id(), 2) or window.winfo_id()


def transparency_enabled() -> bool:
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return bool(winreg.QueryValueEx(key, "EnableTransparency")[0])
    except OSError:
        return False


def apply_window_effects(window: tk.Toplevel, surface: str, *, glass: bool = True) -> WindowEffects:
    """Keep foreground opaque, exposing acrylic only through the surface colour.

    Failed/disabled composition leaves the ordinary solid Tk background intact.
    No global alpha or extra shadow window is used.
    """
    window._material_surface = surface
    window._material_glass = glass
    try:
        hwnd_val = native_handle(window)
    except (AttributeError, OSError, tk.TclError):
        hwnd_val = 0
    trans = transparency_enabled() if glass else False
    key = (hwnd_val, surface, glass, trans)
    if hwnd_val and getattr(window, "_applied_effects_key", None) == key and hasattr(window, "_window_effects"):
        return window._window_effects
    try:
        rounded = enable_rounded_corners(window)
        glass_applied = shadow = False
        try:
            window.attributes("-transparentcolor", "")
        except tk.TclError:
            result = WindowEffects(rounded)
            if hwnd_val:
                window._applied_effects_key = key
                window._window_effects = result
            return result
        try:
            hwnd_val = hwnd_val or native_handle(window)
            key = (hwnd_val, surface, glass, trans)
            hwnd = ctypes.c_void_p(hwnd_val)
            dwm = ctypes.windll.dwmapi
            dark = ctypes.c_uint32(int(sum(bytes.fromhex(surface[1:])) < 384))
            dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
            border = ctypes.c_uint32(0xFFFFFFFE)  # DWMWA_COLOR_NONE (Windows 11)
            dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border), ctypes.sizeof(border))
            # Suppress compositor and class drop shadows; never create a shadow HWND.
            policy = ctypes.c_int(1)  # DWMNCRP_DISABLED
            dwm.DwmSetWindowAttribute(hwnd, 2, ctypes.byref(policy), ctypes.sizeof(policy))
            class Margins(ctypes.Structure):
                _fields_ = [(name, ctypes.c_int) for name in ("left", "right", "top", "bottom")]
            dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(Margins(0, 0, 0, 0)))
            user32 = ctypes.windll.user32
            get_style, set_style = user32.GetClassLongPtrW, user32.SetClassLongPtrW
            get_style.argtypes = [ctypes.c_void_p, ctypes.c_int]
            get_style.restype = ctypes.c_size_t
            set_style.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t]
            set_style.restype = ctypes.c_size_t
            set_style(hwnd, -26, get_style(hwnd, -26) & ~0x00020000)
            if not glass or not transparency_enabled():
                result = WindowEffects(rounded, False, shadow)
                if hwnd_val:
                    window._applied_effects_key = key
                    window._window_effects = result
                return result

            class Accent(ctypes.Structure):
                _fields_ = [(name, ctypes.c_uint32) for name in ("state", "flags", "colour", "animation")]
            class CompositionData(ctypes.Structure):
                _fields_ = [("attribute", ctypes.c_int), ("data", ctypes.c_void_p), ("size", ctypes.c_size_t)]
            # Acrylic tint in AABBGGRR; keep enough translucency to reveal the desktop.
            red, green, blue = bytes.fromhex(surface[1:])
            tint = (0xC8 << 24) | (blue << 16) | (green << 8) | red
            accent = Accent(4, 0, tint, 0)
            data = CompositionData(19, ctypes.cast(ctypes.pointer(accent), ctypes.c_void_p), ctypes.sizeof(accent))
            compose = ctypes.windll.user32.SetWindowCompositionAttribute
            compose.argtypes = [ctypes.c_void_p, ctypes.POINTER(CompositionData)]
            compose.restype = ctypes.c_int
            if compose(hwnd, ctypes.byref(data)):
                try:
                    window.attributes("-transparentcolor", surface)
                    glass_applied = True
                except tk.TclError:
                    accent.state = 0
                    compose(hwnd, ctypes.byref(data))
        except (AttributeError, OSError, tk.TclError):
            pass
        result = WindowEffects(rounded, glass_applied, shadow)
        if hwnd_val:
            window._applied_effects_key = key
            window._window_effects = result
        return result
    finally:
        _preserve_toolwindow_style(window, hwnd_val)


def install_window_effects(window: tk.Toplevel, surface: str, radius: int | None = None, *, glass: bool = True) -> None:
    """Reapply after Tk has finished mapping/rebuilding the outer HWND."""
    pending: str | None = None
    window._material_glass = glass

    def apply() -> None:
        nonlocal pending
        pending = None
        if window.winfo_viewable():
            window._window_effects = apply_window_effects(
                window,
                getattr(window, "_material_surface", surface),
                glass=getattr(window, "_material_glass", glass),
            )
            target_radius = getattr(window, "_rounded_radius", radius)
            if target_radius is not None:
                window._rounded_region_key = None
                set_rounded_region(window, target_radius)

    def mapped(event: tk.Event) -> None:
        nonlocal pending
        if event.widget != window or pending is not None:
            return
        try:
            hwnd_val = native_handle(window)
        except (AttributeError, OSError, tk.TclError):
            hwnd_val = 0
        expected_glass = getattr(window, "_material_glass", glass)
        expected_key = (
            hwnd_val,
            getattr(window, "_material_surface", surface),
            expected_glass,
            transparency_enabled() if expected_glass else False,
        )
        if hwnd_val and getattr(window, "_applied_effects_key", None) == expected_key and radius is None:
            return
        pending = window.after_idle(apply)

    def destroyed(event: tk.Event) -> None:
        nonlocal pending
        if event.widget == window and pending is not None:
            window.after_cancel(pending)
            pending = None

    window.bind("<Map>", mapped, add=True)
    window.bind("<Destroy>", destroyed, add=True)


@contextmanager
def freeze_widget_redraw(widget: tk.Misc | None) -> Iterator[None]:
    """Suppress Win32 repaints on a mapped child container during atomic layout swaps."""
    if sys.platform != "win32" or widget is None:
        yield
        return
    try:
        if widget.winfo_toplevel() is widget:
            yield
            return
        if not widget.winfo_exists() or not widget.winfo_viewable():
            yield
            return
        hwnd = int(widget.winfo_id())
    except (AttributeError, OSError, ValueError, tk.TclError):
        yield
        return
    if not hwnd:
        yield
        return
    depth = getattr(widget, "_redraw_freeze_depth", 0)
    widget._redraw_freeze_depth = depth + 1
    user = ctypes.windll.user32
    if depth == 0:
        try:
            user.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
            user.SendMessageW.restype = ctypes.c_ssize_t
            user.SendMessageW(hwnd, 0x000B, 0, 0)  # WM_SETREDRAW(FALSE)
        except (AttributeError, OSError):
            pass
    try:
        yield
    finally:
        remaining = max(0, getattr(widget, "_redraw_freeze_depth", 1) - 1)
        widget._redraw_freeze_depth = remaining
        if remaining == 0:
            try:
                exists = widget.winfo_exists()
            except tk.TclError:
                exists = False
            if exists:
                try:
                    user.SendMessageW(hwnd, 0x000B, 1, 0)  # WM_SETREDRAW(TRUE)
                    user.RedrawWindow.argtypes = [wt.HWND, ctypes.c_void_p, wt.HANDLE, wt.UINT]
                    user.RedrawWindow.restype = wt.BOOL
                    # RDW_INVALIDATE | RDW_ERASE | RDW_ALLCHILDREN | RDW_UPDATENOW
                    user.RedrawWindow(hwnd, None, None, 0x0001 | 0x0004 | 0x0080 | 0x0100)
                except (AttributeError, OSError):
                    pass


def flush_view_layout(root_widget: tk.Misc | None) -> None:
    """Synchronously flush pending label wraps and RoundedPanel images before thaw."""
    if root_widget is None:
        return
    try:
        if not root_widget.winfo_exists():
            return
    except tk.TclError:
        return

    def visit_wrap(node: tk.Misc) -> None:
        if isinstance(node, ScrollableBody):
            node.flush_wrap()
        for child in node.winfo_children():
            if child.winfo_manager():
                visit_wrap(child)

    def visit_panels(node: tk.Misc) -> None:
        if isinstance(node, RoundedPanel):
            node.flush_redraw()
        for child in node.winfo_children():
            if child.winfo_manager():
                visit_panels(child)

    visit_wrap(root_widget)
    try:
        root_widget.update_idletasks()
    except tk.TclError:
        return
    visit_panels(root_widget)
