"""Background monitor orchestrating Track A control-plane pollers, Track B local proxy,
and passive local agent log reader into a unified ``MeteredViewState``.
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from ..core.agent_log_common import MtimeDirCache
from ..core.models import Credentials
from ..core.orca_discovery import OrcaDiscoveryCache
from ..core.storage import Storage
from . import polling
from .alerts import MeteredAlertEvent
from .clients import create_metered_client
from .log_reader import MeteredLogReader
from .models import (
    DailyCostBucket,
    MeteredAccountConfig,
    MeteredBalance,
    MeteredLedgerEvent,
    MeteredPreferences,
    MeteredViewState,
    OfficialDailyBill,
)
from .monitor_log_poll import (
    collect_proxy_secrets,
    compute_live_rate_and_decay_wait,
    get_or_create_proxy_token,
    load_account_bills_and_balances,
    load_initial_metered_cache,
    mark_changed_accounts_pending,
    prune_removed_accounts_from_stores,
    rebuild_known_event_maps,
)
from .pricing import ModelPriceRule
from .proxy import MeteredLocalProxy
from .reconcile_cache import ReconcileCache
from .reconciler import deduplicate_events
from .state_builder import (
    client_accepts_respect_env_proxy,
    resolve_account_secrets,
    run_incremental_rebuild,
)
from .storage import event_rank
from .token_stats import build_token_island_summary

logger = logging.getLogger(__name__)


class MeteredMonitor:
    """Thread-safe coordinator for pay-as-you-go API accounts, local proxy, and log reader."""

    LOG_POLL_ACTIVE_SECONDS = 1.0
    LOG_POLL_IDLE_SECONDS = 3.5
    LOG_POLL_SECONDS = 1.0
    LIVE_BOOST_HOLD_SECONDS = 30.0
    LIVE_RATE_DECAY_SECONDS = 60.0
    # Live proxy/log events reconcile at most once per second: each rebuild
    # re-runs every account's reconciliation, so bursting events into 250ms
    # batches burned CPU without any UI-visible difference (C1a debounce).
    EVENT_COALESCE_SECONDS = 1.0

    def __init__(
        self, storage: Storage, *, on_state: Callable[[MeteredViewState], None] | None = None,
        on_alert: Callable[[MeteredAlertEvent], None] | None = None,
        client_factory: Callable[..., Any] = create_metered_client,
        clock: Callable[[], datetime] | None = None,
        log_reader: MeteredLogReader | None = None, dir_cache: MtimeDirCache | None = None,
        orca_discovery: OrcaDiscoveryCache | None = None,
        session_started_at: datetime | None = None,
    ) -> None:
        self.storage = storage
        self.on_state = on_state
        self.on_alert = on_alert
        self.client_factory = client_factory
        self.clock = clock or (lambda: datetime.now(UTC))
        self._session_started_at: datetime | None = session_started_at

        self._lock = threading.RLock()
        self._publish_lock = threading.RLock()
        self._proxy_sync_lock = threading.RLock()
        self._rebuild_tls = threading.local()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

        self._prefs = MeteredPreferences()
        self._pricing_overrides: tuple[ModelPriceRule, ...] = ()
        self._balances: dict[str, MeteredBalance | None] = {}
        self._bills: dict[str, list[OfficialDailyBill]] = {}
        self._bills_truncated: dict[str, bool] = {}
        self._events: Sequence[MeteredLedgerEvent] = ()
        self._events_by_account: dict[str, tuple[MeteredLedgerEvent, ...]] = {}
        self._pending_events: list[MeteredLedgerEvent] = []
        self._has_rank_upgrade = False
        self._known_event_ids: set[str] = set()
        self._known_ranks: dict[str, tuple[int, int, int]] = {}
        self._errors: dict[str, tuple[str | None, str | None]] = {}
        self._consecutive_errors: dict[str, int] = {}
        self._last_sync: dict[str, datetime] = {}
        self._next_poll: dict[str, float] = {}
        self._pending_accounts: set[str] = set()
        self._full_bill_refresh_accounts: set[str] = set()
        self._refreshing_accounts: set[str] = set()
        self._next_log_poll: float = 0.0
        self._next_maintenance_at: float = 0.0
        self._next_decay_at: float = 0.0
        self._dirty_reconcile = False
        self._dirty_deadline: float | None = None
        self._prefs_dirty = False
        self._pending_hydrate = False
        self._prefs_overridden = False
        self._overrides_overridden = False
        self._hydrated_invalidated: set[str] = set()
        self._live_boost_external = False
        self._live_boost_gen = 0
        self._last_live_event_mono: float = -1e9
        self._revision = 0
        self._mutation_gen = 0

        self._armed_alerts: dict[tuple[str, str], str] = {}
        self._spike_cooldowns: dict[str, datetime] = {}
        self._prior_bucket_cache: dict[str, tuple[tuple[Any, ...], tuple[DailyCostBucket, ...]]] = {}
        self._reconcile_cache = ReconcileCache()

        self._log_reader = log_reader or MeteredLogReader(
            pricing_overrides=self._get_pricing_overrides,
            cursor_path=self.storage.metered_dir / "log_cursors.json",
            dir_cache=dir_cache,
            orca_discovery=orca_discovery,
            local_proxy_ports=self._get_local_proxy_ports,
        )
        self._proxy_token: str | None = None
        self._proxy = MeteredLocalProxy(
            on_event=self._handle_live_event, on_events_batch=self._handle_live_events_batch,
            pricing_overrides=self._get_pricing_overrides, clock=self.clock,
            respect_env_proxy=self._prefs.proxy_respect_env_proxy,
            # Queue-full events spill to disk here and replay on next proxy
            # start, instead of being dropped outright (A7).
            spool_dir=self.storage.metered_dir / "proxy_spool",
        )
        self._proxy_error: str | None = None
        self._state = MeteredViewState()

    def _get_pricing_overrides(self) -> tuple[ModelPriceRule, ...]:
        with self._lock:
            return self._pricing_overrides

    def _get_local_proxy_ports(self) -> tuple[int, ...]:
        with self._lock:
            ports = {self._prefs.proxy.port}
            if self._proxy.is_running and self._proxy.port:
                ports.add(self._proxy.port)
            return tuple(sorted(p for p in ports if isinstance(p, int) and p > 0))

    def _hydrate_initial_state(self) -> None:
        loaded_prefs, loaded_overrides, loaded_events = load_initial_metered_cache(self.storage, self.clock())
        with self._lock:
            if not self._prefs_overridden:
                self._prefs = loaded_prefs
            if not self._overrides_overridden:
                self._pricing_overrides = loaded_overrides
            prefs = self._prefs
            self._prior_bucket_cache.clear()
            if self._hydrated_invalidated:
                loaded_events = tuple(
                    e for e in loaded_events if e.account_id not in self._hydrated_invalidated
                )
            if self._pending_events:
                self._events = deduplicate_events((*loaded_events, *self._pending_events))
                self._pending_events.clear()
            else:
                self._events = loaded_events
            self._has_rank_upgrade = False
            self._events_by_account = self._group_events_by_account(self._events)
            self._known_event_ids, self._known_ranks = rebuild_known_event_maps(self._events, ())
            self._mutation_gen += 1

        bills_loaded, bals_loaded = load_account_bills_and_balances(self.storage, prefs.accounts)
        with self._lock:
            for acct in self._prefs.accounts:
                if acct.account_id in self._hydrated_invalidated:
                    continue
                if acct.account_id in bills_loaded and acct.account_id not in self._bills:
                    self._bills[acct.account_id] = bills_loaded[acct.account_id]
                if acct.account_id in bals_loaded and acct.account_id not in self._balances:
                    self._balances[acct.account_id] = bals_loaded[acct.account_id]
                if acct.enabled:
                    self._pending_accounts.add(acct.account_id)
            prefs = self._prefs

        self._sync_proxy(prefs)
        self._rebuild_state(evaluate_alerts=False)

    def start(self, *, async_hydrate: bool = False) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._wake.clear()
            self._prefs_overridden = False
            self._overrides_overridden = False
            self._hydrated_invalidated.clear()
            self._prefs_dirty = False
            self._pending_hydrate = bool(async_hydrate)
            if async_hydrate:
                self._thread = threading.Thread(target=self._run, name="metered-monitor", daemon=True)
                self._thread.start()
                self._wake.set()
                return

        self._hydrate_initial_state()
        with self._lock:
            if self._stop.is_set():
                return
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="metered-monitor", daemon=True)
                self._thread.start()
            self._wake.set()
        self._publish()

    @staticmethod
    def _group_events_by_account(
        events: Sequence[MeteredLedgerEvent],
    ) -> dict[str, tuple[MeteredLedgerEvent, ...]]:
        grouped: dict[str, list[MeteredLedgerEvent]] = {}
        for ev in events:
            grouped.setdefault(ev.account_id, []).append(ev)
        return {aid: tuple(evs) for aid, evs in grouped.items()}

    def set_session_started_at(self, session_started_at: datetime | None) -> None:
        with self._lock:
            self._session_started_at = session_started_at

    def _flush_log_cursors_sync(self) -> None:
        reader = getattr(self, "_log_reader", None)
        if reader is None:
            return
        try:
            close_fn = getattr(reader, "close", None)
            if callable(close_fn):
                close_fn()
                return
            commit_fn = getattr(reader, "commit_cursors", None)
            if callable(commit_fn):
                try:
                    commit_fn(force=True)
                except TypeError:
                    commit_fn()
        except Exception:
            logger.exception("Failed flushing log reader cursors on shutdown")

    def stop(self, timeout: float = 2.5) -> None:
        self._stop.set()
        self._wake.set()
        self._proxy.stop()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        self._flush_log_cursors_sync()
        with self._lock:
            if self._thread is not None and not self._thread.is_alive():
                self._thread = None

    def get_state(self) -> MeteredViewState:
        with self._lock:
            return self._state

    def set_live_boost(self, active: bool) -> None:
        """Hint whether local agents are actively working to tighten log polling."""
        with self._lock:
            flag = bool(active)
            if flag == self._live_boost_external:
                return
            self._live_boost_external = flag
            if flag:
                self._live_boost_gen += 1
                self._next_log_poll = 0.0
                self._wake.set()

    def _live_log_poll_interval_locked(self, now_mono: float) -> float:
        if self._live_boost_external or (now_mono - self._last_live_event_mono) < self.LIVE_BOOST_HOLD_SECONDS:
            return self.LOG_POLL_ACTIVE_SECONDS
        return self.LOG_POLL_IDLE_SECONDS

    def _decay_live_rate_if_needed(self) -> None:
        now_mono = time.monotonic()
        with self._lock:
            if self._state.live_tokens_per_min <= 0 or self._dirty_reconcile:
                return
            if now_mono < self._next_decay_at:
                return
            base_state = self._state
            base_rev = self._revision
            events_snap = self._events
            sess_start = self._session_started_at
        now_dt = self.clock()
        live_now, _ = compute_live_rate_and_decay_wait(
            events_snap, now_dt, self.LIVE_RATE_DECAY_SECONDS
        )
        if live_now == base_state.live_tokens_per_min:
            return
        updated_state = replace(
            base_state,
            revision=base_rev + 1,
            live_tokens_per_min=live_now,
        )
        island = build_token_island_summary(
            updated_state,
            now=now_dt,
            session_started_at=sess_start,
        )
        with self._lock:
            if self._revision != base_rev or self._dirty_reconcile or self._state is not base_state:
                return
            self._revision = base_rev + 1
            self._state = replace(updated_state, revision=self._revision, island_summary=island)
            self._next_decay_at = now_mono + 1.0 if live_now > 0 else 0.0
        self._publish()

    def request_refresh(self, account_id: str | None = None) -> None:
        with self._lock:
            if self._stop.is_set():
                return
            if account_id is not None:
                self._pending_accounts.add(account_id)
                self._full_bill_refresh_accounts.add(account_id)
            else:
                for acct in self._prefs.accounts:
                    if acct.enabled:
                        self._pending_accounts.add(acct.account_id)
                        self._full_bill_refresh_accounts.add(acct.account_id)
            self._wake.set()

    def refresh_if_due(self) -> None:
        with self._lock:
            now_mono = time.monotonic()
            for acct in self._prefs.accounts:
                if not acct.enabled:
                    continue
                due_at = self._next_poll.get(acct.account_id, 0.0)
                if now_mono >= due_at:
                    self._pending_accounts.add(acct.account_id)
            if self._pending_accounts:
                self._wake.set()

    def update_preferences(
        self,
        prefs: MeteredPreferences,
        *,
        pricing_overrides: tuple[ModelPriceRule, ...] | None = None,
        force_refresh: bool = False,
        sync: bool = False,
    ) -> None:
        save_prefs = getattr(self.storage, "save_metered_preferences", None)
        if callable(save_prefs):
            save_prefs(prefs)
        with self._lock:
            old_by_id = {a.account_id: a for a in self._prefs.accounts}
            old_ids = set(old_by_id)
            new_ids = {a.account_id for a in prefs.accounts}
            removed_ids = old_ids - new_ids
            if removed_ids:
                self._hydrated_invalidated.update(removed_ids)
                self._reconcile_cache.drop_accounts(removed_ids)
                prune_removed_accounts_from_stores(
                    removed_ids,
                    stores=(
                        self._balances, self._bills, self._bills_truncated, self._errors,
                        self._consecutive_errors, self._last_sync, self._next_poll, self._spike_cooldowns,
                    ),
                    pending_accounts=self._pending_accounts, refreshing_accounts=self._refreshing_accounts,
                    armed_alerts=self._armed_alerts,
                )
                self._events = tuple(e for e in self._events if e.account_id not in removed_ids)
                for rid in removed_ids:
                    self._events_by_account.pop(rid, None)
                self._pending_events = [e for e in self._pending_events if e.account_id not in removed_ids]
                self._known_event_ids, self._known_ranks = rebuild_known_event_maps(
                    self._events, self._pending_events,
                )

            self._prior_bucket_cache.clear()
            self._prefs = prefs
            self._prefs_overridden = True
            self._mutation_gen += 1
            if pricing_overrides is not None:
                self._pricing_overrides = pricing_overrides
                self._overrides_overridden = True
            changed_ids = mark_changed_accounts_pending(
                prefs.accounts, old_by_id, last_sync=self._last_sync,
                pending_accounts=self._pending_accounts, next_poll=self._next_poll,
                force_refresh=force_refresh,
                bills=self._bills, bills_truncated=self._bills_truncated,
                balances=self._balances, consecutive_errors=self._consecutive_errors,
            )
            if changed_ids:
                self._hydrated_invalidated.update(changed_ids)

            thread_alive = self._thread is not None and self._thread.is_alive()
            if thread_alive and not sync:
                self._prefs_dirty = True
                self._wake.set()
                return
            self._prefs_dirty = False

        self._sync_proxy(prefs)

        self._rebuild_state(evaluate_alerts=False)
        with self._lock:
            self._wake.set()
        self._publish()

    def test_account(
        self, config: MeteredAccountConfig, *, api_key: str | None = None, credentials: Credentials | None = None,
    ) -> str:
        resolved_key, resolved_creds = self._resolve_secrets(config, override_key=api_key, override_creds=credentials)
        factory_kwargs: dict[str, Any] = {"api_key": resolved_key, "credentials": resolved_creds, "clock": self.clock}
        if client_accepts_respect_env_proxy(self.client_factory):
            with self._lock:
                factory_kwargs["respect_env_proxy"] = self._prefs.proxy_respect_env_proxy
        client = self.client_factory(config, **factory_kwargs)
        try:
            return client.test_connection()
        finally:
            close = getattr(client, "close", None)
            if callable(close):
                close()

    def _resolve_secrets(
        self,
        config: MeteredAccountConfig,
        *,
        override_key: str | None = None,
        override_creds: Credentials | None = None,
    ) -> tuple[str | None, Credentials | None]:
        return resolve_account_secrets(
            self.storage,
            config,
            override_key=override_key,
            override_creds=override_creds,
        )

    def get_proxy_token(self) -> str | None:
        with self._proxy_sync_lock:
            with self._lock:
                tok = self._proxy_token
            if not tok:
                tok = get_or_create_proxy_token(self.storage)
                with self._lock:
                    self._proxy_token = tok
            return tok

    def _sync_proxy(self, _prefs: MeteredPreferences | None = None) -> None:
        with self._proxy_sync_lock:
            with self._lock:
                prefs = self._prefs
            secrets_map, needs_proxy_token = collect_proxy_secrets(self.storage, prefs)
            cached_token = self.get_proxy_token() if prefs.proxy.enabled else None
            if not prefs.proxy.enabled:
                with self._lock:
                    self._proxy_token = None
            proxy_token = cached_token if (prefs.proxy.enabled and needs_proxy_token) else None
            self._proxy.set_proxy_token(proxy_token)
            self._proxy.set_respect_env_proxy(prefs.proxy_respect_env_proxy)
            self._proxy.update_routes(prefs.accounts, secrets_map)
            proxy_error: str | None = None
            if prefs.proxy.enabled:
                try:
                    self._proxy.start(prefs.proxy)
                except OSError as exc:
                    proxy_error = f"本地代理启动失败（端口 {prefs.proxy.port} 可能被占用）：{exc}"
                    logger.warning(proxy_error)
            else:
                self._proxy.stop()
            with self._lock:
                self._proxy_error = proxy_error

    def _handle_live_event(self, event: MeteredLedgerEvent) -> None:
        self._handle_live_events_batch((event,))

    def _handle_live_events_batch(self, events: Sequence[MeteredLedgerEvent]) -> None:
        if not events:
            return
        try:
            self.storage.append_metered_events_batch(events)
        except Exception:
            logger.exception("Failed persisting metered events")
            raise
        with self._lock:
            new_items_added = False
            for event in events:
                rank = event_rank(event)
                prev_rank = self._known_ranks.get(event.event_id)
                if prev_rank is None or rank > prev_rank:
                    if prev_rank is not None:
                        self._has_rank_upgrade = True
                    self._known_event_ids.add(event.event_id)
                    self._known_ranks[event.event_id] = rank
                    self._pending_events.append(event)
                    self._mutation_gen += 1
                    new_items_added = True
            if new_items_added:
                self._last_live_event_mono = time.monotonic()
            self._dirty_reconcile = True
            if self._dirty_deadline is None:
                self._dirty_deadline = time.monotonic() + self.EVENT_COALESCE_SECONDS
            self._wake.set()

    def _run(self) -> None:
        try:
            with self._lock:
                need_hydrate = self._pending_hydrate
                self._pending_hydrate = False
            if need_hydrate and not self._stop.is_set():
                try:
                    self._hydrate_initial_state()
                    if not self._stop.is_set():
                        self._publish()
                except Exception:
                    logger.exception("Metered monitor async hydration failed")

            while not self._stop.is_set():
                timeout = self._next_wait_timeout()
                self._wake.wait(timeout)
                self._wake.clear()
                if self._stop.is_set():
                    return

                try:
                    with self._lock:
                        prefs_dirty = self._prefs_dirty
                        if prefs_dirty:
                            self._prefs_dirty = False
                            prefs_snap = self._prefs
                    if prefs_dirty:
                        self._sync_proxy(prefs_snap)
                        self._rebuild_state(evaluate_alerts=False)
                        self._publish()
                    self._poll_due_accounts()
                    self._poll_local_logs()
                    self._flush_dirty_reconcile()
                    self._decay_live_rate_if_needed()
                    now_mono = time.monotonic()
                    if now_mono >= self._next_maintenance_at:
                        self._next_maintenance_at = now_mono + 300.0
                        self.storage.maintain_metered_events(self.clock())
                except Exception:
                    logger.exception("Metered monitor loop iteration failed")
                    self._stop.wait(0.5)
        finally:
            self._proxy.stop()
            self._flush_log_cursors_sync()

    # Polling workers live in polling.py (split for the 700-line cap); these
    # thin wrappers preserve the method names the tests and _run() call.
    def _next_wait_timeout(self) -> float:
        return polling.next_wait_timeout(self)

    def _poll_due_accounts(self) -> None:
        polling.poll_due_accounts(self)

    def _poll_one_account(self, acct: MeteredAccountConfig) -> None:
        polling.poll_one_account(self, acct)

    def _poll_local_logs(self) -> None:
        polling.poll_local_logs(self)

    def _flush_dirty_reconcile(self) -> None:
        with self._lock:
            if not self._dirty_reconcile:
                return
            if self._dirty_deadline is not None and time.monotonic() < self._dirty_deadline:
                return
            self._dirty_reconcile = False
            self._dirty_deadline = None
        alerts = self._rebuild_state(evaluate_alerts=True)
        self._publish()
        self._emit_alerts(alerts)

    def _snapshot_rebuild_inputs_locked(self) -> dict[str, Any]:
        return {
            "gen": self._mutation_gen, "prefs": self._prefs, "events": self._events,
            "events_by_account": dict(self._events_by_account),
            "pending_events": list(self._pending_events), "has_rank_upgrade": self._has_rank_upgrade,
            "bills_by_id": {k: list(v) for k, v in self._bills.items()},
            "balances_by_id": dict(self._balances), "errors_by_id": dict(self._errors),
            "last_sync_by_id": dict(self._last_sync), "truncated_by_id": dict(self._bills_truncated),
            "armed_alerts": dict(self._armed_alerts), "spike_cooldowns": dict(self._spike_cooldowns),
            "proxy_running": self._proxy.is_running, "proxy_port": self._proxy.port,
            "proxy_error": self._proxy_error,
            "proxy_token": self._proxy_token if self._prefs.proxy.enabled else None,
            "prior_bucket_cache": dict(self._prior_bucket_cache),
            "is_refreshing": bool(self._pending_accounts or self._refreshing_accounts), "next_rev": self._revision + 1,
        }

    def _apply_rebuilt_state_locked(
        self, deduped: tuple[MeteredLedgerEvent, ...], new_state: MeteredViewState,
        next_armed: dict[tuple[str, str], str], next_cd: dict[str, datetime],
        next_rev: int, dropped: tuple[MeteredLedgerEvent, ...],
        next_prior_cache: dict[str, tuple[tuple[Any, ...], tuple[DailyCostBucket, ...]]],
    ) -> None:
        self._events, self._has_rank_upgrade = deduped, False
        next_by_acct = getattr(self._rebuild_tls, "next_events_by_account", None)
        if next_by_acct is not None:
            self._events_by_account = next_by_acct
        self._pending_events.clear()
        for ev in dropped:
            self._known_event_ids.discard(ev.event_id)
            self._known_ranks.pop(ev.event_id, None)
        self._revision, self._state = next_rev, new_state
        self._armed_alerts, self._spike_cooldowns, self._prior_bucket_cache = next_armed, next_cd, next_prior_cache

    def _run_rebuild(self, snap: dict[str, Any], *, evaluate_alerts: bool):
        deduped, new_state, alerts, next_armed, next_cd, dropped, next_prior_cache = run_incremental_rebuild(
            now_dt=self.clock(), snap=snap, evaluate_alerts=evaluate_alerts,
            reconcile_cache=self._reconcile_cache,
            prior_bucket_cache=snap.get("prior_bucket_cache"),
            session_started_at=self._session_started_at,
        )
        self._rebuild_tls.dropped, self._rebuild_tls.next_prior_cache = dropped, next_prior_cache
        self._rebuild_tls.next_events_by_account = snap.get("next_events_by_account")
        return deduped, new_state, alerts, next_armed, next_cd

    def _rebuild_state(self, *, evaluate_alerts: bool) -> list[MeteredAlertEvent]:
        for _attempt in range(4):
            with self._lock:
                snap = self._snapshot_rebuild_inputs_locked()
            self._rebuild_tls.dropped, self._rebuild_tls.next_prior_cache = (), {}
            deduped, new_state, alerts, next_armed, next_cd = self._run_rebuild(snap, evaluate_alerts=evaluate_alerts)
            with self._lock:
                if self._mutation_gen == snap["gen"]:
                    self._apply_rebuilt_state_locked(
                        deduped, new_state, next_armed, next_cd, snap["next_rev"],
                        getattr(self._rebuild_tls, "dropped", ()), getattr(self._rebuild_tls, "next_prior_cache", {}),
                    )
                    return alerts
        with self._lock:
            self._dirty_reconcile = True
            self._dirty_deadline = time.monotonic()
        self._wake.set()
        return []

    def _publish(self) -> None:
        with self._publish_lock:
            state = self.get_state()
            listener = self.on_state
            if listener is not None:
                try:
                    listener(state)
                except Exception:
                    logger.exception("Metered state listener failed")

    def _emit_alerts(self, alerts: list[MeteredAlertEvent]) -> None:
        listener = self.on_alert
        if not alerts or listener is None:
            return
        for event in alerts:
            try:
                listener(event)
            except Exception:
                logger.exception("Failed delivering metered alert")
