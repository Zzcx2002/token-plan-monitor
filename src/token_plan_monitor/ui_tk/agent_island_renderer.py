"""Decomposed Canvas renderers for collapsed and expanded AgentIslandWindow."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Mapping
from datetime import datetime
from math import pi, sin
from typing import Any

from PIL import Image, ImageTk

from ..agent.presentation import (
    format_elapsed,
    group_agent_sessions,
    island_headline_info,
    plan_island_rows,
    session_status_text,
    subagent_display_role,
)
from ..core.brand_icons import agent_brand_icon, load_brand_icon_image
from .aa_text import clear_aa_text_meta, draw_canvas_text, fit_canvas_text, measure_canvas_text, update_canvas_text
from .agent_island_tokens import (
    collapsed_token_suffix,
    draw_expanded_token_section,
    expanded_token_section_height,
    update_token_row_hover,
)
from .brand_icons import draw_canvas_brand_icon, is_dark_colors
from .tk_icons import dot_image, phase_icon_image, ring_halo_image, subagent_branch_image
from .tk_surfaces import mix_color, pill_photo, rounded_photo
from .win32_display import window_work_area

ISLAND_MAX_ROWS = 6
ISLAND_COMPACT_MIN_W = 168
ISLAND_COMPACT_MAX_W = 328
ISLAND_COMPACT_TOKEN_MAX_W = 372
ISLAND_COMPACT_H = 32
ISLAND_EXPANDED_MIN_W = 344
ISLAND_EXPANDED_EXTRA_W = 36
ISLAND_COMPACT_RADIUS = 16
ISLAND_EXPANDED_RADIUS = 14


def phase_color(colors: Mapping[str, str], phase: str, *, is_subagent: bool = False) -> str:
    if is_subagent and phase == "running":
        return colors["subagent"]
    return {
        "waiting_approval": colors["warning"],
        "running": colors["accent"],
        "completed": colors["success"],
    }.get(phase, colors["muted"])


def row_status_text(session: Any, *, waiting_for_subagents: bool = False) -> str:
    return session_status_text(session, waiting_for_subagents=waiting_for_subagents)


def draw_phase_indicator(
    win: Any, cx: float, cy: float, phase: str, *, is_subagent: bool = False, size: float = 12.0, surface: str = "",
) -> None:
    s = win.scale
    dot_color = phase_color(win.colors, phase, is_subagent=is_subagent)
    if phase == "running":
        bar_w = max(2, round(2.2 * s))
        gap = max(2, round(1.8 * s))
        max_half_h = max(8.0, 10.5 * s) / 2.0
        start_x = cx - (3 * bar_w + 2 * gap) / 2.0 + bar_w / 2.0
        phase_now = float(getattr(win, "_pulse_phase", 0.0))
        for idx in range(3):
            bx = start_x + idx * (bar_w + gap)
            amp = 0.36 + 0.64 * (0.5 + 0.5 * sin(2.0 * pi * phase_now + idx * 2.094))
            hh = max(1.5, max_half_h * amp)
            bar_id = win.canvas.create_line(bx, cy - hh, bx, cy + hh, fill=dot_color, width=bar_w, capstyle="round")
            win._wave_bars.append((bar_id, bx, cy, max_half_h, idx))
        return
    icon_sz = max(9, round(size * s))
    if phase == "waiting_approval":
        bg = surface or win.colors.get("island_surface", win.colors["card_top"])
        halo_base = mix_color(dot_color, bg, 0.52)
        phase_now = float(getattr(win, "_pulse_phase", 0.0))
        init_fill = mix_color(halo_base, bg, 0.45 * phase_now) if phase_now > 0 else halo_base
        if isinstance(win.canvas, tk.Canvas):
            halo_d = max(6, round(icon_sz * 1.12))
            inner_d = max(4, round(icon_sz * 0.68))
            halo_photo = ImageTk.PhotoImage(ring_halo_image(halo_d, inner_d, init_fill), master=win.canvas)
            win._icon_images.append(halo_photo)
            halo_id = win.canvas.create_image(cx, cy, image=halo_photo, anchor="center")
            win._pulse_dots.append((halo_id, halo_base, bg, halo_d, inner_d))
        else:
            halo_r = icon_sz * 0.56
            halo_id = win.canvas.create_oval(
                cx - halo_r, cy - halo_r, cx + halo_r, cy + halo_r, fill=init_fill, outline="",
            )
            inner_r = icon_sz * 0.34
            win.canvas.create_oval(
                cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r, fill=bg, outline="",
            )
            win._pulse_dots.append((halo_id, halo_base, bg))
    photo = ImageTk.PhotoImage(phase_icon_image(phase, icon_sz, dot_color), master=win.canvas)
    win._icon_images.append(photo)
    win.canvas.create_image(cx, cy, image=photo, anchor="center")


def draw_pill_badge(
    win: Any, x1: float, cy: float, text: str, *, fill: str, outline: str | None = None,
    text_color: str, background: str, height: int, min_w: float = 20.0, pad_x: float = 10.0,
    max_w: float | None = None, icon: Image.Image | None = None,
) -> float:
    s = win.scale
    icon_extra = (icon.width + round(3 * s)) if icon is not None else 0
    label = (
        fit_canvas_text(win.canvas, text, win._badge_font, max(12.0, max_w - pad_x * s - icon_extra))
        if max_w is not None else text
    )
    w = max(round(min_w * s), round(measure_canvas_text(win.canvas, label, win._badge_font) + pad_x * s + icon_extra))
    if max_w is not None:
        w = min(round(max_w), w)
    img = pill_photo(max(18, w), height, fill=fill, outline=outline, background=background, master=win.canvas)
    win._pill_images.append(img)
    win.canvas.create_image(x1, cy - height / 2, image=img, anchor="nw")
    if icon is not None:
        icon_photo = ImageTk.PhotoImage(icon, master=win.canvas)
        win._icon_images.append(icon_photo)
        win.canvas.create_image(x1 + (pad_x * s) / 2.0 + icon.width / 2.0, cy, image=icon_photo, anchor="center")
        draw_canvas_text(
            win.canvas, win._pill_images,
            x1 + (pad_x * s) / 2.0 + icon_extra, cy, text=label, font=win._badge_font, fill=text_color, anchor="w",
        )
    else:
        draw_canvas_text(
            win.canvas, win._pill_images, x1 + w / 2, cy, text=label, font=win._badge_font, fill=text_color, anchor="center",
        )
    return float(w)


def _headline_text_fill(colors: Mapping[str, str], info: Any) -> str:
    if info.lead_is_subagent and info.phase == "waiting_approval":
        return colors["warning"]
    return colors["subagent"] if info.lead_is_subagent else colors["text"]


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
    x1 = (w - bar_w) / 2.0
    y = max(2.0, 2.5 * s)
    strength = _snap_indicator_strength(win)
    surface = c.get("island_surface", c["card_top"])
    bar_color = mix_color(surface, c["accent"], (0.55 + 0.35 * strength) * t)
    win.canvas.create_line(x1, y, x1 + bar_w, y, fill=bar_color, width=max(2, round(2.5 * s)), capstyle="round")


def _subagent_badge_colors(win: Any) -> tuple[str, str | None]:
    c = win.colors
    flash = max(0.0, min(1.0, float(getattr(win, "_badge_flash", 0.0))))
    if flash <= 0.01:
        return c["subagent_surface"], None
    return (
        mix_color(c["subagent_surface"], c["subagent"], 0.24 * flash),
        mix_color(c["subagent_surface"], c["subagent"], 0.65 * flash),
    )


def _add_elapsed_text(win: Any, x: float, y: float, text: str, started_at: datetime | None, fill: str) -> None:
    num_font = getattr(win, "_num_font", win._meta_font)
    item_id = draw_canvas_text(win.canvas, win._pill_images, x, y, text=text, font=num_font, fill=fill, anchor="e")
    if started_at is not None:
        win._elapsed_items.append((item_id, started_at, text))


def _brand_refs(win: Any) -> list[Any]:
    refs = getattr(win, "_brand_images", None)
    if refs is None:
        refs = []
        win._brand_images = refs
    return refs


def _reset_canvas_frame(win: Any, w: int, h: int, radius: int, surface: str, border: str) -> None:
    c = win.colors
    win.canvas.configure(width=w, height=h, background=c["surface"])
    win._photo = rounded_photo(
        w, h, radius=radius, fill=surface, outline=border, background=c["surface"], master=win.canvas,
    )
    win._pill_images = []
    win._icon_images = []
    win._brand_images = []
    win._pulse_dot_photos = []
    win._pulse_dots = []
    win._wave_bars = []
    win._elapsed_items = []
    win.canvas.delete("all")
    clear_aa_text_meta(win.canvas)
    win.canvas.create_image(0, 0, image=win._photo, anchor="nw")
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
    max_work_w = max(round(ISLAND_EXPANDED_MIN_W * s), (right - left) - round(16 * s))
    target_w = min(
        max_work_w,
        max(round(ISLAND_EXPANDED_MIN_W * s), win._last_compact_size[0] + round(ISLAND_EXPANDED_EXTRA_W * s)),
    )
    row_heights = [
        round((32 if kind == "parent" else (30 if kind == "orphan" else 26)) * s)
        for kind, _grp, _sess, _has_next in rows
    ]
    overflow_h = round(18 * s) if overflow > 0 else 0
    token_h = expanded_token_section_height(win)
    target_h = round(ISLAND_COMPACT_H * s) + round(6 * s) + sum(row_heights) + overflow_h + token_h + round(28 * s) + round(6 * s)
    return target_w, target_h, row_heights


def compute_target_geometry(win: Any) -> tuple[int, int, int] | None:
    s = win.scale
    if win._expanded:
        groups = group_agent_sessions(win._last_snapshot, include_idle=win._show_idle)
        if groups:
            rows, overflow = plan_island_rows(groups, ISLAND_MAX_ROWS)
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
    target_w, target_h = measure_collapsed_size(win, info)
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
                tok_x, cy, text=suffix_str, font=num_font, fill=c["muted"], anchor="w",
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


def _draw_expanded_header(
    win: Any, info: Any, started_at: datetime | None, ox: float, target_w: float, pad_x: float, header_h: int, surface: str,
) -> None:
    s, c = win.scale, win.colors
    num_font = getattr(win, "_num_font", win._meta_font)
    header_cy = header_h / 2.0
    draw_phase_indicator(win, ox + 15 * s, header_cy, info.phase, is_subagent=info.lead_is_subagent, size=12.0, surface=surface)
    head_right = ox + target_w - pad_x
    if info.elapsed:
        _add_elapsed_text(win, head_right, header_cy, info.elapsed, started_at, c["muted"])
        head_right -= measure_canvas_text(win.canvas, info.elapsed, num_font) + 8 * s
    if info.subagent_count > 0:
        sub_txt = f"{info.subagent_count} 子"
        branch_sz = max(9, round(10 * s))
        sub_pw = max(round(36 * s), round(measure_canvas_text(win.canvas, sub_txt, win._badge_font) + branch_sz + 14 * s))
        badge_fill, badge_outline = _subagent_badge_colors(win)
        draw_pill_badge(
            win, head_right - sub_pw, header_cy, sub_txt,
            fill=badge_fill, outline=badge_outline, text_color=c["subagent"],
            background=surface, height=max(14, round(18 * s)), min_w=36, pad_x=10.0,
            icon=subagent_branch_image(branch_sz, c["subagent"]),
        )
        head_right -= sub_pw + 6 * s
    head_x = ox + 26 * s
    head_x += draw_canvas_brand_icon(
        win.canvas, _brand_refs(win), head_x, header_cy,
        agent_brand_icon(getattr(info, "lead_agent_id", "")),
        max(11, round(13 * s)), dark=is_dark_colors(c), gap=4.0 * s,
    )
    head_title = info.headline + (f" +{info.overflow}" if info.overflow > 0 else "")
    shown_head = fit_canvas_text(win.canvas, head_title, win._bold_font, max(40 * s, head_right - head_x - 4 * s))
    draw_canvas_text(
        win.canvas, win._pill_images,
        head_x, header_cy, text=shown_head, font=win._bold_font, fill=_headline_text_fill(c, info), anchor="w",
    )


def _draw_subagent_row(
    win: Any, session: Any, has_next: bool, ry: float, rh: int, ox: float, pad_x: float,
    target_w: float, surface: str, elapsed: str, elapsed_w: float,
) -> None:
    s, c = win.scale, win.colors
    cy = ry + rh / 2.0
    rail_color = c.get("subagent_rail", c["subagent"])
    rail_x, rail_w, elbow_r = ox + pad_x + 8 * s, max(1, round(1.5 * s)), 5.0 * s
    win.canvas.create_line(
        rail_x, ry - 2 * s, rail_x, cy - elbow_r, rail_x, cy, rail_x + elbow_r, cy, rail_x + 11 * s, cy,
        fill=rail_color, width=rail_w, smooth=True, capstyle="round",
    )
    if has_next:
        win.canvas.create_line(rail_x, cy - elbow_r, rail_x, ry + rh, fill=rail_color, width=rail_w, capstyle="round")
    sub_x, sub_w, sub_h = ox + pad_x + 21 * s, max(40, round(target_w - 2 * pad_x - 21 * s)), max(18, round(rh - 2 * s))
    is_wait = session.phase == "waiting_approval"
    sub_fill = mix_color(c["warning"], surface, 0.84) if is_wait else c["subagent_surface"]
    sub_card = rounded_photo(sub_w, sub_h, radius=round(7 * s), fill=sub_fill, outline=None, background=surface, master=win.canvas)
    win._pill_images.append(sub_card)
    win.canvas.create_image(sub_x, ry + 1 * s, image=sub_card, anchor="nw")
    draw_phase_indicator(win, sub_x + 11 * s, cy, session.phase, is_subagent=True, size=10.5, surface=sub_fill)
    bx1 = sub_x + 20 * s
    bw = draw_pill_badge(
        win, bx1, cy, subagent_display_role(session),
        fill=c["card"] if is_wait else surface, outline=None,
        text_color=c["warning"] if is_wait else c["subagent"],
        background=sub_fill, height=max(16, round(18 * s)), min_w=24, pad_x=8.0, max_w=88 * s,
    )
    sub_right = sub_x + sub_w - 8 * s
    if elapsed:
        _add_elapsed_text(win, sub_right, cy, elapsed, session.started_at, c["warning"] if is_wait else c["muted"])
        sub_right -= elapsed_w
    detail_x = bx1 + bw + 6 * s
    shown = fit_canvas_text(win.canvas, row_status_text(session), win._meta_font, sub_right - detail_x)
    draw_canvas_text(
        win.canvas, win._pill_images, detail_x, cy, text=shown, font=win._meta_font, fill=c["warning"] if is_wait else c["text"], anchor="w",
    )


def _draw_orphan_row(
    win: Any, grp: Any, session: Any, ry: float, rh: int, ox: float, pad_x: float,
    card_w: int, surface: str, elapsed: str, elapsed_w: float,
) -> None:
    s, c = win.scale, win.colors
    cy = ry + rh / 2.0
    is_wait = session.phase == "waiting_approval"
    card_fill = mix_color(c["warning"], surface, 0.84) if is_wait else c["subagent_surface"]
    card_img = rounded_photo(card_w, max(20, round(rh - 3 * s)), radius=round(8 * s), fill=card_fill, outline=None, background=surface, master=win.canvas)
    win._pill_images.append(card_img)
    win.canvas.create_image(ox + pad_x, ry + 1 * s, image=card_img, anchor="nw")
    draw_phase_indicator(win, ox + pad_x + 12 * s, cy, session.phase, is_subagent=True, size=11.0, surface=card_fill)
    bx1 = ox + pad_x + 22 * s
    bx1 += draw_canvas_brand_icon(
        win.canvas, _brand_refs(win), bx1, cy, agent_brand_icon(session.agent_id),
        max(11, round(13 * s)), dark=is_dark_colors(c), gap=4.0 * s,
    )
    branch_col = c["warning"] if is_wait else c["subagent"]
    bw = draw_pill_badge(
        win, bx1, cy, subagent_display_role(session),
        fill=c["card"] if is_wait else surface, outline=None, text_color=branch_col,
        background=card_fill, height=max(14, round(17 * s)), min_w=28, pad_x=8.0, max_w=96 * s,
        icon=subagent_branch_image(max(9, round(10 * s)), branch_col),
    )
    right_limit = ox + pad_x + card_w - 8 * s
    if elapsed:
        _add_elapsed_text(win, right_limit, cy, elapsed, session.started_at, c["warning"] if is_wait else c["muted"])
        right_limit -= elapsed_w
    tx = bx1 + bw + 6 * s
    avail = right_limit - tx
    status_raw = row_status_text(session)
    label_budget = min(110 * s, max(44 * s, avail)) if status_raw else avail
    label_txt = fit_canvas_text(win.canvas, grp.parent_title(), win._bold_font, min(avail, label_budget))
    label_col = c["warning"] if is_wait else c["text"]
    if label_txt:
        draw_canvas_text(win.canvas, win._pill_images, tx, cy, text=label_txt, font=win._bold_font, fill=label_col, anchor="w")
    sx = tx + (measure_canvas_text(win.canvas, label_txt, win._bold_font) + 6 * s if label_txt else 0.0)
    if getattr(grp, "host_app", "") == "orca" and (right_limit - sx) >= 98 * s:
        orca_img = load_brand_icon_image("orca", max(9, round(10 * s)), dark=is_dark_colors(c))
        ow = draw_pill_badge(
            win, sx, cy, "Orca",
            fill=c.get("well_inset", c["surface"]), outline=c.get("border_subtle", c["border"]),
            text_color=c["muted"], background=card_fill,
            height=max(14, round(16 * s)), min_w=26, pad_x=7.0, icon=orca_img,
        )
        sx += ow + 6 * s
    shown_status = fit_canvas_text(win.canvas, status_raw, win._meta_font, right_limit - sx)
    if shown_status:
        status_col = c["warning"] if is_wait else c["muted"]
        draw_canvas_text(win.canvas, win._pill_images, sx, cy, text=shown_status, font=win._meta_font, fill=status_col, anchor="w")


def _draw_parent_row(
    win: Any, grp: Any, session: Any, ry: float, rh: int, ox: float, pad_x: float,
    card_w: int, surface: str, elapsed: str, elapsed_w: float,
) -> None:
    s, c = win.scale, win.colors
    cy, card_fill = ry + rh / 2.0, c["card"]
    card_img = rounded_photo(
        card_w, max(20, round(rh - 3 * s)), radius=round(8 * s),
        fill=card_fill, outline=c.get("border_subtle", c["border"]), background=surface, master=win.canvas,
    )
    win._pill_images.append(card_img)
    win.canvas.create_image(ox + pad_x, ry + 1 * s, image=card_img, anchor="nw")
    draw_phase_indicator(win, ox + pad_x + 12 * s, cy, session.phase, is_subagent=False, size=11.0, surface=card_fill)
    right_limit = ox + pad_x + card_w - 8 * s
    if elapsed:
        _add_elapsed_text(win, right_limit, cy, elapsed, session.started_at, c["muted"])
        right_limit -= elapsed_w
    lx = ox + pad_x + 22 * s
    lx += draw_canvas_brand_icon(
        win.canvas, _brand_refs(win), lx, cy, agent_brand_icon(session.agent_id),
        max(11, round(13 * s)), dark=is_dark_colors(c), gap=4.0 * s,
    )
    label_txt = fit_canvas_text(win.canvas, grp.parent_title(), win._bold_font, min(140 * s, max(44 * s, right_limit - lx)))
    draw_canvas_text(win.canvas, win._pill_images, lx, cy, text=label_txt, font=win._bold_font, fill=c["text"], anchor="w")
    nx = lx + measure_canvas_text(win.canvas, label_txt, win._bold_font) + 6 * s
    if grp.subagents:
        badge_fill, badge_outline = _subagent_badge_colors(win)
        bw = draw_pill_badge(
            win, nx, cy, f"{len(grp.subagents)}",
            fill=badge_fill, outline=badge_outline, text_color=c["subagent"],
            background=card_fill, height=max(14, round(16 * s)), min_w=24, pad_x=8.0,
            icon=subagent_branch_image(max(9, round(10 * s)), c["subagent"]),
        )
        nx += bw + 6 * s
    if getattr(grp, "host_app", "") == "orca" and (right_limit - nx) >= 98 * s:
        orca_img = load_brand_icon_image("orca", max(9, round(10 * s)), dark=is_dark_colors(c))
        ow = draw_pill_badge(
            win, nx, cy, "Orca",
            fill=c.get("well_inset", c["surface"]), outline=c.get("border_subtle", c["border"]),
            text_color=c["muted"], background=card_fill,
            height=max(14, round(16 * s)), min_w=26, pad_x=7.0, icon=orca_img,
        )
        nx += ow + 6 * s
    shown_status = fit_canvas_text(
        win.canvas,
        row_status_text(session, waiting_for_subagents=grp.parent_waiting_subagents),
        win._meta_font,
        right_limit - nx,
    )
    if shown_status:
        draw_canvas_text(win.canvas, win._pill_images, nx, cy, text=shown_status, font=win._meta_font, fill=c["muted"], anchor="w")


def _draw_expanded_footer(
    win: Any, ox: float, target_w: float, pad_x: float, footer_y: float, footer_h: int, h: int, surface: str,
) -> None:
    s, c = win.scale, win.colors
    fy, pill_h = footer_y + footer_h / 2 + 1 * s, round(20 * s)
    bg_y = fy - pill_h / 2.0
    det_bg_x = ox + pad_x
    det_w = measure_canvas_text(win.canvas, "查看详情", win._meta_font) + 14 * s
    det_x = det_bg_x + 7 * s
    det_id = draw_canvas_text(win.canvas, win._pill_images, det_x, fy, text="查看详情", font=win._meta_font, fill=c["accent"], anchor="w")
    win._action_rects["details"] = (det_bg_x, footer_y + 2 * s, det_bg_x + det_w, h)
    win._footer_action_meta["details"] = (
        det_id, det_x, fy, det_bg_x, bg_y, round(det_w), pill_h, c["accent"], c["accent"], surface,
    )

    if win.on_open_settings is not None:
        cfg_w = measure_canvas_text(win.canvas, "配置…", win._meta_font) + 14 * s
        cfg_bg_x = ox + target_w - pad_x - cfg_w
        cfg_x = cfg_bg_x + cfg_w - 7 * s
        cfg_id = draw_canvas_text(
            win.canvas, win._pill_images,
            cfg_x, fy, text="配置…", font=win._meta_font,
            fill=c["text"] if win._hover_action == "settings" else c["muted"], anchor="e",
        )
        win._action_rects["settings"] = (cfg_bg_x, footer_y + 2 * s, ox + target_w - pad_x, h)
        win._footer_action_meta["settings"] = (
            cfg_id, cfg_x, fy, cfg_bg_x, bg_y,
            round(cfg_w), pill_h, c["muted"], c["text"], surface,
        )
    update_footer_hover(win)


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
    if pulse_photos:
        win._pulse_dot_photos = pulse_photos
    for item_id, bx, cy, max_half_h, idx in wave_bars:
        amp = 0.36 + 0.64 * (0.5 + 0.5 * sin(2.0 * pi * phase + idx * 2.094))
        hh = max(1.5, max_half_h * amp)
        try:
            win.canvas.coords(item_id, bx, cy - hh, bx, cy + hh)
        except tk.TclError:
            pass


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


def _cached_hover_pill_photo(
    win: Any,
    w: int,
    h: int,
    *,
    radius: int,
    fill: str,
    outline: str | None,
    background: str,
) -> ImageTk.PhotoImage:
    """Cache transient hover-step PhotoImages on the island window instead of global LRU caches."""
    cache = getattr(win, "_hover_step_photos", None)
    if cache is None:
        cache = {}
        win._hover_step_photos = cache
    key = (w, h, radius, fill, outline, background)
    photo = cache.get(key)
    if photo is None:
        photo = pill_photo(
            w,
            h,
            fill=fill,
            outline=outline,
            background=background,
            radius=radius,
            master=win.canvas,
            cache=False,
        )
        if len(cache) >= 96:
            cache.clear()
        cache[key] = photo
    return photo


def update_footer_hover(win: Any) -> None:
    """Update expanded footer hover/press pill & label colors in-place without full canvas rebuild."""
    meta = getattr(win, "_footer_action_meta", None)
    if not meta:
        return
    try:
        win.canvas.delete("footer_hover")
    except tk.TclError:
        return
    win._hover_pill_photo = None
    pill_photos: list[ImageTk.PhotoImage] = []
    hovered = getattr(win, "_hover_action", None)
    pressed = getattr(win, "_press_action", None)
    hover_t = float(getattr(win, "_footer_hover_t", 1.0 if hovered else 0.0))
    press_t = float(getattr(win, "_footer_press_t", 1.0 if pressed else 0.0))
    if hovered and hover_t <= 0.01 and not getattr(getattr(win, "_footer_driver", None), "_hover_anim", None):
        hover_t = 1.0
    if pressed and press_t <= 0.01:
        press_t = 1.0
    active_action = hovered or pressed or (
        getattr(win, "_footer_last_action", None) if max(hover_t, press_t) > 0.01 else None
    )
    s, c = win.scale, win.colors
    rest_border = c.get("border_subtle", c["border"])
    photo_refs = getattr(win, "_pill_images", None)
    if not isinstance(photo_refs, list):
        photo_refs = []
        win._pill_images = photo_refs
    for action, entry in meta.items():
        if len(entry) == 10:
            text_id, text_x, text_y, bg_x, bg_y, bg_w, bg_h, normal_fill, hover_fill, surface = entry
        else:
            text_id, bg_x, bg_y, bg_w, bg_h, normal_fill, hover_fill, surface = entry
            text_x = text_y = None
        is_hot = action == active_action
        t = max(hover_t, press_t) if is_hot else 0.0
        p = press_t if (is_hot and (pressed == action or press_t > 0.01)) else 0.0
        is_footer_pill = action in ("details", "settings")
        try:
            tq = round(t * 16.0) / 16.0
            pq = round(p * 16.0) / 16.0
            text_color = mix_color(normal_fill, hover_fill, tq) if tq > 0.01 else normal_fill
            update_canvas_text(win.canvas, photo_refs, text_id, fill=text_color)
            if text_x is not None and text_y is not None:
                dy = round(p * 1.0 * s * 2.0) / 2.0
                win.canvas.coords(text_id, text_x, text_y + dy)
            if action == "tokens":
                right_meta = getattr(win, "_token_header_right_meta", None)
                if right_meta is not None:
                    r_id, r_x, r_y, r_norm, r_hov = right_meta
                    r_col = mix_color(r_norm, r_hov, tq) if tq > 0.01 else r_norm
                    update_canvas_text(win.canvas, photo_refs, r_id, fill=r_col)
                    win.canvas.coords(r_id, r_x, r_y + round(p * 1.0 * s * 2.0) / 2.0)
            if (is_hot and t > 0.01) or is_footer_pill:
                if is_hot and t > 0.01:
                    base_fill = mix_color(surface, c["hover"], tq)
                    pill_fill = mix_color(base_fill, c["pressed"], pq) if pq > 0.01 else base_fill
                    outline_col = (
                        mix_color(rest_border, c["accent"], 0.45 * tq)
                        if is_footer_pill
                        else mix_color(surface, rest_border, tq)
                    )
                else:
                    pill_fill = surface
                    outline_col = rest_border
                photo = _cached_hover_pill_photo(
                    win,
                    max(12, bg_w),
                    max(12, bg_h),
                    radius=round(6 * s),
                    fill=pill_fill,
                    outline=outline_col,
                    background=surface,
                )
                pill_photos.append(photo)
                if is_hot:
                    win._hover_pill_photo = photo
                bg_id = win.canvas.create_image(bg_x, bg_y, image=photo, anchor="nw", tags=("footer_hover",))
                win.canvas.tag_lower(bg_id, text_id)
        except tk.TclError:
            continue
    win._footer_pill_photos = pill_photos
    update_token_row_hover(win)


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
    groups = group_agent_sessions(win._last_snapshot, include_idle=win._show_idle)
    if not groups:
        win._expanded = False
        win._morph_from_size = win._morph_target_size = None
        win._anchor_cx = win._anchor_top = None
        win._redraw_collapsed()
        return
    rows, overflow = plan_island_rows(groups, ISLAND_MAX_ROWS)
    info = island_headline_info(win._last_snapshot, include_idle=win._show_idle)
    target_w, target_h, row_heights = measure_expanded_size(win, rows, overflow)
    pad_x, header_h, top_gap = 12 * s, round(ISLAND_COMPACT_H * s), round(6 * s)
    overflow_h, footer_h = (round(18 * s) if overflow > 0 else 0), round(28 * s)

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
        draw_canvas_text(
            win.canvas, win._pill_images,
            ox + pad_x + 2 * s, overflow_y + overflow_h / 2, text=f"另有 {overflow} 个会话未展开",
            font=win._badge_font, fill=c["muted"], anchor="w",
        )
    if token_h > 0 and token_y + token_h <= h:
        draw_expanded_token_section(win, ox, target_w, pad_x, token_y, surface)
    if footer_y + footer_h <= h:
        win.canvas.create_line(ox + pad_x, footer_y + 1, ox + target_w - pad_x, footer_y + 1, fill=seam_col, width=1)
        _draw_expanded_footer(win, ox, target_w, pad_x, footer_y, footer_h, h, surface)
    win._ensure_positioned(w, h, radius)
