"""Background monitor orchestrating Track A control-plane pollers, Track B local proxy,
and passive local agent log reader into a unified ``MeteredViewState``.
"""
from __future__ import annotations

import logging
import secrets
import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from ..core.models import (
    PROVIDER_BAILIAN,
    PROVIDER_VOLCENGINE,
    CacheError,
    ConfigurationError,
    Credentials,
    QueryError,
)
from ..core.plan_profiles import split_target_id
from ..core.storage import Storage
from .alerts import MeteredAlertEvent
from .clients import create_metered_client
from .log_reader import (
    MeteredLogReader,
)
from .models import (
    METERED_PROVIDER_OPENAI_COMPAT,
    METERED_PROVIDER_VOLCENGINE,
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
from .reconciler import deduplicate_events
from .state_builder import compute_rebuilt_state
from .state_builder import merge_official_bills as _merge_official_bills

logger = logging.getLogger(__name__)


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
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

        self._prefs = MeteredPreferences()
        self._pricing_overrides: tuple[ModelPriceRule, ...] = ()
        self._balances: dict[str, MeteredBalance | None] = {}
        self._bills: dict[str, list[OfficialDailyBill]] = {}
        self._bills_truncated: dict[str, bool] = {}
        self._events: list[MeteredLedgerEvent] = []
        self._known_event_ids: set[str] = set()
        self._errors: dict[str, tuple[str | None, str | None]] = {}
        self._last_sync: dict[str, datetime] = {}
        self._next_poll: dict[str, float] = {}
        self._pending_accounts: set[str] = set()
        self._next_log_poll: float = 0.0
        self._dirty_reconcile = False
        self._dirty_deadline: float | None = None
        self._revision = 0
        self._mutation_gen = 0

        self._armed_alerts: dict[tuple[str, str], str] = {}
        self._spike_cooldowns: dict[str, datetime] = {}

        self._log_reader = log_reader or MeteredLogReader(
            pricing_overrides=self._get_pricing_overrides,
            cursor_path=self.storage.metered_dir / "log_cursors.json",
        )
        self._proxy_token: str | None = None
        self._proxy = MeteredLocalProxy(
            on_event=self._handle_live_event,
            pricing_overrides=self._get_pricing_overrides,
            clock=self.clock,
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
                self._events = list(deduplicate_events(self.storage.load_metered_events(since=since)))
            except CacheError as exc:
                logger.warning("Could not read metered events cache: %s", exc.message)
                self._events = []
            self._known_event_ids = {e.event_id for e in self._events}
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
            else:
                for acct in self._prefs.accounts:
                    if acct.enabled:
                        self._pending_accounts.add(acct.account_id)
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
                self._last_sync.pop(removed, None)
                self._next_poll.pop(removed, None)
                self._pending_accounts.discard(removed)
                self._spike_cooldowns.pop(removed, None)
                for key in [k for k in self._armed_alerts if k[0] == removed]:
                    self._armed_alerts.pop(key, None)
            if removed_ids:
                self._events = [e for e in self._events if e.account_id not in removed_ids]
                self._known_event_ids = {e.event_id for e in self._events}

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
        spec = get_metered_provider(config.provider)
        if spec.auth_kind == "ak_sk":
            if override_creds is not None:
                return None, override_creds
            if config.reuse_plan_credentials:
                plan_provider = (
                    PROVIDER_VOLCENGINE
                    if config.provider == METERED_PROVIDER_VOLCENGINE
                    else PROVIDER_BAILIAN
                )
                settings = self.storage.load_settings()
                creds: Credentials | None = None
                if settings.accounts:
                    active_acct_id, _ = split_target_id(settings.active_target_id)
                    candidates = [
                        acct for acct in settings.effective_accounts()
                        if acct.enabled and acct.provider == plan_provider
                    ]
                    candidates.sort(key=lambda a: a.account_id != active_acct_id)
                    for acct in candidates:
                        creds = self.storage.load_credentials(
                            plan_provider, account_id=acct.account_id
                        )
                        if creds is not None:
                            break
                else:
                    creds = self.storage.load_credentials(plan_provider)
                if creds is not None:
                    return None, creds
            ak = self.storage.load_metered_secret(config.account_id, "access_key_id")
            sk = self.storage.load_metered_secret(config.account_id, "secret_access_key")
            if ak and sk:
                return None, Credentials(ak, sk)
            return None, None
        key = override_key if override_key is not None else self.storage.load_metered_secret(config.account_id, "api_key")
        return key, None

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

    def _sync_proxy(self, prefs: MeteredPreferences) -> None:
        with self._proxy_sync_lock:
            secrets_map: dict[str, str | None] = {}
            needs_proxy_token = False
            for acct in prefs.accounts:
                if acct.enabled and acct.proxy_inject_key:
                    needs_proxy_token = True
                    try:
                        secrets_map[acct.account_id] = self.storage.load_metered_secret(acct.account_id, "api_key")
                    except ConfigurationError:
                        secrets_map[acct.account_id] = None
            proxy_token = self.get_proxy_token() if (prefs.proxy.enabled and needs_proxy_token) else None
            self._proxy.set_proxy_token(proxy_token)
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
        try:
            self.storage.append_metered_event(event)
        except Exception:
            logger.exception("Failed persisting metered event")
        with self._lock:
            if event.event_id not in self._known_event_ids:
                self._known_event_ids.add(event.event_id)
                self._events.append(event)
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
        local_today = now_dt.astimezone().date()
        start_d = date(local_today.year, local_today.month, 1)
        if local_today.day <= 3:
            yesterday_str = (local_today - timedelta(days=1)).isoformat()
            with self._lock:
                existing_bills = self._bills.get(acct.account_id, [])
            if not any(b.date == yesterday_str for b in existing_bills):
                start_d = local_today - timedelta(days=7)

        balance: MeteredBalance | None = None
        bills: list[OfficialDailyBill] | None = None
        truncated = False
        err_msg: str | None = None
        err_cat: str | None = None

        try:
            api_key, creds = self._resolve_secrets(acct)
            if spec.auth_kind == "ak_sk" and creds is None:
                raise ConfigurationError("AK/SK 未配置")
            if spec.auth_kind == "api_key" and not api_key:
                raise ConfigurationError("API Key 未配置")

            client = self.client_factory(
                acct,
                api_key=api_key,
                credentials=creds,
                clock=self.clock,
            )
            try:
                if spec.supports_balance or acct.provider == METERED_PROVIDER_OPENAI_COMPAT:
                    balance = client.fetch_balance()
                if spec.supports_daily_bill:
                    bills = list(client.fetch_daily_bills(start_d, local_today))
                    truncated = bool(getattr(client, "last_bills_truncated", False))
            finally:
                close = getattr(client, "close", None)
                if callable(close):
                    close()
        except QueryError as exc:
            err_msg = exc.message
            err_cat = exc.category
        except Exception as exc:
            logger.exception("Unexpected error polling metered account %s", acct.account_id)
            err_msg = str(exc) or "未知错误"
            err_cat = "provider"

        cutoff_d = local_today - timedelta(days=METERED_RETENTION_DAYS)
        with self._lock:
            self._next_poll[acct.account_id] = time.monotonic() + acct.refresh_minutes * 60
            if err_msg is None:
                if balance is not None:
                    self._balances[acct.account_id] = balance
                if bills is not None:
                    self._bills[acct.account_id] = _merge_official_bills(
                        self._bills.get(acct.account_id, ()),
                        bills,
                        start_d,
                        local_today,
                        cutoff_d,
                    )
                    self._bills_truncated[acct.account_id] = truncated
                self._errors.pop(acct.account_id, None)
                self._last_sync[acct.account_id] = now_dt
                saved_bills = self._bills.get(acct.account_id, [])
                saved_bal = self._balances.get(acct.account_id)
            else:
                self._errors[acct.account_id] = (err_msg, err_cat)
                saved_bills = None
                saved_bal = None
            self._mutation_gen += 1

        if err_msg is None and saved_bills is not None:
            try:
                self.storage.save_official_bills(acct.account_id, saved_bills, balance=saved_bal)
            except Exception:
                logger.exception("Failed saving official bills cache for %s", acct.account_id)

        alerts = self._rebuild_state(evaluate_alerts=True)
        self._publish()
        self._emit_alerts(alerts)

    def _poll_local_logs(self) -> None:
        with self._lock:
            cfg = self._prefs.log_reader
            if not cfg.enabled or time.monotonic() < self._next_log_poll:
                return
            self._next_log_poll = time.monotonic() + self.LOG_POLL_SECONDS
            known_ranks = {
                e.event_id: (1 if e.source == "local_proxy" else 0, e.usage.output_tokens, e.usage.total_tokens)
                for e in self._events
            }

        new_events = self._log_reader.poll(cfg)
        if not new_events:
            return
        unseen: list[MeteredLedgerEvent] = []
        for ev in new_events:
            rank = (1 if ev.source == "local_proxy" else 0, ev.usage.output_tokens, ev.usage.total_tokens)
            prev_rank = known_ranks.get(ev.event_id)
            if prev_rank is None or rank > prev_rank:
                known_ranks[ev.event_id] = rank
                unseen.append(ev)
        if not unseen:
            return
        for ev in unseen:
            try:
                self.storage.append_metered_event(ev)
            except Exception:
                logger.exception("Failed persisting log-reader event")
        with self._lock:
            added = False
            by_id = {e.event_id: e for e in self._events}
            for ev in unseen:
                existing = by_id.get(ev.event_id)
                if existing is None or (
                    existing.source != "local_proxy"
                    and (ev.usage.output_tokens, ev.usage.total_tokens)
                    > (existing.usage.output_tokens, existing.usage.total_tokens)
                ):
                    self._events.append(ev)
                    by_id[ev.event_id] = ev
                    self._known_event_ids.add(ev.event_id)
                    added = True
            if not added:
                return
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

    def _rebuild_state(self, *, evaluate_alerts: bool) -> list[MeteredAlertEvent]:
        for _attempt in range(2):
            with self._lock:
                gen = self._mutation_gen
                prefs = self._prefs
                events_copy = list(self._events)
                bills_copy = {k: list(v) for k, v in self._bills.items()}
                balances_copy = dict(self._balances)
                errors_copy = dict(self._errors)
                last_sync_copy = dict(self._last_sync)
                truncated_copy = dict(self._bills_truncated)
                armed_copy = dict(self._armed_alerts)
                cooldowns_copy = dict(self._spike_cooldowns)
                proxy_running = self._proxy.is_running
                proxy_port = self._proxy.port
                proxy_error = self._proxy_error
                next_rev = self._revision + 1
            now_dt = self.clock()
            deduped, new_state, alerts, next_armed, next_cd = compute_rebuilt_state(
                now_dt=now_dt,
                prefs=prefs,
                events=events_copy,
                bills_by_id=bills_copy,
                balances_by_id=balances_copy,
                errors_by_id=errors_copy,
                last_sync_by_id=last_sync_copy,
                truncated_by_id=truncated_copy,
                armed_alerts=armed_copy,
                spike_cooldowns=cooldowns_copy,
                proxy_running=proxy_running,
                proxy_port=proxy_port,
                proxy_error=proxy_error,
                revision=next_rev,
                evaluate_alerts=evaluate_alerts,
            )
            with self._lock:
                if self._mutation_gen == gen:
                    self._events = list(deduped)
                    self._known_event_ids = {e.event_id for e in deduped}
                    self._revision = next_rev
                    self._state = new_state
                    self._armed_alerts = next_armed
                    self._spike_cooldowns = next_cd
                    return alerts
        with self._lock:
            return self._rebuild_state_locked(evaluate_alerts=evaluate_alerts)

    def _rebuild_state_locked(self, *, evaluate_alerts: bool) -> list[MeteredAlertEvent]:
        now_dt = self.clock()
        self._revision += 1
        deduped, new_state, alerts, next_armed, next_cd = compute_rebuilt_state(
            now_dt=now_dt,
            prefs=self._prefs,
            events=self._events,
            bills_by_id=self._bills,
            balances_by_id=self._balances,
            errors_by_id=self._errors,
            last_sync_by_id=self._last_sync,
            truncated_by_id=self._bills_truncated,
            armed_alerts=self._armed_alerts,
            spike_cooldowns=self._spike_cooldowns,
            proxy_running=self._proxy.is_running,
            proxy_port=self._proxy.port,
            proxy_error=self._proxy_error,
            revision=self._revision,
            evaluate_alerts=evaluate_alerts,
        )
        self._events = list(deduped)
        self._known_event_ids = {e.event_id for e in deduped}
        self._state = new_state
        self._armed_alerts = next_armed
        self._spike_cooldowns = next_cd
        return alerts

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
