"""Pure state-reconciliation and official-bill merge helpers for MeteredMonitor."""
from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable, Iterable
from datetime import date, datetime, timedelta
from typing import Any

from ..core.models import PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, Credentials, QueryError
from ..core.plan_profiles import split_target_id
from .alerts import MeteredAlertEvent, evaluate_metered_alerts
from .log_reader import (
    ANTIGRAVITY_LOG_ACCOUNT_ID,
    CLAUDE_LOG_ACCOUNT_ID,
    CODEX_LOG_ACCOUNT_ID,
)
from .models import (
    METERED_PROVIDER_OPENAI_COMPAT,
    METERED_PROVIDER_VOLCENGINE,
    METERED_RETENTION_DAYS,
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredBalance,
    MeteredLedgerEvent,
    MeteredPreferences,
    MeteredViewState,
    OfficialDailyBill,
)
from .providers import MeteredProviderSpec, get_metered_provider
from .reconciler import build_view_state, deduplicate_events, reconcile_account

logger = logging.getLogger(__name__)


def compute_rebuilt_state(
    *,
    now_dt: datetime,
    prefs: MeteredPreferences,
    events: list[MeteredLedgerEvent],
    bills_by_id: dict[str, list[OfficialDailyBill]],
    balances_by_id: dict[str, MeteredBalance | None],
    errors_by_id: dict[str, tuple[str | None, str | None]],
    last_sync_by_id: dict[str, datetime],
    truncated_by_id: dict[str, bool],
    armed_alerts: dict[tuple[str, str], str],
    spike_cooldowns: dict[str, datetime],
    proxy_running: bool,
    proxy_port: int,
    proxy_error: str | None,
    is_refreshing: bool = False,
    revision: int,
    evaluate_alerts: bool,
) -> tuple[
    tuple[MeteredLedgerEvent, ...],
    MeteredViewState,
    list[MeteredAlertEvent],
    dict[tuple[str, str], str],
    dict[str, datetime],
]:
    retention_cutoff = now_dt - timedelta(days=METERED_RETENTION_DAYS)
    pruned_events = [e for e in events if e.timestamp >= retention_cutoff]
    deduped = deduplicate_events(pruned_events)
    events_by_account: dict[str, list[MeteredLedgerEvent]] = defaultdict(list)
    for ev in deduped:
        events_by_account[ev.account_id].append(ev)

    account_states: list[MeteredAccountState] = []
    all_bills: list[OfficialDailyBill] = []
    configured_ids = {a.account_id for a in prefs.accounts}

    for acct in prefs.accounts:
        bills = bills_by_id.get(acct.account_id, [])
        all_bills.extend(bills)
        bal = balances_by_id.get(acct.account_id)
        err_msg, err_cat = errors_by_id.get(acct.account_id, (None, None))
        synced_at = last_sync_by_id.get(acct.account_id)
        acct_events = events_by_account.get(acct.account_id, ())

        if not acct.enabled:
            st = "disabled"
        elif err_msg is not None:
            st = "stale" if (bal is not None or bills) else (
                "unconfigured" if err_cat == "configuration" else "error"
            )
        elif bal is not None or bills or acct_events:
            st = "ok"
        else:
            st = "empty"

        account_states.append(
            reconcile_account(
                acct,
                balance=bal,
                bills=bills,
                events=acct_events,
                status=st,
                last_synced_at=synced_at,
                error=err_msg,
                error_category=err_cat,
                bills_truncated=truncated_by_id.get(acct.account_id, False),
                already_deduped=True,
                now=now_dt,
            )
        )

    if prefs.log_reader.enabled:
        for log_id, label in (
            (CLAUDE_LOG_ACCOUNT_ID, "Claude Code 本地日志"),
            (CODEX_LOG_ACCOUNT_ID, "Codex 本地日志"),
            (ANTIGRAVITY_LOG_ACCOUNT_ID, "Antigravity 本地日志"),
        ):
            if log_id in configured_ids:
                continue
            acct_events = events_by_account.get(log_id, ())
            if acct_events:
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
                        events=acct_events,
                        status="ok",
                        last_synced_at=now_dt,
                        already_deduped=True,
                        now=now_dt,
                    )
                )

    new_state = build_view_state(
        account_states,
        events=deduped,
        bills=all_bills,
        fx_config=prefs.fx,
        proxy_running=proxy_running,
        proxy_port=proxy_port,
        proxy_error=proxy_error,
        log_reader_active=prefs.log_reader.enabled,
        is_refreshing=is_refreshing,
        revision=revision,
        already_deduped=True,
        now=now_dt,
    )

    if not evaluate_alerts:
        return deduped, new_state, [], dict(armed_alerts), dict(spike_cooldowns)
    alerts, next_armed, next_cd = evaluate_metered_alerts(
        account_states,
        deduped,
        armed_alerts,
        spike_cooldowns,
        now=now_dt,
        enabled=prefs.alert_enabled,
    )
    return deduped, new_state, alerts, next_armed, next_cd


def merge_official_bills(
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


def resolve_account_secrets(
    storage: Any,
    config: MeteredAccountConfig,
    *,
    override_key: str | None = None,
    override_creds: Credentials | None = None,
) -> tuple[str | None, Credentials | None]:
    """Resolve API key or AK/SK credentials for a metered account from storage."""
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
            settings = storage.load_settings()
            creds: Credentials | None = None
            if settings.accounts:
                active_acct_id, _ = split_target_id(settings.active_target_id)
                candidates = [
                    acct for acct in settings.effective_accounts()
                    if acct.enabled and acct.provider == plan_provider
                ]
                candidates.sort(key=lambda a: a.account_id != active_acct_id)
                for acct in candidates:
                    creds = storage.load_credentials(
                        plan_provider, account_id=acct.account_id
                    )
                    if creds is not None:
                        break
            else:
                creds = storage.load_credentials(plan_provider)
            if creds is not None:
                return None, creds
        ak = storage.load_metered_secret(config.account_id, "access_key_id")
        sk = storage.load_metered_secret(config.account_id, "secret_access_key")
        if ak and sk:
            return None, Credentials(ak, sk)
        return None, None
    key = (
        override_key
        if override_key is not None
        else storage.load_metered_secret(config.account_id, "api_key")
    )
    return key, None


def poll_account_client(
    *,
    acct: MeteredAccountConfig,
    spec: MeteredProviderSpec,
    api_key: str | None,
    creds: Credentials | None,
    client_factory: Callable[..., Any],
    clock: Callable[[], datetime],
    start_d: date,
    billing_today: date,
) -> tuple[MeteredBalance | None, list[OfficialDailyBill] | None, bool, str | None, str | None]:
    """Fetch balance and daily bills in isolated try/except blocks so bill failure preserves balance."""
    balance: MeteredBalance | None = None
    bills: list[OfficialDailyBill] | None = None
    truncated = False
    err_msg: str | None = None
    err_cat: str | None = None

    client = client_factory(
        acct,
        api_key=api_key,
        credentials=creds,
        clock=clock,
    )
    try:
        if spec.supports_balance or acct.provider == METERED_PROVIDER_OPENAI_COMPAT:
            try:
                balance = client.fetch_balance()
            except QueryError as exc:
                err_msg, err_cat = exc.message, exc.category
            except Exception as exc:
                logger.exception("Unexpected error fetching balance for %s", acct.account_id)
                err_msg, err_cat = str(exc) or "未知错误", "provider"

        if spec.supports_daily_bill:
            try:
                bills = list(client.fetch_daily_bills(start_d, billing_today))
                truncated = bool(getattr(client, "last_bills_truncated", False))
            except QueryError as exc:
                if err_msg is None:
                    err_msg, err_cat = exc.message, exc.category
            except Exception as exc:
                logger.exception("Unexpected error fetching bills for %s", acct.account_id)
                if err_msg is None:
                    err_msg, err_cat = str(exc) or "未知错误", "provider"
    finally:
        close = getattr(client, "close", None)
        if callable(close):
            close()

    return balance, bills, truncated, err_msg, err_cat
