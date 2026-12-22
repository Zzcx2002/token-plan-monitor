"""Quota card (bar rows + Bento ring grid) creation and rendering for the Windows Tk popup."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any

from ..core.appearance import (
    POPUP_BAR_HEIGHT,
    POPUP_RING_COMPACT_SIZE,
    POPUP_RING_COMPACT_STROKE,
    POPUP_RING_SIZE,
    POPUP_RING_STROKE,
    headroom_palette,
    headroom_threshold_color,
)
from ..core.presentation import (
    WINDOW_LABELS,
    QuotaReading,
    detail_caption,
    display_remaining,
    headroom_for_reading,
    window_label,
)
from .resize_coordinator import get_resize_coordinator, is_live_resizing
from .tk_surfaces import mix_color
from .tk_widgets import HairlineSeam, QuotaRing, RoundedPanel, RoundedProgress
from .typography import font_tuple, make_font_bundle
from .win32_display import dpi_scale


def _popup_scale(app: Any, widget: tk.Misc | None = None) -> float:
    raw = getattr(app, "_popup_scale", None)
    if isinstance(raw, (int, float)) and raw > 0:
        return float(raw)
    target = widget if widget is not None else (getattr(app, "popup", None) or getattr(app, "root", None))
    if target is not None:
        try:
            return float(dpi_scale(target))
        except (tk.TclError, AttributeError, TypeError, ValueError, RuntimeError):
            pass
    return 1.0


def create_quota_cards(app: Any, parent: ttk.Frame) -> None:
    app.quota_panel = RoundedPanel(
        parent,
        radius=14,
        fill=app.colors["card"],
        outline=None,
        background=app.colors["surface"],
        padding=(12, 10),
    )
    app.quota_panel.pack(fill="x")
    app.ring_grid_frame = ttk.Frame(app.quota_panel.content, style="Card.TFrame")
    app.ring_grid_frame.bind(
        "<Configure>", lambda event: _schedule_layout_ring_grid(app, event.width), add=True
    )
    app.row_seams = {}
    scale = _popup_scale(app, parent)
    bundle = make_font_bundle(app, parent)
    secondary_fg = app.colors.get("text_secondary", app.colors["text"])
    period_font = font_tuple(bundle, "caption_bold", scale)
    summary_font = font_tuple(bundle, "micro", scale)
    for kind in WINDOW_LABELS:
        app.row_seams[kind] = HairlineSeam(app.quota_panel.content, app.colors)
        frame = ttk.Frame(app.quota_panel.content, style="Card.TFrame", padding=(app.px(8), app.px(3)))
        frame.columnconfigure(0, weight=1)
        period = ttk.Label(frame, text=WINDOW_LABELS[kind], style="CardSubhead.TLabel")
        period.grid(row=0, column=0, sticky="w", padx=(0, app.px(12)))
        remaining = ttk.Label(frame, text="", style="Remaining.TLabel")
        remaining.grid(row=0, column=1, sticky="e")
        summary = ttk.Label(frame, text="", style="CardCaption.TLabel", wraplength=app.px(268), justify="left")
        summary._wrap_to_parent = True
        summary.grid(row=1, column=0, columnspan=2, sticky="w")
        progress = RoundedProgress(
            frame,
            background=app.colors["card"],
            trough=app.colors["trough"],
            height=app.px(POPUP_BAR_HEIGHT),
        )
        progress.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(app.px(3), 0))

        ring_tile = RoundedPanel(
            app.ring_grid_frame,
            radius=12,
            fill=app.colors["hud_slot"],
            outline=app.colors["border_subtle"],
            background=app.colors["card"],
            padding=(8, 10),
            fill_key="hud_slot",
            bg_key="card",
            shadow=False,
            outline_key="border_subtle",
        )
        ring_period = tk.Label(
            ring_tile.content,
            text=WINDOW_LABELS[kind],
            bg=app.colors["hud_slot"],
            fg=secondary_fg,
            font=period_font,
            borderwidth=0,
        )
        ring_period.pack(anchor="center")
        ring_widget = QuotaRing(
            ring_tile.content,
            app.px(POPUP_RING_SIZE),
            app.px(POPUP_RING_STROKE),
            app.colors["hud_slot"],
            bg_key="hud_slot",
            colors=app.colors,
        )
        ring_widget.pack(anchor="center", pady=(app.px(6), app.px(6)))
        ring_summary = tk.Label(
            ring_tile.content,
            text="",
            bg=app.colors["hud_slot"],
            fg=app.colors["muted"],
            font=summary_font,
            justify="center",
            wraplength=app.px(140),
            borderwidth=0,
        )
        ring_summary._wrap_to_parent = False
        ring_summary.pack(anchor="center", fill="x")

        app.rows[kind] = {
            "frame": frame,
            "period": period,
            "remaining": remaining,
            "summary": summary,
            "progress": progress,
            "ring": ring_widget,
            "ring_tile": ring_tile,
            "ring_period": ring_period,
            "ring_widget": ring_widget,
            "ring_summary": ring_summary,
            "style": "default",
        }
    app._visible_quota_kinds = None
    app._ring_grid_layout_sig = None


def render_quota_window(
    app: Any,
    widgets: dict[str, Any],
    row: QuotaReading,
    unit: str,
    *,
    is_lowest: bool = False,
) -> None:
    window = row.window
    label_text = window_label(window)
    widgets["period"].config(text=label_text)
    use_rings = app.quota_style == "ring"
    widgets["style"] = app.quota_style
    prefix = "RingDetail." if use_rings else ""
    style = {"warning": "WarningRemaining.TLabel", "error": "ErrorRemaining.TLabel"}
    widgets["remaining"].configure(text=row.value, style=prefix + style.get(row.tone, "Remaining.TLabel"))
    if use_rings:
        summary_style = {"warning": "RingDetail.CardWarning.TLabel", "error": "RingDetail.CardError.TLabel"}
        tone_style = summary_style.get(
            row.tone,
            "RingDetail.CardWarning.TLabel" if row.forecast else "RingDetail.CardMuted.TLabel",
        )
    else:
        summary_style = {"warning": "CardCaptionWarning.TLabel", "error": "CardCaptionError.TLabel"}
        tone_style = summary_style.get(
            row.tone,
            "CardCaptionWarning.TLabel" if row.forecast else "CardCaption.TLabel",
        )
    caption = detail_caption(row, unit)
    overview = "\n".join(filter(None, (caption, row.forecast))) if use_rings else " · ".join(filter(None, (caption, row.forecast)))
    widgets["summary"].configure(text=overview, style=tone_style)
    if not use_rings:
        if overview:
            widgets["summary"].grid()
        else:
            widgets["summary"].grid_remove()

    percent = display_remaining(window)
    threshold = float(app._state.alert_threshold_percent)
    headroom = headroom_for_reading(row, threshold)
    start, end = headroom_palette(app.colors, headroom)
    thresh_color = headroom_threshold_color(app.colors, percent, threshold)

    if use_rings:
        slot_key = "hud_slot_active" if is_lowest else "hud_slot"
        slot_bg = app.colors.get(slot_key, app.colors["card"])
        target_outline = (
            mix_color(app.colors["border"], app.colors["accent"], 0.45)
            if is_lowest
            else app.colors["border_subtle"]
        )
        tile = widgets["ring_tile"]
        if tile._fill_key != slot_key or tile.fill != slot_bg:
            tile._fill_key = slot_key
            tile._outline_key = "border_subtle"
            tile.set_theme(app.colors)
        if tile.outline != target_outline:
            tile.outline = target_outline
            tile._image_size = (0, 0)
            if tile.winfo_viewable() and min(tile.winfo_width(), tile.winfo_height()) > 1:
                tile._redraw()
            else:
                tile._background.configure(image="")
                tile._image = None
        ring_period_w = widgets["ring_period"]
        scale = _popup_scale(app, ring_period_w)
        bundle = make_font_bundle(app, ring_period_w)
        period_cfg = (
            label_text,
            slot_bg,
            app.colors.get("text_secondary", app.colors["text"]),
            font_tuple(bundle, "caption_bold", scale),
        )
        if getattr(ring_period_w, "_last_cfg", None) != period_cfg:
            ring_period_w._last_cfg = period_cfg
            ring_period_w.configure(
                text=period_cfg[0],
                bg=period_cfg[1],
                fg=period_cfg[2],
                font=period_cfg[3],
            )
        val_color = app.colors["text"] if row.tone == "neutral" else app.colors[row.tone]
        ring_w: QuotaRing = widgets["ring"]
        if ring_w._bg_key != slot_key or ring_w.colors is not app.colors:
            ring_w._bg_key = slot_key
            ring_w.set_theme(app.colors)
        ring_w.set(
            percent, app.colors["trough"], start,
            end_color=end, threshold=threshold, show_ticks=False, show_tip=True,
            depleted_track=app.colors.get("depleted_trough"),
            tick_color=app.colors.get("headroom_tick"),
            threshold_color=thresh_color,
        )
        ring_w.set_value_text(row.value, val_color)
        sum_fg = (
            app.colors[row.tone] if row.tone in ("warning", "error")
            else (app.colors["warning"] if row.forecast else app.colors["muted"])
        )
        ring_summary_w = widgets["ring_summary"]
        summary_cfg = (overview, slot_bg, sum_fg, font_tuple(bundle, "micro", scale))
        if getattr(ring_summary_w, "_last_cfg", None) != summary_cfg:
            ring_summary_w._last_cfg = summary_cfg
            ring_summary_w.configure(
                text=summary_cfg[0], bg=summary_cfg[1], fg=summary_cfg[2], font=summary_cfg[3],
            )
        if overview:
            if not ring_summary_w.winfo_manager():
                ring_summary_w.pack(anchor="center", fill="x")
        elif ring_summary_w.winfo_manager():
            ring_summary_w.pack_forget()
    else:
        widgets["progress"].set(
            percent, end, start,
            threshold=threshold, show_ticks=True, show_tip=True,
            depleted_trough=app.colors.get("depleted_trough"),
            tick_color=app.colors.get("headroom_tick"),
            threshold_color=thresh_color,
        )


def _schedule_layout_ring_grid(app: Any, width: int) -> None:
    if app.quota_style != "ring" or width <= 1:
        return
    frame = getattr(app, "ring_grid_frame", None)
    if frame is None:
        layout_ring_grid(app, width)
        return
    app._ring_grid_pending_w = width
    if is_live_resizing(frame):
        if (coord := get_resize_coordinator(frame, create=False)) is not None:
            coord.schedule_stage_b(
                ("ring_grid", id(frame)),
                lambda: layout_ring_grid(app, frame.winfo_width() if frame.winfo_exists() else int(getattr(app, "_ring_grid_pending_w", 0))),
            )
        return
    if getattr(app, "_ring_grid_after", None) is None:
        def _flush() -> None:
            app._ring_grid_after = None
            w = int(getattr(app, "_ring_grid_pending_w", 0) or 0)
            if w > 1:
                layout_ring_grid(app, w)
        try:
            app._ring_grid_after = frame.after(33, _flush)
        except tk.TclError:
            layout_ring_grid(app, width)


def layout_ring_grid(app: Any, width: int) -> None:
    if app.quota_style != "ring" or width <= 1:
        return
    compact = width < app.px(420)
    d = app.px(POPUP_RING_COMPACT_SIZE if compact else POPUP_RING_SIZE)
    stroke = app.px(POPUP_RING_COMPACT_STROKE if compact else POPUP_RING_STROKE)
    cols = max(1, len(app._visible_quota_kinds or ()))
    col_w = max(app.px(80), (width - (cols - 1) * app.px(8)) // cols - app.px(20))
    sig = (d, stroke, col_w)
    if getattr(app, "_ring_grid_layout_sig", None) == sig:
        return
    app._ring_grid_layout_sig = sig
    for row in app.rows.values():
        row["ring"].resize(d, stroke)
        row["ring_summary"].configure(wraplength=col_w)
