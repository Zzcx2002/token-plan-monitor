"""Account reconciliation, startup hydration, and transient retry backoff helpers."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any

from ..providers.registry import get_provider
from .alerts import AlertEvent
from .history import HistoryEntry, QuotaSource
from .models import (
    AuthenticationError,
    CacheError,
    ConfigurationError,
    Credentials,
    NetworkError,
    Settings,
    TransientProviderError,
    UsageSnapshot,
    is_keyless_auth_mode,
)
from .plan_monitor_helper import (
    AccountSlot,
    account_is_configured,
    account_settings_for,
    apply_legacy_history_to_slot,
    build_failure_items,
    build_multi_view_state,
    build_slot_for_account,
    build_success_items,
    evaluate_plan_alerts,
    load_source_history,
    resolve_requested_target,
)
from .plan_partial_helper import filter_regressive_snapshots
from .plan_profiles import (
    OVERVIEW_MODES,
    PlanAccountConfig,
    default_account_for,
    default_account_id,
    split_target_id,
)
from .settings_saver import DebouncedSettingsSaver as DebouncedSettingsSaver
from .storage import Storage

logger = logging.getLogger(__name__)
_UNKNOWN_PRIOR = object()


def transient_retry_delay(consecutive_failures: int, retry_after: float | None) -> float:
    """Compute bounded exponential backoff (30s..3600s), respecting ``retry_after``."""
    exp_delay = min(3600.0, 30.0 * (2 ** min(max(0, consecutive_failures - 1), 7)))
    if retry_after is not None:
        return max(exp_delay, min(3600.0, float(retry_after)))
    return exp_delay


def auth_retry_delay(consecutive_failures: int, base_interval_seconds: float) -> float:
    """Compute bounded exponential backoff for consecutive authentication failures."""
    base = max(300.0, float(base_interval_seconds))
    return min(24 * 3600.0, base * (2 ** min(max(0, consecutive_failures - 1), 6)))


def hydrate_startup_slots(
    storage: Storage,
    trends_fn: Callable[[Sequence[HistoryEntry], UsageSnapshot], tuple[Any, ...]],
    *,
    settings: Settings | None = None,
) -> tuple[Settings, dict[str, AccountSlot]]:
    """Load settings and build initial enabled account slots off the main thread."""
    resolved = settings if settings is not None else storage.load_settings()
    slots = {
        account.account_id: build_slot_for_account(
            storage,
            account,
            resolved,
            revision=0,
            slot_revision=0,
            trends_fn=trends_fn,
        )
        for account in resolved.effective_accounts()
        if account.enabled
    }
    return resolved, slots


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

    prior_creds: dict[tuple[str, str], tuple[str, Any]] = {}
    for acct_id, updated_creds in updates.items():
        acct = new_by_id.get(acct_id)
        if acct is not None and updated_creds is not None and not is_keyless_auth_mode(get_provider(acct.provider).auth_mode):
            prev_provider = old_by_id.get(acct_id, acct).provider
            if is_keyless_auth_mode(get_provider(prev_provider).auth_mode):
                prior_creds[(acct_id, acct.provider)] = (prev_provider, None)
            else:
                try:
                    prior_creds[(acct_id, acct.provider)] = (
                        prev_provider,
                        storage.load_credentials(prev_provider, account_id=acct_id),
                    )
                except Exception:
                    prior_creds[(acct_id, acct.provider)] = (prev_provider, _UNKNOWN_PRIOR)

    wrote_scoped: list[tuple[str, str]] = []
    try:
        for acct_id, updated_creds in updates.items():
            acct = new_by_id.get(acct_id)
            if acct is not None and updated_creds is not None:
                if not is_keyless_auth_mode(get_provider(acct.provider).auth_mode):
                    wrote_scoped.append((acct_id, acct.provider))
                storage.save_credentials(updated_creds, acct.provider, account_id=acct_id)
        storage.save_settings(new_settings)
    except Exception:
        for acct_id, provider in wrote_scoped:
            prev_provider, prev_cred = prior_creds.get((acct_id, provider), (provider, _UNKNOWN_PRIOR))
            try:
                if prev_cred is _UNKNOWN_PRIOR:
                    continue
                if prev_cred is not None:
                    storage.save_credentials(prev_cred, prev_provider, account_id=acct_id)
                    if prev_provider != provider and acct_id == default_account_id(provider):
                        storage.delete_credentials(
                            provider,
                            account_id=acct_id,
                            include_legacy=True,
                            include_scoped=False,
                        )
                else:
                    storage.delete_credentials(
                        provider,
                        account_id=acct_id,
                        include_legacy=(acct_id == default_account_id(provider)),
                    )
            except Exception:
                logger.warning("Failed to rollback credentials for %s after save error", acct_id)
        raise

    def _other_uses_default(provider: str, exclude_id: str | None = None) -> bool:
        default_id = default_account_id(provider)
        return any(
            a.account_id == default_id and a.provider == provider and a.account_id != exclude_id
            for a in accounts_tuple
        )

    deleted_sources: set[QuotaSource] = set()
    for deleted_id in deleted_account_ids:
        if deleted_id in new_by_id:
            continue
        old_acct = old_by_id.get(deleted_id)
        if old_acct is None:
            continue
        provider = old_acct.provider
        old_slot = old_slots.get(deleted_id)
        if old_slot is not None and old_slot.source is not None:
            deleted_sources.add(old_slot.source)
        elif is_keyless_auth_mode(get_provider(provider).auth_mode):
            deleted_sources.add(QuotaSource.for_credentials(account_settings_for(old_acct, old_settings), None))
        else:
            try:
                old_creds = storage.load_credentials(provider, account_id=deleted_id)
            except ConfigurationError:
                old_creds = None
            if account_is_configured(provider, old_creds):
                deleted_sources.add(
                    QuotaSource.for_credentials(account_settings_for(old_acct, old_settings), old_creds)
                )
        if is_keyless_auth_mode(get_provider(provider).auth_mode):
            continue
        include_legacy = deleted_id == default_account_id(provider) and not _other_uses_default(provider)
        storage.delete_credentials(provider, account_id=deleted_id, include_legacy=include_legacy)

    wrote_ids = {acct_id for acct_id, _ in wrote_scoped}
    for acct_id, new_acct in new_by_id.items():
        old_acct = old_by_id.get(acct_id)
        if old_acct is None or old_acct.provider == new_acct.provider:
            continue
        if is_keyless_auth_mode(get_provider(old_acct.provider).auth_mode):
            continue
        include_legacy = (
            old_acct.account_id == default_account_id(old_acct.provider)
            and not _other_uses_default(old_acct.provider, exclude_id=acct_id)
        )
        if acct_id not in wrote_ids:
            storage.delete_credentials(old_acct.provider, account_id=acct_id, include_legacy=include_legacy)
        elif include_legacy:
            storage.delete_credentials(
                old_acct.provider, account_id=acct_id, include_legacy=True, include_scoped=False
            )

    prepared: list[tuple[PlanAccountConfig, AccountSlot, bool]] = []
    for acct in new_settings.effective_accounts():
        if not acct.enabled:
            continue
        if is_keyless_auth_mode(get_provider(acct.provider).auth_mode):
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
                load_credentials=False,
                credential_error=cred_error,
            )
            prepared.append((acct, built, False))
    if deleted_sources:
        surviving_sources = {slot.source for _, slot, _ in prepared if slot.source is not None}
        for source in deleted_sources - surviving_sources:
            try:
                storage.clear_snapshot(source)
            except CacheError:
                logger.warning("Failed to clear snapshot cache for deleted account source %s", source)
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


def apply_slot_outcomes(
    slots: Mapping[str, AccountSlot],
    outcomes: Sequence[tuple[Any, ...]],
    *,
    settings: Settings,
    revision: int,
    now_dt: datetime,
    now_mono: float,
    source_alerts: dict[tuple[QuotaSource, str], dict[str, bool]],
) -> list[AlertEvent]:
    """Apply completed poll outcomes to matching slots and return alert events."""
    events: list[AlertEvent] = []
    for job, snapshots, error, cache_warning, trends_by_plan, history_rows in outcomes:
        slot = slots.get(job.account.account_id)
        if slot is None:
            continue
        if slot.slot_revision != job.slot_revision or slot.source != job.source:
            continue
        slot.in_flight = False
        slot.attempt_id += 1
        slot.last_attempt_at = now_dt
        if snapshots is not None:
            prev_by_plan = dict(job.previous_by_plan)
            for item in slot.items:
                if item.snapshot is not None:
                    existing = prev_by_plan.get(item.snapshot.plan_type)
                    if existing is None or item.snapshot.queried_at > existing.queried_at:
                        prev_by_plan[item.snapshot.plan_type] = item.snapshot
            snapshots, error = filter_regressive_snapshots(
                snapshots, prev_by_plan, error=error
            )
        if snapshots is not None:
            effective_history = slot.history if history_rows is None else history_rows
            slot.history = effective_history
            slot.items = build_success_items(
                slot,
                snapshots,
                now=now_dt,
                revision=revision,
                attempt_id=slot.attempt_id,
                cache_warning=cache_warning,
                alert_threshold=settings.alert.threshold_percent,
                trends_by_plan=trends_by_plan,
                history_rows=effective_history,
                partial_error=error,
            )
            events.extend(
                evaluate_plan_alerts(
                    prev_by_plan,
                    snapshots,
                    settings.alert,
                    job.source,
                    source_alerts,
                    provider=slot.account.provider,
                    account_label=slot.account.label,
                    account_id=slot.account.account_id,
                    trends_by_plan=trends_by_plan,
                )
            )
            if error is not None and isinstance(error, (TransientProviderError, NetworkError)):
                slot.consecutive_auth_failures = 0
                slot.consecutive_transient_failures += 1
                slot.next_run = now_mono + min(
                    settings.refresh_minutes * 60,
                    transient_retry_delay(slot.consecutive_transient_failures, error.retry_after),
                )
            else:
                slot.consecutive_transient_failures = 0
                slot.consecutive_auth_failures = 0
                slot.next_run = now_mono + settings.refresh_minutes * 60
        else:
            assert error is not None
            slot.items = build_failure_items(
                slot,
                error,
                now=now_dt,
                revision=revision,
                attempt_id=slot.attempt_id,
                alert_threshold=settings.alert.threshold_percent,
            )
            if isinstance(error, TransientProviderError):
                slot.consecutive_auth_failures = 0
                slot.consecutive_transient_failures += 1
                slot.next_run = now_mono + transient_retry_delay(
                    slot.consecutive_transient_failures, error.retry_after
                )
            elif isinstance(error, NetworkError):
                slot.consecutive_auth_failures = 0
                slot.consecutive_transient_failures += 1
                slot.next_run = now_mono + transient_retry_delay(
                    slot.consecutive_transient_failures, None
                )
            elif isinstance(error, AuthenticationError):
                slot.consecutive_transient_failures = 0
                slot.consecutive_auth_failures += 1
                slot.next_run = now_mono + auth_retry_delay(
                    slot.consecutive_auth_failures, settings.refresh_minutes * 60
                )
            else:
                slot.consecutive_transient_failures = 0
                slot.consecutive_auth_failures = 0
                slot.next_run = now_mono + settings.refresh_minutes * 60
    return events


def merge_hydrated_slots(
    slots: dict[str, AccountSlot],
    hydrated_settings: Settings,
    current_settings: Settings,
    *,
    config_mutated: bool,
    revision: int,
    pending_refresh: bool,
) -> tuple[Settings, dict[str, AccountSlot]]:
    """Merge off-thread hydrated slots with any pre-hydration settings mutations."""
    settings = hydrated_settings
    if config_mutated:
        settings = replace(
            settings,
            overview_mode=current_settings.overview_mode,
            active_target_id=current_settings.active_target_id,
            refresh_minutes=current_settings.refresh_minutes,
            alert=current_settings.alert,
        )
    for slot in slots.values():
        slot.slot_revision = revision
        if pending_refresh and slot.configured:
            slot.pending = True
        slot.items = [
            replace(
                item,
                revision=revision,
                alert_threshold_percent=settings.alert.threshold_percent,
            )
            for item in slot.items
        ]
    return settings, slots


def build_single_account_slots(
    storage: Storage,
    settings: Settings,
    credentials: Credentials | None,
    *,
    next_rev: int,
    prev_attempt: int,
    trends_fn: Callable[[Sequence[HistoryEntry], UsageSnapshot], tuple[Any, ...]],
    query: bool = False,
) -> dict[str, AccountSlot]:
    """Build enabled slots for ``UsageMonitor.update_configuration``."""
    target_accounts = (
        settings.effective_accounts()
        if settings.accounts
        else (default_account_for(settings.provider, settings.region),)
    )
    use_override = not settings.accounts
    return {
        acct.account_id: build_slot_for_account(
            storage,
            acct,
            settings,
            revision=next_rev,
            slot_revision=next_rev,
            trends_fn=trends_fn,
            credentials=credentials if use_override else None,
            load_credentials=not use_override,
            attempt_id=prev_attempt if use_override else 0,
            pending=query,
        )
        for acct in target_accounts
        if acct.enabled
    }


def mark_due_slots_for_wake(
    slots: Mapping[str, AccountSlot], now: datetime, interval_seconds: float
) -> bool:
    """Mark slots whose wall-clock deadline elapsed as pending; return True if any."""
    woke = False
    for slot in slots.values():
        if not slot.configured or slot.in_flight or slot.pending:
            continue
        if slot.consecutive_auth_failures > 0 or slot.consecutive_transient_failures > 0:
            continue
        last = slot.last_attempt_at
        if last is None:
            snap_times = [item.snapshot.queried_at for item in slot.items if item.snapshot]
            last = max(snap_times) if snap_times else None
        if last is None or (now - last).total_seconds() >= interval_seconds:
            slot.pending = True
            woke = True
    return woke


def resolve_plan_view_change(
    settings: Settings,
    slots: Mapping[str, AccountSlot],
    active_target_id: str,
    requested_target_id: str,
    *,
    target_id: str | None,
    overview_mode: str | None,
    hydrated: bool,
    revision: int = 0,
) -> tuple[Settings, str, bool]:
    """Compute updated ``Settings`` and ``requested_active_target_id`` for a view switch."""
    if overview_mode is not None and overview_mode not in OVERVIEW_MODES:
        raise ConfigurationError("未知的多套餐总览模式")
    changed = False
    next_settings = settings
    next_requested = requested_target_id
    if overview_mode is not None and next_settings.overview_mode != overview_mode:
        next_settings = replace(next_settings, overview_mode=overview_mode)
        changed = True
    if target_id is not None:
        requested = (target_id or "").strip()
        candidate_active = build_multi_view_state(
            list(slots.values()), next_settings, requested, revision,
        ).active_target_id
        persisted = resolve_requested_target(
            slots,
            candidate_active or active_target_id,
            requested,
            pre_hydration=(not hydrated and not slots),
        )
        next_requested = persisted
        if next_settings.active_target_id != persisted:
            next_settings = replace(next_settings, active_target_id=persisted)
            changed = True
    return next_settings, next_requested, changed


def finalize_single_account_slots(
    built_slots: Mapping[str, AccountSlot], revision: int, *, query: bool = False
) -> None:
    """Stamp ``revision`` and reset transient refresh state on newly built single-account slots."""
    for slot in built_slots.values():
        slot.slot_revision = revision
        slot.pending = slot.configured and query
        slot.items = [replace(item, revision=revision, is_refreshing=False) for item in slot.items]
        slot.next_run = None


def merge_concurrent_view_settings(
    new_settings: Settings,
    current_settings: Settings,
    old_settings: Settings,
    slots: Mapping[str, AccountSlot],
    *,
    explicit_active_target: str | None,
) -> tuple[Settings, str | None, bool]:
    """Preserve concurrent UI ``overview_mode`` / ``active_target_id`` across ``save_accounts``."""
    merged = new_settings
    kept_target: str | None = None
    if current_settings.overview_mode != old_settings.overview_mode:
        merged = replace(merged, overview_mode=current_settings.overview_mode)
    if explicit_active_target is None and current_settings.active_target_id != old_settings.active_target_id:
        kept_target = resolve_requested_target(
            slots,
            new_settings.active_target_id,
            current_settings.active_target_id,
            # Concurrent settings merges run after startup hydration, so the
            # pre-hydration leniency does not apply. (This keyword was missing
            # and made this branch raise TypeError; found by mypy.)
            pre_hydration=False,
        )
        merged = replace(merged, active_target_id=kept_target)
    return merged, kept_target, merged != new_settings


def target_item_revision_locked(
    slot: AccountSlot, target_id: str | None, fallback_revision: int
) -> int:
    if target_id is None:
        return fallback_revision
    for item in slot.items:
        if item.target_id == target_id:
            return item.revision
    return slot.items[0].revision if slot.items else fallback_revision


def assign_legacy_history_for_monitor(
    storage: Storage,
    config_lock: threading.Lock,
    state_lock: threading.RLock,
    slots: Mapping[str, AccountSlot],
    *,
    region: str,
    revision: int,
    target_id: str | None,
    resolve_slot_locked: Callable[[str | None], AccountSlot | None],
    get_state_revision: Callable[[], int],
    bump_revision: Callable[[], int],
    trends_fn: Callable[[Sequence[HistoryEntry], UsageSnapshot], tuple[Any, ...]],
    wake_event: threading.Event,
    sync_states_locked: Callable[[], None],
) -> None:
    """Assign legacy history to ``target_id`` / active slot with revision verification."""
    with config_lock:
        with state_lock:
            if target_id is not None:
                req_acct, _ = split_target_id(target_id)
                slot = slots.get(req_acct) if req_acct else None
            else:
                slot = resolve_slot_locked(None)
            if (
                slot is None
                or not slot.configured
                or slot.source is None
                or revision != target_item_revision_locked(slot, target_id, get_state_revision())
            ):
                raise ConfigurationError("当前账号已切换，请重新选择")
            account_id, source, expected_slot_rev = (
                slot.account.account_id,
                slot.source,
                slot.slot_revision,
            )

        storage.assign_legacy_history(source, region)
        history, count = load_source_history(storage, source)

        with state_lock:
            slot = slots.get(account_id)
            if (
                slot is None
                or not slot.configured
                or slot.source != source
                or slot.slot_revision != expected_slot_rev
            ):
                raise ConfigurationError("当前账号已切换，请重新选择")
            next_rev = bump_revision()
            was_in_flight = slot.in_flight
            apply_legacy_history_to_slot(slot, history, count, next_rev, trends_fn)
            if was_in_flight or slot.pending:
                wake_event.set()
            sync_states_locked()
