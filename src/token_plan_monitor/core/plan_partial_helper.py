"""Partial-failure snapshot preservation helpers for multi-plan polling."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from .history import HistoryEntry
from .models import PLAN_TYPES, MonitorViewState, QueryError, UsageSnapshot
from .plan_profiles import PlanAccountConfig, target_id_for

_PLAN_ORDER = {plan_type: index for index, plan_type in enumerate(PLAN_TYPES)}


class PartialPollSnapshots(list[UsageSnapshot]):
    """Fresh snapshots list carrying partial-failure metadata for surviving cached plans."""

    def __init__(
        self,
        snapshots: Sequence[UsageSnapshot],
        *,
        partial_error: QueryError,
        stale_snapshots: tuple[UsageSnapshot, ...] = (),
    ) -> None:
        super().__init__(snapshots)
        self.partial_error = partial_error
        self.stale_snapshots = stale_snapshots


def attach_partial_failure(
    snapshots: list[UsageSnapshot],
    partial_errors: Sequence[QueryError],
    previous_by_plan: dict[str, UsageSnapshot],
    plan_scope: str,
) -> tuple[list[UsageSnapshot], QueryError | None]:
    """Attach surviving prior cached snapshots for plans that failed transiently."""
    if not partial_errors:
        return snapshots, None
    partial_error = partial_errors[0]
    fresh_plans = {snap.plan_type for snap in snapshots}
    stale = tuple(
        snap
        for plan_type, snap in previous_by_plan.items()
        if plan_type not in fresh_plans and plan_scope in ("all", plan_type)
    )
    if not stale:
        return snapshots, partial_error
    return (
        PartialPollSnapshots(snapshots, partial_error=partial_error, stale_snapshots=stale),
        partial_error,
    )


def build_partial_stale_items(
    account: PlanAccountConfig,
    existing_items: Sequence[MonitorViewState],
    stale_snapshots: Sequence[UsageSnapshot],
    partial_error: QueryError,
    *,
    now: datetime,
    revision: int,
    attempt_id: int,
    unassigned_history: int,
    alert_threshold: int,
    trends_by_plan: dict[str, tuple[Any, ...]],
    history_rows: tuple[HistoryEntry, ...],
) -> list[MonitorViewState]:
    """Build ``status="stale"`` view items for plans whose refresh failed transiently."""
    prev_by_plan = {
        item.snapshot.plan_type: item for item in existing_items if item.snapshot is not None
    }
    items: list[MonitorViewState] = []
    for snap in stale_snapshots:
        prev = prev_by_plan.get(snap.plan_type)
        items.append(
            MonitorViewState(
                status="stale",
                snapshot=snap,
                is_refreshing=False,
                error=partial_error.message,
                error_category=partial_error.category,
                last_attempt_at=now,
                revision=revision,
                attempt_id=attempt_id,
                snapshot_from_cache=prev.snapshot_from_cache if prev is not None else True,
                provider=account.provider,
                region=account.region,
                unassigned_history=unassigned_history,
                alert_threshold_percent=alert_threshold,
                trends=trends_by_plan.get(snap.plan_type, prev.trends if prev is not None else ()),
                history=history_rows,
                account_id=account.account_id,
                account_label=account.label,
                target_id=target_id_for(account.account_id, snap.plan_type),
                plan_type_filter=snap.plan_type,
            )
        )
    return items


def sort_plan_items(items: list[MonitorViewState]) -> list[MonitorViewState]:
    """Order view items consistently by canonical ``PLAN_TYPES`` order."""
    items.sort(key=lambda item: _PLAN_ORDER.get(item.plan_type_filter or "", len(_PLAN_ORDER)))
    return items


def build_success_items_impl(
    slot: Any,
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
    """Build ``ok`` items for fresh snapshots and ``stale`` items for partial failures."""
    account = slot.account
    by_plan: dict[str, UsageSnapshot] = {snap.plan_type: snap for snap in snapshots}
    ordered = sorted(
        by_plan.values(), key=lambda s: _PLAN_ORDER.get(s.plan_type, len(_PLAN_ORDER))
    )
    fresh_items = [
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
        for snap in ordered
    ]
    return build_success_items_with_partial(
        account,
        slot.items,
        fresh_items,
        snapshots,
        now=now,
        revision=revision,
        attempt_id=attempt_id,
        unassigned_history=slot.unassigned_history,
        alert_threshold=alert_threshold,
        trends_by_plan=trends_by_plan,
        history_rows=history_rows,
    )


def build_success_items_with_partial(
    account: PlanAccountConfig,
    existing_items: Sequence[MonitorViewState],
    fresh_items: list[MonitorViewState],
    snapshots: Sequence[UsageSnapshot],
    *,
    now: datetime,
    revision: int,
    attempt_id: int,
    unassigned_history: int,
    alert_threshold: int,
    trends_by_plan: dict[str, tuple[Any, ...]],
    history_rows: tuple[HistoryEntry, ...],
) -> list[MonitorViewState]:
    """Append ``status="stale"`` items for any cached plans that failed transiently."""
    stale_snapshots = getattr(snapshots, "stale_snapshots", ())
    partial_error = getattr(snapshots, "partial_error", None)
    if not stale_snapshots or partial_error is None:
        return fresh_items
    stale_items = build_partial_stale_items(
        account,
        existing_items,
        stale_snapshots,
        partial_error,
        now=now,
        revision=revision,
        attempt_id=attempt_id,
        unassigned_history=unassigned_history,
        alert_threshold=alert_threshold,
        trends_by_plan=trends_by_plan,
        history_rows=history_rows,
    )
    return sort_plan_items([*fresh_items, *stale_items])
