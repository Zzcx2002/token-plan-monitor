"""All-plans Bento overview card renderer and cache cleanup for Windows popup."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from tkinter import ttk
from typing import Any

from PIL import ImageTk

from ..core.appearance import (
    POPUP_BAR_HEIGHT,
    POPUP_RING_COMPACT_SIZE,
    POPUP_RING_COMPACT_STROKE,
    headroom_palette,
    headroom_threshold_color,
)
from ..core.brand_icons import provider_brand_icon
from ..core.models import MonitorViewState
from ..core.plan_presentation import plan_display_title, resolved_plan_status
from ..core.plan_profiles import MultiPlanViewState
from ..core.presentation import (
    detail_caption,
    display_remaining,
    headroom_for_reading,
    quota_display,
    window_label,
)
from ..providers import get_provider
from .brand_icons import make_brand_icon_label
from .hookup_source_bar import apply_plan_to_hookup, open_hookup_target_menu
from .tk_surfaces import pill_photo
from .tk_widgets import HairlineSeam, QuotaRing, RoundedPanel, RoundedProgress, StatusPill
from .typography import FontBundle, font_tuple, make_font_bundle, role_font
from .win32_display import dpi_scale
from .win32_effects import freeze_widget_redraw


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


def _resolved_pill_tone(state: MonitorViewState, display: Any) -> str:
    return resolved_plan_status(state, display)[1]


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


class _ActiveBadgePill(tk.Canvas):
    """Soft rounded pill chip marking the desktop widget's active plan card."""

    def __init__(
        self,
        master: tk.Misc,
        colors: Mapping[str, str],
        font_family: str,
        *,
        scale: float | None = None,
        bundle: FontBundle | None = None,
    ) -> None:
        self._colors = colors
        s = float(scale) if isinstance(scale, (int, float)) and scale > 0 else dpi_scale(master)
        resolved_bundle = bundle if bundle is not None else make_font_bundle(font_family, master)
        font = role_font(master, resolved_bundle, "micro_bold", s)
        tw = font.measure("桌面主卡")
        h = max(18, round(20 * s))
        w = max(h, tw + round(14 * s))
        super().__init__(
            master, width=w, height=h, bg=colors["card"], highlightthickness=0, borderwidth=0,
        )
        self._pill_w = w
        self._pill_h = h
        self._font = font
        self._photo: ImageTk.PhotoImage | None = None
        self._bg_item = self.create_image(0, 0, anchor="nw")
        self._txt_item = self.create_text(w / 2, h / 2, text="桌面主卡", font=font, anchor="center")
        self.set_theme(colors)

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self._colors = colors
        card_bg = colors["card"]
        fill = colors.get("status_info_tint", colors["info_surface"])
        fg = colors.get("status_info_text", colors["accent"])
        self.configure(bg=card_bg)
        self._photo = pill_photo(self._pill_w, self._pill_h, fill=fill, background=card_bg, master=self)
        self.itemconfigure(self._bg_item, image=self._photo)
        self.itemconfigure(self._txt_item, fill=fg)


class _FocusPillLink(tk.Canvas):
    """Hoverable rounded-pill action link to focus a plan card."""

    def __init__(
        self,
        master: tk.Misc,
        colors: Mapping[str, str],
        font_family: str,
        command: Callable[[], None],
        *,
        scale: float | None = None,
        bundle: FontBundle | None = None,
    ) -> None:
        self._colors = colors
        self._command = command
        self._hovered = False
        self._pressed = False
        self._focused = False
        self._pill_key: tuple[int, int, str, str | None, str] | None = None
        self._pill_photo: ImageTk.PhotoImage | None = None
        s = float(scale) if isinstance(scale, (int, float)) and scale > 0 else dpi_scale(master)
        resolved_bundle = bundle if bundle is not None else make_font_bundle(font_family, master)
        font = role_font(master, resolved_bundle, "caption", s)
        tw = font.measure("聚焦")
        h = max(20, round(22 * s))
        w = max(h, tw + round(14 * s))
        super().__init__(
            master, width=w, height=h, bg=colors["card"], highlightthickness=0,
            borderwidth=0, cursor="hand2", takefocus=1,
        )
        self._pill_w = w
        self._pill_h = h
        self._font = font
        self._bg_item = self.create_image(0, 0, anchor="nw", state="hidden")
        self._txt_item = self.create_text(
            w / 2, h / 2, text="聚焦", font=font, fill=colors["accent"], anchor="center",
        )
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<FocusIn>", self._on_focus_in)
        self.bind("<FocusOut>", self._on_focus_out)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Return>", lambda _e: self._command())
        self.bind("<space>", lambda _e: self._command())
        self._draw()

    def _on_enter(self, _event: tk.Event) -> None:
        self._hovered = True
        self._draw()

    def _on_leave(self, _event: tk.Event) -> None:
        self._hovered = False
        self._pressed = False
        self._draw()

    def _on_focus_in(self, _event: tk.Event) -> None:
        self._focused = True
        self._draw()

    def _on_focus_out(self, _event: tk.Event) -> None:
        self._focused = False
        self._draw()

    def _on_press(self, _event: tk.Event) -> str:
        self._pressed = True
        self._draw()
        return "break"

    def _on_release(self, event: tk.Event) -> str:
        was_pressed = self._pressed
        self._pressed = False
        self._draw()
        if was_pressed and 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height():
            self._command()
        return "break"

    def set_theme(self, colors: Mapping[str, str]) -> None:
        self._colors = colors
        self._pill_key = None
        self.configure(bg=colors["card"])
        self._draw()

    def _draw(self) -> None:
        if not self.winfo_exists():
            return
        c = self._colors
        card_bg = c["card"]
        if self._pressed:
            fill: str | None = c.get("ghost_pressed", c["pressed"])
        elif self._hovered:
            fill = c.get("ghost_hover", c["hover"])
        elif self._focused:
            fill = card_bg
        else:
            fill = None
        outline = c["focus"] if self._focused else None
        if fill is not None or outline is not None:
            bg_fill = fill if fill is not None else card_bg
            key = (self._pill_w, self._pill_h, bg_fill, outline, card_bg)
            if key != self._pill_key or self._pill_photo is None:
                self._pill_photo = pill_photo(
                    self._pill_w, self._pill_h, fill=bg_fill, outline=outline, background=card_bg, master=self,
                )
                self._pill_key = key
            self.itemconfigure(self._bg_item, image=self._pill_photo, state="normal")
        else:
            self.itemconfigure(self._bg_item, state="hidden")
        self.itemconfigure(self._txt_item, fill=c["accent"])


def _build_active_indicator(
    app: Any, hdr: ttk.Frame, is_active: bool, focus_cb: Callable[[], None]
) -> tk.Widget:
    scale = _popup_scale(app, hdr)
    bundle = make_font_bundle(app, hdr)
    if is_active:
        lbl = _ActiveBadgePill(hdr, app.colors, app.font_family, scale=scale, bundle=bundle)
        lbl.pack(side="left", padx=(app.px(8), 0))
        return lbl
    focus_link = _FocusPillLink(hdr, app.colors, app.font_family, focus_cb, scale=scale, bundle=bundle)
    focus_link.pack(side="right", padx=(0, app.px(8)))
    return focus_link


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

    icon_refs: list[ImageTk.PhotoImage] = []
    p_icon = make_brand_icon_label(
        hdr, provider_brand_icon(item.provider), max(12, app.px(16)),
        colors=app.colors, bg_key="card", cursor="hand2",
    )
    if p_icon is not None:
        p_icon[0].pack(side="left", padx=(0, app.px(6)))
        p_icon[0].bind("<ButtonRelease-1>", lambda _e, cb=focus_cb: cb())
        icon_refs.append(p_icon[1])

    title_lbl = ttk.Label(hdr, text=plan_display_title(item), style="Section.TLabel", cursor="hand2")
    title_lbl.pack(side="left")
    title_lbl.bind("<ButtonRelease-1>", lambda _e, cb=focus_cb: cb())

    pill = StatusPill(hdr, app.colors, app.font_family, bg_key="card", height=20)
    pill_tone = _resolved_pill_tone(item, display)
    pill.set_status(display.status, pill_tone)
    pill.set_pulsing(pill_tone == "info")
    pill.pack(side="right")

    active_lbl = _build_active_indicator(app, hdr, is_active, focus_cb)
    hookup_btn = None
    if get_provider(item.provider).supports_claude_hookup:
        hookup_btn = ttk.Button(
            hdr, text="接入 Agent ▾", style="CardSecondary.TButton",
        )
        hookup_btn.configure(
            command=lambda b=hookup_btn, it=item: open_hookup_target_menu(
                app, b, lambda tid, s=it: apply_plan_to_hookup(app, s, tid, snapshot=s.snapshot)
            )
        )
        hookup_btn.pack(side="right", padx=(0, app.px(6)))

    scale = _popup_scale(app, frame)
    scale_key = round(scale, 3)
    bundle = make_font_bundle(app, frame)
    refs: dict[str, Any] = {
        "shape": (id(app.colors), scale_key, use_rings, item.provider, tuple(r.kind for r in display.readings)),
        "hdr": hdr,
        "title_lbl": title_lbl,
        "icon_refs": icon_refs,
        "active_lbl": active_lbl,
        "hookup_btn": hookup_btn,
        "is_active": is_active,
        "focus_cb": focus_cb,
        "pill": pill,
        "readings": [],
        "empty_lbl": None,
        "err_lbl": None,
    }
    card._overview_refs = refs

    if not display.readings:
        empty_lbl = ttk.Label(card.content, text=_empty_copy_for_item(item), style="CardMuted.TLabel")
        empty_lbl.pack(anchor="w")
        refs["empty_lbl"] = empty_lbl
        if item.error:
            err_style = "CardCaptionError.TLabel" if item.status == "error" else "CardCaptionWarning.TLabel"
            err_lbl = ttk.Label(
                card.content, text=" ".join(item.error.split()), style=err_style,
                wraplength=app.px(340), justify="left",
            )
            err_lbl.pack(anchor="w", pady=(app.px(4), 0))
            refs["err_lbl"] = err_lbl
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
                grid, radius=12, fill=slot_bg, outline=app.colors["border_subtle"],
                background=app.colors["card"], padding=(6, 8), fill_key=slot_key,
                bg_key="card", shadow=False, outline_key="border_subtle",
            )
            tile.grid(row=0, column=idx, sticky="nsew", padx=(0 if idx == 0 else app.px(6), 0))
            lbl_w = tk.Label(
                tile.content, text=window_label(reading), bg=slot_bg,
                fg=app.colors.get("text_secondary", app.colors["text"]),
                font=font_tuple(bundle, "caption_bold", scale), borderwidth=0,
            )
            lbl_w.pack(anchor="center")
            ring = QuotaRing(
                tile.content, app.px(POPUP_RING_COMPACT_SIZE), app.px(POPUP_RING_COMPACT_STROKE),
                slot_bg, bg_key=slot_key, colors=app.colors,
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
            ring.set_value_text(reading.value, val_color)
            caption = "\n".join(filter(None, (detail_caption(reading, unit), reading.forecast)))
            sum_fg = (
                app.colors[reading.tone] if reading.tone in ("warning", "error")
                else (app.colors["warning"] if reading.forecast else app.colors["muted"])
            )
            cap_lbl = tk.Label(
                tile.content, text=caption, bg=slot_bg, fg=sum_fg,
                font=font_tuple(bundle, "micro", scale), justify="center", wraplength=app.px(120), borderwidth=0,
            )
            if caption:
                cap_lbl.pack(anchor="center", fill="x")
            refs["readings"].append({
                "tile": tile, "lbl": lbl_w, "ring": ring, "cap_lbl": cap_lbl, "slot_bg": slot_bg,
            })
    else:
        HairlineSeam(card.content, app.colors).pack(fill="x", pady=(0, app.px(6)))
        for idx, reading in enumerate(display.readings):
            if idx > 0:
                HairlineSeam(card.content, app.colors).pack(fill="x", pady=app.px(4))
            row_f = ttk.Frame(card.content, style="Card.TFrame")
            row_f.pack(fill="x")
            row_f.columnconfigure(0, weight=1)
            lbl_w = ttk.Label(row_f, text=window_label(reading), style="CardSubhead.TLabel")
            lbl_w.grid(row=0, column=0, sticky="w")
            val_style = {"warning": "CardNumericWarning.TLabel", "error": "CardNumericError.TLabel"}.get(
                reading.tone, "CardNumeric.TLabel",
            )
            val_w = ttk.Label(row_f, text=reading.value, style=val_style)
            val_w.grid(row=0, column=1, sticky="e")
            overview = " · ".join(filter(None, (detail_caption(reading, unit), reading.forecast)))
            cap_style = (
                "CardCaptionError.TLabel" if reading.tone == "error"
                else "CardCaptionWarning.TLabel" if (reading.tone == "warning" or reading.forecast)
                else "CardCaption.TLabel"
            )
            cap_lbl = ttk.Label(
                row_f, text=overview, style=cap_style, wraplength=app.px(320), justify="left",
            )
            if overview:
                cap_lbl.grid(row=1, column=0, columnspan=2, sticky="w")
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
            refs["readings"].append({"lbl": lbl_w, "val": val_w, "cap_lbl": cap_lbl, "prog": prog})
    if item.error:
        err_style = "CardCaptionError.TLabel" if item.status == "error" else "CardCaptionWarning.TLabel"
        err_lbl = ttk.Label(
            card.content, text=" ".join(item.error.split()), style=err_style,
            wraplength=app.px(340), justify="left",
        )
        err_lbl.pack(anchor="w", pady=(app.px(5), 0))
        refs["err_lbl"] = err_lbl
    return card


def _update_overview_card(
    app: Any,
    card: RoundedPanel,
    item: MonitorViewState,
    display: Any,
    *,
    is_active: bool,
    use_rings: bool,
) -> None:
    refs = card._overview_refs
    refs["title_lbl"].configure(text=plan_display_title(item))
    if refs["is_active"] != is_active:
        refs["active_lbl"].destroy()
        refs["pill"].pack_forget()
        if refs.get("hookup_btn") is not None:
            refs["hookup_btn"].pack_forget()
        refs["pill"].pack(side="right")
        refs["active_lbl"] = _build_active_indicator(app, refs["hdr"], is_active, refs["focus_cb"])
        if refs.get("hookup_btn") is not None:
            refs["hookup_btn"].pack(side="right", padx=(0, app.px(6)))
        refs["is_active"] = is_active
    pill_tone = _resolved_pill_tone(item, display)
    refs["pill"].set_status(display.status, pill_tone)
    refs["pill"].set_pulsing(pill_tone == "info")

    if not display.readings:
        if refs["empty_lbl"] is not None:
            refs["empty_lbl"].configure(text=_empty_copy_for_item(item))
    else:
        unit = get_provider(item.provider).unit_label
        threshold = float(item.alert_threshold_percent)
        lowest_kind = (
            min(display.readings, key=lambda r: display_remaining(r.window)).kind if len(display.readings) > 1 else None
        )
        for idx, reading in enumerate(display.readings):
            r_ref = refs["readings"][idx]
            percent = display_remaining(reading.window)
            start_c, end_c = headroom_palette(app.colors, headroom_for_reading(reading, threshold))
            if use_rings:
                slot_key = "hud_slot_active" if reading.kind == lowest_kind else "hud_slot"
                slot_bg = app.colors.get(slot_key, app.colors["card"])
                if r_ref["slot_bg"] != slot_bg:
                    r_ref["slot_bg"] = slot_bg
                    r_ref["tile"]._fill_key = slot_key
                    r_ref["tile"].set_theme(app.colors)
                    secondary_fg = app.colors.get("text_secondary", app.colors["text"])
                    r_ref["lbl"].configure(bg=slot_bg, fg=secondary_fg)
                    r_ref["ring"]._bg_key = slot_key
                    r_ref["ring"].set_theme(app.colors)
                r_ref["lbl"].configure(
                    text=window_label(reading),
                    fg=app.colors.get("text_secondary", app.colors["text"]),
                )
                r_ref["ring"].set(
                    percent, app.colors["trough"], start_c, end_color=end_c, threshold=threshold,
                    show_ticks=False, show_tip=True, depleted_track=app.colors.get("depleted_trough"),
                    tick_color=app.colors.get("headroom_tick"),
                    threshold_color=headroom_threshold_color(app.colors, percent, threshold),
                )
                val_color = app.colors["text"] if reading.tone == "neutral" else app.colors[reading.tone]
                r_ref["ring"].set_value_text(reading.value, val_color)
                caption = "\n".join(filter(None, (detail_caption(reading, unit), reading.forecast)))
                sum_fg = (
                    app.colors[reading.tone] if reading.tone in ("warning", "error")
                    else (app.colors["warning"] if reading.forecast else app.colors["muted"])
                )
                r_ref["cap_lbl"].configure(text=caption, bg=slot_bg, fg=sum_fg)
                if caption and not r_ref["cap_lbl"].winfo_manager():
                    r_ref["cap_lbl"].pack(anchor="center", fill="x")
                elif not caption and r_ref["cap_lbl"].winfo_manager():
                    r_ref["cap_lbl"].pack_forget()
            else:
                r_ref["lbl"].configure(text=window_label(reading))
                val_style = {"warning": "CardNumericWarning.TLabel", "error": "CardNumericError.TLabel"}.get(
                    reading.tone, "CardNumeric.TLabel",
                )
                r_ref["val"].configure(text=reading.value, style=val_style)
                overview = " · ".join(filter(None, (detail_caption(reading, unit), reading.forecast)))
                cap_style = (
                    "CardCaptionError.TLabel" if reading.tone == "error"
                    else "CardCaptionWarning.TLabel" if (reading.tone == "warning" or reading.forecast)
                    else "CardCaption.TLabel"
                )
                r_ref["cap_lbl"].configure(text=overview, style=cap_style)
                if overview and not r_ref["cap_lbl"].winfo_manager():
                    r_ref["cap_lbl"].grid(row=1, column=0, columnspan=2, sticky="w")
                elif not overview and r_ref["cap_lbl"].winfo_manager():
                    r_ref["cap_lbl"].grid_remove()
                r_ref["prog"].set(
                    percent, end_c, start_c, threshold=threshold, show_ticks=True, show_tip=True,
                    depleted_trough=app.colors.get("depleted_trough"), tick_color=app.colors.get("headroom_tick"),
                    threshold_color=headroom_threshold_color(app.colors, percent, threshold),
                )

    if item.error:
        err_style = "CardCaptionError.TLabel" if item.status == "error" else "CardCaptionWarning.TLabel"
        err_text = " ".join(item.error.split())
        if refs["err_lbl"] is None:
            refs["err_lbl"] = ttk.Label(
                card.content, text=err_text, style=err_style,
                wraplength=app.px(340), justify="left",
            )
        else:
            refs["err_lbl"].configure(text=err_text, style=err_style)
        if not refs["err_lbl"].winfo_manager():
            refs["err_lbl"].pack(anchor="w", pady=(app.px(5 if display.readings else 4), 0))
    elif refs["err_lbl"] is not None and refs["err_lbl"].winfo_manager():
        refs["err_lbl"].pack_forget()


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
    scale_key = round(_popup_scale(app, frame), 3)
    sig = (
        id(app.colors),
        scale_key,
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
        app._all_plans_sig = sig
        existing: dict[str, RoundedPanel] = dict(getattr(app, "_all_plan_cards", ()))
        use_rings = quota_style == "ring"
        cards: list[tuple[str, RoundedPanel]] = []
        kept_ids: set[str] = set()
        reordered = False
        for item, display in displays:
            shape = (id(app.colors), scale_key, use_rings, item.provider, tuple(r.kind for r in display.readings))
            prev_card = existing.get(item.target_id)
            if (
                prev_card is not None
                and prev_card.winfo_exists()
                and getattr(prev_card, "_overview_refs", {}).get("shape") == shape
            ):
                _update_overview_card(
                    app, prev_card, item, display,
                    is_active=(item.target_id == active_id),
                    use_rings=use_rings,
                )
                cards.append((item.target_id, prev_card))
                kept_ids.add(item.target_id)
            else:
                if prev_card is not None and prev_card.winfo_exists():
                    prev_card.destroy()
                card = _render_overview_card(
                    app, frame, item, display,
                    is_active=(item.target_id == active_id),
                    use_rings=use_rings,
                    on_focus_plan=on_focus_plan,
                )
                cards.append((item.target_id, card))
                reordered = True
        for tid, old_card in existing.items():
            if tid not in kept_ids and old_card.winfo_exists():
                if hasattr(old_card, "_overview_refs"):
                    old_card._overview_refs["pill"].set_pulsing(False)
                old_card.destroy()
                reordered = True
        if reordered or [tid for tid, _ in cards] != [tid for tid, _ in getattr(app, "_all_plan_cards", ())]:
            for _tid, card in cards:
                card.pack_forget()
            for _tid, card in cards:
                card.pack(fill="x", pady=(0, app.px(8)))
        app._all_plan_cards = cards
