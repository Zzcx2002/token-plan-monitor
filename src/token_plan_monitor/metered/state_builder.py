"""Pure state-reconciliation and official-bill merge helpers for MeteredMonitor."""
from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, timedelta

from .alerts import MeteredAlertEvent, evaluate_metered_alerts
from .log_reader import (
    ANTIGRAVITY_LOG_ACCOUNT_ID,
    CLAUDE_LOG_ACCOUNT_ID,
    CODEX_LOG_ACCOUNT_ID,
)
from .models import (
    METERED_PROVIDER_OPENAI_COMPAT,
    METERED_RETENTION_DAYS,
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredBalance,
    MeteredLedgerEvent,
    MeteredPreferences,
    MeteredViewState,
    OfficialDailyBill,
)
from .reconciler import build_view_state, deduplicate_events, reconcile_account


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

    account_states: list[MeteredAccountState] = []
    all_bills: list[OfficialDailyBill] = []
    configured_ids = {a.account_id for a in prefs.accounts}

    for acct in prefs.accounts:
        bills = bills_by_id.get(acct.account_id, [])
        all_bills.extend(bills)
        bal = balances_by_id.get(acct.account_id)
        err_msg, err_cat = errors_by_id.get(acct.account_id, (None, None))
        synced_at = last_sync_by_id.get(acct.account_id)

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

    new_state = build_view_state(
        account_states,
        events=deduped,
        bills=all_bills,
        fx_config=prefs.fx,
        proxy_running=proxy_running,
        proxy_port=proxy_port,
        proxy_error=proxy_error,
        log_reader_active=prefs.log_reader.enabled,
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
