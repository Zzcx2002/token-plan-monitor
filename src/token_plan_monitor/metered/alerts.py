"""Pure alert evaluation state machine for pay-as-you-go API accounts.

Supports:
- Low balance threshold alerts (arms/re-arms on crossing)
- Daily & monthly budget 80% warning and 100% critical alerts (auto-reset on calendar rollover)
- 10-minute rolling spend spike alert (30-minute per-account cooldown)
"""
from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from .models import MeteredAccountState, MeteredLedgerEvent
from .reconciler import billing_tz_for_provider

SPIKE_WINDOW = timedelta(minutes=10)
SPIKE_COOLDOWN = timedelta(minutes=30)
ZERO = Decimal("0")


@dataclass(frozen=True)
class MeteredAlertEvent:
    category: str  # "low_balance" | "daily_budget_80" | "daily_budget_100" | "monthly_budget_80" | "monthly_budget_100" | "spend_spike"
    account_id: str
    account_label: str
    provider: str
    currency: str
    current_value: Decimal
    threshold_value: Decimal
    detail: str = ""


def evaluate_metered_alerts(
    accounts: Sequence[MeteredAccountState],
    events: Iterable[MeteredLedgerEvent],
    armed: dict[tuple[str, str], str],
    spike_cooldowns: dict[str, datetime],
    *,
    now: datetime | None = None,
    enabled: bool = True,
) -> tuple[list[MeteredAlertEvent], dict[tuple[str, str], str], dict[str, datetime]]:
    """Evaluate metered alerts without mutating inputs.

    ``armed`` maps ``(account_id, alert_key) -> period_marker`` where presence
    means already fired for that period/crossing, or ``""`` when cleared.
    """
    next_armed = dict(armed)
    next_cooldowns = dict(spike_cooldowns)
    if not enabled:
        return [], next_armed, next_cooldowns

    current_now = now or datetime.now(UTC)
    spike_cutoff = current_now - SPIKE_WINDOW

    recent_spend_map: dict[tuple[str, str], Decimal] = defaultdict(lambda: ZERO)
    if (
        isinstance(events, Sequence)
        and len(events) >= 2
        and events[0].timestamp <= events[len(events) // 2].timestamp <= events[-1].timestamp
    ):
        idx = bisect_left(events, spike_cutoff, key=lambda ev: ev.timestamp)
        recent_events: Iterable[MeteredLedgerEvent] = events[idx:]
    else:
        recent_events = events
    for ev in recent_events:
        if ev.timestamp >= spike_cutoff and ev.estimated_cost is not None:
            recent_spend_map[(ev.account_id, ev.currency)] += ev.estimated_cost
    alerts: list[MeteredAlertEvent] = []

    for acct in accounts:
        cfg = acct.config
        if not cfg.enabled:
            continue

        # 1. Low balance alert (thresholds are configured in cfg.currency)
        bal = acct.balance
        avail = bal.effective_available if bal is not None else None
        bal_currency = bal.currency if bal is not None else cfg.currency
        bal_key = (cfg.account_id, "low_balance")
        if avail is not None and cfg.balance_alert_threshold is not None and bal_currency == cfg.currency:
            if avail < cfg.balance_alert_threshold:
                if bal_key not in next_armed:
                    alerts.append(
                        MeteredAlertEvent(
                            category="low_balance",
                            account_id=cfg.account_id,
                            account_label=cfg.label,
                            provider=cfg.provider,
                            currency=bal_currency,
                            current_value=avail,
                            threshold_value=cfg.balance_alert_threshold,
                        )
                    )
                    next_armed[bal_key] = "fired"
            else:
                next_armed.pop(bal_key, None)

        # 2. Daily & monthly budget 80% / 100% alerts
        acct_now = current_now.astimezone(billing_tz_for_provider(cfg.provider))
        day_marker = acct_now.strftime("%Y-%m-%d")
        month_marker = acct_now.strftime("%Y-%m")
        spend_currency = acct.display_currency
        if spend_currency == cfg.currency:
            _check_budget_pair(
                alerts,
                next_armed,
                account_id=cfg.account_id,
                account_label=cfg.label,
                provider=cfg.provider,
                currency=spend_currency,
                spent=acct.today_cost,
                budget=cfg.daily_budget,
                period_prefix="daily_budget",
                marker=day_marker,
            )
            _check_budget_pair(
                alerts,
                next_armed,
                account_id=cfg.account_id,
                account_label=cfg.label,
                provider=cfg.provider,
                currency=spend_currency,
                spent=acct.month_cost,
                budget=cfg.monthly_budget,
                period_prefix="monthly_budget",
                marker=month_marker,
            )

        # 3. 10-minute rolling spend spike
        if cfg.spike_10m_threshold is not None and cfg.spike_10m_threshold > ZERO:
            recent_spend = recent_spend_map.get((cfg.account_id, cfg.currency), ZERO)
            if recent_spend >= cfg.spike_10m_threshold:
                last_fired = next_cooldowns.get(cfg.account_id)
                if last_fired is None or (current_now - last_fired) >= SPIKE_COOLDOWN:
                    alerts.append(
                        MeteredAlertEvent(
                            category="spend_spike",
                            account_id=cfg.account_id,
                            account_label=cfg.label,
                            provider=cfg.provider,
                            currency=cfg.currency,
                            current_value=recent_spend,
                            threshold_value=cfg.spike_10m_threshold,
                            detail="10 分钟内花费突增",
                        )
                    )
                    next_cooldowns[cfg.account_id] = current_now

    return alerts, next_armed, next_cooldowns


def _check_budget_pair(
    alerts: list[MeteredAlertEvent],
    armed: dict[tuple[str, str], str],
    *,
    account_id: str,
    account_label: str,
    provider: str,
    currency: str,
    spent: Decimal,
    budget: Decimal | None,
    period_prefix: str,
    marker: str,
) -> None:
    if budget is None or budget <= ZERO:
        armed.pop((account_id, f"{period_prefix}_80"), None)
        armed.pop((account_id, f"{period_prefix}_100"), None)
        return

    ratio = spent / budget
    key_100 = (account_id, f"{period_prefix}_100")
    key_80 = (account_id, f"{period_prefix}_80")

    if ratio >= Decimal("1"):
        if armed.get(key_100) != marker:
            alerts.append(
                MeteredAlertEvent(
                    category=f"{period_prefix}_100",
                    account_id=account_id,
                    account_label=account_label,
                    provider=provider,
                    currency=currency,
                    current_value=spent,
                    threshold_value=budget,
                )
            )
            armed[key_100] = marker
            armed[key_80] = marker
    elif ratio >= Decimal("0.8"):
        armed.pop(key_100, None)
        if armed.get(key_80) != marker:
            alerts.append(
                MeteredAlertEvent(
                    category=f"{period_prefix}_80",
                    account_id=account_id,
                    account_label=account_label,
                    provider=provider,
                    currency=currency,
                    current_value=spent,
                    threshold_value=budget,
                )
            )
            armed[key_80] = marker
    else:
        armed.pop(key_100, None)
        armed.pop(key_80, None)
