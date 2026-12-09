from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from typing import Any

from ..providers import create_client, get_provider
from ..providers.registry import query_client_plans
from .alerts import AlertEvent
from .atomic_io import atomic_replace
from .history import QuotaSource
from .models import (
    ConfigurationError,
    Credentials,
    MonitorViewState,
    Settings,
    UsageSnapshot,
)
from .plan_monitor_helper import (
    AccountSlot,
    PollJob,
    account_client_key,
    account_is_configured,
    account_settings_for,
    build_failure_items,
    build_multi_view_state,
    build_slot_for_account,
    build_success_items,
    close_client_safely,
    collect_due_jobs,
    evaluate_plan_alerts,
    execute_poll_job,
    load_source_history,
    prepare_saved_accounts,
    reconcile_saved_slots,
    safe_trends,
)
from .plan_profiles import (
    OVERVIEW_MODES,
    MultiPlanViewState,
    PlanAccountConfig,
    default_account_for,
    normalize_accounts_tuple,
    split_target_id,
)
from .storage import Storage
from .trends import trends_for_snapshot

logger = logging.getLogger(__name__)


class UsageMonitor:
    def __init__(
        self,
        storage: Storage,
        client_factory: Callable[..., Any] = create_client,
        on_state: Callable[[MonitorViewState], None] | None = None,
        clock: Callable[[], datetime] | None = None,
        notifier: Callable[[AlertEvent], None] | None = None,
        *,
        on_multi_state: Callable[[MultiPlanViewState], None] | None = None,
    ):
        self.storage = storage
        self.client_factory = client_factory
        self.on_state = on_state
        self.on_multi_state = on_multi_state
        self.clock = clock or (lambda: datetime.now(UTC))
        self.notifier = notifier

        self._source_alerts: dict[tuple[QuotaSource, str], dict[str, bool]] = {}
        self._config_lock = threading.Lock()
        self._lock = threading.RLock()
        self._publish_lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._pending = False
        self._in_flight = False
        self._next_run: float | None = None
        self._revision = 0
        self._requested_active_target_id = ""
        self._active_target_id = ""
        self._settings = Settings()
        self._credentials: Credentials | None = None
        self._slots: dict[str, AccountSlot] = {}
        self._multi_state = MultiPlanViewState(
            items=(MonitorViewState(),),
            accounts=self._settings.effective_accounts(),
            overview_mode=self._settings.overview_mode,
        )
        self._state: MonitorViewState = self._multi_state.active_state
        self._clients: dict[tuple[str, str, str, Credentials | None], Any] = {}

    @staticmethod
    def _is_configured(settings: Settings, credentials: Credentials | None) -> bool:
        return account_is_configured(settings.provider, credentials)

    def _sync_states_locked(self) -> None:
        self._multi_state = build_multi_view_state(
            list(self._slots.values()),
            self._settings,
            self._requested_active_target_id,
            self._revision,
        )
        self._active_target_id = self._multi_state.active_target_id
        self._state = self._multi_state.active_state
        active_slot = self._slots.get(self._state.account_id)
        if active_slot is not None:
            self._credentials = active_slot.credentials
        elif not self._slots:
            self._credentials = None
        scheduled = [
            slot.next_run
            for slot in self._slots.values()
            if slot.configured and slot.next_run is not None
        ]
        self._next_run = min(scheduled) if scheduled else None
        self._in_flight = any(slot.in_flight for slot in self._slots.values())
        self._pending = any(slot.pending for slot in self._slots.values())

    def start(self) -> None:
        with self._config_lock:
            with self._lock:
                if self._thread is not None and self._thread.is_alive():
                    return

            settings = self.storage.load_settings()
            slots = {
                account.account_id: build_slot_for_account(
                    self.storage,
                    account,
                    settings,
                    revision=0,
                    slot_revision=0,
                    trends_fn=trends_for_snapshot,
                )
                for account in settings.effective_accounts()
                if account.enabled
            }

            with self._lock:
                if self._thread is not None and self._thread.is_alive():
                    return
                self._stop.clear()
                self._wake.clear()
                self._settings = settings
                self._slots = slots
                self._revision = 0
                self._requested_active_target_id = settings.active_target_id
                self._sync_states_locked()
                if self._pending:
                    self._wake.set()
                self._thread = threading.Thread(target=self._run, name="quota-monitor", daemon=True)
                self._thread.start()
        self._publish()

    def get_multi_state(self) -> MultiPlanViewState:
        with self._lock:
            return self._multi_state

    def get_state(self) -> MonitorViewState:
        with self._lock:
            return self._state

    def set_active_target(self, target_id: str, *, persist: bool = True) -> MultiPlanViewState:
        with self._config_lock:
            with self._lock:
                requested = (target_id or "").strip()
                self._requested_active_target_id = requested
                self._sync_states_locked()
                req_acct, req_plan = split_target_id(requested)
                slot = self._slots.get(req_acct) if req_acct else None
                preserve_requested = bool(
                    requested
                    and (
                        self._active_target_id == requested
                        or (
                            req_plan
                            and slot is not None
                            and any(item.target_id == req_acct for item in slot.items)
                        )
                    )
                )
                persisted = requested if preserve_requested else self._active_target_id
                self._requested_active_target_id = persisted
                self._settings = replace(self._settings, active_target_id=persisted)
                self._sync_states_locked()
                settings_to_save = self._settings
                result = self._multi_state
            if persist:
                self.storage.save_settings(settings_to_save)
        self._publish()
        return result

    def set_overview_mode(self, mode: str, *, persist: bool = True) -> Settings:
        if mode not in OVERVIEW_MODES:
            raise ConfigurationError("未知的多套餐总览模式")
        with self._config_lock:
            with self._lock:
                self._settings = replace(self._settings, overview_mode=mode)
                self._sync_states_locked()
                settings_to_save = self._settings
            if persist:
                self.storage.save_settings(settings_to_save)
        self._publish()
        return settings_to_save

    def _target_item_revision_locked(self, slot: AccountSlot, target_id: str | None) -> int:
        if target_id is None:
            return self._state.revision
        for item in slot.items:
            if item.target_id == target_id:
                return item.revision
        return slot.items[0].revision if slot.items else self._state.revision

    def assign_legacy_history(
        self, region: str, revision: int, *, target_id: str | None = None
    ) -> None:
        with self._config_lock:
            with self._lock:
                if target_id is not None:
                    req_acct, _ = split_target_id(target_id)
                    slot = self._slots.get(req_acct) if req_acct else None
                else:
                    slot = self._resolve_slot_locked(None)
                if (
                    slot is None
                    or not slot.configured
                    or slot.source is None
                    or revision != self._target_item_revision_locked(slot, target_id)
                ):
                    raise ConfigurationError("当前账号已切换，请重新选择")
                account_id, source, expected_slot_rev = (
                    slot.account.account_id,
                    slot.source,
                    slot.slot_revision,
                )

            self.storage.assign_legacy_history(source, region)
            history, count = load_source_history(self.storage, source)

            with self._lock:
                slot = self._slots.get(account_id)
                if (
                    slot is None
                    or not slot.configured
                    or slot.source != source
                    or slot.slot_revision != expected_slot_rev
                ):
                    raise ConfigurationError("当前账号已切换，请重新选择")
                self._revision += 1
                slot.slot_revision = self._revision
                slot.history = history
                slot.unassigned_history = count
                slot.items = [
                    replace(
                        item,
                        history=history,
                        unassigned_history=count,
                        trends=safe_trends(trends_for_snapshot, history, item.snapshot)
                        if item.snapshot
                        else (),
                        revision=self._revision,
                    )
                    for item in slot.items
                ]
                if slot.in_flight:
                    slot.pending = True
                    self._wake.set()
                self._sync_states_locked()
        self._publish()

    def _resolve_slot_locked(self, target_id: str | None) -> AccountSlot | None:
        if target_id:
            account_id, _ = split_target_id(target_id)
            if account_id in self._slots:
                return self._slots[account_id]
        if self._state.account_id and self._state.account_id in self._slots:
            return self._slots[self._state.account_id]
        return next(iter(self._slots.values()), None)

    def request_refresh(self, target_id: str | None = None) -> None:
        with self._lock:
            if self._stop.is_set():
                return
            if target_id is not None:
                slot = self._resolve_slot_locked(target_id)
                if slot is not None and slot.configured:
                    slot.pending = True
                    self._pending = True
                    self._wake.set()
                return
            woke = False
            for slot in self._slots.values():
                if slot.configured:
                    slot.pending = True
                    woke = True
            if woke:
                self._pending = True
                self._wake.set()

    def refresh_if_due(self) -> None:
        """Recheck wall-clock deadlines after OS sleep/wake."""
        with self._lock:
            now = self.clock()
            interval = self._settings.refresh_minutes * 60
            woke = False
            for slot in self._slots.values():
                if not slot.configured or slot.in_flight or slot.pending:
                    continue
                last = slot.last_attempt_at
                if last is None:
                    snap_times = [item.snapshot.queried_at for item in slot.items if item.snapshot]
                    last = max(snap_times) if snap_times else None
                if last is None or (now - last).total_seconds() >= interval:
                    slot.pending = True
                    woke = True
            if woke:
                self._pending = True
                self._wake.set()

    def update_configuration(
        self, settings: Settings, credentials: Credentials | None, *, query: bool = False
    ) -> tuple[int, int]:
        """Apply single-account config and return ``(revision, last_attempt_id)``."""
        with self._config_lock:
            with self._lock:
                single_slot = (
                    next(iter(self._slots.values()))
                    if len(self._slots) == 1 and not settings.accounts and not self._settings.accounts
                    else None
                )
                source_changed = (
                    single_slot is None
                    or credentials != single_slot.credentials
                    or settings.provider != single_slot.account.provider
                    or settings.region != single_slot.account.region
                )
                if not source_changed:
                    self._apply_preferences_locked(settings)
                    if query and not self._state.is_refreshing:
                        self.request_refresh()
                    receipt = (self._state.revision, self._state.attempt_id)
                else:
                    target_accounts = (
                        settings.effective_accounts()
                        if settings.accounts
                        else (default_account_for(settings.provider, settings.region),)
                    )
                    prev_attempt, next_rev = self._state.attempt_id, self._revision + 1

            if source_changed:
                use_override = not settings.accounts
                built_slots = {
                    acct.account_id: build_slot_for_account(
                        self.storage,
                        acct,
                        settings,
                        revision=next_rev,
                        slot_revision=next_rev,
                        trends_fn=trends_for_snapshot,
                        credentials=credentials if use_override else None,
                        load_credentials=not use_override,
                        attempt_id=prev_attempt if use_override else 0,
                    )
                    for acct in target_accounts
                    if acct.enabled
                }
                with self._lock:
                    self._revision += 1
                    rev = self._revision
                    for slot in built_slots.values():
                        slot.slot_revision = rev
                        slot.items = [replace(item, revision=rev, is_refreshing=False) for item in slot.items]
                        slot.next_run = None
                    self._settings = settings
                    self._slots = built_slots
                    self._requested_active_target_id = settings.active_target_id
                    self._sync_states_locked()
                    if self._pending or self._has_stale_clients_locked():
                        self._wake.set()
                    receipt = (self._state.revision, self._state.attempt_id)

        self._publish()
        return receipt

    def save_accounts(
        self,
        accounts: Sequence[PlanAccountConfig],
        *,
        credentials_updates: Mapping[str, Credentials | None] | None = None,
        deleted_account_ids: Sequence[str] = (),
        active_target_id: str | None = None,
        query_account_id: str | None = None,
    ) -> tuple[int, int]:
        """Persist multi-account settings + keyring updates and reconcile monitor slots."""
        try:
            accounts_tuple = normalize_accounts_tuple(accounts)
        except ValueError as exc:
            raise ConfigurationError(str(exc)) from exc

        with self._config_lock:
            with self._lock:
                old_settings, old_slots, next_rev = self._settings, dict(self._slots), self._revision + 1

            new_settings, prepared, next_active = prepare_saved_accounts(
                self.storage,
                old_settings,
                old_slots,
                accounts_tuple,
                credentials_updates=credentials_updates,
                deleted_account_ids=deleted_account_ids,
                active_target_id=active_target_id,
                next_rev=next_rev,
                trends_fn=trends_for_snapshot,
            )

            with self._lock:
                self._revision += 1
                rev = self._revision
                self._slots = reconcile_saved_slots(
                    self._slots, prepared, new_settings, rev, query_account_id
                )
                self._settings = new_settings
                self._requested_active_target_id = next_active
                self._sync_states_locked()
                if self._pending or self._has_stale_clients_locked():
                    self._wake.set()
                receipt = (
                    (rev, self._slots[query_account_id].attempt_id)
                    if query_account_id and query_account_id in self._slots
                    else (self._state.revision, self._state.attempt_id)
                )

        self._publish()
        return receipt

    def test_plan_account(
        self, account: PlanAccountConfig, credentials: Credentials | None
    ) -> list[UsageSnapshot]:
        """Run a one-off live query against ``account`` without mutating monitor state."""
        spec = get_provider(account.provider)
        resolved_creds = credentials
        if spec.auth_mode != "local_ls" and resolved_creds is None:
            resolved_creds = self.storage.load_credentials(account.provider, account_id=account.account_id)
            if resolved_creds is None:
                raise ConfigurationError("请先填写账号凭据")
        with self._lock:
            base_settings = self._settings
        client = self.client_factory(account_settings_for(account, base_settings), resolved_creds)
        try:
            return query_client_plans(client, plan_scope=account.plan_scope)
        finally:
            close_client_safely(client, "test quota client")

    def update_preferences(self, settings: Settings) -> None:
        with self._config_lock:
            with self._lock:
                self._apply_preferences_locked(
                    replace(self._settings, refresh_minutes=settings.refresh_minutes, alert=settings.alert)
                )
        self._publish()

    def _apply_preferences_locked(self, settings: Settings) -> None:
        interval_changed = settings.refresh_minutes != self._settings.refresh_minutes
        self._settings = settings
        now_dt, now_mono = self.clock(), time.monotonic()
        for slot in self._slots.values():
            if interval_changed and slot.last_attempt_at is not None and not slot.in_flight:
                elapsed = max(0.0, (now_dt - slot.last_attempt_at).total_seconds())
                slot.next_run = now_mono + max(0.0, settings.refresh_minutes * 60 - elapsed)
                self._wake.set()
            slot.items = [
                replace(item, alert_threshold_percent=settings.alert.threshold_percent)
                for item in slot.items
            ]
        self._sync_states_locked()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        self._wake.set()
        with self._config_lock:
            self._stop.set()
            self._wake.set()
            with self._lock:
                thread = self._thread
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=timeout)
            with self._lock:
                if self._thread is not None and not self._thread.is_alive():
                    self._thread = None
                    self._stop.clear()
                    self._wake.clear()
                    self._in_flight = False
                    self._pending = False
                    self._next_run = None

    def _has_stale_clients_locked(self) -> bool:
        if not self._clients:
            return False
        active_keys = {
            account_client_key(slot.account, slot.credentials)
            for slot in self._slots.values()
            if slot.configured
        }
        return any(key not in active_keys for key in self._clients)

    def _retire_clients_locked(
        self, keep_keys: set[tuple[str, str, str, Credentials | None]] | None = None
    ) -> None:
        keep = keep_keys or set()
        for key in [k for k in self._clients if k not in keep]:
            close_client_safely(self._clients.pop(key))

    def _run(self) -> None:
        try:
            self._run_loop()
        finally:
            need_publish = False
            with self._lock:
                self._retire_clients_locked()
                if self._thread is threading.current_thread():
                    self._thread = None
                    for slot in self._slots.values():
                        slot.in_flight = False
                        slot.pending = False
                        slot.next_run = None
                        if any(item.is_refreshing for item in slot.items):
                            slot.items = [replace(item, is_refreshing=False) for item in slot.items]
                            need_publish = not self._stop.is_set()
                    self._sync_states_locked()
            if need_publish:
                self._publish()

    def _commit_snapshot(
        self, revision: int, temporary: Any, path: Any, *, account_id: str | None = None
    ) -> bool:
        with self._lock:
            if account_id is not None:
                slot = self._slots.get(account_id)
                if slot is None or slot.slot_revision != revision:
                    return False
            elif self._revision != revision:
                return False
            atomic_replace(temporary, path, retries=3)
            return True

    def _execute_job(self, job: PollJob) -> tuple[Any, ...]:
        return execute_poll_job(
            job,
            client_factory=self.client_factory,
            lock=self._lock,
            slots=self._slots,
            clients=self._clients,
            storage=self.storage,
            commit_fn=partial(
                self._commit_snapshot, job.slot_revision, account_id=job.account.account_id
            ),
            trends_fn=trends_for_snapshot,
        )

    def _apply_outcomes(self, outcomes: Sequence[tuple[Any, ...]]) -> list[AlertEvent]:
        events: list[AlertEvent] = []
        now_dt, now_mono = self.clock(), time.monotonic()
        with self._lock:
            current_settings = self._settings
            for job, snapshots, error, cache_warning, trends_by_plan, history_rows in outcomes:
                slot = self._slots.get(job.account.account_id)
                if slot is None:
                    continue
                slot.in_flight = False
                if slot.slot_revision != job.slot_revision or slot.source != job.source:
                    continue
                slot.attempt_id += 1
                slot.last_attempt_at = now_dt
                if snapshots is not None:
                    slot.history = history_rows
                    slot.items = build_success_items(
                        slot,
                        snapshots,
                        now=now_dt,
                        revision=self._revision,
                        attempt_id=slot.attempt_id,
                        cache_warning=cache_warning,
                        alert_threshold=current_settings.alert.threshold_percent,
                        trends_by_plan=trends_by_plan,
                        history_rows=history_rows,
                    )
                    events.extend(
                        evaluate_plan_alerts(
                            job.previous_by_plan,
                            snapshots,
                            current_settings.alert,
                            job.source,
                            self._source_alerts,
                            provider=slot.account.provider,
                            account_label=slot.account.label,
                            account_id=slot.account.account_id,
                            trends_by_plan=trends_by_plan,
                        )
                    )
                else:
                    assert error is not None
                    slot.items = build_failure_items(
                        slot,
                        error,
                        now=now_dt,
                        revision=self._revision,
                        attempt_id=slot.attempt_id,
                        alert_threshold=current_settings.alert.threshold_percent,
                    )
                slot.next_run = now_mono + current_settings.refresh_minutes * 60

            self._sync_states_locked()
            if self._pending:
                self._wake.set()
        return events

    def _run_loop(self) -> None:
        while not self._stop.is_set():
            timeout: float | None = None
            with self._lock:
                if self._next_run is not None:
                    timeout = max(0.0, self._next_run - time.monotonic())
            self._wake.wait(timeout)
            self._wake.clear()
            if self._stop.is_set():
                return

            with self._lock:
                active_keys = {
                    account_client_key(slot.account, slot.credentials)
                    for slot in self._slots.values()
                    if slot.configured
                }
                self._retire_clients_locked(active_keys)
                due_jobs = collect_due_jobs(self._slots, self._clients, self._settings, time.monotonic())
                if not due_jobs:
                    continue
                self._sync_states_locked()
            self._publish()

            if len(due_jobs) == 1:
                outcomes = [self._execute_job(due_jobs[0])]
            else:
                with ThreadPoolExecutor(
                    max_workers=min(4, len(due_jobs)), thread_name_prefix="quota-poll"
                ) as pool:
                    outcomes = list(pool.map(self._execute_job, due_jobs))

            events = self._apply_outcomes(outcomes)
            self._publish()
            for event in events:
                if self.notifier is None:
                    break
                try:
                    self.notifier(event)
                except Exception:
                    logger.exception("Alert notifier failed")

    def _publish(self) -> None:
        with self._publish_lock:
            multi_listener = self.on_multi_state
            state_listener = self.on_state
            if multi_listener is None and state_listener is None:
                return
            with self._lock:
                state, multi_state = self._state, self._multi_state
            if multi_listener is not None:
                try:
                    multi_listener(multi_state)
                except Exception:
                    logger.exception("Multi-state listener failed")
            if state_listener is not None:
                try:
                    state_listener(state)
                except Exception:
                    logger.exception("State listener failed")
