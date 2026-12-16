"""Geometry sizing and canvas rendering helpers for :class:`_SelectPopover`."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Mapping
from contextlib import suppress
from typing import Any

from PIL import ImageTk

from .brand_icons import cached_brand_photo, is_dark_colors
from .popup_menu import compute_menu_geometry
from .tk_icons import checkmark_image, to_photo
from .tk_surfaces import fit_text, mix_color, pill_photo
from .win32_display import work_area_for_point

_HOVER_STEPS = 6


def measure_popover_layout(
    trig: Any,
    values: tuple[str, ...],
    scale: float,
    row_h: int,
    pad_x: int,
    pad_y: int,
    *,
    icons: tuple[str | None, ...] = (),
) -> dict[str, Any]:
    """Compute popover screen coordinates, size, and scroll metrics."""
    trig.update_idletasks()
    trig_x = trig.winfo_rootx()
    trig_y = trig.winfo_rooty()
    trig_w = max(1, trig.winfo_width() or trig.winfo_reqwidth())
    trig_h = max(1, trig.winfo_height() or trig.winfo_reqheight())

    area = work_area_for_point(trig, trig_x, trig_y)[0]
    avail_w = max(120, area[2] - area[0] - round(16 * scale))
    avail_h = max(96, area[3] - area[1] - round(16 * scale))

    max_rows = max(1, trig._max_visible_rows)
    fit_rows = max(1, (avail_h - 2 * pad_y) // row_h)
    visible_rows = min(len(values), max_rows, fit_rows)
    needs_scroll = len(values) > visible_rows

    sb_reserve = max(12, round(14 * scale)) if needs_scroll else 0
    icon_reserve = (max(12, round(14 * scale)) + round(6 * scale)) if (icons and any(icons)) else 0
    max_lbl_w = max((trig._bold_font.measure(v) for v in values), default=40)
    desired_w = max(trig_w, max_lbl_w + round(54 * scale) + sb_reserve + icon_reserve)
    max_popover_w = max(trig_w, min(avail_w, round(460 * scale)))
    width = min(avail_w, max(trig_w, min(max_popover_w, desired_w)))
    content_h = len(values) * row_h
    view_h = visible_rows * row_h
    height = view_h + 2 * pad_y

    gap = max(2, round(4 * scale))
    margin = round(8 * scale)
    space_below = (area[3] - margin) - (trig_y + trig_h + gap)
    space_above = (trig_y - gap) - (area[1] + margin)
    opened_above = space_below < height and space_above > space_below
    x, y = compute_menu_geometry(
        trig_x,
        trig_y if opened_above else (trig_y + trig_h),
        width,
        height,
        area,
        align_x="left",
        align_y="above" if opened_above else "below",
        gap=gap,
    )
    return {
        "width": width,
        "height": height,
        "x": x,
        "y": y,
        "bounds": (x, y, x + width, y + height),
        "list_w": max(1, width - 2 * pad_x),
        "content_h": content_h,
        "view_h": view_h,
        "needs_scroll": needs_scroll,
        "sb_reserve": sb_reserve,
        "opened_above": opened_above,
    }


def render_popover_rows(
    canvas: tk.Canvas,
    values: tuple[str, ...],
    *,
    selected_idx: int,
    list_w: int,
    row_h: int,
    scale: float,
    colors: Mapping[str, str],
    sb_reserve: int,
    font_regular: Any,
    font_bold: Any,
    images: list[ImageTk.PhotoImage],
    row_rects: list[tuple[int, int, int, int]],
    icons: tuple[str | None, ...] = (),
) -> None:
    """Populate option rows, active selection pill, and checkmark inside ``canvas``."""
    rad = max(4, round(6 * scale))
    pad_inner = round(10 * scale)
    check_sz = max(12, round(13 * scale))
    check_right = list_w - max(round(10 * scale), sb_reserve + round(4 * scale))
    accent_w = max(3, round(3 * scale))
    accent_h = max(12, round(14 * scale))
    has_icons = bool(icons and any(icons))
    icon_sz = max(12, round(14 * scale))
    icon_gap = round(6 * scale)
    dark = is_dark_colors(colors)
    base_x = pad_inner + round(3 * scale)
    text_x = base_x + (icon_sz + icon_gap if has_icons else 0)

    for idx, label in enumerate(values):
        y1 = idx * row_h
        y2 = y1 + row_h
        cy = (y1 + y2) / 2.0
        is_sel = idx == selected_idx
        row_rects.append((0, y1, list_w, y2))

        if is_sel:
            sel_bg = pill_photo(
                max(1, list_w),
                max(1, row_h - round(2 * scale)),
                radius=rad,
                fill=colors["info_surface"],
                background=colors["card"],
                master=canvas,
            )
            images.append(sel_bg)
            canvas.create_image(0, y1 + round(1 * scale), image=sel_bg, anchor="nw", tags=("sel_bg_layer",))
            bar_photo = pill_photo(
                accent_w,
                accent_h,
                radius=max(1, accent_w // 2),
                fill=colors["accent"],
                background=None,
                master=canvas,
            )
            images.append(bar_photo)
            canvas.create_image(
                round(4 * scale),
                round(cy - accent_h / 2.0),
                image=bar_photo,
                anchor="nw",
                tags=("sel_accent_layer",),
            )
            chk = to_photo(checkmark_image(check_sz, colors["accent"], background=None), master=canvas)
            images.append(chk)
            canvas.create_image(check_right, cy, image=chk, anchor="e", tags=("fg_layer",))

        row_icon = icons[idx] if idx < len(icons) else None
        if row_icon:
            icon_photo = cached_brand_photo(canvas, row_icon, icon_sz, dark=dark, background=None)
            if icon_photo is not None:
                images.append(icon_photo)
                canvas.create_image(base_x, cy, image=icon_photo, anchor="w", tags=("fg_layer",))
        max_txt_w = max(16.0, check_right - check_sz - round(8 * scale) - text_x)
        font = font_bold if is_sel else font_regular
        txt = fit_text(label, font, max_txt_w)
        canvas.create_text(text_x, cy, text=txt, font=font, fill=colors["text"], anchor="w", tags=("fg_layer",))

    with suppress(tk.TclError):
        canvas.tag_raise("sel_bg_layer")
    with suppress(tk.TclError):
        canvas.tag_raise("sel_accent_layer")
    canvas.tag_raise("fg_layer")


def apply_popover_hover_pill(popover: Any, t: float, *, pressed: bool) -> None:
    """Update or create the quantized hover highlight pill on ``popover._list_canvas``."""
    canvas = popover._list_canvas
    if canvas is None or popover._closed or popover._active_idx is None:
        return
    if not (0 <= popover._active_idx < len(popover._row_rects)):
        return
    q = round(max(0.0, min(1.0, float(t))) * _HOVER_STEPS) / float(_HOVER_STEPS)
    is_sel = popover._active_idx == popover._selected_idx
    key = (popover._active_idx, q, bool(pressed), is_sel)
    if key == popover._hover_last_key:
        return
    popover._hover_last_key = key

    c, s = popover.colors, popover.scale
    rx1, ry1, rx2, ry2 = popover._row_rects[popover._active_idx]
    base = c["info_surface"] if is_sel else c["card"]
    target = mix_color(c["info_surface"], c["hover"], 0.65) if is_sel else c["hover"]
    fill = mix_color(base, target, q)
    if pressed:
        fill = mix_color(fill, c["pressed"], 0.55)
    w = max(1, rx2 - rx1)
    h = max(1, ry2 - ry1 - round(2 * s))
    rad = max(4, round(6 * s))
    ckey = (w, h, fill, rad)
    photo = popover._hover_cache.get(ckey)
    if photo is None:
        if len(popover._hover_cache) >= 32:
            popover._hover_cache.clear()
        photo = pill_photo(w, h, radius=rad, fill=fill, background=None, master=canvas)
        popover._hover_cache[ckey] = photo
    popover._hover_photo = photo
    with suppress(tk.TclError):
        if popover._hover_item is None:
            popover._hover_item = canvas.create_image(rx1, ry1 + round(1 * s), image=photo, anchor="nw", tags=("hover_layer",))
        else:
            canvas.coords(popover._hover_item, rx1, ry1 + round(1 * s))
            canvas.itemconfigure(popover._hover_item, image=photo, state="normal")
        canvas.tag_lower("hover_layer", "fg_layer")
        with suppress(tk.TclError):
            canvas.tag_raise("hover_layer", "sel_bg_layer")
        with suppress(tk.TclError):
            canvas.tag_raise("sel_accent_layer", "hover_layer")
