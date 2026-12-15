"""Local agent log polling, persistence, and live-rate decay helpers for MeteredMonitor."""
from __future__ import annotations

import logging
import secrets
import threading
from bisect import bisect_left
from collections.abc import Callable, Sequence
from datetime import date, datetime, timedelta
from typing import Any

from ..core.models import CacheError, ConfigurationError
from .models import (
    METERED_RETENTION_DAYS,
    MeteredLedgerEvent,
    MeteredLogReaderConfig,
    MeteredPreferences,
)
from .reconciler import deduplicate_events
from .storage import event_rank

logger = logging.getLogger(__name__)


def collect_proxy_secrets(storage: Any, prefs: Any) -> tuple[dict[str, str | None], bool]:
    """Load API keys for enabled proxy-injected accounts and report token need."""
    secrets_map: dict[str, str | None] = {}
    needs_proxy_token = any(
        acct.enabled and (acct.proxy_inject_key or not acct.allow_unauthenticated_passthrough)
        for acct in prefs.accounts
    )
    for acct in prefs.accounts:
        if acct.enabled and acct.proxy_inject_key:
            try:
                secrets_map[acct.account_id] = storage.load_metered_secret(acct.account_id, "api_key")
            except ConfigurationError:
                secrets_map[acct.account_id] = None
    return secrets_map, needs_proxy_token


def get_or_create_proxy_token(storage: Any) -> str | None:
    """Load or lazily generate and persist the local proxy bearer token."""
    try:
        existing = storage.load_metered_proxy_token()
    except ConfigurationError:
        return None
    if existing:
        return str(existing)
    token = f"tpm_local_{secrets.token_hex(16)}"
    try:
        storage.save_metered_proxy_token(token)
    except ConfigurationError:
        return None
    return token


def compute_monitor_wait_timeout(
    *,
    pending_accounts: bool,
    dirty_reconcile: bool,
    dirty_deadline: float | None,
    log_enabled: bool,
    next_log_poll: float,
    live_tokens_per_min: int,
    events: Sequence[MeteredLedgerEvent],
    now_dt: datetime,
    decay_window_seconds: float,
    accounts: Sequence[Any],
    next_poll: dict[str, float],
    now_mono: float,
    prefs_dirty: bool = False,
    pending_hydrate: bool = False,
    next_decay_at: float = 0.0,
) -> float:
    """Compute sleep timeout until the next due poll, coalesce, or rate-decay event."""
    if pending_accounts or prefs_dirty or pending_hydrate:
        return 0.0
    candidates: list[float] = []
    if dirty_reconcile and dirty_deadline is not None:
        candidates.append(max(0.0, dirty_deadline - now_mono))
    if log_enabled:
        candidates.append(max(0.0, next_log_poll - now_mono))
    if live_tokens_per_min > 0:
        live_now, decay_wait = compute_live_rate_and_decay_wait(events, now_dt, decay_window_seconds)
        if live_now != live_tokens_per_min:
            if now_mono >= next_decay_at:
                return 0.0
            candidates.append(max(0.0, next_decay_at - now_mono))
        elif decay_wait is not None:
            candidates.append(max(decay_wait, max(0.0, next_decay_at - now_mono)))
    for acct in accounts:
        if acct.enabled:
            candidates.append(max(0.0, next_poll.get(acct.account_id, now_mono + 60.0) - now_mono))
    return min(candidates) if candidates else 5.0


def compute_poll_delay_seconds(
    *,
    err_cat: str | None,
    consecutive_errors: dict[str, int],
    account_id: str,
    refresh_minutes: int,
    transient_categories: frozenset[str],
) -> float:
    """Compute next poll delay with exponential backoff on transient errors."""
    base = float(refresh_minutes * 60)
    if err_cat in transient_categories:
        failures = consecutive_errors.get(account_id, 0) + 1
        consecutive_errors[account_id] = failures
        return float(min(refresh_minutes * 60, 15 * (2 ** min(failures - 1, 5))))
    consecutive_errors.pop(account_id, None)
    return base


def compute_live_rate_and_decay_wait(
    events: Sequence[MeteredLedgerEvent],
    now_dt: datetime,
    window_seconds: float,
) -> tuple[int, float | None]:
    """Compute live tokens inside ``window_seconds`` via binary search and expiry wait."""
    if not events:
        return 0, None
    cutoff = now_dt - timedelta(seconds=window_seconds)
    idx = bisect_left(events, cutoff, key=lambda ev: ev.timestamp)
    if idx >= len(events):
        return 0, None
    live_total = sum(ev.usage.total_tokens for ev in events[idx:])
    earliest = events[idx].timestamp
    wait_s = (earliest + timedelta(seconds=window_seconds) - now_dt).total_seconds()
    return live_total, max(0.05, min(window_seconds + 1.0, wait_s))


def poll_and_persist_local_logs(
    *,
    log_reader: Any,
    cfg: MeteredLogReaderConfig,
    storage: Any,
    lock: threading.RLock,
    known_ranks: dict[str, tuple[int, int, int]],
    known_event_ids: set[str],
    pending_events: list[MeteredLedgerEvent],
    on_rank_upgrade: Callable[[], None],
    on_mutation: Callable[[list[MeteredLedgerEvent]], None],
) -> list[MeteredLedgerEvent]:
    """Poll ``log_reader``, persist unseen/upgraded events, and enqueue pending items."""
    cursor_snap = log_reader.snapshot_cursors()
    try:
        new_events = log_reader.poll(cfg, commit=False)
    except TypeError as exc:
        if "commit" not in str(exc):
            raise
        new_events = log_reader.poll(cfg)
    if not new_events:
        log_reader.commit_cursors()
        return []

    deduped_batch: dict[str, MeteredLedgerEvent] = {}
    for ev in new_events:
        prev_ev = deduped_batch.get(ev.event_id)
        if prev_ev is None or event_rank(ev) > event_rank(prev_ev):
            deduped_batch[ev.event_id] = ev

    with lock:
        unseen: list[MeteredLedgerEvent] = []
        for ev in deduped_batch.values():
            rank = event_rank(ev)
            prev_rank = known_ranks.get(ev.event_id)
            if prev_rank is None or rank > prev_rank:
                unseen.append(ev)
    if not unseen:
        log_reader.commit_cursors()
        return []

    try:
        storage.append_metered_events_batch(unseen)
    except Exception:
        logger.exception("Failed persisting log-reader events batch")
        log_reader.restore_cursors(cursor_snap)
        return []

    log_reader.commit_cursors()
    applied: list[MeteredLedgerEvent] = []
    with lock:
        for ev in unseen:
            rank = event_rank(ev)
            prev_rank = known_ranks.get(ev.event_id)
            if prev_rank is None or rank > prev_rank:
                known_ranks[ev.event_id] = rank
                if ev.event_id in known_event_ids:
                    on_rank_upgrade()
                pending_events.append(ev)
                known_event_ids.add(ev.event_id)
                applied.append(ev)
        if applied:
            on_mutation(applied)
    return applied


def load_initial_metered_cache(
    storage: Any,
    now_dt: datetime,
) -> tuple[MeteredPreferences, tuple[Any, ...], tuple[MeteredLedgerEvent, ...]]:
    """Load preferences, pricing overrides, and retained deduplicated events on startup."""
    loaded_prefs = storage.load_metered_preferences()
    loaded_overrides = storage.load_pricing_overrides()
    try:
        storage.prune_expired_metered_events(now_dt)
    except (CacheError, OSError) as exc:
        logger.warning("Could not prune expired metered events: %s", exc)
    since = now_dt - timedelta(days=METERED_RETENTION_DAYS)
    try:
        loaded_events = deduplicate_events(storage.load_metered_events(since=since))
    except CacheError as exc:
        logger.warning("Could not read metered events cache: %s", exc.message)
        loaded_events = ()
    return loaded_prefs, loaded_overrides, loaded_events


def load_account_bills_and_balances(
    storage: Any,
    accounts: Sequence[Any],
) -> tuple[dict[str, list[Any]], dict[str, Any]]:
    """Load cached official bills and balances for each account in ``accounts``."""
    bills_loaded: dict[str, list[Any]] = {}
    bals_loaded: dict[str, Any] = {}
    for acct in accounts:
        try:
            bills, bal = storage.load_official_bills(acct.account_id)
        except CacheError as exc:
            logger.warning("Could not read official bills cache for %s: %s", acct.account_id, exc.message)
            bills, bal = [], None
        bills_loaded[acct.account_id] = bills
        if bal is not None:
            bals_loaded[acct.account_id] = bal
    return bills_loaded, bals_loaded


def rebuild_known_event_maps(
    events: Sequence[MeteredLedgerEvent],
    pending_events: Sequence[MeteredLedgerEvent],
) -> tuple[set[str], dict[str, tuple[int, int, int]]]:
    """Rebuild ``_known_event_ids`` and max-rank ``_known_ranks`` across live + pending events."""
    all_known = (*events, *pending_events)
    known_ids = {e.event_id for e in all_known}
    known_ranks: dict[str, tuple[int, int, int]] = {}
    for e in all_known:
        r = event_rank(e)
        prev_r = known_ranks.get(e.event_id)
        if prev_r is None or r > prev_r:
            known_ranks[e.event_id] = r
    return known_ids, known_ranks


def prune_removed_accounts_from_stores(
    removed_ids: set[str],
    *,
    stores: Sequence[dict[str, Any]],
    pending_accounts: set[str],
    refreshing_accounts: set[str],
    armed_alerts: dict[tuple[str, str], str],
) -> None:
    """Drop all per-account runtime state for removed accounts."""
    for removed in removed_ids:
        for store in stores:
            store.pop(removed, None)
        pending_accounts.discard(removed)
        refreshing_accounts.discard(removed)
        for key in [k for k in armed_alerts if k[0] == removed]:
            armed_alerts.pop(key, None)


def apply_account_poll_result(
    *,
    account_id: str,
    refresh_minutes: int,
    now_dt: datetime,
    now_mono: float,
    start_d: date,
    billing_today: date,
    cutoff_d: date,
    balance: Any,
    bills: list[Any] | None,
    truncated: bool,
    err_msg: str | None,
    err_cat: str | None,
    transient_categories: frozenset[str],
    consecutive_errors: dict[str, int],
    errors: dict[str, tuple[str | None, str | None]],
    last_sync: dict[str, datetime],
    next_poll: dict[str, float],
    balances: dict[str, Any],
    bills_map: dict[str, list[Any]],
    bills_truncated: dict[str, bool],
    prior_bucket_cache: dict[str, Any],
    merge_bills_fn: Callable[..., list[Any]],
) -> tuple[list[Any] | None, Any]:
    """Update per-account poll state maps and return ``(bills_to_save, balance_to_save)``."""
    if err_msg is None:
        consecutive_errors.pop(account_id, None)
        delay_s = float(refresh_minutes * 60)
        errors.pop(account_id, None)
        last_sync[account_id] = now_dt
    else:
        delay_s = compute_poll_delay_seconds(
            err_cat=err_cat,
            consecutive_errors=consecutive_errors,
            account_id=account_id,
            refresh_minutes=refresh_minutes,
            transient_categories=transient_categories,
        )
        errors[account_id] = (err_msg, err_cat)
    next_poll[account_id] = now_mono + delay_s

    if balance is not None:
        balances[account_id] = balance
    if bills is not None:
        bills_map[account_id] = merge_bills_fn(
            bills_map.get(account_id, ()),
            bills,
            start_d,
            billing_today,
            cutoff_d,
        )
        bills_truncated[account_id] = truncated
        prior_bucket_cache.pop(account_id, None)
    saved_bills = (
        bills_map.get(account_id, [])
        if (balance is not None or bills is not None)
        else None
    )
    return saved_bills, balances.get(account_id)


def mark_changed_accounts_pending(
    accounts: Sequence[Any],
    old_by_id: dict[str, Any],
    *,
    last_sync: dict[str, datetime],
    pending_accounts: set[str],
    next_poll: dict[str, float],
    force_refresh: bool,
    bills: dict[str, Any] | None = None,
    bills_truncated: dict[str, bool] | None = None,
    balances: dict[str, Any] | None = None,
    consecutive_errors: dict[str, int] | None = None,
) -> set[str]:
    """Queue newly added, reconfigured, or force-refreshed accounts for immediate polling."""
    changed_ids: set[str] = set()
    for acct in accounts:
        prev_acct = old_by_id.get(acct.account_id)
        config_changed = prev_acct is not None and (
            prev_acct.provider != acct.provider
            or prev_acct.base_url != acct.base_url
            or prev_acct.region != acct.region
            or prev_acct.reuse_plan_credentials != acct.reuse_plan_credentials
            or prev_acct.enabled != acct.enabled
        )
        if config_changed:
            changed_ids.add(acct.account_id)
            # A changed provider/base_url/region keeps the same account_id
            # but serves different data; drop in-memory caches so the forced
            # re-poll below cannot merge stale bills/balance into new results.
            if bills is not None:
                bills.pop(acct.account_id, None)
            if bills_truncated is not None:
                bills_truncated.pop(acct.account_id, None)
            if balances is not None:
                balances.pop(acct.account_id, None)
            if consecutive_errors is not None:
                consecutive_errors.pop(acct.account_id, None)
            last_sync.pop(acct.account_id, None)
        if acct.enabled and (
            acct.account_id not in last_sync or config_changed or force_refresh
        ):
            pending_accounts.add(acct.account_id)
            next_poll.pop(acct.account_id, None)
    return changed_ids
