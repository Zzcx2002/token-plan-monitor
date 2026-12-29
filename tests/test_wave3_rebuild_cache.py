"""Differential tests for per-account reconciliation memoization (Wave 3 C1a)."""
from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from token_plan_monitor.metered.models import (
    MeteredAccountConfig,
    MeteredBalance,
    MeteredLedgerEvent,
    MeteredPreferences,
    OfficialDailyBill,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.reconcile_cache import ReconcileCache, reconcile_now_bucket
from token_plan_monitor.metered.reconciler import billing_tz_for_provider, reconcile_account
from token_plan_monitor.metered.state_builder import compute_rebuilt_state


def _prefs(acct_a: MeteredAccountConfig, acct_b: MeteredAccountConfig) -> MeteredPreferences:
    return MeteredPreferences(accounts=(acct_a, acct_b))


def _event(
    event_id: str,
    *,
    timestamp: datetime,
    account_id: str,
    provider: str,
    model: str,
    currency: str,
    estimated_cost: str,
    source: str = "local_proxy",
) -> MeteredLedgerEvent:
    return MeteredLedgerEvent(
        event_id=event_id,
        timestamp=timestamp,
        account_id=account_id,
        provider=provider,
        model=model,
        usage=TokenUsageBreakdown(10, 5, 0, 0, 0, 1),
        estimated_cost=Decimal(estimated_cost),
        cache_saved_cost=None,
        currency=currency,
        source=source,
    )


def _bill(account_id: str, model: str, currency: str, cost: str) -> OfficialDailyBill:
    return OfficialDailyBill(
        date="2026-12-10",
        account_id=account_id,
        model=model,
        usage=TokenUsageBreakdown(100, 50, 0, 0, 0, 1),
        actual_cost=Decimal(cost),
        currency=currency,
    )


ACCT_A = MeteredAccountConfig(
    account_id="acct-a", provider="deepseek", label="DeepSeek A", currency="CNY"
)
ACCT_B = MeteredAccountConfig(
    account_id="acct-b", provider="openai_compatible", label="Compat B", currency="USD"
)
NOW = datetime(2026, 12, 10, 3, 59, 30, tzinfo=UTC)  # CN billing time 11:59:30
BILL_A = _bill("acct-a", "deepseek-chat", "CNY", "1.50")
BILL_B = _bill("acct-b", "gpt-4o-mini", "USD", "0.50")
BAL_A = MeteredBalance(currency="CNY", total_available=Decimal("100"))
BAL_A_CHANGED = MeteredBalance(currency="CNY", total_available=Decimal("42"))


def _inputs(
    *,
    now_dt: datetime = NOW,
    prefs: MeteredPreferences | None = None,
    events: list[MeteredLedgerEvent] | None = None,
    bills_by_id: dict[str, list[OfficialDailyBill]] | None = None,
    balances_by_id: dict[str, MeteredBalance | None] | None = None,
    errors_by_id: dict[str, tuple[str | None, str | None]] | None = None,
    truncated_by_id: dict[str, bool] | None = None,
    revision: int = 1,
) -> dict[str, object]:
    """Build keyword arguments for ``compute_rebuilt_state``, copying mutable containers.

    Copying mirrors ``MeteredMonitor._snapshot_rebuild_inputs_locked``: each rebuild
    receives fresh lists/dicts whose elements are the same immutable value objects.
    """
    return {
        "now_dt": now_dt,
        "prefs": prefs if prefs is not None else _prefs(ACCT_A, ACCT_B),
        "events": list(events or []),
        "bills_by_id": {k: list(v) for k, v in (bills_by_id or {}).items()},
        "balances_by_id": dict(balances_by_id or {}),
        "errors_by_id": dict(errors_by_id or {}),
        "last_sync_by_id": {},
        "truncated_by_id": dict(truncated_by_id or {}),
        "armed_alerts": {},
        "spike_cooldowns": {},
        "proxy_running": False,
        "proxy_port": 18765,
        "proxy_error": None,
        "revision": revision,
        "evaluate_alerts": False,
    }


def _run(inputs: dict[str, object], cache: ReconcileCache):
    return compute_rebuilt_state(reconcile_cache=cache, **inputs)


def _base_events() -> list[MeteredLedgerEvent]:
    return [
        _event(
            "ev-a",
            timestamp=NOW - timedelta(minutes=5),
            account_id="acct-a",
            provider="deepseek",
            model="deepseek-chat",
            currency="CNY",
            estimated_cost="0.001",
        ),
        _event(
            "ev-b",
            timestamp=NOW - timedelta(minutes=3),
            account_id="acct-b",
            provider="openai_compatible",
            model="gpt-4o-mini",
            currency="USD",
            estimated_cost="0.002",
        ),
    ]


def test_rebuild_cache_sequence_matches_unmemoized_and_recomputes_expected_accounts() -> None:
    """Full differential sequence: hits, per-account invalidation, identical outputs."""
    prefs = _prefs(ACCT_A, ACCT_B)
    events = _base_events()
    bills = {"acct-a": [BILL_A], "acct-b": []}
    balances: dict[str, MeteredBalance | None] = {"acct-a": BAL_A, "acct-b": None}
    errors: dict[str, tuple[str | None, str | None]] = {}
    truncated: dict[str, bool] = {}

    memo = ReconcileCache()
    baseline = ReconcileCache(enabled=False)

    def run_step(inputs: dict[str, object], *, misses: int, hits: int, calls: int) -> None:
        memo_result = _run(inputs, memo)
        baseline_result = _run(inputs, baseline)
        assert memo_result == baseline_result
        assert (memo.misses, memo.hits, memo.reconcile_calls) == (misses, hits, calls)

    # Initial rebuild: nothing cached yet, both accounts reconcile.
    run_step(
        _inputs(prefs=prefs, events=events, bills_by_id=bills, balances_by_id=balances),
        misses=2,
        hits=0,
        calls=2,
    )

    # Identical rebuild: both accounts memoized.
    run_step(
        _inputs(prefs=prefs, events=events, bills_by_id=bills, balances_by_id=balances),
        misses=2,
        hits=2,
        calls=2,
    )

    # Only account A's balance changed: exactly one fresh reconcile.
    balances = {"acct-a": BAL_A_CHANGED, "acct-b": None}
    run_step(
        _inputs(prefs=prefs, events=events, bills_by_id=bills, balances_by_id=balances),
        misses=3,
        hits=3,
        calls=3,
    )

    # Only account B's bills changed.
    bills = {"acct-a": [BILL_A], "acct-b": [BILL_B]}
    run_step(
        _inputs(prefs=prefs, events=events, bills_by_id=bills, balances_by_id=balances),
        misses=4,
        hits=4,
        calls=4,
    )

    # Only account A's events changed.
    events = [*events, _event(
        "ev-a-2",
        timestamp=NOW - timedelta(minutes=2),
        account_id="acct-a",
        provider="deepseek",
        model="deepseek-chat",
        currency="CNY",
        estimated_cost="0.003",
    )]
    run_step(
        _inputs(prefs=prefs, events=events, bills_by_id=bills, balances_by_id=balances),
        misses=5,
        hits=5,
        calls=5,
    )

    # Account A config changed.
    prefs = _prefs(replace(ACCT_A, currency="USD"), ACCT_B)
    run_step(
        _inputs(prefs=prefs, events=events, bills_by_id=bills, balances_by_id=balances),
        misses=6,
        hits=6,
        calls=6,
    )

    # Account B status flipped to stale.
    errors = {"acct-b": ("boom", "provider")}
    run_step(
        _inputs(
            prefs=prefs,
            events=events,
            bills_by_id=bills,
            balances_by_id=balances,
            errors_by_id=errors,
        ),
        misses=7,
        hits=7,
        calls=7,
    )

    # Account B truncation flag flipped.
    truncated = {"acct-b": True}
    run_step(
        _inputs(
            prefs=prefs,
            events=events,
            bills_by_id=bills,
            balances_by_id=balances,
            errors_by_id=errors,
            truncated_by_id=truncated,
        ),
        misses=8,
        hits=8,
        calls=8,
    )

    # Same minute: still cached even though wall-clock advanced 20 seconds.
    run_step(
        _inputs(
            now_dt=NOW + timedelta(seconds=20),
            prefs=prefs,
            events=events,
            bills_by_id=bills,
            balances_by_id=balances,
            errors_by_id=errors,
            truncated_by_id=truncated,
        ),
        misses=8,
        hits=10,
        calls=8,
    )

    # Minute boundary: bucket changes, so both accounts reconcile again.
    run_step(
        _inputs(
            now_dt=NOW + timedelta(seconds=40),
            prefs=prefs,
            events=events,
            bills_by_id=bills,
            balances_by_id=balances,
            errors_by_id=errors,
            truncated_by_id=truncated,
        ),
        misses=10,
        hits=10,
        calls=10,
    )

    # Back inside the new minute: both cached.
    run_step(
        _inputs(
            now_dt=NOW + timedelta(seconds=55),
            prefs=prefs,
            events=events,
            bills_by_id=bills,
            balances_by_id=balances,
            errors_by_id=errors,
            truncated_by_id=truncated,
        ),
        misses=10,
        hits=12,
        calls=10,
    )


def test_cache_recomputes_only_the_changed_account() -> None:
    """Balance mutation for one account must not recompute the other account."""
    events = _base_events()
    bills = {"acct-a": [BILL_A], "acct-b": []}
    memo = ReconcileCache()
    _run(_inputs(events=events, bills_by_id=bills, balances_by_id={"acct-a": BAL_A}), memo)
    assert memo.reconcile_calls == 2

    _run(
        _inputs(
            events=events,
            bills_by_id=bills,
            balances_by_id={"acct-a": BAL_A_CHANGED},
        ),
        memo,
    )
    assert memo.reconcile_calls == 3
    assert memo.hits == 1

    _run(
        _inputs(
            events=events,
            bills_by_id={"acct-a": [BILL_A], "acct-b": [BILL_B]},
            balances_by_id={"acct-a": BAL_A_CHANGED},
        ),
        memo,
    )
    assert memo.reconcile_calls == 4
    assert memo.hits == 2


def test_events_and_bills_mutations_invalidate_only_their_owner() -> None:
    """Appending an event or bill for one account leaves the other cached."""
    prefs = _prefs(ACCT_A, ACCT_B)
    events = _base_events()
    bills = {"acct-a": [BILL_A]}
    memo = ReconcileCache()
    _run(_inputs(prefs=prefs, events=events, bills_by_id=bills), memo)
    assert memo.reconcile_calls == 2

    grown_events = [
        *events,
        _event(
            "ev-b-2",
            timestamp=NOW - timedelta(minutes=1),
            account_id="acct-b",
            provider="openai_compatible",
            model="gpt-4o-mini",
            currency="USD",
            estimated_cost="0.004",
        ),
    ]
    _run(_inputs(prefs=prefs, events=grown_events, bills_by_id=bills), memo)
    assert memo.reconcile_calls == 3
    assert memo.hits == 1

    grown_bills = {"acct-a": [BILL_A, _bill("acct-a", "deepseek-reasoner", "CNY", "0.25")]}
    _run(_inputs(prefs=prefs, events=grown_events, bills_by_id=grown_bills), memo)
    assert memo.reconcile_calls == 4
    assert memo.hits == 2


def test_cache_matches_direct_reconcile_account_across_scenarios() -> None:
    """Every memoized path, including hits, equals a fresh reconcile at that time."""
    cfg = ACCT_A
    events = _base_events()
    bills = [BILL_A]
    scenarios = [
        (NOW, BAL_A, bills, events, "ok", None),
        (NOW + timedelta(seconds=20), BAL_A, bills, events, "ok", None),  # same bucket hit
        (NOW, BAL_A_CHANGED, bills, events, "ok", None),
        (NOW, BAL_A, [BILL_A, BILL_B], events, "ok", None),
        (NOW, BAL_A, bills, [*events, events[0]], "stale", "boom"),
        (NOW + timedelta(minutes=1), BAL_A, bills, events, "ok", None),
    ]
    cache = ReconcileCache()
    last_synced_at = NOW - timedelta(minutes=6)
    for now, balance, bill_list, event_list, status, error in scenarios:
        cached_state = cache.reconcile(
            cfg,
            balance=balance,
            bills=bill_list,
            events=event_list,
            status=status,
            last_synced_at=last_synced_at,
            error=error,
            error_category="provider" if error else None,
            bills_truncated=False,
            already_deduped=True,
            now=now,
        )
        fresh_state = reconcile_account(
            cfg,
            balance=balance,
            bills=bill_list,
            events=event_list,
            status=status,
            last_synced_at=last_synced_at,
            error=error,
            error_category="provider" if error else None,
            bills_truncated=False,
            already_deduped=True,
            now=now,
        )
        assert cached_state == fresh_state
    assert cache.hits >= 1


def test_minute_bucket_is_output_invariant_across_day_and_minute_boundaries() -> None:
    """Quantized ``now`` never changes day/month selection; boundary rebuilds match."""
    for provider in ("deepseek", "openai_compatible"):
        cfg = MeteredAccountConfig(
            account_id=f"boundary-{provider}",
            provider=provider,
            label="Boundary",
            currency="CNY",
        )
        tz = (
            billing_tz_for_provider(provider)
            or datetime(2026, 12, 11, 12, 0, tzinfo=UTC).astimezone().tzinfo
        )
        # 1. Intra-day minute boundary (same billing day in provider billing timezone)
        intra_before = datetime(2026, 12, 11, 12, 59, 30, tzinfo=tz).astimezone(UTC)
        intra_same_min = intra_before + timedelta(seconds=20)
        intra_next_min = intra_before + timedelta(seconds=40)
        assert reconcile_now_bucket(intra_before, provider) == reconcile_now_bucket(intra_same_min, provider)
        assert reconcile_now_bucket(intra_next_min, provider) != reconcile_now_bucket(intra_before, provider)
        intra_event = _event(
            "intra-boundary-ev",
            timestamp=intra_before,
            account_id=cfg.account_id,
            provider=provider,
            model="m",
            currency="CNY",
            estimated_cost="0.01",
        )
        for now in (intra_before, intra_same_min, intra_next_min):
            state = reconcile_account(cfg, balance=None, bills=(), events=[intra_event], now=now)
            bucket_state = reconcile_account(
                cfg, balance=None, bills=(), events=[intra_event], now=reconcile_now_bucket(now, provider)
            )
            assert state == bucket_state
            assert state.today_cost == Decimal("0.01")
            assert state.month_cost == Decimal("0.01")

        # 2. Explicit billing-timezone midnight boundary (23:59:30 -> 00:00:10 in billing tz)
        mid_before = datetime(2026, 12, 10, 23, 59, 30, tzinfo=tz).astimezone(UTC)
        mid_same_min = mid_before + timedelta(seconds=20)
        mid_after = datetime(2026, 12, 11, 0, 0, 10, tzinfo=tz).astimezone(UTC)
        assert reconcile_now_bucket(mid_before, provider) == reconcile_now_bucket(mid_same_min, provider)
        assert reconcile_now_bucket(mid_after, provider) != reconcile_now_bucket(mid_before, provider)
        mid_event = _event(
            "midnight-boundary-ev",
            timestamp=mid_before,
            account_id=cfg.account_id,
            provider=provider,
            model="m",
            currency="CNY",
            estimated_cost="0.01",
        )
        for now in (mid_before, mid_same_min, mid_after):
            state = reconcile_account(cfg, balance=None, bills=(), events=[mid_event], now=now)
            bucket_state = reconcile_account(
                cfg, balance=None, bills=(), events=[mid_event], now=reconcile_now_bucket(now, provider)
            )
            assert state == bucket_state
            expected_today = (
                Decimal("0.01")
                if mid_before.astimezone(tz).date() == now.astimezone(tz).date()
                else Decimal("0")
            )
            assert state.today_cost == expected_today
            assert state.month_cost == Decimal("0.01")


def test_disabled_cache_is_transparent() -> None:
    """``enabled=False`` recomputes every time without retaining state."""
    prefs = _prefs(ACCT_A, ACCT_B)
    events = _base_events()
    bills = {"acct-a": [BILL_A]}
    baseline = ReconcileCache(enabled=False)
    first = _run(_inputs(prefs=prefs, events=events, bills_by_id=bills), baseline)
    second = _run(_inputs(prefs=prefs, events=events, bills_by_id=bills), baseline)
    assert first == second
    assert baseline.reconcile_calls == 4
    assert baseline.hits == 0
