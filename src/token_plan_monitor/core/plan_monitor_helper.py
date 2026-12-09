"""Multi-plan monitor state helpers, snapshot persistence, and per-plan alert routing."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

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
)
from .plan_profiles import (
    MultiPlanViewState,
    PlanAccountConfig,
    default_account_id,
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
    in_flight: bool = False
    attempt_id: int = 0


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
        return get_provider(provider).auth_mode == "local_ls"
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
        history = storage.load_history(
            source.provider, source.account, limit=HISTORY_MAX_ROWS, region=source.region
        )
        return tuple(history), storage.unassigned_history_count(source)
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
    attempt_id: int = 0,
) -> AccountSlot:
    error: str | None = None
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
        pending=configured,
        attempt_id=attempt_id,
    )


def prepare_saved_accounts(
    storage: Storage,
    old_settings: Settings,
    old_slots: Mapping[str, AccountSlot],
    accounts_tuple: tuple[PlanAccountConfig, ...],
    *,
    credentials_updates: Mapping[str, Credentials | None] | None,
    deleted_account_ids: Sequence[str],
    active_target_id: str | None,
    next_rev: int,
    trends_fn: Callable[[Sequence[HistoryEntry], UsageSnapshot], tuple[Any, ...]],
) -> tuple[Settings, list[tuple[PlanAccountConfig, AccountSlot, bool]], str]:
    old_by_id = {a.account_id: a for a in old_settings.effective_accounts()}
    new_by_id = {a.account_id: a for a in accounts_tuple}
    updates = dict(credentials_updates or {})

    primary = next((a for a in accounts_tuple if a.enabled), None)
    if primary is None and accounts_tuple:
        primary = accounts_tuple[0]
    next_active = active_target_id if active_target_id is not None else old_settings.active_target_id
    try:
        new_settings = replace(
            old_settings,
            provider=primary.provider if primary is not None else old_settings.provider,
            region=primary.region if primary is not None else old_settings.region,
            accounts=accounts_tuple,
            active_target_id=next_active,
        )
    except (TypeError, ValueError) as exc:
        raise ConfigurationError(str(exc)) from exc
    if active_target_id is None and next_active:
        active_acct_id, _ = split_target_id(next_active)
        if not any(a.account_id == active_acct_id and a.enabled for a in new_settings.effective_accounts()):
            next_active = ""
            new_settings = replace(new_settings, active_target_id="")

    wrote_scoped: set[str] = set()
    for acct_id, creds in updates.items():
        acct = new_by_id.get(acct_id)
        if acct is not None and creds is not None:
            storage.save_credentials(creds, acct.provider, account_id=acct_id)
            if get_provider(acct.provider).auth_mode != "local_ls":
                wrote_scoped.add(acct_id)

    storage.save_settings(new_settings)

    def _other_uses_default(provider: str, exclude_id: str | None = None) -> bool:
        default_id = default_account_id(provider)
        return any(
            a.account_id == default_id and a.provider == provider and a.account_id != exclude_id
            for a in accounts_tuple
        )

    for deleted_id in deleted_account_ids:
        if deleted_id in new_by_id:
            continue
        old_acct = old_by_id.get(deleted_id)
        provider = old_acct.provider if old_acct is not None else old_settings.provider
        if get_provider(provider).auth_mode == "local_ls":
            continue
        include_legacy = deleted_id == default_account_id(provider) and not _other_uses_default(provider)
        storage.delete_credentials(provider, account_id=deleted_id, include_legacy=include_legacy)

    for acct_id, new_acct in new_by_id.items():
        old_acct = old_by_id.get(acct_id)
        if old_acct is None or old_acct.provider == new_acct.provider:
            continue
        if get_provider(old_acct.provider).auth_mode == "local_ls":
            continue
        include_legacy = (
            old_acct.account_id == default_account_id(old_acct.provider)
            and not _other_uses_default(old_acct.provider, exclude_id=acct_id)
        )
        if acct_id not in wrote_scoped:
            storage.delete_credentials(old_acct.provider, account_id=acct_id, include_legacy=include_legacy)
        elif include_legacy:
            storage.delete_credentials(
                old_acct.provider, account_id=acct_id, include_legacy=True, include_scoped=False
            )

    prepared: list[tuple[PlanAccountConfig, AccountSlot, bool]] = []
    for acct in new_settings.effective_accounts():
        if not acct.enabled:
            continue
        if get_provider(acct.provider).auth_mode == "local_ls":
            creds: Credentials | None = None
            cred_error: str | None = None
        elif (override := updates.get(acct.account_id)) is not None:
            creds = override
            cred_error = None
        else:
            try:
                creds = storage.load_credentials(acct.provider, account_id=acct.account_id)
                cred_error = None
            except ConfigurationError as exc:
                creds = None
                cred_error = exc.message
        configured = account_is_configured(acct.provider, creds)
        prev = old_slots.get(acct.account_id)
        unchanged = (
            prev is not None
            and cred_error is None
            and prev.configured == configured
            and prev.credentials == creds
            and prev.account.provider == acct.provider
            and prev.account.region == acct.region
            and prev.account.plan_scope == acct.plan_scope
        )
        if unchanged and prev is not None:
            prepared.append((acct, prev, True))
        else:
            built = build_slot_for_account(
                storage,
                acct,
                new_settings,
                revision=next_rev,
                slot_revision=next_rev,
                trends_fn=trends_fn,
                credentials=creds,
                load_credentials=cred_error is not None,
            )
            prepared.append((acct, built, False))
    return new_settings, prepared, next_active


def reconcile_saved_slots(
    live_slots: Mapping[str, AccountSlot],
    prepared: Sequence[tuple[PlanAccountConfig, AccountSlot, bool]],
    new_settings: Settings,
    rev: int,
    query_account_id: str | None,
) -> dict[str, AccountSlot]:
    reconciled: dict[str, AccountSlot] = {}
    for acct, candidate, reused in prepared:
        if reused and acct.account_id in live_slots:
            live = live_slots[acct.account_id]
            live.account = acct
            live.items = [
                replace(
                    item,
                    account_label=acct.label,
                    alert_threshold_percent=new_settings.alert.threshold_percent,
                    revision=rev,
                )
                for item in live.items
            ]
            if query_account_id == acct.account_id and live.configured and not live.in_flight:
                live.pending = True
            reconciled[acct.account_id] = live
        else:
            candidate.slot_revision = rev
            candidate.items = [replace(item, revision=rev) for item in candidate.items]
            reconciled[acct.account_id] = candidate
    return reconciled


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
        slot.pending = False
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
) -> tuple[
    PollJob,
    list[UsageSnapshot] | None,
    QueryError | None,
    str | None,
    dict[str, tuple[Any, ...]],
    tuple[HistoryEntry, ...],
]:
    client = job.reuse_client
    adopted = job.reuse_client is not None
    snapshots: list[UsageSnapshot] | None = None
    error: QueryError | None = None
    try:
        if client is None:
            client = client_factory(job.settings, job.credentials)
            with lock:
                live = slots.get(job.account.account_id)
                if (
                    live is not None
                    and live.slot_revision == job.slot_revision
                    and account_client_key(live.account, live.credentials) == job.client_key
                    and job.client_key not in clients
                ):
                    clients[job.client_key] = client
                    adopted = True
        snapshots = query_client_plans(client, plan_scope=job.account.plan_scope)
        if not snapshots:
            snapshots = None
            error = QueryError("未获取到有效套餐用量")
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
                merge=(job.account.plan_scope != "all"),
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
            else:
                storage.save_snapshot(ordered[0], source, commit=commit_fn)
        except CacheError as exc:
            cache_warning = exc.message

        entries: list[HistoryEntry] | None = None
        for snap in ordered:
            try:
                entries = storage.append_history(
                    entry_from_snapshot(snap, source.account),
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
    account = slot.account
    return [
        MonitorViewState(
            status="ok",
            snapshot=snap,
            is_refreshing=False,
            error=cache_warning,
            last_attempt_at=now,
            revision=revision,
            attempt_id=attempt_id,
            provider=account.provider,
            region=account.region,
            unassigned_history=slot.unassigned_history,
            alert_threshold_percent=alert_threshold,
            trends=trends_by_plan.get(snap.plan_type, ()),
            history=history_rows,
            account_id=account.account_id,
            account_label=account.label,
            target_id=target_id_for(account.account_id, snap.plan_type),
            plan_type_filter=snap.plan_type,
        )
        for snap in ordered_snapshots(snapshots)
    ]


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
