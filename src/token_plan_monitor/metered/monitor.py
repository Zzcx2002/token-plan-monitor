"""Background monitor orchestrating Track A control-plane pollers, Track B local proxy,
and passive local agent log reader into a unified ``MeteredViewState``.
"""
from __future__ import annotations

import logging
import secrets
import threading
import time
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, timedelta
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
from .pricing import ModelPriceRule
from .providers import get_metered_provider
from .proxy import MeteredLocalProxy
from .reconciler import CN_BILLING_PROVIDERS, CN_BILLING_TZ, deduplicate_events
from .state_builder import merge_official_bills as _merge_official_bills
from .state_builder import poll_account_client, resolve_account_secrets, run_incremental_rebuild
from .storage import event_rank

logger = logging.getLogger(__name__)

TRANSIENT_ERROR_CATEGORIES = frozenset(("network", "rate_limit", "provider", "transient_provider"))


class MeteredMonitor:
    """Thread-safe coordinator for pay-as-you-go API accounts, local proxy, and log reader."""

    LOG_POLL_SECONDS = 3.0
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
                self._balances.pop(removed, None)
                self._bills.pop(removed, None)
                self._bills_truncated.pop(removed, None)
                self._errors.pop(removed, None)
                self._consecutive_errors.pop(removed, None)
                self._last_sync.pop(removed, None)
                self._next_poll.pop(removed, None)
                self._pending_accounts.discard(removed)
                self._refreshing_accounts.discard(removed)
                self._spike_cooldowns.pop(removed, None)
                for key in [k for k in self._armed_alerts if k[0] == removed]:
                    self._armed_alerts.pop(key, None)
            if removed_ids:
                self._events = [e for e in self._events if e.account_id not in removed_ids]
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
            if self._proxy_token:
                return self._proxy_token
            try:
                existing = self.storage.load_metered_proxy_token()
            except ConfigurationError:
                return None
            if existing:
                self._proxy_token = existing
                return existing
            token = f"tpm_local_{secrets.token_hex(16)}"
            try:
                self.storage.save_metered_proxy_token(token)
            except ConfigurationError:
                return None
            self._proxy_token = token
            return token

    def _sync_proxy(self, _prefs: MeteredPreferences | None = None) -> None:
        with self._proxy_sync_lock:
            with self._lock:
                prefs = self._prefs
            secrets_map: dict[str, str | None] = {}
            needs_proxy_token = any(
                acct.enabled and (acct.proxy_inject_key or not acct.allow_unauthenticated_passthrough)
                for acct in prefs.accounts
            )
            for acct in prefs.accounts:
                if acct.enabled and acct.proxy_inject_key:
                    try:
                        secrets_map[acct.account_id] = self.storage.load_metered_secret(acct.account_id, "api_key")
                    except ConfigurationError:
                        secrets_map[acct.account_id] = None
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
            now_mono = time.monotonic()
            candidates: list[float] = []
            if self._pending_accounts:
                return 0.0
            if self._dirty_reconcile and self._dirty_deadline is not None:
                candidates.append(max(0.0, self._dirty_deadline - now_mono))
            if self._prefs.log_reader.enabled:
                candidates.append(max(0.0, self._next_log_poll - now_mono))
            for acct in self._prefs.accounts:
                if acct.enabled:
                    candidates.append(max(0.0, self._next_poll.get(acct.account_id, now_mono + 60.0) - now_mono))
            return min(candidates) if candidates else 5.0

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
        month_start = date(billing_today.year, billing_today.month, 1)
        with self._lock:
            is_manual_full = acct.account_id in self._full_bill_refresh_accounts
            self._full_bill_refresh_accounts.discard(acct.account_id)
            has_cached_bills = bool(self._bills.get(acct.account_id))
            last_sync_dt = self._last_sync.get(acct.account_id)
            existing_dates = {b.date for b in self._bills.get(acct.account_id, ())}
        if is_manual_full or last_sync_dt is None or not has_cached_bills:
            start_d = month_start
            if billing_today.day <= 3:
                yesterday_str = (billing_today - timedelta(days=1)).isoformat()
                prev_month_end_str = (month_start - timedelta(days=1)).isoformat()
                if yesterday_str not in existing_dates or prev_month_end_str not in existing_dates:
                    start_d = billing_today - timedelta(days=7)
        else:
            last_sync_date = (
                last_sync_dt.astimezone(billing_tz) if billing_tz else last_sync_dt.astimezone()
            ).date()
            start_d = max(
                month_start,
                min(billing_today - timedelta(days=2), last_sync_date - timedelta(days=1)),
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
                    if err_cat in TRANSIENT_ERROR_CATEGORIES:
                        failures = self._consecutive_errors.get(acct.account_id, 0) + 1
                        self._consecutive_errors[acct.account_id] = failures
                        delay_s = float(min(acct.refresh_minutes * 60, 15 * (2 ** min(failures - 1, 5))))
                    else:
                        self._consecutive_errors.pop(acct.account_id, None)
                        delay_s = float(acct.refresh_minutes * 60)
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
            if not cfg.enabled or time.monotonic() < self._next_log_poll:
                return
            self._next_log_poll = time.monotonic() + self.LOG_POLL_SECONDS

        cursor_snap = self._log_reader.snapshot_cursors()
        try:
            new_events = self._log_reader.poll(cfg, commit=False)
        except TypeError as exc:
            if "commit" not in str(exc):
                raise
            new_events = self._log_reader.poll(cfg)
        if not new_events:
            self._log_reader.commit_cursors()
            return

        deduped_batch: dict[str, MeteredLedgerEvent] = {}
        for ev in new_events:
            prev_ev = deduped_batch.get(ev.event_id)
            if prev_ev is None or event_rank(ev) > event_rank(prev_ev):
                deduped_batch[ev.event_id] = ev

        with self._lock:
            unseen: list[MeteredLedgerEvent] = []
            for ev in deduped_batch.values():
                rank = event_rank(ev)
                prev_rank = self._known_ranks.get(ev.event_id)
                if prev_rank is None or rank > prev_rank:
                    unseen.append(ev)
        if not unseen:
            self._log_reader.commit_cursors()
            return
        try:
            self.storage.append_metered_events_batch(unseen)
        except Exception:
            logger.exception("Failed persisting log-reader events batch")
            self._log_reader.restore_cursors(cursor_snap)
            return
        self._log_reader.commit_cursors()
        with self._lock:
            for ev in unseen:
                rank = event_rank(ev)
                prev_rank = self._known_ranks.get(ev.event_id)
                if prev_rank is None or rank > prev_rank:
                    self._known_ranks[ev.event_id] = rank
                    if ev.event_id in self._known_event_ids:
                        self._has_rank_upgrade = True
                    self._pending_events.append(ev)
                    self._known_event_ids.add(ev.event_id)
            self._mutation_gen += 1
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
            "gen": self._mutation_gen,
            "prefs": self._prefs,
            "events": self._events,
            "pending_events": list(self._pending_events),
            "has_rank_upgrade": self._has_rank_upgrade,
            "bills_by_id": {k: list(v) for k, v in self._bills.items()},
            "balances_by_id": dict(self._balances),
            "errors_by_id": dict(self._errors),
            "last_sync_by_id": dict(self._last_sync),
            "truncated_by_id": dict(self._bills_truncated),
            "armed_alerts": dict(self._armed_alerts),
            "spike_cooldowns": dict(self._spike_cooldowns),
            "proxy_running": self._proxy.is_running,
            "proxy_port": self._proxy.port,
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
