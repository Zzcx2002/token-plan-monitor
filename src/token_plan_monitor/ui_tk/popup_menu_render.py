"""Canvas rendering helpers for Windows 11 Fluent FloatingMenu."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from PIL import ImageTk

from ..core.appearance import headroom_palette, headroom_threshold_color
from . import motion as motion_tk
from .brand_icons import (
    cached_brand_photo,
    draw_canvas_brand_icon,
    draw_canvas_generic_network_icon,
    is_dark_colors,
)
from .tk_icons import dot_image, menu_icon_image, radio_indicator_image, to_photo, toggle_switch_image
from .tk_surfaces import fit_text, mix_color, pill_photo, progress_bar_image, rounded_photo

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
    brand_icon: str | None = None
    agent_brand_icon: str | None = None
    metered_rows: tuple[tuple[str, str | None], ...] = ()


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
    brand_icon: str | None = None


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
    is_brand_icon: bool = False


def status_palette(colors: Mapping[str, str], tone: str) -> tuple[str, str, str]:
    """Return ``(tint, dot, text)`` colors for a FloatingMenu status pill."""
    if tone == "subagent":
        sub = colors.get("subagent", colors["accent"])
        return colors.get("subagent_surface", colors["trough"]), sub, sub
    k = tone if tone in ("ok", "warning", "error", "info", "muted") else "muted"
    return (
        colors.get(f"status_{k}_tint", colors["trough"]),
        colors.get(f"status_{k}_dot", colors["muted"]),
        colors.get(f"status_{k}_text", colors["text"]),
    )


def row_colors(colors: Mapping[str, str], item: MenuAction) -> tuple[str, str, str, str, str | None]:
    """Return ``(normal_fg, hover_fg, icon_normal, icon_hover, hover_fill)`` for ``item``."""
    if not item.enabled:
        dim = mix_color(colors["muted"], colors["card_bottom"], 0.35)
        return dim, dim, dim, dim, None
    if item.danger:
        danger_fg = colors.get("danger_text", colors.get("status_error_text", colors["error"]))
        rest_fg = mix_color(colors["text"], danger_fg, 0.5)
        hover_fill = colors.get("danger_bg", colors.get("status_error_tint", colors["hover"]))
        return rest_fg, danger_fg, danger_fg, danger_fg, hover_fill
    return (
        colors["text"],
        colors["text"],
        colors["accent"] if item.primary else colors["muted"],
        colors["accent"],
        colors["hover"],
    )


def render_menu_canvas(menu: Any, width: int, height: int, radius: int, has_icons: bool) -> None:
    """Populate the FloatingMenu Canvas with background, summary header, and action rows."""
    canvas = menu._canvas
    if canvas is None:
        return
    s, c = menu._scale, menu.colors
    menu._reset_canvas_state()
    menu._hover_anim = motion_tk.ValueAnimator(
        canvas, menu._on_hover_frame, duration_ms=motion_tk.DUR_HOVER, easing=motion_tk.ease_enter, initial=0.0,
    )
    menu._put_img(
        canvas, 0, 0,
        rounded_photo(
            width, height, radius=radius, fill=c["card_top"], end_fill=c["card_bottom"],
            outline=c["border"], background=c["surface"], master=canvas,
        ),
        tag="bg_layer",
    )
    items = getattr(menu, "_visible_items", menu._items)
    pad_x, y = round(6 * s), round(6 * s)
    sep_inset = round(12 * s)
    if menu._header is not None:
        y = draw_menu_header(menu, canvas, pad_x, y, width - pad_x)
        if items:
            hdr_sep_col = c.get("seam", mix_color(c["border"], c["card_bottom"], 0.25))
            y += round(3 * s)
            canvas.create_line(
                sep_inset, y, width - sep_inset, y,
                fill=hdr_sep_col, width=1, tags=("fg_layer",),
            )
            y += round(4 * s)
    row_h, sep_h = menu._row_h, menu._sep_h
    sep_col = mix_color(c["border"], c["card_bottom"], 0.25)
    for idx, entry in enumerate(items):
        if isinstance(entry, MenuSeparator):
            canvas.create_line(
                sep_inset, y + sep_h / 2.0, width - sep_inset, y + sep_h / 2.0,
                fill=sep_col, width=1, tags=("fg_layer",),
            )
            y += sep_h
        else:
            draw_menu_action_row(menu, canvas, idx, entry, pad_x, y, width - pad_x, y + row_h, has_icons)
            y += row_h


def draw_menu_header(menu: Any, canvas: tk.Canvas, x1: int, y1: int, x2: int) -> int:
    """Render the menu summary header card and return its bottom y coordinate."""
    hdr = menu._header
    assert hdr is not None
    s, c = menu._scale, menu.colors
    menu_h = menu._header_height(
        include_updated=menu._show_header_updated,
        metered_rows_count=len(getattr(menu, "_visible_metered_rows", hdr.metered_rows)),
    )
    box_w, box_h, rad = max(1, x2 - x1), menu_h, round(8 * s)
    y2, outline = y1 + box_h, c.get("border_subtle", c["border"])
    slot_fill = mix_color(c.get("hud_slot", c["card"]), c.get("well_inset", c["surface"]), 0.45)
    hover_fill = c.get("hud_slot_active", c["hover"])
    menu._header_slot_fill, menu._header_hover_fill = slot_fill, hover_fill
    menu._header_box_spec = (box_w, box_h, rad)
    menu._header_bg_normal = rounded_photo(box_w, box_h, radius=rad, fill=slot_fill, outline=outline, master=canvas)
    if hdr.on_click is not None:
        menu._header_bg_hover = rounded_photo(box_w, box_h, radius=rad, fill=hover_fill, outline=outline, master=canvas)
        menu._images.append(menu._header_bg_hover)
        menu._header_rect = (x1, y1, x2, y2)
        menu._nav_order.append("__header__")
    menu._header_bg_item = menu._put_img(canvas, x1, y1, menu._header_bg_normal)

    ix1, ix2, hy = x1 + round(10 * s), x2 - round(10 * s), y1 + round(8 * s)
    top_cy, title_right = hy + round(10 * s), ix2
    if hdr.status:
        tint, dot_c, fg_c = status_palette(c, hdr.status_tone)
        max_bw, (raw_w, bh), dot_d = (
            max(round(56 * s), round((ix2 - ix1) * 0.48)),
            menu._badge_size(hdr.status),
            max(6, round(6 * s)),
        )
        if raw_w <= max_bw:
            st_text = hdr.status
            bw = raw_w
        else:
            st_text = fit_text(hdr.status, menu._badge_font, max(8.0, max_bw - round(25 * s)))
            bw = min(max_bw, menu._badge_size(st_text)[0])
        bx1 = ix2 - bw
        menu._put_img(canvas, round(bx1), round(top_cy - bh / 2.0), pill_photo(bw, bh, fill=tint, master=canvas))
        menu._put_img(canvas, round(bx1 + 7 * s), round(top_cy - dot_d / 2.0), to_photo(dot_image(dot_d, dot_c), master=canvas))
        menu._put_txt(canvas, bx1 + round(7 * s) + dot_d + round(4 * s), top_cy - round(0.5 * s), st_text, menu._badge_font, fg_c)
        title_right = bx1 - round(8 * s)
    title_x = float(ix1)
    if hdr.brand_icon:
        title_x += draw_canvas_brand_icon(
            canvas,
            menu._images,
            title_x,
            top_cy,
            hdr.brand_icon,
            max(12, round(15 * s)),
            dark=is_dark_colors(c),
            gap=5.0 * s,
        )
    menu._put_txt(canvas, title_x, top_cy, fit_text(hdr.title, menu._title_font, max(12.0, title_right - title_x)), menu._title_font, c["text"])
    hy += round(20 * s)
    if hdr.quotas:
        hy = draw_menu_quota_rows(menu, canvas, hdr.quotas, ix1, ix2, hy + round(5 * s))
    if hdr.metered_line:
        menu._put_txt(
            canvas, ix1, hy + round(12 * s),
            fit_text(hdr.metered_line, menu._meta_font, max(12.0, ix2 - ix1)),
            menu._meta_font, c.get("text_secondary", c["muted"]),
        )
        hy += round(20 * s)
    metered_rows = getattr(menu, "_visible_metered_rows", hdr.metered_rows)
    if metered_rows:
        m_icon_sz = max(11, round(13 * s))
        m_indent = ix1 + round(8 * s)
        for row_text, icon_id in metered_rows:
            rcy = hy + round(10 * s)
            tx = float(m_indent)
            if icon_id == "__network__":
                tx += draw_canvas_generic_network_icon(
                    canvas,
                    menu._images,
                    tx,
                    rcy,
                    m_icon_sz,
                    colors=c,
                    gap=5.0 * s,
                )
            elif icon_id:
                tx += draw_canvas_brand_icon(
                    canvas,
                    menu._images,
                    tx,
                    rcy,
                    icon_id,
                    m_icon_sz,
                    dark=is_dark_colors(c),
                    gap=5.0 * s,
                )
            menu._put_txt(
                canvas,
                tx,
                rcy,
                fit_text(row_text, menu._meta_font, max(12.0, ix2 - tx)),
                menu._meta_font,
                c.get("text_secondary", c["muted"]) if icon_id else c["muted"],
            )
            hy += round(18 * s)
    if hdr.agent_line:
        _, dot_c, fg_c = status_palette(c, hdr.agent_tone)
        dot_d, acy = max(6, round(6 * s)), hy + round(12 * s)
        menu._put_img(canvas, round(ix1), round(acy - dot_d / 2.0), to_photo(dot_image(dot_d, dot_c), master=canvas))
        tx = float(ix1 + dot_d + round(6 * s))
        if hdr.agent_brand_icon:
            tx += draw_canvas_brand_icon(
                canvas,
                menu._images,
                tx,
                acy,
                hdr.agent_brand_icon,
                max(11, round(13 * s)),
                dark=is_dark_colors(c),
                gap=4.0 * s,
            )
        menu._put_txt(canvas, tx, acy, fit_text(hdr.agent_line, menu._meta_font, max(12.0, ix2 - tx)), menu._meta_font, fg_c)
        hy += round(20 * s)
    if hdr.updated and menu._show_header_updated:
        menu._put_txt(
            canvas, ix1, hy + round(10 * s),
            fit_text(hdr.updated, menu._meta_font, max(12.0, ix2 - ix1)), menu._meta_font, c["muted"],
        )
    return y2


def draw_menu_quota_rows(
    menu: Any,
    canvas: tk.Canvas,
    quotas: tuple[MenuSummaryQuota, ...],
    ix1: int,
    ix2: int,
    start_y: int,
) -> int:
    """Render compact quota progress rows inside the menu header."""
    s, c = menu._scale, menu.colors
    row_h, bar_h = round(21 * s), max(4, round(4 * s))
    label_w = min(round(54 * s), max(round(36 * s), max(menu._meta_font.measure(q.label) for q in quotas) + round(4 * s)))
    val_w = max(round(38 * s), max(menu._value_font.measure(q.value) for q in quotas) + round(2 * s))
    bar_x1, bar_w = ix1 + label_w + round(6 * s), (ix2 - val_w - round(8 * s)) - (ix1 + label_w + round(6 * s))
    y = start_y
    for q in quotas:
        cy = y + row_h / 2.0
        menu._put_txt(canvas, ix1, cy, fit_text(q.label, menu._meta_font, label_w), menu._meta_font, c["muted"])
        if bar_w >= 12:
            sc, ec = headroom_palette(c, q.headroom)
            show_thresh = (
                float(q.threshold)
                if (q.threshold > 0 and (q.remaining <= max(25.0, q.threshold + 15.0) or bool(q.risk)))
                else None
            )
            bar = progress_bar_image(
                bar_w, bar_h, q.remaining, c["trough"], sc, ec,
                threshold=show_thresh, show_ticks=False, show_tip=True,
                depleted_trough=c.get("depleted_trough"), tick_color=c.get("headroom_tick"),
                threshold_color=headroom_threshold_color(c, q.remaining, q.threshold),
            )
            menu._put_img(canvas, bar_x1, round(cy - bar_h / 2.0), to_photo(bar, master=canvas))
        menu._put_txt(canvas, ix2, cy, q.value, menu._value_font, c.get(_QUOTA_TONES.get(q.tone, q.tone), c["text"]), anchor="e")
        y += row_h
    return y


def draw_menu_action_row(
    menu: Any,
    canvas: tk.Canvas,
    idx: int,
    item: MenuAction,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    has_icons: bool,
) -> None:
    """Render one FloatingMenu action row with optional icon, toggle/radio, and badge."""
    s, c = menu._scale, menu.colors
    cy = (y1 + y2) / 2.0
    normal_fg, _, icon_norm, _, _ = row_colors(c, item)
    icon_sz, inner_left = max(12, round(14 * s)), x1 + round(10 * s)
    icon_id, normal_icon, used_brand = None, None, False
    if has_icons and item.brand_icon is not None:
        normal_icon = cached_brand_photo(canvas, item.brand_icon, icon_sz, dark=is_dark_colors(c), background=None)
        if normal_icon is not None:
            icon_id = menu._put_img(canvas, inner_left + icon_sz / 2.0, cy, normal_icon, anchor="center")
            used_brand = True
    if has_icons and icon_id is None and item.icon is not None:
        normal_icon = to_photo(menu_icon_image(item.icon, icon_sz, icon_norm), master=canvas)
        icon_id = menu._put_img(canvas, inner_left + icon_sz / 2.0, cy, normal_icon, anchor="center")
    text_x = inner_left + (icon_sz + round(8 * s) if has_icons else 0)
    right_edge = x2 - round(10 * s)
    if item.checked is not None:
        sw_w, sw_h = round(28 * s), round(16 * s)
        on_f = c["accent"] if item.enabled else mix_color(c["accent"], c["card_bottom"], 0.5)
        off_f = mix_color(c["trough"], c["muted"], 0.34)
        knob_f = c["button_text"] if item.enabled else mix_color(c["button_text"], c["card_bottom"], 0.35)
        menu._put_img(
            canvas, right_edge, cy,
            to_photo(
                toggle_switch_image(
                    sw_w, sw_h, bool(item.checked), on_fill=on_f, off_fill=off_f, knob_fill=knob_f, off_outline=c["border"],
                ),
                master=canvas,
            ),
            anchor="e",
        )
        right_edge -= sw_w + round(8 * s)
    elif item.radio_selected is not None:
        r_sz = max(12, round(14 * s))
        r_acc, r_bdr = (c["accent"], c["muted"]) if item.enabled else (normal_fg, normal_fg)
        menu._put_img(
            canvas, right_edge, cy,
            to_photo(radio_indicator_image(r_sz, bool(item.radio_selected), accent=r_acc, border=r_bdr), master=canvas),
            anchor="e",
        )
        right_edge -= r_sz + round(8 * s)
    if item.badge:
        menu._put_txt(
            canvas, right_edge, cy, item.badge, menu._meta_font,
            c["muted"] if item.enabled else normal_fg, anchor="e",
        )
        right_edge -= menu._meta_font.measure(item.badge) + round(8 * s)
    font = menu._bold_font if item.primary else menu._item_font
    label_id = menu._put_txt(
        canvas, text_x, cy, fit_text(item.label, font, max(16.0, right_edge - text_x)), font, normal_fg,
    )
    menu._rows[idx] = _RowVisual(item, (x1, y1, x2, y2), label_id, icon_id, icon_sz, normal_icon, is_brand_icon=used_brand)
    if item.enabled:
        menu._nav_order.append(idx)


def apply_hover_tint(menu: Any, t: float, *, pressed: bool = False) -> None:
    """Apply quantized hover/press pill highlight on the active menu row or header."""
    canvas = menu._canvas
    if canvas is None or menu._closed or menu._hover_id is None:
        return
    q = round(max(0.0, min(1.0, float(t))) * 6.0) / 6.0
    kb = bool(getattr(menu, "_keyboard_nav", False))
    key: tuple[Any, ...] = (menu._hover_id, q, bool(pressed), kb)
    if key == menu._hover_last_key:
        return
    menu._hover_last_key = key
    with suppress(tk.TclError):
        if menu._hover_id == "__header__" and menu._header_bg_item is not None:
            if menu._hover_item is not None:
                canvas.itemconfigure(menu._hover_item, state="hidden")
            if not kb and q <= 0.01 and not pressed and menu._header_bg_normal is not None:
                photo = menu._header_bg_normal
            elif not kb and q >= 0.99 and not pressed and menu._header_bg_hover is not None:
                photo = menu._header_bg_hover
            else:
                box_w, box_h, rad = menu._header_box_spec
                fill = mix_color(menu._header_slot_fill, menu._header_hover_fill, q)
                if pressed:
                    fill = mix_color(fill, menu.colors["pressed"], 0.45)
                outline = (
                    menu.colors.get("focus", menu.colors["accent"])
                    if (kb and q > 0.01)
                    else menu.colors.get("border_subtle", menu.colors["border"])
                )
                photo = rounded_photo(box_w, box_h, radius=rad, fill=fill, outline=outline, master=canvas)
                menu._header_tint_photo = photo
            canvas.itemconfigure(menu._header_bg_item, image=photo)
        elif isinstance(menu._hover_id, int) and menu._hover_id in menu._rows:
            row = menu._rows[menu._hover_id]
            _, _, _, _, hover_fill = row_colors(menu.colors, row.item)
            if hover_fill is None:
                if menu._hover_item is not None:
                    canvas.itemconfigure(menu._hover_item, state="hidden")
                return
            base_bg = mix_color(menu.colors["card_top"], menu.colors["card_bottom"], 0.5)
            fill = mix_color(base_bg, hover_fill, q)
            if pressed:
                if row.item.danger:
                    fill = mix_color(fill, menu.colors["error"], 0.16)
                else:
                    fill = mix_color(fill, menu.colors["pressed"], 0.55)
            rx1, ry1, rx2, ry2 = row.rect
            focus_outline = menu.colors.get("focus", menu.colors["accent"]) if kb else None
            pill = pill_photo(
                max(1, rx2 - rx1), max(1, ry2 - ry1),
                radius=round(8 * menu._scale), fill=fill, outline=focus_outline, master=canvas,
            )
            menu._hover_row_photo = pill
            if menu._hover_item is None:
                menu._hover_item = canvas.create_image(rx1, ry1, image=pill, anchor="nw", tags=("hover_layer",))
                canvas.tag_raise("hover_layer", "bg_layer")
            else:
                canvas.coords(menu._hover_item, rx1, ry1)
                canvas.itemconfigure(menu._hover_item, image=pill, state="normal")
                canvas.tag_raise(menu._hover_item, "bg_layer")
