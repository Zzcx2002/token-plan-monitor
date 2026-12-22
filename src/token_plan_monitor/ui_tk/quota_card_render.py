"""Metered, bar, and ring Canvas rendering helpers for QuotaCard."""
from __future__ import annotations

from typing import Any

from PIL import ImageTk

from ..core.appearance import (
    CARD_BAR_HEIGHT,
    headroom_palette,
    headroom_threshold_color,
)
from ..core.brand_icons import metered_account_brand_icon
from ..core.presentation import (
    display_remaining,
    headroom_for_reading,
    window_label,
)
from ..metered.presentation import metered_card_view_model
from .aa_text import draw_canvas_text
from .brand_icons import draw_canvas_generic_network_icon, draw_card_header_brand_icon
from .quota_card_metered import draw_stacked_metered, is_stacked_metered_mode
from .resize_coordinator import get_resize_coordinator, is_live_resizing
from .tk_icons import dot_image
from .tk_surfaces import progress_bar_image, quota_ring_image


def draw_card_metered(
    card: Any,
    width: float,
    height: float,
    inset: float,
    header_y: float,
) -> None:
    """Render the metered-usage bento columns onto ``card``."""
    c, s = card.colors, card.scale
    vm = metered_card_view_model(card.metered_state)
    if is_stacked_metered_mode(card):
        draw_stacked_metered(card, width, height, inset, header_y, vm)
        return
    use_rings = card.quota_style == "ring"
    title_font = card.ring_title_font if use_rings else card.title_font
    caption_font = card.ring_caption_font if use_rings else card.label_font
    right_edge = width - inset
    right_edge = card._draw_refresh_button(right_edge, header_y)
    min_title_span = 64 * s + 8 * s
    if vm.status_badge != "按量正常":
        est_badge_w = max(36 * s, caption_font.measure(vm.status_badge) + 28 * s)
        if right_edge - est_badge_w - inset >= min_title_span:
            right_edge = card._draw_status_badge(right_edge, header_y, vm.status_badge, vm.status_tone, caption_font)
        else:
            dot_x = right_edge - 3 * s
            tone_map = {"ok": "success", "warning": "warning", "error": "error", "info": "accent", "neutral": "muted"}
            colour = c.get(tone_map.get(vm.status_tone, "muted"), c["muted"])
            d = max(5, round(6 * s))
            dot_img = card.cached_photo(
                "dot", d, d, colour,
                lambda: ImageTk.PhotoImage(dot_image(d, colour), master=card),
            )
            card._pill_images.append(dot_img)
            card.create_image(dot_x, header_y, image=dot_img, anchor="center")
            right_edge = dot_x - 8 * s
    elif card._refresh_reveal_factor() <= 0.01:
        dot_x = right_edge - 3 * s
        tone_map = {"ok": "success", "warning": "warning", "error": "error", "info": "accent", "neutral": "muted"}
        colour = c.get(tone_map.get(vm.status_tone, "muted"), c["muted"])
        d = max(5, round(6 * s))
        dot_img = card.cached_photo(
            "dot", d, d, colour,
            lambda: ImageTk.PhotoImage(dot_image(d, colour), master=card),
        )
        card._pill_images.append(dot_img)
        card.create_image(dot_x, header_y, image=dot_img, anchor="center")
        right_edge = dot_x - 8 * s
    if right_edge - inset > min_title_span:
        right_edge = card._draw_mode_pill(right_edge, header_y)
    single_acct = vm.account_rows[0] if len(vm.account_rows) == 1 else None
    icon_id = metered_account_brand_icon(single_acct.provider, single_acct.account_id) if single_acct is not None else None
    avail_hdr_w = right_edge - 8 * s - inset
    if icon_id is not None:
        title_x = inset + draw_card_header_brand_icon(card, inset, header_y, icon_id, avail_w=avail_hdr_w)
    elif single_acct is not None and single_acct.provider == "openai_compatible" and avail_hdr_w >= 48.0 * s:
        title_x = inset + draw_canvas_generic_network_icon(
            card, card._pill_images, inset, header_y, max(12, round(15 * s)), colors=c, gap=5.0 * s,
        )
    else:
        title_x = inset
    title = card._fit_title(vm.title, right_edge - 8 * s - title_x, title_font)
    draw_canvas_text(card, card._pill_images, title_x, header_y, text=title, font=title_font, fill=c["text"], anchor="w")

    if card.has_agent_strip:
        card._draw_agent_strip(width, height, inset, show_updated=True)
    footer_y = min(height - 12 * s, height - caption_font.metrics("linespace") / 2.0 - 2.0)
    draw_canvas_text(card, card._pill_images, inset, footer_y, text=vm.updated_text, font=caption_font, fill=c["muted"], anchor="w")
    if vm.live_rate_pill:
        draw_canvas_text(
            card, card._pill_images,
            width - inset,
            footer_y,
            text=vm.live_rate_pill,
            font=caption_font,
            fill=c["metered_official"],
            anchor="e",
        )

    card._progress_images = []
    if not vm.columns or not card.metered_state.accounts:
        draw_canvas_text(
            card, card._pill_images,
            inset,
            height / 2,
            text="在「按量」设置页添加 API 账号",
            font=caption_font,
            fill=c["muted"],
            anchor="w",
        )
        return
    margin, gutter = 14 * s, 8 * s
    count = len(vm.columns)
    col_w = (width - 2 * margin - (count - 1) * gutter) / count
    slot_top = 33 * s
    slot_bottom = card._slot_bottom_bound(height, show_updated=True)
    slot_h = slot_bottom - slot_top
    inner_w = max(1.0, col_w - 16 * s)
    lbl_font = card._compact_label_font if slot_h < 58 * s else card.label_font
    sub_font = card._compact_label_font if slot_h < 76 * s else caption_font
    lbl_h = lbl_font.metrics("linespace")
    bar_h = max(4, round(CARD_BAR_HEIGHT * s))
    sub_h = sub_font.metrics("linespace")
    has_bar = any(col.progress_ratio is not None for col in vm.columns)
    has_sub = any(bool(col.subtitle) for col in vm.columns)
    pad_t = max(3 * s, min(6 * s, slot_h * 0.08))
    show_sub = bool(
        has_sub and (slot_h - pad_t - lbl_h - (bar_h + 4 * s if has_bar else 0) - sub_h - 6 * s) >= 16 * s
    )
    bottom_reserve = (
        (bar_h + (sub_h + 6 * s if show_sub else 6 * s))
        if has_bar
        else ((sub_h + 5 * s) if show_sub else 5 * s)
    )
    avail_val_h = max(12.0, slot_h - pad_t - lbl_h - bottom_reserve - 3 * s)
    val_font = card._fit_bar_value_font(tuple(col.value for col in vm.columns), inner_w, avail_val_h)
    val_h = val_font.metrics("linespace")
    for idx, col in enumerate(vm.columns):
        x = margin + idx * (col_w + gutter)
        card._draw_bento_slot(x, slot_top, x + col_w, slot_bottom, active=(idx == 0 and count > 1))
        inner_x = x + 8 * s
        _tone_key = {"ok": "success", "info": "accent"}.get(col.tone, col.tone)
        val_color = c["text"] if col.tone == "neutral" else c.get(_tone_key, c["text"])
        title_y = slot_top + pad_t + lbl_h / 2.0
        shown_title = card._fit_title(col.title, inner_w, lbl_font)
        draw_canvas_text(
            card, card._pill_images,
            inner_x, title_y, text=shown_title, font=lbl_font, fill=c.get("text_secondary", c["muted"]), anchor="w",
        )
        shown_val = card._fit_title(col.value, inner_w, val_font)
        col_sub = col.subtitle if show_sub else ""
        if col.progress_ratio is not None:
            bar_w = max(1, round(inner_w))
            sub_space = (sub_h + 3 * s) if col_sub else 4 * s
            bar_y = slot_bottom - bar_h - sub_space
            val_top = max(
                slot_top + pad_t + lbl_h + 1 * s,
                min(slot_top + slot_h * 0.48 - val_h / 2.0, bar_y - val_h - 2 * s),
            )
            draw_canvas_text(
                card, card._pill_images, inner_x, val_top + val_h / 2.0, text=shown_val, font=val_font, fill=val_color, anchor="w",
            )
            key = f"{idx}:{col.title}"
            raw_pct = max(0.0, min(100.0, col.progress_ratio * 100.0))
            pct = card._metered_anim_values.get(key, raw_pct)
            q_pct = round(pct, 1)
            if is_live_resizing(card):
                card.create_rectangle(inner_x, bar_y, inner_x + bar_w, bar_y + bar_h, fill=c["trough"], outline="")
                fw = round(bar_w * (q_pct / 100.0))
                if fw > 0:
                    card.create_rectangle(inner_x, bar_y, inner_x + fw, bar_y + bar_h, fill=c["accent"], outline="")
            else:
                image = card.cached_photo(
                    "metered-bar", bar_w, bar_h, (q_pct, c["trough"], c["metered_official"], c["accent"]),
                    lambda bar_w=bar_w, q_pct=q_pct: ImageTk.PhotoImage(
                        progress_bar_image(bar_w, bar_h, q_pct, c["trough"], c["metered_official"], c["accent"]),
                        master=card,
                    ),
                )
                card._progress_images.append(image)
                card.create_image(inner_x, bar_y, image=image, anchor="nw")
            if col_sub:
                shown_sub = card._fit_title(col_sub, inner_w, sub_font)
                draw_canvas_text(
                    card, card._pill_images,
                    inner_x, slot_bottom - sub_h / 2.0 - 2 * s, text=shown_sub,
                    font=sub_font, fill=c["muted"], anchor="w",
                )
        else:
            sub_space = (sub_h + 3 * s) if col_sub else 4 * s
            val_top = max(
                slot_top + pad_t + lbl_h + 1 * s,
                min(slot_top + slot_h * 0.50 - val_h / 2.0, slot_bottom - sub_space - val_h - 2 * s),
            )
            draw_canvas_text(
                card, card._pill_images, inner_x, val_top + val_h / 2.0, text=shown_val, font=val_font, fill=val_color, anchor="w",
            )
            if col_sub:
                shown_sub = card._fit_title(col_sub, inner_w, sub_font)
                draw_canvas_text(
                    card, card._pill_images,
                    inner_x, slot_bottom - sub_h / 2.0 - 2 * s, text=shown_sub,
                    font=sub_font, fill=c["muted"], anchor="w",
                )


def draw_card_bars(card: Any, width: float, height: float, *, show_updated: bool) -> None:
    """Render horizontal progress-bar quota columns onto ``card``."""
    c, s = card.colors, card.scale
    state, display = card.state, card.display
    margin, gutter = 14 * s, 8 * s
    count = len(display.readings)
    column_width = (width - 2 * margin - (count - 1) * gutter) / count
    slot_top = 33 * s
    slot_bottom = card._slot_bottom_bound(height, show_updated=show_updated)
    slot_h = slot_bottom - slot_top
    inner_w = max(1.0, column_width - 16 * s)
    bar_width, bar_height = max(1, round(inner_w)), max(4, round(CARD_BAR_HEIGHT * s))
    pad_t = max(3 * s, min(6 * s, slot_h * 0.08))
    pad_b = max(4 * s, min(7 * s, slot_h * 0.10))
    bar_y = slot_bottom - bar_height - pad_b
    avail_above_bar = max(12.0, bar_y - (slot_top + pad_t) - max(2 * s, 3 * s))

    tight = slot_h < 58 * s
    lbl_font = card._compact_label_font if tight else card.label_font
    risk_font = card._compact_label_font if slot_h < 76 * s else card.label_font
    lbl_h = lbl_font.metrics("linespace")
    risk_h = risk_font.metrics("linespace")
    has_any_risk = any(bool(r.risk) for r in display.readings)

    min_stacked_val_h = 18 * s
    stack_risk = bool(has_any_risk and (avail_above_bar - lbl_h - risk_h - 4 * s) >= min_stacked_val_h)
    val_budget_h = max(12.0, avail_above_bar - lbl_h - (risk_h + 3 * s if stack_risk else 2 * s))
    val_font = card._fit_bar_value_font(tuple(r.value for r in display.readings), inner_w, val_budget_h)
    val_h = val_font.metrics("linespace")

    lowest_kind = (
        min(display.readings, key=lambda r: display_remaining(r.window)).kind
        if count > 1 else None
    )
    for index, row in enumerate(display.readings):
        x = margin + index * (column_width + gutter)
        card._draw_bento_slot(x, slot_top, x + column_width, slot_bottom, active=(row.kind == lowest_kind))
        inner_x = x + 8 * s
        label = window_label(row)
        value_color = c["text"] if row.tone == "neutral" else c[row.tone]
        remaining = card._animated_values.get(row.kind, display_remaining(row.window))
        headroom = headroom_for_reading(row, state.alert_threshold_percent)
        start, end = headroom_palette(c, headroom)

        label_cy = slot_top + pad_t + lbl_h / 2.0
        if row.risk and not stack_risk:
            risk_txt = card._fit_title(row.risk, inner_w * 0.55, risk_font)
            risk_w = risk_font.measure(risk_txt)
            label_txt = card._fit_title(label, max(8.0, inner_w - risk_w - 4 * s), lbl_font)
            draw_canvas_text(card, card._pill_images, inner_x, label_cy, text=label_txt, font=lbl_font, fill=c["muted"], anchor="w")
            if risk_txt:
                draw_canvas_text(
                    card, card._pill_images, inner_x + inner_w, label_cy, text=risk_txt, font=risk_font, fill=value_color, anchor="e",
                )
        else:
            label_txt = card._fit_title(label, inner_w, lbl_font)
            draw_canvas_text(card, card._pill_images, inner_x, label_cy, text=label_txt, font=lbl_font, fill=c["muted"], anchor="w")

        content_top = slot_top + pad_t + lbl_h + 1 * s
        if row.risk and stack_risk:
            risk_cy = bar_y - 2 * s - risk_h / 2.0
            val_max_cy = risk_cy - risk_h / 2.0 - 1 * s - val_h / 2.0
            val_cy = max(content_top + val_h / 2.0, min(val_max_cy, (content_top + (risk_cy - risk_h / 2.0)) / 2.0))
            risk_txt = card._fit_title(row.risk, inner_w, risk_font)
            draw_canvas_text(card, card._pill_images, inner_x, risk_cy, text=risk_txt, font=risk_font, fill=value_color, anchor="w")
        else:
            val_zone_bottom = bar_y - 2 * s
            desired_cy = slot_top + max(lbl_h + val_h / 2.0 + pad_t, slot_h * 0.48)
            val_cy = max(content_top + val_h / 2.0, min(val_zone_bottom - val_h / 2.0, desired_cy))

        shown_val = card._fit_title(row.value, inner_w, val_font)
        draw_canvas_text(card, card._pill_images, inner_x, val_cy, text=shown_val, font=val_font, fill=value_color, anchor="w")

        thresh_color = headroom_threshold_color(c, remaining, state.alert_threshold_percent)
        q_rem = round(remaining, 1)
        depleted_trough = c.get("depleted_trough")
        tick_color = c.get("headroom_tick")
        thresh_pct = float(state.alert_threshold_percent)
        if is_live_resizing(card):
            card.create_rectangle(inner_x, bar_y, inner_x + bar_width, bar_y + bar_height, fill=c["trough"], outline="")
            fw = round(bar_width * (max(0.0, min(100.0, q_rem)) / 100.0))
            if fw > 0:
                card.create_rectangle(inner_x, bar_y, inner_x + fw, bar_y + bar_height, fill=end, outline="")
        else:
            image = card.cached_photo(
                "bar", bar_width, bar_height,
                (q_rem, c["trough"], start, end, thresh_pct, depleted_trough, tick_color, thresh_color),
                lambda q_rem=q_rem, start=start, end=end, tp=thresh_pct, dt=depleted_trough, tick=tick_color, tc=thresh_color: ImageTk.PhotoImage(
                    progress_bar_image(
                        bar_width, bar_height, q_rem, c["trough"], start, end,
                        threshold=tp, show_ticks=True, show_tip=True,
                        depleted_trough=dt, tick_color=tick,
                        threshold_color=tc,
                    ),
                    master=card,
                ),
            )
            card._progress_images.append(image)
            card.create_image(inner_x, bar_y, image=image, anchor="nw")


def draw_card_rings(
    card: Any,
    width: float,
    height: float,
    *,
    show_updated: bool = True,
    agent_reserve: float = 0.0,
) -> None:
    """Render ring-gauge quota columns onto ``card`` with 0.5%-quantized arcs."""
    s, colors = card.scale, card.colors
    readings = card.display.readings
    count = len(readings)
    margin = 14 * s
    gutter = 8 * s
    slot_top = 34 * s
    bottom_pad = (22 * s if show_updated else 10 * s) + agent_reserve
    slot_bottom = max(slot_top + 96 * s, height - bottom_pad)
    slot_h = slot_bottom - slot_top
    if count == 1:
        col_w = min(220 * s, max(80 * s, width - 2 * margin))
        start_x = (width - col_w) / 2.0
    else:
        col_w = max(72 * s, (width - 2 * margin - (count - 1) * gutter) / count)
        start_x = margin

    label_h = card.ring_period_font.metrics("linespace")
    risk_line_h = card.ring_caption_font.metrics("linespace")
    has_any_risk = any(r.risk for r in readings)
    risk_h = (risk_line_h + 4 * s) if has_any_risk else 0.0
    gap_top_label = 5 * s
    max_d_h = slot_h - 14 * s - label_h - gap_top_label - risk_h
    max_d_w = col_w - 16 * s
    diameter = max(round(52 * s), min(round(74 * s), round(min(max_d_h, max_d_w))))
    stroke = max(4, round(diameter * 0.088))

    threshold = float(card.state.alert_threshold_percent)
    lowest_kind = (
        min(readings, key=lambda r: display_remaining(r.window)).kind
        if count > 1 else None
    )
    number_font = card.ring_value_font
    unit_font = card.ring_percent_font
    if card._ring_font_key != (diameter, stroke):
        card._ring_font_key = (diameter, stroke)
        num_size = max(11, round(diameter * 0.21))
        unit_size = max(9, round(diameter * 0.14))
        number_font.configure(size=-num_size)
        unit_font.configure(size=-unit_size)
        value_budget = max(16.0, diameter - 2 * (stroke + 5 * s))
        while number_font.measure("100.0") + unit_font.measure("%") > value_budget and number_font.cget("size") < -9:
            number_font.configure(size=number_font.cget("size") + 1)
            if unit_font.cget("size") < -8:
                unit_font.configure(size=unit_font.cget("size") + 1)

    for idx, row in enumerate(readings):
        sx1 = start_x + idx * (col_w + gutter)
        sx2 = sx1 + col_w
        cx = (sx1 + sx2) / 2.0
        card._draw_bento_slot(sx1, slot_top, sx2, slot_bottom, active=(row.kind == lowest_kind))

        row_risk_h = (risk_line_h + 4 * s) if row.risk else 0.0
        block_h = label_h + gap_top_label + diameter + row_risk_h
        block_top = slot_top + max(6 * s, (slot_h - block_h) / 2.0)

        period_y = block_top + label_h / 2.0
        period_txt = card._fit_title(window_label(row), col_w - 12 * s, card.ring_period_font)
        draw_canvas_text(
            card, card._pill_images,
            cx, period_y, text=period_txt,
            font=card.ring_period_font, fill=colors["muted"], anchor="center",
        )

        ring_top = block_top + label_h + gap_top_label
        value_color = colors["text" if row.tone == "neutral" else row.tone]
        unit_color = colors.get("text_tertiary", colors["muted"])
        raw_rem = card._animated_values.get(row.kind, display_remaining(row.window))
        remaining = round(raw_rem * 2.0) / 2.0
        headroom = headroom_for_reading(row, threshold)
        start, end = headroom_palette(colors, headroom)
        thresh_color = headroom_threshold_color(colors, remaining, threshold)
        depleted_track = colors.get("depleted_trough")
        tick_color = colors.get("headroom_tick")
        if is_live_resizing(card):
            rx1, ry1 = cx - diameter / 2.0 + stroke / 2.0, ring_top + stroke / 2.0
            rx2, ry2 = cx + diameter / 2.0 - stroke / 2.0, ring_top + diameter - stroke / 2.0
            card.create_oval(rx1, ry1, rx2, ry2, outline=colors["trough"], width=stroke, tags=("quota-ring", row.kind))
            if remaining > 0.0:
                card.create_arc(
                    rx1, ry1, rx2, ry2, start=90, extent=-max(1.0, min(359.5, remaining * 3.6)),
                    style="arc", outline=end, width=stroke, tags=("quota-ring", row.kind),
                )
            if (coord := get_resize_coordinator(card, create=False)) is not None:
                coord.schedule_stage_b(("qcard", id(card)), card.draw)
        else:
            image = card.cached_photo(
                "ring", diameter, diameter,
                (stroke, remaining, colors["trough"], start, end, threshold, depleted_track, tick_color, thresh_color),
                lambda rem=remaining, start=start, end=end, dt=depleted_track, tick=tick_color, tc=thresh_color: ImageTk.PhotoImage(
                    quota_ring_image(
                        diameter, stroke, rem,
                        colors["trough"], start, end_color=end, threshold=threshold,
                        show_ticks=False, show_tip=True,
                        depleted_track=dt,
                        tick_color=tick,
                        threshold_color=tc,
                    ),
                    master=card,
                ),
            )
            card._progress_images.append(image)
            card.create_image(cx, ring_top, image=image, anchor="n", tags=("quota-ring", row.kind))

        ring_cy = ring_top + diameter / 2.0
        baseline = ring_cy + number_font.metrics("ascent") - number_font.metrics("linespace") / 2.0
        number, unit = (row.value[:-1], "%") if row.value.endswith("%") else (row.value, "")
        number_width = number_font.measure(number)
        left = cx - (number_width + unit_font.measure(unit)) / 2.0
        draw_canvas_text(
            card, card._pill_images,
            left, baseline - number_font.metrics("ascent"), text=number,
            font=number_font, fill=value_color, anchor="nw", tags=("quota-ring-value", row.kind),
        )
        if unit:
            draw_canvas_text(
                card, card._pill_images,
                left + number_width, baseline - unit_font.metrics("ascent"), text=unit,
                font=unit_font, fill=unit_color, anchor="nw", tags=("quota-ring-unit", row.kind),
            )
        if row.risk:
            risk_y = ring_top + diameter + 4 * s + risk_line_h / 2.0
            draw_canvas_text(
                card, card._pill_images,
                cx, risk_y, text=row.risk,
                font=card.ring_caption_font, fill=value_color, anchor="center",
            )
