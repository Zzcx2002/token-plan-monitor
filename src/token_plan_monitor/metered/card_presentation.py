"""Multi-account card row builder and sorting helpers for metered API views."""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal

from .models import MeteredAccountState, MeteredViewState, PointsBalance
from .providers import get_metered_provider

ZERO = Decimal("0")
METERED_CARD_MAX_VISIBLE = 4


@dataclass(frozen=True)
class MeteredCardAccountRow:
    """Compact cross-platform row for one enabled metered account on the desktop card."""

    account_id: str
    label: str
    primary_value: str
    primary_tone: str
    secondary_text: str
    dot_tone: str
    has_balance: bool
    budget_ratio: float | None = None
    provider: str = ""


def enabled_metered_accounts(state: MeteredViewState | None) -> tuple[MeteredAccountState, ...]:
    """Return enabled metered account states in configured order."""
    if state is None:
        return ()
    return tuple(a for a in state.accounts if a.config.enabled)


def has_multiple_metered_accounts(state: MeteredViewState | None) -> bool:
    """Return True when two or more metered accounts are enabled."""
    return len(enabled_metered_accounts(state)) >= 2


def _disambiguate_labels(accounts: Sequence[MeteredAccountState]) -> list[str]:
    raw = [(a.config.label or a.config.account_id).strip() or a.config.account_id for a in accounts]
    counts = Counter(raw)
    if all(c == 1 for c in counts.values()):
        return raw
    used = {t for t, c in counts.items() if c == 1}
    dup_idx: Counter[str] = Counter()
    out: list[str] = []
    for title, acct in zip(raw, accounts):
        if counts[title] == 1:
            out.append(title)
            continue
        dup_idx[title] += 1
        aid = (acct.config.account_id or "").strip()
        cand = f"{title} ({aid})" if aid else f"{title} #{dup_idx[title]}"
        n = max(2, dup_idx[title])
        while cand in used:
            cand, n = f"{title} #{n}", n + 1
        used.add(cand)
        out.append(cand)
    return out


def _account_priority(acct: MeteredAccountState) -> int:
    bal = acct.balance
    if bal is not None and (bal.effective_available is not None or bool(bal.points)):
        return 0
    if get_metered_provider(acct.config.provider).supports_balance:
        return 1
    return 2


def _account_budget_ratio(acct: MeteredAccountState) -> float | None:
    cfg = acct.config
    if cfg.monthly_budget is not None and cfg.monthly_budget > ZERO and acct.display_currency == cfg.currency:
        return min(1.0, max(0.0, float(acct.month_cost / cfg.monthly_budget)))
    if cfg.daily_budget is not None and cfg.daily_budget > ZERO and acct.display_currency == cfg.currency:
        return min(1.0, max(0.0, float(acct.today_cost / cfg.daily_budget)))
    return None


def metered_card_account_rows(
    accounts: Sequence[MeteredAccountState],
    *,
    format_money: Callable[[Decimal | None, str], str],
    format_points_chip: Callable[[PointsBalance], str],
    format_tokens: Callable[[int], str],
) -> tuple[MeteredCardAccountRow, ...]:
    """Order enabled metered accounts (balance/points first) and build card rows."""
    enabled = [a for a in accounts if a.config.enabled]
    ordered = [
        acct
        for _, acct in sorted(
            enumerate(enabled),
            key=lambda pair: (_account_priority(pair[1]), pair[0]),
        )
    ]
    labels = _disambiguate_labels(ordered)
    rows: list[MeteredCardAccountRow] = []
    for acct, label in zip(ordered, labels):
        cfg = acct.config
        bal = acct.balance
        avail = bal.effective_available if bal is not None else None
        thresh = cfg.balance_alert_threshold
        low = bool(
            avail is not None
            and bal is not None
            and thresh is not None
            and bal.currency == cfg.currency
            and avail < thresh
        )

        spend_sub = ""
        if acct.status == "stale":
            spend_sub = "缓存"
        elif acct.today_cost > ZERO:
            spend_sub = f"今 {format_money(acct.today_cost, acct.display_currency)}"
        elif acct.month_cost > ZERO:
            spend_sub = f"月 {format_money(acct.month_cost, acct.display_currency)}"

        has_balance = False
        if avail is not None and bal is not None:
            has_balance = True
            primary_value = format_money(avail, bal.currency)
            primary_tone = "error" if avail <= ZERO else ("warning" if low else "ok")
            secondary_text = spend_sub
        elif bal is not None and bal.points:
            has_balance = True
            primary_value = format_points_chip(bal.points[0])
            primary_tone = "info"
            secondary_text = spend_sub
        elif acct.status == "error":
            primary_value = "查询失败"
            primary_tone = "error"
            secondary_text = f"今 {format_money(acct.today_cost, acct.display_currency)}" if acct.today_cost > ZERO else ""
        elif acct.status == "unconfigured":
            primary_value = "待配置"
            primary_tone = "warning"
            secondary_text = ""
        elif acct.today_cost > ZERO:
            primary_value = f"今 {format_money(acct.today_cost, acct.display_currency)}"
            primary_tone = "info"
            if acct.month_cost > acct.today_cost:
                secondary_text = f"月 {format_money(acct.month_cost, acct.display_currency)}"
            elif acct.today_usage.total_tokens > 0:
                secondary_text = f"{format_tokens(acct.today_usage.total_tokens)} tok"
            else:
                secondary_text = ""
        else:
            primary_value = f"月 {format_money(acct.month_cost, acct.display_currency)}"
            primary_tone = "neutral"
            secondary_text = (
                f"{format_tokens(acct.month_usage.total_tokens)} tok"
                if acct.month_usage.total_tokens > 0
                else ""
            )

        if acct.status == "error" or (avail is not None and avail <= ZERO):
            dot_tone = "error"
        elif acct.status in ("stale", "unconfigured") or low:
            dot_tone = "warning"
        elif acct.status == "ok" or avail is not None:
            dot_tone = "ok"
        elif bal is not None and bal.points:
            dot_tone = "info"
        else:
            dot_tone = "neutral"

        rows.append(
            MeteredCardAccountRow(
                account_id=cfg.account_id,
                label=label,
                primary_value=primary_value,
                primary_tone=primary_tone,
                secondary_text=secondary_text,
                dot_tone=dot_tone,
                has_balance=has_balance,
                budget_ratio=_account_budget_ratio(acct),
                provider=cfg.provider,
            )
        )
    return tuple(rows)
