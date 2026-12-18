"""Multi-plan and agent-strip Canvas drawing helpers for Windows QuotaCard."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from datetime import UTC, datetime
from typing import Any

from PIL import ImageTk

from ..agent.presentation import AgentChip, agent_chips
from ..core.appearance import RING_CARD_MIN_HEIGHT, headroom_palette, headroom_threshold_color
from ..core.brand_icons import agent_brand_icon, provider_brand_icon
from ..core.models import CARD_MIN_WIDTH
from ..core.plan_presentation import disambiguate_titles, multi_plan_summary_rows, plan_short_label
from ..core.plan_profiles import MultiPlanViewState
from ..core.presentation import display_remaining, headroom_for_reading, quota_display, window_label
from ..metered.presentation import enabled_metered_accounts
from .aa_text import draw_canvas_text
from .brand_icons import draw_canvas_brand_icon, is_dark_colors
from .quota_card_metered import is_stacked_metered_mode, stacked_metered_card_min_height
from .tk_icons import dot_image, phase_icon_image, subagent_branch_image
from .tk_surfaces import mix_color, pill_photo, progress_bar_image
from .win32_display import dpi_scale
from .win32_effects import set_rounded_region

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
    font = card.ring_caption_font if card.quota_style == "ring" else card._compact_label_font
    icon_sz = max(9, round(10 * s))
    dot_sz = max(5, round(6 * s))
    pill_h = max(14, round(18 * s))
    strip_dark = is_dark_colors(c)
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

        brand_id = agent_brand_icon(chip.agent_id)
        brand_w = (icon_sz + 3 * s) if brand_id else 0.0
        lead_branch_w = (icon_sz + 4 * s) if leading_sub else 0.0
        sub_count_str = str(chip.subagent_count) if trailing_sub else ""
        trailing_w = (round(5 * s) + icon_sz + round(2 * s) + font.measure(sub_count_str)) if trailing_sub else 0.0
        extra_after = hidden + (len(chips) - idx - 1)
        ov_reserve = (font.measure(f"+{extra_after}") + round(10 * s)) if extra_after > 0 else 0.0
        avail = right_limit - x - (ov_reserve if (hidden > 0 or (idx == 0 and len(chips) > 1)) else 0.0)
        fixed_chrome = 22 * s + brand_w + lead_branch_w + trailing_w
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
        pw = max(20, round(pill_w))
        pill_img = card.cached_photo(
            "pill", pw, pill_h, bg_c,
            lambda pw=pw, bg_c=bg_c: pill_photo(pw, pill_h, fill=bg_c, outline=None, background=None, master=card),
        )
        card._pill_images.append(pill_img)
        card.create_image(x, cy - pill_h / 2.0, image=pill_img, anchor="nw")

        if chip.phase in ("waiting_approval", "completed"):
            ind_sz = max(9, round(10 * s))
            ind_img = card.cached_photo(
                "phase-icon", ind_sz, ind_sz, (chip.phase, dot_c),
                lambda phase=chip.phase, ind_sz=ind_sz, dot_c=dot_c: ImageTk.PhotoImage(
                    phase_icon_image(phase, ind_sz, dot_c), master=card
                ),
            )
            card._pill_images.append(ind_img)
            card.create_image(x + 9 * s, cy, image=ind_img, anchor="center")
        else:
            dot_img = card.cached_photo(
                "dot", dot_sz, dot_sz, dot_c,
                lambda dot_c=dot_c: ImageTk.PhotoImage(dot_image(dot_sz, dot_c), master=card),
            )
            card._pill_images.append(dot_img)
            card.create_image(x + 9 * s, cy, image=dot_img, anchor="center")

        tx = x + 16 * s
        tx += draw_canvas_brand_icon(
            card, card._pill_images, tx, cy, brand_id, icon_sz, dark=strip_dark, gap=3.0 * s,
        )
        if leading_sub:
            b_col = c["warning"] if chip.phase == "waiting_approval" else c["subagent"]
            b_img = card.cached_photo(
                "branch", icon_sz, icon_sz, b_col,
                lambda b_col=b_col: ImageTk.PhotoImage(subagent_branch_image(icon_sz, b_col), master=card),
            )
            card._pill_images.append(b_img)
            card.create_image(tx + icon_sz / 2.0, cy, image=b_img, anchor="center")
            tx += icon_sz + 4 * s

        draw_canvas_text(card, card._pill_images, tx, cy, text=text, font=font, fill=c["text"], anchor="w")

        if trailing_sub:
            sub_col = c["warning"] if chip.subagent_waiting_count > 0 else c["subagent"]
            bx = tx + tw + round(5 * s)
            b_img = card.cached_photo(
                "branch", icon_sz, icon_sz, sub_col,
                lambda sub_col=sub_col: ImageTk.PhotoImage(subagent_branch_image(icon_sz, sub_col), master=card),
            )
            card._pill_images.append(b_img)
            card.create_image(bx + icon_sz / 2.0, cy, image=b_img, anchor="center")
            draw_canvas_text(
                card, card._pill_images,
                bx + icon_sz + round(2 * s), cy, text=sub_count_str, font=font, fill=sub_col, anchor="w",
            )
        x += pill_w + 6 * s

    if hidden > 0 and x + 2 * s + font.measure(f"+{hidden}") <= right_limit:
        draw_canvas_text(card, card._pill_images, x + 2 * s, cy, text=f"+{hidden}", font=font, fill=c["muted"], anchor="w")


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

    fill = c.get("seg_track", c.get("hud_slot", c["trough"]))
    outline = c.get("seg_track_border", c["border"])
    img = card.cached_photo(
        "switcher-pill", pill_w, pill_h, (fill, outline),
        lambda: pill_photo(pill_w, pill_h, fill=fill, outline=outline, background=None, master=card),
    )
    card._pill_images.append(img)
    card.create_image(x1, y1, image=img, anchor="nw")

    div_col = c.get("seam", c.get("border_subtle", c["border"]))
    div_top = y1 + 4 * s
    div_bot = y1 + pill_h - 4 * s
    card.create_line(x1 + arrow_w, div_top, x1 + arrow_w, div_bot, fill=div_col, width=1)
    card.create_line(right_x - arrow_w, div_top, right_x - arrow_w, div_bot, fill=div_col, width=1)

    nav_hover = getattr(card, "_plan_nav_hovered", 0)
    if nav_hover in (-1, 1):
        dw = max(10, round(arrow_w - 2 * s))
        dh = max(10, round(pill_h - 4 * s))
        disc_fill = c.get("seg_hover", c["hover"])
        disc_img = card.cached_photo(
            "switcher-disc", dw, dh, disc_fill,
            lambda: pill_photo(dw, dh, fill=disc_fill, outline=None, background=None, master=card),
        )
        card._pill_images.append(disc_img)
        disc_cx = (x1 + arrow_w / 2.0) if nav_hover == -1 else (right_x - arrow_w / 2.0)
        card.create_image(disc_cx, header_y, image=disc_img, anchor="center")

    rest_arrow_fg = c.get("text_secondary", c["muted"])
    prev_fg = c["accent"] if nav_hover == -1 else rest_arrow_fg
    next_fg = c["accent"] if nav_hover == 1 else rest_arrow_fg
    draw_canvas_text(card, card._pill_images, x1 + arrow_w / 2.0, header_y - 0.5 * s, text="‹", font=font, fill=prev_fg, anchor="center")
    draw_canvas_text(card, card._pill_images, x1 + arrow_w + count_w / 2.0, header_y, text=counter, font=font, fill=c["text"], anchor="center")
    draw_canvas_text(
        card, card._pill_images,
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
        tint = c.get(f"status_{key}_tint", c["trough"])
        pill_outline = c.get("border_subtle", c["border"]) if key == "muted" else None
        img = card.cached_photo(
            "pill", pw, ph, (tint, pill_outline),
            lambda: pill_photo(pw, ph, fill=tint, outline=pill_outline, background=None, master=card),
        )
        card._pill_images.append(img)
        card.create_image(px, cy - ph / 2.0, image=img, anchor="nw")
        draw_canvas_text(
            card, card._pill_images, px + pw / 2.0, cy, text=pill_text, font=font, fill=c.get(f"status_{key}_text", c["muted"]), anchor="center",
        )
        return px - 6 * s

    cursor = row_right
    num_font = getattr(card, "_stacked_num_font", font)
    ph = max(17, round(20 * s))
    bar_h = max(2, round(2.5 * s))
    gap = round(4 * s)
    threshold = float(item.alert_threshold_percent)
    for reading in reversed(display.readings[:3]):
        label = f"{window_label(reading)} {reading.value}"
        pw = max(round(44 * s), round(num_font.measure(label) + 12 * s))
        if row_right - (cursor - pw) > max_w and cursor < row_right:
            break
        px = cursor - pw
        remaining = display_remaining(reading.window)
        headroom = headroom_for_reading(reading, threshold)
        start_c, end_c = headroom_palette(c, headroom)
        if reading.tone == "error":
            tint, fg = c.get("status_error_tint", c["warning_surface"]), c.get("status_error_text", c["error"])
            pill_outline = None
        elif reading.tone == "warning":
            tint, fg = c.get("status_warning_tint", c["warning_surface"]), c.get("status_warning_text", c["warning"])
            pill_outline = None
        else:
            tint, fg = mix_color(c["card"], c.get("well_inset", c["surface"]), 0.35), c["text"]
            pill_outline = c.get("border_subtle", c["border"])
        rad = round(6 * s)
        img = card.cached_photo(
            "stacked-pill", pw, ph, (tint, pill_outline, rad),
            lambda pw=pw, tint=tint, pill_outline=pill_outline, rad=rad: pill_photo(
                pw, ph, fill=tint, outline=pill_outline, background=None, radius=rad, master=card
            ),
        )
        card._pill_images.append(img)
        card.create_image(px, cy - ph / 2.0, image=img, anchor="nw")
        draw_canvas_text(card, card._pill_images, px + pw / 2.0, cy - 1.5 * s, text=label, font=num_font, fill=fg, anchor="center")
        mini_w = max(8, round(pw - 10 * s))
        q_rem = round(remaining, 1)
        depleted_trough = c.get("depleted_trough")
        thresh_col = headroom_threshold_color(c, remaining, threshold)
        bar_img = card.cached_photo(
            "mini-bar", mini_w, bar_h, (q_rem, c["trough"], start_c, end_c, depleted_trough, thresh_col),
            lambda mini_w=mini_w, q_rem=q_rem, start_c=start_c, end_c=end_c, dt=depleted_trough, tc=thresh_col: ImageTk.PhotoImage(
                progress_bar_image(
                    mini_w, bar_h, q_rem, c["trough"], start_c, end_c,
                    threshold=None, show_ticks=False, show_tip=False,
                    depleted_trough=dt,
                    threshold_color=tc,
                ),
                master=card,
            ),
        )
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
    count_fill = c.get("status_info_tint", c["info_surface"])
    count_img = card.cached_photo(
        "pill", cw, ch, count_fill,
        lambda: pill_photo(cw, ch, fill=count_fill, background=None, master=card),
    )
    card._pill_images.append(count_img)
    card.create_image(cx1, header_y - ch / 2.0, image=count_img, anchor="nw")
    draw_canvas_text(
        card, card._pill_images,
        cx1 + cw / 2.0, header_y, text=count_text, font=caption_font,
        fill=c.get("status_info_text", c["accent"]), anchor="center",
    )
    right_edge = cx1 - 6 * s
    title = card._fit_title("全部套餐", right_edge - 6 * s - inset, title_font)
    draw_canvas_text(card, card._pill_images, inset, header_y, text=title, font=title_font, fill=c["text"], anchor="w")

    if show_agent_strip:
        draw_agent_strip(card, width, height, inset, show_updated=show_updated)
    if show_updated and card.display.updated:
        footer_y = min(height - 12 * s, height - caption_font.metrics("linespace") / 2.0 - 2.0)
        draw_canvas_text(card, card._pill_images, inset, footer_y, text=card.display.updated, font=caption_font, fill=c["muted"], anchor="w")

    rows = multi_plan_summary_rows(multi_state, now=now)
    n_total = len(multi_state.items)
    if n_total <= STACKED_MAX_VISIBLE:
        start = 0
    else:
        active_idx = next((i for i, r in enumerate(rows) if r.is_active), 0)
        start = max(0, min(n_total - STACKED_MAX_VISIBLE, active_idx - STACKED_MAX_VISIBLE // 2))
    visible_items = multi_state.items[start : start + STACKED_MAX_VISIBLE]
    visible_rows = rows[start : start + STACKED_MAX_VISIBLE]
    row_titles = disambiguate_titles(
        [plan_short_label(it) for it in visible_items],
        [it.target_id or it.region for it in visible_items],
    )
    extra = max(0, n_total - STACKED_MAX_VISIBLE)

    margin = 14 * s
    row_top = 34 * s
    bottom_reserve = (22 * s if show_updated else 10 * s) + (24 * s if show_agent_strip else 0) + (16 * s if extra > 0 else 0)
    avail_h = max(32 * s, height - row_top - bottom_reserve)
    gap = STACKED_ROW_GAP * s
    n = max(1, len(visible_items))
    row_h = max(26 * s, min(42 * s, (avail_h - (n - 1) * gap) / n))
    dot_d = max(6, round(6 * s))
    icon_sz = max(11, round(13 * s))
    dark = is_dark_colors(c)

    card._plan_row_rects = []
    hovered_row = getattr(card, "_plan_row_hovered", None)
    y = row_top
    for item, summary, raw_title in zip(visible_items, visible_rows, row_titles):
        x1, x2 = margin, width - margin
        y2 = y + row_h
        active_slot = summary.is_active or (hovered_row == item.target_id)
        card._draw_bento_slot(x1, y, x2, y2, active=active_slot)
        card._plan_row_rects.append(((x1, y, x2, y2), item.target_id))

        cy = y + row_h / 2.0
        tone_key = summary.tone if summary.tone in ("ok", "warning", "error", "info") else "muted"
        dot_col = c.get(f"status_{tone_key}_dot", c["muted"])
        dot_img = card.cached_photo(
            "dot", dot_d, dot_d, dot_col,
            lambda dot_col=dot_col: ImageTk.PhotoImage(dot_image(dot_d, dot_col), master=card),
        )
        card._pill_images.append(dot_img)
        card.create_image(x1 + 10 * s, cy, image=dot_img, anchor="center")

        pills_left = _draw_stacked_row_pills(
            card, item, x2 - 8 * s, cy, max(48 * s, (x2 - x1) * 0.56), compact_font, now,
        )
        icon_adv = draw_canvas_brand_icon(
            card, card._pill_images, x1 + 18 * s, cy,
            provider_brand_icon(item.provider), icon_sz, dark=dark, gap=4.0 * s,
        )
        name_x = x1 + 18 * s + icon_adv
        row_font = title_font if summary.is_active else caption_font
        label_str = f"{raw_title} · 缓存" if (item.status == "stale" or item.snapshot_from_cache) else raw_title
        name_text = card._fit_title(label_str, max(24.0, pills_left - name_x), row_font)
        draw_canvas_text(
            card, card._pill_images,
            name_x, cy, text=name_text, font=row_font,
            fill=c["text"], anchor="w",
        )
        y = y2 + gap

    if extra > 0:
        draw_canvas_text(
            card, card._pill_images,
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
    img = card.cached_photo(
        "pill", pill_w, pill_h, tint,
        lambda: pill_photo(pill_w, pill_h, fill=tint, background=None, master=card),
    )
    card._pill_images.append(img)
    card.create_image(x1, y1, image=img, anchor="nw")
    d = max(5, round(6 * s))
    dot_img = card.cached_photo(
        "dot", d, d, dot,
        lambda: ImageTk.PhotoImage(dot_image(d, dot), master=card),
    )
    card._pill_images.append(dot_img)
    card.create_image(x1 + 10 * s, header_y, image=dot_img, anchor="center")
    draw_canvas_text(card, card._pill_images, x1 + 17 * s, header_y, text=text, font=font, fill=fg, anchor="w")
    return x1 - 6 * s


def draw_mode_pill(card: Any, right_x: float, header_y: float) -> float:
    card._mode_rects.clear()
    if not card.metered_state.accounts:
        return right_x
    c, s = card.colors, card.scale
    font = card.ring_caption_font if card.quota_style == "ring" else card.label_font
    active_font = getattr(
        card,
        "_ring_caption_bold_font" if card.quota_style == "ring" else "_label_bold_font",
        font,
    )
    raw_w = card.winfo_width() if callable(getattr(card, "winfo_width", None)) else 0
    if raw_w <= 1 and callable(getattr(card, "winfo_reqwidth", None)):
        raw_w = card.winfo_reqwidth()
    pill_w = round((64 if (1 < raw_w <= round(336 * s)) else 74) * s)
    pill_h = round(20 * s)
    x1, y1 = right_x - pill_w, header_y - pill_h / 2
    track_fill = c.get("seg_track", c["trough"])
    track_border = c.get("seg_track_border", c.get("border_subtle", c["border"]))
    trough_img = card.cached_photo(
        "pill", pill_w, pill_h, (track_fill, track_border),
        lambda: pill_photo(pill_w, pill_h, fill=track_fill, outline=track_border, background=None, master=card),
    )
    card._pill_images.append(trough_img)
    card.create_image(x1, y1, image=trough_img, anchor="nw")
    pad = round(2 * s)
    half = (pill_w - 2 * pad) / 2
    thumb_t = card._mode_thumb_t if card._mode_anim.is_running else (1.0 if card.view_mode == "metered" else 0.0)
    seg_w, seg_h = max(6, round(half)), max(6, pill_h - 2 * pad)
    if card._mode_pressed is not None and card._mode_pressed != card.view_mode:
        p_idx = 0 if card._mode_pressed == "plan" else 1
        p_fill = mix_color(track_fill, c["pressed"], 0.65)
        press_img = card.cached_photo(
            "pill", seg_w, seg_h, p_fill,
            lambda: pill_photo(seg_w, seg_h, fill=p_fill, outline=None, background=None, master=card),
        )
        card._pill_images.append(press_img)
        card.create_image(x1 + pad + p_idx * half, y1 + pad, image=press_img, anchor="nw")
    elif card._mode_hovered is not None and card._mode_hovered != card.view_mode:
        h_idx = 0 if card._mode_hovered == "plan" else 1
        h_fill = mix_color(track_fill, c.get("seg_hover", c["hover"]), 0.70)
        hov_img = card.cached_photo(
            "pill", seg_w, seg_h, h_fill,
            lambda: pill_photo(seg_w, seg_h, fill=h_fill, outline=None, background=None, master=card),
        )
        card._pill_images.append(hov_img)
        card.create_image(x1 + pad + h_idx * half, y1 + pad, image=hov_img, anchor="nw")
    thumb_base = c.get("seg_thumb", c["card"])
    thumb_fill = mix_color(thumb_base, c["pressed"], 0.45) if card._mode_pressed == card.view_mode else thumb_base
    thumb_border = c.get("seg_thumb_border", c.get("border_subtle", c["border"]))
    thumb_img = card.cached_photo(
        "pill", seg_w, seg_h, (thumb_fill, thumb_border),
        lambda: pill_photo(seg_w, seg_h, fill=thumb_fill, outline=thumb_border, background=None, master=card),
    )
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
        seg_font = active_font if mode == card.view_mode else font
        draw_canvas_text(card, card._pill_images, (sx1 + sx2) / 2, ty, text=text, font=seg_font, fill=fg, anchor="center")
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


def stacked_layout_key(obj: Any) -> tuple[str, int, bool] | None:
    """Return ``('plan' | 'metered', count, show_agents)`` for active stacked layout, else None."""
    show_agents = bool(getattr(getattr(obj, "card", obj), "has_agent_strip", False))
    if is_stacked_metered_mode(obj):
        metered = getattr(obj, "metered_state", None)
        if metered is None:
            metered = getattr(obj, "_metered_state", None)
        return ("metered", len(enabled_metered_accounts(metered)), show_agents)
    if is_stacked_multi_mode(obj):
        multi = getattr(obj, "multi_state", None)
        if multi is None:
            multi = getattr(obj, "_multi_state", None)
        return ("plan", len(multi.items) if multi is not None else 0, show_agents)
    return None


def widget_min_size(widget: Any, *, bar_min_height: int = 124) -> tuple[int, int]:
    """Return ``(min_width, min_height)`` for ``DesktopWidget`` across all card modes."""
    show_agents = getattr(widget.card, "has_agent_strip", False)
    if is_stacked_metered_mode(widget):
        return (
            CARD_MIN_WIDTH,
            stacked_metered_card_min_height(
                getattr(widget, "_metered_state", None), show_agent_strip=show_agents,
            ),
        )
    if is_stacked_multi_mode(widget):
        return (
            CARD_MIN_WIDTH,
            stacked_card_min_height(
                getattr(widget, "_multi_state", None), show_agent_strip=show_agents,
            ),
        )
    return (
        CARD_MIN_WIDTH,
        RING_CARD_MIN_HEIGHT if widget.card.quota_style == "ring" else bar_min_height,
    )


def card_is_refreshing(obj: Any) -> bool:
    """True when the active card surface (plan, stacked multi-plan, or metered) is refreshing."""
    view_mode = getattr(obj, "view_mode", None) or getattr(obj, "_view_mode", "plan")
    if view_mode == "metered":
        metered = getattr(obj, "metered_state", None)
        if metered is None:
            metered = getattr(obj, "_metered_state", None)
        return bool(metered is not None and metered.is_refreshing)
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
    scale = dpi_scale(widget.window)
    target_w = max(width, round(min_w * scale))
    target_h = round(min_h * scale)
    geom = getattr(widget, "geometry", None)
    geom_initialized = bool(getattr(geom, "initialized", True))
    was_stacked = bool(getattr(widget, "_in_stacked_layout", False))
    prev_key = getattr(widget, "_stacked_layout_key", None)
    next_key = stacked_layout_key(widget)
    now_stacked = next_key is not None
    desired_h: int | None = None
    if now_stacked and not was_stacked:
        if height > 1:
            widget._single_card_height = height
        elif geom is not None and getattr(geom, "size", None):
            widget._single_card_height = round(geom.size[1] * scale)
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
    elif now_stacked and prev_key != next_key and height != target_h:
        desired_h = target_h
    elif height < target_h:
        desired_h = target_h
    widget._stacked_layout_key = next_key
    if not geom_initialized:
        if geom is not None:
            geom.suspend_save = now_stacked
        return
    resized = desired_h is not None or target_w != width
    if resized:
        final_w = target_w
        final_h = desired_h if desired_h is not None else height
        if widget.window.winfo_viewable():
            x, y = widget.window.winfo_x(), widget.window.winfo_y()
        elif widget._preferences.x is not None and widget._preferences.y is not None:
            x, y = widget._preferences.x, widget._preferences.y
        else:
            x, y = widget._default_position()
        _, top, _, bottom = widget._work_area(x, y, final_w, height)
        new_h = min(final_h, bottom - top)
        x, y = widget._clamp_position(x, y, final_w, new_h)
        if geom is not None:
            geom.suspend_save = True
        widget._size = (final_w, new_h)
        widget.window.geometry(f"{final_w}x{new_h}+{x}+{y}")
        if callable(getattr(widget.window, "winfo_viewable", None)) and widget.window.winfo_viewable():
            if callable(getattr(widget.window, "update_idletasks", None)):
                widget.window.update_idletasks()
        if geom is not None and getattr(geom, "pending", None):
            try:
                widget.window.after_cancel(geom.pending)
            except tk.TclError:
                pass
            geom.pending = None
        sync_region = getattr(widget, "_sync_rounded_region", None)
        if callable(sync_region):
            sync_region(final_w, new_h)
        else:
            set_rounded_region(widget.window, round(16 * scale), width=final_w, height=new_h, redraw=True)
    if geom is not None:
        if now_stacked or not resized:
            geom.suspend_save = now_stacked
        elif callable(getattr(widget.window, "after_idle", None)):
            def _release_suspend() -> None:
                if not getattr(widget, "_closed", False):
                    geom.suspend_save = bool(getattr(widget, "_in_stacked_layout", False))
            widget.window.after_idle(_release_suspend)
        else:
            geom.suspend_save = False
