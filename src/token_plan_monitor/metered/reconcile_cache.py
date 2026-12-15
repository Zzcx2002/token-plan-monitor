"""Per-account memoization for the pure metered reconciliation step.

``reconcile_account`` is a pure function of its arguments. A rebuild triggered by
one account's balance or bill change currently recomputes every configured
account, which is the rebuild hotspot with many accounts. ``ReconcileCache``
retains the last input snapshot and result per account id; a changed snapshot
invalidates the entry naturally, so there is no manual invalidation bookkeeping.
"""
from __future__ import annotations

import threading
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

from .models import (
    DailyCostBucket,
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredBalance,
    MeteredLedgerEvent,
    OfficialDailyBill,
)
from .reconciler import billing_tz_for_provider, reconcile_account


def reconcile_now_bucket(now: datetime | None, provider: str) -> datetime:
    """Floor ``now`` to the minute in the account's billing timezone.

    ``reconcile_account`` consumes ``now`` only through ``strftime("%Y-%m-%d")``
    and ``strftime("%Y-%m")`` after converting to the billing timezone, so a
    minute bucket in that same timezone cannot change any output: flooring within
    a minute can never cross a day or month boundary.
    """
    current = now if now is not None else datetime.now(UTC)
    local_now = current.astimezone(billing_tz_for_provider(provider))
    return local_now.replace(second=0, microsecond=0)


@dataclass(frozen=True)
class _ReconcileSnapshot:
    """Immutable snapshot of every input that can change ``reconcile_account`` output."""

    config: MeteredAccountConfig
    balance: MeteredBalance | None
    bills: tuple[OfficialDailyBill, ...]
    events: tuple[MeteredLedgerEvent, ...]
    status: str
    last_synced_at: datetime | None
    error: str | None
    error_category: str | None
    bills_truncated: bool
    already_deduped: bool
    now_bucket: datetime
    cached_prior_buckets: tuple[DailyCostBucket, ...] | None = None


class ReconcileCache:
    """Bounded per-account memo for ``reconcile_account``.

    One snapshot/state pair is retained per account id, so memory stays O(accounts)
    even when inputs or the time bucket churn. ``enabled=False`` turns the object
    into a transparent pass-through that still exposes call statistics, which is
    useful for differential tests.
    """

    __slots__ = ("enabled", "hits", "misses", "reconcile_calls", "_entries", "_lock", "_gen")

    def __init__(self, *, enabled: bool = True) -> None:
        self.enabled = enabled
        self.hits = 0
        self.misses = 0
        self.reconcile_calls = 0
        self._entries: dict[str, tuple[_ReconcileSnapshot, MeteredAccountState]] = {}
        self._lock = threading.Lock()
        self._gen = 0

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._gen += 1

    def reconcile(
        self,
        config: MeteredAccountConfig,
        *,
        balance: MeteredBalance | None,
        bills: Iterable[OfficialDailyBill],
        events: Iterable[MeteredLedgerEvent],
        status: str = "ok",
        last_synced_at: datetime | None = None,
        error: str | None = None,
        error_category: str | None = None,
        bills_truncated: bool = False,
        already_deduped: bool = False,
        cached_prior_buckets: tuple[DailyCostBucket, ...] | None = None,
        now: datetime | None = None,
    ) -> MeteredAccountState:
        """Return the reconciled account state, reusing the last identical snapshot."""
        current_now = now if now is not None else datetime.now(UTC)
        bill_tuple = bills if isinstance(bills, tuple) else tuple(bills)
        event_tuple = events if isinstance(events, tuple) else tuple(events)
        snapshot = _ReconcileSnapshot(
            config=config,
            balance=balance,
            bills=bill_tuple,
            events=event_tuple,
            status=status,
            last_synced_at=last_synced_at,
            error=error,
            error_category=error_category,
            bills_truncated=bills_truncated,
            already_deduped=already_deduped,
            now_bucket=reconcile_now_bucket(current_now, config.provider),
            cached_prior_buckets=cached_prior_buckets,
        )

        with self._lock:
            gen = self._gen
            if self.enabled:
                cached = self._entries.get(config.account_id)
                if cached is not None and cached[0] == snapshot:
                    self.hits += 1
                    return cached[1]
            self.misses += 1
            self.reconcile_calls += 1

        state = reconcile_account(
            config,
            balance=balance,
            bills=bill_tuple,
            events=event_tuple,
            status=status,
            last_synced_at=last_synced_at,
            error=error,
            error_category=error_category,
            bills_truncated=bills_truncated,
            already_deduped=already_deduped,
            cached_prior_buckets=cached_prior_buckets,
            now=current_now,
        )
        if self.enabled:
            with self._lock:
                if self._gen == gen:
                    self._entries[config.account_id] = (snapshot, state)
        return state
