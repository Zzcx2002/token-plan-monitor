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

from ..providers import create_client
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
    run_due_poll_jobs,
    run_test_plan_account,
)
from .plan_monitor_helper import (
    AccountSlot,
    PollJob,
    account_client_key,
    account_is_configured,
    apply_preferences_to_slots,
    build_multi_view_state,
    cleanup_stopped_slots,
    collect_due_jobs,
    execute_poll_job,
    has_stale_clients,
    mark_slots_pending,
    retire_clients,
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
        self._clients: dict[tuple[str, str, str, Credentials | None], Any] = {}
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

    def start(self) -> None:
        with self._config_lock:
            with self._lock:
                if self._thread is not None and self._thread.is_alive() and not self._stop.is_set():
                    return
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
                self._slots, self._revision = {}, 0
                self._sync_states_locked()
                self._thread = threading.Thread(
                    target=self._run,
                    args=(stop_event, wake_event, settings),
                    name="quota-monitor",
                    daemon=True,
                )
                self._thread.start()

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
                next_settings, next_requested, changed = resolve_plan_view_change(
                    self._settings, self._slots, self._active_target_id, self._requested_active_target_id,
                    target_id=target_id, overview_mode=overview_mode, hydrated=self._hydrated.is_set(), revision=self._revision,
                )
                if not changed and not force_publish:
                    return self._multi_state, self._settings
                self._requested_active_target_id = next_requested
                self._settings = next_settings
                self._config_mutated = True
                self._sync_states_locked()
                result, saved = self._multi_state, self._settings
            if changed:
                self._settings_saver.schedule(self._flush_pending_settings_save)
        else:
            with self._config_lock:
                if persist:
                    self._settings_saver.cancel()
                with self._lock:
                    next_settings, next_requested, changed = resolve_plan_view_change(
                        self._settings, self._slots, self._active_target_id, self._requested_active_target_id,
                        target_id=target_id, overview_mode=overview_mode, hydrated=self._hydrated.is_set(),
                    )
                    if not changed and not force_publish:
                        return self._multi_state, self._settings
                    self._requested_active_target_id = next_requested
                    self._settings = next_settings
                    self._config_mutated = True
                    self._sync_states_locked()
                    result, saved = self._multi_state, self._settings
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

    def request_refresh(self, target_id: str | None = None) -> None:
        with self._lock:
            if self._stop.is_set():
                return
            if not self._hydrated.is_set() and not self._slots:
                self._pending_refresh = True
                self._wake.set()
                return
            if mark_slots_pending(self._slots, target_id):
                self._pending = True
                self._wake.set()

    def refresh_if_due(self) -> None:
        """Recheck wall-clock deadlines after OS sleep/wake."""
        with self._lock:
            if self._stop.is_set():
                return
            if not self._hydrated.is_set() and not self._slots:
                self._pending_refresh = True
                self._wake.set()
                return
            if mark_due_slots_for_wake(
                self._slots, self.clock(), self._settings.refresh_minutes * 60
            ):
                self._pending = True
                self._wake.set()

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
                    prev_attempt, next_rev = self._state.attempt_id, self._revision + 1

            if source_changed:
                built_slots = build_single_account_slots(
                    self.storage,
                    settings,
                    credentials,
                    next_rev=next_rev,
                    prev_attempt=prev_attempt,
                    trends_fn=trends_for_snapshot,
                )
                with self._lock:
                    self._revision += 1
                    rev = self._revision
                    finalize_single_account_slots(built_slots, rev)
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

    def update_preferences(self, settings: Settings) -> None:
        with self._config_lock:
            self._settings_saver.cancel()
            with self._lock:
                self._config_mutated = True
                self._apply_preferences_locked(
                    replace(self._settings, refresh_minutes=settings.refresh_minutes, alert=settings.alert)
                )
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
        self._flush_pending_settings_save()
        with self._config_lock:
            self._stop.set()
            self._wake.set()
            with self._lock:
                thread = self._thread
                pool = self._pool
                self._pool = None
            if pool is not None:
                pool.shutdown(wait=False, cancel_futures=True)
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=timeout)
            with self._lock:
                if self._thread is thread and (thread is None or not thread.is_alive()):
                    self._thread = None
                    self._in_flight = False
                    self._pending = False
                    self._next_run = None

    def _has_stale_clients_locked(self) -> bool:
        return has_stale_clients(self._clients, self._slots)

    def _retire_clients_locked(
        self, keep_keys: set[tuple[str, str, str, Credentials | None]] | None = None
    ) -> None:
        retire_clients(self._clients, keep_keys)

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
        if stop_event.is_set():
            return
        try:
            settings, slots = hydrate_startup_slots(
                self.storage, trends_for_snapshot, settings=startup_settings
            )
        except Exception:
            logger.exception("Async startup hydration failed")
            with self._lock:
                if not stop_event.is_set() and self._thread is threading.current_thread():
                    self._hydrated.set()
            return
        hydrated = False
        with self._config_lock:
            with self._lock:
                if stop_event.is_set() or self._thread is not threading.current_thread():
                    return
                if not self._accounts_mutated:
                    self._revision = max(1, self._revision + 1)
                    merged_settings, merged_slots = merge_hydrated_slots(
                        slots, settings, self._settings,
                        config_mutated=self._config_mutated,
                        revision=self._revision,
                        pending_refresh=self._pending_refresh,
                    )
                    self._settings = merged_settings
                    self._slots = merged_slots
                    self._requested_active_target_id = merged_settings.active_target_id
                    self._pending_refresh = False
                    self._sync_states_locked()
                    if self._pending:
                        wake_event.set()
                    hydrated = True
                elif self._pending_refresh and mark_slots_pending(self._slots):
                    self._pending_refresh = False
                    self._sync_states_locked()
                    wake_event.set()
                self._hydrated.set()
        if hydrated and not stop_event.is_set():
            self._publish()

    def _run(
        self,
        stop_event: threading.Event | None = None,
        wake_event: threading.Event | None = None,
        startup_settings: Settings | None = None,
    ) -> None:
        stop_ev = stop_event or self._stop
        wake_ev = wake_event or self._wake
        try:
            self._hydrate_startup(stop_ev, wake_ev, startup_settings or self._settings)
            self._run_loop(stop_ev, wake_ev)
        finally:
            need_publish = False
            pool = None
            with self._lock:
                if self._thread is threading.current_thread():
                    self._retire_clients_locked()
                    pool = self._pool
                    self._pool = None
                    self._thread = None
                    need_publish = cleanup_stopped_slots(self._slots, stop_ev.is_set())
                    self._sync_states_locked()
            if pool is not None:
                pool.shutdown(wait=False, cancel_futures=True)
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

    def _execute_job(
        self, job: PollJob, stop_event: threading.Event | None = None
    ) -> tuple[Any, ...]:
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
            stop_event=stop_event,
        )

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
        if stop_event.is_set():
            return
        events = self._apply_outcomes(outcomes)
        if stop_event.is_set():
            return
        self._publish()
        notifier = self.notifier
        if notifier is None:
            return
        for event in events:
            if stop_event.is_set():
                break
            try:
                notifier(event)
            except Exception:
                logger.exception("Alert notifier failed")

    def _run_loop(
        self,
        stop_event: threading.Event | None = None,
        wake_event: threading.Event | None = None,
    ) -> None:
        stop_ev = stop_event or self._stop
        wake_ev = wake_event or self._wake
        while not stop_ev.is_set():
            timeout: float | None = None
            with self._lock:
                if self._next_run is not None:
                    timeout = max(0.0, self._next_run - time.monotonic())
            wake_ev.wait(timeout)
            wake_ev.clear()
            if stop_ev.is_set():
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

            run_due_poll_jobs(
                due_jobs, stop_ev, self._execute_job, self._finish_outcomes, self._ensure_pool,
            )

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
