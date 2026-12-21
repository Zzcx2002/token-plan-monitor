"""Multi-plan overview cards, switcher bar, menu builders, and history target sync."""
from __future__ import annotations

import logging
import tkinter as tk
from collections.abc import Callable
from dataclasses import replace
from tkinter import ttk
from typing import Any

from ..core.appearance import AppearancePreferences
from ..core.brand_icons import provider_brand_icon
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
    history_plans,
    history_windows,
    window_labels_for_state,
)
from ..metered.presentation import has_multiple_metered_accounts
from .popup_menu import MenuAction, MenuEntry, MenuSeparator
from .popup_plans_overview import clear_all_plans_overview as clear_all_plans_overview
from .popup_plans_overview import render_all_plans_overview as render_all_plans_overview
from .tk_containers import SegmentedBar
from .tk_select import FluentSelect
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
            logger.debug("monitor.get_multi_state() failed; falling back to single state", exc_info=True)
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
                brand_icon=provider_brand_icon(row.provider),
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


def build_metered_card_menu_items(
    metered_state: Any,
    *,
    card_metered_mode: str,
    on_toggle_card_metered_mode: Callable[[], None] | None,
) -> list[MenuEntry]:
    """Build stacked vs compact toggle item when multiple metered accounts are enabled."""
    if not has_multiple_metered_accounts(metered_state) or on_toggle_card_metered_mode is None:
        return []
    is_stacked = card_metered_mode == "stacked"
    return [
        MenuAction(
            "按量卡：多余额同屏" if is_stacked else "按量卡：紧凑汇总",
            on_toggle_card_metered_mode,
            icon="card",
            checked=is_stacked,
        )
    ]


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
    multi = getattr(widget, "_multi_state", None)
    card_mode = getattr(widget, "_card_plan_mode", "single")
    if getattr(widget, "_view_mode", "plan") == "metered":
        has_accounts = bool(metered_state is not None and getattr(metered_state, "accounts", ()))
        if not has_accounts:
            action_label, action_icon, action_enabled = ("配置按量 API", "settings", True)
        elif bool(getattr(metered_state, "is_refreshing", False)):
            action_label, action_icon, action_enabled = ("刷新中…", "refresh", False)
        else:
            action_label, action_icon, action_enabled = ("刷新按量数据", "refresh", True)
        action_cb = widget._quota_action
    else:
        display = widget._display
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
    metered_items = build_metered_card_menu_items(
        metered_state,
        card_metered_mode=getattr(widget, "_card_metered_mode", "stacked"),
        on_toggle_card_metered_mode=getattr(widget, "on_toggle_card_metered_mode", None),
    )
    if metered_items:
        if not (multi is not None and multi.has_multiple):
            items.append(MenuSeparator())
        items.extend(metered_items)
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
        tuple((it.target_id, it.provider, it.region, plan_short_label(it)) for it in items),
        theme_name,
    )

    if getattr(app, "_plan_switcher_sig", None) != sig:
        app._plan_switcher_sig = sig
        with freeze_widget_redraw(frame):
            for child in frame.winfo_children():
                child.destroy()
            app.plan_switcher_bar = None
            app.plan_switcher_combo = None
            app.plan_switcher_all_btn = None
            if use_bar:
                short_labels = disambiguate_titles(
                    [plan_short_label(it) for it in items],
                    [it.target_id or it.region for it in items],
                )
                options = [("all", f"全部 ({len(items)})"), *zip((it.target_id for it in items), short_labels)]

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
                    icons={it.target_id: provider_brand_icon(it.provider) for it in items},
                )
                bar.pack(fill="x", expand=True)
                app.plan_switcher_bar = bar
            else:
                all_style = "ToggleActive.TButton" if overview_mode == "all" else "ToggleSecondary.TButton"
                all_btn = ttk.Button(
                    frame,
                    text=f"全部 ({len(items)})",
                    style=all_style,
                    command=lambda: on_select_mode("all"),
                )
                all_btn.pack(side="left", padx=(0, app.px(8)))
                app.plan_switcher_all_btn = all_btn
                labels = disambiguate_titles(
                    [plan_short_label(it) for it in items],
                    [it.target_id or it.region for it in items],
                )
                ids = [it.target_id for it in items]
                combo = FluentSelect(
                    frame, app.colors, app.font_family, state="readonly", values=labels, width=22,
                    icons=[provider_brand_icon(it.provider) for it in items],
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
        all_btn = getattr(app, "plan_switcher_all_btn", None)
        if all_btn is not None:
            all_style = "ToggleActive.TButton" if overview_mode == "all" else "ToggleSecondary.TButton"
            if str(all_btn.cget("style")) != all_style:
                all_btn.configure(style=all_style)
        ids = [it.target_id for it in items]
        if active_id in ids:
            app.plan_switcher_combo.current(ids.index(active_id))

    if not frame.winfo_manager():
        children = app.content_frame.pack_slaves() if getattr(app, "content_frame", None) is not None else []
        if children:
            frame.pack(before=children[0], fill="x", padx=app.px(7), pady=(0, app.px(6)))
        else:
            frame.pack(fill="x", padx=app.px(7), pady=(0, app.px(6)))
    return True


def multi_state_render_sig(multi: MultiPlanViewState) -> tuple[Any, ...]:
    """Full structural signature for deduplicating ``_render_multi_state`` echoes."""
    return (
        multi.active_target_id,
        multi.overview_mode,
        multi.revision,
        multi.is_refreshing,
        tuple(
            (
                it.target_id,
                it.revision,
                it.status,
                it.is_refreshing,
                it.error,
                it.error_category,
                it.last_attempt_at,
                it.snapshot,
                it.alert_threshold_percent,
                it.account_label,
                it.snapshot_from_cache,
                it.unassigned_history,
                it.trends,
                len(it.history),
                it.attempt_id,
            )
            for it in multi.items
        ),
    )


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
    cfg: dict[str, Any] = {
        "values": disambiguate_titles(
            [plan_display_title(item) for item in items], [item.target_id or item.region for item in items],
        ),
    }
    if hasattr(sel, "_icons"):
        cfg["icons"] = [provider_brand_icon(item.provider) for item in items]
    sel.configure(**cfg)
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
    win.plan = plan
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
        if hasattr(type(app.monitor), "switch_plan_view"):
            multi = app.monitor.switch_plan_view(
                target_id,
                overview_mode="single" if switch_overview_to_single else None,
                persist_async=True,
            )
        else:
            if (
                switch_overview_to_single
                and getattr(app, "_overview_mode", "single") != "single"
                and hasattr(app.monitor, "set_overview_mode")
            ):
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
    if mode == getattr(app, "_overview_mode", None) and app._multi_state.overview_mode == mode:
        return
    prev_multi = app._multi_state
    if hasattr(type(app.monitor), "switch_plan_view"):
        try:
            multi = app.monitor.switch_plan_view(overview_mode=mode, persist_async=True)
        except QueryError as exc:
            logger.warning("Failed to persist overview plan mode: %s", exc.message)
            return
        next_multi = multi if multi.overview_mode == mode else replace(multi, overview_mode=mode)
        if multi_state_render_sig(replace(prev_multi, overview_mode=mode)) != multi_state_render_sig(next_multi):
            app._render_multi_state(next_multi)
            return
        app._overview_mode = mode
        app._multi_state = next_multi
    else:
        if hasattr(app.monitor, "set_overview_mode"):
            try:
                app.monitor.set_overview_mode(mode)
            except QueryError as exc:
                logger.warning("Failed to persist overview plan mode: %s", exc.message)
                return
        app._overview_mode = mode
        app._multi_state = replace(prev_multi, overview_mode=mode)
    if hasattr(app, "_record_multi_state_sig"):
        app._record_multi_state_sig(app._multi_state)
    app._render_popup()


def set_card_plan_mode_action(app: Any, mode: str, *, persist: bool = True) -> None:
    """Update floating card plan display mode (``single`` vs ``stacked``) and persist."""
    if mode == app.card_plan_mode and not persist:
        return
    if persist:
        try:
            app.storage.save_appearance(
                AppearancePreferences(
                    app.theme_mode, app.quota_style, mode, getattr(app, "card_metered_mode", "stacked"),
                )
            )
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
    app.tray_ctrl._update_tray_menu()


def set_card_metered_mode_action(app: Any, mode: str, *, persist: bool = True) -> None:
    """Update floating card metered display mode (``summary`` vs ``stacked``) and persist."""
    if mode == getattr(app, "card_metered_mode", "stacked") and not persist:
        return
    if persist:
        try:
            app.storage.save_appearance(
                AppearancePreferences(
                    app.theme_mode, app.quota_style, getattr(app, "card_plan_mode", "single"), mode,
                )
            )
        except QueryError as exc:
            logger.warning("Failed to persist card metered mode: %s", exc.message)
            show_msg = getattr(app, "show_form_message", None) or getattr(
                getattr(app, "_settings_dialog", None), "show_form_message", None,
            )
            if callable(show_msg):
                show_msg(exc.message)
            return
    app.card_metered_mode = mode
    dialog = getattr(app, "_settings_dialog", None)
    var = getattr(dialog, "card_metered_mode_var", None) if dialog is not None else None
    if var is not None:
        try:
            var.set(mode)
        except tk.TclError:
            pass
    if app.desktop_widget is not None and hasattr(app.desktop_widget, "set_card_metered_mode"):
        app.desktop_widget.set_card_metered_mode(mode)
    app.tray_ctrl._update_tray_menu()
