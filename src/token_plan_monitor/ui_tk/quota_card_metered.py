"""Multi-account stacked metered Canvas rendering and height helpers for QuotaCard."""
from __future__ import annotations

import tkinter.font as tkfont
from typing import Any

from PIL import ImageTk

from ..core.brand_icons import metered_account_brand_icon
from ..metered.presentation import (
    METERED_CARD_MAX_VISIBLE,
    MeteredCardAccountRow,
    MeteredCardViewModel,
    enabled_metered_accounts,
    has_multiple_metered_accounts,
)
from .aa_text import draw_canvas_text
from .brand_icons import draw_canvas_brand_icon, draw_canvas_generic_network_icon, is_dark_colors
from .resize_coordinator import get_resize_coordinator, is_live_resizing
from .tk_icons import dot_image
from .tk_surfaces import mix_color, pill_photo, progress_bar_image

METERED_STACKED_MAX_VISIBLE = METERED_CARD_MAX_VISIBLE
METERED_SUMMARY_H = 22
METERED_SUMMARY_GAP = 6
METERED_ROW_HEIGHT = 34
METERED_ROW_GAP = 6


def is_stacked_metered_mode(obj: Any) -> bool:
    """True when a desktop widget or QuotaCard is rendering stacked multi-account metered rows."""
    view_mode = getattr(obj, "view_mode", None) or getattr(obj, "_view_mode", "plan")
    if view_mode != "metered":
        return False
    mode = getattr(obj, "card_metered_mode", None) or getattr(obj, "_card_metered_mode", "stacked")
    if mode != "stacked":
        return False
    metered = getattr(obj, "metered_state", None)
    if metered is None:
        metered = getattr(obj, "_metered_state", None)
    return has_multiple_metered_accounts(metered)


def stacked_metered_card_min_height(
    metered_state: Any,
    *,
    show_agent_strip: bool = False,
    show_updated: bool = True,
) -> int:
    """Return logical minimum height for the desktop card in stacked multi-account metered mode."""
    count = len(enabled_metered_accounts(metered_state))
    visible = max(1, min(METERED_STACKED_MAX_VISIBLE, count))
    extra_caption = 16 if count > METERED_STACKED_MAX_VISIBLE else 0
    header_and_summary = 33 + METERED_SUMMARY_H + METERED_SUMMARY_GAP
    rows_h = visible * METERED_ROW_HEIGHT + max(0, visible - 1) * METERED_ROW_GAP + extra_caption
    footer = (22 if show_updated else 10) + (24 if show_agent_strip else 0)
    return max(124, header_and_summary + rows_h + footer + 8)


def _row_pill_colors(row: MeteredCardAccountRow, c: dict[str, str] | Any) -> tuple[str, str]:
    tone = row.primary_tone
    if tone in ("error", "warning", "ok", "info"):
        tint = c.get(f"status_{tone}_tint", c["trough"])
        fg = c.get(f"status_{tone}_text", c.get(tone, c["text"]))
        return tint, fg
    return mix_color(c["card"], c.get("well_inset", c["surface"]), 0.35), c["text"]


def _draw_header_dot(card: Any, right_edge: float, header_y: float, tone: str) -> float:
    c, s = card.colors, card.scale
    dot_x = right_edge - 3 * s
    tone_map = {"ok": "success", "warning": "warning", "error": "error", "info": "accent", "neutral": "muted"}
    colour = c.get(tone_map.get(tone, "muted"), c["muted"])
    d = max(5, round(6 * s))
    dot_img = card.cached_photo(
        "dot", d, d, colour,
        lambda: ImageTk.PhotoImage(dot_image(d, colour), master=card),
    )
    card._pill_images.append(dot_img)
    card.create_image(dot_x, header_y, image=dot_img, anchor="center")
    return dot_x - 8 * s


def _draw_count_pill(card: Any, right_edge: float, header_y: float, count: int, font: tkfont.Font) -> float:
    c, s = card.colors, card.scale
    count_text = f"{count} 个"
    cw = max(round(30 * s), round(font.measure(count_text) + 12 * s))
    ch = round(18 * s)
    cx1 = right_edge - cw
    count_fill = c.get("status_info_tint", c["info_surface"])
    if is_live_resizing(card):
        card.create_rectangle(cx1, header_y - ch / 2.0, cx1 + cw, header_y + ch / 2.0, fill=count_fill, outline="")
    else:
        count_img = card.cached_photo(
            "pill", cw, ch, count_fill,
            lambda: pill_photo(cw, ch, fill=count_fill, background=None, master=card),
        )
        card._pill_images.append(count_img)
        card.create_image(cx1, header_y - ch / 2.0, image=count_img, anchor="nw")
    draw_canvas_text(
        card, card._pill_images,
        cx1 + cw / 2.0, header_y, text=count_text, font=font,
        fill=c.get("status_info_text", c["accent"]), anchor="center",
    )
    return cx1 - 6 * s


def draw_stacked_metered(
    card: Any,
    width: float,
    height: float,
    inset: float,
    header_y: float,
    vm: MeteredCardViewModel,
) -> None:
    """Draw summary strip + multi-account balance Bento rows on QuotaCard."""
    c, s = card.colors, card.scale
    use_rings = card.quota_style == "ring"
    title_font = card.ring_title_font if use_rings else card.title_font
    caption_font = card.ring_caption_font if use_rings else card.label_font
    compact_font = card._compact_label_font

    right_edge = width - inset
    right_edge = card._draw_refresh_button(right_edge, header_y)
    min_title_span = 64 * s + 8 * s
    if vm.status_badge != "按量正常":
        est_badge_w = max(36 * s, caption_font.measure(vm.status_badge) + 28 * s)
        if right_edge - est_badge_w - inset >= min_title_span:
            right_edge = card._draw_status_badge(right_edge, header_y, vm.status_badge, vm.status_tone, caption_font)
        else:
            right_edge = _draw_header_dot(card, right_edge, header_y, vm.status_tone)
    if right_edge - inset > min_title_span:
        right_edge = card._draw_mode_pill(right_edge, header_y)
    if vm.status_badge == "按量正常" and right_edge - inset > min_title_span + 36 * s:
        right_edge = _draw_count_pill(card, right_edge, header_y, len(vm.account_rows), caption_font)
    title = card._fit_title(vm.title, right_edge - 8 * s - inset, title_font)
    draw_canvas_text(card, card._pill_images, inset, header_y, text=title, font=title_font, fill=c["text"], anchor="w")

    if card.has_agent_strip:
        card._draw_agent_strip(width, height, inset, show_updated=True)
    footer_y = min(height - 12 * s, height - caption_font.metrics("linespace") / 2.0 - 2.0)
    draw_canvas_text(card, card._pill_images, inset, footer_y, text=vm.updated_text, font=caption_font, fill=c["muted"], anchor="w")
    if vm.live_rate_pill:
        draw_canvas_text(
            card, card._pill_images,
            width - inset, footer_y, text=vm.live_rate_pill,
            font=caption_font, fill=c["metered_official"], anchor="e",
        )

    card._progress_images = []
    card._metered_row_rects = []
    margin = 14 * s
    sum_top = 33 * s
    sum_h = round(METERED_SUMMARY_H * s)
    sum_w = max(16, round(width - 2 * margin))
    sum_rad = round(8 * s)
    sum_fill = c.get("well_inset", c.get("hud_slot", c["card"]))
    sum_outline = c.get("border_subtle", c["border"])
    resizing = is_live_resizing(card)
    if resizing:
        card.create_rectangle(margin, sum_top, margin + sum_w, sum_top + sum_h, fill=sum_fill, outline=sum_outline, width=1)
        if (coord := get_resize_coordinator(card, create=False)) is not None:
            coord.schedule_stage_b(("qcard", id(card)), card.draw)
    else:
        sum_img = card.cached_photo(
            "metered-summary", sum_w, sum_h, (sum_fill, sum_outline, sum_rad),
            lambda: pill_photo(sum_w, sum_h, fill=sum_fill, outline=sum_outline, background=None, radius=sum_rad, master=card),
        )
        card._slot_images.append(sum_img)
        card.create_image(margin, sum_top, image=sum_img, anchor="nw")

    sum_cy = sum_top + sum_h / 2.0
    sum_left = margin + 9 * s
    sum_right = width - margin - 9 * s
    meta_w = 0.0
    if vm.summary_meta:
        cand_w = compact_font.measure(vm.summary_meta)
        if sum_right - sum_left - cand_w >= 110 * s:
            meta_col = c["warning"] if vm.summary_meta_tone == "warning" else c["muted"]
            draw_canvas_text(card, card._pill_images, sum_right, sum_cy, text=vm.summary_meta, font=compact_font, fill=meta_col, anchor="e")
            meta_w = cand_w + 8 * s
    sum_text = card._fit_title(vm.summary_strip, max(32.0, sum_right - sum_left - meta_w), compact_font)
    draw_canvas_text(card, card._pill_images, sum_left, sum_cy, text=sum_text, font=compact_font, fill=c["text"], anchor="w")

    rows = vm.account_rows
    visible = rows[:METERED_STACKED_MAX_VISIBLE]
    extra = max(0, len(rows) - METERED_STACKED_MAX_VISIBLE)
    row_top = sum_top + sum_h + METERED_SUMMARY_GAP * s
    bottom_reserve = (22 * s) + (24 * s if card.has_agent_strip else 0) + (16 * s if extra > 0 else 0)
    avail_h = max(32 * s, height - row_top - bottom_reserve)
    gap = METERED_ROW_GAP * s
    n = max(1, len(visible))
    row_h = max(26 * s, min(40 * s, (avail_h - (n - 1) * gap) / n))
    dot_d = max(6, round(6 * s))
    icon_sz = max(11, round(13 * s))
    dark = is_dark_colors(c)
    hovered_row = getattr(card, "_metered_row_hovered", None)
    y = row_top
    for row in visible:
        x1, x2 = margin, width - margin
        y2 = y + row_h
        card._draw_bento_slot(x1, y, x2, y2, active=(hovered_row == row.account_id))
        card._metered_row_rects.append(((x1, y, x2, y2), row.account_id))
        cy = y + row_h / 2.0

        dot_key = row.dot_tone if row.dot_tone in ("ok", "warning", "error", "info") else "muted"
        dot_col = c.get(f"status_{dot_key}_dot", c["muted"])
        dot_img = card.cached_photo(
            "dot", dot_d, dot_d, dot_col,
            lambda dot_col=dot_col: ImageTk.PhotoImage(dot_image(dot_d, dot_col), master=card),
        )
        card._pill_images.append(dot_img)
        card.create_image(x1 + 10 * s, cy, image=dot_img, anchor="center")

        num_font = getattr(card, "_stacked_num_font", compact_font)
        max_val_w = max(56 * s, (x2 - x1) * 0.48)
        val_txt = card._fit_title(row.primary_value, max_val_w - 14 * s, num_font)
        pw = max(round(46 * s), round(num_font.measure(val_txt) + 14 * s))
        ph = max(17, round(20 * s))
        px = x2 - 8 * s - pw
        tint, fg = _row_pill_colors(row, c)
        pill_outline = None if row.primary_tone in ("error", "warning", "ok", "info") else c.get("border_subtle", c["border"])
        rad = round(6 * s)
        if resizing:
            card.create_rectangle(px, cy - ph / 2.0, px + pw, cy + ph / 2.0, fill=tint, outline=pill_outline or "", width=1 if pill_outline else 0)
        else:
            p_img = card.cached_photo(
                "metered-row-pill", pw, ph, (tint, pill_outline, rad),
                lambda pw=pw, ph=ph, tint=tint, pill_outline=pill_outline, rad=rad: pill_photo(
                    pw, ph, fill=tint, outline=pill_outline, background=None, radius=rad, master=card
                ),
            )
            card._pill_images.append(p_img)
            card.create_image(px, cy - ph / 2.0, image=p_img, anchor="nw")
        text_y = cy - 1.5 * s if row.budget_ratio is not None else cy
        draw_canvas_text(card, card._pill_images, px + pw / 2.0, text_y, text=val_txt, font=num_font, fill=fg, anchor="center")

        if row.budget_ratio is not None:
            bar_h = max(2, round(2.5 * s))
            mini_w = max(8, round(pw - 10 * s))
            q_pct = round(max(0.0, min(100.0, row.budget_ratio * 100.0)), 1)
            end_col = c["warning"] if row.budget_ratio >= 0.8 else c["accent"]
            start_col = c["metered_official"] if row.budget_ratio < 0.8 else end_col
            if resizing:
                bx, by = px + 5 * s, cy + ph / 2.0 - bar_h - 1.5 * s
                card.create_rectangle(bx, by, bx + mini_w, by + bar_h, fill=c["trough"], outline="")
                fw = mini_w * (q_pct / 100.0)
                if fw > 0.5:
                    card.create_rectangle(bx, by, bx + fw, by + bar_h, fill=end_col, outline="")
            else:
                bar_img = card.cached_photo(
                    "metered-mini-bar", mini_w, bar_h, (q_pct, c["trough"], start_col, end_col),
                    lambda mini_w=mini_w, bar_h=bar_h, q_pct=q_pct, sc=start_col, ec=end_col: ImageTk.PhotoImage(
                        progress_bar_image(
                            mini_w, bar_h, q_pct, c["trough"], sc, ec,
                            threshold=None, show_ticks=False, show_tip=False,
                        ),
                        master=card,
                    ),
                )
                card._progress_images.append(bar_img)
                card.create_image(px + 5 * s, cy + ph / 2.0 - bar_h - 1.5 * s, image=bar_img, anchor="nw")

        row_icon = metered_account_brand_icon(row.provider, row.account_id)
        if row_icon is not None:
            icon_adv = draw_canvas_brand_icon(
                card, card._pill_images, x1 + 18 * s, cy, row_icon, icon_sz, dark=dark, gap=4.0 * s,
            )
        elif row.provider == "openai_compatible":
            icon_adv = draw_canvas_generic_network_icon(
                card, card._pill_images, x1 + 18 * s, cy, icon_sz, colors=c, gap=4.0 * s,
            )
        else:
            icon_adv = 0.0
        name_x = x1 + 18 * s + icon_adv
        left_bound = px - 6 * s
        if row.secondary_text:
            sec_w = compact_font.measure(row.secondary_text)
            if left_bound - sec_w - 6 * s - name_x >= 72 * s:
                draw_canvas_text(
                    card, card._pill_images,
                    left_bound, cy, text=row.secondary_text,
                    font=compact_font, fill=c["muted"], anchor="e",
                )
                left_bound -= sec_w + 6 * s

        name_txt = card._fit_title(row.label, max(24.0, left_bound - name_x), caption_font)
        draw_canvas_text(card, card._pill_images, name_x, cy, text=name_txt, font=caption_font, fill=c["text"], anchor="w")
        y = y2 + gap

    if extra > 0:
        draw_canvas_text(
            card, card._pill_images,
            margin + 2 * s, y + 5 * s, text=f"另有 {extra} 个按量账号",
            font=compact_font, fill=c["muted"], anchor="w",
        )
