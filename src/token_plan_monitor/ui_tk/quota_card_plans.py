"""Multi-plan and agent-strip Canvas drawing helpers for Windows QuotaCard."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from datetime import UTC, datetime
from typing import Any

from PIL import ImageTk

from ..agent.presentation import AgentChip, agent_chips
from ..core.appearance import CARD_BAR_HEIGHT, headroom_palette, headroom_threshold_color
from ..core.plan_presentation import multi_plan_summary_rows, plan_short_label
from ..core.plan_profiles import MultiPlanViewState
from ..core.presentation import display_remaining, headroom_for_reading, quota_display, window_label
from .tk_icons import dot_image, phase_icon_image, subagent_branch_image
from .tk_surfaces import mix_color, pill_photo, progress_bar_image
from .win32_display import dpi_scale

STACKED_MAX_VISIBLE = 4
STACKED_ROW_HEIGHT = 36
STACKED_ROW_GAP = 6


def stacked_card_min_height(
    multi_state: MultiPlanViewState | None,
    *,
    show_agent_strip: bool = False,
    show_updated: bool = True,
) -> int:
    """Return logical minimum height for the desktop card in stacked multi-plan mode."""
    count = len(multi_state.items) if multi_state is not None else 0
    visible = max(1, min(STACKED_MAX_VISIBLE, count))
    extra_caption = 16 if count > STACKED_MAX_VISIBLE else 0
    header = 34
    rows_h = visible * STACKED_ROW_HEIGHT + max(0, visible - 1) * STACKED_ROW_GAP + extra_caption
    footer = (22 if show_updated else 10) + (24 if show_agent_strip else 0)
    return max(124, header + rows_h + footer + 8)


def _chip_colors(chip: AgentChip, c: dict[str, str] | Any) -> tuple[str, str]:
    """Return ``(dot_color, bg_color)`` for a compact agent chip."""
    if chip.tone_role == "warning" or chip.phase == "waiting_approval":
        return c["warning"], c["warning_surface"]
    if chip.tone_role == "ok" or chip.phase == "completed":
        return c["success"], c.get("status_ok_tint", c["info_surface"])
    if chip.is_subagent or chip.lead_is_subagent:
        return c["subagent"], c["subagent_surface"]
    if chip.tone_role == "info":
        return c["accent"], c["info_surface"]
    return c["muted"], c.get("status_muted_tint", c["trough"])


def draw_agent_strip(
    card: Any,
    width: float,
    height: float,
    inset: float,
    *,
    show_updated: bool,
) -> None:
    """Draw the compact single-row active agent strip along the bottom of QuotaCard."""
    s, c = card.scale, card.colors
    chips, overflow = agent_chips(card.agent_snapshot, max_visible=2, include_idle=False)
    if not chips:
        return
    cy = height - (32 * s if show_updated else 16 * s)
    x = inset
    right_limit = width - inset
    font = card.ring_caption_font if card.quota_style == "ring" else card.label_font
    icon_sz = max(9, round(10 * s))
    dot_sz = max(5, round(6 * s))
    pill_h = max(14, round(18 * s))
    hidden = overflow

    for idx, chip in enumerate(chips):
        leading_sub = chip.is_subagent
        promoted_sub = chip.lead_is_subagent and not chip.is_subagent
        trailing_sub = (not chip.is_subagent) and (
            chip.subagent_count > 1 if promoted_sub else chip.subagent_count > 0
        )
        if leading_sub:
            base_text = f"{chip.short_label} · {chip.subagent_type} {chip.phase_label}"
        elif promoted_sub:
            base_text = f"{chip.short_label} ↳ {chip.subagent_type} {chip.phase_label}"
        else:
            base_text = f"{chip.short_label} {chip.phase_label}"

        lead_branch_w = (icon_sz + 4 * s) if leading_sub else 0.0
        sub_count_str = str(chip.subagent_count) if trailing_sub else ""
        trailing_w = (round(5 * s) + icon_sz + round(2 * s) + font.measure(sub_count_str)) if trailing_sub else 0.0
        extra_after = hidden + (len(chips) - idx - 1)
        ov_reserve = (font.measure(f"+{extra_after}") + round(10 * s)) if extra_after > 0 else 0.0
        avail = right_limit - x - (ov_reserve if (hidden > 0 or (idx == 0 and len(chips) > 1)) else 0.0)
        fixed_chrome = 22 * s + lead_branch_w + trailing_w
        max_text_w = avail - fixed_chrome

        if idx > 0 and max_text_w < round(32 * s):
            hidden += len(chips) - idx
            break
        text = card._fit_title(base_text, max(16.0, max_text_w), font)
        if not text:
            if idx == 0:
                text = card._fit_title(base_text, max(16.0, right_limit - x - fixed_chrome), font)
            else:
                hidden += len(chips) - idx
                break
        tw = font.measure(text)
        pill_w = min(right_limit - x, max(20 * s, tw + fixed_chrome))
        if idx > 0 and x + pill_w > right_limit:
            hidden += len(chips) - idx
            break

        dot_c, bg_c = _chip_colors(chip, c)
        pill_img = pill_photo(
            max(20, round(pill_w)), pill_h, fill=bg_c, outline=None, background=None, master=card,
        )
        card._pill_images.append(pill_img)
        card.create_image(x, cy - pill_h / 2.0, image=pill_img, anchor="nw")

        if chip.phase in ("waiting_approval", "completed"):
            ind_sz = max(9, round(10 * s))
            ind_img = ImageTk.PhotoImage(phase_icon_image(chip.phase, ind_sz, dot_c), master=card)
            card._pill_images.append(ind_img)
            card.create_image(x + 9 * s, cy, image=ind_img, anchor="center")
        else:
            dot_img = ImageTk.PhotoImage(dot_image(dot_sz, dot_c), master=card)
            card._pill_images.append(dot_img)
            card.create_image(x + 9 * s, cy, image=dot_img, anchor="center")

        tx = x + 16 * s
        if leading_sub:
            b_col = c["warning"] if chip.phase == "waiting_approval" else c["subagent"]
            b_img = ImageTk.PhotoImage(subagent_branch_image(icon_sz, b_col), master=card)
            card._pill_images.append(b_img)
            card.create_image(tx + icon_sz / 2.0, cy, image=b_img, anchor="center")
            tx += icon_sz + 4 * s

        card.create_text(tx, cy, text=text, font=font, fill=c["text"], anchor="w")

        if trailing_sub:
            sub_col = c["warning"] if chip.subagent_waiting_count > 0 else c["subagent"]
            bx = tx + tw + round(5 * s)
            b_img = ImageTk.PhotoImage(subagent_branch_image(icon_sz, sub_col), master=card)
            card._pill_images.append(b_img)
            card.create_image(bx + icon_sz / 2.0, cy, image=b_img, anchor="center")
            card.create_text(
                bx + icon_sz + round(2 * s), cy, text=sub_count_str, font=font, fill=sub_col, anchor="w",
            )
        x += pill_w + 6 * s

    if hidden > 0 and x + 2 * s + font.measure(f"+{hidden}") <= right_limit:
        card.create_text(x + 2 * s, cy, text=f"+{hidden}", font=font, fill=c["muted"], anchor="w")


def draw_plan_switcher_chip(
    card: Any,
    right_x: float,
    header_y: float,
    multi_state: MultiPlanViewState,
    font: tkfont.Font,
) -> float:
    """Draw a compact interactive ``‹ 1/N ›`` switcher chip in the single-plan card header."""
    card._plan_prev_rect = None
    card._plan_next_rect = None
    items = multi_state.items
    if len(items) <= 1:
        return right_x
    active = multi_state.active_state
    active_id = active.target_id if active is not None else multi_state.active_target_id
    idx = next((i for i, item in enumerate(items) if item.target_id == active_id), 0)
    counter = f"{idx + 1}/{len(items)}"

    c, s = card.colors, card.scale
    arrow_w = max(14, round(15 * s))
    count_w = max(round(20 * s), font.measure(counter) + round(6 * s))
    pill_w = round(arrow_w * 2 + count_w)
    pill_h = round(20 * s)
    x1 = right_x - pill_w
    y1 = header_y - pill_h / 2.0

    fill = c.get("hud_slot", c["trough"])
    img = pill_photo(pill_w, pill_h, fill=fill, outline=c["border"], background=None, master=card)
    card._pill_images.append(img)
    card.create_image(x1, y1, image=img, anchor="nw")

    nav_hover = getattr(card, "_plan_nav_hovered", 0)
    prev_fg = c["accent"] if nav_hover == -1 else c["muted"]
    next_fg = c["accent"] if nav_hover == 1 else c["muted"]
    card.create_text(x1 + arrow_w / 2.0, header_y - 0.5 * s, text="‹", font=font, fill=prev_fg, anchor="center")
    card.create_text(x1 + arrow_w + count_w / 2.0, header_y, text=counter, font=font, fill=c["text"], anchor="center")
    card.create_text(
        right_x - arrow_w / 2.0, header_y - 0.5 * s, text="›", font=font, fill=next_fg, anchor="center",
    )
    card._plan_prev_rect = (x1, y1, x1 + arrow_w, y1 + pill_h)
    card._plan_next_rect = (right_x - arrow_w, y1, right_x, y1 + pill_h)
    return x1 - 6 * s


def _draw_stacked_row_pills(
    card: Any,
    item: Any,
    row_right: float,
    cy: float,
    max_w: float,
    font: tkfont.Font,
    now: datetime,
) -> float:
    """Draw compact right-aligned remaining-% pills for one stacked plan row. Returns left edge."""
    c, s = card.colors, card.scale
    display = quota_display(item, now=now)
    if not display.readings:
        key = display.tone if display.tone in ("ok", "warning", "error", "info") else "muted"
        pill_text = card._fit_title(display.status, max_w, font)
        tw = font.measure(pill_text)
        pw = max(round(28 * s), round(tw + 12 * s))
        ph = max(16, round(18 * s))
        px = row_right - pw
        img = pill_photo(pw, ph, fill=c.get(f"status_{key}_tint", c["trough"]), background=None, master=card)
        card._pill_images.append(img)
        card.create_image(px, cy - ph / 2.0, image=img, anchor="nw")
        card.create_text(px + pw / 2.0, cy, text=pill_text, font=font, fill=c.get(f"status_{key}_text", c["muted"]), anchor="center")
        return px - 6 * s

    cursor = row_right
    ph = max(16, round(19 * s))
    bar_h = max(2, round(2.5 * s))
    gap = round(4 * s)
    threshold = float(item.alert_threshold_percent)
    for reading in reversed(display.readings[:3]):
        label = f"{window_label(reading)} {reading.value}"
        pw = max(round(42 * s), round(font.measure(label) + 12 * s))
        if row_right - (cursor - pw) > max_w and cursor < row_right:
            break
        px = cursor - pw
        remaining = display_remaining(reading.window)
        headroom = headroom_for_reading(reading, threshold)
        start_c, end_c = headroom_palette(c, headroom)
        if reading.tone == "error":
            tint, fg = c.get("status_error_tint", c["warning_surface"]), c.get("status_error_text", c["error"])
        elif reading.tone == "warning":
            tint, fg = c.get("status_warning_tint", c["warning_surface"]), c.get("status_warning_text", c["warning"])
        else:
            tint, fg = mix_color(c["card"], c.get("well_inset", c["surface"]), 0.35), c["text"]
        img = pill_photo(pw, ph, fill=tint, outline=None, background=None, radius=round(6 * s), master=card)
        card._pill_images.append(img)
        card.create_image(px, cy - ph / 2.0, image=img, anchor="nw")
        card.create_text(px + pw / 2.0, cy - 1.5 * s, text=label, font=font, fill=fg, anchor="center")
        mini_w = max(8, round(pw - 10 * s))
        bar = progress_bar_image(
            mini_w, bar_h, remaining, c["trough"], start_c, end_c,
            threshold=None, show_ticks=False, show_tip=False,
            depleted_trough=c.get("depleted_trough"),
            threshold_color=headroom_threshold_color(c, remaining, threshold),
        )
        bar_img = ImageTk.PhotoImage(bar, master=card)
        card._progress_images.append(bar_img)
        card.create_image(px + 5 * s, cy + ph / 2.0 - bar_h - 1.5 * s, image=bar_img, anchor="nw")
        cursor = px - gap
    return cursor - 4 * s


def draw_stacked_plans(
    card: Any,
    width: float,
    height: float,
    inset: float,
    header_y: float,
    multi_state: MultiPlanViewState,
    *,
    show_agent_strip: bool,
    show_updated: bool,
) -> None:
    """Draw multi-plan simultaneous Bento rows on the floating desktop card."""
    c, s = card.colors, card.scale
    now = datetime.now(UTC)
    use_rings = card.quota_style == "ring"
    title_font = card.ring_title_font if use_rings else card.title_font
    caption_font = card.ring_caption_font if use_rings else card.label_font
    compact_font = card._compact_label_font

    right_edge = width - inset
    right_edge = card._draw_refresh_button(right_edge, header_y)
    right_edge = card._draw_mode_pill(right_edge, header_y)

    count_text = f"{len(multi_state.items)} 个"
    cw = max(round(30 * s), round(caption_font.measure(count_text) + 12 * s))
    ch = round(18 * s)
    cx1 = right_edge - cw
    count_img = pill_photo(cw, ch, fill=c.get("status_info_tint", c["info_surface"]), background=None, master=card)
    card._pill_images.append(count_img)
    card.create_image(cx1, header_y - ch / 2.0, image=count_img, anchor="nw")
    card.create_text(
        cx1 + cw / 2.0, header_y, text=count_text, font=caption_font,
        fill=c.get("status_info_text", c["accent"]), anchor="center",
    )
    right_edge = cx1 - 6 * s
    title = card._fit_title("全部套餐", right_edge - 6 * s - inset, title_font)
    card.create_text(inset, header_y, text=title, font=title_font, fill=c["text"], anchor="w")

    if show_agent_strip:
        draw_agent_strip(card, width, height, inset, show_updated=show_updated)
    if show_updated and card.display.updated:
        card.create_text(inset, height - 12 * s, text=card.display.updated, font=caption_font, fill=c["muted"], anchor="w")

    rows = multi_plan_summary_rows(multi_state, now=now)
    visible_items = multi_state.items[:STACKED_MAX_VISIBLE]
    visible_rows = rows[:STACKED_MAX_VISIBLE]
    extra = max(0, len(multi_state.items) - STACKED_MAX_VISIBLE)

    margin = 14 * s
    row_top = 34 * s
    bottom_reserve = (22 * s if show_updated else 10 * s) + (24 * s if show_agent_strip else 0) + (16 * s if extra > 0 else 0)
    avail_h = max(32 * s, height - row_top - bottom_reserve)
    gap = STACKED_ROW_GAP * s
    n = max(1, len(visible_items))
    row_h = max(26 * s, min(42 * s, (avail_h - (n - 1) * gap) / n))
    dot_d = max(6, round(6 * s))

    card._plan_row_rects = []
    hovered_row = getattr(card, "_plan_row_hovered", None)
    y = row_top
    for item, summary in zip(visible_items, visible_rows):
        x1, x2 = margin, width - margin
        y2 = y + row_h
        active_slot = summary.is_active or (hovered_row == item.target_id)
        card._draw_bento_slot(x1, y, x2, y2, active=active_slot)
        card._plan_row_rects.append(((x1, y, x2, y2), item.target_id))

        cy = y + row_h / 2.0
        tone_key = summary.tone if summary.tone in ("ok", "warning", "error", "info") else "muted"
        dot_col = c.get(f"status_{tone_key}_dot", c["muted"])
        dot_img = ImageTk.PhotoImage(dot_image(dot_d, dot_col), master=card)
        card._pill_images.append(dot_img)
        card.create_image(x1 + 10 * s, cy, image=dot_img, anchor="center")

        pills_left = _draw_stacked_row_pills(
            card, item, x2 - 8 * s, cy, max(48 * s, (x2 - x1) * 0.56), compact_font, now,
        )
        name_x = x1 + 18 * s
        row_font = title_font if summary.is_active else caption_font
        name_text = card._fit_title(plan_short_label(item), max(24.0, pills_left - name_x), row_font)
        card.create_text(
            name_x, cy, text=name_text, font=row_font,
            fill=c["text"], anchor="w",
        )
        y = y2 + gap

    if extra > 0:
        card.create_text(
            margin + 2 * s, y + 5 * s, text=f"另有 {extra} 个套餐", font=compact_font, fill=c["muted"], anchor="w",
        )


def draw_status_badge(
    card: Any, right_x: float, header_y: float, text: str, tone_role: str, font: tkfont.Font,
) -> float:
    c, s = card.colors, card.scale
    key = tone_role if tone_role in ("ok", "warning", "error", "info") else "muted"
    tint = c.get(f"status_{key}_tint", c["trough"])
    dot = c.get(f"status_{key}_dot", c["muted"])
    fg = c.get(f"status_{key}_text", c["text"])
    tw = font.measure(text)
    pill_w = max(round(36 * s), round(8 * s + 6 * s + 5 * s + tw + 9 * s))
    pill_h = round(20 * s)
    x1, y1 = right_x - pill_w, header_y - pill_h / 2
    img = pill_photo(pill_w, pill_h, fill=tint, background=None, master=card)
    card._pill_images.append(img)
    card.create_image(x1, y1, image=img, anchor="nw")
    d = max(5, round(6 * s))
    dot_img = ImageTk.PhotoImage(dot_image(d, dot), master=card)
    card._pill_images.append(dot_img)
    card.create_image(x1 + 10 * s, header_y, image=dot_img, anchor="center")
    card.create_text(x1 + 17 * s, header_y, text=text, font=font, fill=fg, anchor="w")
    return x1 - 6 * s


def draw_mode_pill(card: Any, right_x: float, header_y: float) -> float:
    card._mode_rects.clear()
    if not card.metered_state.accounts:
        return right_x
    c, s = card.colors, card.scale
    font = card.ring_caption_font if card.quota_style == "ring" else card.label_font
    pill_w, pill_h = round(74 * s), round(20 * s)
    x1, y1 = right_x - pill_w, header_y - pill_h / 2
    trough_img = pill_photo(pill_w, pill_h, fill=c["trough"], outline=None, background=None, master=card)
    card._pill_images.append(trough_img)
    card.create_image(x1, y1, image=trough_img, anchor="nw")
    pad = round(2 * s)
    half = (pill_w - 2 * pad) / 2
    thumb_t = card._mode_thumb_t if card._mode_anim.is_running else (1.0 if card.view_mode == "metered" else 0.0)
    seg_w, seg_h = max(6, round(half)), max(6, pill_h - 2 * pad)
    if card._mode_pressed is not None and card._mode_pressed != card.view_mode:
        p_idx = 0 if card._mode_pressed == "plan" else 1
        press_img = pill_photo(seg_w, seg_h, fill=mix_color(c["trough"], c["pressed"], 0.65), outline=None, background=None, master=card)
        card._pill_images.append(press_img)
        card.create_image(x1 + pad + p_idx * half, y1 + pad, image=press_img, anchor="nw")
    elif card._mode_hovered is not None and card._mode_hovered != card.view_mode:
        h_idx = 0 if card._mode_hovered == "plan" else 1
        hov_img = pill_photo(seg_w, seg_h, fill=mix_color(c["trough"], c["hover"], 0.60), outline=None, background=None, master=card)
        card._pill_images.append(hov_img)
        card.create_image(x1 + pad + h_idx * half, y1 + pad, image=hov_img, anchor="nw")
    thumb_fill = mix_color(c["card"], c["pressed"], 0.45) if card._mode_pressed == card.view_mode else c["card"]
    thumb_img = pill_photo(seg_w, seg_h, fill=thumb_fill, outline=None, background=None, master=card)
    card._pill_images.append(thumb_img)
    card.create_image(x1 + pad + thumb_t * half, y1 + pad, image=thumb_img, anchor="nw")
    for idx, (mode, text) in enumerate((("plan", "套餐"), ("metered", "按量"))):
        sx1 = x1 + pad + idx * half
        sx2 = sx1 + half
        weight = (1.0 - thumb_t) if idx == 0 else thumb_t
        if card._mode_hovered == mode:
            weight = max(weight, 0.6)
        if card._mode_pressed == mode:
            weight = 1.0
        fg = mix_color(c["muted"], c["text"], weight)
        ty = header_y + (0.5 * s if card._mode_pressed == mode else 0.0)
        card.create_text((sx1 + sx2) / 2, ty, text=text, font=font, fill=fg, anchor="center")
        card._mode_rects[mode] = (sx1, y1, sx2, y1 + pill_h)
    return x1 - 6 * s


def is_stacked_multi_mode(obj: Any) -> bool:
    """True when a desktop widget or QuotaCard is rendering stacked multi-plan rows."""
    multi = getattr(obj, "multi_state", None)
    if multi is None:
        multi = getattr(obj, "_multi_state", None)
    mode = getattr(obj, "card_plan_mode", None) or getattr(obj, "_card_plan_mode", "single")
    view_mode = getattr(obj, "view_mode", None) or getattr(obj, "_view_mode", "plan")
    return bool(view_mode == "plan" and multi is not None and multi.has_multiple and mode == "stacked")


def card_is_refreshing(obj: Any) -> bool:
    """True when the active card surface (single plan or stacked multi-plan) is refreshing."""
    if is_stacked_multi_mode(obj):
        multi = getattr(obj, "multi_state", None)
        if multi is None:
            multi = getattr(obj, "_multi_state", None)
        return bool(multi is not None and multi.is_refreshing)
    state = getattr(obj, "state", None) or getattr(obj, "_state", None)
    return bool(state is not None and state.is_refreshing)


def sync_widget_min_height(widget: Any) -> None:
    min_w, min_h = widget.min_size()
    widget.geometry.set_minimum((min_w, min_h))
    width, height = widget._size
    target_h = round(min_h * dpi_scale(widget.window))
    was_stacked = bool(getattr(widget, "_in_stacked_layout", False))
    now_stacked = is_stacked_multi_mode(widget)
    desired_h: int | None = None
    if now_stacked and not was_stacked:
        if height > 1:
            widget._single_card_height = height
        widget._in_stacked_layout = True
        if height < target_h:
            desired_h = target_h
    elif was_stacked and not now_stacked:
        widget._in_stacked_layout = False
        saved_h = getattr(widget, "_single_card_height", None)
        widget._single_card_height = None
        candidate = max(target_h, saved_h) if (saved_h is not None and saved_h > 1) else target_h
        if height != candidate:
            desired_h = candidate
    elif height < target_h:
        desired_h = target_h
    if desired_h is not None:
        if widget.window.winfo_viewable():
            x, y = widget.window.winfo_x(), widget.window.winfo_y()
        elif widget._preferences.x is not None and widget._preferences.y is not None:
            x, y = widget._preferences.x, widget._preferences.y
        else:
            x, y = widget._default_position()
        _, top, _, bottom = widget._work_area(x, y, width, height)
        new_h = min(desired_h, bottom - top)
        x, y = widget._clamp_position(x, y, width, new_h)
        widget._size = (width, new_h)
        widget.window.geometry(f"{width}x{new_h}+{x}+{y}")


def handle_widget_resize_cursor(widget: Any, event: tk.Event) -> None:
    edge = widget._edge(event)
    cursors = {
        "n": "size_ns", "s": "size_ns", "e": "size_we", "w": "size_we",
        "ne": "size_ne_sw", "sw": "size_ne_sw", "nw": "size_nw_se", "se": "size_nw_se",
    }
    if edge:
        for setter, arg in (("set_refresh_hovered", False), ("set_mode_hovered", None), ("set_plan_nav_hovered", 0), ("set_plan_row_hovered", None)):
            if hasattr(widget.card, setter):
                getattr(widget.card, setter)(arg)
        event.widget.configure(cursor=cursors[edge])
        return
    if getattr(event, "widget", None) is widget.card:
        ref_hit = widget.card.refresh_hit(event.x, event.y)
        hit_mode = widget.card.mode_hit(event.x, event.y)
        nav_hit = widget.card.plan_nav_hit(event.x, event.y) if hasattr(widget.card, "plan_nav_hit") else 0
        row_hit = widget.card.plan_row_hit(event.x, event.y) if hasattr(widget.card, "plan_row_hit") else None
        if hasattr(widget.card, "set_refresh_hovered"):
            widget.card.set_refresh_hovered(ref_hit)
        elif ref_hit != widget.card._refresh_hovered:
            widget.card._refresh_hovered = ref_hit
            widget.card.draw()
        if hasattr(widget.card, "set_mode_hovered"):
            widget.card.set_mode_hovered(hit_mode)
        if hasattr(widget.card, "set_plan_nav_hovered"):
            widget.card.set_plan_nav_hovered(nav_hit)
        if hasattr(widget.card, "set_plan_row_hovered"):
            widget.card.set_plan_row_hovered(row_hit)
        event.widget.configure(cursor="hand2" if (ref_hit or hit_mode is not None or nav_hit != 0 or row_hit is not None) else "")
        return
    event.widget.configure(cursor="")


def handle_widget_press(widget: Any, event: tk.Event) -> None:
    widget._cancel_hover()
    widget._stop_glide()
    if getattr(event, "widget", None) is widget.card:
        if widget.card.refresh_hit(event.x, event.y):
            widget._refresh_press = True
            if hasattr(widget.card, "set_refresh_pressed"):
                widget.card.set_refresh_pressed(True)
            return
        hit_mode = widget.card.mode_hit(event.x, event.y)
        if hit_mode is not None:
            widget._mode_press = hit_mode
            if hasattr(widget.card, "set_mode_pressed"):
                widget.card.set_mode_pressed(hit_mode)
            return
        nav_hit = widget.card.plan_nav_hit(event.x, event.y) if hasattr(widget.card, "plan_nav_hit") else 0
        if nav_hit != 0:
            widget._plan_nav_press = nav_hit
            return
        widget._plan_row_press = widget.card.plan_row_hit(event.x, event.y) if hasattr(widget.card, "plan_row_hit") else None
    else:
        widget._plan_row_press = None
    widget._refresh_press = False
    widget._mode_press = None
    widget._plan_nav_press = 0
    edge = widget._edge(event)
    if edge:
        widget._resize_press = (
            edge, event.x_root, event.y_root, widget.window.winfo_x(),
            widget.window.winfo_y(), widget.window.winfo_width(), widget.window.winfo_height(),
        )
        return
    widget._press = (event.x_root, event.y_root, widget.window.winfo_x(), widget.window.winfo_y())
    widget._dragged = False


def handle_widget_drag(widget: Any, event: tk.Event) -> None:
    if getattr(widget, "_refresh_press", False):
        inside = widget.card.refresh_hit(event.x, event.y)
        if hasattr(widget.card, "set_refresh_pressed"):
            widget.card.set_refresh_pressed(inside)
        if hasattr(widget.card, "set_refresh_hovered"):
            widget.card.set_refresh_hovered(inside)
        if hasattr(widget.card, "configure"):
            try:
                widget.card.configure(cursor="hand2" if inside else "")
            except tk.TclError:
                pass
        return
    if widget._mode_press is not None:
        inside = widget.card.mode_hit(event.x, event.y) == widget._mode_press
        target = widget._mode_press if inside else None
        if hasattr(widget.card, "set_mode_pressed"):
            widget.card.set_mode_pressed(target)
        if hasattr(widget.card, "set_mode_hovered"):
            widget.card.set_mode_hovered(target)
        if hasattr(widget.card, "configure"):
            try:
                widget.card.configure(cursor="hand2" if inside else "")
            except tk.TclError:
                pass
        return
    if widget._resize_press is not None:
        edge, sx, sy, x, y, w, h = widget._resize_press
        dx, dy = event.x_root - sx, event.y_root - sy
        left, top, right, bottom = widget._work_area(x, y, w, h)
        scale = dpi_scale(widget.window)
        minw, minh = (round(n * scale) for n in widget.geometry.minimum)
        nw = min(max(minw, w + dx if "e" in edge else w - dx if "w" in edge else w), right - left)
        nh = min(max(minh, h + dy if "s" in edge else h - dy if "n" in edge else h), bottom - top)
        nx = x + w - nw if "w" in edge else x
        ny = y + h - nh if "n" in edge else y
        nx, ny = widget._clamp_position(nx, ny, nw, nh)
        widget.window.geometry(f"{nw}x{nh}+{nx}+{ny}")
        return
    if widget._press is None:
        return
    start_x, start_y, window_x, window_y = widget._press
    dx, dy = event.x_root - start_x, event.y_root - start_y
    if not widget._dragged and max(abs(dx), abs(dy)) < widget.DRAG_THRESHOLD:
        return
    widget._dragged = True
    widget.window.geometry(f"+{window_x + dx}+{window_y + dy}")
