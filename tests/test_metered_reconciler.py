from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from token_plan_monitor.metered.models import (
    FxConversionConfig,
    MeteredAccountConfig,
    MeteredLedgerEvent,
    OfficialDailyBill,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.reconciler import (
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
    from token_plan_monitor.metered.models import MeteredBalance
    from token_plan_monitor.metered.presentation import metered_details_view_model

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


def test_reconciler_scoped_log_suppression_zero_token_bills_and_pricing():
    from token_plan_monitor.metered.models import MeteredBalance
    from token_plan_monitor.metered.pricing import ModelPriceRule, estimate_cost, match_price_rule
    from token_plan_monitor.metered.providers import get_metered_provider
    from token_plan_monitor.metered.state_builder import poll_account_client

    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    today_str = now.astimezone().strftime("%Y-%m-%d")

    # 1. Official bill with total_tokens == 0 keeps Track B per-model tokens in model_summaries
    cfg = MeteredAccountConfig(account_id="bl", provider="bailian_metered", label="Bailian", currency="CNY")
    bills = [
        OfficialDailyBill(
            date=today_str,
            account_id="bl",
            model="qwen3.8-max",
            usage=TokenUsageBreakdown(),
            actual_cost=Decimal("4.50"),
            currency="CNY",
        )
    ]
    ev_bl = MeteredLedgerEvent(
        event_id="px-bl-1",
        timestamp=now,
        account_id="bl",
        provider="bailian_metered",
        model="qwen3.8-max",
        usage=TokenUsageBreakdown(1000, 500, 0, 0, 0, 1),
        estimated_cost=Decimal("4.00"),
        cache_saved_cost=None,
        currency="CNY",
    )
    # Unrelated synthetic log account (local_antigravity_log) must NOT be suppressed by Bailian bill
    cfg_agy = MeteredAccountConfig(
        account_id="local_antigravity_log",
        provider="openai_compatible",
        label="Antigravity",
        currency="USD",
    )
    ev_agy = MeteredLedgerEvent(
        event_id="agy-1",
        timestamp=now,
        account_id="local_antigravity_log",
        provider="openai_compatible",
        model="gemini-2.5-pro",
        usage=TokenUsageBreakdown(200, 100, 0, 0, 0, 1),
        estimated_cost=Decimal("0.30"),
        cache_saved_cost=None,
        currency="USD",
    )
    # Synthetic claude log matching an official claude-sonnet-4 bill IS suppressed consistently
    cfg_cl = MeteredAccountConfig(
        account_id="local_claude_log",
        provider="openai_compatible",
        label="Claude",
        currency="USD",
    )
    ev_cl = MeteredLedgerEvent(
        event_id="cl-1",
        timestamp=now,
        account_id="local_claude_log",
        provider="openai_compatible",
        model="claude-sonnet-4",
        usage=TokenUsageBreakdown(300, 100, 0, 0, 0, 1),
        estimated_cost=Decimal("0.90"),
        cache_saved_cost=None,
        currency="USD",
    )
    bills_all = bills + [
        OfficialDailyBill(
            date=today_str,
            account_id="bl",
            model="claude-sonnet-4",
            usage=TokenUsageBreakdown(300, 100, 0, 0, 0, 1),
            actual_cost=Decimal("0.90"),
            currency="USD",
        )
    ]

    s_bl = reconcile_account(cfg, balance=None, bills=bills_all, events=[ev_bl], now=now)
    s_agy = reconcile_account(cfg_agy, balance=None, bills=(), events=[ev_agy], now=now)
    s_cl = reconcile_account(cfg_cl, balance=None, bills=(), events=[ev_cl], now=now)
    view = build_view_state([s_bl, s_agy, s_cl], events=[ev_bl, ev_agy, ev_cl], bills=bills_all, now=now)

    assert dict(view.totals_today) == {"CNY": Decimal("4.50"), "USD": Decimal("1.20")}
    assert all(b.account_id != "local_claude_log" for b in view.daily_buckets)
    assert any(b.account_id == "local_antigravity_log" for b in view.daily_buckets)
    qwen_summary = next(m for m in view.model_summaries if m.model == "qwen3.8-max")
    assert qwen_summary.usage.total_tokens == 1500
    assert qwen_summary.cost == Decimal("4.50")

    # 2. Pricing: vendor-prefix fallback & disjoint reasoning_tokens billing
    assert match_price_rule("openai_compatible", "openai/gpt-5") is not None
    assert match_price_rule("openai_compatible", "anthropic/claude-sonnet-4") is not None
    rule = ModelPriceRule(
        rule_id="test.r",
        provider="*",
        model_prefix="reasoner",
        currency="USD",
        input_per_m=Decimal("1"),
        output_per_m=Decimal("2"),
        reasoning_per_m=Decimal("3"),
    )
    est = estimate_cost(
        "openai_compatible",
        "reasoner",
        TokenUsageBreakdown(input_tokens=0, output_tokens=100_000, reasoning_tokens=200_000),
        now,
        overrides=(rule,),
    )
    # 100k * $2/M + 200k * $3/M = $0.20 + $0.60 = $0.80
    assert est.cost == Decimal("0.800000")

    # 3. poll_account_client isolates balance vs bill failures
    class _PartialFailClient:
        last_bills_truncated = False

        def fetch_balance(self):
            return MeteredBalance(currency="CNY", total_available=Decimal("42.00"), queried_at=now)

        def fetch_daily_bills(self, _s, _e):
            from token_plan_monitor.core.models import TransientProviderError

            raise TransientProviderError("bills down")

        def close(self):
            return None

    bal, b_list, _trunc, err_msg, err_cat = poll_account_client(
        acct=cfg,
        spec=get_metered_provider("bailian_metered"),
        api_key=None,
        creds=None,
        client_factory=lambda *_a, **_kw: _PartialFailClient(),
        clock=lambda: now,
        start_d=now.date(),
        billing_today=now.date(),
    )
    assert bal is not None and bal.total_available == Decimal("42.00")
    assert b_list is None
    assert err_msg == "bills down"
    assert err_cat == "transient_provider"


def _ledger_event(event_id, timestamp, account_id, provider, model, cost, currency):
    return MeteredLedgerEvent(
        event_id=event_id,
        timestamp=timestamp,
        account_id=account_id,
        provider=provider,
        model=model,
        usage=TokenUsageBreakdown(100, 50, 0, 0, 0, 1),
        estimated_cost=cost,
        cache_saved_cost=None,
        currency=currency,
    )


def test_model_breakdown_filters_bills_and_events_by_account_month_prefix():
    from token_plan_monitor.metered.reconciler import CN_BILLING_TZ

    bills = [
        OfficialDailyBill(
            date="2027-01-01",
            account_id="cn-1",
            model="qwen-cn",
            usage=TokenUsageBreakdown(100, 50, 0, 0, 0, 1),
            actual_cost=Decimal("2.00"),
            currency="CNY",
        ),
        # CN account's previous-month bill must be excluded by its Jan prefix.
        OfficialDailyBill(
            date="2026-12-31",
            account_id="cn-1",
            model="qwen-cn-old",
            usage=TokenUsageBreakdown(100, 50, 0, 0, 0, 1),
            actual_cost=Decimal("7.00"),
            currency="CNY",
        ),
        OfficialDailyBill(
            date="2026-12-30",
            account_id="utc-1",
            model="gpt-utc",
            usage=TokenUsageBreakdown(100, 50, 0, 0, 0, 1),
            actual_cost=Decimal("3.00"),
            currency="USD",
        ),
        # UTC account's next-month bill must be excluded by its Dec prefix.
        OfficialDailyBill(
            date="2027-01-01",
            account_id="utc-1",
            model="gpt-utc-future",
            usage=TokenUsageBreakdown(100, 50, 0, 0, 0, 1),
            actual_cost=Decimal("9.00"),
            currency="USD",
        ),
    ]
    events = [
        # 2027-01-02 04:00 UTC == 2027-01-02 12:00 CN -> included for CN account.
        _ledger_event(
            "cn-new", datetime(2027, 1, 2, 4, 0, tzinfo=UTC), "cn-1", "deepseek", "qwen-cn",
            Decimal("1.00"), "CNY",
        ),
        # 2026-12-15 12:00 UTC == 2026-12-15 20:00 CN -> excluded for CN (Jan prefix).
        _ledger_event(
            "cn-old", datetime(2026, 12, 15, 12, 0, tzinfo=UTC), "cn-1", "deepseek", "qwen-cn-old",
            Decimal("5.00"), "CNY",
        ),
        # 2026-12-31 17:00 UTC -> included for UTC account (Dec prefix).
        _ledger_event(
            "utc-dec", datetime(2026, 12, 31, 17, 0, tzinfo=UTC), "utc-1", "openai_compatible",
            "gpt-utc", Decimal("1.50"), "USD",
        ),
        # 2027-01-01 01:00 UTC -> excluded for UTC (Dec prefix).
        _ledger_event(
            "utc-jan", datetime(2027, 1, 1, 1, 0, tzinfo=UTC), "utc-1", "openai_compatible",
            "gpt-utc-future", Decimal("9.00"), "USD",
        ),
    ]
    rows = build_model_breakdown(
        events,
        bills,
        month_prefix="2026-12",
        top_n=6,
        tz_by_account={"cn-1": CN_BILLING_TZ, "utc-1": UTC},
        month_prefix_by_account={"cn-1": "2027-01", "utc-1": "2026-12"},
    )
    assert {(r.model, r.cost) for r in rows} == {
        ("qwen-cn", Decimal("3.00")),
        ("gpt-utc", Decimal("4.50")),
    }


def test_build_view_state_uses_per_account_month_prefixes(monkeypatch):
    from token_plan_monitor.metered import reconciler
    from token_plan_monitor.metered.reconciler import CN_BILLING_TZ

    # Pin non-CN accounts to UTC so the assertion is host-timezone independent.
    monkeypatch.setattr(
        reconciler,
        "_billing_tz_for_provider",
        lambda provider: CN_BILLING_TZ if provider == "deepseek" else UTC,
    )
    now = datetime(2026, 12, 31, 18, 0, tzinfo=UTC)
    cfg_cn = MeteredAccountConfig(account_id="cn-1", provider="deepseek", label="CN", currency="CNY")
    cfg_utc = MeteredAccountConfig(
        account_id="utc-1", provider="openai_compatible", label="UTC", currency="USD"
    )
    bills = [
        OfficialDailyBill(
            date="2027-01-01", account_id="cn-1", model="qwen-cn",
            usage=TokenUsageBreakdown(100, 50, 0, 0, 0, 1),
            actual_cost=Decimal("2.00"), currency="CNY",
        ),
        OfficialDailyBill(
            date="2026-12-30", account_id="utc-1", model="gpt-utc",
            usage=TokenUsageBreakdown(100, 50, 0, 0, 0, 1),
            actual_cost=Decimal("3.00"), currency="USD",
        ),
        OfficialDailyBill(
            date="2027-01-01", account_id="utc-1", model="gpt-utc-future",
            usage=TokenUsageBreakdown(100, 50, 0, 0, 0, 1),
            actual_cost=Decimal("9.00"), currency="USD",
        ),
    ]
    events = [
        _ledger_event(
            "cn-new", datetime(2027, 1, 2, 4, 0, tzinfo=UTC), "cn-1", "deepseek", "qwen-cn",
            Decimal("1.00"), "CNY",
        ),
        _ledger_event(
            "cn-old", datetime(2026, 12, 15, 12, 0, tzinfo=UTC), "cn-1", "deepseek", "qwen-cn-old",
            Decimal("5.00"), "CNY",
        ),
        _ledger_event(
            "utc-dec", datetime(2026, 12, 31, 17, 0, tzinfo=UTC), "utc-1", "openai_compatible",
            "gpt-utc", Decimal("1.50"), "USD",
        ),
        _ledger_event(
            "utc-jan", datetime(2027, 1, 1, 1, 0, tzinfo=UTC), "utc-1", "openai_compatible",
            "gpt-utc-future", Decimal("9.00"), "USD",
        ),
    ]
    cn_state = reconcile_account(cfg_cn, balance=None, bills=bills, events=events, now=now)
    utc_state = reconcile_account(cfg_utc, balance=None, bills=bills, events=events, now=now)
    view = build_view_state([cn_state, utc_state], events=events, bills=bills, now=now)
    assert {(r.model, r.cost) for r in view.model_summaries} == {
        ("qwen-cn", Decimal("3.00")),
        ("gpt-utc", Decimal("4.50")),
    }


def test_disabled_account_excluded_from_aggregates_and_restored_on_reenable():
    from token_plan_monitor.metered.presentation import (
        metered_card_view_model,
        metered_details_view_model,
    )

    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    cfg_on = MeteredAccountConfig(account_id="on-1", provider="deepseek", label="启用", currency="CNY")
    cfg_off = MeteredAccountConfig(
        account_id="off-1", provider="deepseek", label="停用", currency="CNY", enabled=False
    )
    ev_on = MeteredLedgerEvent(
        event_id="on-ev",
        timestamp=now,
        account_id="on-1",
        provider="deepseek",
        model="deepseek-chat",
        usage=TokenUsageBreakdown(100, 50, 0, 0, 0, 1),
        estimated_cost=Decimal("1.00"),
        cache_saved_cost=Decimal("0.10"),
        currency="CNY",
    )
    ev_off = MeteredLedgerEvent(
        event_id="off-ev",
        timestamp=now,
        account_id="off-1",
        provider="deepseek",
        model="deepseek-chat",
        usage=TokenUsageBreakdown(100, 50, 0, 0, 0, 1),
        estimated_cost=Decimal("2.00"),
        cache_saved_cost=Decimal("0.20"),
        currency="CNY",
    )
    s_on = reconcile_account(cfg_on, balance=None, bills=(), events=[ev_on, ev_off], now=now)
    s_off = reconcile_account(
        cfg_off, balance=None, bills=(), events=[ev_on, ev_off], status="disabled", now=now
    )
    s_off_enabled = reconcile_account(
        replace(cfg_off, enabled=True), balance=None, bills=(), events=[ev_on, ev_off], now=now
    )

    disabled_view = build_view_state([s_on, s_off], events=[ev_on, ev_off], now=now)
    assert dict(disabled_view.totals_today) == {"CNY": Decimal("1.00")}
    assert dict(disabled_view.totals_month) == {"CNY": Decimal("1.00")}
    assert dict(disabled_view.cache_saved_month) == {"CNY": Decimal("0.10")}
    assert disabled_view.total_tokens_month == 150
    assert disabled_view.live_tokens_per_min == 150
    assert {b.account_id for b in disabled_view.daily_buckets} == {"on-1"}
    assert [ev.account_id for ev in disabled_view.events] == ["on-1"]
    assert sum((m.cost for m in disabled_view.model_summaries), Decimal("0")) == Decimal("1.00")
    # Per-account state keeps the disabled account and its history for later re-enabling.
    off_state = next(a for a in disabled_view.accounts if a.config.account_id == "off-1")
    assert off_state.status == "disabled"
    assert off_state.today_cost == Decimal("2.00")
    off_bucket_costs = [b.primary_cost for b in off_state.daily_buckets]
    assert off_bucket_costs == [Decimal("2.00")]

    card = metered_card_view_model(disabled_view)
    assert [r.account_id for r in card.account_rows] == ["on-1"]
    det = metered_details_view_model(disabled_view)
    assert det.kpis[0].value == "¥1.00"
    assert det.kpis[0].subtitle == "1 次请求"
    assert det.kpis[2].value == "0%"
    assert det.kpis[2].subtitle == "省费 ¥0.10"

    enabled_view = build_view_state([s_on, s_off_enabled], events=[ev_on, ev_off], now=now)
    assert dict(enabled_view.totals_today) == {"CNY": Decimal("3.00")}
    assert dict(enabled_view.totals_month) == {"CNY": Decimal("3.00")}
    assert dict(enabled_view.cache_saved_month) == {"CNY": Decimal("0.30")}
    assert enabled_view.total_tokens_month == 300
    assert enabled_view.live_tokens_per_min == 300
    assert {b.account_id for b in enabled_view.daily_buckets} == {"on-1", "off-1"}
    assert [r.account_id for r in metered_card_view_model(enabled_view).account_rows] == [
        "on-1",
        "off-1",
    ]
    det_enabled = metered_details_view_model(enabled_view)
    assert det_enabled.kpis[0].value == "¥3.00"
    assert det_enabled.kpis[0].subtitle == "2 次请求"
    assert det_enabled.kpis[2].subtitle == "省费 ¥0.30"
