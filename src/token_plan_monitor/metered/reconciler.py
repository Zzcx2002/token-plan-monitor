"""Pure reconciliation and aggregation engine for dual-track metered billing.

Combines Track A (official control-plane balances and daily bills) with Track B
(local proxy events and passive agent log events) using exact ``Decimal`` math.
No IO, no platform imports.
"""
from __future__ import annotations

import re
import threading
import weakref
from bisect import bisect_left
from collections import OrderedDict, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from decimal import Decimal
from itertools import product

from .log_reader import LOCAL_LOG_ACCOUNT_IDS
from .models import (
    METERED_PROVIDER_BAILIAN,
    METERED_PROVIDER_DEEPSEEK,
    METERED_PROVIDER_VOLCENGINE,
    METERED_PROVIDER_XIAOMI_MIMO,
    DailyCostBucket,
    FxConversionConfig,
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredBalance,
    MeteredLedgerEvent,
    MeteredViewState,
    ModelCostSummary,
    OfficialDailyBill,
    TokenUsageBreakdown,
)

ZERO = Decimal("0")
DEDUP_WINDOW_SECONDS = 120.0
REQUEST_ID_DEDUP_WINDOW_SECONDS = 600.0
CN_BILLING_TZ = timezone(timedelta(hours=8))
CN_BILLING_PROVIDERS = frozenset((
    METERED_PROVIDER_VOLCENGINE, METERED_PROVIDER_BAILIAN,
    METERED_PROVIDER_DEEPSEEK, METERED_PROVIDER_XIAOMI_MIMO,
))


def billing_tz_for_provider(provider: str) -> tzinfo | None:
    return CN_BILLING_TZ if provider in CN_BILLING_PROVIDERS else None


_billing_tz_for_provider = billing_tz_for_provider


_TOLERANCE_STEPS = tuple(product((-1, 0, 1), repeat=4))
_DEDUP_DATE_SUFFIX_RE = re.compile(r"-(?:\d{8}|\d{4}-\d{2}-\d{2})$")


def _normalize_model_for_dedup(model: str) -> str:
    """Normalize model IDs across proxy and local-log sources for dedup matching."""
    raw = (model or "").strip().lower()
    text = raw
    if "/" in text:
        text = text.rsplit("/", 1)[-1]
    if ":" in text:
        text = text.split(":", 1)[0]
    text = _DEDUP_DATE_SUFFIX_RE.sub("", text)
    return text or raw


def _closest_candidate(
    candidates: list[tuple[datetime, int]],
    ts: datetime,
    consumed: set[int],
    *,
    window_seconds: float = DEDUP_WINDOW_SECONDS,
) -> int | None:
    best_idx: int | None = None
    best_diff = window_seconds + 1.0
    for stamp, idx in candidates:
        if idx in consumed:
            continue
        diff = abs((ts - stamp).total_seconds())
        if diff <= window_seconds and diff < best_diff:
            best_diff = diff
            best_idx = idx
    return best_idx


def deduplicate_events(events: Iterable[MeteredLedgerEvent]) -> tuple[MeteredLedgerEvent, ...]:
    """Deduplicate with precedence ``event_id`` > ``request_id`` > tolerant signature.

    Exact ``event_id`` duplicates collapse first (``local_proxy`` beats ``local_log``; same-source
    keeps the higher-token record). Next, proxy/log events with equal ``request_id`` within ±120s
    pair one-to-one and the log copy is dropped. Finally, remaining pairs match on normalized model
    and input/output/cache tokens within ±1 per field inside ±120s with ``local_proxy`` winning.
    """
    by_id: dict[str, MeteredLedgerEvent] = {}
    for ev in events:
        existing = by_id.get(ev.event_id)
        if existing is None:
            by_id[ev.event_id] = ev
        elif existing.source != "local_proxy" and ev.source == "local_proxy":
            by_id[ev.event_id] = ev
        elif existing.source == ev.source and (
            (ev.usage.output_tokens, ev.usage.total_tokens)
            > (existing.usage.output_tokens, existing.usage.total_tokens)
        ):
            by_id[ev.event_id] = ev

    ordered = sorted(
        by_id.values(),
        key=lambda e: (e.timestamp, 0 if e.source == "local_proxy" else 1, e.event_id),
    )
    proxy_events = [ev for ev in ordered if ev.source == "local_proxy"]
    consumed_proxy: set[int] = set()

    # Pass 2: equal upstream request id, proxy wins, one-to-one consumption.
    by_request_id: dict[str, list[tuple[datetime, int]]] = defaultdict(list)
    for idx, ev in enumerate(proxy_events):
        if ev.request_id:
            by_request_id[ev.request_id].append((ev.timestamp, idx))
    surviving_logs: list[MeteredLedgerEvent] = []
    for ev in ordered:
        if ev.source == "local_proxy":
            continue
        candidates = by_request_id.get(ev.request_id) if ev.request_id else None
        if candidates:
            best_idx = _closest_candidate(
                candidates, ev.timestamp, consumed_proxy, window_seconds=REQUEST_ID_DEDUP_WINDOW_SECONDS
            )
            if best_idx is not None:
                consumed_proxy.add(best_idx)
                if ev.host and proxy_events[best_idx].host is None:
                    proxy_events[best_idx] = replace(proxy_events[best_idx], host=ev.host)
                continue
        surviving_logs.append(ev)

    # Pass 3: tolerant signature fallback, closest unconsumed proxy timestamp wins.
    proxy_buckets: dict[tuple[str, int, int, int, int], list[tuple[datetime, int]]] = defaultdict(list)
    for idx, ev in enumerate(proxy_events):
        usage = ev.usage
        key = (_normalize_model_for_dedup(ev.model), usage.input_tokens, usage.output_tokens, usage.cache_read_tokens, usage.cache_write_tokens)
        proxy_buckets[key].append((ev.timestamp, idx))
    kept: list[MeteredLedgerEvent] = list(proxy_events)
    for ev in surviving_logs:
        usage = ev.usage
        model = _normalize_model_for_dedup(ev.model)
        tolerant: list[tuple[datetime, int]] = []
        for d_in, d_out, d_read, d_write in _TOLERANCE_STEPS:
            bucket = proxy_buckets.get(
                (model, usage.input_tokens + d_in, usage.output_tokens + d_out, usage.cache_read_tokens + d_read, usage.cache_write_tokens + d_write)
            )
            if bucket:
                tolerant.extend(bucket)
        best_idx = _closest_candidate(tolerant, ev.timestamp, consumed_proxy) if tolerant else None
        if best_idx is not None:
            consumed_proxy.add(best_idx)
            if ev.host and kept[best_idx].host is None:
                kept[best_idx] = replace(kept[best_idx], host=ev.host)
            continue
        kept.append(ev)

    kept.sort(key=lambda e: e.timestamp)
    return tuple(kept)


def approx_converted(
    totals: Sequence[tuple[str, Decimal]] | dict[str, Decimal],
    fx: FxConversionConfig,
) -> tuple[str, Decimal] | None:
    """Compute optional reference FX total (strictly labeled with ``≈`` in UI).

    Returns ``None`` if FX is disabled, totals are empty, or any non-target
    currency lacks a positive manual rate.
    """
    if not fx.enabled or not totals:
        return None
    items = totals.items() if isinstance(totals, dict) else totals
    rates = fx.rate_map()
    total = ZERO
    has_non_zero_or_any = False
    for currency, amount in items:
        has_non_zero_or_any = True
        if currency == fx.target_currency:
            total += amount
        else:
            rate = rates.get(currency)
            if rate is None or rate <= ZERO:
                return None
            total += amount * rate
    if not has_non_zero_or_any:
        return None
    return (fx.target_currency, total.quantize(Decimal("0.01")))


_RecBreakdownEntry = tuple[
    weakref.ref[MeteredAccountState], str, tuple[MeteredLedgerEvent, ...],
    tuple[OfficialDailyBill, ...], tuple[ModelCostSummary, ...],
]
_RECONCILED_BREAKDOWNS_LOCK = threading.Lock()
_RECONCILED_BREAKDOWNS: OrderedDict[int, _RecBreakdownEntry] = OrderedDict()
_MAX_RECONCILED_BREAKDOWNS = 32


def _fold_model_rows(rows: Iterable[ModelCostSummary], top_n: int | None) -> tuple[ModelCostSummary, ...]:
    merged_cost: dict[tuple[str, str], Decimal] = defaultdict(lambda: ZERO)
    merged_usage: dict[tuple[str, str], TokenUsageBreakdown] = defaultdict(TokenUsageBreakdown)
    display_model: dict[tuple[str, str], str] = {}
    unpriced: set[tuple[str, str]] = set()
    for row in rows:
        key = (row.currency, row.model.strip().lower())
        display_model.setdefault(key, row.model)
        merged_cost[key] += row.cost
        merged_usage[key] = merged_usage[key] + row.usage
        if row.has_unpriced:
            unpriced.add(key)
    by_currency: dict[str, list[ModelCostSummary]] = defaultdict(list)
    for currency, norm_m in merged_cost:
        key = (currency, norm_m)
        by_currency[currency].append(ModelCostSummary(
            model=display_model[key], currency=currency, cost=merged_cost[key],
            usage=merged_usage[key], is_other=False, has_unpriced=key in unpriced,
        ))
    result: list[ModelCostSummary] = []
    for currency in sorted(by_currency):
        ordered = sorted(by_currency[currency], key=lambda r: (r.cost, r.usage.total_tokens, r.model), reverse=True)
        if top_n is None:
            result.extend(ordered)
            continue
        result.extend(ordered[:top_n])
        tail = ordered[top_n:]
        if tail:
            tail_usage = TokenUsageBreakdown()
            for r in tail:
                tail_usage = tail_usage + r.usage
            result.append(ModelCostSummary(
                model="其他", currency=currency, cost=sum((r.cost for r in tail), ZERO),
                usage=tail_usage, is_other=True, has_unpriced=any(r.has_unpriced for r in tail),
            ))
    return tuple(result)


def build_model_breakdown(
    events: Iterable[MeteredLedgerEvent], bills: Iterable[OfficialDailyBill], *,
    month_prefix: str, top_n: int | None = 4,
    tz_by_account: Mapping[str, tzinfo | None] | None = None,
    month_prefix_by_account: Mapping[str, str] | None = None,
    date_lt: str | None = None, date_gte: str | None = None,
) -> tuple[ModelCostSummary, ...]:
    """Aggregate monthly model costs and fold tail into ``其他`` with Decimal conservation."""
    official_keys: set[tuple[str, str, str]] = set()
    official_dates: set[tuple[str, str]] = set()
    official_bill_tokens: dict[tuple[str, str, str], int] = defaultdict(int)
    official_all_tokens: dict[tuple[str, str], int] = defaultdict(int)
    official_model_cost: dict[tuple[str, str], Decimal] = defaultdict(lambda: ZERO)
    official_model_usage: dict[tuple[str, str], TokenUsageBreakdown] = defaultdict(TokenUsageBreakdown)
    display_model: dict[tuple[str, str], str] = {}

    def _month_prefix_for(account_id: str) -> str:
        return month_prefix if month_prefix_by_account is None else month_prefix_by_account.get(account_id, month_prefix)

    for bill in bills:
        if not bill.date.startswith(_month_prefix_for(bill.account_id)):
            continue
        if (date_lt is not None and bill.date >= date_lt) or (date_gte is not None and bill.date < date_gte):
            continue
        official_keys.add((bill.account_id, bill.date, bill.currency))
        official_dates.add((bill.account_id, bill.date))
        norm_m = bill.model.strip().lower()
        official_bill_tokens[(bill.account_id, bill.date, norm_m)] += bill.usage.total_tokens
        if norm_m == "all" and bill.usage.total_tokens > 0:
            official_all_tokens[(bill.account_id, bill.date)] += bill.usage.total_tokens
        key = (bill.currency, norm_m)
        display_model.setdefault(key, bill.model)
        official_model_cost[key] += bill.actual_cost
        official_model_usage[key] = official_model_usage[key] + bill.usage

    est_model_cost: dict[tuple[str, str], Decimal] = defaultdict(lambda: ZERO)
    est_model_usage: dict[tuple[str, str], TokenUsageBreakdown] = defaultdict(TokenUsageBreakdown)
    est_unpriced: set[tuple[str, str]] = set()

    for ev in events:
        ev_tz = (
            tz_by_account[ev.account_id]
            if tz_by_account is not None and ev.account_id in tz_by_account
            else _billing_tz_for_provider(ev.provider)
        )
        local_date = ev.timestamp.astimezone(ev_tz).strftime("%Y-%m-%d")
        if not local_date.startswith(_month_prefix_for(ev.account_id)):
            continue
        if (date_lt is not None and local_date >= date_lt) or (date_gte is not None and local_date < date_gte):
            continue
        norm_m = ev.model.strip().lower()
        key = (ev.currency, norm_m)
        if (ev.account_id, local_date, ev.currency) in official_keys or (ev.account_id, local_date) in official_dates:
            if (
                official_all_tokens[(ev.account_id, local_date)] == 0
                and official_bill_tokens[(ev.account_id, local_date, norm_m)] == 0
            ):
                display_model.setdefault(key, ev.model)
                est_model_usage[key] = est_model_usage[key] + ev.usage
            continue
        display_model.setdefault(key, ev.model)
        if ev.estimated_cost is not None:
            est_model_cost[key] += ev.estimated_cost
        else:
            est_unpriced.add(key)
        est_model_usage[key] = est_model_usage[key] + ev.usage

    combined_keys = set(official_model_cost) | set(est_model_cost) | set(est_model_usage)
    raw_rows = [
        ModelCostSummary(
            model=display_model[(c, m)], currency=c,
            cost=official_model_cost[(c, m)] + est_model_cost[(c, m)],
            usage=official_model_usage[(c, m)] + est_model_usage[(c, m)],
            is_other=False, has_unpriced=(c, m) in est_unpriced,
        )
        for c, m in combined_keys
    ]
    return _fold_model_rows(raw_rows, top_n)


def _summarize_account_buckets(
    buckets: Sequence[DailyCostBucket], *, primary_currency: str, today_str: str, month_prefix: str,
) -> tuple[Decimal, str, TokenUsageBreakdown, Decimal, str, TokenUsageBreakdown, Decimal, str]:
    """Compute single-currency cost, status, and token usage summaries for an account."""
    today_buckets = [b for b in buckets if b.date == today_str]
    today_primary = [b for b in today_buckets if b.currency == primary_currency]
    if not today_primary and today_buckets:
        today_primary = [b for b in today_buckets if b.currency == today_buckets[0].currency]
    today_cost = sum((b.primary_cost for b in today_primary), ZERO)
    today_usage = TokenUsageBreakdown()
    for b in today_buckets:
        today_usage = today_usage + b.usage
    today_status = "official" if any(b.status in ("official", "reconciled") for b in today_primary) else "estimated"

    month_buckets = [b for b in buckets if b.date.startswith(month_prefix)]
    month_primary = [b for b in month_buckets if b.currency == primary_currency]
    if not month_primary and month_buckets:
        month_primary = [b for b in month_buckets if b.currency == month_buckets[0].currency]
    month_cost = sum((b.primary_cost for b in month_primary), ZERO)
    month_usage, cache_saved_month = TokenUsageBreakdown(), ZERO
    display_currency = month_primary[0].currency if month_primary else (today_primary[0].currency if today_primary else primary_currency)
    for b in month_buckets:
        month_usage = month_usage + b.usage
        if b.currency == display_currency:
            cache_saved_month += b.cache_saved_cost
    if any(b.status in ("official", "reconciled") for b in month_primary):
        month_status = "reconciled" if any(b.status == "estimated" for b in month_primary) else "official"
    else:
        month_status = "estimated"
    return today_cost, today_status, today_usage, month_cost, month_status, month_usage, cache_saved_month, display_currency


def reconcile_account(
    config: MeteredAccountConfig, *, balance: MeteredBalance | None,
    bills: Iterable[OfficialDailyBill], events: Iterable[MeteredLedgerEvent],
    status: str = "ok", last_synced_at: datetime | None = None,
    error: str | None = None, error_category: str | None = None,
    bills_truncated: bool = False, already_deduped: bool = False,
    cached_prior_buckets: tuple[DailyCostBucket, ...] | None = None,
    cached_prior_model_rows: tuple[ModelCostSummary, ...] | None = None,
    now: datetime | None = None,
) -> MeteredAccountState:
    """Fuse Track A official bills & balance with Track B real-time events for one account."""
    billing_tz = _billing_tz_for_provider(config.provider)
    current_now = (now or datetime.now(UTC)).astimezone(billing_tz)
    today_str, month_prefix = current_now.strftime("%Y-%m-%d"), current_now.strftime("%Y-%m")
    bill_list = [b for b in bills if b.account_id == config.account_id]
    source_events = events if already_deduped else deduplicate_events(events)
    ev_list = [e for e in source_events if e.account_id == config.account_id]

    if cached_prior_buckets is not None or cached_prior_model_rows is not None:
        today_start_utc = current_now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC) - timedelta(hours=2)
        month_start_utc = current_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(UTC) - timedelta(days=1)
        if ev_list and ev_list[0].timestamp <= ev_list[-1].timestamp:
            today_ev_iter: Iterable[MeteredLedgerEvent] = ev_list[bisect_left(ev_list, today_start_utc, key=lambda e: e.timestamp):]
            month_ev_list: Iterable[MeteredLedgerEvent] = ev_list[bisect_left(ev_list, month_start_utc, key=lambda e: e.timestamp):]
        else:
            today_ev_iter = [e for e in ev_list if e.timestamp >= today_start_utc]
            month_ev_list = [e for e in ev_list if e.timestamp >= month_start_utc]
        bucket_ev_iter: Iterable[MeteredLedgerEvent] = today_ev_iter if cached_prior_buckets is not None else ev_list
        active_bills = [b for b in bill_list if b.date >= today_str] if cached_prior_buckets is not None else bill_list
        today_bills = [b for b in bill_list if b.date >= today_str]
    else:
        bucket_ev_iter = today_ev_iter = month_ev_list = ev_list
        active_bills = today_bills = bill_list

    bill_cost_map: dict[tuple[str, str], Decimal] = defaultdict(lambda: ZERO)
    bill_usage_map: dict[tuple[str, str], TokenUsageBreakdown] = defaultdict(TokenUsageBreakdown)
    official_dates: set[str] = set()
    for bill in active_bills:
        key = (bill.date, bill.currency)
        bill_cost_map[key] += bill.actual_cost
        bill_usage_map[key] = bill_usage_map[key] + bill.usage
        official_dates.add(bill.date)

    ev_cost_map: dict[tuple[str, str], Decimal] = defaultdict(lambda: ZERO)
    ev_has_priced: set[tuple[str, str]] = set()
    ev_saved_map: dict[tuple[str, str], Decimal] = defaultdict(lambda: ZERO)
    ev_usage_map: dict[tuple[str, str], TokenUsageBreakdown] = defaultdict(TokenUsageBreakdown)
    for ev in bucket_ev_iter:
        d_str = ev.timestamp.astimezone(billing_tz).strftime("%Y-%m-%d")
        if cached_prior_buckets is not None and d_str < today_str:
            continue
        key = (d_str, ev.currency)
        if ev.estimated_cost is not None:
            ev_cost_map[key] += ev.estimated_cost
            ev_has_priced.add(key)
        if ev.cache_saved_cost is not None:
            ev_saved_map[key] += ev.cache_saved_cost
        ev_usage_map[key] = ev_usage_map[key] + ev.usage

    all_keys = sorted(set(bill_cost_map) | set(ev_usage_map))
    buckets: list[DailyCostBucket] = list(cached_prior_buckets) if cached_prior_buckets is not None else []
    for d_str, currency in all_keys:
        has_bill = (d_str, currency) in bill_cost_map
        if not has_bill and d_str in official_dates:
            continue
        has_ev = (d_str, currency) in ev_usage_map
        official_c = bill_cost_map[(d_str, currency)] if has_bill else None
        estimated_c = ev_cost_map[(d_str, currency)] if (d_str, currency) in ev_has_priced else None
        if has_bill and has_ev:
            bucket_status, primary = "reconciled", (official_c if official_c is not None else ZERO)
            usage = bill_usage_map[(d_str, currency)]
            if usage.total_tokens == 0:
                usage = ev_usage_map[(d_str, currency)]
        elif has_bill:
            bucket_status, primary, usage = "official", (official_c if official_c is not None else ZERO), bill_usage_map[(d_str, currency)]
        else:
            bucket_status, primary, usage = "estimated", (estimated_c if estimated_c is not None else ZERO), ev_usage_map[(d_str, currency)]
        buckets.append(DailyCostBucket(
            date=d_str, account_id=config.account_id, currency=currency,
            official_cost=official_c, estimated_cost=estimated_c, primary_cost=primary,
            cache_saved_cost=ev_saved_map[(d_str, currency)], status=bucket_status, usage=usage,
        ))

    primary_currency = balance.currency if balance is not None else config.currency
    today_cost, today_status, today_usage, month_cost, month_status, month_usage, cache_saved_month, display_currency = (
        _summarize_account_buckets(buckets, primary_currency=primary_currency, today_str=today_str, month_prefix=month_prefix)
    )
    if cached_prior_model_rows is not None:
        today_rows = build_model_breakdown(
            today_ev_iter, today_bills, month_prefix=month_prefix, top_n=None,
            tz_by_account={config.account_id: billing_tz}, date_gte=today_str,
        )
        full_breakdown = _fold_model_rows((*cached_prior_model_rows, *today_rows), None)
    else:
        full_breakdown = build_model_breakdown(
            month_ev_list, bill_list, month_prefix=month_prefix, top_n=None,
            tz_by_account={config.account_id: billing_tz},
        )
    state = MeteredAccountState(
        config=config, status=status, balance=balance,
        today_cost=today_cost, today_status=today_status, month_cost=month_cost, month_status=month_status,
        month_usage=month_usage, today_usage=today_usage, cache_saved_month=cache_saved_month,
        model_breakdown=_fold_model_rows(full_breakdown, 4), daily_buckets=tuple(buckets),
        last_synced_at=last_synced_at, error=error, error_category=error_category,
        bills_truncated=bills_truncated, display_currency=display_currency,
    )
    key_id = id(state)
    with _RECONCILED_BREAKDOWNS_LOCK:
        for dead_k in [k for k, v in _RECONCILED_BREAKDOWNS.items() if v[0]() is None]:
            _RECONCILED_BREAKDOWNS.pop(dead_k, None)
        _RECONCILED_BREAKDOWNS[key_id] = (weakref.ref(state), month_prefix, tuple(ev_list), tuple(bill_list), full_breakdown)
        _RECONCILED_BREAKDOWNS.move_to_end(key_id)
        while len(_RECONCILED_BREAKDOWNS) > _MAX_RECONCILED_BREAKDOWNS:
            _RECONCILED_BREAKDOWNS.popitem(last=False)
    return state


def build_view_state(
    account_states: Sequence[MeteredAccountState], *,
    events: Iterable[MeteredLedgerEvent] = (), bills: Iterable[OfficialDailyBill] = (),
    fx_config: FxConversionConfig | None = None, proxy_running: bool = False,
    proxy_port: int = 18765, proxy_error: str | None = None, proxy_token: str | None = None,
    log_reader_active: bool = False, is_refreshing: bool = False, revision: int = 0,
    already_deduped: bool = False, all_events_enabled: bool = False,
    reconciled_from_inputs: bool = False, now: datetime | None = None,
) -> MeteredViewState:
    """Assemble the global ``MeteredViewState`` across all configured accounts."""
    if fx_config is None:
        fx_config = FxConversionConfig()
    current_now = now or datetime.now(UTC)
    local_now = current_now.astimezone()
    month_prefix = local_now.strftime("%Y-%m")
    default_today_str = local_now.strftime("%Y-%m-%d")

    deduped = tuple(events) if already_deduped else deduplicate_events(events)
    bill_list = list(bills)
    tz_by_account: dict[str, tzinfo | None] = {
        acct.config.account_id: _billing_tz_for_provider(acct.config.provider)
        for acct in account_states
    }
    # Cross-account aggregates (cost, tokens, cache savings, live rate, history) only
    # include enabled accounts; per-account states keep their history for re-enabling.
    disabled_ids = {acct.config.account_id for acct in account_states if not acct.config.enabled}
    enabled_ids = {acct.config.account_id for acct in account_states if acct.config.enabled}
    enabled_event_ids = enabled_ids | ((LOCAL_LOG_ACCOUNT_IDS - disabled_ids) if log_reader_active else set())
    enabled_bills = [b for b in bill_list if b.account_id in enabled_ids]
    today_by_account: dict[str, str] = {}
    month_prefix_by_account: dict[str, str] = {}
    for account_id, tz in tz_by_account.items():
        acct_now = current_now.astimezone(tz)
        today_by_account[account_id] = acct_now.strftime("%Y-%m-%d")
        month_prefix_by_account[account_id] = acct_now.strftime("%Y-%m")

    def _event_date(ev: MeteredLedgerEvent) -> str:
        ev_tz = (
            tz_by_account[ev.account_id]
            if ev.account_id in tz_by_account
            else _billing_tz_for_provider(ev.provider)
        )
        return ev.timestamp.astimezone(ev_tz).strftime("%Y-%m-%d")

    official_models_by_date: dict[tuple[tzinfo | None, str], set[str]] = defaultdict(set)
    needed_bill_tzs: list[tzinfo | None] = []
    for bill in bill_list:
        if bill.account_id in disabled_ids:
            continue
        bill_tz = tz_by_account.get(bill.account_id)
        official_models_by_date[(bill_tz, bill.date)].add(bill.model.strip().lower())
        if bill_tz not in needed_bill_tzs:
            needed_bill_tzs.append(bill_tz)

    suppressed_event_ids: set[str] = set()
    suppressed_acct_dates: set[tuple[str, str]] = set()
    if official_models_by_date:
        official_model_names = {m for models in official_models_by_date.values() for m in models}
        for ev in deduped:
            if ev.account_id in LOCAL_LOG_ACCOUNT_IDS and ev.account_id in tz_by_account:
                m_lower = ev.model.strip().lower()
                if m_lower not in official_model_names:
                    continue
                for bill_tz in needed_bill_tzs:
                    bill_date = ev.timestamp.astimezone(bill_tz).strftime("%Y-%m-%d")
                    if m_lower in official_models_by_date.get((bill_tz, bill_date), ()):
                        suppressed_event_ids.add(ev.event_id)
                        suppressed_acct_dates.add((ev.account_id, _event_date(ev)))
                        break

    all_buckets: list[DailyCostBucket] = []
    for acct in account_states:
        for b in acct.daily_buckets:
            if (b.account_id, b.date) in suppressed_acct_dates:
                continue
            all_buckets.append(b)

    if suppressed_acct_dates:
        # Recompute surviving daily buckets for (account_id, date) pairs that had
        # some overlapping models suppressed, preserving unrelated models on the same day.
        surv_cost: dict[tuple[str, str, str], Decimal] = defaultdict(lambda: ZERO)
        surv_has_priced: set[tuple[str, str, str]] = set()
        surv_saved: dict[tuple[str, str, str], Decimal] = defaultdict(lambda: ZERO)
        surv_usage: dict[tuple[str, str, str], TokenUsageBreakdown] = defaultdict(TokenUsageBreakdown)
        for ev in deduped:
            if ev.account_id not in tz_by_account or ev.event_id in suppressed_event_ids:
                continue
            ev_date = _event_date(ev)
            if (ev.account_id, ev_date) not in suppressed_acct_dates:
                continue
            k = (ev.account_id, ev_date, ev.currency)
            if ev.estimated_cost is not None:
                surv_cost[k] += ev.estimated_cost
                surv_has_priced.add(k)
            if ev.cache_saved_cost is not None:
                surv_saved[k] += ev.cache_saved_cost
            surv_usage[k] = surv_usage[k] + ev.usage
        for (acct_id, d_str, currency), usage in surv_usage.items():
            est_c = surv_cost[(acct_id, d_str, currency)] if (acct_id, d_str, currency) in surv_has_priced else None
            all_buckets.append(DailyCostBucket(
                date=d_str, account_id=acct_id, currency=currency,
                official_cost=None, estimated_cost=est_c,
                primary_cost=est_c if est_c is not None else ZERO,
                cache_saved_cost=surv_saved[(acct_id, d_str, currency)],
                status="estimated", usage=usage,
            ))
    all_buckets.sort(key=lambda b: (b.date, b.account_id, b.currency))
    # Keep ``all_buckets`` intact for per-account re-summarization, but aggregate only
    # enabled accounts so headers and account rows share one accounting scope.
    agg_buckets = [b for b in all_buckets if b.account_id in enabled_ids]

    totals_today_map: dict[str, Decimal] = defaultdict(lambda: ZERO)
    totals_month_map: dict[str, Decimal] = defaultdict(lambda: ZERO)
    saved_month_map: dict[str, Decimal] = defaultdict(lambda: ZERO)
    total_tokens_month = 0

    for b in agg_buckets:
        acct_today_str = today_by_account.get(b.account_id, default_today_str)
        acct_month_prefix = month_prefix_by_account.get(b.account_id, month_prefix)
        if b.date == acct_today_str:
            totals_today_map[b.currency] += b.primary_cost
        if b.date.startswith(acct_month_prefix):
            totals_month_map[b.currency] += b.primary_cost
            if b.cache_saved_cost > ZERO:
                saved_month_map[b.currency] += b.cache_saved_cost
            total_tokens_month += b.usage.total_tokens

    totals_today, totals_month = tuple(sorted(totals_today_map.items())), tuple(sorted(totals_month_map.items()))
    cache_saved_month = tuple(sorted(saved_month_map.items()))

    one_min_ago = current_now - timedelta(seconds=60)
    live_tokens = (
        sum(ev.usage.total_tokens for ev in deduped[bisect_left(deduped, one_min_ago, key=lambda ev: ev.timestamp):] if ev.account_id in enabled_event_ids)
        if deduped else 0
    )

    reconciled_events = tuple(ev for ev in deduped if ev.event_id not in suppressed_event_ids) if suppressed_event_ids else deduped
    adjusted_accounts: tuple[MeteredAccountState, ...]
    if suppressed_acct_dates:
        affected_ids = {aid for aid, _ in suppressed_acct_dates}
        updated_accts: list[MeteredAccountState] = []
        for acct in account_states:
            aid = acct.config.account_id
            if aid not in affected_ids:
                updated_accts.append(acct)
                continue
            acct_buckets = tuple(b for b in all_buckets if b.account_id == aid)
            acct_today_str, acct_month_prefix = today_by_account[aid], month_prefix_by_account[aid]
            primary_currency = acct.balance.currency if acct.balance is not None else acct.config.currency
            tc, ts, tu, mc, ms, mu, sm, dc = _summarize_account_buckets(
                acct_buckets, primary_currency=primary_currency, today_str=acct_today_str, month_prefix=acct_month_prefix,
            )
            acct_breakdown = build_model_breakdown(
                [ev for ev in reconciled_events if ev.account_id == aid], (),
                month_prefix=acct_month_prefix, top_n=4, tz_by_account=tz_by_account,
            )
            updated_accts.append(replace(
                acct, today_cost=tc, today_status=ts, month_cost=mc, month_status=ms,
                today_usage=tu, month_usage=mu, cache_saved_month=sm, display_currency=dc,
                daily_buckets=acct_buckets, model_breakdown=acct_breakdown,
            ))
        adjusted_accounts = tuple(updated_accts)
    else:
        adjusted_accounts = tuple(account_states)
    rec_full_by_id: dict[str, tuple[ModelCostSummary, ...]] = {}
    can_reuse_accts = not suppressed_acct_dates and bool(account_states)
    rec_ev_total, rec_bill_total = 0, 0
    if can_reuse_accts:
        with _RECONCILED_BREAKDOWNS_LOCK:
            matched_recs = [_RECONCILED_BREAKDOWNS.get(id(acct)) for acct in account_states]
        for acct, cached_rec in zip(account_states, matched_recs, strict=True):
            aid = acct.config.account_id
            if cached_rec is None or cached_rec[0]() is not acct or cached_rec[1] != month_prefix_by_account[aid]:
                can_reuse_accts = False
                break
            if not reconciled_from_inputs and (
                cached_rec[2] != tuple(e for e in deduped if e.account_id == aid)
                or cached_rec[3] != tuple(b for b in bill_list if b.account_id == aid)
            ):
                can_reuse_accts = False
                break
            rec_ev_total += len(cached_rec[2])
            rec_bill_total += len(cached_rec[3])
            rec_full_by_id[aid] = cached_rec[4]
        if rec_ev_total != len(deduped) or rec_bill_total != len(bill_list):
            can_reuse_accts = False

    if not suppressed_event_ids and not disabled_ids and (all_events_enabled or can_reuse_accts):
        enabled_events = reconciled_events
    else:
        enabled_events = tuple(ev for ev in reconciled_events if ev.account_id in enabled_event_ids)

    if can_reuse_accts:
        model_summaries = _fold_model_rows(
            (row for acct in adjusted_accounts if acct.config.enabled for row in rec_full_by_id[acct.config.account_id]), 6,
        )
    else:
        month_enabled_events: Iterable[MeteredLedgerEvent] = ()
        if enabled_events:
            month_cutoff = min(
                current_now.astimezone(tz).replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
                for tz in {None, *tz_by_account.values()}
            ) - timedelta(days=1)
            month_enabled_events = enabled_events[bisect_left(enabled_events, month_cutoff, key=lambda ev: ev.timestamp):]
        model_summaries = build_model_breakdown(
            month_enabled_events, enabled_bills, month_prefix=month_prefix, top_n=6,
            tz_by_account=tz_by_account, month_prefix_by_account=month_prefix_by_account,
        )

    return MeteredViewState(
        revision=revision, accounts=adjusted_accounts,
        daily_buckets=tuple(agg_buckets), events=enabled_events,
        official_token_bills=tuple(b for b in enabled_bills if b.usage.total_tokens > 0),
        model_summaries=model_summaries, totals_today=totals_today,
        totals_month=totals_month, approx_today=approx_converted(totals_today, fx_config),
        approx_month=approx_converted(totals_month, fx_config),
        cache_saved_month=cache_saved_month, total_tokens_month=total_tokens_month,
        proxy_running=proxy_running, proxy_port=proxy_port, proxy_error=proxy_error,
        log_reader_active=log_reader_active, is_refreshing=is_refreshing,
        live_tokens_per_min=live_tokens, updated_at=current_now,
        fx_config=fx_config, proxy_token=proxy_token,
    )
