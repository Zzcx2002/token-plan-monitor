from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from token_plan_monitor.metered.alerts import MeteredAlertEvent
from token_plan_monitor.metered.chart import build_metered_chart
from token_plan_monitor.metered.models import (
    DailyCostBucket,
    FxConversionConfig,
    MeteredAccountConfig,
    MeteredBalance,
    MeteredLedgerEvent,
    PointsBalance,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.presentation import (
    format_currency_pairs,
    format_money,
    format_points_chip,
    format_tokens,
    metered_alert_notification,
    metered_card_view_model,
    metered_details_view_model,
)
from token_plan_monitor.metered.reconciler import build_view_state, reconcile_account


def test_formatting_and_view_models():
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    assert format_money(Decimal("12.5"), "CNY") == "¥12.50"
    assert format_money(Decimal("0.0025"), "USD") == "$0.0025"
    assert format_tokens(1_240_000) == "1.24M"
    assert format_tokens(48_200) == "48.2K"
    assert format_points_chip(PointsBalance("积分", Decimal("500"), Decimal("1000"), unit="积分")) == "积分 500 / 1,000 积分"

    primary, approx = format_currency_pairs(
        [("CNY", Decimal("10")), ("USD", Decimal("2"))],
        approx=("CNY", Decimal("24.50")),
    )
    assert primary == "¥10.00 + $2.00"
    assert approx == "参考 ≈ ¥24.50"

    cfg = MeteredAccountConfig(
        account_id="mimo",
        provider="xiaomi_mimo",
        label="小米 MiMo",
        monthly_budget=Decimal("100"),
        balance_alert_threshold=Decimal("50"),
    )
    bal = MeteredBalance(
        currency="CNY",
        total_available=Decimal("30"),
        cash_balance=Decimal("20"),
        granted_balance=Decimal("10"),
        points=(PointsBalance("平台积分", Decimal("1200"), unit="积分"),),
        queried_at=now,
    )
    ev = MeteredLedgerEvent(
        event_id="e1",
        timestamp=now,
        account_id="mimo",
        provider="xiaomi_mimo",
        model="mimo-v2.6-pro",
        usage=TokenUsageBreakdown(1000, 500, 1000, 0, 0, 1),
        estimated_cost=Decimal("2.50"),
        cache_saved_cost=Decimal("0.30"),
        currency="CNY",
    )
    acct_st = reconcile_account(cfg, balance=bal, bills=(), events=[ev], now=now)
    view = build_view_state(
        [acct_st],
        events=[ev],
        fx_config=FxConversionConfig(enabled=True),
        proxy_running=True,
        proxy_port=18765,
        now=now,
    )

    card_vm = metered_card_view_model(view)
    assert len(card_vm.columns) == 3
    assert card_vm.columns[2].tone == "warning"

    det_vm = metered_details_view_model(view)
    assert len(det_vm.kpis) == 3
    assert any("平台积分" in chip for chip in det_vm.accounts[0].points_chips)

    title, body = metered_alert_notification(
        MeteredAlertEvent("spend_spike", "mimo", "小米 MiMo", "xiaomi_mimo", "CNY", Decimal("15"), Decimal("10"))
    )
    assert "突增" in title and "¥15.00" in body


def test_metered_chart_cost_tokens_and_cache_rate():
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    d0 = now.astimezone().date()
    d1 = d0 - timedelta(days=1)
    buckets = [
        DailyCostBucket(
            date=d1.isoformat(),
            account_id="a1",
            currency="CNY",
            official_cost=Decimal("5.00"),
            primary_cost=Decimal("5.00"),
            status="official",
            usage=TokenUsageBreakdown(1000, 500, 1000, 0, 50, 5),
        ),
        DailyCostBucket(
            date=d0.isoformat(),
            account_id="a1",
            currency="CNY",
            estimated_cost=Decimal("3.00"),
            primary_cost=Decimal("3.00"),
            status="estimated",
            usage=TokenUsageBreakdown(600, 300, 400, 0, 0, 3),
        ),
    ]
    cost_geom = build_metered_chart(
        buckets, (), "7d", "cost", 400.0, daily_budget=Decimal("10"), currency="CNY", now=now
    )
    assert cost_geom.empty_reason is None
    assert cost_geom.budget_y is not None
    styles = {b.style for b in cost_geom.cost_bars if b.height > 0}
    assert styles == {"official", "estimated"}
    assert len(cost_geom.rows) == 2

    tok_geom = build_metered_chart(buckets, (), "7d", "tokens", 400.0, currency="CNY", now=now)
    assert any(tb.segments for tb in tok_geom.token_bars)

    rate_geom = build_metered_chart(buckets, (), "7d", "cache_rate", 400.0, currency="CNY", now=now)
    assert len(rate_geom.rate_points) == 2
