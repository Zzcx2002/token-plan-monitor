"""Background monitor orchestrating Track A control-plane pollers, Track B local proxy,
and passive local agent log reader into a unified ``MeteredViewState``.
"""
from __future__ import annotations

import logging
import secrets
import threading
import time
from datetime import UTC, date, datetime, timedelta
from typing import Any, Callable, Iterable

from .metered_alerts import MeteredAlertEvent, evaluate_metered_alerts
from .metered_clients import create_metered_client
from .metered_log_reader import (
    ANTIGRAVITY_LOG_ACCOUNT_ID,
    CLAUDE_LOG_ACCOUNT_ID,
    CODEX_LOG_ACCOUNT_ID,
    MeteredLogReader,
)
from .metered_models import (
    METERED_PROVIDER_OPENAI_COMPAT,
    METERED_PROVIDER_VOLCENGINE,
    METERED_PROVIDER_BAILIAN,
    METERED_RETENTION_DAYS,
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredBalance,
    MeteredLedgerEvent,
    MeteredPreferences,
    MeteredViewState,
    OfficialDailyBill,
)
from .metered_pricing import ModelPriceRule
from .metered_providers import get_metered_provider
from .metered_proxy import MeteredLocalProxy
from .metered_reconciler import build_view_state, deduplicate_events, reconcile_account
from .models import (
    PROVIDER_BAILIAN,
    PROVIDER_VOLCENGINE,
    CacheError,
    ConfigurationError,
    Credentials,
    QueryError,
)
from .storage import Storage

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
            since = self.clock() - timedelta(days=METERED_RETENTION_DAYS)
            try:
                self._events = list(deduplicate_events(self.storage.load_metered_events(since=since)))
            except CacheError as exc:
                logger.warning("Could not read metered events cache: %s", exc.message)
                self._events = []
            self._known_event_ids = {e.event_id for e in self._events}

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

        with self._lock:
            self._rebuild_state_locked(evaluate_alerts=False)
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

        with self._lock:
            self._rebuild_state_locked(evaluate_alerts=False)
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

                self._poll_due_accounts()
                self._poll_local_logs()
                self._flush_dirty_reconcile()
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

        if err_msg is None and saved_bills is not None:
            try:
                self.storage.save_official_bills(acct.account_id, saved_bills, balance=saved_bal)
            except Exception:
                logger.exception("Failed saving official bills cache for %s", acct.account_id)

        with self._lock:
            alerts = self._rebuild_state_locked(evaluate_alerts=True)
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
            alerts = self._rebuild_state_locked(evaluate_alerts=True)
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
            alerts = self._rebuild_state_locked(evaluate_alerts=True)
        self._publish()
        self._emit_alerts(alerts)

    def _rebuild_state_locked(self, *, evaluate_alerts: bool) -> list[MeteredAlertEvent]:
        now_dt = self.clock()
        retention_cutoff = now_dt - timedelta(days=METERED_RETENTION_DAYS)
        pruned_events = [e for e in self._events if e.timestamp >= retention_cutoff]
        deduped = deduplicate_events(pruned_events)
        self._events = list(deduped)
        self._known_event_ids = {e.event_id for e in deduped}

        account_states: list[MeteredAccountState] = []
        all_bills: list[OfficialDailyBill] = []
        configured_ids = {a.account_id for a in self._prefs.accounts}

        for acct in self._prefs.accounts:
            bills = self._bills.get(acct.account_id, [])
            all_bills.extend(bills)
            bal = self._balances.get(acct.account_id)
            err_msg, err_cat = self._errors.get(acct.account_id, (None, None))
            synced_at = self._last_sync.get(acct.account_id)

            if not acct.enabled:
                st = "disabled"
            elif err_msg is not None:
                st = "stale" if (bal is not None or bills) else (
                    "unconfigured" if err_cat == "configuration" else "error"
                )
            elif bal is not None or bills or any(e.account_id == acct.account_id for e in deduped):
                st = "ok"
            else:
                st = "empty"

            account_states.append(
                reconcile_account(
                    acct,
                    balance=bal,
                    bills=bills,
                    events=deduped,
                    status=st,
                    last_synced_at=synced_at,
                    error=err_msg,
                    error_category=err_cat,
                    bills_truncated=self._bills_truncated.get(acct.account_id, False),
                    already_deduped=True,
                    now=now_dt,
                )
            )

        # Surface synthetic passive local-log buckets when log reader is active and has events
        if self._prefs.log_reader.enabled:
            for log_id, label in (
                (CLAUDE_LOG_ACCOUNT_ID, "Claude Code 本地日志"),
                (CODEX_LOG_ACCOUNT_ID, "Codex 本地日志"),
                (ANTIGRAVITY_LOG_ACCOUNT_ID, "Antigravity 本地日志"),
            ):
                if log_id in configured_ids:
                    continue
                if any(e.account_id == log_id for e in deduped):
                    synth_cfg = MeteredAccountConfig(
                        account_id=log_id,
                        provider=METERED_PROVIDER_OPENAI_COMPAT,
                        label=label,
                        currency="USD",
                    )
                    account_states.append(
                        reconcile_account(
                            synth_cfg,
                            balance=None,
                            bills=(),
                            events=deduped,
                            status="ok",
                            last_synced_at=now_dt,
                            already_deduped=True,
                            now=now_dt,
                        )
                    )

        self._revision += 1
        self._state = build_view_state(
            account_states,
            events=deduped,
            bills=all_bills,
            fx_config=self._prefs.fx,
            proxy_running=self._proxy.is_running,
            proxy_port=self._proxy.port,
            proxy_error=self._proxy_error,
            log_reader_active=self._prefs.log_reader.enabled,
            revision=self._revision,
            already_deduped=True,
            now=now_dt,
        )

        if not evaluate_alerts:
            return []
        alerts, next_armed, next_cd = evaluate_metered_alerts(
            account_states,
            deduped,
            self._armed_alerts,
            self._spike_cooldowns,
            now=now_dt,
            enabled=self._prefs.alert_enabled,
        )
        self._armed_alerts = next_armed
        self._spike_cooldowns = next_cd
        return alerts

    def _publish(self) -> None:
        with self._publish_lock:
            state = self.get_state()
            if self.on_state is not None:
                self.on_state(state)

    def _emit_alerts(self, alerts: list[MeteredAlertEvent]) -> None:
        if not alerts or self.on_alert is None:
            return
        for event in alerts:
            try:
                self.on_alert(event)
            except Exception:
                logger.exception("Failed delivering metered alert")


def _merge_official_bills(
    existing: Iterable[OfficialDailyBill],
    fetched: Iterable[OfficialDailyBill],
    start_d: date,
    end_d: date,
    cutoff_d: date,
) -> list[OfficialDailyBill]:
    """Preserve prior-month cached bills within retention window while replacing [start_d, end_d]."""
    start_s = start_d.isoformat()
    end_s = end_d.isoformat()
    cutoff_s = cutoff_d.isoformat()
    kept = [
        b for b in existing
        if b.date >= cutoff_s and (b.date < start_s or b.date > end_s)
    ]
    merged = [*kept, *fetched]
    merged.sort(key=lambda b: (b.date, b.model, b.currency))
    return merged
