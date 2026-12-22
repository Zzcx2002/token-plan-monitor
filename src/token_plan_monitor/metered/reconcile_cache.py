"""Per-account reconciliation memoization, historical model buckets, and TokenStats cache."""
from __future__ import annotations

import threading
from bisect import bisect_left
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .models import (
    DailyCostBucket,
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredBalance,
    MeteredLedgerEvent,
    ModelCostSummary,
    OfficialDailyBill,
)
from .reconciler import billing_tz_for_provider, build_model_breakdown, reconcile_account
from .token_stats_cache import (
    TOKEN_STATS_CACHE as TOKEN_STATS_CACHE,
)
from .token_stats_cache import (
    PriorDayCell as PriorDayCell,
)
from .token_stats_cache import (
    PriorTokenBucketsEntry as PriorTokenBucketsEntry,
)
from .token_stats_cache import (
    TokenInt7 as TokenInt7,
)
from .token_stats_cache import (
    TokenStatsCache as TokenStatsCache,
)
from .token_stats_cache import (
    collect_multiday_token_aggregates as collect_multiday_token_aggregates,
)
from .token_stats_cache import (
    counts_tuple_from_usage as counts_tuple_from_usage,
)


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


@dataclass(frozen=True)
class _PriorModelMemo:
    """Immutable `< today` monthly per-model rows for one account."""

    today_str: str
    month_prefix: str
    utcoffset: timedelta | None
    prior_bills: tuple[OfficialDailyBill, ...]
    prior_buckets: tuple[DailyCostBucket, ...]
    prior_events: tuple[MeteredLedgerEvent, ...]
    prior_model_rows: tuple[ModelCostSummary, ...]


class ReconcileCache:
    """Bounded per-account memo for ``reconcile_account`` + ``< today`` model rows."""

    __slots__ = (
        "enabled", "hits", "misses", "reconcile_calls", "prior_model_hits",
        "_entries", "_prior_models", "_lock", "_gen",
    )

    def __init__(self, *, enabled: bool = True) -> None:
        self.enabled = enabled
        self.hits = 0
        self.misses = 0
        self.reconcile_calls = 0
        self.prior_model_hits = 0
        self._entries: dict[str, tuple[_ReconcileSnapshot, MeteredAccountState]] = {}
        self._prior_models: dict[str, _PriorModelMemo] = {}
        self._lock = threading.Lock()
        self._gen = 0

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._prior_models.clear()
            self._gen += 1

    def drop_accounts(self, account_ids: Iterable[str]) -> None:
        ids = tuple(account_ids)
        if not ids:
            return
        with self._lock:
            for aid in ids:
                self._entries.pop(aid, None)
                self._prior_models.pop(aid, None)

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
            existing_prior_memo = self._prior_models.get(config.account_id) if self.enabled else None

        cached_prior_model_rows: tuple[ModelCostSummary, ...] | None = None
        new_prior_memo_parts: tuple[
            str, str, timedelta | None, tuple[OfficialDailyBill, ...],
            tuple[MeteredLedgerEvent, ...], tuple[ModelCostSummary, ...],
        ] | None = None
        if self.enabled and already_deduped and (not event_tuple or event_tuple[0].timestamp <= event_tuple[-1].timestamp):
            btz = billing_tz_for_provider(config.provider)
            local_now = current_now.astimezone(btz)
            today_str = local_now.strftime("%Y-%m-%d")
            month_prefix = local_now.strftime("%Y-%m")
            local_utcoffset = local_now.utcoffset()
            today_start_utc = local_now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
            idx = bisect_left(event_tuple, today_start_utc - timedelta(hours=2), key=lambda e: e.timestamp)
            while idx < len(event_tuple) and event_tuple[idx].timestamp.astimezone(btz).strftime("%Y-%m-%d") < today_str:
                idx += 1
            prior_end = idx
            prior_bills = tuple(
                b for b in bill_tuple
                if b.account_id == config.account_id and b.date.startswith(month_prefix) and b.date < today_str
            )
            if (
                existing_prior_memo is not None
                and existing_prior_memo.today_str == today_str
                and existing_prior_memo.month_prefix == month_prefix
                and existing_prior_memo.utcoffset == local_utcoffset
                and existing_prior_memo.prior_bills == prior_bills
                and len(existing_prior_memo.prior_events) == prior_end
                and (
                    (cached_prior_buckets is not None and existing_prior_memo.prior_buckets == cached_prior_buckets)
                    or existing_prior_memo.prior_events == event_tuple[:prior_end]
                )
            ):
                cached_prior_model_rows = existing_prior_memo.prior_model_rows
                with self._lock:
                    self.prior_model_hits += 1
            elif prior_end > 0 or prior_bills:
                month_start_utc = local_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(UTC) - timedelta(days=1)
                m_lo = bisect_left(event_tuple, month_start_utc, key=lambda e: e.timestamp)
                prior_month_evs = [e for e in event_tuple[m_lo:prior_end] if e.account_id == config.account_id]
                cached_prior_model_rows = build_model_breakdown(
                    prior_month_evs,
                    prior_bills,
                    month_prefix=month_prefix,
                    top_n=None,
                    tz_by_account={config.account_id: btz},
                    date_lt=today_str,
                )
                new_prior_memo_parts = (
                    today_str, month_prefix, local_utcoffset, prior_bills,
                    event_tuple[:prior_end], cached_prior_model_rows,
                )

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
            cached_prior_model_rows=cached_prior_model_rows,
            now=current_now,
        )
        if self.enabled:
            with self._lock:
                if self._gen == gen:
                    self._entries[config.account_id] = (snapshot, state)
                    if new_prior_memo_parts is not None:
                        t_str, m_pref, u_off, p_bills, p_evs, p_rows = new_prior_memo_parts
                        self._prior_models[config.account_id] = _PriorModelMemo(
                            today_str=t_str,
                            month_prefix=m_pref,
                            utcoffset=u_off,
                            prior_bills=p_bills,
                            prior_buckets=tuple(b for b in state.daily_buckets if b.date < t_str),
                            prior_events=p_evs,
                            prior_model_rows=p_rows,
                        )
        return state
