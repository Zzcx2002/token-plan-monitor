"""TokenStatsSnapshot LRU cache and immutable prior-day token bucket aggregation."""
from __future__ import annotations

import threading
from bisect import bisect_left
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from .models import MeteredLedgerEvent, OfficialDailyBill, TokenUsageBreakdown
from .reconciler import _normalize_model_for_dedup, billing_tz_for_provider
from .token_sources import TOKEN_SOURCE_KEYS, classify_event_source, entry_matches_source

# (input, pure_output, reasoning, output, cache_read, cache_write, requests)
TokenInt7 = tuple[int, int, int, int, int, int, int]
# (counts_7int, best_display_model, hosts, last_live_ts)
PriorDayCell = tuple[TokenInt7, str, frozenset[str], datetime | None]


@dataclass(frozen=True)
class _SnapshotCacheEntry:
    events: tuple[MeteredLedgerEvent, ...]
    bills: tuple[OfficialDailyBill, ...]
    now_ts: float
    has_live_or_recent: bool
    snapshot: Any


@dataclass(frozen=True)
class PriorTokenBucketsEntry:
    """Pre-aggregated immutable historical daily token summaries for `< today`."""

    prior_events: tuple[MeteredLedgerEvent, ...]
    prior_bills: tuple[OfficialDailyBill, ...]
    acct_providers: tuple[tuple[str, str], ...]
    by_day: dict[date, dict[tuple[str, bool, str], PriorDayCell]]
    boundary_proxy_acct_dates: frozenset[tuple[str, str]]
    boundary_proxy_triples: frozenset[tuple[str, str, str]]
    boundary_log_date_models: dict[Any, frozenset[tuple[str, str]]]
    boundary_date_str: str


class TokenStatsCache:
    """Thread-safe bounded LRU for ``TokenStatsSnapshot`` + prior-day token buckets."""

    def __init__(self, *, max_snapshots: int = 32, max_prior_entries: int = 4) -> None:
        self._max_snapshots = max_snapshots
        self._max_prior_entries = max_prior_entries
        self._lock = threading.Lock()
        self._snapshots: OrderedDict[tuple[Any, ...], _SnapshotCacheEntry] = OrderedDict()
        self._prior_days: OrderedDict[tuple[Any, ...], PriorTokenBucketsEntry] = OrderedDict()
        self.snapshot_hits = 0
        self.snapshot_misses = 0
        self.prior_day_hits = 0
        self.prior_day_misses = 0

    def clear(self) -> None:
        with self._lock:
            self._snapshots.clear()
            self._prior_days.clear()
            self.snapshot_hits = 0
            self.snapshot_misses = 0
            self.prior_day_hits = 0
            self.prior_day_misses = 0

    def get_snapshot(
        self,
        key: tuple[Any, ...],
        *,
        events: tuple[MeteredLedgerEvent, ...],
        bills: tuple[OfficialDailyBill, ...],
        now_ts: float,
    ) -> Any | None:
        with self._lock:
            entry = self._snapshots.get(key)
            if entry is None or entry.events is not events or entry.bills is not bills:
                self.snapshot_misses += 1
                return None
            if entry.has_live_or_recent:
                if now_ts != entry.now_ts:
                    self.snapshot_misses += 1
                    return None
            elif now_ts < entry.now_ts:
                self.snapshot_misses += 1
                return None
            self._snapshots.move_to_end(key)
            self.snapshot_hits += 1
            return entry.snapshot

    def put_snapshot(
        self,
        key: tuple[Any, ...],
        *,
        events: tuple[MeteredLedgerEvent, ...],
        bills: tuple[OfficialDailyBill, ...],
        now_ts: float,
        has_live_or_recent: bool,
        snapshot: Any,
    ) -> None:
        with self._lock:
            self._snapshots[key] = _SnapshotCacheEntry(events, bills, now_ts, has_live_or_recent, snapshot)
            self._snapshots.move_to_end(key)
            while len(self._snapshots) > self._max_snapshots:
                self._snapshots.popitem(last=False)

    def get_prior_days(
        self,
        key: tuple[Any, ...],
        *,
        prior_events: tuple[MeteredLedgerEvent, ...],
        prior_bills: tuple[OfficialDailyBill, ...],
        acct_providers: tuple[tuple[str, str], ...],
    ) -> PriorTokenBucketsEntry | None:
        with self._lock:
            entry = self._prior_days.get(key)
            if (
                entry is not None
                and len(entry.prior_events) == len(prior_events)
                and entry.prior_bills == prior_bills
                and entry.acct_providers == acct_providers
                and entry.prior_events == prior_events
            ):
                self._prior_days.move_to_end(key)
                self.prior_day_hits += 1
                return entry
            self.prior_day_misses += 1
            return None

    def put_prior_days(self, key: tuple[Any, ...], entry: PriorTokenBucketsEntry) -> None:
        with self._lock:
            self._prior_days[key] = entry
            self._prior_days.move_to_end(key)
            while len(self._prior_days) > self._max_prior_entries:
                self._prior_days.popitem(last=False)


TOKEN_STATS_CACHE = TokenStatsCache()


def counts_tuple_from_usage(usage: TokenUsageBreakdown) -> TokenInt7:
    """Normalize ``TokenUsageBreakdown`` into a compact 7-int tuple."""
    in_tok = max(0, int(usage.input_tokens))
    raw_out = max(0, int(usage.output_tokens))
    cache_read = max(0, int(usage.cache_read_tokens))
    cache_write = max(0, int(usage.cache_write_tokens))
    reasoning = max(0, int(usage.reasoning_tokens))
    reqs = max(0, int(usage.requests))
    if usage.reasoning_included_in_output is True or (
        usage.reasoning_included_in_output is None and 0 < reasoning <= raw_out
    ):
        pure_out = max(0, raw_out - reasoning)
        total_out = pure_out + reasoning
    else:
        pure_out = raw_out
        total_out = raw_out + reasoning
    return (in_tok, pure_out, reasoning, total_out, cache_read, cache_write, reqs)


def _canonical_model(model: str) -> str:
    return (model or "").strip().lower() or "unknown"


def _best_display_model(prev: str | None, cand: str) -> str:
    if prev is None or len(cand) > len(prev) or (len(cand) == len(prev) and cand < prev):
        return cand
    return prev


def _add_day_cell(
    by_day: dict[date, dict[tuple[str, bool, str], list[Any]]],
    d: date,
    cell_key: tuple[str, bool, str],
    c: TokenInt7,
    model: str,
    host: str | None,
    live_ts: datetime | None,
) -> None:
    day_map = by_day.setdefault(d, {})
    acc = day_map.get(cell_key)
    if acc is None:
        day_map[cell_key] = [c[0], c[1], c[2], c[3], c[4], c[5], c[6], model, {host} if host else set(), live_ts]
        return
    for i in range(7):
        acc[i] += c[i]
    acc[7] = _best_display_model(acc[7], model)
    if host:
        acc[8].add(host)
    if live_ts is not None and (acc[9] is None or live_ts > acc[9]):
        acc[9] = live_ts


def _build_prior_day_entry(
    prior_events: tuple[MeteredLedgerEvent, ...],
    prior_bills: tuple[OfficialDailyBill, ...],
    acct_provider: dict[str, str],
    acct_providers_tuple: tuple[tuple[str, str], ...],
    tz: Any,
    boundary_date_str: str,
    *,
    all_bill_tzs: tuple[Any, ...] = (),
    has_tail_bills: bool = False,
) -> PriorTokenBucketsEntry:
    needed_bill_tzs: list[Any] = [tz]
    for btz in all_bill_tzs:
        if btz not in needed_bill_tzs:
            needed_bill_tzs.append(btz)
    for bill in prior_bills:
        btz = billing_tz_for_provider(acct_provider.get(bill.account_id, "")) or tz
        if btz not in needed_bill_tzs:
            needed_bill_tzs.append(btz)
    b_d = date.fromisoformat(boundary_date_str)
    boundary_utc_floor = datetime(b_d.year, b_d.month, b_d.day, tzinfo=UTC) - timedelta(days=1)
    proxy_dates: set[tuple[str, str]] = set()
    proxy_triples: set[tuple[str, str, str]] = set()
    log_models: dict[Any, set[tuple[str, str]]] = {t: set() for t in needed_bill_tzs}
    b_proxy_dates: set[tuple[str, str]] = set()
    b_proxy_triples: set[tuple[str, str, str]] = set()
    b_log_models: dict[Any, set[tuple[str, str]]] = {t: set() for t in needed_bill_tzs}
    raw_by_day: dict[date, dict[tuple[str, bool, str], list[Any]]] = {}
    mkey_cache: dict[str, str] = {}
    dedup_cache: dict[str, str] = {}
    btz_cache: dict[str, Any] = {}

    for ev in prior_events:
        src = classify_event_source(ev)
        raw_m = ev.model
        mkey = mkey_cache.get(raw_m)
        if mkey is None:
            mkey = _canonical_model(raw_m)
            mkey_cache[raw_m] = mkey
        dkey = dedup_cache.get(raw_m)
        if dkey is None:
            dkey = _normalize_model_for_dedup(raw_m)
            dedup_cache[raw_m] = dkey
        local_d = ev.timestamp.astimezone(tz).date()
        if ev.source == "local_proxy":
            ev_btz = btz_cache.get(ev.provider)
            if ev_btz is None and ev.provider not in btz_cache:
                ev_btz = billing_tz_for_provider(ev.provider) or tz
                btz_cache[ev.provider] = ev_btz
            ev_bdate = ev.timestamp.astimezone(ev_btz).date().isoformat()
            proxy_dates.add((ev_bdate, ev.account_id))
            proxy_triples.add((ev_bdate, ev.account_id, dkey))
            if ev_bdate >= boundary_date_str:
                b_proxy_dates.add((ev_bdate, ev.account_id))
                b_proxy_triples.add((ev_bdate, ev.account_id, dkey))
        elif prior_bills or (has_tail_bills and ev.timestamp >= boundary_utc_floor) or local_d.isoformat() >= boundary_date_str:
            for btz in needed_bill_tzs:
                bdate = ev.timestamp.astimezone(btz).date().isoformat()
                if prior_bills:
                    log_models[btz].add((bdate, dkey))
                if bdate >= boundary_date_str:
                    b_log_models[btz].add((bdate, dkey))
        _add_day_cell(raw_by_day, local_d, (src, ev.host == "orca", mkey), counts_tuple_from_usage(ev.usage), raw_m, ev.host, ev.timestamp)

    for bill in prior_bills:
        mkey = mkey_cache.get(bill.model) or _canonical_model(bill.model)
        dkey = dedup_cache.get(bill.model) or _normalize_model_for_dedup(bill.model)
        btz = billing_tz_for_provider(acct_provider.get(bill.account_id, "")) or tz
        if (bill.model.strip().lower() == "all" and (bill.date, bill.account_id) in proxy_dates) or (
            (bill.date, bill.account_id, dkey) in proxy_triples
        ) or ((bill.date, dkey) in log_models.get(btz, ())):
            continue
        _add_day_cell(raw_by_day, date.fromisoformat(bill.date), ("official_bill", False, mkey), counts_tuple_from_usage(bill.usage), bill.model, None, None)

    frozen_by_day: dict[date, dict[tuple[str, bool, str], PriorDayCell]] = {
        d: {ck: ((a[0], a[1], a[2], a[3], a[4], a[5], a[6]), a[7], frozenset(a[8]), a[9]) for ck, a in dm.items()}
        for d, dm in raw_by_day.items()
    }
    return PriorTokenBucketsEntry(
        prior_events=prior_events, prior_bills=prior_bills, acct_providers=acct_providers_tuple,
        by_day=frozen_by_day, boundary_proxy_acct_dates=frozenset(b_proxy_dates),
        boundary_proxy_triples=frozenset(b_proxy_triples),
        boundary_log_date_models={k: frozenset(v) for k, v in b_log_models.items()},
        boundary_date_str=boundary_date_str,
    )


def collect_multiday_token_aggregates(
    events: tuple[MeteredLedgerEvent, ...],
    bills: tuple[OfficialDailyBill, ...],
    acct_provider: dict[str, str],
    *,
    days: int,
    sf: str,
    mf: str | None,
    current_now: datetime,
    now_local: datetime,
    local_today: date,
    tz: Any,
    recent_window_sec: float,
    live_rate_window_sec: float,
    live_active_window_sec: float,
) -> dict[str, Any]:
    """Aggregate multi-day (7d/30d/90d) token stats reusing cached immutable prior-day buckets."""
    cutoff_date = local_today - timedelta(days=days - 1)
    today_start_local = (
        datetime(local_today.year, local_today.month, local_today.day, 0, 0).astimezone()
        if tz is None
        else now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    )
    today_start_utc = today_start_local.astimezone(UTC)
    valid_bills = tuple(b for b in bills if isinstance(b, OfficialDailyBill) and b.usage.total_tokens > 0)
    prior_cutoff_utc = today_start_utc - timedelta(days=1) if valid_bills else (today_start_utc - timedelta(hours=2))
    boundary_date_str = (local_today - timedelta(days=2 if valid_bills else 1)).isoformat()

    prior_end_idx = bisect_left(events, prior_cutoff_utc, key=lambda ev: ev.timestamp)
    prior_events, tail_events = events[:prior_end_idx], events[prior_end_idx:]
    prior_bills = tuple(b for b in valid_bills if b.date < boundary_date_str)
    tail_bills = tuple(b for b in valid_bills if b.date >= boundary_date_str)
    acct_providers_tuple = tuple(sorted(acct_provider.items()))

    all_bill_tzs_list: list[Any] = [tz]
    for bill in valid_bills:
        btz = billing_tz_for_provider(acct_provider.get(bill.account_id, "")) or tz
        if btz not in all_bill_tzs_list:
            all_bill_tzs_list.append(btz)
    all_bill_tzs_tuple = tuple(all_bill_tzs_list)

    prior_key = (tz, now_local.utcoffset(), boundary_date_str, prior_end_idx, bool(tail_bills), all_bill_tzs_tuple)
    prior_entry = TOKEN_STATS_CACHE.get_prior_days(
        prior_key, prior_events=prior_events, prior_bills=prior_bills, acct_providers=acct_providers_tuple,
    )
    if prior_entry is None:
        prior_entry = _build_prior_day_entry(
            prior_events, prior_bills, acct_provider, acct_providers_tuple, tz, boundary_date_str,
            all_bill_tzs=all_bill_tzs_tuple, has_tail_bills=bool(tail_bills),
        )
        TOKEN_STATS_CACHE.put_prior_days(prior_key, prior_entry)

    needed_bill_tzs: list[Any] = [tz]
    for bill in tail_bills:
        btz = billing_tz_for_provider(acct_provider.get(bill.account_id, "")) or tz
        if btz not in needed_bill_tzs:
            needed_bill_tzs.append(btz)
    tail_proxy_dates = set(prior_entry.boundary_proxy_acct_dates)
    tail_proxy_triples = set(prior_entry.boundary_proxy_triples)
    tail_log_models: dict[Any, set[tuple[str, str]]] = {t: set(prior_entry.boundary_log_date_models.get(t, ())) for t in needed_bill_tzs}
    tail_by_day: dict[date, dict[tuple[str, bool, str], list[Any]]] = {}
    mkey_cache: dict[str, str] = {}
    dedup_cache: dict[str, str] = {}

    for ev in tail_events:
        src = classify_event_source(ev)
        mkey = mkey_cache.setdefault(ev.model, _canonical_model(ev.model))
        dkey = dedup_cache.setdefault(ev.model, _normalize_model_for_dedup(ev.model))
        local_d = ev.timestamp.astimezone(tz).date()
        if tail_bills:
            if ev.source == "local_proxy":
                ev_bdate = ev.timestamp.astimezone(billing_tz_for_provider(ev.provider) or tz).date().isoformat()
                tail_proxy_dates.add((ev_bdate, ev.account_id))
                tail_proxy_triples.add((ev_bdate, ev.account_id, dkey))
            else:
                for btz in needed_bill_tzs:
                    tail_log_models[btz].add((ev.timestamp.astimezone(btz).date().isoformat(), dkey))
        _add_day_cell(tail_by_day, local_d, (src, ev.host == "orca", mkey), counts_tuple_from_usage(ev.usage), ev.model, ev.host, ev.timestamp)

    for bill in tail_bills:
        mkey = mkey_cache.setdefault(bill.model, _canonical_model(bill.model))
        dkey = dedup_cache.setdefault(bill.model, _normalize_model_for_dedup(bill.model))
        btz = billing_tz_for_provider(acct_provider.get(bill.account_id, "")) or tz
        if (bill.model.strip().lower() == "all" and (bill.date, bill.account_id) in tail_proxy_dates) or (
            (bill.date, bill.account_id, dkey) in tail_proxy_triples
        ) or ((bill.date, dkey) in tail_log_models.get(btz, ())):
            continue
        bill_d = date.fromisoformat(bill.date)
        eff_d = min(bill_d, local_today) if bill_d == current_now.astimezone(btz).date() else bill_d
        _add_day_cell(tail_by_day, eff_d, ("official_bill", False, mkey), counts_tuple_from_usage(bill.usage), bill.model, None, None)

    in_range: list[tuple[date, str, bool, str, TokenInt7, str, frozenset[str] | set[str], datetime | None]] = []
    present_sources: set[str] = set()
    has_orca = False
    for d, p_dm in prior_entry.by_day.items():
        if cutoff_date <= d <= local_today:
            for (src, is_orca, mk), (c, dmodel, p_hosts, lts) in p_dm.items():
                present_sources.add(src)
                has_orca = has_orca or is_orca
                in_range.append((d, src, is_orca, mk, c, dmodel, p_hosts, lts))
    for d, t_dm in tail_by_day.items():
        if cutoff_date <= d <= local_today:
            for (src, is_orca, mk), a in t_dm.items():
                present_sources.add(src)
                has_orca = has_orca or is_orca
                in_range.append((d, src, is_orca, mk, (a[0], a[1], a[2], a[3], a[4], a[5], a[6]), a[7], a[8], a[9]))

    available_sources = tuple(
        k for k in TOKEN_SOURCE_KEYS if k == "all" or (k == "orca" and has_orca) or (k != "orca" and k in present_sources)
    )
    if sf != "all" and sf not in available_sources:
        sf = "all"

    one_min_ago = current_now - timedelta(seconds=live_rate_window_sec)
    active_cutoff = current_now - timedelta(seconds=live_active_window_sec)
    recent_cutoff = current_now - timedelta(seconds=recent_window_sec)
    live_start_idx = bisect_left(events, min(one_min_ago, recent_cutoff), key=lambda ev: ev.timestamp)
    recent_by_model: dict[str, int] = {}
    live_tpm, recent_delta = 0, 0
    latest_live_ev: MeteredLedgerEvent | None = None
    for ev in events[live_start_idx:]:
        if not entry_matches_source(classify_event_source(ev), ev.host, sf):
            continue
        mkey = mkey_cache.setdefault(ev.model, _canonical_model(ev.model))
        c = counts_tuple_from_usage(ev.usage)
        ev_tot = c[0] + c[1] + c[2] + c[4] + c[5]
        if cutoff_date <= ev.timestamp.astimezone(tz).date() <= local_today and ev.timestamp >= recent_cutoff:
            recent_by_model[mkey] = recent_by_model.get(mkey, 0) + ev_tot
        if mf is None or mkey == mf:
            if ev.timestamp >= one_min_ago:
                live_tpm += ev_tot
            if ev.timestamp >= recent_cutoff:
                recent_delta += ev_tot
            if latest_live_ev is None or ev.timestamp > latest_live_ev.timestamp:
                latest_live_ev = ev

    first_day_dt = now_local.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days - 1)
    first_d = first_day_dt.date()
    bucket_acc = [[0] * 7 for _ in range(days)]
    bucket_models: list[dict[str, list[int]]] = [{} for _ in range(days)]
    all_tot = [0] * 7
    by_model: dict[str, list[Any]] = {}
    for d, src, is_orca, mk, c, dmodel, cell_hosts, lts in in_range:
        if not entry_matches_source(src, "orca" if is_orca else None, sf):
            continue
        for i in range(7):
            all_tot[i] += c[i]
        ma = by_model.get(mk)
        if ma is None:
            by_model[mk] = [c[0], c[1], c[2], c[3], c[4], c[5], c[6], dmodel, {src}, set(cell_hosts), lts]
        else:
            for i in range(7):
                ma[i] += c[i]
            ma[7] = _best_display_model(ma[7], dmodel)
            ma[8].add(src)
            if cell_hosts:
                ma[9].update(cell_hosts)
            if lts is not None and (ma[10] is None or lts > ma[10]):
                ma[10] = lts
        if mf is None or mk == mf:
            idx = (d - first_d).days
            if 0 <= idx < days:
                ba, bm = bucket_acc[idx], bucket_models[idx]
                bma = bm.get(mk)
                if bma is None:
                    bm[mk] = list(c)
                else:
                    for i in range(7):
                        bma[i] += c[i]
                for i in range(7):
                    ba[i] += c[i]

    live_active = bool(latest_live_ev is not None and latest_live_ev.timestamp >= active_cutoff)
    return {
        "sf": sf, "available_sources": available_sources, "all_tot": all_tot, "by_model": by_model,
        "recent_by_model": recent_by_model, "active_cutoff": active_cutoff, "first_day_dt": first_day_dt,
        "bucket_acc": bucket_acc, "bucket_models": bucket_models, "live_tpm": live_tpm,
        "live_active": live_active, "active_model": latest_live_ev.model if live_active and latest_live_ev else None,
        "recent_delta": recent_delta,
    }
