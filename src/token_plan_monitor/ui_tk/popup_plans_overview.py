"""All-plans Bento overview card renderer and cache cleanup for Windows popup."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from datetime import UTC, datetime
from tkinter import ttk
from typing import Any

from ..core.appearance import (
    POPUP_BAR_HEIGHT,
    POPUP_RING_COMPACT_SIZE,
    POPUP_RING_COMPACT_STROKE,
    headroom_palette,
    headroom_threshold_color,
)
from ..core.models import MonitorViewState
from ..core.plan_presentation import plan_display_title
from ..core.plan_profiles import MultiPlanViewState
from ..core.presentation import (
    detail_caption,
    display_remaining,
    headroom_for_reading,
    quota_display,
    window_label,
)
from ..providers import get_provider
from .tk_surfaces import mix_color
from .tk_widgets import QuotaRing, RoundedPanel, RoundedProgress, StatusPill
from .win32_effects import freeze_widget_redraw


def _resolved_pill_tone(state: MonitorViewState, display: Any) -> str:
    if state.status == "error":
        return "error"
    if state.status == "stale" or state.snapshot_from_cache or display.status == "周期待核验":
        return "warning"
    if state.is_refreshing:
        return "info"
    if state.status == "ok":
        return "ok"
    return "muted"


def _empty_copy_for_item(state: MonitorViewState) -> str:
    if state.status == "unconfigured":
        return f"尚未配置{state.provider_label}账号凭据"
    if state.is_refreshing:
        return "正在查询套餐余量…"
    if state.status == "error":
        return "暂时无法获取用量"
    return "尚无套餐余量记录"


def clear_all_plans_overview(app: Any) -> None:
    """Stop pulsing pills and destroy children inside hidden ``app.all_plans_frame``."""
    frame = getattr(app, "all_plans_frame", None)
    if frame is None:
        return

    def _stop_pulses(widget: tk.Misc) -> None:
        if hasattr(widget, "set_pulsing"):
            try:
                widget.set_pulsing(False)
            except tk.TclError:
                pass
        for child in widget.winfo_children():
            _stop_pulses(child)

    for child in list(frame.winfo_children()):
        _stop_pulses(child)
        child.destroy()
    app._all_plan_cards = []
    app._all_plans_sig = None


def _render_overview_card(
    app: Any,
    frame: ttk.Frame,
    item: MonitorViewState,
    display: Any,
    *,
    is_active: bool,
    use_rings: bool,
    on_focus_plan: Callable[[str], None],
) -> RoundedPanel:
    card = RoundedPanel(
        frame, radius=14, fill=app.colors["card"], outline=None,
        background=app.colors["surface"], padding=(12, 10),
    )
    card.pack(fill="x", pady=(0, app.px(8)))
    hdr = ttk.Frame(card.content, style="Card.TFrame")
    hdr.pack(fill="x", pady=(0, app.px(6)))

    def focus_cb(tid=item.target_id):
        return on_focus_plan(tid)

    title_lbl = ttk.Label(hdr, text=plan_display_title(item), style="Section.TLabel", cursor="hand2")
    title_lbl.pack(side="left")
    title_lbl.bind("<ButtonRelease-1>", lambda _e, cb=focus_cb: cb())

    if is_active:
        tk.Label(
            hdr, text="桌面主卡", bg=app.colors["info_surface"], fg=app.colors["accent"],
            font=(app.font_family, 8, "bold"), padx=app.px(6), pady=app.px(1), borderwidth=0,
        ).pack(side="left", padx=(app.px(8), 0))
    else:
        focus_link = tk.Label(
            hdr, text="聚焦", bg=app.colors["card"], fg=app.colors["accent"],
            font=(app.font_family, 9), cursor="hand2", padx=app.px(4), borderwidth=0, takefocus=1,
        )
        focus_link.pack(side="left", padx=(app.px(6), 0))
        focus_link.bind("<ButtonRelease-1>", lambda _e, cb=focus_cb: cb())
        focus_link.bind("<Return>", lambda _e, cb=focus_cb: cb())
        focus_link.bind("<space>", lambda _e, cb=focus_cb: cb())
        focus_link.bind("<FocusIn>", lambda _e, w=focus_link: w.configure(font=(app.font_family, 9, "underline")))
        focus_link.bind("<FocusOut>", lambda _e, w=focus_link: w.configure(font=(app.font_family, 9)))

    pill = StatusPill(hdr, app.colors, app.font_family, bg_key="card", height=20)
    pill_tone = _resolved_pill_tone(item, display)
    pill.set_status(display.status, pill_tone)
    pill.set_pulsing(pill_tone == "info")
    pill.pack(side="right")

    if not display.readings:
        ttk.Label(card.content, text=_empty_copy_for_item(item), style="CardMuted.TLabel").pack(anchor="w")
        if item.error:
            err_style = "CardError.TLabel" if item.status == "error" else "CardWarning.TLabel"
            ttk.Label(
                card.content, text=" ".join(item.error.split()), style=err_style,
                wraplength=app.px(340), justify="left",
            ).pack(anchor="w", pady=(app.px(4), 0))
        return card

    unit = get_provider(item.provider).unit_label
    threshold = float(item.alert_threshold_percent)
    lowest_kind = (
        min(display.readings, key=lambda r: display_remaining(r.window)).kind if len(display.readings) > 1 else None
    )
    if use_rings:
        grid = ttk.Frame(card.content, style="Card.TFrame")
        grid.pack(fill="x")
        for idx, reading in enumerate(display.readings):
            grid.columnconfigure(idx, weight=1, uniform=f"plan_ring_{item.target_id}")
            slot_key = "hud_slot_active" if reading.kind == lowest_kind else "hud_slot"
            slot_bg = app.colors.get(slot_key, app.colors["card"])
            tile = RoundedPanel(
                grid, radius=12, fill=slot_bg, background=app.colors["card"],
                padding=(6, 8), fill_key=slot_key, bg_key="card", shadow=False,
            )
            tile.grid(row=0, column=idx, sticky="nsew", padx=(0 if idx == 0 else app.px(6), 0))
            tk.Label(
                tile.content, text=window_label(reading), bg=slot_bg, fg=app.colors["muted"],
                font=(app.font_family, 9, "bold"), borderwidth=0,
            ).pack(anchor="center")
            ring = QuotaRing(
                tile.content, app.px(POPUP_RING_COMPACT_SIZE), app.px(POPUP_RING_COMPACT_STROKE),
                slot_bg, bg_key=slot_key,
            )
            ring.pack(anchor="center", pady=(app.px(4), app.px(4)))
            percent = display_remaining(reading.window)
            start_c, end_c = headroom_palette(app.colors, headroom_for_reading(reading, threshold))
            ring.set(
                percent, app.colors["trough"], start_c, end_color=end_c, threshold=threshold,
                show_ticks=False, show_tip=True, depleted_track=app.colors.get("depleted_trough"),
                tick_color=app.colors.get("headroom_tick"),
                threshold_color=headroom_threshold_color(app.colors, percent, threshold),
            )
            val_color = app.colors["text"] if reading.tone == "neutral" else app.colors[reading.tone]
            ring.set_value_text(reading.value, val_color, mix_color(val_color, app.colors["muted"], 0.35))
            caption = "\n".join(filter(None, (detail_caption(reading, unit), reading.forecast)))
            if caption:
                sum_fg = (
                    app.colors[reading.tone] if reading.tone in ("warning", "error")
                    else (app.colors["warning"] if reading.forecast else app.colors["muted"])
                )
                tk.Label(
                    tile.content, text=caption, bg=slot_bg, fg=sum_fg,
                    font=(app.font_family, 8), justify="center", wraplength=app.px(120), borderwidth=0,
                ).pack(anchor="center", fill="x")
    else:
        for idx, reading in enumerate(display.readings):
            row_f = ttk.Frame(card.content, style="Card.TFrame")
            row_f.pack(fill="x", pady=(0 if idx == 0 else app.px(5), 0))
            row_f.columnconfigure(0, weight=1)
            ttk.Label(row_f, text=window_label(reading), style="Card.TLabel").grid(row=0, column=0, sticky="w")
            val_style = {"warning": "CardWarning.TLabel", "error": "CardError.TLabel"}.get(
                reading.tone, "CardNumeric.TLabel",
            )
            ttk.Label(row_f, text=reading.value, style=val_style).grid(row=0, column=1, sticky="e")
            overview = " · ".join(filter(None, (detail_caption(reading, unit), reading.forecast)))
            if overview:
                cap_style = (
                    "CardError.TLabel" if reading.tone == "error"
                    else "CardWarning.TLabel" if (reading.tone == "warning" or reading.forecast)
                    else "CardCaption.TLabel"
                )
                ttk.Label(
                    row_f, text=overview, style=cap_style, wraplength=app.px(320), justify="left",
                ).grid(row=1, column=0, columnspan=2, sticky="w")
            percent = display_remaining(reading.window)
            start_c, end_c = headroom_palette(app.colors, headroom_for_reading(reading, threshold))
            prog = RoundedProgress(
                row_f, background=app.colors["card"], trough=app.colors["trough"], height=app.px(POPUP_BAR_HEIGHT),
            )
            prog.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(app.px(3), 0))
            prog.set(
                percent, end_c, start_c, threshold=threshold, show_ticks=True, show_tip=True,
                depleted_trough=app.colors.get("depleted_trough"), tick_color=app.colors.get("headroom_tick"),
                threshold_color=headroom_threshold_color(app.colors, percent, threshold),
            )
    if item.error:
        err_style = "CardError.TLabel" if item.status == "error" else "CardWarning.TLabel"
        ttk.Label(
            card.content, text=" ".join(item.error.split()), style=err_style,
            wraplength=app.px(340), justify="left",
        ).pack(anchor="w", pady=(app.px(5), 0))
    return card


def render_all_plans_overview(
    app: Any,
    multi_state: MultiPlanViewState,
    now: datetime | None = None,
    *,
    quota_style: str = "default",
    on_focus_plan: Callable[[str], None],
) -> None:
    """Render one Bento card per monitored plan target inside ``app.all_plans_frame``."""
    frame = getattr(app, "all_plans_frame", None)
    if frame is None:
        return
    now = now or datetime.now(UTC)
    active = multi_state.active_state
    active_id = active.target_id if active is not None else multi_state.active_target_id
    displays = [(item, quota_display(item, now=now)) for item in multi_state.items]
    sig = (
        id(app.colors),
        quota_style,
        active_id,
        tuple(
            (
                item.target_id,
                plan_display_title(item),
                item.status,
                item.is_refreshing,
                item.snapshot_from_cache,
                item.alert_threshold_percent,
                item.error or "",
                disp.status,
                tuple(
                    (
                        r.kind,
                        r.window.label,
                        r.window.used,
                        r.window.quota,
                        r.value,
                        r.reset,
                        r.risk,
                        r.forecast,
                        r.tone,
                        r.headroom,
                    )
                    for r in disp.readings
                ),
            )
            for item, disp in displays
        ),
    )
    if sig == getattr(app, "_all_plans_sig", None) and frame.winfo_children():
        return
    with freeze_widget_redraw(frame):
        clear_all_plans_overview(app)
        app._all_plans_sig = sig
        cards: list[tuple[str, RoundedPanel]] = []
        app._all_plan_cards = cards
        use_rings = quota_style == "ring"
        for item, display in displays:
            card = _render_overview_card(
                app, frame, item, display,
                is_active=(item.target_id == active_id),
                use_rings=use_rings,
                on_focus_plan=on_focus_plan,
            )
            cards.append((item.target_id, card))
