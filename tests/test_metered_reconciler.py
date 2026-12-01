from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from token_plan_monitor.metered_models import (
    FxConversionConfig,
    MeteredAccountConfig,
    MeteredLedgerEvent,
    OfficialDailyBill,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered_reconciler import (
    approx_converted,
    build_model_breakdown,
    build_view_state,
    deduplicate_events,
    reconcile_account,
)


def test_proxy_and_log_dedup_prefers_proxy():
    ts = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    proxy_ev = MeteredLedgerEvent(
        event_id="px-1",
        timestamp=ts,
        account_id="acct-1",
        provider="openai_compatible",
        model="claude-sonnet-4",
        usage=TokenUsageBreakdown(100, 50, 200, 0, 0, 1),
        estimated_cost=Decimal("0.01"),
        cache_saved_cost=None,
        currency="USD",
        source="local_proxy",
    )
    log_overlap = MeteredLedgerEvent(
        event_id="cl-1",
        timestamp=ts + timedelta(seconds=2),
        account_id="local_claude_log",
        provider="openai_compatible",
        model="claude-sonnet-4",
        usage=TokenUsageBreakdown(100, 50, 200, 0, 0, 1),
        estimated_cost=Decimal("0.01"),
        cache_saved_cost=None,
        currency="USD",
        source="local_log",
    )
    log_distinct = MeteredLedgerEvent(
        event_id="cl-2",
        timestamp=ts + timedelta(minutes=2),
        account_id="local_claude_log",
        provider="openai_compatible",
        model="claude-sonnet-4",
        usage=TokenUsageBreakdown(300, 80, 0, 0, 0, 1),
        estimated_cost=Decimal("0.02"),
        cache_saved_cost=None,
        currency="USD",
        source="local_log",
    )
    deduped = deduplicate_events([log_overlap, proxy_ev, log_distinct, proxy_ev])
    assert [e.event_id for e in deduped] == ["px-1", "cl-2"]


def test_reconciler_official_overrides_estimate_and_fx_approx():
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    today_str = now.astimezone().strftime("%Y-%m-%d")
    yesterday_str = (now.astimezone() - timedelta(days=1)).strftime("%Y-%m-%d")

    cfg = MeteredAccountConfig(account_id="mimo", provider="xiaomi_mimo", label="MiMo", currency="CNY")
    bills = [
        OfficialDailyBill(
            date=yesterday_str,
            account_id="mimo",
            model="mimo-v2.6-pro",
            usage=TokenUsageBreakdown(1000, 500, 0, 0, 0, 2),
            actual_cost=Decimal("4.50"),
            currency="CNY",
        )
    ]
    events = [
        MeteredLedgerEvent(
            event_id="ev-y",
            timestamp=now - timedelta(days=1),
            account_id="mimo",
            provider="xiaomi_mimo",
            model="mimo-v2.6-pro",
            usage=TokenUsageBreakdown(1000, 500, 0, 0, 0, 2),
            estimated_cost=Decimal("4.90"),
            cache_saved_cost=None,
            currency="CNY",
        ),
        MeteredLedgerEvent(
            event_id="ev-t",
            timestamp=now - timedelta(minutes=5),
            account_id="mimo",
            provider="xiaomi_mimo",
            model="mimo-v2-flash",
            usage=TokenUsageBreakdown(2000, 1000, 500, 0, 0, 3),
            estimated_cost=Decimal("1.25"),
            cache_saved_cost=Decimal("0.15"),
            currency="CNY",
        ),
    ]
    acct_state = reconcile_account(cfg, balance=None, bills=bills, events=events, now=now)
    assert acct_state.today_cost == Decimal("1.25")
    assert acct_state.today_status == "estimated"
    assert acct_state.month_cost == Decimal("5.75")
    assert acct_state.month_status == "reconciled"
    y_bucket = next(b for b in acct_state.daily_buckets if b.date == yesterday_str)
    assert y_bucket.status == "reconciled"
    assert y_bucket.primary_cost == Decimal("4.50")
    assert y_bucket.estimated_cost == Decimal("4.90")

    fx = FxConversionConfig(enabled=True, target_currency="CNY", rates=(("USD", Decimal("7.25")),))
    view = build_view_state(
        [acct_state],
        events=events,
        bills=bills,
        fx_config=fx,
        now=now,
    )
    assert dict(view.totals_today)["CNY"] == Decimal("1.25")
    assert approx_converted([("CNY", Decimal("10")), ("USD", Decimal("2"))], fx) == ("CNY", Decimal("24.50"))


def test_model_breakdown_decimal_conservation():
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    month_prefix = now.astimezone().strftime("%Y-%m")
    events = [
        MeteredLedgerEvent(
            event_id=f"e-{i}",
            timestamp=now,
            account_id="a1",
            provider="deepseek",
            model=f"model-{i}",
            usage=TokenUsageBreakdown(100, 50, 0, 0, 0, 1),
            estimated_cost=Decimal(f"0.{i + 1}3"),
            cache_saved_cost=None,
            currency="CNY",
        )
        for i in range(6)
    ]
    rows = build_model_breakdown(events, (), month_prefix=month_prefix, top_n=4)
    assert len(rows) == 5
    assert rows[-1].is_other is True
    assert sum((r.cost for r in rows), Decimal("0")) == sum((e.estimated_cost for e in events), Decimal("0"))
