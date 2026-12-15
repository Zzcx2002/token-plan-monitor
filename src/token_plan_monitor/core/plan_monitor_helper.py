"""Multi-plan monitor state helpers, snapshot persistence, and per-plan alert routing."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from ..providers.http_common import collect_partial_plan_errors
from ..providers.registry import get_provider, query_client_plans
from .alerts import AlertEvent, evaluate
from .history import HISTORY_MAX_ROWS, HistoryEntry, QuotaSource, entry_from_snapshot
from .models import (
    PLAN_TYPES,
    AlertSettings,
    CacheError,
    ConfigurationError,
    Credentials,
    MonitorViewState,
    QueryError,
    Settings,
    UsageSnapshot,
    is_keyless_auth_mode,
)
from .plan_partial_helper import attach_partial_failure, build_success_items_impl
from .plan_profiles import (
    MultiPlanViewState,
    PlanAccountConfig,
    resolve_active_target,
    split_target_id,
    target_id_for,
)
from .storage import Storage

logger = logging.getLogger(__name__)

_PLAN_ORDER = {plan_type: index for index, plan_type in enumerate(PLAN_TYPES)}


@dataclass
class AccountSlot:
    """Mutable runtime state for one enabled ``PlanAccountConfig``."""

    account: PlanAccountConfig
    credentials: Credentials | None
    configured: bool
    source: QuotaSource | None
    items: list[MonitorViewState]
    history: tuple[HistoryEntry, ...]
    unassigned_history: int
    slot_revision: int
    last_attempt_at: datetime | None = None
    next_run: float | None = None
    pending: bool = False
    force_refresh: bool = False
    in_flight: bool = False
    attempt_id: int = 0
    consecutive_transient_failures: int = 0
    consecutive_auth_failures: int = 0


@dataclass(frozen=True)
class PollJob:
    """Immutable snapshot of one account poll scheduled by ``UsageMonitor``."""

    account: PlanAccountConfig
    credentials: Credentials | None
    source: QuotaSource
    slot_revision: int
    previous_by_plan: dict[str, UsageSnapshot]
    client_key: tuple[str, str, str, Credentials | None]
    reuse_client: Any
    settings: Settings
    force_refresh: bool = False


def close_client_safely(client: Any, label: str = "quota client") -> None:
    close = getattr(client, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            logger.exception("Could not close %s", label)


def account_is_configured(provider: str, credentials: Credentials | None) -> bool:
    if credentials is not None:
        return True
    try:
        return is_keyless_auth_mode(get_provider(provider).auth_mode)
    except ConfigurationError:
        return False


def account_settings_for(account: PlanAccountConfig, settings: Settings) -> Settings:
    return Settings(
        provider=account.provider,
        region=account.region,
        refresh_minutes=settings.refresh_minutes,
        alert=settings.alert,
    )


def account_client_key(
    account: PlanAccountConfig, credentials: Credentials | None
) -> tuple[str, str, str, Credentials | None]:
    return (account.account_id, account.provider, account.region, credentials)


def ordered_snapshots(snapshots: Sequence[UsageSnapshot]) -> list[UsageSnapshot]:
    by_plan: dict[str, UsageSnapshot] = {snap.plan_type: snap for snap in snapshots}
    return sorted(by_plan.values(), key=lambda s: _PLAN_ORDER.get(s.plan_type, len(_PLAN_ORDER)))


def load_source_history(
    storage: Storage, source: QuotaSource | None
) -> tuple[tuple[HistoryEntry, ...], int]:
    if source is None:
        return (), 0
    try:
        history, unassigned = storage.load_history_with_unassigned(
            source.provider, source.account, limit=HISTORY_MAX_ROWS, region=source.region
        )
        return tuple(history), unassigned
    except CacheError as exc:
        logger.warning("Could not read source history: %s", exc.message)
        return (), 0


def safe_trends(
    trends_fn: Callable[[Sequence[HistoryEntry], UsageSnapshot], tuple[Any, ...]],
    history: Sequence[HistoryEntry],
    snapshot: UsageSnapshot,
) -> tuple[Any, ...]:
    try:
        return tuple(trends_fn(history, snapshot))
    except Exception:
        logger.exception("Trend calculation failed")
        return ()


def build_slot_for_account(
    storage: Storage,
    account: PlanAccountConfig,
    settings: Settings,
    *,
    revision: int,
    slot_revision: int,
    trends_fn: Callable[[Sequence[HistoryEntry], UsageSnapshot], tuple[Any, ...]],
    credentials: Credentials | None = None,
    load_credentials: bool = True,
    credential_error: str | None = None,
    attempt_id: int = 0,
    pending: bool | None = None,
) -> AccountSlot:
    error: str | None = credential_error
    creds = credentials
    if load_credentials:
        try:
            creds = storage.load_credentials(account.provider, account_id=account.account_id)
        except ConfigurationError as exc:
            creds = None
            error = exc.message
    configured = account_is_configured(account.provider, creds)
    source = (
        QuotaSource.for_credentials(account_settings_for(account, settings), creds)
        if configured
        else None
    )
    cached_map = storage.load_plan_snapshots(source) if source is not None else {}
    if account.plan_scope != "all":
        cached_map = {k: v for k, v in cached_map.items() if k == account.plan_scope}
    snapshots = ordered_snapshots(list(cached_map.values()))
    history, unassigned = load_source_history(storage, source)

    items: list[MonitorViewState] = []
    if snapshots:
        for snap in snapshots:
            items.append(
                MonitorViewState(
                    status="ok",
                    snapshot=snap,
                    snapshot_from_cache=True,
                    error=error,
                    error_category="configuration" if error else None,
                    revision=revision,
                    attempt_id=attempt_id,
                    provider=account.provider,
                    region=account.region,
                    alert_threshold_percent=settings.alert.threshold_percent,
                    history=history,
                    unassigned_history=unassigned,
                    trends=safe_trends(trends_fn, history, snap),
                    account_id=account.account_id,
                    account_label=account.label,
                    target_id=target_id_for(account.account_id, snap.plan_type),
                    plan_type_filter=snap.plan_type,
                )
            )
    else:
        scope_filter = None if account.plan_scope == "all" else account.plan_scope
        items.append(
            MonitorViewState(
                status="unconfigured" if not configured else "empty",
                snapshot=None,
                snapshot_from_cache=False,
                error=error,
                error_category="configuration" if error else None,
                revision=revision,
                attempt_id=attempt_id,
                provider=account.provider,
                region=account.region,
                alert_threshold_percent=settings.alert.threshold_percent,
                history=history,
                unassigned_history=unassigned,
                trends=(),
                account_id=account.account_id,
                account_label=account.label,
                target_id=target_id_for(account.account_id, scope_filter),
                plan_type_filter=scope_filter,
            )
        )

    return AccountSlot(
        account=account,
        credentials=creds,
        configured=configured,
        source=source,
        items=items,
        history=history,
        unassigned_history=unassigned,
        slot_revision=slot_revision,
        pending=configured if pending is None else (configured and pending),
        attempt_id=attempt_id,
    )


def collect_due_jobs(
    slots: Mapping[str, AccountSlot],
    clients: Mapping[tuple[str, str, str, Credentials | None], Any],
    settings: Settings,
    now_mono: float,
) -> list[PollJob]:
    due_jobs: list[PollJob] = []
    for slot in slots.values():
        if not slot.configured or slot.source is None or slot.in_flight:
            continue
        due = slot.pending or (slot.next_run is not None and now_mono >= slot.next_run)
        if not due:
            continue
        force_refresh = slot.force_refresh
        slot.pending = False
        slot.force_refresh = False
        slot.in_flight = True
        slot.items = [replace(item, is_refreshing=True) for item in slot.items]
        key = account_client_key(slot.account, slot.credentials)
        prev_by_plan = {
            item.snapshot.plan_type: item.snapshot
            for item in slot.items
            if item.snapshot is not None
        }
        due_jobs.append(
            PollJob(
                account=slot.account,
                credentials=slot.credentials,
                source=slot.source,
                slot_revision=slot.slot_revision,
                previous_by_plan=prev_by_plan,
                client_key=key,
                reuse_client=clients.get(key),
                settings=account_settings_for(slot.account, settings),
                force_refresh=force_refresh,
            )
        )
    return due_jobs


def execute_poll_job(
    job: PollJob,
    *,
    client_factory: Callable[..., Any],
    lock: Any,
    slots: Mapping[str, AccountSlot],
    clients: dict[tuple[str, str, str, Credentials | None], Any],
    storage: Storage,
    commit_fn: Callable[..., Any],
    trends_fn: Callable[[Sequence[HistoryEntry], UsageSnapshot], tuple[Any, ...]],
    stop_event: Any = None,
) -> tuple[PollJob, list[UsageSnapshot] | None, QueryError | None, str | None, dict[str, tuple[Any, ...]], tuple[HistoryEntry, ...]]:
    client = job.reuse_client
    adopted = job.reuse_client is not None
    snapshots: list[UsageSnapshot] | None = None
    error: QueryError | None = None
    try:
        if stop_event is not None and stop_event.is_set():
            return job, None, None, None, {}, ()
        if client is None:
            client = client_factory(job.settings, job.credentials)
            with lock:
                live = slots.get(job.account.account_id)
                if (
                    (stop_event is None or not stop_event.is_set())
                    and live is not None
                    and live.slot_revision == job.slot_revision
                    and account_client_key(live.account, live.credentials) == job.client_key
                    and job.client_key not in clients
                ):
                    clients[job.client_key] = client
                    adopted = True
            if stop_event is not None and stop_event.is_set():
                return job, None, None, None, {}, ()
        with collect_partial_plan_errors() as partial_errors:
            snapshots = query_client_plans(
                client, plan_scope=job.account.plan_scope, force_refresh=job.force_refresh
            )
        extra_partial = getattr(snapshots, "partial_errors", ())
        if extra_partial and not partial_errors:
            partial_errors.extend(extra_partial)
        if not snapshots:
            snapshots = None
            error = QueryError("未获取到有效套餐用量")
        elif partial_errors:
            snapshots, error = attach_partial_failure(
                snapshots, partial_errors, job.previous_by_plan, job.account.plan_scope
            )
    except QueryError as exc:
        error = exc
    except Exception:
        logger.exception("Unexpected quota refresh failure")
        error = QueryError("刷新失败，请稍后重试")
    finally:
        if client is not None and not adopted:
            close_client_safely(client, "transient quota client")

    if snapshots is not None:
        with lock:
            live = slots.get(job.account.account_id)
            still_valid = live is not None and live.slot_revision == job.slot_revision
        if still_valid:
            cache_warning, trends_by_plan, history_rows = persist_account_snapshots(
                storage,
                snapshots,
                job.source,
                commit_fn,
                trends_fn=trends_fn,
                merge=(job.account.plan_scope != "all") or (error is not None),
            )
            return job, snapshots, error, cache_warning, trends_by_plan, history_rows
    return job, snapshots, error, None, {}, ()


def build_multi_view_state(
    slots: Sequence[AccountSlot],
    settings: Settings,
    active_target_id: str,
    revision: int,
) -> MultiPlanViewState:
    items: list[MonitorViewState] = []
    for slot in slots:
        items.extend(slot.items)
    if not items:
        items.append(
            MonitorViewState(
                status="unconfigured",
                provider=settings.provider,
                region=settings.region,
                alert_threshold_percent=settings.alert.threshold_percent,
                revision=revision,
            )
        )
    resolved = resolve_active_target(items, active_target_id)
    resolved_id = resolved.target_id if resolved is not None else ""
    any_refreshing = any(slot.in_flight for slot in slots) or any(
        item.is_refreshing for item in items
    )
    return MultiPlanViewState(
        items=tuple(items),
        accounts=settings.effective_accounts(),
        active_target_id=resolved_id,
        revision=revision,
        is_refreshing=any_refreshing,
        overview_mode=settings.overview_mode,
    )


def persist_account_snapshots(
    storage: Storage,
    snapshots: Sequence[UsageSnapshot],
    source: QuotaSource,
    commit_fn: Callable[..., Any],
    *,
    trends_fn: Callable[[Sequence[HistoryEntry], UsageSnapshot], tuple[Any, ...]],
    merge: bool = False,
) -> tuple[str | None, dict[str, tuple[Any, ...]], tuple[HistoryEntry, ...]]:
    ordered = ordered_snapshots(snapshots)
    cache_warning: str | None = None
    trends_by_plan: dict[str, tuple[Any, ...]] = {}
    history_rows: tuple[HistoryEntry, ...] = ()
    try:
        try:
            if merge or len(ordered) > 1:
                storage.save_plan_snapshots(ordered, source, commit=commit_fn, merge=merge)
            elif ordered:
                storage.save_snapshot(ordered[0], source, commit=commit_fn)
        except CacheError as exc:
            cache_warning = exc.message

        entries: list[HistoryEntry] | None = None
        if len(ordered) == 1:
            try:
                entries = storage.append_history(
                    entry_from_snapshot(ordered[0], source.account),
                    source.provider,
                    region=source.region,
                )
            except CacheError as exc:
                logger.warning("Could not append history: %s", exc.message)
        elif ordered:
            try:
                batch = [entry_from_snapshot(snap, source.account) for snap in ordered]
                entries = storage.append_history_batch(
                    batch,
                    source.provider,
                    region=source.region,
                )
            except CacheError as exc:
                logger.warning("Could not append history: %s", exc.message)

        if entries is None:
            try:
                entries = storage.load_history(
                    source.provider, source.account, limit=HISTORY_MAX_ROWS, region=source.region
                )
            except CacheError as exc:
                logger.warning("Could not load history for trends: %s", exc.message)

        if entries is not None:
            history = [item for item in entries if item.account == source.account][-HISTORY_MAX_ROWS:]
            history_rows = tuple(history)
            for snap in ordered:
                trends_by_plan[snap.plan_type] = safe_trends(trends_fn, history, snap)
    except Exception:
        logger.exception("Unexpected post-query history/trend failure")
        trends_by_plan = {}
    return cache_warning, trends_by_plan, history_rows


def evaluate_plan_alerts(
    previous_by_plan: dict[str, UsageSnapshot],
    snapshots: Sequence[UsageSnapshot],
    alert: AlertSettings,
    source: QuotaSource,
    source_alerts: dict[tuple[QuotaSource, str], dict[str, bool]],
    *,
    provider: str,
    account_label: str,
    account_id: str,
    trends_by_plan: dict[str, tuple[Any, ...]],
) -> list[AlertEvent]:
    collected: list[AlertEvent] = []
    for snap in snapshots:
        key = (source, snap.plan_type)
        armed = source_alerts.get(key, {})
        previous = previous_by_plan.get(snap.plan_type)
        target_id = target_id_for(account_id, snap.plan_type)
        try:
            events, next_armed = evaluate(
                previous,
                snap,
                alert,
                armed,
                provider,
                account_label=account_label,
                target_id=target_id,
            )
            source_alerts[key] = next_armed
            if events:
                by_kind = {trend.kind: trend for trend in trends_by_plan.get(snap.plan_type, ())}
                events = [
                    replace(
                        event,
                        exhausted_at=by_kind[event.kind].exhausted_at,
                        resets_before_exhaustion=by_kind[event.kind].resets_before_exhaustion,
                    )
                    if event.kind in by_kind
                    else event
                    for event in events
                ]
                collected.extend(events)
        except Exception:
            logger.exception("Alert evaluation failed for %s:%s", account_id, snap.plan_type)
    return collected


def build_success_items(
    slot: AccountSlot,
    snapshots: Sequence[UsageSnapshot],
    *,
    now: datetime,
    revision: int,
    attempt_id: int,
    cache_warning: str | None,
    alert_threshold: int,
    trends_by_plan: dict[str, tuple[Any, ...]],
    history_rows: tuple[HistoryEntry, ...],
) -> list[MonitorViewState]:
    return build_success_items_impl(
        slot,
        snapshots,
        now=now,
        revision=revision,
        attempt_id=attempt_id,
        cache_warning=cache_warning,
        alert_threshold=alert_threshold,
        trends_by_plan=trends_by_plan,
        history_rows=history_rows,
    )


def build_failure_items(
    slot: AccountSlot,
    error: QueryError,
    *,
    now: datetime,
    revision: int,
    attempt_id: int,
    alert_threshold: int,
) -> list[MonitorViewState]:
    account = slot.account
    return [
        MonitorViewState(
            status="stale" if item.snapshot is not None else "error",
            snapshot=item.snapshot,
            is_refreshing=False,
            error=error.message,
            error_category=error.category,
            last_attempt_at=now,
            revision=revision,
            attempt_id=attempt_id,
            snapshot_from_cache=item.snapshot_from_cache,
            provider=account.provider,
            region=account.region,
            unassigned_history=slot.unassigned_history,
            alert_threshold_percent=alert_threshold,
            trends=item.trends,
            history=item.history,
            account_id=account.account_id,
            account_label=account.label,
            target_id=item.target_id,
            plan_type_filter=item.plan_type_filter,
        )
        for item in slot.items
    ]


def resolve_requested_target(
    slots: Mapping[str, AccountSlot],
    active_target_id: str,
    requested: str,
    *,
    pre_hydration: bool = False,
) -> str:
    """Resolve and normalize the target id to persist on ``set_active_target``."""
    req_acct, req_plan = split_target_id(requested)
    slot = slots.get(req_acct) if req_acct else None
    preserve_requested = bool(
        requested
        and (
            pre_hydration
            or active_target_id == requested
            or (
                req_plan
                and slot is not None
                and any(item.target_id == req_acct for item in slot.items)
            )
        )
    )
    return requested if preserve_requested else active_target_id


def apply_legacy_history_to_slot(
    slot: AccountSlot,
    history: tuple[HistoryEntry, ...],
    unassigned_count: int,
    revision: int,
    trends_fn: Callable[[Sequence[HistoryEntry], UsageSnapshot], tuple[Any, ...]],
) -> None:
    """Update a slot's cached history and trends after legacy assignment."""
    if slot.in_flight:
        # Any poll running for the prior revision will be ignored by apply_slot_outcomes.
        slot.in_flight = False
        slot.pending = True
    slot.slot_revision = revision
    slot.history = history
    slot.unassigned_history = unassigned_count
    slot.items = [
        replace(
            item,
            history=history,
            unassigned_history=unassigned_count,
            trends=safe_trends(trends_fn, history, item.snapshot) if item.snapshot else (),
            revision=revision,
        )
        for item in slot.items
    ]


def cleanup_stopped_slots(slots: Mapping[str, AccountSlot], stop_set: bool) -> bool:
    """Clear transient run flags on slots when the monitor loop exits."""
    need_publish = False
    for slot in slots.values():
        slot.in_flight = False
        slot.pending = False
        slot.next_run = None
        if any(item.is_refreshing for item in slot.items):
            slot.items = [replace(item, is_refreshing=False) for item in slot.items]
            if not stop_set:
                need_publish = True
    return need_publish


def has_stale_clients(
    clients: Mapping[tuple[str, str, str, Credentials | None], Any],
    slots: Mapping[str, AccountSlot],
) -> bool:
    """Return True if any cached HTTP client no longer matches an active configured slot."""
    if not clients:
        return False
    active_keys = {account_client_key(slot.account, slot.credentials) for slot in slots.values() if slot.configured}
    return any(key not in active_keys for key in clients)


def retire_clients(
    clients: dict[tuple[str, str, str, Credentials | None], Any],
    keep_keys: set[tuple[str, str, str, Credentials | None]] | None = None,
    *,
    in_flight_keys: set[tuple[str, str, str, Credentials | None]] | None = None,
    retired_clients: list[tuple[tuple[str, str, str, Credentials | None], Any]] | None = None,
) -> list[Any]:
    """Remove cached HTTP clients not in ``keep_keys``; defer closing any still in flight."""
    keep = keep_keys or set()
    in_flight = in_flight_keys or set()
    to_close: list[Any] = []
    for key in [k for k in clients if k not in keep]:
        client = clients.pop(key)
        if key in in_flight and retired_clients is not None:
            retired_clients.append((key, client))
        else:
            to_close.append(client)
    return to_close


def mark_slots_pending(
    slots: Mapping[str, AccountSlot],
    target_id: str | None = None,
    *,
    force_refresh: bool = False,
) -> bool:
    """Mark matching configured slots as pending; return True if any slot was marked."""
    if target_id is not None:
        account_id, _ = split_target_id(target_id)
        slot = slots.get(account_id) if account_id else None
        if slot is not None and slot.configured:
            slot.pending = True
            slot.force_refresh = slot.force_refresh or force_refresh
            return True
        return False
    woke = False
    for slot in slots.values():
        if slot.configured:
            slot.pending = True
            slot.force_refresh = slot.force_refresh or force_refresh
            woke = True
    return woke


def apply_preferences_to_slots(
    slots: Mapping[str, AccountSlot],
    settings: Settings,
    *,
    interval_changed: bool,
    now_dt: datetime,
    now_mono: float,
) -> bool:
    """Update slot deadlines and alert thresholds after preference changes; return True to wake."""
    woke = False
    for slot in slots.values():
        if interval_changed and slot.last_attempt_at is not None and not slot.in_flight:
            elapsed = max(0.0, (now_dt - slot.last_attempt_at).total_seconds())
            slot.next_run = now_mono + max(0.0, settings.refresh_minutes * 60 - elapsed)
            woke = True
        slot.items = [
            replace(item, alert_threshold_percent=settings.alert.threshold_percent)
            for item in slot.items
        ]
    return woke
