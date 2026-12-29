"""Expanded-island row renderers, shared indicators, and footer hover helpers."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Mapping
from datetime import datetime
from math import ceil, pi, sin
from typing import Any

from PIL import Image, ImageTk

from ..agent.presentation import session_status_text, subagent_display_role
from ..core.brand_icons import agent_brand_icon, load_brand_icon_image
from .aa_text import draw_canvas_text, fit_canvas_text, measure_canvas_text, update_canvas_text
from .agent_island_tokens import cached_row_card_photo, update_token_row_hover
from .brand_icons import draw_canvas_brand_icon, is_dark_colors
from .tk_icons import branch_rail_image, phase_icon_image, ring_halo_image, subagent_branch_image, wave_bar_image
from .tk_surfaces import mix_color, pill_photo, rounded_photo


def phase_color(colors: Mapping[str, str], phase: str, *, is_subagent: bool = False) -> str:
    if is_subagent and phase == "running":
        return colors["subagent"]
    return {
        "waiting_approval": colors["warning"],
        "running": colors["accent"],
        "completed": colors["success"],
        "waiting": colors.get("status_waiting_dot", colors["muted"]),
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
        is_tk_canvas = isinstance(win.canvas, tk.Canvas)
        cache = getattr(win, "_pulse_photo_cache", None)
        if is_tk_canvas and cache is None:
            cache = {}
            win._pulse_photo_cache = cache
        for idx in range(3):
            bx = start_x + idx * (bar_w + gap)
            amp = 0.36 + 0.64 * (0.5 + 0.5 * sin(2.0 * pi * phase_now + idx * 2.094))
            hh = max(1.5, max_half_h * amp)
            if is_tk_canvas and cache is not None:
                bar_h = max(3, round(2.0 * hh))
                key = ("wave", bar_w, bar_h, dot_color)
                photo = cache.get(key)
                if photo is None:
                    if len(cache) >= 64:
                        cache.clear()
                    photo = ImageTk.PhotoImage(wave_bar_image(bar_w, bar_h, dot_color), master=win.canvas)
                    cache[key] = photo
                win._icon_images.append(photo)
                bar_id = win.canvas.create_image(bx, cy, image=photo, anchor="center")
                win._wave_bars.append((bar_id, bx, cy, max_half_h, idx, bar_w, dot_color))
            else:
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
    if text:
        tmpl4 = "".join("4" if ch.isdigit() else ch for ch in text)
        tmpl8 = "".join("8" if ch.isdigit() else ch for ch in text)
        slot_w = ceil(max(
            measure_canvas_text(win.canvas, text, num_font),
            measure_canvas_text(win.canvas, tmpl4, num_font),
            measure_canvas_text(win.canvas, tmpl8, num_font),
        ))
    else:
        slot_w = 0
    item_id = draw_canvas_text(
        win.canvas,
        win._pill_images,
        x,
        y,
        text=text,
        font=num_font,
        fill=fill,
        anchor="e",
        cache=False,
        min_width=slot_w,
    )
    if started_at is not None:
        win._elapsed_items.append((item_id, started_at, text))


def _brand_refs(win: Any) -> list[Any]:
    refs = getattr(win, "_brand_images", None)
    if refs is None:
        refs = []
        win._brand_images = refs
    return refs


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
    if isinstance(win.canvas, tk.Canvas):
        rail_img_w = max(12, round(21 * s))
        rail_img_h = max(14, round(rh + 2 * s))
        rail_img = branch_rail_image(
            rail_img_w, rail_img_h, rail_color,
            has_next=has_next, rail_x=round(8 * s), stroke=rail_w, elbow=max(2, round(elbow_r)),
        )
        rail_photo = ImageTk.PhotoImage(rail_img, master=win.canvas)
        win._icon_images.append(rail_photo)
        win.canvas.create_image(ox + pad_x, ry - 2 * s, image=rail_photo, anchor="nw")
    else:
        win.canvas.create_line(
            rail_x, ry - 2 * s, rail_x, cy - elbow_r, rail_x, cy, rail_x + elbow_r, cy, rail_x + 11 * s, cy,
            fill=rail_color, width=rail_w, smooth=True, capstyle="round",
        )
        if has_next:
            win.canvas.create_line(rail_x, cy - elbow_r, rail_x, ry + rh, fill=rail_color, width=rail_w, capstyle="round")
    sub_x, sub_w, sub_h = ox + pad_x + 21 * s, max(40, round(target_w - 2 * pad_x - 21 * s)), max(18, round(rh - 2 * s))
    is_wait = session.phase == "waiting_approval"
    is_standby = session.phase == "waiting"
    sub_fill = (
        mix_color(c["warning"], surface, 0.84) if is_wait
        else (c.get("status_waiting_tint", c["subagent_surface"]) if is_standby else c["subagent_surface"])
    )
    sub_card = cached_row_card_photo(
        win, sub_w, sub_h, radius=round(7 * s), fill=sub_fill, outline=None, background=surface, photo_fn=rounded_photo
    )
    win._pill_images.append(sub_card)
    win.canvas.create_image(sub_x, ry + 1 * s, image=sub_card, anchor="nw")
    draw_phase_indicator(win, sub_x + 11 * s, cy, session.phase, is_subagent=True, size=10.5, surface=sub_fill)
    bx1 = sub_x + 20 * s
    bx1 += draw_canvas_brand_icon(
        win.canvas, _brand_refs(win), bx1, cy, agent_brand_icon(session.agent_id),
        max(10, round(12 * s)), dark=is_dark_colors(c), gap=4.0 * s,
    )
    role_fg = c["warning"] if is_wait else (c.get("status_waiting_text", c["muted"]) if is_standby else c["subagent"])
    bw = draw_pill_badge(
        win, bx1, cy, subagent_display_role(session),
        fill=c["card"] if is_wait else surface, outline=None,
        text_color=role_fg,
        background=sub_fill, height=max(16, round(18 * s)), min_w=24, pad_x=8.0, max_w=88 * s,
    )
    sub_right = sub_x + sub_w - 8 * s
    if elapsed:
        _add_elapsed_text(win, sub_right, cy, elapsed, session.started_at, c["warning"] if is_wait else c["muted"])
        sub_right -= elapsed_w
    detail_x = bx1 + bw + 6 * s
    shown = fit_canvas_text(win.canvas, row_status_text(session), win._meta_font, sub_right - detail_x)
    text_fg = c["warning"] if is_wait else (c.get("status_waiting_text", c["text"]) if is_standby else c["text"])
    draw_canvas_text(
        win.canvas, win._pill_images, detail_x, cy, text=shown, font=win._meta_font, fill=text_fg, anchor="w",
    )


def _draw_orphan_row(
    win: Any, grp: Any, session: Any, ry: float, rh: int, ox: float, pad_x: float,
    card_w: int, surface: str, elapsed: str, elapsed_w: float,
) -> None:
    s, c = win.scale, win.colors
    cy = ry + rh / 2.0
    is_wait = session.phase == "waiting_approval"
    is_standby = session.phase == "waiting"
    card_fill = (
        mix_color(c["warning"], surface, 0.84) if is_wait
        else (c.get("status_waiting_tint", c["subagent_surface"]) if is_standby else c["subagent_surface"])
    )
    card_img = cached_row_card_photo(
        win, card_w, max(20, round(rh - 3 * s)), radius=round(8 * s), fill=card_fill, outline=None, background=surface, photo_fn=rounded_photo
    )
    win._pill_images.append(card_img)
    win.canvas.create_image(ox + pad_x, ry + 1 * s, image=card_img, anchor="nw")
    draw_phase_indicator(win, ox + pad_x + 12 * s, cy, session.phase, is_subagent=True, size=11.0, surface=card_fill)
    bx1 = ox + pad_x + 22 * s
    bx1 += draw_canvas_brand_icon(
        win.canvas, _brand_refs(win), bx1, cy, agent_brand_icon(session.agent_id),
        max(11, round(13 * s)), dark=is_dark_colors(c), gap=4.0 * s,
    )
    branch_col = c["warning"] if is_wait else (c.get("status_waiting_text", c["muted"]) if is_standby else c["subagent"])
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
    card_img = cached_row_card_photo(
        win, card_w, max(20, round(rh - 3 * s)), radius=round(8 * s),
        fill=card_fill, outline=c.get("border_subtle", c["border"]), background=surface, photo_fn=rounded_photo,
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
