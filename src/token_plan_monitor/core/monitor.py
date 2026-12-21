from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from ..providers import create_client
from .agent_log_common import MtimeDirCache
from .alerts import AlertEvent
from .history import QuotaSource
from .models import (
    AlertSettings,
    ConfigurationError,
    Credentials,
    MonitorViewState,
    Settings,
    UsageSnapshot,
)
from .orca_discovery import OrcaDiscoveryCache
from .plan_account_sync import (
    DebouncedSettingsSaver,
    apply_slot_outcomes,
    assign_legacy_history_for_monitor,
    build_single_account_slots,
    finalize_single_account_slots,
    hydrate_startup_slots,
    mark_due_slots_for_wake,
    merge_concurrent_view_settings,
    merge_hydrated_slots,
    prepare_saved_accounts,
    reconcile_saved_slots,
    resolve_plan_view_change,
)
from .plan_monitor_helper import (
    AccountSlot,
    ClientKey,
    PollJob,
    account_is_configured,
    apply_preferences_to_slots,
    build_multi_view_state,
    has_stale_clients,
    mark_slots_pending,
    retire_clients,
)
from .plan_poll_runner import (
    bind_client_factory,
    cleanup_monitor_run,
    commit_monitor_snapshot,
    deliver_poll_outcomes,
    execute_monitor_job,
    harvest_future_and_drain_clients,
    hydrate_monitor_startup,
    pop_drainable_retired_clients,
    publish_monitor_state,
    run_monitor_poll_loop,
    run_test_plan_account,
)
from .plan_profiles import (
    OVERVIEW_MODES,
    MultiPlanViewState,
    PlanAccountConfig,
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
        orca_discovery: OrcaDiscoveryCache | None = None,
        dir_cache: MtimeDirCache | None = None,
    ):
        self.storage = storage
        self._orca_discovery = orca_discovery
        self._dir_cache = dir_cache
        self.client_factory = bind_client_factory(
            client_factory,
            orca_discovery=orca_discovery,
            dir_cache=dir_cache,
        )
        self.on_state = on_state
        self.on_multi_state = on_multi_state
        self.clock = clock or (lambda: datetime.now(UTC))
        self.notifier = notifier

        self._source_alerts: dict[tuple[QuotaSource, str], dict[str, bool]] = {}
        self._config_lock = threading.Lock()
        self._lock = threading.RLock()
        self._revision_lock = threading.Lock()
        self._publish_lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._hydrated = threading.Event()
        self._config_mutated = False
        self._accounts_mutated = False
        self._pending_refresh = False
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
        self._clients: dict[ClientKey, Any] = {}
        self._active_futures: dict[Any, PollJob] = {}
        self._retired_clients: list[tuple[ClientKey, Any]] = []
        self._slot_revisions: dict[str, int] = {}
        self._committed_revision = 0
        self._pool: ThreadPoolExecutor | None = None
        self._settings_saver = DebouncedSettingsSaver(0.15)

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
        with self._revision_lock:
            self._committed_revision = self._revision
            self._slot_revisions = {
                aid: slot.slot_revision for aid, slot in self._slots.items()
            }

    def _prune_source_alerts_locked(self) -> None:
        active_sources = {slot.source for slot in self._slots.values() if slot.source is not None}
        for key in [k for k in self._source_alerts if k[0] not in active_sources]:
            self._source_alerts.pop(key, None)

    def start(self) -> None:
        while True:
            with self._config_lock:
                with self._lock:
                    thread = self._thread
                    stopping = self._stop.is_set()
                if thread is not None and thread.is_alive():
                    if not stopping:
                        return
                else:
                    if thread is not None:
                        with self._lock:
                            if self._thread is thread:
                                self._thread = None
                    settings = self.storage.load_settings()
                    with self._lock:
                        stop_event, wake_event = threading.Event(), threading.Event()
                        self._stop, self._wake = stop_event, wake_event
                        self._hydrated.clear()
                        self._config_mutated = False
                        self._accounts_mutated = False
                        self._pending_refresh = False
                        self._settings = settings
                        self._requested_active_target_id = settings.active_target_id
                        self._slots = {}
                        self._revision += 1
                        self._sync_states_locked()
                        self._thread = threading.Thread(
                            target=self._run,
                            args=(stop_event, wake_event, settings),
                            name="quota-monitor",
                            daemon=True,
                        )
                        self._thread.start()
                    return
            if thread is not threading.current_thread():
                thread.join(timeout=0.5)
            if thread.is_alive():
                return

    def get_multi_state(self) -> MultiPlanViewState:
        with self._lock:
            return self._multi_state

    def get_state(self) -> MonitorViewState:
        with self._lock:
            return self._state

    def _flush_pending_settings_save(self) -> None:
        self._settings_saver.flush(
            self._config_lock,
            self._lock,
            lambda: self._settings,
            self.storage.save_settings,
        )

    def _apply_plan_view_locked(
        self,
        *,
        target_id: str | None,
        overview_mode: str | None,
        revision: int | None,
        force_publish: bool,
    ) -> tuple[MultiPlanViewState, Settings, bool]:
        next_settings, next_requested, changed = resolve_plan_view_change(
            self._settings, self._slots, self._active_target_id, self._requested_active_target_id,
            target_id=target_id, overview_mode=overview_mode, hydrated=self._hydrated.is_set(),
            # None means "no revision to stamp yet" on the synchronous path;
            # resolve_plan_view_change takes 0 as the neutral revision.
            revision=revision if revision is not None else 0,
        )
        if not changed and not force_publish:
            return self._multi_state, self._settings, False
        self._requested_active_target_id = next_requested
        self._settings = next_settings
        self._config_mutated = True
        self._sync_states_locked()
        return self._multi_state, self._settings, changed

    def _apply_plan_view(
        self,
        *,
        target_id: str | None,
        overview_mode: str | None,
        persist: bool,
        persist_async: bool,
        force_publish: bool = False,
    ) -> tuple[MultiPlanViewState, Settings]:
        if overview_mode is not None and overview_mode not in OVERVIEW_MODES:
            raise ConfigurationError("未知的多套餐总览模式")
        if not persist:
            self._flush_pending_settings_save()
        if persist and persist_async:
            with self._lock:
                result, saved, changed = self._apply_plan_view_locked(
                    target_id=target_id, overview_mode=overview_mode,
                    revision=self._revision, force_publish=force_publish,
                )
                if not changed and not force_publish:
                    return result, saved
            if changed:
                self._settings_saver.schedule(self._flush_pending_settings_save)
        else:
            with self._config_lock:
                if persist:
                    self._settings_saver.cancel()
                with self._lock:
                    result, saved, changed = self._apply_plan_view_locked(
                        target_id=target_id, overview_mode=overview_mode,
                        revision=self._revision, force_publish=force_publish,
                    )
                    if not changed and not force_publish:
                        return result, saved
                if persist:
                    self.storage.save_settings(saved)
        self._publish()
        return result, saved

    def switch_plan_view(
        self,
        target_id: str | None = None,
        *,
        overview_mode: str | None = None,
        persist_async: bool = True,
    ) -> MultiPlanViewState:
        """Atomically switch active target and/or overview mode without blocking the UI thread."""
        result, _ = self._apply_plan_view(
            target_id=target_id, overview_mode=overview_mode, persist=True, persist_async=persist_async,
        )
        return result

    def set_active_target(self, target_id: str, *, persist: bool = True) -> MultiPlanViewState:
        result, _ = self._apply_plan_view(
            target_id=target_id, overview_mode=None, persist=persist, persist_async=False, force_publish=True,
        )
        return result

    def set_overview_mode(self, mode: str, *, persist: bool = True) -> Settings:
        _, saved = self._apply_plan_view(
            target_id=None, overview_mode=mode, persist=persist, persist_async=False,
        )
        return saved

    def _bump_revision_locked(self) -> int:
        self._revision += 1
        return self._revision

    def assign_legacy_history(
        self, region: str, revision: int, *, target_id: str | None = None
    ) -> None:
        assign_legacy_history_for_monitor(
            self.storage,
            self._config_lock,
            self._lock,
            self._slots,
            region=region,
            revision=revision,
            target_id=target_id,
            resolve_slot_locked=self._resolve_slot_locked,
            get_state_revision=lambda: self._state.revision,
            bump_revision=self._bump_revision_locked,
            trends_fn=trends_for_snapshot,
            wake_event=self._wake,
            sync_states_locked=self._sync_states_locked,
        )
        self._publish()

    def _resolve_slot_locked(self, target_id: str | None) -> AccountSlot | None:
        if target_id:
            account_id, _ = split_target_id(target_id)
            if account_id in self._slots:
                return self._slots[account_id]
        if self._state.account_id and self._state.account_id in self._slots:
            return self._slots[self._state.account_id]
        return next(iter(self._slots.values()), None)

    def _wake_or_defer_refresh(self, mark_fn: Callable[[], bool]) -> None:
        with self._lock:
            if self._stop.is_set():
                return
            if not self._hydrated.is_set() and not self._slots:
                self._pending_refresh = True
                self._wake.set()
                return
            if mark_fn():
                self._pending = True
                self._wake.set()

    def request_refresh(self, target_id: str | None = None) -> None:
        self._wake_or_defer_refresh(
            lambda: mark_slots_pending(self._slots, target_id, force_refresh=True)
        )

    def refresh_if_due(self) -> None:
        """Recheck wall-clock deadlines after OS sleep/wake."""
        self._wake_or_defer_refresh(
            lambda: mark_due_slots_for_wake(
                self._slots, self.clock(), self._settings.refresh_minutes * 60
            )
        )

    def update_configuration(
        self, settings: Settings, credentials: Credentials | None, *, query: bool = False
    ) -> tuple[int, int]:
        """Apply single-account config and return ``(revision, last_attempt_id)``."""
        with self._config_lock:
            self._settings_saver.cancel()
            with self._lock:
                self._config_mutated = True
                self._accounts_mutated = True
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
                    old_settings = self._settings
                    prev_attempt, next_rev = self._state.attempt_id, self._revision + 1

            if source_changed:
                built_slots = build_single_account_slots(
                    self.storage,
                    settings,
                    credentials,
                    next_rev=next_rev,
                    prev_attempt=prev_attempt,
                    trends_fn=trends_for_snapshot,
                    query=query,
                )
                with self._lock:
                    self._revision += 1
                    rev = self._revision
                    finalize_single_account_slots(built_slots, rev, query=query)
                    explicit_target = (
                        settings.active_target_id
                        if settings.active_target_id != old_settings.active_target_id
                        else None
                    )
                    merged_settings, kept_target, _ = merge_concurrent_view_settings(
                        settings, self._settings, old_settings, built_slots,
                        explicit_active_target=explicit_target,
                    )
                    self._settings = merged_settings
                    self._slots = built_slots
                    self._requested_active_target_id = (
                        kept_target if kept_target is not None else merged_settings.active_target_id
                    )
                    self._prune_source_alerts_locked()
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
            self._settings_saver.cancel()
            with self._lock:
                self._config_mutated = True
                self._accounts_mutated = True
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

            extra_save: Settings | None = None
            with self._lock:
                self._revision += 1
                rev = self._revision
                self._slots = reconcile_saved_slots(
                    self._slots, prepared, new_settings, rev, query_account_id
                )
                merged_settings, kept_target, need_extra_save = merge_concurrent_view_settings(
                    new_settings, self._settings, old_settings, self._slots,
                    explicit_active_target=active_target_id,
                )
                if kept_target is not None:
                    next_active = kept_target
                if need_extra_save:
                    extra_save = merged_settings
                self._settings = merged_settings
                self._requested_active_target_id = next_active
                self._settings_saver.cancel()
                self._prune_source_alerts_locked()
                self._sync_states_locked()
                if self._pending or self._has_stale_clients_locked():
                    self._wake.set()
                receipt = (
                    (rev, self._slots[query_account_id].attempt_id)
                    if query_account_id and query_account_id in self._slots
                    else (self._state.revision, self._state.attempt_id)
                )
            if extra_save is not None:
                self.storage.save_settings(extra_save)

        self._publish()
        return receipt

    def test_plan_account(
        self, account: PlanAccountConfig, credentials: Credentials | None
    ) -> list[UsageSnapshot]:
        """Run a one-off live query against ``account`` without mutating monitor state."""
        with self._lock:
            base_settings = self._settings
        return run_test_plan_account(
            self.storage, self.client_factory, base_settings, account, credentials,
        )

    def update_preferences(
        self,
        settings: Settings | None = None,
        *,
        refresh_minutes: int | None = None,
        alert: AlertSettings | None = None,
        persist: bool = True,
    ) -> None:
        with self._config_lock:
            self._settings_saver.cancel()
            with self._lock:
                self._config_mutated = True
                base = settings if settings is not None else self._settings
                merged = replace(
                    self._settings,
                    refresh_minutes=refresh_minutes if refresh_minutes is not None else base.refresh_minutes,
                    alert=alert if alert is not None else base.alert,
                )
                self._apply_preferences_locked(merged)
            if persist:
                self.storage.save_settings(merged)
        self._publish()

    def _apply_preferences_locked(self, settings: Settings) -> None:
        interval_changed = settings.refresh_minutes != self._settings.refresh_minutes
        self._settings = settings
        if apply_preferences_to_slots(
            self._slots,
            settings,
            interval_changed=interval_changed,
            now_dt=self.clock(),
            now_mono=time.monotonic(),
        ):
            self._wake.set()
        self._sync_states_locked()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        self._wake.set()
        try:
            self._flush_pending_settings_save()
        finally:
            # A failed final flush arms a retry timer; cancel it so no save
            # attempt outlives the monitor (and cannot race a replacement).
            self._settings_saver.cancel()
        with self._config_lock:
            self._stop.set()
            self._wake.set()
            with self._lock:
                thread = self._thread
                pool = self._pool
                self._pool = None
                if thread is None or not thread.is_alive():
                    self._thread = None
                    self._in_flight = False
                    self._pending = False
                    self._next_run = None
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
        if thread is not None and thread is not threading.current_thread() and thread.is_alive():
            thread.join(timeout=timeout)
            with self._lock:
                if self._thread is thread and not thread.is_alive():
                    self._thread = None
                    self._in_flight = False
                    self._pending = False
                    self._next_run = None

    def _has_stale_clients_locked(self) -> bool:
        return has_stale_clients(self._clients, self._slots)

    def _retire_clients_locked(
        self, keep_keys: set[ClientKey] | None = None
    ) -> list[Any]:
        in_flight_keys = {job.client_key for job in self._active_futures.values()}
        return retire_clients(
            self._clients,
            keep_keys,
            in_flight_keys=in_flight_keys,
            retired_clients=self._retired_clients,
        )

    def _pop_drainable_retired_clients_locked(self) -> list[Any]:
        remaining, to_close = pop_drainable_retired_clients(
            self._retired_clients, self._active_futures
        )
        self._retired_clients = remaining
        return to_close

    def _register_active_future(self, future: Any, job: PollJob) -> None:
        with self._lock:
            self._active_futures[future] = job

    def _on_future_harvested(self, future: Any) -> None:
        harvest_future_and_drain_clients(self, future)

    def _on_future_done(self, future: Any, wake_ev: threading.Event) -> None:
        self._on_future_harvested(future)
        wake_ev.set()

    def _ensure_pool(self, stop_ev: threading.Event | None = None) -> ThreadPoolExecutor | None:
        ev = stop_ev or self._stop
        with self._lock:
            if ev.is_set():
                return None
            if self._pool is None:
                self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="quota-poll")
            return self._pool

    def _hydrate_startup(
        self,
        stop_event: threading.Event,
        wake_event: threading.Event,
        startup_settings: Settings,
    ) -> None:
        hydrate_monitor_startup(
            self, stop_event, wake_event, startup_settings,
            hydrate_fn=hydrate_startup_slots,
            merge_fn=merge_hydrated_slots,
            trends_fn=trends_for_snapshot,
        )

    def _run(
        self,
        stop_event: threading.Event | None = None,
        wake_event: threading.Event | None = None,
        startup_settings: Settings | None = None,
    ) -> None:
        stop_ev, wake_ev = stop_event or self._stop, wake_event or self._wake
        try:
            self._hydrate_startup(stop_ev, wake_ev, startup_settings or self._settings)
            self._run_loop(stop_ev, wake_ev)
        finally:
            cleanup_monitor_run(self, stop_ev)

    def _commit_snapshot(
        self, revision: int, temporary: Any, path: Any, *, account_id: str | None = None
    ) -> bool:
        return commit_monitor_snapshot(self, revision, temporary, path, account_id=account_id)

    def _execute_job(
        self, job: PollJob, stop_event: threading.Event | None = None
    ) -> tuple[Any, ...]:
        return execute_monitor_job(self, job, trends_for_snapshot, stop_event=stop_event)

    def _apply_outcomes(self, outcomes: Sequence[tuple[Any, ...]]) -> list[AlertEvent]:
        now_dt, now_mono = self.clock(), time.monotonic()
        with self._lock:
            events = apply_slot_outcomes(
                self._slots,
                outcomes,
                settings=self._settings,
                revision=self._revision,
                now_dt=now_dt,
                now_mono=now_mono,
                source_alerts=self._source_alerts,
            )
            self._sync_states_locked()
            if self._pending:
                self._wake.set()
        return events

    def _finish_outcomes(self, outcomes: Sequence[tuple[Any, ...]], stop_event: threading.Event) -> None:
        deliver_poll_outcomes(self, outcomes, stop_event)

    def _run_loop(
        self,
        stop_event: threading.Event | None = None,
        wake_event: threading.Event | None = None,
    ) -> None:
        run_monitor_poll_loop(self, stop_event or self._stop, wake_event or self._wake)

    def _publish(self) -> None:
        publish_monitor_state(self)
