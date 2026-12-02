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


def test_cross_account_same_currency_model_breakdown_keeps_local_events():
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    today_str = now.astimezone().strftime("%Y-%m-%d")
    month_prefix = now.astimezone().strftime("%Y-%m")
    # Volcengine has an official CNY bill for today, while DeepSeek only has local CNY events
    bills = [
        OfficialDailyBill(
            date=today_str,
            account_id="volc-1",
            model="doubao-seed-1-6",
            usage=TokenUsageBreakdown(1000, 200, 0, 0, 0, 1),
            actual_cost=Decimal("3.00"),
            currency="CNY",
        )
    ]
    events = [
        MeteredLedgerEvent(
            event_id="ev-ds",
            timestamp=now,
            account_id="ds-1",
            provider="deepseek",
            model="deepseek-chat",
            usage=TokenUsageBreakdown(500, 100, 0, 0, 0, 1),
            estimated_cost=Decimal("1.20"),
            cache_saved_cost=None,
            currency="CNY",
        )
    ]
    rows = build_model_breakdown(events, bills, month_prefix=month_prefix, top_n=6)
    models = {r.model: r.cost for r in rows}
    assert models == {"doubao-seed-1-6": Decimal("3.00"), "deepseek-chat": Decimal("1.20")}


def test_dedup_keeps_higher_output_tokens_and_widened_120s_window():
    ts = datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)
    partial = MeteredLedgerEvent(
        event_id="cl-same-req",
        timestamp=ts,
        account_id="local_claude_log",
        provider="openai_compatible",
        model="claude-sonnet-4",
        usage=TokenUsageBreakdown(100, 12, 0, 0, 0, 1),
        estimated_cost=Decimal("0.01"),
        cache_saved_cost=None,
        currency="USD",
        source="local_log",
    )
    final = MeteredLedgerEvent(
        event_id="cl-same-req",
        timestamp=ts + timedelta(seconds=1),
        account_id="local_claude_log",
        provider="openai_compatible",
        model="claude-sonnet-4",
        usage=TokenUsageBreakdown(100, 350, 0, 0, 0, 1),
        estimated_cost=Decimal("0.05"),
        cache_saved_cost=None,
        currency="USD",
        source="local_log",
    )
    proxy_slow = MeteredLedgerEvent(
        event_id="px-slow",
        timestamp=ts + timedelta(seconds=45),
        account_id="acct-1",
        provider="openai_compatible",
        model="claude-sonnet-4",
        usage=TokenUsageBreakdown(100, 350, 0, 0, 0, 1),
        estimated_cost=Decimal("0.05"),
        cache_saved_cost=None,
        currency="USD",
        source="local_proxy",
    )
    deduped = deduplicate_events([partial, final, proxy_slow])
    assert [e.event_id for e in deduped] == ["px-slow"]

    only_logs = deduplicate_events([partial, final])
    assert len(only_logs) == 1
    assert only_logs[0].usage.output_tokens == 350


def test_reconcile_prevents_mixed_currency_sum_and_supersedes_cross_currency_bill():
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    today_str = now.astimezone().strftime("%Y-%m-%d")
    cfg = MeteredAccountConfig(account_id="vc", provider="volcengine_metered", label="Volc", currency="CNY")
    bills = [
        OfficialDailyBill(
            date=today_str,
            account_id="vc",
            model="doubao-seed-1-6",
            usage=TokenUsageBreakdown(1000, 200, 0, 0, 0, 1),
            actual_cost=Decimal("2.00"),
            currency="CNY",
        )
    ]
    # Wildcard USD estimate on the same day must be superseded by the official CNY bill
    events = [
        MeteredLedgerEvent(
            event_id="px-usd",
            timestamp=now,
            account_id="vc",
            provider="volcengine_metered",
            model="claude-sonnet-4",
            usage=TokenUsageBreakdown(100, 50, 0, 0, 0, 1),
            estimated_cost=Decimal("0.50"),
            cache_saved_cost=None,
            currency="USD",
        )
    ]
    acct_state = reconcile_account(cfg, balance=None, bills=bills, events=events, now=now)
    assert acct_state.today_cost == Decimal("2.00")
    assert acct_state.display_currency == "CNY"
    assert len(acct_state.daily_buckets) == 1

    # Display currency tracks balance currency when config.currency differs
    cfg_ds = MeteredAccountConfig(account_id="ds", provider="deepseek", label="DS", currency="CNY")
    from token_plan_monitor.metered_models import MeteredBalance
    from token_plan_monitor.metered_presentation import metered_details_view_model

    bal_usd = MeteredBalance(currency="USD", total_available=Decimal("10.00"), queried_at=now)
    ev_usd = [
        MeteredLedgerEvent(
            event_id="px-ds",
            timestamp=now,
            account_id="ds",
            provider="deepseek",
            model="deepseek-chat",
            usage=TokenUsageBreakdown(100, 50, 0, 0, 0, 1),
            estimated_cost=Decimal("1.25"),
            cache_saved_cost=None,
            currency="USD",
        )
    ]
    ds_state = reconcile_account(cfg_ds, balance=bal_usd, bills=(), events=ev_usd, now=now)
    assert ds_state.display_currency == "USD"
    view = build_view_state([ds_state], events=ev_usd, bills=(), now=now)
    vm = metered_details_view_model(view)
    assert "$" in vm.accounts[0].today_text
    assert "¥" not in vm.accounts[0].today_text
