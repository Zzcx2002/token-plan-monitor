"""Agent activity and pay-as-you-go (metered) UI smoke checks."""
from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from token_plan_monitor.metered.models import (
    FxConversionConfig,
    MeteredAccountConfig,
    MeteredBalance,
    MeteredLedgerEvent,
    MeteredPreferences,
    MeteredProxyConfig,
    OfficialDailyBill,
    PointsBalance,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.reconciler import build_view_state, reconcile_account

from .assertions import assert_details_width, capture, collect_texts
from .fixtures import agent_smoke_snapshots, multi_plan_smoke_state, states


def check_metered_ui(ui, storage, artifacts):
    """Exercise pay-as-you-go card, details, history, and settings surfaces offline."""
    now = datetime.now(UTC)
    today_d = now.astimezone().date()
    ds_cfg = MeteredAccountConfig(
        account_id="ds-main", provider="deepseek", label="DeepSeek 主力",
        currency="CNY", monthly_budget=Decimal("100"), balance_alert_threshold=Decimal("20"),
    )
    mimo_cfg = MeteredAccountConfig(
        account_id="mimo-main", provider="xiaomi_mimo", label="小米 MiMo",
        currency="CNY", daily_budget=Decimal("25"), monthly_budget=Decimal("200"),
    )
    compat_cfg = MeteredAccountConfig(
        account_id="openrouter-usd", provider="openai_compatible", label="OpenRouter",
        base_url="https://openrouter.ai/api/v1", currency="USD",
    )

    ds_bal = MeteredBalance(
        currency="CNY",
        total_available=Decimal("18.40"),
        cash_balance=Decimal("12.40"),
        granted_balance=Decimal("6.00"),
        points=(PointsBalance("赠金余额", Decimal("6.00"), unit="CNY"),),
        queried_at=now,
        is_available=True,
    )
    mimo_bal = MeteredBalance(
        currency="CNY",
        total_available=Decimal("142.50"),
        cash_balance=Decimal("100.00"),
        granted_balance=Decimal("22.50"),
        credit_balance=Decimal("20.00"),
        points=(
            PointsBalance("赠金余额", Decimal("22.50"), unit="CNY"),
            PointsBalance("平台积分", Decimal("12500"), Decimal("20000"), unit="积分"),
        ),
        queried_at=now,
        is_available=True,
    )

    bills = [
        OfficialDailyBill(
            date=(today_d - timedelta(days=2)).isoformat(),
            account_id="mimo-main", model="mimo-v2.6-pro",
            usage=TokenUsageBreakdown(120_000, 35_000, 80_000, 0, 0, 42),
            actual_cost=Decimal("4.85"), currency="CNY",
            original_cost=Decimal("6.10"), discount_cost=Decimal("1.25"),
        ),
        OfficialDailyBill(
            date=(today_d - timedelta(days=1)).isoformat(),
            account_id="mimo-main", model="mimo-v2.6-pro",
            usage=TokenUsageBreakdown(90_000, 28_000, 60_000, 0, 0, 31),
            actual_cost=Decimal("3.70"), currency="CNY",
        ),
    ]
    events = [
        MeteredLedgerEvent(
            event_id="ev-1", timestamp=now - timedelta(minutes=15),
            account_id="ds-main", provider="deepseek", model="deepseek-chat",
            usage=TokenUsageBreakdown(45_000, 12_000, 180_000, 0, 0, 18),
            estimated_cost=Decimal("2.42"), cache_saved_cost=Decimal("0.32"),
            currency="CNY", pricing_rule_id="builtin.deepseek.chat",
        ),
        MeteredLedgerEvent(
            event_id="ev-2", timestamp=now - timedelta(minutes=5),
            account_id="openrouter-usd", provider="openai_compatible", model="claude-sonnet-4",
            usage=TokenUsageBreakdown(20_000, 6_000, 50_000, 0, 0, 8),
            estimated_cost=Decimal("0.48"), cache_saved_cost=Decimal("0.14"),
            currency="USD", pricing_rule_id="builtin.global.claude-sonnet-4",
        ),
    ]

    acct_states = (
        reconcile_account(ds_cfg, balance=ds_bal, bills=(), events=events, now=now),
        reconcile_account(mimo_cfg, balance=mimo_bal, bills=bills, events=events, now=now),
        reconcile_account(compat_cfg, balance=None, bills=(), events=events, now=now),
    )
    fx = FxConversionConfig(enabled=True, target_currency="CNY", rates=(("USD", Decimal("7.25")),))
    m_state = build_view_state(
        acct_states, events=events, bills=bills, fx_config=fx,
        proxy_running=True, proxy_port=18765, log_reader_active=True, revision=1, now=now,
    )
    ui.render_metered(m_state)
    ui.set_view_mode("metered", animate=False)

    # 1. Card in metered mode (stacked multi-balance + summary fallback) & CardView hitTest_ reaches card_mode_pill
    import Foundation as F
    assert not ui.card_mode_pill.isHidden()
    assert not ui.card_metered_summary_bar.isHidden()
    assert any(not r.isHidden() for r in ui.card_metered_stacked_rows)
    ui.set_card_metered_mode("summary")
    assert not ui.card_metered_slots[0].isHidden()
    ui.set_card_metered_mode("stacked")
    pill_frame = ui.card_mode_pill.frame()
    pill_local = F.NSMakePoint(pill_frame.origin.x + pill_frame.size.width * 0.25, pill_frame.origin.y + pill_frame.size.height * 0.5)
    pill_super = ui.card_view.convertPoint_toView_(pill_local, ui.card_view.superview())
    hit_view = ui.card_view.hitTest_(pill_super)
    assert hit_view in ui.card_mode_pill._buttons, f"Expected pill button hit, got {hit_view}"
    ui.card.displayIfNeeded()
    capture(ui.card, artifacts / "card-metered.png")

    # 2. Details in metered mode (including expanded model breakdown & points chips)
    ui.metered_expanded_accounts.add("ds-main")
    ui.show_details()
    assert_details_width(ui)
    details_texts = collect_texts(ui.details_scroll.documentView())
    assert any("DeepSeek" in t for t in details_texts), details_texts
    assert any("平台积分" in t for t in details_texts), details_texts
    assert any("参考 ≈" in t for t in details_texts), details_texts
    ui.details.displayIfNeeded()
    capture(ui.details, artifacts / "details-metered.png")
    ui.details.orderOut_(None)

    # 3. History in metered mode (cost + tokens + table + row selection rebuild)
    import Foundation as F
    ui.history = None
    if hasattr(ui, "history_end"):
        delattr(ui, "history_end")
    ui.show_history()
    ui.set_history_range("7d")
    ui.history_metered_metric_control.setSelectedSegment_(0)
    ui.select_metered_history_metric()
    ui.toggle_history_table("metered-cost")
    assert "metered-cost" in ui._history_charts
    if ui.history_data_table is not None and ui.history_data_table.numberOfRows() > 0:
        ui.history_data_table.selectRowIndexes_byExtendingSelection_(
            F.NSIndexSet.indexSetWithIndex_(0), False
        )
    ui.history.displayIfNeeded()
    capture(ui.history, artifacts / "history-metered-cost.png")
    ui.history_metered_metric_control.setSelectedSegment_(1)
    ui.select_metered_history_metric()
    assert "metered-tokens" in ui._history_charts
    ui.history.orderOut_(None)

    # 4. Settings metered page (with custom pricing rule) & zero-account non-ghost save & Claude proxy fill
    from decimal import Decimal as _D

    from token_plan_monitor.metered.pricing import ModelPriceRule

    pricing_rule = ModelPriceRule(
        rule_id="custom.deepseek.deepseek-reasoner",
        provider="deepseek",
        model_prefix="deepseek-reasoner",
        input_per_m=_D("4.00"),
        output_per_m=_D("16.00"),
        cache_read_per_m=_D("1.00"),
        currency="CNY",
    )
    storage.save_pricing_overrides((pricing_rule,))
    prefs = MeteredPreferences(
        accounts=(ds_cfg, mimo_cfg),
        proxy=MeteredProxyConfig(enabled=False, port=18765),
        fx=fx,
    )
    storage.save_metered_preferences(prefs)
    ui.open_settings("metered")
    assert ui.settings_page == "metered"
    ui.settings.displayIfNeeded()
    capture(ui.settings, artifacts / "settings-metered.png")
    ui.close_settings()
    storage.save_pricing_overrides(())

    ui.open_settings("claude")
    if getattr(ui, "hookup_target_segments", None) is not None:
        ui.hookup_target_segments.setSelectedSegment_(1)
        ui.handle_hookup_target_change()
    else:
        ui.hookup_target = "codex"
        ui.open_settings("claude")
    ui.settings.displayIfNeeded()
    capture(ui.settings, artifacts / "settings-codex.png")
    if getattr(ui, "hookup_target_segments", None) is not None:
        ui.hookup_target_segments.setSelectedSegment_(0)
        ui.handle_hookup_target_change()
    else:
        ui.hookup_target = "claude"
        ui.open_settings("claude")
    ui.metered_monitor.get_proxy_token = lambda: "test-proxy-tok"
    inj_cfg = MeteredAccountConfig(
        account_id="inj", provider="deepseek", label="Inject", proxy_inject_key=True
    )
    ui.render_metered(
        build_view_state(
            (reconcile_account(inj_cfg, balance=None, bills=(), events=(), now=now),),
            proxy_running=True, proxy_port=18765, now=now,
        )
    )
    ui.fill_claude_metered_proxy()
    assert ui.fields["api_key"].stringValue() == "test-proxy-tok"
    ui.close_settings()

    # 5. Token Stats window capture
    ui.show_token_stats()
    if getattr(ui, "token_stats_window", None) is not None:
        ui.token_stats_window.displayIfNeeded()
        capture(ui.token_stats_window, artifacts / "token-stats.png")
        ui.token_stats_window.orderOut_(None)

    storage.save_metered_preferences(MeteredPreferences())
    ui.open_settings("metered")
    ui.save_metered_settings()
    assert storage.load_metered_preferences().accounts == ()
    ui.close_settings()

    # Restore plan mode cleanly
    ui.set_view_mode("plan", animate=False)
    ui.render_metered(type(m_state)())


def check_agent_indicators(ui, storage, artifacts):
    prev_fs = getattr(ui.agent_preferences, "island_hide_in_fullscreen", False)
    ui.agent_preferences = replace(ui.agent_preferences, island_hide_in_fullscreen=False)
    snaps = agent_smoke_snapshots()
    base_h = ui.card.frame().size.height
    ui.render_agents(snaps["running"])
    assert ui.agent_island is not None and ui.agent_island.isVisible()
    assert not ui.card_agent_strip.isHidden()
    assert ui.card.frame().size.height >= base_h + 20
    assert ui.card_agent_strip.frame().origin.y >= 90
    ui.card.displayIfNeeded()
    ui.agent_island.displayIfNeeded()
    capture(ui.card, artifacts / "card-agent-running.png")
    capture(ui.agent_island, artifacts / "island-compact.png")
    from token_plan_monitor.macos.card_hover import CardHoverPreviewPanel

    hover_panel = getattr(ui, "_card_hover_panel", None) or CardHoverPreviewPanel()
    ui._card_hover_panel = hover_panel
    hover_panel.show_for_card(ui)
    if hover_panel._panel is not None:
        hover_panel._panel.displayIfNeeded()
        capture(hover_panel._panel, artifacts / "card-hover.png")
    hover_panel.hide(animate=False)

    ui.render_agents(snaps["waiting"])
    assert ui.make_menu().numberOfItems() >= 10
    assert not ui.island_overflow.isHidden()
    ui.toggle_agent_island_expanded(True)
    assert ui._island_expanded
    assert not ui.island_rows_container.isHidden()
    ui.agent_island.displayIfNeeded()
    capture(ui.agent_island, artifacts / "island-expanded.png")
    ui.toggle_agent_island_expanded(False)

    ui.render_agents(snaps["subagents"])
    assert not ui.island_subagent_badge.isHidden()
    ui.agent_island.displayIfNeeded()
    capture(ui.agent_island, artifacts / "island-compact-subagent.png")
    ui.toggle_agent_island_expanded(True)
    ui.agent_island.displayIfNeeded()
    capture(ui.agent_island, artifacts / "island-expanded-subagent.png")
    ui.toggle_agent_island_expanded(False)

    ui.show_details()
    assert_details_width(ui)
    details_texts = collect_texts(ui.details_scroll.documentView())
    assert any("本机 Agent 状态" in t for t in details_texts), details_texts
    assert any("Explore" in t for t in details_texts), details_texts
    assert any("Plan" in t for t in details_texts), details_texts
    ui.details.displayIfNeeded()
    capture(ui.details, artifacts / "details-agent-subagents.png")
    ui.toggle_agent_group_collapse("hook:claude_code:s1")
    collapsed_texts = collect_texts(ui.details_scroll.documentView())
    assert not any("Explore" in t for t in collapsed_texts)
    ui.toggle_agent_group_collapse("hook:claude_code:s1")
    ui.details.orderOut_(None)

    ui.open_settings("agents")
    assert ui.settings_page == "agents"
    assert ui.settings_tabs.segmentCount() == 5
    ui.fields["agent_custom"].setStringValue_("bad;token!")
    ui.save_settings()
    assert "无效" in ui.setting_error.stringValue()
    ui.fields["agent_custom"].setStringValue_("aider, goose")
    ui.save_settings()
    saved = storage.load_agent_preferences()
    assert [s.label for s in saved.custom_agents] == ["aider", "goose"]
    ui._confirm_override = True
    ui.install_claude_hook_action()
    ui._confirm_override = None
    assert "已接入" in ui.agent_hook_status_label.stringValue()
    ui.settings.displayIfNeeded()
    capture(ui.settings, artifacts / "settings-agents.png")
    ui.remove_claude_hook_action()
    assert "未接入" in ui.agent_hook_status_label.stringValue()
    ui.close_settings()

    ui.render_agents(snaps["completed"])
    assert ui.agent_island.isVisible()
    ui.render_agents(snaps["empty"])
    assert not ui.agent_island.isVisible()
    assert ui.card_agent_strip.isHidden()
    assert abs(ui.card.frame().size.height - base_h) < 1.0

    # Dormant hover-wake preview: expands idle notice + Bento Token rows from notch
    ui.toggle_agent_island_expanded(True, dormant_wake=True)
    assert ui.agent_island.isVisible()
    ui.agent_island.displayIfNeeded()
    capture(ui.agent_island, artifacts / "island-dormant-woken.png")
    ui.toggle_agent_island_expanded(False)
    assert not ui.agent_island.isVisible()
    ui.agent_preferences = replace(ui.agent_preferences, island_hide_in_fullscreen=prev_fs)
    ui.island_ctrl._sync_island_collection_behavior()


def check_multi_plan_ui(ui, storage, artifacts):
    """Exercise multi-plan details overview, card single/stacked modes, menus, and history."""
    import AppKit as A

    multi = multi_plan_smoke_state()
    ui.render(multi)
    assert ui.multi_state.has_multiple

    # 1. Menu includes switch-plan submenu & stacked-card toggle
    menu = ui.make_menu()
    switch_item = menu.itemWithTitle_("切换套餐")
    assert switch_item is not None and switch_item.submenu() is not None
    assert switch_item.submenu().numberOfItems() == 3
    assert switch_item.submenu().itemAtIndex_(0).state() == A.NSControlStateValueOn
    stacked_item = menu.itemWithTitle_("悬浮卡：多套餐同屏")
    assert stacked_item is not None
    assert stacked_item.state() == A.NSControlStateValueOff

    # 2. Details overview ('all') + switcher -> single mode -> back to 'all'
    ui.show_details()
    assert_details_width(ui)
    assert ui.details_plan_switcher is not None
    overview_texts = collect_texts(ui.details_scroll.documentView())
    assert any("方舟主号" in t for t in overview_texts), overview_texts
    assert any("百炼团队" in t for t in overview_texts), overview_texts
    ui.details.displayIfNeeded()
    capture(ui.details, artifacts / "details-multi-plan-all.png")
    ui.command(f"focus-plan:{multi.items[1].target_id}")
    assert ui.multi_state.overview_mode == "single"
    assert ui.state.target_id == multi.items[1].target_id
    ui.details.orderOut_(None)

    # 3. Card single pager + stacked mode
    assert not ui.card_plan_pager.isHidden()
    ui.cycle_plan_target(1)
    assert ui.state.target_id == multi.items[2].target_id
    ui.set_card_plan_mode("stacked")
    assert ui.card_plan_mode == "stacked"
    assert ui.card_plan_pager.isHidden()
    assert sum(not r.isHidden() for r in ui.card_stacked_rows) == 3
    ui.card.displayIfNeeded()
    capture(ui.card, artifacts / "card-multi-plan-stacked.png")
    ui.set_card_plan_mode("single")

    # 4. History account switcher
    ui.show_history()
    assert not ui.history_plan_account_control.isHidden()
    ui.history_plan_account_control.selectItemAtIndex_(1)
    ui.select_history_plan_account()
    assert ui.history_target_id == multi.items[1].target_id
    ui.history.orderOut_(None)

    # Restore single-plan state cleanly
    ui.render(states()["agent"])
