"""Chrome caption and theme-switcher icon buttons with shared hover/press state machine."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Mapping

from PIL import ImageTk

from . import motion as motion_tk
from .tk_icons import chrome_glyph_image, theme_icon_image
from .tk_surfaces import mix_color, rounded_photo
from .win32_display import dpi_scale


class _BaseChromeButton(tk.Canvas):
    """Shared hover/focus/press state machine for Fluent chrome canvas buttons."""

    def __init__(
        self,
        master: tk.Misc,
        command: Callable[[], None],
        colors: Mapping[str, str],
        *,
        cursor: str = "",
        width_dp: int = 28,
        height_dp: int = 28,
    ) -> None:
        self.command = command
        self.colors = colors
        self.hover = self.focused = self.pressed = False
        self.scale = dpi_scale(master)
        self._width_dp = max(16, int(width_dp))
        self._height_dp = max(16, int(height_dp))
        self._hover_t = 0.0
        self._press_t = 0.0
        self._focus_item: int | None = None
        kwargs: dict[str, object] = {
            "width": round(self._width_dp * self.scale),
            "height": round(self._height_dp * self.scale),
            "highlightthickness": 0,
            "borderwidth": 0,
            "takefocus": True,
            "background": colors["surface"],
        }
        if cursor:
            kwargs["cursor"] = cursor
        super().__init__(master, **kwargs)
        self._driver = motion_tk.HoverPressDriver(self, self._on_motion_frame)
        self.bind("<Enter>", lambda _e: self._state("hover", True))
        self.bind("<Leave>", lambda _e: self._state("hover", False))
        self.bind("<FocusIn>", lambda _e: self._state("focused", True))
        self.bind("<FocusOut>", lambda _e: self._state("focused", False))
        self.bind("<ButtonPress-1>", lambda _e: self._state("pressed", True))
        self.bind("<B1-Motion>", self._drag_motion)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Return>", lambda _e: self.command())
        self.bind("<space>", lambda _e: self.command())

    def _on_motion_frame(self, hover_t: float, press_t: float) -> None:
        self._hover_t = hover_t
        self._press_t = press_t
        self.draw()

    def _state(self, name: str, value: bool) -> None:
        setattr(self, name, value)
        if name in ("hover", "focused"):
            self._driver.set_hover(self.hover or self.focused)
            if name == "focused":
                self.draw()
        elif name == "pressed":
            self._driver.set_pressed(bool(value))
        else:
            self.draw()

    def _drag_motion(self, event: tk.Event) -> None:
        if not self.pressed:
            return
        inside = 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height()
        self.hover = inside
        want_press = 1.0 if inside else 0.0
        want_hover = 1.0 if (inside or self.focused) else 0.0
        press_anim = getattr(self._driver, "_press_anim", None)
        if press_anim is None or abs(press_anim.target - want_press) > 1e-6:
            self._driver.set_pressed(inside)
        hover_anim = getattr(self._driver, "_hover_anim", None)
        if hover_anim is None or abs(hover_anim.target - want_hover) > 1e-6:
            self._driver.set_hover(inside or self.focused)

    def _release(self, event: tk.Event) -> None:
        self.pressed = False
        inside = 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height()
        self.hover = inside
        press_anim = getattr(self._driver, "_press_anim", None)
        if (
            press_anim is None
            or abs(press_anim.target) > 1e-6
            or (not press_anim.is_running and abs(press_anim.current) > 1e-6)
        ):
            self._driver.set_pressed(False)
        if not inside:
            want_hover = 1.0 if self.focused else 0.0
            hover_anim = getattr(self._driver, "_hover_anim", None)
            if hover_anim is None or abs(hover_anim.target - want_hover) > 1e-6:
                self._driver.set_hover(self.focused)
        if inside:
            self.command()

    def _pixel_size(self) -> tuple[int, int]:
        return (
            max(16, round(self._width_dp * self.scale)),
            max(16, round(self._height_dp * self.scale)),
        )

    def _apply_dimensions(self) -> None:
        w, h = self._pixel_size()
        self.configure(width=w, height=h)

    def rescale(self, new_scale: float) -> None:
        """Resize button canvas and re-render vector artwork for a new DPI scale."""
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        scale = max(0.5, float(new_scale))
        if abs(scale - self.scale) < 1e-3:
            return
        self.scale = scale
        self._apply_dimensions()
        self.draw()

    def _draw_focus_indicator(self, colors: Mapping[str, str]) -> None:
        s = self.scale
        w, h = self._pixel_size()
        y = h - max(2, round(3 * s))
        x1, x2 = w * 0.30, w * 0.70
        if self.focused:
            if self._focus_item is None:
                self._focus_item = self.create_line(
                    x1, y, x2, y, fill=colors["focus"], width=max(1, round(2 * s)),
                )
            else:
                self.coords(self._focus_item, x1, y, x2, y)
                self.itemconfigure(self._focus_item, fill=colors["focus"], width=max(1, round(2 * s)), state="normal")
                self.tag_raise(self._focus_item)
        elif self._focus_item is not None:
            self.itemconfigure(self._focus_item, state="hidden")

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self.colors = colors
        self._driver.snap(1.0 if (self.hover or self.focused) else 0.0, 1.0 if self.pressed else 0.0)

    def draw(self) -> None:  # pragma: no cover - overridden by subclasses
        raise NotImplementedError


class ChromeButton(_BaseChromeButton):
    """Fluent rectangular window caption button (minimize / maximize / restore / close)."""

    def __init__(
        self,
        master: tk.Misc,
        icon: str,
        command: Callable[[], None],
        colors: Mapping[str, str],
        *,
        width: int = 46,
        height: int = 32,
        corner_radius: int = 0,
    ) -> None:
        self.icon = icon
        self._base_width_dp = max(16, int(width))
        self._base_height_dp = max(16, int(height))
        self._corner_radius = max(0, int(corner_radius))
        self._compact = False
        self._photo: ImageTk.PhotoImage | None = None
        self._img_item: int | None = None
        super().__init__(master, command, colors, width_dp=self._base_width_dp, height_dp=self._base_height_dp)
        self.draw()

    def set_compact(self, compact: bool) -> None:
        """Tighten caption button to 38x30dp on narrow (<420dp) windows."""
        want = bool(compact)
        if want == self._compact:
            return
        self._compact = want
        self._width_dp = 38 if want else self._base_width_dp
        self._height_dp = 30 if want else self._base_height_dp
        self._apply_dimensions()
        self.draw()

    def draw(self) -> None:
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        c = self.colors
        surface = c["surface"]
        self.configure(background=surface)
        active_t = max(self._hover_t, self._press_t)
        if self.icon == "close":
            close_hover = c.get("chrome_close_hover", "#C42B1C")
            close_pressed = c.get("chrome_close_pressed", "#B22417")
            close_fg = c.get("chrome_close_fg", "#FFFFFF")
            if active_t <= 0.001:
                fill = None
                color = c["text"]
            else:
                base_fill = mix_color(surface, close_hover, active_t)
                fill = mix_color(base_fill, close_pressed, self._press_t) if self._press_t > 0.001 else base_fill
                color = mix_color(c["text"], close_fg, active_t)
        else:
            if active_t <= 0.001:
                fill = None
            else:
                base_fill = mix_color(surface, c["hover"], active_t)
                fill = mix_color(base_fill, c["pressed"], self._press_t) if self._press_t > 0.001 else base_fill
            color = c["text"]
        w, h = self._pixel_size()
        y_off = round(self._press_t * 1.0 * 2.0) / 2.0
        img = chrome_glyph_image(
            self.icon,
            h,
            color,
            hover_fill=fill,
            background=surface,
            y_offset=y_off,
            width=w,
            height=h,
            corner_radius=round(self._corner_radius * self.scale) if self._corner_radius > 0 else 0,
        )
        self._photo = ImageTk.PhotoImage(img, master=self)
        if self._img_item is None:
            self._img_item = self.create_image(0, 0, image=self._photo, anchor="nw")
        else:
            self.itemconfigure(self._img_item, image=self._photo)
        self._draw_focus_indicator(c)


class ThemeIconButton(_BaseChromeButton):
    """Anti-aliased 28x26 (4px rounded rectangle) theme switcher button matching WindowChrome."""

    def __init__(
        self,
        master: tk.Misc,
        command: Callable[[], None],
        colors: Mapping[str, str],
        mode: str = "system",
    ) -> None:
        self.mode = mode
        self._bg_photo: ImageTk.PhotoImage | None = None
        self._icon_photo: ImageTk.PhotoImage | None = None
        self._icon_key: tuple[str, int, str] | None = None
        self._bg_item: int | None = None
        self._icon_item: int | None = None
        self._pulse_after: str | None = None
        super().__init__(master, command, colors, cursor="hand2", width_dp=28, height_dp=26)
        self.bind("<Destroy>", self._on_destroy, add=True)
        self.draw()

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self and self._pulse_after is not None:
            try:
                self.after_cancel(self._pulse_after)
            except tk.TclError:
                pass
            self._pulse_after = None

    def _finish_confirm_pulse(self) -> None:
        self._pulse_after = None
        try:
            if self.winfo_exists():
                self._driver.set_pressed(False)
        except tk.TclError:
            pass

    def _run_confirm_pulse(self) -> None:
        self._pulse_after = None
        try:
            if not self.winfo_exists() or not self.winfo_viewable():
                return
        except tk.TclError:
            return
        if not motion_tk.prefers_reduced_motion():
            self._driver.set_pressed(True)
            self._pulse_after = self.after(60, self._finish_confirm_pulse)

    def set_mode(self, mode: str) -> None:
        if mode != self.mode:
            self.mode = mode
            self.draw()
            try:
                viewable = bool(self.winfo_viewable())
            except tk.TclError:
                viewable = False
            if viewable and not motion_tk.prefers_reduced_motion():
                if self._pulse_after is not None:
                    try:
                        self.after_cancel(self._pulse_after)
                    except tk.TclError:
                        pass
                self._driver.set_pressed(True)
                try:
                    self._pulse_after = self.after(60, self._finish_confirm_pulse)
                except tk.TclError:
                    self._pulse_after = None

    def draw(self) -> None:
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        c, s = self.colors, self.scale
        surface = c["surface"]
        self.configure(background=surface)
        w, h = self._pixel_size()
        active_t = max(self._hover_t, self._press_t)
        if active_t > 0.001:
            base_fill = mix_color(surface, c["hover"], active_t)
            fill = mix_color(base_fill, c["pressed"], self._press_t) if self._press_t > 0.001 else base_fill
            rad = max(2, round(4 * s))
            self._bg_photo = rounded_photo(w, h, radius=rad, fill=fill, background=surface, master=self)
            if self._bg_item is None:
                self._bg_item = self.create_image(w / 2.0, h / 2.0, image=self._bg_photo, anchor="center")
            else:
                self.coords(self._bg_item, w / 2.0, h / 2.0)
                self.itemconfigure(self._bg_item, image=self._bg_photo, state="normal")
        elif self._bg_item is not None:
            self.itemconfigure(self._bg_item, state="hidden")
        icon_sz = max(12, round(15 * s))
        icon_key = (self.mode, icon_sz, c["text"])
        if icon_key != self._icon_key or self._icon_photo is None:
            self._icon_key = icon_key
            img = theme_icon_image(self.mode, icon_sz, c["text"])
            self._icon_photo = ImageTk.PhotoImage(img, master=self)
        cy = h / 2.0 + round(self._press_t * 1.0 * s * 2.0) / 2.0
        if self._icon_item is None:
            self._icon_item = self.create_image(w / 2.0, cy, image=self._icon_photo, anchor="center")
        else:
            self.itemconfigure(self._icon_item, image=self._icon_photo)
            self.coords(self._icon_item, w / 2.0, cy)
            self.tag_raise(self._icon_item)
        self._draw_focus_indicator(c)
