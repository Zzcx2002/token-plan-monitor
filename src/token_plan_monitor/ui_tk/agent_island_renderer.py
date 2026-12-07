"""Decomposed expanded-mode Canvas renderer for AgentIslandWindow."""
from __future__ import annotations

from typing import Any

from ..agent.presentation import (
    format_elapsed,
    group_agent_sessions,
    island_headline_info,
    plan_island_rows,
    subagent_display_role,
)
from .tk_icons import subagent_branch_image
from .tk_surfaces import mix_color, pill_photo, rounded_photo
from .win32_display import window_work_area

ISLAND_MAX_ROWS = 6
ISLAND_COMPACT_H = 32
ISLAND_EXPANDED_MIN_W = 344
ISLAND_EXPANDED_EXTRA_W = 36
ISLAND_EXPANDED_RADIUS = 14


def _draw_expanded_header(win: Any, info: Any, ox: float, target_w: float, pad_x: float, header_h: int, surface: str) -> None:
    s, c = win.scale, win.colors
    header_cy = header_h / 2.0
    win._draw_phase_indicator(
        ox + 15 * s, header_cy, info.phase, is_subagent=info.lead_is_subagent, size=12.0, surface=surface,
    )
    head_right = ox + target_w - pad_x
    if info.elapsed:
        win.canvas.create_text(
            head_right, header_cy, text=info.elapsed,
            font=win._meta_font, fill=c["muted"], anchor="e",
        )
        head_right -= win._meta_font.measure(info.elapsed) + 8 * s
    if info.subagent_count > 0:
        sub_txt = f"{info.subagent_count} 子"
        branch_sz = max(9, round(10 * s))
        sub_pw = max(round(36 * s), round(win._badge_font.measure(sub_txt) + branch_sz + 14 * s))
        win._draw_pill_badge(
            head_right - sub_pw, header_cy, sub_txt,
            fill=c["subagent_surface"], outline=None, text_color=c["subagent"],
            background=surface, height=max(14, round(18 * s)), min_w=36, pad_x=10.0,
            icon=subagent_branch_image(branch_sz, c["subagent"]),
        )
        head_right -= sub_pw + 6 * s
    head_title = info.headline + (f" +{info.overflow}" if info.overflow > 0 else "")
    shown_head = win._fit_text(head_title, win._bold_font, max(40 * s, head_right - (ox + 26 * s) - 4 * s))
    head_fill = (
        c["warning"]
        if (info.lead_is_subagent and info.phase == "waiting_approval")
        else (c["subagent"] if info.lead_is_subagent else c["text"])
    )
    win.canvas.create_text(ox + 26 * s, header_cy, text=shown_head, font=win._bold_font, fill=head_fill, anchor="w")


def _draw_subagent_row(win: Any, session: Any, has_next: bool, ry: float, rh: int, ox: float, pad_x: float, target_w: float, surface: str, elapsed: str, elapsed_w: float) -> None:
    s, c = win.scale, win.colors
    cy = ry + rh / 2.0
    rail_color = c.get("subagent_rail", c["subagent"])
    rail_x = ox + pad_x + 8 * s
    rail_w = max(1, round(1.5 * s))
    elbow_r = 5.0 * s
    win.canvas.create_line(
        rail_x, ry - 2 * s,
        rail_x, cy - elbow_r,
        rail_x, cy,
        rail_x + elbow_r, cy,
        rail_x + 11 * s, cy,
        fill=rail_color, width=rail_w, smooth=True, capstyle="round",
    )
    if has_next:
        win.canvas.create_line(
            rail_x, cy - elbow_r, rail_x, ry + rh,
            fill=rail_color, width=rail_w, capstyle="round",
        )
    sub_x = ox + pad_x + 21 * s
    sub_w = max(40, round(target_w - 2 * pad_x - 21 * s))
    sub_h = max(18, round(rh - 2 * s))
    is_wait = session.phase == "waiting_approval"
    sub_fill = mix_color(c["warning"], surface, 0.84) if is_wait else c["subagent_surface"]
    sub_card = rounded_photo(sub_w, sub_h, radius=round(7 * s), fill=sub_fill, outline=None, background=surface, master=win.canvas)
    win._pill_images.append(sub_card)
    win.canvas.create_image(sub_x, ry + 1 * s, image=sub_card, anchor="nw")
    win._draw_phase_indicator(sub_x + 11 * s, cy, session.phase, is_subagent=True, size=10.5, surface=sub_fill)
    role = subagent_display_role(session)
    bx1 = sub_x + 20 * s
    bw = win._draw_pill_badge(
        bx1, cy, role,
        fill=c["card"] if is_wait else surface,
        outline=None,
        text_color=c["warning"] if is_wait else c["subagent"],
        background=sub_fill, height=max(14, round(16 * s)), min_w=24, pad_x=8.0, max_w=88 * s,
    )
    sub_right = sub_x + sub_w - 8 * s
    if elapsed:
        win.canvas.create_text(
            sub_right, cy, text=elapsed,
            font=win._meta_font, fill=c["warning"] if is_wait else c["muted"], anchor="e",
        )
        sub_right -= elapsed_w
    detail_x = bx1 + bw + 6 * s
    shown = win._fit_text(win._row_status_text(session), win._meta_font, sub_right - detail_x)
    win.canvas.create_text(
        detail_x, cy, text=shown, font=win._meta_font,
        fill=c["warning"] if is_wait else c["text"], anchor="w",
    )


def _draw_orphan_row(win: Any, session: Any, ry: float, rh: int, ox: float, pad_x: float, card_w: int, surface: str, elapsed: str, elapsed_w: float) -> None:
    s, c = win.scale, win.colors
    cy = ry + rh / 2.0
    is_wait = session.phase == "waiting_approval"
    card_fill = mix_color(c["warning"], surface, 0.84) if is_wait else c["subagent_surface"]
    card_h = max(20, round(rh - 3 * s))
    card_img = rounded_photo(card_w, card_h, radius=round(8 * s), fill=card_fill, outline=None, background=surface, master=win.canvas)
    win._pill_images.append(card_img)
    win.canvas.create_image(ox + pad_x, ry + 1 * s, image=card_img, anchor="nw")
    win._draw_phase_indicator(ox + pad_x + 12 * s, cy, session.phase, is_subagent=True, size=11.0, surface=card_fill)
    bx1 = ox + pad_x + 22 * s
    branch_col = c["warning"] if is_wait else c["subagent"]
    bw = win._draw_pill_badge(
        bx1, cy, subagent_display_role(session),
        fill=c["card"] if is_wait else surface,
        outline=None,
        text_color=branch_col,
        background=card_fill, height=max(14, round(17 * s)), min_w=28, pad_x=8.0, max_w=96 * s,
        icon=subagent_branch_image(max(9, round(10 * s)), branch_col),
    )
    right_limit = ox + pad_x + card_w - 8 * s
    if elapsed:
        win.canvas.create_text(
            right_limit, cy, text=elapsed,
            font=win._meta_font, fill=c["warning"] if is_wait else c["muted"], anchor="e",
        )
        right_limit -= elapsed_w
    tx = bx1 + bw + 6 * s
    title = f"{session.label} · {win._row_status_text(session)}"
    shown = win._fit_text(title, win._bold_font, right_limit - tx)
    win.canvas.create_text(
        tx, cy, text=shown, font=win._bold_font,
        fill=c["warning"] if is_wait else c["text"], anchor="w",
    )


def _draw_parent_row(win: Any, grp: Any, session: Any, ry: float, rh: int, ox: float, pad_x: float, card_w: int, surface: str, elapsed: str, elapsed_w: float) -> None:
    s, c = win.scale, win.colors
    cy = ry + rh / 2.0
    card_h = max(20, round(rh - 3 * s))
    card_fill = c["card"]
    card_img = rounded_photo(card_w, card_h, radius=round(8 * s), fill=card_fill, outline=None, background=surface, master=win.canvas)
    win._pill_images.append(card_img)
    win.canvas.create_image(ox + pad_x, ry + 1 * s, image=card_img, anchor="nw")
    win._draw_phase_indicator(ox + pad_x + 12 * s, cy, session.phase, is_subagent=False, size=11.0, surface=card_fill)
    right_limit = ox + pad_x + card_w - 8 * s
    if elapsed:
        win.canvas.create_text(right_limit, cy, text=elapsed, font=win._meta_font, fill=c["muted"], anchor="e")
        right_limit -= elapsed_w
    lx = ox + pad_x + 22 * s
    label_txt = win._fit_text(session.label, win._bold_font, min(116 * s, max(44 * s, right_limit - lx)))
    win.canvas.create_text(lx, cy, text=label_txt, font=win._bold_font, fill=c["text"], anchor="w")
    nx = lx + win._bold_font.measure(label_txt) + 6 * s
    if grp.subagents:
        bw = win._draw_pill_badge(
            nx, cy, f"{len(grp.subagents)}",
            fill=c["subagent_surface"], outline=None, text_color=c["subagent"],
            background=card_fill, height=max(14, round(16 * s)), min_w=24, pad_x=8.0,
            icon=subagent_branch_image(max(9, round(10 * s)), c["subagent"]),
        )
        nx += bw + 6 * s
    shown_status = win._fit_text(win._row_status_text(session), win._meta_font, right_limit - nx)
    if shown_status:
        win.canvas.create_text(nx, cy, text=shown_status, font=win._meta_font, fill=c["muted"], anchor="w")


def _draw_expanded_footer(win: Any, ox: float, target_w: float, pad_x: float, footer_y: float, footer_h: int, h: int, surface: str) -> None:
    s, c = win.scale, win.colors
    fy = footer_y + footer_h / 2 + 1 * s
    det_w = win._meta_font.measure("查看详情") + 14 * s
    if win._hover_action == "details":
        h_img = pill_photo(round(det_w), round(20 * s), fill=c["hover"], background=surface, radius=round(6 * s), master=win.canvas)
        win._pill_images.append(h_img)
        win.canvas.create_image(ox + pad_x - 2 * s, fy - 10 * s, image=h_img, anchor="nw")
    win.canvas.create_text(ox + pad_x + 4 * s, fy, text="查看详情", font=win._meta_font, fill=c["accent"], anchor="w")
    win._action_rects["details"] = (ox + pad_x, footer_y + 2 * s, ox + pad_x + det_w, h)

    if win.on_open_settings is not None:
        cfg_w = win._meta_font.measure("配置…") + 14 * s
        if win._hover_action == "settings":
            h_img = pill_photo(round(cfg_w), round(20 * s), fill=c["hover"], background=surface, radius=round(6 * s), master=win.canvas)
            win._pill_images.append(h_img)
            win.canvas.create_image(ox + target_w - pad_x - cfg_w + 2 * s, fy - 10 * s, image=h_img, anchor="nw")
        win.canvas.create_text(
            ox + target_w - pad_x - 4 * s, fy, text="配置…", font=win._meta_font,
            fill=c["text"] if win._hover_action == "settings" else c["muted"], anchor="e",
        )
        win._action_rects["settings"] = (ox + target_w - pad_x - cfg_w, footer_y + 2 * s, ox + target_w - pad_x, h)


def draw_expanded_island(win: Any) -> None:
    s, c = win.scale, win.colors
    win._action_rects.clear()
    groups = group_agent_sessions(win._last_snapshot, include_idle=win._show_idle)
    if not groups:
        win._expanded = False
        win._morph_from_size = None
        win._anchor_cx = None
        win._anchor_top = None
        win._redraw_collapsed()
        return
    rows, overflow = plan_island_rows(groups, ISLAND_MAX_ROWS)
    info = island_headline_info(win._last_snapshot, include_idle=win._show_idle)
    left, _top, right, _bottom = window_work_area(win.window)
    max_work_w = max(round(ISLAND_EXPANDED_MIN_W * s), (right - left) - round(16 * s))
    compact_w = win._last_compact_size[0]
    target_w = min(
        max_work_w,
        max(round(ISLAND_EXPANDED_MIN_W * s), compact_w + round(ISLAND_EXPANDED_EXTRA_W * s)),
    )
    pad_x = 12 * s
    header_h = round(ISLAND_COMPACT_H * s)
    top_gap = round(6 * s)
    row_heights = [
        round((32 if kind == "parent" else (30 if kind == "orphan" else 26)) * s)
        for kind, _grp, _sess, _has_next in rows
    ]
    overflow_h = round(18 * s) if overflow > 0 else 0
    footer_h = round(28 * s)
    target_h = header_h + top_gap + sum(row_heights) + overflow_h + footer_h + round(6 * s)

    w, h, radius = win._interpolate_morph(target_w, target_h, round(ISLAND_EXPANDED_RADIUS * s))
    ox = (w - target_w) / 2.0
    surface = c.get("island_surface", c["card_top"])
    border = c.get("island_border", c.get("border_subtle", c["border"]))
    win.canvas.configure(width=w, height=h, background=c["surface"])
    win._photo = rounded_photo(w, h, radius=radius, fill=surface, outline=border, background=c["surface"], master=win.canvas)
    win._pill_images = []
    win._icon_images = []
    win._pulse_dots = []
    win._wave_bars = []
    win.canvas.delete("all")
    win.canvas.create_image(0, 0, image=win._photo, anchor="nw")

    _draw_expanded_header(win, info, ox, target_w, pad_x, header_h, surface)

    ry = float(header_h + top_gap)
    overflow_y = ry + sum(row_heights)
    footer_y = overflow_y + overflow_h
    card_w = max(40, round(target_w - 2 * pad_x))
    for (kind, grp, session, has_next), rh in zip(rows, row_heights):
        if ry + rh > h - 4:
            break
        elapsed = format_elapsed(session.started_at) if session.phase in ("running", "waiting_approval") else ""
        elapsed_w = (win._meta_font.measure(elapsed) + 8 * s) if elapsed else 0
        if kind == "sub":
            _draw_subagent_row(win, session, has_next, ry, rh, ox, pad_x, target_w, surface, elapsed, elapsed_w)
        elif kind == "orphan":
            _draw_orphan_row(win, session, ry, rh, ox, pad_x, card_w, surface, elapsed, elapsed_w)
        else:
            _draw_parent_row(win, grp, session, ry, rh, ox, pad_x, card_w, surface, elapsed, elapsed_w)
        ry += rh

    if overflow > 0 and overflow_y + overflow_h <= h - 4:
        win.canvas.create_text(
            ox + pad_x + 2 * s, overflow_y + overflow_h / 2, text=f"另有 {overflow} 个会话未展开",
            font=win._badge_font, fill=c["muted"], anchor="w",
        )
    if footer_y + footer_h <= h:
        _draw_expanded_footer(win, ox, target_w, pad_x, footer_y, footer_h, h, surface)
    win._ensure_positioned(w, h, radius)
