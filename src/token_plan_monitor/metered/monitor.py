"""Background monitor orchestrating Track A control-plane pollers, Track B local proxy,
and passive local agent log reader into a unified ``MeteredViewState``.
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from ..core.models import (
    CacheError,
    ConfigurationError,
    Credentials,
    QueryError,
)
from ..core.storage import Storage
from .alerts import MeteredAlertEvent
from .clients import create_metered_client
from .log_reader import (
    MeteredLogReader,
)
from .models import (
    METERED_RETENTION_DAYS,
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
    compute_monitor_wait_timeout,
    compute_poll_delay_seconds,
    get_or_create_proxy_token,
    poll_and_persist_local_logs,
)
from .pricing import ModelPriceRule
from .providers import get_metered_provider
from .proxy import MeteredLocalProxy
from .reconciler import CN_BILLING_PROVIDERS, CN_BILLING_TZ, deduplicate_events
from .state_builder import (
    compute_account_poll_start,
    poll_account_client,
    resolve_account_secrets,
    run_incremental_rebuild,
)
from .state_builder import merge_official_bills as _merge_official_bills
from .storage import event_rank

logger = logging.getLogger(__name__)

TRANSIENT_ERROR_CATEGORIES = frozenset(("network", "rate_limit", "provider", "transient_provider"))


class MeteredMonitor:
    """Thread-safe coordinator for pay-as-you-go API accounts, local proxy, and log reader."""

    LOG_POLL_ACTIVE_SECONDS = 1.0
    LOG_POLL_IDLE_SECONDS = 2.5
    LOG_POLL_SECONDS = 1.0
    LIVE_BOOST_HOLD_SECONDS = 30.0
    LIVE_RATE_DECAY_SECONDS = 60.0
    EVENT_COALESCE_SECONDS = 0.25

    def __init__(
        self,
        storage: Storage,
        *,
        on_state: Callable[[MeteredViewState], None] | None = None,
        on_alert: Callable[[MeteredAlertEvent], None] | None = None,
        client_factory: Callable[..., Any] = create_metered_client,
        clock: Callable[[], datetime] | None = None,
        log_reader: MeteredLogReader | None = None,
    ) -> None:
        self.storage = storage
        self.on_state = on_state
        self.on_alert = on_alert
        self.client_factory = client_factory
        self.clock = clock or (lambda: datetime.now(UTC))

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
        self._events: tuple[MeteredLedgerEvent, ...] = ()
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
        self._dirty_reconcile = False
        self._dirty_deadline: float | None = None
        self._live_boost_external = False
        self._live_boost_gen = 0
        self._last_live_event_mono: float = -1e9
        self._revision = 0
        self._mutation_gen = 0

        self._armed_alerts: dict[tuple[str, str], str] = {}
        self._spike_cooldowns: dict[str, datetime] = {}

        self._log_reader = log_reader or MeteredLogReader(pricing_overrides=self._get_pricing_overrides, cursor_path=self.storage.metered_dir / "log_cursors.json")
        self._proxy_token: str | None = None
        self._proxy = MeteredLocalProxy(
            on_event=self._handle_live_event,
            on_events_batch=self._handle_live_events_batch,
            pricing_overrides=self._get_pricing_overrides,
            clock=self.clock,
            respect_env_proxy=self._prefs.proxy_respect_env_proxy,
        )
        self._proxy_error: str | None = None
        self._state = MeteredViewState()

    def _get_pricing_overrides(self) -> tuple[ModelPriceRule, ...]:
        with self._lock:
            return self._pricing_overrides

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._wake.clear()
            self._prefs = self.storage.load_metered_preferences()
            self._pricing_overrides = self.storage.load_pricing_overrides()
            now_dt = self.clock()
            try:
                self.storage.prune_expired_metered_events(now_dt)
            except (CacheError, OSError) as exc:
                logger.warning("Could not prune expired metered events: %s", exc)
            since = now_dt - timedelta(days=METERED_RETENTION_DAYS)
            try:
                self._events = deduplicate_events(self.storage.load_metered_events(since=since))
            except CacheError as exc:
                logger.warning("Could not read metered events cache: %s", exc.message)
                self._events = ()
            self._pending_events.clear()
            self._has_rank_upgrade = False
            self._known_event_ids = {e.event_id for e in self._events}
            self._known_ranks = {e.event_id: event_rank(e) for e in self._events}
            self._mutation_gen += 1

            for acct in self._prefs.accounts:
                try:
                    bills, bal = self.storage.load_official_bills(acct.account_id)
                except CacheError as exc:
                    logger.warning("Could not read official bills cache for %s: %s", acct.account_id, exc.message)
                    bills, bal = [], None
                self._bills[acct.account_id] = bills
                if bal is not None:
                    self._balances[acct.account_id] = bal
                if acct.enabled:
                    self._pending_accounts.add(acct.account_id)

            prefs = self._prefs

        self._sync_proxy(prefs)

        self._rebuild_state(evaluate_alerts=False)
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._run,
                    name="metered-monitor",
                    daemon=True,
                )
                self._thread.start()
            self._wake.set()
        self._publish()

    def stop(self, timeout: float = 2.5) -> None:
        self._stop.set()
        self._wake.set()
        self._proxy.stop()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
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
        with self._lock:
            if self._state.live_tokens_per_min <= 0 or self._dirty_reconcile:
                return
            live_now, _ = compute_live_rate_and_decay_wait(
                self._events, self.clock(), self.LIVE_RATE_DECAY_SECONDS
            )
            if live_now == self._state.live_tokens_per_min:
                return
        self._rebuild_state(evaluate_alerts=False)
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
    ) -> None:
        with self._lock:
            old_by_id = {a.account_id: a for a in self._prefs.accounts}
            old_ids = set(old_by_id)
            new_ids = {a.account_id for a in prefs.accounts}
            removed_ids = old_ids - new_ids
            for removed in removed_ids:
                for store in (
                    self._balances, self._bills, self._bills_truncated,
                    self._errors, self._consecutive_errors, self._last_sync,
                    self._next_poll, self._spike_cooldowns,
                ):
                    store.pop(removed, None)
                self._pending_accounts.discard(removed)
                self._refreshing_accounts.discard(removed)
                for key in [k for k in self._armed_alerts if k[0] == removed]:
                    self._armed_alerts.pop(key, None)
            if removed_ids:
                self._events = tuple(e for e in self._events if e.account_id not in removed_ids)
                self._known_event_ids = {e.event_id for e in self._events}
                self._known_ranks = {e.event_id: event_rank(e) for e in self._events}

            self._prefs = prefs
            self._mutation_gen += 1
            if pricing_overrides is not None:
                self._pricing_overrides = pricing_overrides
            for acct in prefs.accounts:
                prev_acct = old_by_id.get(acct.account_id)
                config_changed = prev_acct is not None and (
                    prev_acct.provider != acct.provider
                    or prev_acct.base_url != acct.base_url
                    or prev_acct.region != acct.region
                    or prev_acct.reuse_plan_credentials != acct.reuse_plan_credentials
                    or prev_acct.enabled != acct.enabled
                )
                if acct.enabled and (
                    acct.account_id not in self._last_sync
                    or config_changed
                    or force_refresh
                ):
                    self._pending_accounts.add(acct.account_id)
                    self._next_poll.pop(acct.account_id, None)

        self._sync_proxy(prefs)

        self._rebuild_state(evaluate_alerts=False)
        with self._lock:
            self._wake.set()
        self._publish()

    def test_account(
        self,
        config: MeteredAccountConfig,
        *,
        api_key: str | None = None,
        credentials: Credentials | None = None,
    ) -> str:
        resolved_key, resolved_creds = self._resolve_secrets(
            config, override_key=api_key, override_creds=credentials
        )
        client = self.client_factory(
            config,
            api_key=resolved_key,
            credentials=resolved_creds,
            clock=self.clock,
        )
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
            if not self._proxy_token:
                self._proxy_token = get_or_create_proxy_token(self.storage)
            return self._proxy_token

    def _sync_proxy(self, _prefs: MeteredPreferences | None = None) -> None:
        with self._proxy_sync_lock:
            with self._lock:
                prefs = self._prefs
            secrets_map, needs_proxy_token = collect_proxy_secrets(self.storage, prefs)
            proxy_token = self.get_proxy_token() if (prefs.proxy.enabled and needs_proxy_token) else None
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
            while not self._stop.is_set():
                timeout = self._next_wait_timeout()
                self._wake.wait(timeout)
                self._wake.clear()
                if self._stop.is_set():
                    return

                try:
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

    def _next_wait_timeout(self) -> float:
        with self._lock:
            return compute_monitor_wait_timeout(
                pending_accounts=bool(self._pending_accounts),
                dirty_reconcile=self._dirty_reconcile,
                dirty_deadline=self._dirty_deadline,
                log_enabled=self._prefs.log_reader.enabled,
                next_log_poll=self._next_log_poll,
                live_tokens_per_min=self._state.live_tokens_per_min,
                events=self._events,
                now_dt=self.clock(),
                decay_window_seconds=self.LIVE_RATE_DECAY_SECONDS,
                accounts=self._prefs.accounts,
                next_poll=self._next_poll,
                now_mono=time.monotonic(),
            )

    def _poll_due_accounts(self) -> None:
        with self._lock:
            now_mono = time.monotonic()
            due_ids = set(self._pending_accounts)
            for acct in self._prefs.accounts:
                if acct.enabled and now_mono >= self._next_poll.get(acct.account_id, 0.0):
                    due_ids.add(acct.account_id)
            self._pending_accounts.clear()
            accounts_to_poll = [a for a in self._prefs.accounts if a.enabled and a.account_id in due_ids]

        if not accounts_to_poll:
            return

        for acct in accounts_to_poll:
            if self._stop.is_set():
                return
            self._poll_one_account(acct)

    def _poll_one_account(self, acct: MeteredAccountConfig) -> None:
        spec = get_metered_provider(acct.provider)
        now_dt = self.clock()
        billing_tz = CN_BILLING_TZ if acct.provider in CN_BILLING_PROVIDERS else None
        billing_today = (now_dt.astimezone(billing_tz) if billing_tz else now_dt.astimezone()).date()
        with self._lock:
            is_manual_full = acct.account_id in self._full_bill_refresh_accounts
            self._full_bill_refresh_accounts.discard(acct.account_id)
            has_cached_bills = bool(self._bills.get(acct.account_id))
            last_sync_dt = self._last_sync.get(acct.account_id)
            existing_dates = {b.date for b in self._bills.get(acct.account_id, ())}
        start_d = compute_account_poll_start(
            billing_today=billing_today,
            is_manual_full=is_manual_full,
            last_sync_dt=last_sync_dt,
            has_cached_bills=has_cached_bills,
            existing_dates=existing_dates,
            billing_tz=billing_tz,
        )

        with self._lock:
            self._refreshing_accounts.add(acct.account_id)

        balance: MeteredBalance | None = None
        bills: list[OfficialDailyBill] | None = None
        truncated = False
        err_msg: str | None = None
        err_cat: str | None = None

        try:
            try:
                api_key, creds = self._resolve_secrets(acct)
                if spec.auth_kind == "ak_sk" and creds is None:
                    raise ConfigurationError("AK/SK 未配置")
                if spec.auth_kind == "api_key" and not api_key:
                    raise ConfigurationError("API Key 未配置")
                balance, bills, truncated, err_msg, err_cat = poll_account_client(
                    acct=acct,
                    spec=spec,
                    api_key=api_key,
                    creds=creds,
                    client_factory=self.client_factory,
                    clock=self.clock,
                    start_d=start_d,
                    billing_today=billing_today,
                )
            except QueryError as exc:
                err_msg, err_cat = exc.message, exc.category
            except Exception as exc:
                logger.exception("Unexpected error preparing metered client %s", acct.account_id)
                err_msg, err_cat = str(exc) or "未知错误", "provider"

            cutoff_d = billing_today - timedelta(days=METERED_RETENTION_DAYS)
            with self._lock:
                if err_msg is None:
                    self._consecutive_errors.pop(acct.account_id, None)
                    delay_s = float(acct.refresh_minutes * 60)
                    self._errors.pop(acct.account_id, None)
                    self._last_sync[acct.account_id] = now_dt
                else:
                    delay_s = compute_poll_delay_seconds(
                        err_cat=err_cat,
                        consecutive_errors=self._consecutive_errors,
                        account_id=acct.account_id,
                        refresh_minutes=acct.refresh_minutes,
                        transient_categories=TRANSIENT_ERROR_CATEGORIES,
                    )
                    self._errors[acct.account_id] = (err_msg, err_cat)
                self._next_poll[acct.account_id] = time.monotonic() + delay_s

                if balance is not None:
                    self._balances[acct.account_id] = balance
                if bills is not None:
                    self._bills[acct.account_id] = _merge_official_bills(
                        self._bills.get(acct.account_id, ()),
                        bills,
                        start_d,
                        billing_today,
                        cutoff_d,
                    )
                    self._bills_truncated[acct.account_id] = truncated
                saved_bills = (
                    self._bills.get(acct.account_id, [])
                    if (balance is not None or bills is not None)
                    else None
                )
                saved_bal = self._balances.get(acct.account_id)
                self._mutation_gen += 1

            if saved_bills is not None:
                try:
                    self.storage.save_official_bills(acct.account_id, saved_bills, balance=saved_bal)
                except Exception:
                    logger.exception("Failed saving official bills cache for %s", acct.account_id)
        finally:
            with self._lock:
                self._refreshing_accounts.discard(acct.account_id)

        alerts = self._rebuild_state(evaluate_alerts=True)
        self._publish()
        self._emit_alerts(alerts)

    def _poll_local_logs(self) -> None:
        with self._lock:
            cfg = self._prefs.log_reader
            now_mono = time.monotonic()
            if not cfg.enabled or now_mono < self._next_log_poll:
                return
            boost_gen = self._live_boost_gen

        def _on_rank_upgrade() -> None:
            self._has_rank_upgrade = True

        def _on_mutation(applied: list[MeteredLedgerEvent]) -> None:
            self._mutation_gen += 1
            live_cutoff = self.clock() - timedelta(seconds=self.LIVE_BOOST_HOLD_SECONDS)
            if any(ev.timestamp >= live_cutoff for ev in applied):
                self._last_live_event_mono = time.monotonic()

        unseen = poll_and_persist_local_logs(
            log_reader=self._log_reader,
            cfg=cfg,
            storage=self.storage,
            lock=self._lock,
            known_ranks=self._known_ranks,
            known_event_ids=self._known_event_ids,
            pending_events=self._pending_events,
            on_rank_upgrade=_on_rank_upgrade,
            on_mutation=_on_mutation,
        )
        with self._lock:
            if self._live_boost_gen == boost_gen:
                done_mono = time.monotonic()
                self._next_log_poll = done_mono + self._live_log_poll_interval_locked(done_mono)
        if unseen:
            alerts = self._rebuild_state(evaluate_alerts=True)
            self._publish()
            self._emit_alerts(alerts)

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
            "pending_events": list(self._pending_events), "has_rank_upgrade": self._has_rank_upgrade,
            "bills_by_id": {k: list(v) for k, v in self._bills.items()},
            "balances_by_id": dict(self._balances), "errors_by_id": dict(self._errors),
            "last_sync_by_id": dict(self._last_sync), "truncated_by_id": dict(self._bills_truncated),
            "armed_alerts": dict(self._armed_alerts), "spike_cooldowns": dict(self._spike_cooldowns),
            "proxy_running": self._proxy.is_running, "proxy_port": self._proxy.port,
            "proxy_error": self._proxy_error,
            "is_refreshing": bool(self._pending_accounts or self._refreshing_accounts),
            "next_rev": self._revision + 1,
        }

    def _apply_rebuilt_state_locked(
        self,
        deduped: tuple[MeteredLedgerEvent, ...],
        new_state: MeteredViewState,
        next_armed: dict[tuple[str, str], str],
        next_cd: dict[str, datetime],
        next_rev: int,
        dropped: tuple[MeteredLedgerEvent, ...],
    ) -> None:
        self._events = deduped
        self._pending_events.clear()
        self._has_rank_upgrade = False
        for ev in dropped:
            self._known_event_ids.discard(ev.event_id)
            self._known_ranks.pop(ev.event_id, None)
        self._revision = next_rev
        self._state = new_state
        self._armed_alerts = next_armed
        self._spike_cooldowns = next_cd

    def _run_rebuild(self, snap: dict[str, Any], *, evaluate_alerts: bool):
        deduped, new_state, alerts, next_armed, next_cd, dropped = run_incremental_rebuild(now_dt=self.clock(), snap=snap, evaluate_alerts=evaluate_alerts)
        self._rebuild_tls.dropped = dropped
        return deduped, new_state, alerts, next_armed, next_cd

    def _rebuild_state(self, *, evaluate_alerts: bool) -> list[MeteredAlertEvent]:
        for _attempt in range(4):
            with self._lock:
                snap = self._snapshot_rebuild_inputs_locked()
            self._rebuild_tls.dropped = ()
            deduped, new_state, alerts, next_armed, next_cd = self._run_rebuild(snap, evaluate_alerts=evaluate_alerts)
            with self._lock:
                if self._mutation_gen == snap["gen"]:
                    self._apply_rebuilt_state_locked(deduped, new_state, next_armed, next_cd, snap["next_rev"], getattr(self._rebuild_tls, "dropped", ()))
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
