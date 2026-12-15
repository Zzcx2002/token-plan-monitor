from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from token_plan_monitor.core.models import CacheError, Credentials
from token_plan_monitor.core.storage import Storage
from token_plan_monitor.metered import polling as polling_mod
from token_plan_monitor.metered import reconciler as reconciler_mod
from token_plan_monitor.metered.alerts import evaluate_metered_alerts
from token_plan_monitor.metered.clients.bailian_metered import BailianMeteredClient
from token_plan_monitor.metered.clients.generic_openai import GenericOpenAIMeteredClient
from token_plan_monitor.metered.clients.mimo import MAX_BILL_PAGES, XiaomiMiMoClient
from token_plan_monitor.metered.clients.volcengine_metered import VolcengineMeteredClient
from token_plan_monitor.metered.log_reader import CLAUDE_LOG_ACCOUNT_ID, MeteredLogReader
from token_plan_monitor.metered.models import (
    METERED_PROVIDER_BAILIAN,
    METERED_PROVIDER_DEEPSEEK,
    METERED_PROVIDER_OPENAI_COMPAT,
    METERED_PROVIDER_VOLCENGINE,
    METERED_PROVIDER_XIAOMI_MIMO,
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredLedgerEvent,
    MeteredLogReaderConfig,
    MeteredPreferences,
    OfficialDailyBill,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.monitor import MeteredMonitor
from token_plan_monitor.metered.pricing import ModelPriceRule, estimate_cost, match_price_rule
from token_plan_monitor.metered.reconciler import (
    CN_BILLING_PROVIDERS,
    CN_BILLING_TZ,
    build_view_state,
    reconcile_account,
)
from token_plan_monitor.metered.storage import _rollup_metered_events


def test_cn_billing_constants_deduplicated():
    # polling.py is the consumer after the monitor split; the constants must
    # still be defined once in reconciler and imported, not re-created.
    assert polling_mod.CN_BILLING_TZ is reconciler_mod.CN_BILLING_TZ
    assert polling_mod.CN_BILLING_PROVIDERS is reconciler_mod.CN_BILLING_PROVIDERS
    assert CN_BILLING_TZ.utcoffset(None) == timedelta(hours=8)
    assert METERED_PROVIDER_VOLCENGINE in CN_BILLING_PROVIDERS


def test_build_view_state_local_log_suppression_updates_account_cards():
    now = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    official_cfg = MeteredAccountConfig(
        account_id="volc1",
        provider=METERED_PROVIDER_VOLCENGINE,
        label="Volc",
        currency="CNY",
    )
    local_cfg = MeteredAccountConfig(
        account_id=CLAUDE_LOG_ACCOUNT_ID,
        provider=METERED_PROVIDER_OPENAI_COMPAT,
        label="Claude Code",
        currency="USD",
    )
    bill = OfficialDailyBill(
        date="2026-12-01",
        account_id="volc1",
        model="claude-sonnet-4",
        usage=TokenUsageBreakdown(input_tokens=100, output_tokens=50, requests=1),
        actual_cost=Decimal("5.00"),
        currency="CNY",
        source="volcengine_bill",
    )
    ev_suppressed = MeteredLedgerEvent(
        event_id="ev-supp",
        timestamp=now,
        account_id=CLAUDE_LOG_ACCOUNT_ID,
        provider=METERED_PROVIDER_OPENAI_COMPAT,
        model="claude-sonnet-4",
        usage=TokenUsageBreakdown(input_tokens=100, output_tokens=50, requests=1),
        estimated_cost=Decimal("1.50"),
        cache_saved_cost=Decimal("0.20"),
        currency="USD",
        source="local_log",
    )
    ev_kept = MeteredLedgerEvent(
        event_id="ev-kept",
        timestamp=now,
        account_id=CLAUDE_LOG_ACCOUNT_ID,
        provider=METERED_PROVIDER_OPENAI_COMPAT,
        model="claude-haiku-4",
        usage=TokenUsageBreakdown(input_tokens=200, output_tokens=100, requests=1),
        estimated_cost=Decimal("0.50"),
        cache_saved_cost=Decimal("0.10"),
        currency="USD",
        source="local_log",
    )
    events = (ev_suppressed, ev_kept)
    acct_official = reconcile_account(official_cfg, balance=None, events=events, bills=(bill,), now=now)
    acct_local = reconcile_account(local_cfg, balance=None, events=events, bills=(), now=now)

    view = build_view_state(
        (acct_official, acct_local),
        events=events,
        bills=(bill,),
        now=now,
    )
    local_card = next(a for a in view.accounts if a.config.account_id == CLAUDE_LOG_ACCOUNT_ID)
    assert local_card.today_cost == Decimal("0.50")
    assert local_card.month_cost == Decimal("0.50")
    assert local_card.cache_saved_month == Decimal("0.10")
    assert dict(view.totals_today) == {"CNY": Decimal("5.00"), "USD": Decimal("0.50")}
    assert dict(view.totals_month) == {"CNY": Decimal("5.00"), "USD": Decimal("0.50")}


def test_rollup_and_alerts_use_cn_billing_tz():
    # 2026-12-01T16:30:00Z == 2026-12-02T00:30:00+08:00 (next day in CN billing TZ)
    ts = datetime(2026, 12, 1, 16, 30, tzinfo=UTC)
    ev = MeteredLedgerEvent(
        event_id="ev-tz",
        timestamp=ts,
        account_id="ds1",
        provider=METERED_PROVIDER_DEEPSEEK,
        model="deepseek-chat",
        usage=TokenUsageBreakdown(input_tokens=10, output_tokens=5, requests=1),
        estimated_cost=Decimal("1.00"),
        cache_saved_cost=None,
        currency="CNY",
        source="local_proxy",
    )
    rolled = _rollup_metered_events([ev])
    assert len(rolled) == 1
    assert rolled[0].event_id.startswith("rollup-2026-12-02-")

    cfg = MeteredAccountConfig(
        account_id="ds1",
        provider=METERED_PROVIDER_DEEPSEEK,
        label="DeepSeek",
        currency="CNY",
        daily_budget=Decimal("10"),
    )
    acct = MeteredAccountState(config=cfg, status="ok", today_cost=Decimal("9"), month_cost=Decimal("9"))
    alerts, armed, _ = evaluate_metered_alerts((acct,), (), {}, {}, now=ts)
    assert len(alerts) == 1
    assert armed[(cfg.account_id, "daily_budget_80")] == "2026-12-02"


def test_prune_metered_events_evicts_oldest_by_timestamp(tmp_path: Path, monkeypatch):
    from token_plan_monitor.metered import storage as metered_storage_mod

    monkeypatch.setattr(metered_storage_mod, "METERED_MAX_EVENTS_PER_MONTH_FILE", 2)
    storage = Storage(tmp_path)
    base = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    # Write out-of-order timestamps: t+3, t+1, t+2
    events = [
        MeteredLedgerEvent(
            event_id="ev-3",
            timestamp=base + timedelta(minutes=3),
            account_id="ds1",
            provider=METERED_PROVIDER_DEEPSEEK,
            model="deepseek-chat",
            usage=TokenUsageBreakdown(input_tokens=10, output_tokens=5, requests=1),
            estimated_cost=Decimal("0.10"),
            cache_saved_cost=None,
            currency="CNY",
            source="local_proxy",
        ),
        MeteredLedgerEvent(
            event_id="ev-1",
            timestamp=base + timedelta(minutes=1),
            account_id="ds1",
            provider=METERED_PROVIDER_DEEPSEEK,
            model="deepseek-chat",
            usage=TokenUsageBreakdown(input_tokens=10, output_tokens=5, requests=1),
            estimated_cost=Decimal("0.10"),
            cache_saved_cost=None,
            currency="CNY",
            source="local_proxy",
        ),
        MeteredLedgerEvent(
            event_id="ev-2",
            timestamp=base + timedelta(minutes=2),
            account_id="ds1",
            provider=METERED_PROVIDER_DEEPSEEK,
            model="deepseek-chat",
            usage=TokenUsageBreakdown(input_tokens=10, output_tokens=5, requests=1),
            estimated_cost=Decimal("0.10"),
            cache_saved_cost=None,
            currency="CNY",
            source="local_proxy",
        ),
    ]
    storage.append_metered_events_batch(events)
    event_file = next((tmp_path / "metered" / "events").glob("ds1.*.jsonl"))
    storage._prune_metered_events_if_needed(event_file, base + timedelta(hours=1))
    loaded = storage.load_metered_events("ds1")
    ids = [e.event_id for e in loaded]
    # Oldest (ev-1) must be rolled up; newest two (ev-2, ev-3) kept
    assert any(eid.startswith("rollup-") for eid in ids)
    assert "ev-2" in ids
    assert "ev-3" in ids
    assert "ev-1" not in ids


def test_durable_cursor_persistence_and_unsafe_path_guard(tmp_path: Path, monkeypatch):
    claude_root = tmp_path / "claude"
    proj = claude_root / "proj1"
    proj.mkdir(parents=True)
    log_file = proj / "session.jsonl"
    log_file.write_text(
        json.dumps(
            {
                "uuid": "u1",
                "timestamp": "2026-12-01T10:00:00Z",
                "message": {"model": "claude-sonnet-4", "usage": {"input_tokens": 100, "output_tokens": 50}},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    cursor_path = tmp_path / "log_cursors.json"
    storage = Storage(tmp_path / "data")
    prefs = MeteredPreferences(log_reader=MeteredLogReaderConfig(enabled=True, claude_enabled=True))
    storage.save_metered_preferences(prefs)
    monitor = MeteredMonitor(storage)
    monitor._prefs = prefs
    monitor._log_reader = MeteredLogReader(
        claude_root=claude_root,
        codex_root=tmp_path / "codex",
        antigravity_root=tmp_path / "agy",
        cursor_path=cursor_path,
    )

    def fail_append(_events):
        raise CacheError("disk full")

    monkeypatch.setattr(storage, "append_metered_events_batch", fail_append)
    monitor._next_log_poll = 0.0
    monitor._poll_local_logs()
    assert not cursor_path.exists()

    # Now restore real append and verify cursor is committed
    monkeypatch.undo()
    monitor._next_log_poll = 0.0
    monitor._poll_local_logs()
    assert cursor_path.is_file()

    # Unsafe path guard in append_metered_events_batch
    monkeypatch.setattr(
        "token_plan_monitor.metered.storage.is_unsafe_path",
        lambda p: p.name.endswith(".jsonl"),
    )
    ev = MeteredLedgerEvent(
        event_id="ev-u",
        timestamp=datetime(2026, 12, 1, 10, 0, tzinfo=UTC),
        account_id="ds1",
        provider=METERED_PROVIDER_DEEPSEEK,
        model="deepseek-chat",
        usage=TokenUsageBreakdown(input_tokens=1, output_tokens=1, requests=1),
        estimated_cost=Decimal("0.01"),
        cache_saved_cost=None,
        currency="CNY",
        source="local_proxy",
    )
    with pytest.raises(CacheError):
        storage.append_metered_events_batch([ev])


def test_pricing_off_peak_and_currency_preference():
    rule = ModelPriceRule(
        rule_id="custom.ds",
        provider=METERED_PROVIDER_DEEPSEEK,
        model_prefix="deepseek-chat",
        currency="CNY",
        input_per_m=Decimal("2.0"),
        output_per_m=Decimal("8.0"),
        off_peak_multiplier=Decimal("0.5"),
        off_peak_fn="deepseek_utc",
    )
    usage = TokenUsageBreakdown(input_tokens=1_000_000, output_tokens=0, requests=1)
    est_off = estimate_cost(
        METERED_PROVIDER_DEEPSEEK,
        "deepseek-chat",
        usage,
        datetime(2026, 12, 1, 17, 0, tzinfo=UTC),
        overrides=(rule,),
    )
    est_peak = estimate_cost(
        METERED_PROVIDER_DEEPSEEK,
        "deepseek-chat",
        usage,
        datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        overrides=(rule,),
    )
    assert est_off.off_peak_applied is True
    assert est_off.cost == Decimal("1.000000")
    assert est_peak.off_peak_applied is False
    assert est_peak.cost == Decimal("2.000000")

    usd_rule = match_price_rule(METERED_PROVIDER_OPENAI_COMPAT, "deepseek-v3", currency="USD")
    cny_rule = match_price_rule(METERED_PROVIDER_OPENAI_COMPAT, "deepseek-v3", currency="CNY")
    assert usd_rule is not None and usd_rule.currency == "USD"
    assert cny_rule is not None and cny_rule.currency == "CNY"


def test_clients_wave4b_fixes(monkeypatch):
    # 1. MiMo: date range filter, cross-page dedup, repeated page break
    mimo = XiaomiMiMoClient(
        MeteredAccountConfig(account_id="m1", provider=METERED_PROVIDER_XIAOMI_MIMO, label="MiMo"),
        "sk-mimo",
    )
    pages = [
        {
            "data": {
                "items": [
                    {"date": "2026-11-30", "model": "mimo-v2-pro", "actual_amount": "9.99"},
                    {"date": "2026-12-01", "model": "mimo-v2-pro", "actual_amount": "1.20"},
                ],
                "has_more": True,
            }
        },
        {
            "data": {
                "items": [
                    {"date": "2026-12-01", "model": "mimo-v2-pro", "actual_amount": "1.20"},
                ],
                "has_more": True,
            }
        },
    ]
    call_idx = 0

    def fake_mimo_req(_method, _url, **_kw):
        nonlocal call_idx
        resp = pages[min(call_idx, len(pages) - 1)]
        call_idx += 1
        return resp

    monkeypatch.setattr(mimo, "_request_json", fake_mimo_req)
    m_bills = mimo.fetch_daily_bills(date(2026, 12, 1), date(2026, 12, 2))
    # Page-number paging (no cursor) keeps probing after a fully duplicated page
    # so a later page can still contribute new rows; MAX_BILL_PAGES caps the loop.
    assert call_idx == MAX_BILL_PAGES
    assert mimo.last_bills_truncated is True
    assert len(m_bills) == 1
    assert m_bills[0].date == "2026-12-01"
    assert m_bills[0].actual_cost == Decimal("1.20")

    # 2. Bailian: omit server-side ProductCode filter & normalize model name / client-side filter
    creds = Credentials(access_key_id="ak", secret_access_key="sk")
    bailian = BailianMeteredClient(
        MeteredAccountConfig(account_id="b1", provider=METERED_PROVIDER_BAILIAN, label="Bailian"),
        creds,
    )
    bailian_params: list[dict] = []
    monkeypatch.setattr(
        bailian,
        "_call_bss",
        lambda _action, params: bailian_params.append(params)
        or {
            "Data": {
                "Items": [
                    {
                        "ProductCode": "bailian",
                        "InstanceConfig": "model:Qwen3-Max;region:cn-beijing",
                        "BillingDate": "2026-12-01",
                        "PretaxAmount": "3.00",
                        "Currency": "CNY",
                    },
                    {
                        "ProductCode": "ecs",
                        "ProductName": "ECS",
                        "BillingDate": "2026-12-01",
                        "PretaxAmount": "9.00",
                        "Currency": "CNY",
                    },
                ]
            }
        },
    )
    b_bills = bailian.fetch_daily_bills(date(2026, 12, 1), date(2026, 12, 1))
    assert "ProductCode" not in bailian_params[0]
    assert len(b_bills) == 1
    assert b_bills[0].model == "qwen3-max"

    # 3. Volcengine: omit server-side Product filter & client-side filter
    volc = VolcengineMeteredClient(
        MeteredAccountConfig(account_id="v1", provider=METERED_PROVIDER_VOLCENGINE, label="Volc"),
        creds,
    )
    volc_payloads: list[dict] = []
    monkeypatch.setattr(
        volc,
        "_call_billing",
        lambda _action, payload: volc_payloads.append(payload)
        or {
            "Result": {
                "List": [
                    {"ProductCode": "ark", "ModelName": "doubao-pro", "ExpenseDate": "2026-12-01", "PayableAmount": "1.50"},
                    {"ProductCode": "ecs", "ExpenseDate": "2026-12-01", "PayableAmount": "8.00"},
                ]
            }
        },
    )
    v_bills = volc.fetch_daily_bills(date(2026, 12, 1), date(2026, 12, 1))
    assert "Product" not in volc_payloads[0]
    assert len(v_bills) == 1 and v_bills[0].model == "doubao-pro"

    # 4. Generic OpenAI / OpenRouter: always Bearer in fetch_balance
    oa = GenericOpenAIMeteredClient(
        MeteredAccountConfig(
            account_id="or1",
            provider=METERED_PROVIDER_OPENAI_COMPAT,
            label="OpenRouter",
            base_url="https://openrouter.ai/api/compatible",
        ),
        api_key="sk-or-test",
    )
    seen_headers: list[dict] = []
    monkeypatch.setattr(
        oa,
        "_request_json",
        lambda _m, _u, **kw: seen_headers.append(kw["headers"])
        or {"data": {"total_credits": "10", "total_usage": "2"}},
    )
    bal = oa.fetch_balance()
    assert bal is not None and bal.total_available == Decimal("8")
    assert seen_headers[0]["Authorization"] == "Bearer sk-or-test"
    assert "x-api-key" not in seen_headers[0]


def test_r1_suppressed_acct_dates_single_currency_and_pending_retention():
    from token_plan_monitor.metered.log_reader import CLAUDE_LOG_ACCOUNT_ID
    from token_plan_monitor.metered.reconciler import build_view_state, reconcile_account
    from token_plan_monitor.metered.state_builder import merge_incremental_events

    now = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    acct_cfg = MeteredAccountConfig(
        account_id=CLAUDE_LOG_ACCOUNT_ID,
        provider=METERED_PROVIDER_DEEPSEEK,
        label="Local Claude",
        currency="USD",
    )
    # Official bill for "deepseek-chat" on 2026-12-14 -> triggers suppressed_acct_dates for CLAUDE_LOG_ACCOUNT_ID
    bill_overlap = OfficialDailyBill(
        date="2026-12-14",
        account_id="official-1",
        model="deepseek-chat",
        usage=TokenUsageBreakdown(input_tokens=10, output_tokens=5, requests=1),
        actual_cost=Decimal("2.50"),
        currency="USD",
    )
    ev_suppressed = MeteredLedgerEvent(
        event_id="ev-sup",
        timestamp=now,
        account_id=CLAUDE_LOG_ACCOUNT_ID,
        provider=METERED_PROVIDER_DEEPSEEK,
        model="deepseek-chat",
        usage=TokenUsageBreakdown(input_tokens=10, output_tokens=5, requests=1),
        estimated_cost=Decimal("0.50"),
        cache_saved_cost=None,
        currency="USD",
        source="local_log",
    )
    ev_today_usd = MeteredLedgerEvent(
        event_id="ev-usd",
        timestamp=now,
        account_id=CLAUDE_LOG_ACCOUNT_ID,
        provider=METERED_PROVIDER_DEEPSEEK,
        model="claude-sonnet-4",
        usage=TokenUsageBreakdown(input_tokens=100, output_tokens=20, requests=1),
        estimated_cost=Decimal("1.00"),
        cache_saved_cost=Decimal("0.20"),
        currency="USD",
        source="local_log",
    )
    ev_cny = MeteredLedgerEvent(
        event_id="ev-cny",
        timestamp=now,
        account_id=CLAUDE_LOG_ACCOUNT_ID,
        provider=METERED_PROVIDER_DEEPSEEK,
        model="deepseek-reasoner",
        usage=TokenUsageBreakdown(input_tokens=50, output_tokens=10, requests=1),
        estimated_cost=Decimal("7.00"),
        cache_saved_cost=Decimal("0.50"),
        currency="CNY",
        source="local_log",
    )
    acct_state = reconcile_account(
        acct_cfg,
        balance=None,
        bills=(),
        events=[ev_suppressed, ev_today_usd, ev_cny],
        now=now,
    )
    view = build_view_state(
        [acct_state],
        events=[ev_suppressed, ev_today_usd, ev_cny],
        bills=[bill_overlap],
        now=now,
    )
    assert len(view.accounts) == 1
    updated = view.accounts[0]
    assert updated.display_currency == "USD"
    # USD only: today_cost=1.00 (not 1.00+7.00), month_cost=1.00 (not +7.00)
    assert updated.today_cost == Decimal("1.00")
    assert updated.month_cost == Decimal("1.00")
    assert updated.cache_saved_month == Decimal("0.20")
    assert updated.today_status == "estimated"
    assert updated.month_status == "estimated"

    cutoff = now - timedelta(days=90)
    old_ev = MeteredLedgerEvent(
        event_id="ev-old",
        timestamp=cutoff - timedelta(days=1),
        account_id="a1",
        provider=METERED_PROVIDER_DEEPSEEK,
        model="deepseek-chat",
        usage=TokenUsageBreakdown(input_tokens=1, output_tokens=1, requests=1),
        estimated_cost=Decimal("0.01"),
        cache_saved_cost=None,
        currency="USD",
        source="local_log",
    )
    live_ev = MeteredLedgerEvent(
        event_id="ev-live",
        timestamp=now - timedelta(hours=1),
        account_id="a1",
        provider=METERED_PROVIDER_DEEPSEEK,
        model="deepseek-chat",
        usage=TokenUsageBreakdown(input_tokens=1, output_tokens=1, requests=1),
        estimated_cost=Decimal("0.01"),
        cache_saved_cost=None,
        currency="USD",
        source="local_proxy",
    )
    merged, dropped = merge_incremental_events((live_ev,), [old_ev], retention_cutoff=cutoff)
    assert merged == (live_ev,)
    assert dropped == (old_ev,)


def _official_bill(day: str, model: str = "mimo-a", cost: str = "1.00") -> OfficialDailyBill:
    return OfficialDailyBill(
        date=day,
        account_id="mm",
        model=model,
        usage=TokenUsageBreakdown(),
        actual_cost=Decimal(cost),
        currency="CNY",
        source="mimo_daily_bill",
    )


def test_merge_official_bills_empty_fetch_preserves_range_cache():
    from token_plan_monitor.metered.state_builder import merge_official_bills

    existing = [
        _official_bill("2026-08-01"),  # before retention cutoff -> dropped
        _official_bill("2026-11-20"),  # before range, inside retention -> kept
        _official_bill("2026-12-01"),  # inside range -> must survive empty fetch
        _official_bill("2026-12-03"),  # inside range -> must survive empty fetch
    ]
    merged = merge_official_bills(
        existing,
        [],
        date(2026, 12, 1),
        date(2026, 12, 5),
        date(2026, 9, 1),
    )
    assert [b.date for b in merged] == ["2026-11-20", "2026-12-01", "2026-12-03"]


def test_merge_official_bills_nonempty_fetch_still_replaces_range():
    from token_plan_monitor.metered.state_builder import merge_official_bills

    existing = [
        _official_bill("2026-11-20"),
        _official_bill("2026-12-01", cost="1.00"),
    ]
    fetched = [_official_bill("2026-12-02", cost="2.00")]
    merged = merge_official_bills(
        existing,
        fetched,
        date(2026, 12, 1),
        date(2026, 12, 5),
        date(2026, 9, 1),
    )
    assert [b.date for b in merged] == ["2026-11-20", "2026-12-02"]
    assert [str(b.actual_cost) for b in merged] == ["1.00", "2.00"]


def test_merge_official_bills_empty_fetch_keeps_month_start_cache():
    from token_plan_monitor.metered.state_builder import merge_official_bills

    # Month start: upstream returns an empty list (billing window not settled),
    # but yesterday's cached bill must remain visible.
    existing = [
        _official_bill("2026-11-30"),
        _official_bill("2026-12-01"),
    ]
    merged = merge_official_bills(
        existing,
        [],
        date(2026, 12, 1),
        date(2026, 12, 1),
        date(2026, 9, 1),
    )
    assert [b.date for b in merged] == ["2026-11-30", "2026-12-01"]


def test_merge_official_bills_empty_fetch_respects_retention_cutoff():
    from token_plan_monitor.metered.state_builder import merge_official_bills

    # Contract: the retention cutoff governs the kept window even on the empty
    # fallback path and even if a caller ever passes start_d < cutoff_d.
    existing = [
        _official_bill("2026-08-15"),  # inside [start, cutoff) -> must stay dropped
        _official_bill("2026-09-02"),  # inside [cutoff, end] -> survives empty fetch
    ]
    merged = merge_official_bills(
        existing,
        [],
        date(2026, 8, 1),
        date(2026, 12, 5),
        date(2026, 9, 1),
    )
    assert [b.date for b in merged] == ["2026-09-02"]
