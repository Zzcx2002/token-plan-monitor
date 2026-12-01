from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from token_plan_monitor.metered_alerts import evaluate_metered_alerts
from token_plan_monitor.metered_models import (
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredBalance,
    MeteredLedgerEvent,
    TokenUsageBreakdown,
)


def test_low_balance_budget_and_spike_alerts():
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    cfg = MeteredAccountConfig(
        account_id="ds",
        provider="deepseek",
        label="DeepSeek",
        currency="CNY",
        daily_budget=Decimal("10"),
        monthly_budget=Decimal("100"),
        balance_alert_threshold=Decimal("20"),
        spike_10m_threshold=Decimal("5"),
    )
    acct = MeteredAccountState(
        config=cfg,
        status="ok",
        balance=MeteredBalance(currency="CNY", total_available=Decimal("15"), queried_at=now),
        today_cost=Decimal("8.5"),
        month_cost=Decimal("102"),
    )
    events = [
        MeteredLedgerEvent(
            event_id="s1",
            timestamp=now - timedelta(minutes=3),
            account_id="ds",
            provider="deepseek",
            model="deepseek-chat",
            usage=TokenUsageBreakdown(1000, 1000, 0, 0, 0, 1),
            estimated_cost=Decimal("6"),
            cache_saved_cost=None,
            currency="CNY",
        )
    ]

    alerts1, armed1, cd1 = evaluate_metered_alerts([acct], events, {}, {}, now=now, enabled=True)
    cats = {a.category for a in alerts1}
    assert cats == {"low_balance", "daily_budget_80", "monthly_budget_100", "spend_spike"}

    # Re-evaluating within cooldown does not re-fire
    alerts2, armed2, cd2 = evaluate_metered_alerts([acct], events, armed1, cd1, now=now + timedelta(minutes=5), enabled=True)
    assert alerts2 == []

    # Next day resets daily_budget arming and past 30m cooldown allows spike re-fire
    next_day = now + timedelta(days=1)
    events_next = [
        MeteredLedgerEvent(
            event_id="s2",
            timestamp=next_day - timedelta(minutes=1),
            account_id="ds",
            provider="deepseek",
            model="deepseek-chat",
            usage=TokenUsageBreakdown(1000, 1000, 0, 0, 0, 1),
            estimated_cost=Decimal("6"),
            cache_saved_cost=None,
            currency="CNY",
        )
    ]
    alerts3, _, _ = evaluate_metered_alerts([acct], events_next, armed2, cd2, now=next_day, enabled=True)
    cats3 = {a.category for a in alerts3}
    assert "daily_budget_80" in cats3
    assert "spend_spike" in cats3
    assert "low_balance" not in cats3  # Still below threshold, hasn't recovered


def test_spend_spike_ignores_foreign_currency_events():
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    cfg = MeteredAccountConfig(
        account_id="ds",
        provider="deepseek",
        label="DeepSeek",
        currency="CNY",
        spike_10m_threshold=Decimal("5"),
    )
    acct = MeteredAccountState(config=cfg, status="ok")
    foreign_event = MeteredLedgerEvent(
        event_id="fx-1",
        timestamp=now - timedelta(minutes=1),
        account_id="ds",
        provider="deepseek",
        model="deepseek-chat",
        usage=TokenUsageBreakdown(1000, 1000, 0, 0, 0, 1),
        estimated_cost=Decimal("10"),
        cache_saved_cost=None,
        currency="USD",
    )
    alerts, _, _ = evaluate_metered_alerts([acct], [foreign_event], {}, {}, now=now, enabled=True)
    assert alerts == []


def test_alerts_skip_cross_currency_budget_and_balance_comparison():
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    cfg = MeteredAccountConfig(
        account_id="ds",
        provider="deepseek",
        label="DeepSeek",
        currency="CNY",
        balance_alert_threshold=Decimal("50"),
        daily_budget=Decimal("10"),
        monthly_budget=Decimal("20"),
    )
    from token_plan_monitor.metered_models import MeteredBalance

    acct = MeteredAccountState(
        config=cfg,
        status="ok",
        balance=MeteredBalance(currency="USD", total_available=Decimal("5"), queried_at=now),
        today_cost=Decimal("15"),
        month_cost=Decimal("25"),
        display_currency="USD",
    )
    alerts, _, _ = evaluate_metered_alerts([acct], (), {}, {}, now=now, enabled=True)
    assert alerts == []
