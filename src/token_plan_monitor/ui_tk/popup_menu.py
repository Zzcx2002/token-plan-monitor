"""Unified Windows 11 Fluent custom popover menu for tray, card, and island."""
from __future__ import annotations

import ctypes
import sys
import time
import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from ctypes import wintypes as wt
from dataclasses import dataclass
from typing import Any

from PIL import ImageTk

from ..core.appearance import headroom_palette, headroom_threshold_color, installed_numeric_font
from . import motion as motion_tk
from .tk_icons import dot_image, menu_icon_image, radio_indicator_image, to_photo, toggle_switch_image
from .tk_surfaces import mix_color, pill_photo, progress_bar_image, rounded_photo
from .win32_display import dpi_scale, load_win32_dll, native_handle, work_area_for_point
from .win32_effects import apply_window_effects, hide_from_taskbar, install_window_effects, set_rounded_region

__all__ = [
    "FloatingMenu", "MenuAction", "MenuEntry", "MenuSeparator",
    "MenuSummaryHeader", "MenuSummaryQuota", "compute_menu_geometry",
]

_VK_LBUTTON, _VK_RBUTTON, _VK_MBUTTON = 0x01, 0x02, 0x04
_DISMISS_POLL_MS, _FOREGROUND_GRACE_SEC = 25, 0.18
_DISMISS_USER: Any = None
_FOCUS_USER: Any = None
_LATIN_FONT_CACHE: str | None = None
_QUOTA_TONES = {
    "neutral": "text", "ok": "success", "success": "success",
    "warning": "warning", "error": "error", "info": "accent", "accent": "accent", "muted": "muted",
}


@dataclass(frozen=True)
class MenuSummaryQuota:
    label: str
    value: str
    remaining: float
    headroom: str
    tone: str = "neutral"
    risk: str = ""
    threshold: float = 10.0


@dataclass(frozen=True)
class MenuSummaryHeader:
    title: str
    status: str
    status_tone: str = "ok"
    quotas: tuple[MenuSummaryQuota, ...] = ()
    metered_line: str = ""
    agent_line: str = ""
    agent_tone: str = "info"
    updated: str = ""
    on_click: Callable[[], None] | None = None


@dataclass(frozen=True)
class MenuAction:
    label: str
    command: Callable[[], None] | None = None
    key: str = ""
    icon: str | None = None
    enabled: bool = True
    checked: bool | None = None
    radio_selected: bool | None = None
    danger: bool = False
    primary: bool = False
    badge: str = ""


@dataclass(frozen=True)
class MenuSeparator:
    pass


MenuEntry = MenuAction | MenuSeparator


@dataclass
class _RowVisual:
    item: MenuAction
    rect: tuple[int, int, int, int]
    label_id: int
    icon_id: int | None
    icon_size: int
    normal_icon: ImageTk.PhotoImage | None = None
    hover_icon: ImageTk.PhotoImage | None = None


def compute_menu_geometry(
    anchor_x: int, anchor_y: int, width: int, height: int, work_area: tuple[int, int, int, int],
    *, align_x: str = "left", align_y: str = "below", gap: int = 6, margin: int = 8,
) -> tuple[int, int]:
    """Position a popover menu relative to an anchor and clamp inside work_area."""
    left, top, right, bottom = work_area
    if align_x == "right":
        x = anchor_x if anchor_x - width < left + margin else anchor_x - width
    else:
        x = anchor_x - width if anchor_x + width > right - margin else anchor_x
    if align_y == "above":
        y = anchor_y + gap if anchor_y - height - gap < top + margin else anchor_y - height - gap
    else:
        y = anchor_y - height - gap if anchor_y + gap + height > bottom - margin else anchor_y + gap
    min_x, min_y = left + margin, top + margin
    return (
        max(min_x, min(x, max(min_x, right - width - margin))),
        max(min_y, min(y, max(min_y, bottom - height - margin))),
    )


def _fit_text(text: str, font: tkfont.Font, max_w: float) -> str:
    if not text or max_w <= 0:
        return ""
    if font.measure(text) <= max_w:
        return text
    if font.measure("…") > max_w:
        return ""
    while text and font.measure(text + "…") > max_w:
        text = text[:-1]
    return text.rstrip() + "…"


def _status_palette(colors: Mapping[str, str], tone: str) -> tuple[str, str, str]:
    if tone == "subagent":
        sub = colors.get("subagent", colors["accent"])
        return colors.get("subagent_surface", colors["trough"]), sub, sub
    k = tone if tone in ("ok", "warning", "error", "info", "muted") else "muted"
    return colors.get(f"status_{k}_tint", colors["trough"]), colors.get(f"status_{k}_dot", colors["muted"]), colors.get(f"status_{k}_text", colors["text"])


def _resolve_latin_font(root: tk.Misc, fallback: str) -> str:
    global _LATIN_FONT_CACHE
    if not _LATIN_FONT_CACHE:
        with suppress(tk.TclError, RuntimeError):
            _LATIN_FONT_CACHE = installed_numeric_font(tkfont.families(root))
    return _LATIN_FONT_CACHE or fallback


def _win32_dismiss_api() -> Any:
    global _DISMISS_USER
    if sys.platform != "win32":
        return None
    u32 = load_win32_dll("user32")
    if u32 is None or not all(hasattr(u32, a) for a in ("GetForegroundWindow", "GetAsyncKeyState", "GetCursorPos")):
        return None
    if u32 is not _DISMISS_USER:
        with suppress(AttributeError, TypeError):
            u32.GetForegroundWindow.argtypes, u32.GetForegroundWindow.restype = [], ctypes.c_void_p
            u32.GetAsyncKeyState.argtypes, u32.GetAsyncKeyState.restype = [ctypes.c_int], ctypes.c_short
            u32.GetCursorPos.argtypes, u32.GetCursorPos.restype = [ctypes.POINTER(wt.POINT)], wt.BOOL
        _DISMISS_USER = u32
    return u32


def _focus_win32_window(hwnd: int) -> None:
    global _FOCUS_USER
    if sys.platform == "win32" and hwnd:
        with suppress(AttributeError, OSError, TypeError):
            u32 = load_win32_dll("user32")
            if u32 is not None and hasattr(u32, "SetForegroundWindow"):
                if u32 is not _FOCUS_USER:
                    u32.SetForegroundWindow.argtypes, u32.SetForegroundWindow.restype = [ctypes.c_void_p], wt.BOOL
                    _FOCUS_USER = u32
                u32.SetForegroundWindow(ctypes.c_void_p(hwnd))


def _buttons_state(u32: Any) -> tuple[tuple[bool, bool], ...]:
    states: list[tuple[bool, bool]] = []
    for vk in (_VK_LBUTTON, _VK_RBUTTON, _VK_MBUTTON):
        raw = int(u32.GetAsyncKeyState(vk))
        states.append((bool(raw & 0x8000), bool(raw & 0x0001)))
    return tuple(states)


class FloatingMenu:
    """Borderless, DPI-scaled Windows 11 Fluent popover menu rendered on Canvas."""

    _active: FloatingMenu | None = None

    @classmethod
    def active(cls) -> FloatingMenu | None:
        return cls._active

    @classmethod
    def close_active(cls) -> None:
        if cls._active is not None:
            cls._active.close()

    def __init__(
        self, root: tk.Tk, *, colors: Mapping[str, str], font_family: str, items: Sequence[MenuEntry],
        header: MenuSummaryHeader | None = None, min_width: int = 224, max_width: int = 296,
        title: str = "Token Plan Monitor 菜单", on_close: Callable[[], None] | None = None,
    ) -> None:
        self.root, self.colors, self.font_family = root, colors, font_family
        self._items: tuple[MenuEntry, ...] = tuple(items)
        self._header, self._min_width, self._max_width = header, min_width, max_width
        self._title, self._on_close, self._scale = title, on_close, dpi_scale(root)
        numeric = _resolve_latin_font(root, font_family)
        self._title_font = tkfont.Font(root=root, family=font_family, size=10, weight="bold")
        self._item_font = tkfont.Font(root=root, family=font_family, size=9)
        self._bold_font = tkfont.Font(root=root, family=font_family, size=9, weight="bold")
        self._meta_font = tkfont.Font(root=root, family=font_family, size=8)
        self._badge_font = tkfont.Font(root=root, family=font_family, size=8, weight="bold")
        self._value_font = tkfont.Font(root=root, family=numeric, size=9, weight="bold")
        self._window: tk.Toplevel | None = None
        self._canvas: tk.Canvas | None = None
        self._hwnd, self._bounds, self._opened_at = 0, (0, 0, 0, 0), 0.0
        self._closed, self._close_notified = False, False
        self._prev_buttons: tuple[bool, ...] = (False, False, False)
        self._initial_fg, self._had_foreground = 0, False
        self._row_h, self._sep_h, self._show_header_updated = round(32 * self._scale), round(9 * self._scale), True
        self._poll_after: str | None = None
        self._focus_after: str | None = None
        self._reset_canvas_state()

    def _reset_canvas_state(self) -> None:
        if getattr(self, "_hover_anim", None) is not None:
            self._hover_anim.stop()
        self._hover_anim: motion_tk.ValueAnimator | None = None
        self._images: list[ImageTk.PhotoImage] = []
        self._hover_item: int | None = None
        self._hover_row_photo: ImageTk.PhotoImage | None = None
        self._header_tint_photo: ImageTk.PhotoImage | None = None
        self._hover_t: float = 0.0
        self._hover_last_key: tuple[object, ...] | None = None
        self._pressed_id: str | int | None = None
        self._header_bg_item: int | None = None
        self._header_bg_normal: ImageTk.PhotoImage | None = None
        self._header_bg_hover: ImageTk.PhotoImage | None = None
        self._header_slot_fill: str = ""
        self._header_hover_fill: str = ""
        self._header_box_spec: tuple[int, int, int] = (0, 0, 0)
        self._header_rect: tuple[int, int, int, int] | None = None
        self._rows: dict[int, _RowVisual] = {}
        self._nav_order: list[str | int] = []
        self._hover_id: str | int | None = None

    @property
    def window(self) -> tk.Toplevel | None:
        return self._window

    def winfo_exists(self) -> bool:
        if not self._closed and self._window is not None:
            with suppress(tk.TclError):
                return bool(self._window.winfo_exists())
        return False

    def labels(self) -> tuple[str, ...]:
        return tuple(e.label for e in self._items if isinstance(e, MenuAction))

    def popup(
        self, anchor_x: int, anchor_y: int, *, align_x: str = "left", align_y: str = "below",
        work_area: tuple[int, int, int, int] | None = None,
    ) -> None:
        FloatingMenu.close_active()
        self._closed, self._close_notified = False, False
        s, c = self._scale, self.colors
        has_icons = any(isinstance(e, MenuAction) and e.icon is not None for e in self._items)
        try:
            area = work_area if work_area is not None else work_area_for_point(self.root, anchor_x, anchor_y)[0]
            avail_h = max(120, area[3] - area[1] - 16)
            width, height = self._measure_layout(has_icons, avail_h)
            x, y = compute_menu_geometry(anchor_x, anchor_y, width, height, area, align_x=align_x, align_y=align_y)

            win = tk.Toplevel(self.root)
            FloatingMenu._active = self
            win.withdraw()
            win.title(self._title)
            win.overrideredirect(True)
            hide_from_taskbar(win)
            win.attributes("-topmost", True)
            win.resizable(False, False)
            win.configure(background=c["surface"])
            radius = round(12 * s)
            win._rounded_radius = radius
            canvas = tk.Canvas(win, width=width, height=height, bg=c["surface"], highlightthickness=0, borderwidth=0)
            canvas.pack(fill="both", expand=True)
            self._window, self._canvas, self._bounds = win, canvas, (x, y, x + width, y + height)
            self._render(width, height, radius, has_icons)
            self._bind_events(win, canvas)

            win.geometry(f"{width}x{height}+{x}+{y}")
            win.update_idletasks()
            with suppress(tk.TclError):
                win.attributes("-alpha", 0.0)
            install_window_effects(win, c["surface"], radius, glass=False)
            apply_window_effects(win, c["surface"], glass=False)
            set_rounded_region(win, radius, width=width, height=height)
            win.deiconify()
            win.lift()
            motion_tk.fade_in_overlay(
                win,
                duration_ms=100,
                start_alpha=0.1,
                offset_y=round(4 * s),
                target_x=x,
                target_y=y,
            )
            self._hwnd = 0
            with suppress(AttributeError, OSError, tk.TclError):
                self._hwnd = int(native_handle(win) or 0)
            _focus_win32_window(self._hwnd)
            with suppress(tk.TclError):
                win.focus_force()
            self._start_dismiss_watcher()
        except tk.TclError:
            self.close()

    def _badge_size(self, text: str) -> tuple[int, int]:
        s = self._scale
        return max(round(34 * s), round(25 * s + self._badge_font.measure(text))), round(18 * s)

    def _header_height(self, *, include_updated: bool = True) -> int:
        hdr, s = self._header, self._scale
        if hdr is None:
            return 0
        return (
            round(36 * s) + (round(5 * s) + len(hdr.quotas) * round(21 * s) if hdr.quotas else 0)
            + (round(20 * s) if hdr.metered_line else 0) + (round(20 * s) if hdr.agent_line else 0)
            + (round(18 * s) if (hdr.updated and include_updated) else 0)
        )

    def _measure_layout(self, has_icons: bool, max_height: int | None = None) -> tuple[int, int]:
        s = self._scale
        pad_x, pad_y = round(6 * s), round(6 * s)
        icon_reserve = (max(12, round(14 * s)) + round(8 * s)) if has_icons else 0
        min_w = round(self._min_width * s)
        max_w = max(min_w, round(self._max_width * s))
        needed_w = float(min_w)
        if self._header is not None:
            bw = self._badge_size(self._header.status)[0] if self._header.status else 0
            needed_w = max(needed_w, 2 * pad_x + round(20 * s) + self._title_font.measure(self._header.title) + (bw + round(10 * s) if bw else 0))
            if self._header.quotas:
                needed_w = max(needed_w, round(248 * s))
        for e in self._items:
            if isinstance(e, MenuAction):
                font = self._bold_font if e.primary else self._item_font
                acc_w = (round(38 * s) if e.checked is not None else round(24 * s) if e.radio_selected is not None
                         else (self._meta_font.measure(e.badge) + round(12 * s) if e.badge else 0))
                needed_w = max(needed_w, 2 * pad_x + round(26 * s) + icon_reserve + font.measure(e.label) + acc_w)
        n_rows = sum(1 for e in self._items if isinstance(e, MenuAction))
        n_seps = sum(1 for e in self._items if isinstance(e, MenuSeparator))
        row_h, sep_h, show_upd = round(32 * s), round(9 * s), True

        def _total(rh: int, sh: int, upd: bool) -> int:
            hdr_h = (self._header_height(include_updated=upd) + (round(4 * s) if self._items else 0)) if self._header else 0
            return pad_y * 2 + hdr_h + n_rows * rh + n_seps * sh

        total_h = _total(row_h, sep_h, show_upd)
        if max_height is not None and total_h > max_height:
            if self._header is not None and self._header.updated:
                show_upd = False
                total_h = _total(row_h, sep_h, show_upd)
            if total_h > max_height and n_seps:
                sep_h = max(5, round(6 * s))
                total_h = _total(row_h, sep_h, show_upd)
            if total_h > max_height and n_rows:
                min_rh = max(round(22 * s), self._item_font.metrics("linespace") + round(6 * s))
                overflow = total_h - max_height
                row_h = max(min_rh, row_h - (overflow + n_rows - 1) // n_rows)
                total_h = _total(row_h, sep_h, show_upd)
        self._row_h, self._sep_h, self._show_header_updated = row_h, sep_h, show_upd
        return max(min_w, min(max_w, round(needed_w))), max(round(24 * s), total_h)

    def _row_colors(self, item: MenuAction) -> tuple[str, str, str, str, str | None]:
        c = self.colors
        if not item.enabled:
            dim = mix_color(c["muted"], c["card_bottom"], 0.35)
            return dim, dim, dim, dim, None
        if item.danger:
            err_fg = c.get("status_error_text", c["error"])
            return c["text"], err_fg, c["muted"], err_fg, c.get("status_error_tint", c["hover"])
        return c["text"], c["text"], (c["accent"] if item.primary else c["muted"]), c["accent"], c["hover"]

    def _put_img(self, canvas: tk.Canvas, x: float, y: float, photo: ImageTk.PhotoImage, anchor: str = "nw", tag: str = "fg_layer") -> int:
        self._images.append(photo)
        return canvas.create_image(x, y, image=photo, anchor=anchor, tags=(tag,))

    def _put_txt(self, canvas: tk.Canvas, x: float, y: float, text: str, font: tkfont.Font, fill: str, anchor: str = "w") -> int:
        return canvas.create_text(x, y, text=text, font=font, fill=fill, anchor=anchor, tags=("fg_layer",))

    def _render(self, width: int, height: int, radius: int, has_icons: bool) -> None:
        canvas = self._canvas
        if canvas is None:
            return
        s, c = self._scale, self.colors
        self._reset_canvas_state()
        self._hover_anim = motion_tk.ValueAnimator(
            canvas, self._on_hover_frame, duration_ms=motion_tk.DUR_HOVER, easing=motion_tk.ease_enter, initial=0.0,
        )
        self._put_img(
            canvas, 0, 0,
            rounded_photo(width, height, radius=radius, fill=c["card_top"], end_fill=c["card_bottom"],
                          outline=c["border"], background=c["surface"], master=canvas),
            tag="bg_layer",
        )
        pad_x, y = round(6 * s), round(6 * s)
        if self._header is not None:
            y = self._draw_header(canvas, pad_x, y, width - pad_x) + (round(4 * s) if self._items else 0)
        row_h, sep_h, sep_inset = self._row_h, self._sep_h, round(12 * s)
        sep_col = mix_color(c["border"], c["card_bottom"], 0.25)
        for idx, entry in enumerate(self._items):
            if isinstance(entry, MenuSeparator):
                canvas.create_line(sep_inset, y + sep_h / 2.0, width - sep_inset, y + sep_h / 2.0, fill=sep_col, width=1, tags=("fg_layer",))
                y += sep_h
            else:
                self._draw_action_row(canvas, idx, entry, pad_x, y, width - pad_x, y + row_h, has_icons)
                y += row_h

    def _draw_header(self, canvas: tk.Canvas, x1: int, y1: int, x2: int) -> int:
        hdr = self._header
        assert hdr is not None
        s, c = self._scale, self.colors
        box_w, box_h, rad = max(1, x2 - x1), self._header_height(include_updated=self._show_header_updated), round(8 * s)
        y2, outline = y1 + box_h, c["border"]
        slot_fill = mix_color(c.get("hud_slot", c["card"]), c.get("well_inset", c["surface"]), 0.45)
        hover_fill = c.get("hud_slot_active", c["hover"])
        self._header_slot_fill, self._header_hover_fill = slot_fill, hover_fill
        self._header_box_spec = (box_w, box_h, rad)
        self._header_bg_normal = rounded_photo(box_w, box_h, radius=rad, fill=slot_fill, outline=outline, master=canvas)
        if hdr.on_click is not None:
            self._header_bg_hover = rounded_photo(box_w, box_h, radius=rad, fill=hover_fill, outline=outline, master=canvas)
            self._images.append(self._header_bg_hover)
            self._header_rect = (x1, y1, x2, y2)
            self._nav_order.append("__header__")
        self._header_bg_item = self._put_img(canvas, x1, y1, self._header_bg_normal)

        ix1, ix2, hy = x1 + round(10 * s), x2 - round(10 * s), y1 + round(8 * s)
        top_cy, title_right = hy + round(10 * s), ix2
        if hdr.status:
            tint, dot_c, fg_c = _status_palette(c, hdr.status_tone)
            max_bw, (raw_w, bh), dot_d = max(round(44 * s), round((ix2 - ix1) * 0.46)), self._badge_size(hdr.status), max(6, round(6 * s))
            st_text = _fit_text(hdr.status, self._badge_font, max(8.0, min(max_bw, raw_w) - (dot_d + round(19 * s))))
            bw = min(max_bw, self._badge_size(st_text)[0])
            bx1 = ix2 - bw
            self._put_img(canvas, round(bx1), round(top_cy - bh / 2.0), pill_photo(bw, bh, fill=tint, master=canvas))
            self._put_img(canvas, round(bx1 + 7 * s), round(top_cy - dot_d / 2.0), to_photo(dot_image(dot_d, dot_c), master=canvas))
            self._put_txt(canvas, bx1 + round(7 * s) + dot_d + round(4 * s), top_cy - round(0.5 * s), st_text, self._badge_font, fg_c)
            title_right = bx1 - round(8 * s)
        self._put_txt(canvas, ix1, top_cy, _fit_text(hdr.title, self._title_font, max(12.0, title_right - ix1)), self._title_font, c["text"])
        hy += round(20 * s)
        if hdr.quotas:
            hy = self._draw_quota_rows(canvas, hdr.quotas, ix1, ix2, hy + round(5 * s))
        if hdr.metered_line:
            self._put_txt(canvas, ix1, hy + round(12 * s), _fit_text(hdr.metered_line, self._meta_font, max(12.0, ix2 - ix1)), self._meta_font, c["muted"])
            hy += round(20 * s)
        if hdr.agent_line:
            _, dot_c, fg_c = _status_palette(c, hdr.agent_tone)
            dot_d, acy = max(6, round(6 * s)), hy + round(12 * s)
            self._put_img(canvas, round(ix1), round(acy - dot_d / 2.0), to_photo(dot_image(dot_d, dot_c), master=canvas))
            tx = ix1 + dot_d + round(6 * s)
            self._put_txt(canvas, tx, acy, _fit_text(hdr.agent_line, self._meta_font, max(12.0, ix2 - tx)), self._meta_font, fg_c)
            hy += round(20 * s)
        if hdr.updated and self._show_header_updated:
            self._put_txt(canvas, ix1, hy + round(10 * s), _fit_text(hdr.updated, self._meta_font, max(12.0, ix2 - ix1)), self._meta_font, c["muted"])
        return y2

    def _draw_quota_rows(self, canvas: tk.Canvas, quotas: tuple[MenuSummaryQuota, ...], ix1: int, ix2: int, start_y: int) -> int:
        s, c = self._scale, self.colors
        row_h, bar_h = round(21 * s), max(4, round(4 * s))
        label_w = min(round(54 * s), max(round(36 * s), max(self._meta_font.measure(q.label) for q in quotas) + round(4 * s)))
        val_w = max(round(38 * s), max(self._value_font.measure(q.value) for q in quotas) + round(2 * s))
        bar_x1, bar_w = ix1 + label_w + round(6 * s), (ix2 - val_w - round(8 * s)) - (ix1 + label_w + round(6 * s))
        y = start_y
        for q in quotas:
            cy = y + row_h / 2.0
            self._put_txt(canvas, ix1, cy, _fit_text(q.label, self._meta_font, label_w), self._meta_font, c["muted"])
            if bar_w >= 12:
                sc, ec = headroom_palette(c, q.headroom)
                show_thresh = float(q.threshold) if (q.threshold > 0 and (q.remaining <= max(25.0, q.threshold + 15.0) or bool(q.risk))) else None
                bar = progress_bar_image(
                    bar_w, bar_h, q.remaining, c["trough"], sc, ec,
                    threshold=show_thresh, show_ticks=False, show_tip=True,
                    depleted_trough=c.get("depleted_trough"), tick_color=c.get("headroom_tick"),
                    threshold_color=headroom_threshold_color(c, q.remaining, q.threshold),
                )
                self._put_img(canvas, bar_x1, round(cy - bar_h / 2.0), to_photo(bar, master=canvas))
            self._put_txt(canvas, ix2, cy, q.value, self._value_font, c.get(_QUOTA_TONES.get(q.tone, q.tone), c["text"]), anchor="e")
            y += row_h
        return y

    def _draw_action_row(
        self, canvas: tk.Canvas, idx: int, item: MenuAction, x1: int, y1: int, x2: int, y2: int, has_icons: bool,
    ) -> None:
        s, c = self._scale, self.colors
        cy = (y1 + y2) / 2.0
        normal_fg, _, icon_norm, _, _ = self._row_colors(item)
        icon_sz, inner_left = max(12, round(14 * s)), x1 + round(10 * s)
        icon_id, normal_icon = None, None
        if has_icons and item.icon is not None:
            normal_icon = to_photo(menu_icon_image(item.icon, icon_sz, icon_norm), master=canvas)
            icon_id = self._put_img(canvas, inner_left + icon_sz / 2.0, cy, normal_icon, anchor="center")
        text_x = inner_left + (icon_sz + round(8 * s) if has_icons else 0)
        right_edge = x2 - round(10 * s)
        if item.checked is not None:
            sw_w, sw_h = round(28 * s), round(16 * s)
            on_f = c["accent"] if item.enabled else mix_color(c["accent"], c["card_bottom"], 0.5)
            off_f = mix_color(c["trough"], c["muted"], 0.34)
            knob_f = c["button_text"] if item.enabled else mix_color(c["button_text"], c["card_bottom"], 0.35)
            self._put_img(
                canvas, right_edge, cy,
                to_photo(toggle_switch_image(sw_w, sw_h, bool(item.checked), on_fill=on_f, off_fill=off_f, knob_fill=knob_f, off_outline=c["border"]), master=canvas),
                anchor="e",
            )
            right_edge -= sw_w + round(8 * s)
        elif item.radio_selected is not None:
            r_sz = max(12, round(14 * s))
            r_acc, r_bdr = (c["accent"], c["muted"]) if item.enabled else (normal_fg, normal_fg)
            self._put_img(canvas, right_edge, cy, to_photo(radio_indicator_image(r_sz, bool(item.radio_selected), accent=r_acc, border=r_bdr), master=canvas), anchor="e")
            right_edge -= r_sz + round(8 * s)
        elif item.badge:
            self._put_txt(canvas, right_edge, cy, item.badge, self._meta_font, c["muted"] if item.enabled else normal_fg, anchor="e")
            right_edge -= self._meta_font.measure(item.badge) + round(8 * s)
        font = self._bold_font if item.primary else self._item_font
        label_id = self._put_txt(canvas, text_x, cy, _fit_text(item.label, font, max(16.0, right_edge - text_x)), font, normal_fg)
        self._rows[idx] = _RowVisual(item, (x1, y1, x2, y2), label_id, icon_id, icon_sz, normal_icon)
        if item.enabled:
            self._nav_order.append(idx)

    def _bind_events(self, win: tk.Toplevel, canvas: tk.Canvas) -> None:
        canvas.bind("<Motion>", lambda e: self._set_hover(self._hit_test(e.x, e.y)))
        canvas.bind("<Leave>", lambda _e: self._on_leave())
        canvas.bind("<ButtonPress-1>", self._on_press)
        canvas.bind("<B1-Motion>", self._on_press_motion)
        canvas.bind("<ButtonRelease-1>", self._on_release)
        for target in (win, canvas):
            target.bind("<Escape>", lambda _e: (self.close(), "break")[1])
            target.bind("<Up>", lambda _e: self._on_key_move(-1))
            target.bind("<Down>", lambda _e: self._on_key_move(1))
            for key in ("<Return>", "<KP_Enter>", "<space>"):
                target.bind(key, lambda _e: (self._hover_id is not None and self._activate_target(self._hover_id), "break")[1])
        win.bind("<FocusOut>", self._on_focus_out)
        win.bind("<Destroy>", lambda e: (setattr(self, "_window", None), self.close()) if e.widget is self._window else None)

    def _on_leave(self) -> None:
        self._pressed_id = None
        self._set_hover(None)

    def _on_press(self, event: tk.Event) -> str | None:
        hit = self._hit_test(event.x, event.y)
        if hit is None:
            self._pressed_id = None
            return None
        self._pressed_id = hit
        self._set_hover(hit)
        if self._hover_anim is not None:
            self._hover_anim.stop()
            self._hover_anim.current = self._hover_anim.target = 1.0
        self._hover_t = 1.0
        self._apply_hover_tint(1.0, pressed=True)
        return "break"

    def _on_press_motion(self, event: tk.Event) -> None:
        if self._pressed_id is None:
            return
        hit = self._hit_test(event.x, event.y)
        if hit == self._pressed_id:
            if self._hover_id != hit:
                self._set_hover(hit)
            if self._hover_anim is not None:
                self._hover_anim.stop()
                self._hover_anim.current = self._hover_anim.target = 1.0
            self._hover_t = 1.0
            self._apply_hover_tint(1.0, pressed=True)
        else:
            self._set_hover(hit)

    def _on_release(self, event: tk.Event) -> str | None:
        pressed = self._pressed_id
        self._pressed_id = None
        if pressed is None:
            return None
        hit = self._hit_test(event.x, event.y)
        if hit == pressed:
            self._activate_target(pressed)
            return "break"
        self._set_hover(hit)
        if self._hover_id is not None:
            self._apply_hover_tint(self._hover_t, pressed=False)
        return "break"

    def _hit_test(self, x: float, y: float) -> str | int | None:
        if self._header_rect is not None and self._header_rect[0] <= x < self._header_rect[2] and self._header_rect[1] <= y < self._header_rect[3]:
            return "__header__"
        return next((i for i, r in self._rows.items() if r.item.enabled and r.rect[0] <= x < r.rect[2] and r.rect[1] <= y < r.rect[3]), None)

    def _on_hover_frame(self, value: float) -> None:
        q = round(max(0.0, min(1.0, float(value))) * 6.0) / 6.0
        self._hover_t = q
        self._apply_hover_tint(q, pressed=(self._pressed_id is not None and self._pressed_id == self._hover_id))

    def _apply_hover_tint(self, t: float, *, pressed: bool = False) -> None:
        canvas = self._canvas
        if canvas is None or self._closed or self._hover_id is None:
            return
        q = round(max(0.0, min(1.0, float(t))) * 6.0) / 6.0
        key = (self._hover_id, q, bool(pressed))
        if key == self._hover_last_key:
            return
        self._hover_last_key = key
        with suppress(tk.TclError):
            if self._hover_id == "__header__" and self._header_bg_item is not None:
                if self._hover_item is not None:
                    canvas.itemconfigure(self._hover_item, state="hidden")
                if q <= 0.01 and not pressed and self._header_bg_normal is not None:
                    photo = self._header_bg_normal
                elif q >= 0.99 and not pressed and self._header_bg_hover is not None:
                    photo = self._header_bg_hover
                else:
                    box_w, box_h, rad = self._header_box_spec
                    fill = mix_color(self._header_slot_fill, self._header_hover_fill, q)
                    if pressed:
                        fill = mix_color(fill, self.colors["pressed"], 0.45)
                    photo = rounded_photo(box_w, box_h, radius=rad, fill=fill, outline=self.colors["border"], master=canvas)
                    self._header_tint_photo = photo
                canvas.itemconfigure(self._header_bg_item, image=photo)
            elif isinstance(self._hover_id, int) and self._hover_id in self._rows:
                row = self._rows[self._hover_id]
                _, _, _, _, hover_fill = self._row_colors(row.item)
                if hover_fill is None:
                    if self._hover_item is not None:
                        canvas.itemconfigure(self._hover_item, state="hidden")
                    return
                base_bg = mix_color(self.colors["card_top"], self.colors["card_bottom"], 0.5)
                fill = mix_color(base_bg, hover_fill, q)
                if pressed:
                    if row.item.danger:
                        fill = mix_color(fill, self.colors["error"], 0.16)
                    else:
                        fill = mix_color(fill, self.colors["pressed"], 0.55)
                rx1, ry1, rx2, ry2 = row.rect
                pill = pill_photo(max(1, rx2 - rx1), max(1, ry2 - ry1), radius=round(8 * self._scale), fill=fill, master=canvas)
                self._hover_row_photo = pill
                if self._hover_item is None:
                    self._hover_item = canvas.create_image(rx1, ry1, image=pill, anchor="nw", tags=("hover_layer",))
                    canvas.tag_raise("hover_layer", "bg_layer")
                else:
                    canvas.coords(self._hover_item, rx1, ry1)
                    canvas.itemconfigure(self._hover_item, image=pill, state="normal")
                    canvas.tag_raise(self._hover_item, "bg_layer")

    def _set_hover(self, target_id: str | int | None) -> None:
        if target_id == self._hover_id:
            return
        canvas = self._canvas
        if canvas is None or self._closed:
            self._hover_id = None
            return
        if self._hover_anim is not None:
            self._hover_anim.stop()
        old_id, self._hover_id = self._hover_id, target_id
        self._hover_last_key = None
        with suppress(tk.TclError):
            if old_id == "__header__" and self._header_bg_item is not None and self._header_bg_normal is not None:
                canvas.itemconfigure(self._header_bg_item, image=self._header_bg_normal)
            elif isinstance(old_id, int) and old_id in self._rows:
                old_row = self._rows[old_id]
                canvas.itemconfigure(old_row.label_id, fill=self._row_colors(old_row.item)[0])
                if old_row.icon_id is not None and old_row.normal_icon is not None:
                    canvas.itemconfigure(old_row.icon_id, image=old_row.normal_icon)
            if target_id is None:
                if self._hover_item is not None:
                    canvas.itemconfigure(self._hover_item, state="hidden")
                self._hover_t = 0.0
                canvas.configure(cursor="")
                return
            if isinstance(target_id, int) and target_id in self._rows:
                row = self._rows[target_id]
                _, hover_fg, _, icon_hov, _ = self._row_colors(row.item)
                canvas.itemconfigure(row.label_id, fill=hover_fg)
                if row.icon_id is not None and row.item.icon is not None:
                    if row.hover_icon is None:
                        row.hover_icon = to_photo(menu_icon_image(row.item.icon, row.icon_size, icon_hov), master=canvas)
                        self._images.append(row.hover_icon)
                    canvas.itemconfigure(row.icon_id, image=row.hover_icon)
            canvas.configure(cursor="hand2")
            if self._hover_anim is not None and not motion_tk.prefers_reduced_motion():
                self._hover_anim.current = self._hover_anim.target = 0.25
                self._hover_anim.animate_to(1.0, duration_ms=motion_tk.DUR_HOVER)
            else:
                self._hover_t = 1.0
                self._apply_hover_tint(1.0, pressed=(self._pressed_id is not None and self._pressed_id == target_id))

    def _on_key_move(self, delta: int) -> str:
        if self._nav_order:
            self._set_hover(
                self._nav_order[(self._nav_order.index(self._hover_id) + delta) % len(self._nav_order)]
                if self._hover_id in self._nav_order else self._nav_order[0 if delta > 0 else -1]
            )
        return "break"

    def _on_focus_out(self, _event: tk.Event) -> None:
        if not self._closed:
            self._cancel_timer("_focus_after")
            with suppress(tk.TclError):
                self._focus_after = self.root.after(10, self._check_focus_out)

    def _check_focus_out(self) -> None:
        self._focus_after = None
        if self._closed or self._window is None:
            return
        with suppress(tk.TclError, KeyError):
            focused = self._window.focus_get()
            if focused is not None and focused.winfo_toplevel() == self._window:
                return
        self.close()

    def _start_dismiss_watcher(self) -> None:
        self._opened_at, u32 = time.monotonic(), _win32_dismiss_api()
        if u32 is None:
            return
        self._prev_buttons = (False, False, False)
        self._initial_fg, self._had_foreground = 0, False
        with suppress(AttributeError, OSError, TypeError):
            self._prev_buttons = tuple(down for down, _ in _buttons_state(u32))
            self._initial_fg = int(u32.GetForegroundWindow() or 0)
            self._had_foreground = bool(self._hwnd and self._initial_fg == self._hwnd)
        with suppress(tk.TclError):
            self._poll_after = self.root.after(_DISMISS_POLL_MS, self._poll_outside_dismiss)

    def _poll_outside_dismiss(self) -> None:
        self._poll_after = None
        if self._closed or self._window is None or (u32 := _win32_dismiss_api()) is None:
            return
        try:
            states = _buttons_state(u32)
            pressed_edge = any((down and not prev) or bit0 for (down, bit0), prev in zip(states, self._prev_buttons, strict=True))
            self._prev_buttons = tuple(down for down, _ in states)
            if pressed_edge:
                pt = wt.POINT()
                if u32.GetCursorPos(ctypes.byref(pt)):
                    x1, y1, x2, y2 = self._bounds
                    fade_anim = getattr(self._window, "_motion_fade_anim", None)
                    if fade_anim is not None and getattr(fade_anim, "is_running", False):
                        y2 += round(4 * self._scale)
                    if not (x1 <= pt.x < x2 and y1 <= pt.y < y2):
                        self.close()
                        return
            fg = int(u32.GetForegroundWindow() or 0)
            if self._hwnd and fg == self._hwnd:
                self._had_foreground = True
            if time.monotonic() - self._opened_at >= _FOREGROUND_GRACE_SEC:
                if (self._had_foreground and fg != self._hwnd) or (not self._had_foreground and fg and fg != self._initial_fg):
                    self.close()
                    return
        except (AttributeError, OSError, TypeError):
            return
        if not self._closed and self._window is not None:
            with suppress(tk.TclError):
                self._poll_after = self.root.after(_DISMISS_POLL_MS, self._poll_outside_dismiss)

    def _fire(self, callback: Callable[[], None]) -> bool:
        self.close()
        with suppress(tk.TclError):
            self.root.after(0, callback)
        return True

    def _activate_target(self, target_id: str | int) -> bool:
        if target_id == "__header__":
            return self._fire(self._header.on_click) if (self._header and self._header.on_click) else False
        row = self._rows.get(target_id) if isinstance(target_id, int) else None
        return self._fire(row.item.command) if (row and row.item.enabled and row.item.command is not None) else False

    def invoke(self, label: str) -> bool:
        if label == "__header__":
            return self._fire(self._header.on_click) if (self._header and self._header.on_click) else False
        for entry in self._items:
            if isinstance(entry, MenuAction) and entry.label == label and entry.enabled and entry.command is not None:
                return self._fire(entry.command)
        return False

    def _cancel_timer(self, attr: str) -> None:
        if (token := getattr(self, attr)) is not None:
            setattr(self, attr, None)
            with suppress(tk.TclError):
                self.root.after_cancel(token)

    def close(self) -> None:
        self._cancel_timer("_poll_after")
        self._cancel_timer("_focus_after")
        if FloatingMenu._active is self:
            FloatingMenu._active = None
        win = self._window
        self._window, self._canvas, self._hwnd, self._closed = None, None, 0, True
        self._reset_canvas_state()
        if win is not None:
            motion_tk.cancel_window_fade(win)
            with suppress(tk.TclError):
                if win.winfo_exists():
                    win.destroy()
        if not self._close_notified and self._on_close is not None:
            self._close_notified = True
            self._on_close()
