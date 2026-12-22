"""Agent strip, status badge, and mode-pill chrome drawing helpers for Windows QuotaCard."""
from __future__ import annotations

import tkinter.font as tkfont
from typing import Any

from PIL import ImageTk

from ..agent.presentation import AgentChip, adaptive_card_chip_limit, agent_chips
from ..core.brand_icons import agent_brand_icon
from .aa_text import draw_canvas_text
from .brand_icons import draw_canvas_brand_icon, is_dark_colors
from .tk_icons import dot_image, phase_icon_image, subagent_branch_image
from .tk_surfaces import mix_color, pill_photo


def _chip_colors(chip: AgentChip, c: dict[str, str] | Any) -> tuple[str, str]:
    """Return ``(dot_color, bg_color)`` for a compact agent chip."""
    if chip.tone_role == "warning" or chip.phase == "waiting_approval":
        return c["warning"], c["warning_surface"]
    if chip.tone_role == "ok" or chip.phase == "completed":
        return c["success"], c.get("status_ok_tint", c["info_surface"])
    if chip.tone_role == "waiting" or chip.phase == "waiting":
        return c.get("status_waiting_dot", c["muted"]), c.get("status_waiting_tint", c["trough"])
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
    max_vis = adaptive_card_chip_limit((width - 2.0 * inset) / max(0.5, float(s)))
    chips, overflow = agent_chips(card.agent_snapshot, max_visible=max_vis, include_idle=False)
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

        if chip.phase in ("waiting_approval", "completed", "waiting"):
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

        chip_fg = c.get("status_waiting_text", c["text"]) if chip.phase == "waiting" else c["text"]
        draw_canvas_text(card, card._pill_images, tx, cy, text=text, font=font, fill=chip_fg, anchor="w")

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
