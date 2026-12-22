"""Unified Windows 11 Fluent custom popover menu for tray, card, and island."""
from __future__ import annotations

import sys
import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress

from PIL import ImageTk

from . import motion as motion_tk
from .overlay_utils import (
    DISMISS_POLL_MS as _DISMISS_POLL_MS,  # noqa: F401
)
from .overlay_utils import (
    FOREGROUND_GRACE_SEC as _FOREGROUND_GRACE_SEC,  # noqa: F401
)
from .overlay_utils import (
    OutsideDismissWatcher,
)
from .overlay_utils import (
    buttons_state as _buttons_state,  # noqa: F401
)
from .overlay_utils import (
    focus_win32_window as _focus_win32_window,
)
from .overlay_utils import (
    win32_dismiss_api as _win32_dismiss_api,
)
from .popup_menu_render import (
    MenuAction,
    MenuEntry,
    MenuSeparator,
    MenuSummaryHeader,
    MenuSummaryQuota,
    _RowVisual,
    apply_hover_tint,
    render_menu_canvas,
    row_colors,
)
from .tk_icons import menu_icon_image, to_photo
from .typography import make_font_bundle, role_font
from .win32_display import dpi_scale, native_handle, work_area_for_point
from .win32_effects import (
    DWMWCP_ROUND,
    apply_window_effects,
    hide_from_taskbar,
    install_window_effects,
    set_rounded_region,
)

__all__ = [
    "FloatingMenu", "MenuAction", "MenuEntry", "MenuSeparator",
    "MenuSummaryHeader", "MenuSummaryQuota", "compute_menu_geometry",
]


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
        self._visible_items: tuple[MenuEntry, ...] = self._items
        self._header, self._min_width, self._max_width = header, min_width, max_width
        self._title, self._on_close, self._scale = title, on_close, dpi_scale(root)
        bundle = make_font_bundle(font_family, root)
        self._title_font = role_font(root, bundle, "subhead", self._scale)
        self._item_font = role_font(root, bundle, "caption", self._scale)
        self._bold_font = role_font(root, bundle, "caption_bold", self._scale)
        self._meta_font = role_font(root, bundle, "micro", self._scale)
        self._badge_font = role_font(root, bundle, "micro_bold", self._scale)
        self._value_font = role_font(root, bundle, "caption_num_bold", self._scale)
        self._window: tk.Toplevel | None = None
        self._canvas: tk.Canvas | None = None
        self._hwnd, self._bounds = 0, (0, 0, 0, 0)
        self._closed, self._close_notified = False, False
        self._row_h, self._sep_h, self._show_header_updated = round(32 * self._scale), round(9 * self._scale), True
        self._visible_metered_rows: tuple[tuple[str, str | None], ...] = (
            self._header.metered_rows if self._header is not None else ()
        )
        self._focus_after: str | None = None
        self._dismiss_watcher = OutsideDismissWatcher(
            root,
            on_dismiss=self.close,
            bounds_fn=self._dismiss_bounds,
            on_tick=lambda: not self._closed and self._window is not None,
            api_provider=lambda: _win32_dismiss_api(),
        )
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
        self._keyboard_nav: bool = False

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
        tk_select_mod = sys.modules.get(f"{__package__}.tk_select")
        if tk_select_mod is not None and hasattr(tk_select_mod, "FluentSelect"):
            tk_select_mod.FluentSelect.close_active()
        FloatingMenu.close_active()
        self._closed, self._close_notified = False, False
        s, c = self._scale, self.colors
        has_icons = any(
            isinstance(e, MenuAction) and (e.icon is not None or e.brand_icon is not None)
            for e in self._items
        )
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
            win.configure(background=c["card"])
            radius = round(12 * s)
            win._rounded_radius = radius
            canvas = tk.Canvas(win, width=width, height=height, bg=c["card"], highlightthickness=0, borderwidth=0)
            canvas.pack(fill="both", expand=True)
            self._window, self._canvas, self._bounds = win, canvas, (x, y, x + width, y + height)
            self._render(width, height, radius, has_icons)
            self._bind_events(win, canvas)

            win.geometry(f"{width}x{height}+{x}+{y}")
            win.update_idletasks()
            with suppress(tk.TclError):
                win.attributes("-alpha", 0.0)
            install_window_effects(win, c["card"], radius, glass=False, corner_preference=DWMWCP_ROUND, border_color=c["border"])
            apply_window_effects(win, c["card"], glass=False, corner_preference=DWMWCP_ROUND, border_color=c["border"])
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

    def _header_height(self, *, include_updated: bool = True, metered_rows_count: int | None = None) -> int:
        hdr, s = self._header, self._scale
        if hdr is None:
            return 0
        m_count = len(hdr.metered_rows) if metered_rows_count is None else metered_rows_count
        return (
            round(36 * s) + (round(5 * s) + len(hdr.quotas) * round(21 * s) if hdr.quotas else 0)
            + (round(20 * s) if hdr.metered_line else 0)
            + (m_count * round(18 * s) if m_count > 0 else 0)
            + (round(20 * s) if hdr.agent_line else 0)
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
            hdr_icon_w = (max(12, round(15 * s)) + round(5 * s)) if self._header.brand_icon else 0
            needed_w = max(needed_w, 2 * pad_x + round(20 * s) + hdr_icon_w + self._title_font.measure(self._header.title) + (bw + round(10 * s) if bw else 0))
            if self._header.metered_line:
                needed_w = max(needed_w, 2 * pad_x + round(20 * s) + self._meta_font.measure(self._header.metered_line))
            for row_text, icon_id in self._header.metered_rows:
                m_icon_w = (max(11, round(13 * s)) + round(5 * s)) if icon_id else 0
                needed_w = max(
                    needed_w,
                    2 * pad_x + round(20 * s) + round(8 * s) + m_icon_w + self._meta_font.measure(row_text),
                )
            if self._header.agent_line:
                agent_icon_w = (max(11, round(13 * s)) + round(4 * s)) if self._header.agent_brand_icon else 0
                needed_w = max(needed_w, 2 * pad_x + round(20 * s) + max(6, round(6 * s)) + round(6 * s) + agent_icon_w + self._meta_font.measure(self._header.agent_line))
            if self._header.quotas:
                needed_w = max(needed_w, round(248 * s))
        for e in self._items:
            if isinstance(e, MenuAction):
                font = self._bold_font if e.primary else self._item_font
                acc_w = (round(38 * s) if e.checked is not None else round(24 * s) if e.radio_selected is not None else 0) + (self._meta_font.measure(e.badge) + round(12 * s) if e.badge else 0)
                needed_w = max(needed_w, 2 * pad_x + round(26 * s) + icon_reserve + font.measure(e.label) + acc_w)
        visible_items: list[MenuEntry] = list(self._items)
        visible_metered = list(self._header.metered_rows) if self._header is not None else []
        n_rows = sum(1 for e in visible_items if isinstance(e, MenuAction))
        n_seps = sum(1 for e in visible_items if isinstance(e, MenuSeparator))
        row_h, sep_h, show_upd = round(32 * s), round(9 * s), True

        def _total(rh: int, sh: int, upd: bool, rows: int, seps: int, m_rows: int) -> int:
            hdr_h = (
                self._header_height(include_updated=upd, metered_rows_count=m_rows)
                + (round(7 * s) if visible_items else 0)
                if self._header
                else 0
            )
            return pad_y * 2 + hdr_h + rows * rh + seps * sh

        total_h = _total(row_h, sep_h, show_upd, n_rows, n_seps, len(visible_metered))
        if max_height is not None and total_h > max_height:
            if self._header is not None and self._header.updated:
                show_upd = False
                total_h = _total(row_h, sep_h, show_upd, n_rows, n_seps, len(visible_metered))
            while total_h > max_height and visible_metered:
                visible_metered.pop()
                total_h = _total(row_h, sep_h, show_upd, n_rows, n_seps, len(visible_metered))
            if total_h > max_height and n_seps:
                sep_h = max(5, round(6 * s))
                total_h = _total(row_h, sep_h, show_upd, n_rows, n_seps, len(visible_metered))
            if total_h > max_height and n_rows:
                min_rh = max(round(22 * s), self._item_font.metrics("linespace") + round(6 * s))
                overflow = total_h - max_height
                row_h = max(min_rh, row_h - (overflow + n_rows - 1) // n_rows)
                total_h = _total(row_h, sep_h, show_upd, n_rows, n_seps, len(visible_metered))
            if total_h > max_height:
                # Cap/collapse secondary (inactive radio) plan rows so menu fits inside work area.
                secondary_indices = [
                    idx for idx, entry in enumerate(visible_items)
                    if isinstance(entry, MenuAction) and entry.radio_selected is False
                ]
                while total_h > max_height and secondary_indices:
                    drop_idx = secondary_indices.pop()
                    visible_items.pop(drop_idx)
                    n_rows = sum(1 for e in visible_items if isinstance(e, MenuAction))
                    n_seps = sum(1 for e in visible_items if isinstance(e, MenuSeparator))
                    total_h = _total(row_h, sep_h, show_upd, n_rows, n_seps, len(visible_metered))
                # Drop non-primary, non-danger middle actions if still taller than max_height so bottom items (e.g. 退出) never clip.
                while total_h > max_height:
                    droppable = [
                        idx for idx, entry in enumerate(visible_items)
                        if isinstance(entry, MenuAction) and not entry.primary and not entry.danger
                    ]
                    if not droppable:
                        break
                    visible_items.pop(droppable[-1])
                    # Collapse leading/trailing/adjacent separators.
                    cleaned: list[MenuEntry] = []
                    for entry in visible_items:
                        if isinstance(entry, MenuSeparator) and (not cleaned or isinstance(cleaned[-1], MenuSeparator)):
                            continue
                        cleaned.append(entry)
                    if cleaned and isinstance(cleaned[-1], MenuSeparator):
                        cleaned.pop()
                    visible_items = cleaned
                    n_rows = sum(1 for e in visible_items if isinstance(e, MenuAction))
                    n_seps = sum(1 for e in visible_items if isinstance(e, MenuSeparator))
                    total_h = _total(row_h, sep_h, show_upd, n_rows, n_seps, len(visible_metered))
        if max_height is not None:
            total_h = min(total_h, max_height)
        self._visible_items = tuple(visible_items)
        self._visible_metered_rows = tuple(visible_metered)
        self._row_h, self._sep_h, self._show_header_updated = row_h, sep_h, show_upd
        return max(min_w, min(max_w, round(needed_w))), max(round(24 * s), total_h)

    def _put_img(self, canvas: tk.Canvas, x: float, y: float, photo: ImageTk.PhotoImage, anchor: str = "nw", tag: str = "fg_layer") -> int:
        self._images.append(photo)
        return canvas.create_image(x, y, image=photo, anchor=anchor, tags=(tag,))

    def _put_txt(self, canvas: tk.Canvas, x: float, y: float, text: str, font: tkfont.Font, fill: str, anchor: str = "w") -> int:
        return canvas.create_text(x, y, text=text, font=font, fill=fill, anchor=anchor, tags=("fg_layer",))

    def _render(self, width: int, height: int, radius: int, has_icons: bool) -> None:
        render_menu_canvas(self, width, height, radius, has_icons)

    def _bind_events(self, win: tk.Toplevel, canvas: tk.Canvas) -> None:
        canvas.bind("<Motion>", lambda e: self._set_hover(self._hit_test(e.x, e.y), keyboard=False))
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
        apply_hover_tint(self, t, pressed=pressed)

    def _set_hover(self, target_id: str | int | None, *, keyboard: bool = False) -> None:
        kb_changed = self._keyboard_nav != keyboard
        self._keyboard_nav = keyboard
        if target_id == self._hover_id:
            if kb_changed and target_id is not None:
                self._hover_last_key = None
                self._apply_hover_tint(
                    self._hover_t,
                    pressed=(self._pressed_id is not None and self._pressed_id == target_id),
                )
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
                canvas.itemconfigure(old_row.label_id, fill=row_colors(self.colors, old_row.item)[0])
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
                _, hover_fg, _, icon_hov, _ = row_colors(self.colors, row.item)
                canvas.itemconfigure(row.label_id, fill=hover_fg)
                if row.icon_id is not None and row.item.icon is not None and not getattr(row, "is_brand_icon", False):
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
                if self._hover_id in self._nav_order else self._nav_order[0 if delta > 0 else -1],
                keyboard=True,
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

    @property
    def _opened_at(self) -> float:
        return self._dismiss_watcher.opened_at

    @_opened_at.setter
    def _opened_at(self, value: float) -> None:
        self._dismiss_watcher.opened_at = value

    def _dismiss_bounds(self) -> tuple[int, int, int, int]:
        x1, y1, x2, y2 = self._bounds
        fade_anim = getattr(self._window, "_motion_fade_anim", None)
        if fade_anim is not None and getattr(fade_anim, "is_running", False):
            y2 += round(4 * self._scale)
        return (x1, y1, x2, y2)

    def _start_dismiss_watcher(self) -> None:
        self._dismiss_watcher.start(hwnd=self._hwnd, enable_win32=True)

    def _poll_outside_dismiss(self) -> None:
        self._dismiss_watcher.poll()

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
        self._dismiss_watcher.stop()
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
