"""Multi-plan overview and plan-switcher renderers for the macOS details window."""
from __future__ import annotations

from datetime import UTC, datetime

import AppKit as A

from ..agent.presentation import agent_menu_entries
from ..core.brand_icons import provider_brand_icon
from ..core.plan_presentation import (
    latest_plan_updated_text,
    multi_plan_menu_entries,
    multi_plan_summary_rows,
    plan_aggregate_status_meta,
    plan_display_title,
    plan_short_label,
    primary_quota_menu_action,
    resolved_plan_status,
)
from ..core.presentation import display_remaining, format_datetime, lowest_windows, menu_lines, quota_display
from ..core.provider_constants import is_keyless_auth_mode
from ..metered.presentation import has_multiple_metered_accounts, metered_menu_entries
from ..providers import get_provider
from . import theme as T
from .brand_icons import add_brand_icon, set_menu_item_brand_icon, set_segment_brand_icon
from .details_quota import render_bar_row, render_ring_grid
from .hookup_source_bar import apply_plan_to_hookup, toggle_mimo_reuse
from .widgets import (
    SECONDARY,
    TITLE,
    FocusButton,
    KeyboardSegments,
    StatusPill,
    button,
    card_surface,
    disambiguate_titles,
    label,
    rect,
    set_popup_titles,
    text_label,
)

MAX_SEGMENTS_PLANS = 4


def plan_overview_header_meta(multi_state, active_state, now: datetime | None = None):
    """Return ``(title, pill_text, pill_tone, updated_text, refresh_enabled)``."""
    now = now or datetime.now(UTC)
    title = f"多套餐总览（{multi_state.item_count}）"
    pill_text, pill_tone = plan_aggregate_status_meta(multi_state, now=now)
    focus_label = plan_short_label(active_state) if active_state is not None else "—"
    updated_text = f"共监控 {multi_state.item_count} 个套餐 · 当前聚焦：{focus_label}"
    freshest = latest_plan_updated_text(multi_state)
    if freshest:
        updated_text = f"{updated_text} · {freshest}"
    has_configured = any(item.status != "unconfigured" for item in multi_state.items)
    return title, pill_text, pill_tone, updated_text, (has_configured and not multi_state.is_refreshing)


def render_plan_switcher(ctrl, content, y: float, card_width: float, multi_state) -> float:
    """Render top multi-plan switcher (segmented control <=4 plans, popup >4 plans)."""
    items = multi_state.items
    if len(items) <= 1:
        ctrl.details_plan_switcher = None
        ctrl._details_plan_switcher_targets = []
        return y

    active_state = multi_state.active_state
    active_id = active_state.target_id if active_state is not None else multi_state.active_target_id
    targets = [None, *(item.target_id for item in items)]
    ctrl._details_plan_switcher_targets = targets
    if multi_state.overview_mode == "all":
        selected_idx = 0
    else:
        selected_idx = next(
            (idx + 1 for idx, item in enumerate(items) if item.target_id == active_id),
            1,
        )

    if len(items) <= MAX_SEGMENTS_PLANS:
        labels = disambiguate_titles(
            [f"全部 ({len(items)})", *(plan_short_label(item) for item in items)],
            [None, *(item.account_id or item.target_id for item in items)],
        )
        switcher = KeyboardSegments.alloc().initWithFrame_(rect(T.PAGE_INSET, y, card_width, 28))
        switcher.setSegmentCount_(len(labels))
        seg_w = max(24.0, (card_width - 8.0) / len(labels))
        for idx, title in enumerate(labels):
            switcher.setLabel_forSegment_(title, idx)
            switcher.setWidth_forSegment_(seg_w, idx)
        for idx, item in enumerate(items):
            set_segment_brand_icon(switcher, idx + 1, provider_brand_icon(item.provider), size=13.0)
        switcher.setSelectedSegment_(selected_idx)
    else:
        titles = disambiguate_titles(
            [f"全部 ({len(items)})", *(plan_display_title(item) for item in items)],
            [None, *(item.account_id or item.target_id for item in items)],
        )
        switcher = A.NSPopUpButton.alloc().initWithFrame_pullsDown_(
            rect(T.PAGE_INSET, y, card_width, 28), False,
        )
        set_popup_titles(
            switcher,
            titles,
            selected_idx,
            icon_ids=[None, *(provider_brand_icon(item.provider) for item in items)],
        )

    switcher.setTarget_(ctrl.actions)
    switcher.setAction_("planSegmentChanged:")
    switcher.setIdentifier_("plan-switcher")
    switcher.setAccessibilityLabel_("切换套餐视图")
    content.addSubview_(switcher)
    ctrl.details_plan_switcher = switcher
    return y + 28 + T.ROW_GAP


def read_plan_switcher_selection(ctrl, sender=None) -> tuple[bool, str | None]:
    """Read selected target id (or ``None`` for overview 'all') from switcher control."""
    control = sender if sender is not None else getattr(ctrl, "details_plan_switcher", None)
    targets = getattr(ctrl, "_details_plan_switcher_targets", None) or []
    if control is None or not targets:
        return False, None
    if hasattr(control, "selectedSegment"):
        idx = int(control.selectedSegment())
    elif hasattr(control, "indexOfSelectedItem"):
        idx = int(control.indexOfSelectedItem())
    else:
        return False, None
    if not 0 <= idx < len(targets):
        return False, None
    return True, targets[idx]


def render_all_plans_document(
    ctrl,
    content,
    content_width: float,
    width: float,
    y: float,
    multi_state,
    now: datetime | None = None,
    *,
    prev_rings: dict | None = None,
    new_rings: dict | None = None,
    animate_rings: bool = False,
    visible: bool | None = None,
) -> float:
    """Stack one Bento card section per monitored plan target."""
    now = now or datetime.now(UTC)
    prev_rings = prev_rings or {}
    new_rings = new_rings if new_rings is not None else {}
    is_visible = bool(ctrl.details.isVisible() if visible is None else visible)
    card_w = max(1, content_width - T.PAGE_INSET)
    active_state = multi_state.active_state
    active_id = active_state.target_id if active_state is not None else multi_state.active_target_id
    x = T.PAGE_INSET + T.GUTTER

    for item in multi_state.items:
        start_y = y
        y += T.CARD_PAD
        item_display = quota_display(item, now=now)
        is_active = bool(item.target_id and item.target_id == active_id)
        title = plan_display_title(item)
        status_text, status_role = resolved_plan_status(item, item_display)

        right_edge = x + width
        if is_active:
            badge_w = 58.0
            badge_x = right_edge - badge_w
            badge = T.surface(content, badge_x, y + 1, badge_w, 18, fill="info-tint", corner="pill", behind=False)
            b_lbl = text_label(badge, "桌面主卡", 0, 1, badge_w, size=10.0, bold=True, color=T.tone("info"))
            b_lbl.setAlignment_(A.NSTextAlignmentCenter)
            b_lbl.setMaximumNumberOfLines_(1)
            right_edge = badge_x - 6.0
        else:
            focus_w = 54.0
            focus_x = right_edge - focus_w
            focus_btn = button(
                content, "聚焦", focus_x, y - 1, focus_w,
                ctrl.actions, f"focus-plan:{item.target_id}",
                view_type=FocusButton, bezel="recessed", height=22,
            )
            focus_btn.setFont_(T.sized_font(11.5, "medium"))
            focus_btn.setAccessibilityLabel_(f"聚焦查看 {title}")
            right_edge = focus_x - 6.0

        if get_provider(item.provider).supports_claude_hookup:
            hk_w = 82.0
            hk_x = right_edge - hk_w
            pt = getattr(item.snapshot, "plan_type", "") if item.snapshot is not None else ""
            hk_btn = button(
                content, "接入 Agent ▾", hk_x, y - 1, hk_w,
                ctrl.actions, f"hookup-menu:{item.provider}:{item.account_id}:{pt}",
                view_type=FocusButton, bezel="recessed", height=22,
            )
            hk_btn.setFont_(T.sized_font(11.0, "medium"))
            right_edge = hk_x - 6.0

        pill = StatusPill.alloc().initWithFrame_(rect(right_edge - 80, y, 80, 20))
        pill_w = pill.set_status(status_text, status_role)
        pill_x = max(x + 90.0, right_edge - pill_w)
        pill.setFrame_(rect(pill_x, y, pill_w, 20))
        content.addSubview_(pill)
        pill.set_pulsing(status_role == "info" and is_visible)
        if not hasattr(ctrl, "_details_document_pills"):
            ctrl._details_document_pills = []
        ctrl._details_document_pills.append(pill)

        title_right = pill_x - 6.0
        p_icon = add_brand_icon(content, provider_brand_icon(item.provider), x, y + 2, 16)
        title_x = x + 22 if p_icon is not None else x
        title_w = max(1.0, title_right - title_x)
        title_lbl = text_label(
            content, title, title_x, y, title_w, role="kind", bold=True,
        )
        title_lbl.setMaximumNumberOfLines_(1)
        title_lbl.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        title_lbl.setToolTip_(title)
        if item.target_id:
            hit_btn = FocusButton.alloc().initWithFrame_(rect(x, y - 1, max(24.0, title_right - x), 22.0))
            hit_btn.setTitle_("")
            hit_btn.setBordered_(False)
            hit_btn.setTransparent_(True)
            hit_btn.setTarget_(ctrl.actions)
            hit_btn.setAction_("menuAction:")
            hit_btn.setIdentifier_(f"focus-plan:{item.target_id}")
            hit_btn.setToolTip_(f"点击聚焦查看 {title}")
            hit_btn.setAccessibilityLabel_(f"聚焦查看 {title}")
            content.addSubview_(hit_btn)
        y += max(22.0, title_lbl.frame().size.height) + 4.0

        if item.error:
            err_color = T.tone("error") if item.status == "error" else T.tone("warning")
            y += label(content, item.error, x, y, width, role="caption", color=err_color) + 4.0

        spec = get_provider(item.provider)
        unit = spec.unit_label
        lowest = lowest_windows(item)
        threshold = float(item.alert_threshold_percent)
        key_prefix = f"{item.target_id}:"
        scoped_prev = {
            k[len(key_prefix):]: v for k, v in prev_rings.items() if k.startswith(key_prefix)
        }

        if item_display.readings:
            if ctrl.quota_style == "ring":
                scoped_new: dict[str, float] = {}
                y += 4.0
                y = render_ring_grid(
                    content, x, y, width, item_display.readings,
                    lowest=lowest, unit=unit, threshold=threshold,
                    animate_rings=animate_rings, prev_rings=scoped_prev, new_rings=scoped_new,
                )
                for kind, val in scoped_new.items():
                    new_rings[f"{key_prefix}{kind}"] = val
                y += 4.0
            else:
                for idx, row in enumerate(item_display.readings):
                    if idx:
                        T.surface(content, x, y, width, T.SEAM_HEIGHT, fill="seam")
                        y += T.SEAM_HEIGHT + 4.0
                    y = render_bar_row(
                        content, x, y, width, row,
                        is_lowest=(row.kind in lowest and len(item_display.readings) > 1),
                        unit=unit, threshold=threshold,
                        animate_ring=animate_rings and row.kind in scoped_prev,
                        prev_ring_percent=scoped_prev.get(row.kind),
                    )
                    new_rings[f"{key_prefix}{row.kind}"] = display_remaining(row.window)
        else:
            if item.status == "unconfigured":
                if is_keyless_auth_mode(spec.auth_mode):
                    empty_text = (
                        "确保 Codex CLI 已登录，或点击下方「立即刷新」重新探测。"
                        if spec.auth_mode == "local_cli"
                        else f"确保 {item.provider_label} 本地客户端已运行并登录，或点击下方「立即刷新」重新探测。"
                    )
                elif spec.auth_mode == "api_key":
                    empty_text = f"添加{item.provider_label}的 Token Plan API Key 后即可查看套餐余量。"
                else:
                    empty_text = f"添加{item.provider_label}账号的 AK/SK 后即可查看套餐余量。"
            elif item.status == "error":
                empty_text = "暂时无法获取用量，可使用下方操作恢复查询。"
            elif item.is_refreshing:
                empty_text = "正在查询套餐余量…"
            else:
                empty_text = "尚未获取套餐余量。"
            y += label(content, empty_text, x, y, width, role="detail", color=SECONDARY) + 4.0

        if item_display.updated:
            upd = text_label(
                content, item_display.updated, x, y + 2.0, width,
                role="caption", color=SECONDARY, numeric=True,
            )
            upd.setMaximumNumberOfLines_(1)
            upd.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
            if item.snapshot is not None:
                upd.setToolTip_(format_datetime(item.snapshot.queried_at))
            y += upd.frame().size.height + 2.0

        y += T.CARD_PAD - 2
        card = card_surface(content, start_y, card_w, y - start_y, x=T.PAGE_INSET)
        if is_active:
            card.border_role = "accent"
            card.border_width = 1.0
            card.setNeedsDisplay_(True)
        y += T.ROW_GAP

    return y + 2.0


def build_status_menu(ui, *, include_details: bool = True):
    """Build native macOS status-bar / desktop-card context menu."""
    menu = A.NSMenu.alloc().initWithTitle_(TITLE)
    menu.setAutoenablesItems_(False)
    agent_prefs = getattr(ui, "agent_preferences", None)
    agent_enabled = bool(agent_prefs is not None and getattr(agent_prefs, "enabled", False))
    agent_snap = getattr(ui, "agent_snapshot", None) if agent_enabled else None
    if ui.multi_state.has_multiple:
        summary_entries = multi_plan_menu_entries(
            ui.multi_state, extra_entries=agent_menu_entries(agent_snap)
        )
    else:
        plan_lines = menu_lines(ui.state)
        summary_entries = [
            *((line, provider_brand_icon(ui.state.provider) if idx == 0 else None) for idx, line in enumerate(plan_lines)),
            *(agent_menu_entries(agent_snap) if agent_snap is not None else ()),
        ]
    for line, brand_id in summary_entries:
        item = menu.addItemWithTitle_action_keyEquivalent_(line, None, "")
        item.setEnabled_(False)
        set_menu_item_brand_icon(item, brand_id, size=14.0)
    for idx, (line, brand_id) in enumerate(metered_menu_entries(ui.metered_state)):
        item = menu.addItemWithTitle_action_keyEquivalent_(line, None, "")
        item.setEnabled_(False)
        set_menu_item_brand_icon(
            item,
            brand_id,
            size=14.0,
            fallback_symbol="network" if (idx > 0 and not brand_id) else None,
        )
    menu.addItem_(A.NSMenuItem.separatorItem())
    add_multi_plan_menu_items(menu, ui)
    add_multi_metered_menu_items(menu, ui)
    has_metered = bool(getattr(ui, "metered_state", None) and ui.metered_state.accounts)
    is_metered = getattr(ui, "view_mode", "plan") == "metered"
    if has_metered or is_metered:
        switch_title = "切换到套餐卡片" if is_metered else "切换到按量卡片"
        switch_cmd = "mode-plan" if is_metered else "mode-metered"
        sw_item = menu.addItemWithTitle_action_keyEquivalent_(switch_title, "menuAction:", "")
        sw_item.setTarget_(ui.actions)
        sw_item.setRepresentedObject_(switch_cmd)
    if is_metered:
        m_state = getattr(ui, "metered_state", None)
        m_refreshing = bool(getattr(m_state, "is_refreshing", False))
        if m_refreshing:
            primary_label, primary_cmd, primary_enabled = "刷新中…", "metered-refresh", False
        elif has_metered:
            primary_label, primary_cmd, primary_enabled = "刷新按量数据", "metered-refresh", True
        else:
            primary_label, primary_cmd, primary_enabled = "配置按量 API", "open-metered-settings", True
    else:
        primary_label, primary_icon, primary_enabled = primary_quota_menu_action(
            ui.display, ui.multi_state, card_plan_mode=getattr(ui, "card_plan_mode", "single"),
        )
        primary_cmd = "refresh" if primary_icon == "refresh" else ui.display.command
    entries = (
        (primary_label, primary_cmd),
        ("按量监控", "open-metered-details"),
        ("Token 统计", "token-stats"),
        ("按量设置…", "open-metered-settings"),
        ("桌面卡片", "card"),
        ("Agent 灵动岛", "agent-island"),
        ("灵动岛选项", "island-options"),
        ("显示模式", "display-mode"),
        ("卡片置顶", "topmost"),
        ("设置…", "settings"),
        ("退出", "exit"),
    )
    if include_details:
        entries = (("打开用量详情", "details"), ("用量历史", "history")) + entries
    for title, command in entries:
        item = menu.addItemWithTitle_action_keyEquivalent_(
            title, "menuAction:", "q" if command == "exit" else "",
        )
        item.setTarget_(ui.actions)
        item.setRepresentedObject_(command)
        if command == "display-mode":
            modes = A.NSMenu.alloc().initWithTitle_(title)
            modes.setAutoenablesItems_(False)
            for mode_title, mode_command, desktop in (
                ("悬浮卡片", "floating-mode", False), ("桌面组件", "desktop-mode", True),
            ):
                mode_item = modes.addItemWithTitle_action_keyEquivalent_(mode_title, "menuAction:", "")
                mode_item.setTarget_(ui.actions)
                mode_item.setRepresentedObject_(mode_command)
                mode_item.setState_(
                    A.NSControlStateValueOn if ui.preferences.desktop_mode == desktop else A.NSControlStateValueOff
                )
            item.setSubmenu_(modes)
        if command == "island-options":
            from .agent_island_view import populate_island_display_submenu

            opts = A.NSMenu.alloc().initWithTitle_(title)
            opts.setAutoenablesItems_(False)
            prefs = getattr(ui, "agent_preferences", None)
            for opt_title, opt_cmd, checked in (
                ("切换桌面时跟随显示", "island-follow-space", bool(getattr(prefs, "island_follow_active_space", True))),
                ("全屏时自动隐藏", "island-hide-fullscreen", bool(getattr(prefs, "island_hide_in_fullscreen", False))),
            ):
                opt_item = opts.addItemWithTitle_action_keyEquivalent_(opt_title, "menuAction:", "")
                opt_item.setTarget_(ui.actions)
                opt_item.setRepresentedObject_(opt_cmd)
                opt_item.setState_(A.NSControlStateValueOn if checked else A.NSControlStateValueOff)
            opts.addItem_(A.NSMenuItem.separatorItem())
            disp_menu = A.NSMenu.alloc().initWithTitle_("显示屏幕")
            populate_island_display_submenu(
                disp_menu, ui, menu_item_cls=A.NSMenuItem,
                on_state=A.NSControlStateValueOn, off_state=A.NSControlStateValueOff,
            )
            disp_root = opts.addItemWithTitle_action_keyEquivalent_("显示屏幕", None, "")
            disp_root.setSubmenu_(disp_menu)
            opts.addItem_(A.NSMenuItem.separatorItem())
            cfg_item = opts.addItemWithTitle_action_keyEquivalent_("Agent 监控设置…", "menuAction:", "")
            cfg_item.setTarget_(ui.actions)
            cfg_item.setRepresentedObject_("open-agents-settings")
            item.setSubmenu_(opts)
        if command in ("card", "topmost", "agent-island"):
            checked = (
                ui.preferences.visible if command == "card"
                else ui.preferences.topmost if command == "topmost"
                else ui.agent_preferences.show_floating_island
            )
            item.setState_(A.NSControlStateValueOn if checked else A.NSControlStateValueOff)
        if command == "topmost":
            item.setEnabled_(not ui.preferences.desktop_mode)
        if command in ("refresh", "check-credentials", "metered-refresh"):
            item.setEnabled_(primary_enabled if command == primary_cmd else ui.display.action_enabled)
    return menu


def add_multi_plan_menu_items(menu, ui) -> None:
    """Append native '切换套餐' submenu and stacked-card toggle when multiple plans exist."""
    multi = getattr(ui, "multi_state", None)
    if multi is None or not multi.has_multiple:
        return
    active_state = multi.active_state
    active_id = active_state.target_id if active_state is not None else multi.active_target_id

    switch_item = menu.addItemWithTitle_action_keyEquivalent_("切换套餐", None, "")
    sub = A.NSMenu.alloc().initWithTitle_("切换套餐")
    sub.setAutoenablesItems_(False)
    summary_by_id = {row.target_id: row for row in multi_plan_summary_rows(multi)}
    for item in multi.items:
        base_title = plan_display_title(item)
        row = summary_by_id.get(item.target_id)
        entry_title = f"{base_title} · {row.lowest_text}" if (row is not None and row.lowest_text) else base_title
        entry = sub.addItemWithTitle_action_keyEquivalent_(
            entry_title, "selectPlanTarget:", "",
        )
        entry.setTarget_(ui.actions)
        entry.setRepresentedObject_(item.target_id)
        entry.setState_(
            A.NSControlStateValueOn if item.target_id == active_id else A.NSControlStateValueOff
        )
        set_menu_item_brand_icon(entry, provider_brand_icon(item.provider), size=14.0)
    switch_item.setSubmenu_(sub)

    stacked_item = menu.addItemWithTitle_action_keyEquivalent_(
        "悬浮卡：多套餐同屏", "toggleCardPlanMode:", "",
    )
    stacked_item.setTarget_(ui.actions)
    stacked_item.setRepresentedObject_("toggle-card-plan-mode")
    stacked_item.setState_(
        A.NSControlStateValueOn
        if getattr(ui, "card_plan_mode", "single") == "stacked"
        else A.NSControlStateValueOff
    )


def add_multi_metered_menu_items(menu, ui) -> None:
    """Append native stacked-metered toggle when two or more metered accounts are enabled."""
    metered = getattr(ui, "metered_state", None)
    if not has_multiple_metered_accounts(metered):
        return
    stacked_item = menu.addItemWithTitle_action_keyEquivalent_(
        "按量卡：多余额同屏", "toggleCardMeteredMode:", "",
    )
    stacked_item.setTarget_(ui.actions)
    stacked_item.setRepresentedObject_("toggle-card-metered-mode")
    stacked_item.setState_(
        A.NSControlStateValueOn
        if getattr(ui, "card_metered_mode", "stacked") == "stacked"
        else A.NSControlStateValueOff
    )


def dispatch_macos_command(ui, command: str) -> None:
    """Dispatch a macOS menu/button action command string to ``ui``."""
    handlers = {
        "details": ui.details_ctrl.show_details,
        "refresh": ui.refresh_active_mode,
        "open-metered-details": ui.open_metered_details,
        "open-metered-settings": lambda: ui.settings_ctrl.open_settings("metered"),
        "mode-plan": lambda: ui.set_view_mode("plan"),
        "mode-metered": lambda: ui.set_view_mode("metered"),
        "metered-refresh": lambda: ui.metered_monitor.request_refresh() if getattr(ui, "metered_monitor", None) is not None else None,
        "metered-new-account": ui.metered_settings_ctrl.metered_new_account_action,
        "metered-delete-account": ui.metered_settings_ctrl.metered_delete_account_action,
        "metered-test-account": ui.metered_settings_ctrl.metered_test_account_action,
        "metered-add-price": ui.metered_settings_ctrl.metered_add_price_action,
        "metered-account-popup": lambda: ui.settings_ctrl.provider_changed("metered-select"),
        "metered-provider-popup": lambda: ui.settings_ctrl.provider_changed("metered-provider"),
        "metered-reuse-toggle": ui.metered_settings_ctrl.metered_reuse_toggled,
        "metered-history-account": ui.history_ctrl.select_metered_history_account,
        "metered-history-metric": ui.history_ctrl.select_metered_history_metric,
        "metered-history-currency": ui.history_ctrl.select_metered_history_currency,
        "island-snap-top-center": lambda: ui.island_ctrl.render_agent_island(animate=False, redock=True, reposition=True),
        "island-open-details": ui.island_ctrl.open_details_from_island,
        "island-open-tokens": lambda: (ui.island_ctrl.toggle_agent_island_expanded(False), ui.token_stats_ctrl.show_token_stats()),
        "token-stats": ui.token_stats_ctrl.show_token_stats,
        "use-metered-proxy-claude": ui.claude_ctrl.fill_claude_metered_proxy,
        "card": ui.card_ctrl.toggle_card,
        "topmost": ui.card_ctrl.toggle_topmost,
        "agent-island": ui.island_ctrl.toggle_agent_island_pref,
        "island-follow-space": ui.island_ctrl.toggle_island_follow_space_pref,
        "island-hide-fullscreen": ui.island_ctrl.toggle_island_hide_fullscreen_pref,
        "hide-agent-island": ui.island_ctrl.hide_agent_island_pref,
        "open-agents-settings": lambda: ui.settings_ctrl.open_settings("agents"),
        "install-claude-hook": ui.agent_settings_ctrl.install_claude_hook_action,
        "remove-claude-hook": ui.agent_settings_ctrl.remove_claude_hook_action,
        "install-antigravity-hook": ui.agent_settings_ctrl.install_antigravity_hook_action,
        "remove-antigravity-hook": ui.agent_settings_ctrl.remove_antigravity_hook_action,
        "floating-mode": lambda: ui.card_ctrl.set_desktop_mode(False),
        "desktop-mode": lambda: ui.card_ctrl.set_desktop_mode(True),
        "settings": ui.settings_ctrl.open_settings,
        "save": ui.settings_ctrl.save_settings,
        "quota-style-popup": ui.settings_ctrl.sync_quota_style_cards,
        "theme-segments": ui.settings_ctrl.preview_appearance_theme,
        "check-credentials": ui.check_credentials,
        "credential-help": ui.settings_ctrl.toggle_credential_help,
        "claude-advanced": ui.claude_ctrl.toggle_claude_advanced,
        "provider": ui.settings_ctrl.provider_changed,
        "claude-provider": lambda: ui.settings_ctrl.provider_changed("claude"),
        "codex-provider": lambda: ui.settings_ctrl.provider_changed("codex"),
        "hookup-target": lambda: ui.settings_ctrl.provider_changed("hookup-target"),
        "hookup-source": lambda: ui.settings_ctrl.provider_changed("hookup-source"),
        "hookup-mimo-reuse": lambda: toggle_mimo_reuse(ui),
        "hookup-provider": lambda: ui.settings_ctrl.provider_changed("hookup-provider"),
        "hookup-plan": ui.hookup_ctrl.select_plan,
        "hookup-api-mode": ui.hookup_ctrl.select_api_mode,
        "hookup-auth-style": ui.hookup_ctrl.sync_auth_style,
        "apply-hookup": ui.hookup_ctrl.apply_hookup_config,
        "restore-hookup-default": ui.hookup_ctrl.restore_hookup_default,
        "refresh-hookup-models": ui.hookup_ctrl.refresh_models,
        "use-metered-proxy-hookup": ui.hookup_ctrl.fill_metered_proxy,
        "codex-plan": ui.codex_ctrl.select_codex_plan,
        "codex-auth-style": ui.codex_ctrl.sync_codex_auth_style,
        "apply-codex": ui.codex_ctrl.apply_codex_config,
        "restore-codex-default": ui.codex_ctrl.restore_codex_default,
        "refresh-codex-models": ui.codex_ctrl.refresh_codex_models,
        "use-metered-proxy-codex": ui.codex_ctrl.fill_codex_metered_proxy,
        "apply-claude": ui.claude_ctrl.apply_claude_config,
        "refresh-models": ui.claude_ctrl.refresh_models,
        "ark-plan": ui.claude_ctrl.select_ark_plan,
        "cancel": ui.settings_ctrl.close_settings,
        "history": ui.history_ctrl.show_history,
        "assign-history": ui.history_ctrl.assign_history_region,
        "history-plan": ui.history_ctrl.select_history_plan,
        "history-plan-account": ui.history_ctrl.select_history_plan_account,
        "history-kind": ui.history_ctrl.select_history_kind,
        "plan-prev": lambda: ui.cycle_plan_target(-1),
        "plan-next": lambda: ui.cycle_plan_target(1),
        "toggle-card-plan-mode": ui.toggle_card_plan_mode,
        "toggle-card-metered-mode": ui.toggle_card_metered_mode,
        "plan-overview-all": lambda: ui.set_overview_plan_mode("all"),
        "plan-switcher": ui.details_ctrl.handle_details_plan_switcher,
        "plan-account-popup": lambda: ui.settings_ctrl.provider_changed("account-select"),
        "plan-new-account": ui.settings_ctrl.plan_new_account_action,
        "plan-delete-account": ui.settings_ctrl.plan_delete_account_action,
        "plan-test-account": ui.settings_ctrl.plan_test_account_action,
        "close-history": lambda: ui.history.performClose_(None) if getattr(ui, "history", None) is not None else None,
        "exit": lambda: ui.app.terminate_(None),
    }
    if command.startswith("history-table:"):
        ui.history_ctrl.toggle_history_table(command.split(":", 1)[1])
    elif command.startswith("hookup-menu:"):
        _show_hookup_target_menu(ui, getattr(ui, "_last_action_sender", None), command.split(":", 1)[1])
    elif command.startswith("push-hookup:"):
        tid, prov, aid, pt = (command.split(":", 1)[1].split(":", 3) + ["", "", "", ""])[:4]
        from types import SimpleNamespace
        apply_plan_to_hookup(ui, SimpleNamespace(provider=prov, account_id=aid, plan_type=pt), tid)
    elif command.startswith("metered-expand:"):
        ui.toggle_metered_account_expand(command.split(":", 1)[1])
    elif command.startswith("quota-style-card:"):
        ui.settings_ctrl.select_quota_style_card(command.split(":", 1)[1])
    elif command.startswith("select-plan:"):
        ui.select_plan_target(command.split(":", 1)[1])
    elif command.startswith("focus-plan:"):
        ui.select_plan_target(command.split(":", 1)[1], switch_overview_to_single=True)
    elif command.startswith("island-display:"):
        raw_disp = command.split(":", 1)[1]
        ui.island_ctrl.set_island_display(None if raw_disp == "auto" else raw_disp)
    elif command.startswith("island-open-token-model:"):
        ui.island_ctrl.toggle_agent_island_expanded(False)
        ui.token_stats_ctrl.show_token_stats(model_filter=command.split(":", 1)[1])
    elif command.startswith("open-token-model:"):
        model_id = command.split(":", 1)[1] or None
        opener = getattr(ui, "open_token_stats", None)
        if callable(opener):
            opener(model_filter=model_id)
        else:
            ui.token_stats_ctrl.show_token_stats(model_filter=model_id)
    else:
        handler = handlers.get(command)
        if handler is not None:
            handler()


def _show_hookup_target_menu(ui, sender, payload: str):
    prov, aid, pt = (payload.split(":", 2) + ["", "", ""])[:3]
    if not prov or not get_provider(prov).supports_claude_hookup:
        return None
    import Foundation as F

    from ..core.hookup_targets import HOOKUP_TARGET_ORDER, HOOKUP_TARGETS
    from .brand_icons import is_appearance_dark
    menu = A.NSMenu.alloc().initWithTitle_("接入 Agent")
    menu.setAutoenablesItems_(False)
    dark = is_appearance_dark(sender)
    for tid in HOOKUP_TARGET_ORDER:
        item = menu.addItemWithTitle_action_keyEquivalent_(HOOKUP_TARGETS[tid].display_name, "menuAction:", "")
        item.setTarget_(ui.actions)
        item.setRepresentedObject_(f"push-hookup:{tid}:{prov}:{aid}:{pt}")
        set_menu_item_brand_icon(item, HOOKUP_TARGETS[tid].brand_icon, size=14.0, dark=dark)
    if sender is not None and hasattr(menu, "popUpMenuPositioningItem_atLocation_inView_"):
        menu.popUpMenuPositioningItem_atLocation_inView_(None, F.NSMakePoint(0.0, sender.bounds().size.height + 4.0), sender)
    return menu
