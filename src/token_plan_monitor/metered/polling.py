"""Account polling and local-log polling workers for ``MeteredMonitor``.

Pure code-motion split from ``monitor.py`` (kept under the 700-line cap); the
functions take the monitor instance duck-typed as ``mon`` and are bound back
as thin methods on ``MeteredMonitor``. No import edge back to ``monitor`` —
the architecture cycle guard counts TYPE_CHECKING imports too.

Transient provider failures back off exponentially and may now be retried
*slower* than the account's normal refresh cadence (up to a one-hour cap), so
a persistently failing account stops being hammered at the healthy rate.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import date, timedelta
from typing import Any

from ..core.models import ConfigurationError, QueryError
from .models import (
    METERED_RETENTION_DAYS,
    MeteredAccountConfig,
    MeteredBalance,
    MeteredLedgerEvent,
    OfficialDailyBill,
)
from .providers import get_metered_provider
from .reconciler import CN_BILLING_PROVIDERS, CN_BILLING_TZ
from .state_builder import merge_official_bills as _merge_official_bills
from .state_builder import poll_account_client
from .storage import event_rank

logger = logging.getLogger(__name__)

TRANSIENT_ERROR_CATEGORIES = frozenset(("network", "rate_limit", "provider", "transient_provider"))

# Adaptive idle wait (C3). When nothing is scheduled (no pending accounts, no
# dirty reconcile, no enabled log reader, no enabled accounts) the monitor used
# to wake every 5s forever. Doubling that wait while the monitor stays idle
# keeps wakeups cheap without delaying anything, because Event.wait() returns
# immediately whenever _wake is set. The idle streak lives on the monitor as
# ``_idle_streak`` (created lazily here because polling.py cannot edit
# monitor.py); it resets to zero on the first iteration that has real work.
IDLE_WAIT_BASE_SECONDS = 5.0
IDLE_WAIT_CAP_SECONDS = 60.0
IDLE_STREAK_EXPONENT_CAP = 4

# Parallel account polling (B7) runs one daemon thread per due account. Joining
# is bounded so a hung provider cannot pin the monitor loop; late finishers are
# still applied under the monitor lock, and the caller stages a dirty reconcile
# so their results are published on the next iteration.
PARALLEL_JOIN_TIMEOUT_SECONDS = 30.0
_JOIN_SLICE_SECONDS = 0.1


def transient_poll_delay(
    refresh_seconds: float, failures: int, retry_after: float | None
) -> float:
    """Delay until the next poll after ``failures`` consecutive transient failures.

    The exponential component is capped at one hour, which deliberately lets it
    exceed the normal refresh cadence: retrying a struggling account as fast as a
    healthy one is what kept it throttled. A provider Retry-After hint outranks
    even that one-hour cap (an explicit 7200s hint is honoured in full) because
    ignoring the server's own instruction only earns more throttling.
    """
    # Once the cap is reached the exponent clamp is behaviourally identical
    # (15 * 2^8 = 3840 >= 3600) and keeps huge failure counts from overflowing.
    backoff_s = min(15.0 * (2.0 ** min(failures - 1, 8)), 3600.0)
    retry_after_s = max(0.0, float(retry_after)) if retry_after is not None else 0.0
    return max(float(refresh_seconds), backoff_s, retry_after_s)


def next_wait_timeout(mon: Any) -> float:
    """Seconds until the next spontaneous monitor iteration.

    Explicit deadlines (dirty-reconcile coalescing, the log-poll cadence and
    each enabled account's next poll) are returned exactly; pending accounts
    still force an immediate 0.0. Only when no deadline exists at all does the
    idle wait adapt: it starts at ``IDLE_WAIT_BASE_SECONDS`` and doubles for
    each consecutive idle call up to ``IDLE_WAIT_CAP_SECONDS``. ``_idle_streak``
    is monitor state and resets as soon as any real deadline appears, so the
    value remains a pure function of the monitor's state.

    A longer idle timeout is safe for ``_run()``: ``Event.wait(timeout)`` still
    returns immediately when ``_wake`` is set by a refresh/log/proxy event, so
    this only stretches the gap between spontaneous polls while genuinely idle.
    """
    with mon._lock:
        now_mono = time.monotonic()
        candidates: list[float] = []
        if mon._pending_accounts:
            mon._idle_streak = 0
            return 0.0
        if mon._dirty_reconcile and mon._dirty_deadline is not None:
            candidates.append(max(0.0, mon._dirty_deadline - now_mono))
        if mon._prefs.log_reader.enabled:
            candidates.append(max(0.0, mon._next_log_poll - now_mono))
        for acct in mon._prefs.accounts:
            if acct.enabled:
                candidates.append(max(0.0, mon._next_poll.get(acct.account_id, now_mono + 60.0) - now_mono))
        if candidates:
            mon._idle_streak = 0
            return min(candidates)

        streak = getattr(mon, "_idle_streak", 0)
        timeout = min(
            IDLE_WAIT_BASE_SECONDS * (2.0 ** min(streak, IDLE_STREAK_EXPONENT_CAP)),
            IDLE_WAIT_CAP_SECONDS,
        )
        mon._idle_streak = min(streak + 1, IDLE_STREAK_EXPONENT_CAP)
        return timeout


def poll_due_accounts(mon: Any) -> None:
    """Poll every due account, concurrently when more than one is due.

    A single due account keeps the existing sequential path (per-account
    rebuild, publish and alert emission). Two or more due accounts are fetched
    in parallel daemon threads and share one batched rebuild/publish/alert
    pass, so N accounts no longer serialise their network latency or publish
    N intermediate states. ``_stop`` is honoured before each thread starts and
    while joining; a stop mid-batch skips the remaining spawns and returns
    without publishing.
    """
    with mon._lock:
        now_mono = time.monotonic()
        due_ids = set(mon._pending_accounts)
        for acct in mon._prefs.accounts:
            if acct.enabled and now_mono >= mon._next_poll.get(acct.account_id, 0.0):
                due_ids.add(acct.account_id)
        mon._pending_accounts.clear()
        accounts_to_poll = [a for a in mon._prefs.accounts if a.enabled and a.account_id in due_ids]

    if not accounts_to_poll or mon._stop.is_set():
        return

    if len(accounts_to_poll) == 1:
        poll_one_account(mon, accounts_to_poll[0])
        return

    _poll_accounts_parallel(mon, accounts_to_poll)


def _poll_accounts_parallel(mon: Any, accounts: list[MeteredAccountConfig]) -> None:
    errors: list[Exception] = []
    threads: list[threading.Thread] = []
    for acct in accounts:
        if mon._stop.is_set():
            break
        thread = threading.Thread(
            target=_poll_account_thread,
            args=(mon, acct, errors),
            name=f"metered-poll-{acct.account_id}",
            daemon=True,
        )
        threads.append(thread)
        thread.start()

    fully_joined = _join_poll_threads(mon, threads)
    if mon._stop.is_set():
        return
    if not fully_joined:
        # A fetch outlived the join budget. Its bookkeeping still lands under
        # the lock, so stage an immediate reconcile to publish it shortly.
        with mon._lock:
            mon._dirty_reconcile = True
            mon._dirty_deadline = time.monotonic()
        mon._wake.set()
    if errors:
        # Mirror the sequential path: an unexpected failure aborts this
        # iteration and surfaces to _run()'s error handler. Siblings that
        # fetched fine already locked their results in under the monitor
        # lock, so stage a reconcile — without it their UI state would stay
        # unpublished until some account's next poll (up to a full refresh
        # interval), unlike the sequential path which published each account
        # right after its own poll.
        with mon._lock:
            mon._dirty_reconcile = True
            mon._dirty_deadline = time.monotonic()
        mon._wake.set()
        raise errors[0]

    alerts = mon._rebuild_state(evaluate_alerts=True)
    mon._publish()
    mon._emit_alerts(alerts)


def _poll_account_thread(
    mon: Any, acct: MeteredAccountConfig, errors: list[Exception]
) -> None:
    if mon._stop.is_set():
        return
    try:
        _poll_account_work(mon, acct)
    except Exception as exc:  # surfaced by _poll_accounts_parallel after joining
        errors.append(exc)


def _join_poll_threads(mon: Any, threads: list[threading.Thread]) -> bool:
    """Join every poll thread within a shared deadline, bailing out on stop.

    Returns ``False`` when a thread is still running (timeout or stop), so the
    caller can decide whether to reconcile later or return immediately. Threads
    are daemons, so a slow provider can never block interpreter shutdown.
    """
    deadline = time.monotonic() + PARALLEL_JOIN_TIMEOUT_SECONDS
    for thread in threads:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or mon._stop.is_set():
                return False
            thread.join(timeout=min(remaining, _JOIN_SLICE_SECONDS))
            if not thread.is_alive():
                break
    return True


def poll_one_account(mon: Any, acct: MeteredAccountConfig) -> None:
    """Fetch one account, then rebuild/publish immediately (direct-call path)."""
    _poll_account_work(mon, acct)
    alerts = mon._rebuild_state(evaluate_alerts=True)
    mon._publish()
    mon._emit_alerts(alerts)


def _poll_account_work(mon: Any, acct: MeteredAccountConfig) -> None:
    """Per-account fetch and bookkeeping without the rebuild/publish tail.

    Only per-account keys plus shared dicts guarded by ``mon._lock`` are touched,
    which is what makes parallel account polling safe. Storage writes for each
    account go to a distinct file and the storage layer serialises them.
    """
    spec = get_metered_provider(acct.provider)
    now_dt = mon.clock()
    billing_tz = CN_BILLING_TZ if acct.provider in CN_BILLING_PROVIDERS else None
    billing_today = (now_dt.astimezone(billing_tz) if billing_tz else now_dt.astimezone()).date()
    month_start = date(billing_today.year, billing_today.month, 1)
    with mon._lock:
        is_manual_full = acct.account_id in mon._full_bill_refresh_accounts
        mon._full_bill_refresh_accounts.discard(acct.account_id)
        has_cached_bills = bool(mon._bills.get(acct.account_id))
        last_sync_dt = mon._last_sync.get(acct.account_id)
        existing_dates = {b.date for b in mon._bills.get(acct.account_id, ())}
    if is_manual_full or last_sync_dt is None or not has_cached_bills:
        start_d = month_start
        if billing_today.day <= 3:
            yesterday_str = (billing_today - timedelta(days=1)).isoformat()
            prev_month_end_str = (month_start - timedelta(days=1)).isoformat()
            if yesterday_str not in existing_dates or prev_month_end_str not in existing_dates:
                start_d = billing_today - timedelta(days=7)
    else:
        last_sync_date = (
            last_sync_dt.astimezone(billing_tz) if billing_tz else last_sync_dt.astimezone()
        ).date()
        start_d = max(
            month_start,
            min(billing_today - timedelta(days=2), last_sync_date - timedelta(days=1)),
        )

    with mon._lock:
        mon._refreshing_accounts.add(acct.account_id)

    balance: MeteredBalance | None = None
    bills: list[OfficialDailyBill] | None = None
    truncated = False
    err_msg: str | None = None
    err_cat: str | None = None
    error_details: dict[str, Any] = {}

    try:
        try:
            api_key, creds = mon._resolve_secrets(acct)
            if spec.auth_kind == "ak_sk" and creds is None:
                raise ConfigurationError("AK/SK 未配置")
            if spec.auth_kind == "api_key" and not api_key:
                raise ConfigurationError("API Key 未配置")
            balance, bills, truncated, err_msg, err_cat = poll_account_client(
                acct=acct,
                spec=spec,
                api_key=api_key,
                creds=creds,
                client_factory=mon.client_factory,
                clock=mon.clock,
                start_d=start_d,
                billing_today=billing_today,
                error_details=error_details,
            )
        except QueryError as exc:
            err_msg, err_cat = exc.message, exc.category
            error_details["retry_after"] = exc.retry_after
        except Exception as exc:
            logger.exception("Unexpected error preparing metered client %s", acct.account_id)
            err_msg, err_cat = str(exc) or "未知错误", "provider"

        cutoff_d = billing_today - timedelta(days=METERED_RETENTION_DAYS)
        with mon._lock:
            if err_msg is None:
                mon._consecutive_errors.pop(acct.account_id, None)
                delay_s = float(acct.refresh_minutes * 60)
                mon._errors.pop(acct.account_id, None)
                mon._last_sync[acct.account_id] = now_dt
            else:
                if err_cat in TRANSIENT_ERROR_CATEGORIES:
                    failures = mon._consecutive_errors.get(acct.account_id, 0) + 1
                    mon._consecutive_errors[acct.account_id] = failures
                    delay_s = transient_poll_delay(
                        acct.refresh_minutes * 60,
                        failures,
                        error_details.get("retry_after"),
                    )
                else:
                    mon._consecutive_errors.pop(acct.account_id, None)
                    delay_s = float(acct.refresh_minutes * 60)
                mon._errors[acct.account_id] = (err_msg, err_cat)
            mon._next_poll[acct.account_id] = time.monotonic() + delay_s

            if balance is not None:
                mon._balances[acct.account_id] = balance
            if bills is not None:
                mon._bills[acct.account_id] = _merge_official_bills(
                    mon._bills.get(acct.account_id, ()),
                    bills,
                    start_d,
                    billing_today,
                    cutoff_d,
                )
                mon._bills_truncated[acct.account_id] = truncated
            saved_bills = (
                mon._bills.get(acct.account_id, [])
                if (balance is not None or bills is not None)
                else None
            )
            saved_bal = mon._balances.get(acct.account_id)
            mon._mutation_gen += 1

        if saved_bills is not None:
            try:
                mon.storage.save_official_bills(acct.account_id, saved_bills, balance=saved_bal)
            except Exception:
                logger.exception("Failed saving official bills cache for %s", acct.account_id)
    finally:
        with mon._lock:
            mon._refreshing_accounts.discard(acct.account_id)


def poll_local_logs(mon: Any) -> None:
    with mon._lock:
        cfg = mon._prefs.log_reader
        if not cfg.enabled or time.monotonic() < mon._next_log_poll:
            return
        mon._next_log_poll = time.monotonic() + mon.LOG_POLL_SECONDS

    cursor_snap = mon._log_reader.snapshot_cursors()
    try:
        new_events = mon._log_reader.poll(cfg, commit=False)
    except TypeError as exc:
        if "commit" not in str(exc):
            raise
        new_events = mon._log_reader.poll(cfg)
    if not new_events:
        mon._log_reader.commit_cursors()
        return

    deduped_batch: dict[str, MeteredLedgerEvent] = {}
    for ev in new_events:
        prev_ev = deduped_batch.get(ev.event_id)
        if prev_ev is None or event_rank(ev) > event_rank(prev_ev):
            deduped_batch[ev.event_id] = ev

    with mon._lock:
        unseen: list[MeteredLedgerEvent] = []
        for ev in deduped_batch.values():
            rank = event_rank(ev)
            prev_rank = mon._known_ranks.get(ev.event_id)
            if prev_rank is None or rank > prev_rank:
                unseen.append(ev)
    if not unseen:
        mon._log_reader.commit_cursors()
        return
    try:
        mon.storage.append_metered_events_batch(unseen)
    except Exception:
        logger.exception("Failed persisting log-reader events batch")
        mon._log_reader.restore_cursors(cursor_snap)
        return
    mon._log_reader.commit_cursors()
    with mon._lock:
        for ev in unseen:
            rank = event_rank(ev)
            prev_rank = mon._known_ranks.get(ev.event_id)
            if prev_rank is None or rank > prev_rank:
                mon._known_ranks[ev.event_id] = rank
                if ev.event_id in mon._known_event_ids:
                    mon._has_rank_upgrade = True
                mon._pending_events.append(ev)
                mon._known_event_ids.add(ev.event_id)
        mon._mutation_gen += 1
    alerts = mon._rebuild_state(evaluate_alerts=True)
    mon._publish()
    mon._emit_alerts(alerts)
