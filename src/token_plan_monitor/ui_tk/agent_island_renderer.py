"""Decomposed Canvas renderers for collapsed and expanded AgentIslandWindow."""
from __future__ import annotations

import ctypes
import tkinter as tk
from contextlib import suppress
from datetime import datetime
from math import pi, sin
from typing import Any

from PIL import ImageTk

from ..agent.presentation import (
    compute_island_max_rows,
    format_elapsed,
    group_agent_sessions,
    island_headline_info,
    plan_island_rows,
    subagent_display_role,
)
from ..core.brand_icons import agent_brand_icon
from .aa_text import clear_aa_text_meta, draw_canvas_text, fit_canvas_text, measure_canvas_text, update_canvas_text
from .agent_island_rows import (  # noqa: F401
    _add_elapsed_text,
    _brand_refs,
    _cached_hover_pill_photo,
    _draw_expanded_footer,
    _draw_expanded_header,
    _draw_orphan_row,
    _draw_parent_row,
    _draw_subagent_row,
    _headline_text_fill,
    _subagent_badge_colors,
    draw_phase_indicator,
    draw_pill_badge,
    phase_color,
    row_status_text,
    update_footer_hover,
)
from .agent_island_tokens import (
    collapsed_token_suffix,
    draw_expanded_token_section,
    expanded_token_section_height,
)
from .brand_icons import draw_canvas_brand_icon, is_dark_colors
from .tk_icons import dot_image, ring_halo_image, snap_indicator_image, subagent_branch_image, wave_bar_image
from .tk_surfaces import mix_color
from .win32_display import load_win32_dll, native_handle, window_work_area
from .win32_effects import _colorref_from_hex, is_win11

ISLAND_MAX_ROWS = 6
ISLAND_COMPACT_MIN_W = 168
ISLAND_COMPACT_MAX_W = 328
ISLAND_COMPACT_TOKEN_MAX_W = 372
ISLAND_COMPACT_H = 32
ISLAND_EXPANDED_MIN_W = 360
ISLAND_EXPANDED_MAX_W = 480
ISLAND_EXPANDED_EXTRA_W = 36
ISLAND_COMPACT_RADIUS = 16
ISLAND_EXPANDED_RADIUS = 14


def dynamic_island_max_rows(win: Any) -> int:
    """Compute adaptive expanded island row limit ``[6, 14]`` from current work-area height."""
    s = max(0.5, float(getattr(win, "scale", 1.0) or 1.0))
    _left, top, _right, bottom = _work_area_for_expanded(win)
    return compute_island_max_rows((bottom - top) / s)


def _snap_indicator_factor(win: Any) -> float:
    if hasattr(win, "_snap_indicator_t"):
        return max(0.0, min(1.0, float(win._snap_indicator_t)))
    return 1.0 if getattr(win, "_snap_engaged", False) else 0.0


def _snap_indicator_strength(win: Any) -> float:
    raw = float(getattr(win, "_snap_indicator_strength", 0.0) or getattr(win, "_snap_strength", 1.0))
    return max(0.35, min(1.0, raw))


def _island_border_color(win: Any, default_border: str) -> str:
    t = _snap_indicator_factor(win)
    if t <= 0.01:
        return default_border
    strength = _snap_indicator_strength(win)
    return mix_color(default_border, win.colors["accent"], (0.45 + 0.35 * strength) * t)


def _draw_snap_indicator(win: Any, w: int) -> None:
    t = _snap_indicator_factor(win)
    if t <= 0.01:
        return
    s, c = win.scale, win.colors
    bar_w = min(w - 16.0 * s, 32.0 * s) * (0.65 + 0.35 * t)
    if bar_w <= 6.0:
        return
    y = max(2.0, 2.5 * s)
    bar_h = max(2, round(2.5 * s))
    strength = _snap_indicator_strength(win)
    surface = c.get("island_surface", c["card_top"])
    bar_color = mix_color(surface, c["accent"], (0.55 + 0.35 * strength) * t)
    if isinstance(win.canvas, tk.Canvas):
        bw = max(6, round(bar_w))
        photo = _cached_pulse_photo(
            win,
            ("snap", bw, bar_h, bar_color, surface),
            lambda bw_=bw, bh_=bar_h, col=bar_color, bg=surface: ImageTk.PhotoImage(
                snap_indicator_image(bw_, bh_, col, background=bg), master=win.canvas,
            ),
        )
        win._icon_images.append(photo)
        win.canvas.create_image(w / 2.0, y, image=photo, anchor="center")
    else:
        x1 = (w - bar_w) / 2.0
        win.canvas.create_line(x1, y, x1 + bar_w, y, fill=bar_color, width=bar_h, capstyle="round")


def _set_dwm_border_color_fast(window: Any, border: str) -> None:
    """Update Win11 DWM border color directly without calling update_idletasks()."""
    window._dwm_border_color = border
    border_ref = _colorref_from_hex(border)
    if border_ref is None:
        return
    dwm = load_win32_dll("dwmapi")
    if dwm is None:
        return
    with suppress(AttributeError, OSError, tk.TclError):
        hwnd = native_handle(window)
        if hwnd:
            bval = ctypes.c_uint32(border_ref)
            dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 34, ctypes.byref(bval), ctypes.sizeof(bval))


def _reset_canvas_frame(win: Any, w: int, h: int, radius: int, surface: str, border: str) -> None:
    _ = radius
    win.canvas.configure(width=w, height=h, background=surface)
    win._photo = None
    win._pill_images = []
    win._icon_images = []
    win._brand_images = []
    win._pulse_dot_photos = []
    win._pulse_dots = []
    win._wave_bars = []
    win._pulse_last_q_phase = None
    win._elapsed_items = []
    win.canvas.delete("all")
    clear_aa_text_meta(win.canvas)
    if is_win11():
        if (
            isinstance(win.canvas, tk.Canvas)
            and getattr(win, "_visible", False)
            and getattr(win.window, "_dwm_border_color", None) != border
        ):
            _set_dwm_border_color_fast(win.window, border)
    else:
        win.canvas.create_rectangle(0, 0, max(1, w - 1), max(1, h - 1), outline=border, width=1)
    _draw_snap_indicator(win, w)


def _work_area_for_expanded(win: Any) -> tuple[int, int, int, int]:
    resolver = getattr(win, "_work_area_for_layout", None)
    if callable(resolver):
        cw, ch = getattr(win, "_last_compact_size", (210, 32))
        area, _ = resolver(cw, ch)
        return area
    return window_work_area(win.window)


def measure_collapsed_size(win: Any, info: Any) -> tuple[int, int]:
    s = win.scale
    num_font = getattr(win, "_num_font", win._meta_font)
    tok_suffix = collapsed_token_suffix(win, info)
    head_part = info.headline + (f" +{info.overflow}" if info.overflow > 0 else "")
    tok_w = measure_canvas_text(win.canvas, f" · {tok_suffix}", num_font) if tok_suffix else 0.0
    sub_tag = f"{info.subagent_count}" if info.subagent_count > 0 else ""
    branch_sz = max(9, round(10 * s))
    elapsed_w = (measure_canvas_text(win.canvas, info.elapsed, num_font) + 10 * s) if info.elapsed else 0.0
    pill_w = max(round(28 * s), round(measure_canvas_text(win.canvas, sub_tag, win._badge_font) + branch_sz + 14 * s)) if sub_tag else 0
    sub_extra = (pill_w + 6 * s) if sub_tag else 0
    brand_sz = max(10, round(12 * s))
    brand_w = (brand_sz + 4 * s) if agent_brand_icon(getattr(info, "lead_agent_id", "")) else 0.0
    max_compact_w = ISLAND_COMPACT_TOKEN_MAX_W if tok_suffix else ISLAND_COMPACT_MAX_W
    target_w = max(
        round(ISLAND_COMPACT_MIN_W * s),
        min(
            round(max_compact_w * s),
            round(
                26 * s + brand_w + measure_canvas_text(win.canvas, head_part, win._bold_font)
                + tok_w + 8 * s + sub_extra + elapsed_w + 10 * s
            ),
        ),
    )
    return target_w, round(ISLAND_COMPACT_H * s)


def measure_expanded_size(win: Any, rows: list[Any], overflow: int) -> tuple[int, int, list[int]]:
    s = win.scale
    left, _top, right, _bottom = _work_area_for_expanded(win)
    min_exp_w = round(ISLAND_EXPANDED_MIN_W * s)
    max_exp_w = max(min_exp_w, min(round(ISLAND_EXPANDED_MAX_W * s), (right - left) - round(16 * s)))
    # Decouple expanded width from compact width: measure row content dynamically in [360dp, 480dp].
    num_font = getattr(win, "_num_font", win._meta_font)
    needed_w = float(min_exp_w)
    for kind, grp, sess, _has_next in rows:
        elapsed = format_elapsed(sess.started_at) if sess.phase in ("running", "waiting_approval") else ""
        el_w = (measure_canvas_text(win.canvas, elapsed, num_font) + 10 * s) if elapsed else 0.0
        if kind == "sub":
            role_w = min(92 * s, measure_canvas_text(win.canvas, subagent_display_role(sess), win._badge_font) + 14 * s)
            stat_w = measure_canvas_text(win.canvas, row_status_text(sess), win._meta_font)
            row_need = 24 * s + 21 * s + 22 * s + 16 * s + role_w + 10 * s + stat_w + el_w + 16 * s
        elif kind == "orphan":
            role_w = min(96 * s, measure_canvas_text(win.canvas, subagent_display_role(sess), win._badge_font) + 24 * s)
            title_w = measure_canvas_text(win.canvas, grp.parent_title(), win._bold_font)
            stat_w = measure_canvas_text(win.canvas, row_status_text(sess), win._meta_font)
            row_need = 24 * s + 38 * s + role_w + title_w + 12 * s + stat_w + el_w + 20 * s
        else:
            title_w = measure_canvas_text(win.canvas, grp.parent_title(), win._bold_font)
            stat_w = measure_canvas_text(
                win.canvas, row_status_text(sess, waiting_for_subagents=grp.parent_waiting_subagents), win._meta_font,
            )
            extra = (36 * s if grp.subagents else 0.0) + (48 * s if getattr(grp, "host_app", "") == "orca" else 0.0)
            row_need = 24 * s + 38 * s + title_w + extra + 12 * s + stat_w + el_w + 20 * s
        if row_need > needed_w:
            needed_w = row_need
    target_w = max(min_exp_w, min(max_exp_w, round(needed_w)))
    row_heights = [
        round((32 if kind == "parent" else (30 if kind == "orphan" else 26)) * s)
        for kind, _grp, _sess, _has_next in rows
    ]
    overflow_h = round(22 * s) if overflow > 0 else 0
    token_h = expanded_token_section_height(win)
    target_h = round(ISLAND_COMPACT_H * s) + round(6 * s) + sum(row_heights) + overflow_h + token_h + round(28 * s) + round(6 * s)
    return target_w, target_h, row_heights


def compute_target_geometry(win: Any) -> tuple[int, int, int] | None:
    s = win.scale
    if win._expanded:
        groups = group_agent_sessions(win._last_snapshot, include_idle=win._show_idle)
        if groups:
            rows, overflow = plan_island_rows(groups, dynamic_island_max_rows(win))
            tw, th, _ = measure_expanded_size(win, rows, overflow)
            return tw, th, round(ISLAND_EXPANDED_RADIUS * s)
    info = island_headline_info(win._last_snapshot, include_idle=win._show_idle)
    if not info.headline:
        return None
    tw, th = measure_collapsed_size(win, info)
    return tw, th, round(ISLAND_COMPACT_RADIUS * s)


def draw_collapsed_island(win: Any) -> None:
    s, c = win.scale, win.colors
    num_font = getattr(win, "_num_font", win._meta_font)
    win._action_rects.clear()
    win._footer_action_meta = {}
    win._token_row_meta = {}
    win._token_header_right_meta = None
    win._token_row_hover_photos = []
    win._footer_pill_photos = []
    win._hover_pill_photo = None
    info = island_headline_info(win._last_snapshot, include_idle=win._show_idle)
    if not info.headline:
        return
    tok_suffix = collapsed_token_suffix(win, info)
    head_text = info.headline + (f" +{info.overflow}" if info.overflow > 0 else "")
    sub_tag = f"{info.subagent_count}" if info.subagent_count > 0 else ""
    branch_sz = max(9, round(10 * s))
    elapsed_w = (measure_canvas_text(win.canvas, info.elapsed, num_font) + 10 * s) if info.elapsed else 0.0
    pill_w = max(round(28 * s), round(measure_canvas_text(win.canvas, sub_tag, win._badge_font) + branch_sz + 14 * s)) if sub_tag else 0
    morph_running = bool(getattr(getattr(win, "_morph_anim", None), "is_running", False))
    cache_key = (id(win._last_snapshot), win._show_idle, id(getattr(win, "_token_summary", None)), round(s, 3))
    cached = getattr(win, "_morph_collapsed_cache", None) if morph_running else None
    if cached is not None and cached[0] == cache_key:
        target_w, target_h = cached[1]
    else:
        target_w, target_h = measure_collapsed_size(win, info)
        win._morph_collapsed_cache = (cache_key, (target_w, target_h)) if morph_running else None
    win._last_compact_size = (target_w, target_h)
    w, h, radius = win._interpolate_morph(target_w, target_h, round(ISLAND_COMPACT_RADIUS * s))
    ox = (w - target_w) / 2.0

    surface = c.get("island_surface", c["card_top"])
    border = c["warning"] if (info.lead_is_subagent and info.phase == "waiting_approval") else c.get(
        "island_border", c.get("border_subtle", c["border"]),
    )
    _reset_canvas_frame(win, w, h, radius, surface, _island_border_color(win, border))

    cy = target_h / 2.0
    draw_phase_indicator(win, ox + 15 * s, cy, info.phase, is_subagent=info.lead_is_subagent, size=12.0, surface=surface)

    right_edge = ox + target_w - 10 * s
    if info.elapsed:
        _add_elapsed_text(win, right_edge, cy, info.elapsed, info.lead_started_at, c["muted"])
        right_edge -= elapsed_w
    if sub_tag:
        px1 = right_edge - pill_w
        badge_fill, badge_outline = _subagent_badge_colors(win)
        draw_pill_badge(
            win, px1, cy, sub_tag,
            fill=badge_fill, outline=badge_outline, text_color=c["subagent"],
            background=surface, height=max(14, round(target_h - 12 * s)), min_w=28, pad_x=10.0,
            icon=subagent_branch_image(branch_sz, c["subagent"]),
        )
        right_edge = px1 - 6 * s

    head_x = ox + 26 * s
    head_x += draw_canvas_brand_icon(
        win.canvas, _brand_refs(win), head_x, cy,
        agent_brand_icon(getattr(info, "lead_agent_id", "")),
        max(10, round(12 * s)), dark=is_dark_colors(c), gap=4.0 * s,
    )
    avail = max(40 * s, right_edge - head_x - 4 * s)
    if tok_suffix:
        suffix_str = f" · {tok_suffix}"
        suffix_w = measure_canvas_text(win.canvas, suffix_str, num_font)
        if avail - suffix_w >= 24 * s:
            shown_head = fit_canvas_text(win.canvas, head_text, win._bold_font, avail - suffix_w)
            draw_canvas_text(
                win.canvas, win._pill_images,
                head_x, cy, text=shown_head, font=win._bold_font, fill=_headline_text_fill(c, info), anchor="w",
            )
            tok_x = head_x + measure_canvas_text(win.canvas, shown_head, win._bold_font)
            draw_canvas_text(
                win.canvas, win._pill_images,
                tok_x, cy, text=suffix_str, font=num_font, fill=c["muted"], anchor="w", cache=False,
            )
        else:
            shown = fit_canvas_text(win.canvas, head_text, win._bold_font, avail)
            draw_canvas_text(
                win.canvas, win._pill_images,
                head_x, cy, text=shown, font=win._bold_font, fill=_headline_text_fill(c, info), anchor="w",
            )
    else:
        shown = fit_canvas_text(win.canvas, head_text, win._bold_font, avail)
        draw_canvas_text(
            win.canvas, win._pill_images,
            head_x, cy, text=shown, font=win._bold_font, fill=_headline_text_fill(c, info), anchor="w",
        )
    win._ensure_positioned(w, h, radius)


def _cached_pulse_photo(
    win: Any,
    key: tuple[Any, ...],
    builder: Any,
) -> ImageTk.PhotoImage:
    cache = getattr(win, "_pulse_photo_cache", None)
    if cache is None:
        cache = {}
        win._pulse_photo_cache = cache
    photo = cache.get(key)
    if photo is None:
        photo = builder()
        if len(cache) >= 64:
            cache.clear()
        cache[key] = photo
    return photo


def apply_pulse_frame(win: Any, phase: float) -> None:
    """Update pulsing dots and running wave bars in-place without rebuilding the canvas."""
    pulse_dots = getattr(win, "_pulse_dots", ())
    wave_bars = getattr(win, "_wave_bars", ())
    if not win._visible or win._closed or (not pulse_dots and not wave_bars):
        return
    surface = win.colors.get("island_surface", win.colors["card_top"])
    q_phase = round(max(0.0, min(1.0, float(phase))) * 8.0) / 8.0
    if (
        getattr(win, "_pulse_last_q_phase", None) == q_phase
        and all(len(e) >= 4 for e in pulse_dots)
        and all(len(e) >= 7 for e in wave_bars)
    ):
        return
    win._pulse_last_q_phase = q_phase
    pulse_photos: list[ImageTk.PhotoImage] = []
    for entry in pulse_dots:
        if len(entry) == 5:
            item_id, base_color, row_bg, outer_d, inner_d = entry
            color = mix_color(base_color, row_bg, 0.45 * q_phase) if q_phase > 0 else base_color
            photo = _cached_pulse_photo(
                win,
                ("halo", outer_d, inner_d, color),
                lambda od=outer_d, id_=inner_d, col=color: ImageTk.PhotoImage(
                    ring_halo_image(od, id_, col), master=win.canvas,
                ),
            )
            pulse_photos.append(photo)
            try:
                win.canvas.itemconfigure(item_id, image=photo)
            except tk.TclError:
                pass
            continue
        if len(entry) == 4:
            item_id, base_color, row_bg, dot_d = entry
            color = mix_color(base_color, row_bg, 0.45 * q_phase) if q_phase > 0 else base_color
            photo = _cached_pulse_photo(
                win,
                ("dot", dot_d, color, row_bg),
                lambda d=dot_d, col=color, bg=row_bg: ImageTk.PhotoImage(
                    dot_image(d, col, background=bg), master=win.canvas,
                ),
            )
            pulse_photos.append(photo)
            try:
                win.canvas.itemconfigure(item_id, image=photo)
            except tk.TclError:
                pass
            continue
        if len(entry) == 3:
            item_id, base_color, row_bg = entry
        else:
            item_id, base_color = entry
            row_bg = surface
        color = mix_color(base_color, row_bg, 0.45 * phase) if phase > 0 else base_color
        try:
            win.canvas.itemconfigure(item_id, fill=color)
        except tk.TclError:
            pass
    for entry in wave_bars:
        if len(entry) >= 7:
            item_id, _bx, _cy, max_half_h, idx, bar_w, dot_color = entry[:7]
            amp = 0.36 + 0.64 * (0.5 + 0.5 * sin(2.0 * pi * q_phase + idx * 2.094))
            bar_h = max(3, round(2.0 * max(1.5, max_half_h * amp)))
            photo = _cached_pulse_photo(
                win,
                ("wave", bar_w, bar_h, dot_color),
                lambda bw=bar_w, bh=bar_h, col=dot_color: ImageTk.PhotoImage(
                    wave_bar_image(bw, bh, col), master=win.canvas,
                ),
            )
            pulse_photos.append(photo)
            try:
                win.canvas.itemconfigure(item_id, image=photo)
            except tk.TclError:
                pass
        else:
            item_id, bx, cy, max_half_h, idx = entry
            amp = 0.36 + 0.64 * (0.5 + 0.5 * sin(2.0 * pi * phase + idx * 2.094))
            hh = max(1.5, max_half_h * amp)
            try:
                win.canvas.coords(item_id, bx, cy - hh, bx, cy + hh)
            except tk.TclError:
                pass
    if pulse_photos:
        win._pulse_dot_photos = pulse_photos


def tick_elapsed_items(win: Any, now: datetime | None = None) -> None:
    """Refresh elapsed clock items in-place, redrawing only when width class changes."""
    items = getattr(win, "_elapsed_items", None)
    if not items:
        return
    updates: list[tuple[int, int, datetime | None, str]] = []
    for idx, (item_id, started_at, old_text) in enumerate(items):
        new_text = format_elapsed(started_at, now=now) if started_at is not None else ""
        if new_text == old_text:
            continue
        if not old_text or not new_text or len(new_text) != len(old_text):
            win._redraw()
            return
        updates.append((idx, item_id, started_at, new_text))
    photo_refs = getattr(win, "_pill_images", None)
    if not isinstance(photo_refs, list):
        photo_refs = []
        win._pill_images = photo_refs
    for idx, item_id, started_at, new_text in updates:
        try:
            update_canvas_text(win.canvas, photo_refs, item_id, text=new_text)
        except tk.TclError:
            win._redraw()
            return
        items[idx] = (item_id, started_at, new_text)


def draw_expanded_island(win: Any) -> None:
    s, c = win.scale, win.colors
    num_font = getattr(win, "_num_font", win._meta_font)
    win._action_rects.clear()
    win._footer_action_meta = {}
    win._token_row_meta = {}
    win._token_header_right_meta = None
    win._token_row_hover_photos = []
    win._footer_pill_photos = []
    win._hover_pill_photo = None
    morph_running = bool(getattr(getattr(win, "_morph_anim", None), "is_running", False))
    cache_key = (id(win._last_snapshot), win._show_idle, id(getattr(win, "_token_summary", None)), round(s, 3))
    cached = getattr(win, "_morph_expanded_cache", None) if morph_running else None
    if cached is not None and cached[0] == cache_key:
        rows, overflow, info, target_w, target_h, row_heights = cached[1]
    else:
        groups = group_agent_sessions(win._last_snapshot, include_idle=win._show_idle)
        if not groups:
            win._expanded = False
            win._morph_from_size = win._morph_target_size = None
            win._morph_expanded_cache = None
            win._anchor_cx = win._anchor_top = None
            win._redraw_collapsed()
            return
        rows, overflow = plan_island_rows(groups, dynamic_island_max_rows(win))
        info = island_headline_info(win._last_snapshot, include_idle=win._show_idle)
        target_w, target_h, row_heights = measure_expanded_size(win, rows, overflow)
        win._morph_expanded_cache = (
            (cache_key, (rows, overflow, info, target_w, target_h, row_heights))
            if morph_running
            else None
        )
    pad_x, header_h, top_gap = 12 * s, round(ISLAND_COMPACT_H * s), round(6 * s)
    overflow_h, footer_h = (round(22 * s) if overflow > 0 else 0), round(28 * s)

    w, h, radius = win._interpolate_morph(target_w, target_h, round(ISLAND_EXPANDED_RADIUS * s))
    ox = (w - target_w) / 2.0
    surface = c.get("island_surface", c["card_top"])
    border = _island_border_color(win, c.get("island_border", c.get("border_subtle", c["border"])))
    _reset_canvas_frame(win, w, h, radius, surface, border)
    _draw_expanded_header(win, info, info.lead_started_at, ox, target_w, pad_x, header_h, surface)
    seam_col = c.get("seam", c["border_subtle"])
    win.canvas.create_line(ox + pad_x, header_h + 1, ox + target_w - pad_x, header_h + 1, fill=seam_col, width=1)

    ry = float(header_h + top_gap)
    overflow_y = ry + sum(row_heights)
    token_y = overflow_y + overflow_h
    token_h = expanded_token_section_height(win)
    footer_y = token_y + token_h
    card_w = max(40, round(target_w - 2 * pad_x))
    for (kind, grp, session, has_next), rh in zip(rows, row_heights):
        if ry + rh > h - 4:
            break
        elapsed = format_elapsed(session.started_at) if session.phase in ("running", "waiting_approval") else ""
        elapsed_w = (measure_canvas_text(win.canvas, elapsed, num_font) + 8 * s) if elapsed else 0.0
        if kind == "sub":
            _draw_subagent_row(win, session, has_next, ry, rh, ox, pad_x, target_w, surface, elapsed, elapsed_w)
        elif kind == "orphan":
            _draw_orphan_row(win, grp, session, ry, rh, ox, pad_x, card_w, surface, elapsed, elapsed_w)
        else:
            _draw_parent_row(win, grp, session, ry, rh, ox, pad_x, card_w, surface, elapsed, elapsed_w)
        ry += rh

    if overflow > 0 and overflow_y + overflow_h <= h - 4:
        ov_text = f"另有 {overflow} 个会话 · 查看全部 →"
        ov_cy = overflow_y + overflow_h / 2
        draw_canvas_text(
            win.canvas, win._pill_images,
            ox + pad_x + 2 * s, ov_cy, text=ov_text,
            font=win._badge_font, fill=c["accent"], anchor="w",
        )
        win._action_rects["overflow_details"] = (ox + pad_x, overflow_y, ox + target_w - pad_x, overflow_y + overflow_h)
    if token_h > 0 and token_y + token_h <= h:
        draw_expanded_token_section(win, ox, target_w, pad_x, token_y, surface)
    if footer_y + footer_h <= h:
        win.canvas.create_line(ox + pad_x, footer_y + 1, ox + target_w - pad_x, footer_y + 1, fill=seam_col, width=1)
        _draw_expanded_footer(win, ox, target_w, pad_x, footer_y, footer_h, h, surface)
    win._ensure_positioned(w, h, radius)
