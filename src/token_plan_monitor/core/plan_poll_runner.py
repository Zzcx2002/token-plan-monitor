"""Non-blocking poll submission, outcome harvesting, and retired-client lifecycle helpers."""

from __future__ import annotations

import inspect
import logging
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from functools import partial
from typing import Any

from ..providers.registry import get_provider, query_client_plans
from .agent_log_common import MtimeDirCache
from .atomic_io import atomic_replace
from .models import (
    ConfigurationError,
    Credentials,
    QueryError,
    Settings,
    UsageSnapshot,
    is_keyless_auth_mode,
)
from .orca_discovery import OrcaDiscoveryCache
from .plan_monitor_helper import (
    PollJob,
    account_client_key,
    account_settings_for,
    cleanup_stopped_slots,
    close_client_safely,
    collect_due_jobs,
    execute_poll_job,
    mark_slots_pending,
)
from .plan_profiles import PlanAccountConfig
from .storage import Storage

logger = logging.getLogger(__name__)


def bind_client_factory(
    client_factory: Callable[..., Any],
    *,
    orca_discovery: OrcaDiscoveryCache | None = None,
    dir_cache: MtimeDirCache | None = None,
) -> Callable[..., Any]:
    """Bind optional shared caches onto ``client_factory`` when its signature accepts them."""
    if orca_discovery is None and dir_cache is None:
        return client_factory
    try:
        params = inspect.signature(client_factory).parameters
    except (TypeError, ValueError):
        return client_factory
    has_varkw = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
    extra: dict[str, Any] = {}
    if orca_discovery is not None and (has_varkw or "orca_discovery" in params):
        extra["orca_discovery"] = orca_discovery
    if dir_cache is not None and (has_varkw or "dir_cache" in params):
        extra["dir_cache"] = dir_cache
    return partial(client_factory, **extra) if extra else client_factory


def run_test_plan_account(
    storage: Storage,
    client_factory: Callable[..., Any],
    base_settings: Settings,
    account: PlanAccountConfig,
    credentials: Credentials | None,
) -> list[UsageSnapshot]:
    """Run a one-off live query against ``account`` without mutating monitor state."""
    spec = get_provider(account.provider)
    resolved_creds = credentials
    if not is_keyless_auth_mode(spec.auth_mode) and resolved_creds is None:
        resolved_creds = storage.load_credentials(account.provider, account_id=account.account_id)
        if resolved_creds is None:
            raise ConfigurationError("请先填写账号凭据")
    client = client_factory(account_settings_for(account, base_settings), resolved_creds)
    try:
        return query_client_plans(client, plan_scope=account.plan_scope)
    finally:
        close_client_safely(client, "test quota client")


def submit_due_poll_jobs(
    due_jobs: Sequence[Any],
    stop_ev: threading.Event,
    wake_ev: threading.Event,
    execute_job: Callable[[Any, threading.Event], tuple[Any, ...]],
    ensure_pool: Callable[[threading.Event], Any],
    *,
    on_submit: Callable[[Any, Any], None] | None = None,
    on_done: Callable[[Any], None] | None = None,
    pending_futures: dict[Any, Any] | None = None,
) -> dict[Any, Any]:
    """Submit due poll jobs to the thread pool without blocking the monitor loop."""
    pool = ensure_pool(stop_ev)
    if pool is None:
        return {}
    submitted: dict[Any, Any] = {}
    for job in due_jobs:
        try:
            future = pool.submit(execute_job, job, stop_ev)
        except RuntimeError:
            if stop_ev.is_set():
                break
            raise
        if pending_futures is not None:
            pending_futures[future] = job
        if on_submit is not None:
            on_submit(future, job)
        submitted[future] = job
        if on_done is not None:
            future.add_done_callback(on_done)
        else:
            future.add_done_callback(lambda _: wake_ev.set())
    return submitted


def harvest_completed_poll_futures(
    pending_futures: dict[Any, Any],
    *,
    on_harvest: Callable[[Any], None] | None = None,
) -> list[tuple[Any, ...]]:
    """Collect results from completed poll futures without blocking."""
    outcomes: list[tuple[Any, ...]] = []
    for future in [f for f in list(pending_futures) if f.done()]:
        job = pending_futures.pop(future)
        if on_harvest is not None:
            on_harvest(future)
        if future.cancelled():
            outcomes.append((job, None, QueryError("刷新已取消"), None, {}, ()))
            continue
        try:
            outcomes.append(future.result())
        except Exception:
            logger.exception("Poll job future failed unexpectedly")
            outcomes.append((job, None, QueryError("刷新失败，请稍后重试"), None, {}, ()))
    return outcomes


def pop_drainable_retired_clients(
    retired_clients: list[tuple[Any, Any]],
    active_futures: Mapping[Any, PollJob],
) -> tuple[list[tuple[Any, Any]], list[Any]]:
    """Split ``retired_clients`` into still-in-flight entries and drainable clients."""
    if not retired_clients:
        return retired_clients, []
    in_flight_keys = {job.client_key for job in active_futures.values()}
    to_close: list[Any] = []
    remaining: list[tuple[Any, Any]] = []
    for key, client in retired_clients:
        if key in in_flight_keys:
            remaining.append((key, client))
        else:
            to_close.append(client)
    return remaining, to_close


def harvest_future_and_drain_clients(monitor: Any, future: Any) -> None:
    """Remove ``future`` from active futures and close any newly drainable retired clients."""
    with monitor._lock:
        monitor._active_futures.pop(future, None)
        to_close = monitor._pop_drainable_retired_clients_locked()
    for client in to_close:
        close_client_safely(client)


def commit_monitor_snapshot(
    monitor: Any,
    revision: int,
    temporary: Any,
    path: Any,
    *,
    account_id: str | None = None,
) -> bool:
    """Atomically replace ``path`` with ``temporary`` if ``revision`` is still current."""
    with monitor._revision_lock:
        if account_id is not None:
            if monitor._slot_revisions.get(account_id) != revision:
                return False
        elif monitor._committed_revision != revision:
            return False
        atomic_replace(temporary, path, retries=3)
    return True


def execute_monitor_job(
    monitor: Any,
    job: PollJob,
    trends_fn: Callable[..., Any],
    stop_event: threading.Event | None = None,
) -> tuple[Any, ...]:
    """Execute one ``PollJob`` against ``monitor.client_factory`` and persist its snapshot."""
    return execute_poll_job(
        job,
        client_factory=monitor.client_factory,
        lock=monitor._lock,
        slots=monitor._slots,
        clients=monitor._clients,
        storage=monitor.storage,
        commit_fn=partial(
            monitor._commit_snapshot, job.slot_revision, account_id=job.account.account_id
        ),
        trends_fn=trends_fn,
        stop_event=stop_event,
    )


def deliver_poll_outcomes(
    monitor: Any,
    outcomes: Sequence[tuple[Any, ...]],
    stop_event: threading.Event,
) -> None:
    """Apply poll outcomes, publish updated view state, and dispatch alert notifications."""
    if stop_event.is_set():
        return
    events = monitor._apply_outcomes(outcomes)
    if stop_event.is_set():
        return
    monitor._publish()
    notifier = monitor.notifier
    if notifier is None:
        return
    for event in events:
        if stop_event.is_set():
            break
        try:
            notifier(event)
        except Exception:
            logger.exception("Alert notifier failed")


def run_monitor_poll_loop(
    monitor: Any,
    stop_ev: threading.Event,
    wake_ev: threading.Event,
) -> None:
    """Non-blocking monitor poll loop: harvest completed futures, retire stale clients, submit due jobs."""
    pending_futures: dict[Any, PollJob] = {}
    while not stop_ev.is_set():
        wake_ev.clear()
        try:
            harvested = harvest_completed_poll_futures(
                pending_futures, on_harvest=monitor._on_future_harvested
            )
            if harvested:
                monitor._finish_outcomes(harvested, stop_ev)
        except Exception:
            logger.exception("Unhandled error harvesting poll outcomes")

        if stop_ev.is_set():
            return

        to_close: list[Any] = []
        due_jobs: list[PollJob] = []
        with monitor._lock:
            active_keys = {
                account_client_key(slot.account, slot.credentials, slot.slot_revision)
                for slot in monitor._slots.values()
                if slot.configured
            }
            to_close.extend(monitor._retire_clients_locked(active_keys))
            to_close.extend(monitor._pop_drainable_retired_clients_locked())
            due_jobs = collect_due_jobs(
                monitor._slots,
                monitor._clients,
                monitor._settings,
                time.monotonic(),
                in_flight_keys={job.client_key for job in pending_futures.values()},
            )
            if due_jobs:
                monitor._sync_states_locked()
        for client in to_close:
            close_client_safely(client)

        if due_jobs:
            monitor._publish()
            try:
                submit_due_poll_jobs(
                    due_jobs,
                    stop_ev,
                    wake_ev,
                    monitor._execute_job,
                    monitor._ensure_pool,
                    on_submit=monitor._register_active_future,
                    on_done=lambda fut: monitor._on_future_done(fut, wake_ev),
                    pending_futures=pending_futures,
                )
            except Exception:
                logger.exception("Unhandled error submitting poll jobs")
                submitted_job_ids = {id(job) for job in pending_futures.values()}
                with monitor._lock:
                    for job in due_jobs:
                        if id(job) in submitted_job_ids:
                            continue
                        slot = monitor._slots.get(job.account.account_id)
                        if slot is not None and slot.slot_revision == job.slot_revision:
                            slot.in_flight = False
                            slot.items = [replace(item, is_refreshing=False) for item in slot.items]
                    monitor._sync_states_locked()
                monitor._publish()

        if stop_ev.is_set():
            return
        if wake_ev.is_set() or any(fut.done() for fut in pending_futures):
            continue

        timeout: float | None = None
        with monitor._lock:
            if monitor._next_run is not None:
                timeout = max(0.0, monitor._next_run - time.monotonic())
        wake_ev.wait(timeout)


def cleanup_monitor_run(monitor: Any, stop_ev: threading.Event) -> None:
    """Drain retired clients, shut down the poll pool, and publish final slot state."""
    need_publish = False
    pool = None
    to_close: list[Any] = []
    with monitor._lock:
        if monitor._thread is threading.current_thread():
            to_close.extend(monitor._retire_clients_locked())
            to_close.extend(monitor._pop_drainable_retired_clients_locked())
            pool = monitor._pool
            monitor._pool = None
            monitor._thread = None
            need_publish = cleanup_stopped_slots(monitor._slots, stop_ev.is_set())
            monitor._sync_states_locked()
    for client in to_close:
        close_client_safely(client)
    if pool is not None:
        pool.shutdown(wait=False, cancel_futures=True)
    if need_publish:
        monitor._publish()


def publish_monitor_state(monitor: Any) -> None:
    """Publish current single- and multi-plan states to registered listeners."""
    with monitor._publish_lock:
        multi_listener = monitor.on_multi_state
        state_listener = monitor.on_state
        if multi_listener is None and state_listener is None:
            return
        with monitor._lock:
            state, multi_state = monitor._state, monitor._multi_state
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


def hydrate_monitor_startup(
    monitor: Any,
    stop_event: threading.Event,
    wake_event: threading.Event,
    startup_settings: Settings,
    *,
    hydrate_fn: Callable[..., tuple[Settings, dict[str, Any]]],
    merge_fn: Callable[..., tuple[Settings, dict[str, Any]]],
    trends_fn: Callable[..., Any],
) -> None:
    """Load persisted settings/snapshots on startup and merge into monitor state if unmutated."""
    if stop_event.is_set():
        return
    try:
        settings, slots = hydrate_fn(monitor.storage, trends_fn, settings=startup_settings)
    except Exception:
        logger.exception("Async startup hydration failed")
        with monitor._lock:
            if not stop_event.is_set() and monitor._thread is threading.current_thread():
                monitor._hydrated.set()
        return
    hydrated = False
    if stop_event.is_set():
        return
    with monitor._config_lock:
        with monitor._lock:
            if stop_event.is_set() or monitor._thread is not threading.current_thread():
                return
            if not monitor._accounts_mutated:
                monitor._revision = max(1, monitor._revision + 1)
                merged_settings, merged_slots = merge_fn(
                    slots,
                    settings,
                    monitor._settings,
                    config_mutated=monitor._config_mutated,
                    revision=monitor._revision,
                    pending_refresh=monitor._pending_refresh,
                )
                monitor._settings = merged_settings
                monitor._slots = merged_slots
                monitor._requested_active_target_id = merged_settings.active_target_id
                monitor._pending_refresh = False
                monitor._prune_source_alerts_locked()
                monitor._sync_states_locked()
                if monitor._pending:
                    wake_event.set()
                hydrated = True
            elif monitor._pending_refresh and mark_slots_pending(monitor._slots):
                monitor._pending_refresh = False
                monitor._sync_states_locked()
                wake_event.set()
            monitor._hydrated.set()
    if hydrated and not stop_event.is_set():
        monitor._publish()
