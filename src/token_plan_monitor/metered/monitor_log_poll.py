"""Local agent log polling, persistence, and live-rate decay helpers for MeteredMonitor."""
from __future__ import annotations

import logging
import secrets
import threading
from bisect import bisect_left
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from typing import Any

from ..core.models import ConfigurationError
from .models import MeteredLedgerEvent, MeteredLogReaderConfig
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
) -> float:
    """Compute sleep timeout until the next due poll, coalesce, or rate-decay event."""
    if pending_accounts:
        return 0.0
    candidates: list[float] = []
    if dirty_reconcile and dirty_deadline is not None:
        candidates.append(max(0.0, dirty_deadline - now_mono))
    if log_enabled:
        candidates.append(max(0.0, next_log_poll - now_mono))
    if live_tokens_per_min > 0:
        live_now, decay_wait = compute_live_rate_and_decay_wait(events, now_dt, decay_window_seconds)
        if live_now != live_tokens_per_min:
            return 0.0
        if decay_wait is not None:
            candidates.append(decay_wait)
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
