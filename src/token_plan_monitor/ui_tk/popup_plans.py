"""Multi-plan overview cards, switcher bar, menu builders, and history target sync."""
from __future__ import annotations

import logging
import tkinter as tk
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from tkinter import ttk
from typing import Any

from ..core.appearance import (
    POPUP_BAR_HEIGHT,
    POPUP_RING_COMPACT_SIZE,
    POPUP_RING_COMPACT_STROKE,
    AppearancePreferences,
    headroom_palette,
    headroom_threshold_color,
)
from ..core.models import MonitorViewState, QueryError
from ..core.plan_presentation import (
    disambiguate_titles,
    multi_plan_summary_rows,
    plan_display_title,
    plan_short_label,
    primary_quota_menu_action,
)
from ..core.plan_profiles import MultiPlanViewState
from ..core.presentation import (
    PLAN_LABELS,
    detail_caption,
    display_remaining,
    headroom_for_reading,
    history_plans,
    history_windows,
    quota_display,
    window_label,
    window_labels_for_state,
)
from ..providers import get_provider
from .popup_menu import MenuAction, MenuEntry, MenuSeparator
from .tk_containers import SegmentedBar
from .tk_select import FluentSelect
from .tk_surfaces import mix_color
from .tk_widgets import QuotaRing, RoundedPanel, RoundedProgress, StatusPill
from .win32_effects import freeze_widget_redraw

logger = logging.getLogger(__name__)


def wrap_multi_state(monitor: Any, fallback_state: MonitorViewState) -> MultiPlanViewState:
    """Read ``monitor.get_multi_state()`` or wrap a legacy single-state monitor cleanly."""
    getter = getattr(monitor, "get_multi_state", None)
    if callable(getter):
        try:
            multi = getter()
            if isinstance(multi, MultiPlanViewState) and multi.items:
                return multi
        except Exception:
            pass
    tid = fallback_state.target_id or fallback_state.account_id
    return MultiPlanViewState(
        items=(fallback_state,),
        active_target_id=tid,
        revision=fallback_state.revision,
        is_refreshing=fallback_state.is_refreshing,
        overview_mode="single",
    )


def sync_multi_state_with_single(
    multi_state: MultiPlanViewState | None,
    state: MonitorViewState,
) -> MultiPlanViewState:
    """Keep a cached MultiPlanViewState coherent when legacy ``_render_state(state)`` is called."""
    if multi_state is None or len(multi_state.items) <= 1:
        tid = state.target_id or state.account_id
        return MultiPlanViewState(
            items=(state,),
            accounts=multi_state.accounts if multi_state is not None else (),
            active_target_id=tid,
            revision=state.revision,
            is_refreshing=state.is_refreshing,
            overview_mode=multi_state.overview_mode if multi_state is not None else "single",
        )
    target_id = state.target_id or multi_state.active_target_id
    replaced = False
    next_items: list[MonitorViewState] = []
    for item in multi_state.items:
        if item.target_id == target_id and not replaced:
            next_items.append(state)
            replaced = True
        else:
            next_items.append(item)
    if not replaced:
        next_items[0] = state
    return replace(
        multi_state,
        items=tuple(next_items),
        active_target_id=target_id,
        revision=max(multi_state.revision, state.revision),
        is_refreshing=any(item.is_refreshing for item in next_items),
    )


def next_plan_target_id(multi_state: MultiPlanViewState | None, delta: int) -> str | None:
    """Return the next target_id wrapping around ``multi_state.items``."""
    if multi_state is None or len(multi_state.items) <= 1:
        return None
    items = multi_state.items
    active = multi_state.active_state
    active_id = active.target_id if active is not None else multi_state.active_target_id
    idx = next((i for i, item in enumerate(items) if item.target_id == active_id), 0)
    return items[(idx + delta) % len(items)].target_id


def build_plan_menu_items(
    multi_state: MultiPlanViewState | None,
    *,
    on_select_plan: Callable[[str], None] | None,
    card_plan_mode: str,
    on_toggle_card_mode: Callable[[], None] | None,
) -> list[MenuEntry]:
    """Build shared multi-plan switcher radio actions and stacked-card toggle for menus."""
    if multi_state is None or not multi_state.has_multiple:
        return []
    rows = multi_plan_summary_rows(multi_state)
    items: list[MenuEntry] = [MenuSeparator()]
    for row in rows:
        items.append(
            MenuAction(
                row.short_label,
                (lambda tid=row.target_id: on_select_plan(tid)) if on_select_plan is not None else None,
                key=f"plan:{row.target_id}",
                radio_selected=row.is_active,
                badge=row.lowest_text,
                enabled=on_select_plan is not None,
            )
        )
    if on_toggle_card_mode is not None:
        is_stacked = card_plan_mode == "stacked"
        items.append(
            MenuAction(
                "悬浮卡：多套餐同屏" if is_stacked else "悬浮卡：单套餐切换",
                on_toggle_card_mode,
                icon="card",
                checked=is_stacked,
            )
        )
    return items


def build_desktop_widget_menu_items(widget: Any) -> list[MenuEntry]:
    """Build Fluent context-menu entries for ``DesktopWidget``."""
    metered_state = getattr(widget, "_metered_state", None)
    items: list[MenuEntry] = [
        MenuAction("打开详细用量", widget.on_open, icon="details", primary=True),
    ]
    if metered_state and metered_state.accounts and getattr(widget, "on_mode_change", None) is not None:
        target = "plan" if getattr(widget, "_view_mode", "plan") == "metered" else "metered"
        label = "切换到套餐卡片" if target == "plan" else "切换到按量卡片"
        items.append(MenuAction(label, lambda m=target: widget.on_mode_change(m), icon="switch"))
    display = widget._display
    multi = getattr(widget, "_multi_state", None)
    card_mode = getattr(widget, "_card_plan_mode", "single")
    action_label, action_icon, action_enabled = primary_quota_menu_action(display, multi, card_plan_mode=card_mode)
    action_cb = widget.on_refresh if (action_icon == "refresh" and display.command == "check-credentials") else widget._quota_action
    items.append(MenuAction(action_label, action_cb, icon=action_icon, enabled=action_enabled))
    items.extend(
        build_plan_menu_items(
            multi,
            on_select_plan=getattr(widget, "on_select_plan", None),
            card_plan_mode=card_mode,
            on_toggle_card_mode=getattr(widget, "on_toggle_card_plan_mode", None),
        )
    )
    items.extend([
        MenuSeparator(),
        MenuAction("置顶显示", widget.toggle_topmost, icon="pin", checked=widget.topmost),
        MenuAction("隐藏桌面卡片", lambda: widget.set_visible(False), icon="hide"),
        MenuAction("设置", widget.on_settings, icon="settings"),
        MenuSeparator(),
        MenuAction("退出", widget.on_exit, icon="exit", danger=True),
    ])
    return items


def render_plan_switcher(
    app: Any,
    multi_state: MultiPlanViewState | None,
    overview_mode: str,
    on_select_mode: Callable[[str], None],
    on_select_target: Callable[[str], None],
) -> bool:
    """Render or hide the popup overview plan-switcher bar. Returns True when visible."""
    frame = getattr(app, "plan_switcher_frame", None)
    if frame is None:
        return False
    if multi_state is None or not multi_state.has_multiple:
        if frame.winfo_manager():
            frame.pack_forget()
        app._plan_switcher_sig = None
        return False

    items = multi_state.items
    active = multi_state.active_state
    active_id = active.target_id if active is not None else multi_state.active_target_id
    selected_key = "all" if overview_mode == "all" else active_id
    theme_name = getattr(getattr(app, "theme", None), "name", "")
    use_bar = len(items) <= 4
    sig = (
        use_bar,
        tuple((it.target_id, it.region, plan_short_label(it)) for it in items),
        theme_name,
        overview_mode if not use_bar else "",
    )

    if getattr(app, "_plan_switcher_sig", None) != sig:
        app._plan_switcher_sig = sig
        with freeze_widget_redraw(frame):
            for child in frame.winfo_children():
                child.destroy()
            app.plan_switcher_bar = None
            app.plan_switcher_combo = None
            if use_bar:
                options = [("all", f"全部 ({len(items)})"), *((it.target_id, plan_short_label(it)) for it in items)]

                def _on_pick(key: str) -> None:
                    if key == "all":
                        on_select_mode("all")
                    else:
                        on_select_target(key)

                bar = SegmentedBar(
                    frame,
                    app.colors,
                    app.font_family,
                    options,
                    selected_key=selected_key,
                    on_select=_on_pick,
                    variant="compact",
                    bg_key="surface",
                    proportional=True,
                )
                bar.pack(anchor="w")
                app.plan_switcher_bar = bar
            else:
                all_style = "Primary.TButton" if overview_mode == "all" else "Secondary.TButton"
                ttk.Button(
                    frame,
                    text=f"全部 ({len(items)})",
                    style=all_style,
                    command=lambda: on_select_mode("all"),
                ).pack(side="left", padx=(0, app.px(8)))
                labels = disambiguate_titles(
                    [plan_short_label(it) for it in items],
                    [it.target_id or it.region for it in items],
                )
                ids = [it.target_id for it in items]
                combo = FluentSelect(
                    frame, app.colors, app.font_family, state="readonly", values=labels, width=22,
                    bg_key="surface", compact=True,
                )
                cur_idx = ids.index(active_id) if active_id in ids else 0
                combo.current(cur_idx)

                def _on_combo(_event: tk.Event) -> None:
                    idx = combo.current()
                    if 0 <= idx < len(ids):
                        on_select_target(ids[idx])

                combo.bind("<<ComboboxSelected>>", _on_combo)
                combo.pack(side="left", fill="x", expand=True)
                app.plan_switcher_combo = combo
    elif use_bar and getattr(app, "plan_switcher_bar", None) is not None:
        app.plan_switcher_bar.set_selected(selected_key)
    elif not use_bar and getattr(app, "plan_switcher_combo", None) is not None:
        ids = [it.target_id for it in items]
        if active_id in ids:
            app.plan_switcher_combo.current(ids.index(active_id))

    if not frame.winfo_manager():
        children = app.content_frame.pack_slaves() if getattr(app, "content_frame", None) is not None else []
        if children:
            frame.pack(before=children[0], fill="x", pady=(0, app.px(8)))
        else:
            frame.pack(fill="x", pady=(0, app.px(8)))
    return True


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


def resolve_history_plan_state(win: Any, state: MonitorViewState) -> MonitorViewState:
    """Keep HistoryWindow pinned to ``selected_plan_target_id`` while present in ``multi_state``."""
    app = getattr(win, "app", None)
    multi = getattr(win, "multi_state", None)
    if multi is None and getattr(app, "_multi_state", None) is not None:
        multi = app._multi_state
        win.multi_state = multi
    selected_tid = getattr(win, "selected_plan_target_id", None)
    if selected_tid and isinstance(multi, MultiPlanViewState):
        chosen = multi.find_item(selected_tid)
        if chosen is not None:
            return state if state.target_id == selected_tid else chosen
        win.selected_plan_target_id = None
    return state


def sync_history_plan_account_selector(win: Any, multi_state: MultiPlanViewState | None) -> bool:
    """Populate and show/hide the multi-plan account selector in ``HistoryWindow``."""
    sel = getattr(win, "plan_account_selector", None)
    if sel is None:
        return False
    if multi_state is None or len(multi_state.items) <= 1:
        win.plan_account_choices = []
        sel.pack_forget()
        return False
    items = multi_state.items
    win.plan_account_choices = [item.target_id for item in items]
    sel.configure(values=disambiguate_titles(
        [plan_display_title(item) for item in items], [item.target_id or item.region for item in items],
    ))
    current_tid = win.state.target_id
    idx = win.plan_account_choices.index(current_tid) if current_tid in win.plan_account_choices else 0
    sel.current(idx)
    sel.pack(side="left", padx=(0, win.px(8)))
    return True


def handle_history_plan_account_select(win: Any) -> None:
    """Switch ``HistoryWindow`` to the selected plan target."""
    sel = getattr(win, "plan_account_selector", None)
    multi = getattr(win, "multi_state", None)
    if sel is None or multi is None:
        return
    idx = sel.current()
    choices = getattr(win, "plan_account_choices", ())
    if 0 <= idx < len(choices):
        target_id = choices[idx]
        item = multi.find_item(target_id)
        if item is not None:
            win.selected_plan_target_id = target_id
            win.render(item)


def sync_history_plan_filters(win: Any, state: MonitorViewState) -> str | None:
    """Sync multi-plan account, plan, and window filter comboboxes in ``HistoryWindow``."""
    has_acct_sel = sync_history_plan_account_selector(win, getattr(win, "multi_state", None))
    win.plan_choices = history_plans(state)
    plan = win.plan if win.plan in win.plan_choices else win.plan_choices[0] if win.plan_choices else None
    win.kind_choices = history_windows(state, plan)
    if win.kind not in win.kind_choices:
        win.kind = win.kind_choices[0] if win.kind_choices else None
    kind_labels = window_labels_for_state(state)
    for selector, choices, selected, labels in (
        (win.plan_selector, win.plan_choices, plan, PLAN_LABELS),
        (win.kind_selector, win.kind_choices, win.kind, kind_labels),
    ):
        selector.configure(values=[labels.get(item, item) for item in choices])
        if selected:
            selector.current(choices.index(selected))
        if len(choices) > 1:
            selector.pack(side="left", padx=(0, win.px(8)))
        else:
            selector.pack_forget()
    if has_acct_sel or len(win.plan_choices) > 1 or len(win.kind_choices) > 1:
        win.filters.pack(anchor="w", pady=(win.px(6), 0))
    else:
        win.filters.pack_forget()
    return plan


def select_plan_target_action(
    app: Any, target_id: str, *, switch_overview_to_single: bool = False
) -> None:
    """Switch active monitored plan target and re-render all Windows surfaces."""
    try:
        if switch_overview_to_single and hasattr(app.monitor, "set_overview_mode"):
            app.monitor.set_overview_mode("single")
        if hasattr(app.monitor, "set_active_target"):
            multi = app.monitor.set_active_target(target_id)
        else:
            multi = replace(
                app._multi_state,
                active_target_id=target_id,
                overview_mode="single" if switch_overview_to_single else app._multi_state.overview_mode,
            )
    except QueryError as exc:
        logger.warning("Failed to switch active plan target: %s", exc.message)
        return
    if switch_overview_to_single:
        app._overview_mode = "single"
        if multi.overview_mode != "single":
            multi = replace(multi, overview_mode="single")
    app._render_multi_state(multi)


def set_overview_plan_mode_action(app: Any, mode: str) -> None:
    """Toggle popup overview between ``all`` plans and ``single`` plan mode."""
    if hasattr(app.monitor, "set_overview_mode"):
        try:
            app.monitor.set_overview_mode(mode)
        except QueryError as exc:
            logger.warning("Failed to persist overview plan mode: %s", exc.message)
            return
    app._overview_mode = mode
    app._multi_state = replace(app._multi_state, overview_mode=mode)
    app._render_popup()


def set_card_plan_mode_action(app: Any, mode: str, *, persist: bool = True) -> None:
    """Update floating card plan display mode (``single`` vs ``stacked``) and persist."""
    if mode == app.card_plan_mode and not persist:
        return
    if persist:
        try:
            app.storage.save_appearance(AppearancePreferences(app.theme_mode, app.quota_style, mode))
        except QueryError as exc:
            logger.warning("Failed to persist card plan mode: %s", exc.message)
            show_msg = getattr(app, "show_form_message", None) or getattr(
                getattr(app, "_settings_dialog", None), "show_form_message", None,
            )
            if callable(show_msg):
                show_msg(exc.message)
            return
    app.card_plan_mode = mode
    dialog = getattr(app, "_settings_dialog", None)
    var = getattr(dialog, "card_plan_mode_var", None) if dialog is not None else None
    if var is not None:
        try:
            var.set(mode)
        except tk.TclError:
            pass
    if app.desktop_widget is not None and hasattr(app.desktop_widget, "set_card_plan_mode"):
        app.desktop_widget.set_card_plan_mode(mode)
    app._update_tray_menu()
