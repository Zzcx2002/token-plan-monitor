"""Token usage rendering helpers for collapsed and expanded AgentIslandWindow."""
from __future__ import annotations

import logging
import tkinter as tk
from typing import Any

from PIL import ImageTk

from ..core.brand_icons import model_brand_icon
from ..metered.token_presentation import (
    format_island_compact_token_text,
    format_island_model_rows,
    format_island_token_header,
)
from ..metered.token_stats import TokenIslandSummary
from .aa_text import draw_canvas_text, fit_canvas_text, measure_canvas_text
from .brand_icons import draw_canvas_brand_icon, is_dark_colors
from .tk_icons import dot_image
from .tk_surfaces import mix_color, rounded_photo


def cached_row_card_photo(
    win: Any,
    w: int,
    h: int,
    *,
    radius: int,
    fill: str,
    outline: str | None,
    background: str,
    photo_fn: Any = None,
) -> ImageTk.PhotoImage:
    """Reuse row background rounded_photo across morph and redraw frames."""
    fn = rounded_photo if photo_fn is None else photo_fn
    cache = getattr(win, "_row_card_photo_cache", None)
    if cache is None:
        cache = {}
        win._row_card_photo_cache = cache
    key = (id(win.colors), round(float(getattr(win, "scale", 1.0)), 3), w, h, radius, fill, outline, background, id(fn))
    photo = cache.get(key)
    if photo is None:
        if len(cache) >= 64:
            cache.clear()
        photo = fn(
            w, h, radius=radius, fill=fill, outline=outline, background=background, master=win.canvas,
        )
        cache[key] = photo
    return photo

logger = logging.getLogger(__name__)


def collapsed_token_suffix(win: Any, info: Any) -> str:
    """Return compact token suffix for the collapsed island pill, or empty string."""
    summary: TokenIslandSummary | None = getattr(win, "_token_summary", None)
    if summary is None or not summary.has_data:
        return ""
    working = getattr(info, "phase", "") in ("running", "waiting_approval")
    return format_island_compact_token_text(summary, working=working)


def collapsed_token_render_unchanged(
    win: Any,
    info: Any,
    prev: TokenIslandSummary | None,
    summary: TokenIslandSummary | None,
) -> bool:
    """Return True if updating ``win._token_summary`` leaves collapsed suffix & live state unchanged."""
    old_txt = collapsed_token_suffix(win, info)
    win._token_summary = summary
    return (
        collapsed_token_suffix(win, info) == old_txt
        and bool(getattr(summary, "is_live", False)) == bool(getattr(prev, "is_live", False))
    )


def expanded_token_section_height(win: Any) -> int:
    """Return pixel height needed for the expanded island's token summary section."""
    summary: TokenIslandSummary | None = getattr(win, "_token_summary", None)
    if summary is None:
        return 0
    s = win.scale
    rows = format_island_model_rows(summary) if summary.has_data else ()
    header_h = round(24 * s)
    row_h = round(22 * s)
    pad_bottom = round(6 * s)
    return header_h + len(rows) * row_h + pad_bottom


def draw_expanded_token_section(
    win: Any,
    ox: float,
    target_w: float,
    pad_x: float,
    start_y: float,
    surface: str,
) -> float:
    """Draw clickable Today Token header and Top-3 per-model rows on the island canvas."""
    summary: TokenIslandSummary | None = getattr(win, "_token_summary", None)
    if summary is None:
        return start_y
    s, c = win.scale, win.colors
    card_w = max(40, round(target_w - 2 * pad_x))
    x0 = ox + pad_x
    hdr_h = round(24 * s)
    row_h = round(22 * s)
    pad_bottom = round(6 * s)
    sep_y = start_y + 2 * s
    bg_y = start_y + 3 * s
    bg_h = max(14, hdr_h - round(4 * s))
    cy = bg_y + bg_h / 2.0

    # Subtle separator inside top of token section
    win.canvas.create_line(
        x0, sep_y, x0 + card_w, sep_y,
        fill=c.get("seam", c["border_subtle"]), width=1,
    )

    title_font = win._bold_font
    right_font = getattr(win, "_detail_font", win._meta_font)
    model_font = win._bold_font
    total_font = getattr(win, "_num_bold_font", win._bold_font)
    detail_font = getattr(win, "_detail_font", win._meta_font)

    left_txt, right_txt = format_island_token_header(summary)
    right_w = measure_canvas_text(win.canvas, right_txt, right_font) + 12 * s
    left_avail = max(40.0, card_w - 12 * s - right_w)
    left_id = draw_canvas_text(
        win.canvas, win._pill_images,
        x0 + 6 * s, cy,
        text=fit_canvas_text(win.canvas, left_txt, title_font, left_avail),
        font=title_font,
        fill=c["text"],
        anchor="w",
    )
    right_norm = c["accent"] if summary.has_data else c["muted"]
    right_id = draw_canvas_text(
        win.canvas, win._pill_images,
        x0 + card_w - 6 * s, cy,
        text=right_txt,
        font=right_font,
        fill=right_norm,
        anchor="e",
    )
    win._action_rects["tokens"] = (x0, start_y + 2 * s, x0 + card_w, start_y + hdr_h)
    if hasattr(win, "_footer_action_meta"):
        win._footer_action_meta["tokens"] = (
            left_id, x0 + 6 * s, cy, x0, bg_y,
            card_w, bg_h, c["text"], c["accent"], surface,
        )
    win._token_header_right_meta = (right_id, x0 + card_w - 6 * s, cy, right_norm, c["accent"])

    ry = start_y + hdr_h
    rows = format_island_model_rows(summary) if summary.has_data else ()
    dot_r = max(2.5, 3.0 * s)
    row_bg = c.get("hud_slot", c["field"])
    row_outline = c.get("border_subtle", c["border"])
    row_h_img = max(14, row_h - round(2 * s))
    row_rad = round(6 * s)
    model_icon_sz = max(10, round(12 * s))
    is_dark = is_dark_colors(c)

    for model, short_label, total_txt, detail_txt, is_active in rows:
        key = f"token_model:{model}"
        bg_photo = cached_row_card_photo(
            win, card_w, row_h_img, radius=row_rad, fill=row_bg, outline=row_outline, background=surface,
        )
        win._pill_images.append(bg_photo)
        bg_img_id = win.canvas.create_image(x0, ry + 1 * s, image=bg_photo, anchor="nw")
        if hasattr(win, "_token_row_meta"):
            win._token_row_meta[key] = (bg_img_id, bg_photo, card_w, row_h_img, row_rad, row_bg, row_outline, surface)

        rcy = ry + row_h / 2.0
        dot_x = x0 + 10 * s
        dot_c = c.get("status_ok_dot", c["success"]) if is_active else c["muted"]
        dot_d = max(5, round(dot_r * 2.0))
        if isinstance(win.canvas, tk.Canvas):
            dot_photo = ImageTk.PhotoImage(dot_image(dot_d, dot_c, background=row_bg), master=win.canvas)
            win._pill_images.append(dot_photo)
            dot_id = win.canvas.create_image(dot_x, rcy, image=dot_photo, anchor="center")
            if is_active and hasattr(win, "_pulse_dots"):
                win._pulse_dots.append((dot_id, dot_c, row_bg, dot_d))
        else:
            dot_id = win.canvas.create_oval(
                dot_x - dot_r, rcy - dot_r, dot_x + dot_r, rcy + dot_r,
                fill=dot_c, outline="",
            )
            if is_active and hasattr(win, "_pulse_dots"):
                win._pulse_dots.append((dot_id, dot_c, row_bg))

        lbl_x = dot_x + 8 * s
        lbl_x += draw_canvas_brand_icon(
            win.canvas, win._pill_images, lbl_x, rcy,
            model_brand_icon(model), model_icon_sz, dark=is_dark, gap=4.0 * s,
        )
        right_x = x0 + card_w - 6 * s
        tot_w = measure_canvas_text(win.canvas, total_txt, total_font) + 8 * s
        space_mid = max(24.0, (right_x - tot_w) - lbl_x)
        raw_lbl_w = measure_canvas_text(win.canvas, short_label, model_font)
        min_lbl = min(raw_lbl_w, max(48.0 * s, space_mid * 0.42))
        detail_avail = space_mid - min_lbl - 8 * s
        shown_detail = (
            fit_canvas_text(win.canvas, detail_txt, detail_font, detail_avail)
            if (detail_txt and detail_avail >= 40.0 * s)
            else ""
        )
        det_used = (measure_canvas_text(win.canvas, shown_detail, detail_font) + 8 * s) if shown_detail else 0.0
        avail_lbl = max(24.0, space_mid - det_used - 4 * s)
        draw_canvas_text(
            win.canvas, win._pill_images,
            lbl_x, rcy,
            text=fit_canvas_text(win.canvas, short_label, model_font, avail_lbl),
            font=model_font,
            fill=c["text"],
            anchor="w",
        )
        draw_canvas_text(
            win.canvas, win._pill_images,
            right_x, rcy,
            text=total_txt,
            font=total_font,
            fill=c["text"],
            anchor="e",
            cache=False,
        )
        if shown_detail:
            draw_canvas_text(
                win.canvas, win._pill_images,
                right_x - tot_w, rcy,
                text=shown_detail,
                font=detail_font,
                fill=c["muted"],
                anchor="e",
                cache=False,
            )
        win._action_rects[key] = (x0, ry, x0 + card_w, ry + row_h)
        ry += row_h

    return ry + pad_bottom


def token_hover_mix(surface: str, accent: str) -> str:
    return mix_color(surface, accent, 0.12)


def update_token_row_hover(win: Any) -> None:
    """Update token_model:* row hover fill in-place without rebuilding the canvas."""
    meta = getattr(win, "_token_row_meta", None)
    if not meta:
        return
    hovered = getattr(win, "_hover_action", None)
    pressed = getattr(win, "_press_action", None)
    hover_t = float(getattr(win, "_footer_hover_t", 1.0 if hovered else 0.0))
    press_t = float(getattr(win, "_footer_press_t", 1.0 if pressed else 0.0))
    active_action = hovered or pressed or (
        getattr(win, "_footer_last_action", None) if max(hover_t, press_t) > 0.01 else None
    )
    c = win.colors
    cache = getattr(win, "_hover_step_photos", None)
    if cache is None:
        cache = {}
        win._hover_step_photos = cache
    hover_photos: list[Any] = []
    for key, (img_id, normal_photo, rw, rh, rad, row_bg, outline, surface) in meta.items():
        is_hot = key == active_action
        t = max(hover_t, press_t) if is_hot else 0.0
        try:
            if is_hot and t > 0.01:
                tq = round(t * 16.0) / 16.0
                hover_fill = mix_color(row_bg, token_hover_mix(row_bg, c["accent"]), tq)
                row_outline = c["accent"] if tq > 0.5 else outline
                cache_key = (rw, rh, rad, hover_fill, row_outline, surface)
                photo = cache.get(cache_key)
                if photo is None:
                    photo = rounded_photo(
                        rw, rh, radius=rad, fill=hover_fill,
                        outline=row_outline,
                        background=surface, master=win.canvas, cache=False,
                    )
                    if len(cache) >= 96:
                        cache.clear()
                    cache[cache_key] = photo
                hover_photos.append(photo)
                win.canvas.itemconfigure(img_id, image=photo)
            else:
                win.canvas.itemconfigure(img_id, image=normal_photo)
        except tk.TclError:
            logger.debug("Failed to update token row hover photo on canvas", exc_info=True)
            continue
    win._token_row_hover_photos = hover_photos
