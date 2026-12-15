"""Pure per-model token usage aggregation, time bucketing, and export formatting."""
from __future__ import annotations

import re
from bisect import bisect_left
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from .log_line_parsers import (
    ANTIGRAVITY_LOG_ACCOUNT_ID,
    CLAUDE_LOG_ACCOUNT_ID,
    CODEX_LOG_ACCOUNT_ID,
)
from .models import (
    MeteredLedgerEvent,
    MeteredViewState,
    OfficialDailyBill,
    TokenUsageBreakdown,
)
from .reconciler import _normalize_model_for_dedup, billing_tz_for_provider

TOKEN_RANGE_KEYS = ("session", "today", "7d", "30d", "90d")
TOKEN_RANGE_LABELS: dict[str, str] = {
    "session": "本次会话",
    "today": "今日",
    "7d": "7 天",
    "30d": "30 天",
    "90d": "90 天",
}

TOKEN_SOURCE_KEYS = ("all", "claude_code", "codex", "antigravity", "local_proxy", "official_bill")
TOKEN_SOURCE_LABELS: dict[str, str] = {
    "all": "全部来源",
    "claude_code": "Claude Code",
    "codex": "Codex",
    "antigravity": "Antigravity",
    "local_proxy": "本地代理",
    "official_bill": "官方账单",
}

TOKEN_SORT_KEYS = ("total", "input", "output", "cache_read", "recent")
TOKEN_SORT_LABELS: dict[str, str] = {
    "total": "按总量",
    "input": "按输入",
    "output": "按输出",
    "cache_read": "按缓存读",
    "recent": "按最近活跃",
}

LIVE_ACTIVE_WINDOW_SECONDS = 20.0
LIVE_RATE_WINDOW_SECONDS = 60.0
_DATE_SUFFIX_RE = re.compile(r"-(?:20\d{6}|20\d{2}-\d{2}-\d{2})$")


@dataclass(frozen=True)
class TokenDimensionCounts:
    """Normalized non-overlapping token breakdown preserving exact conservation."""

    input_tokens: int = 0
    pure_output_tokens: int = 0
    reasoning_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    requests: int = 0

    @property
    def total_tokens(self) -> int:
        return (
            self.input_tokens
            + self.pure_output_tokens
            + self.reasoning_tokens
            + self.cache_read_tokens
            + self.cache_write_tokens
        )

    @property
    def cache_total_tokens(self) -> int:
        return self.cache_read_tokens + self.cache_write_tokens

    @property
    def cache_hit_ratio(self) -> float:
        denom = self.input_tokens + self.cache_read_tokens + self.cache_write_tokens
        return (self.cache_read_tokens / denom) if denom > 0 else 0.0

    def __add__(self, other: TokenDimensionCounts) -> TokenDimensionCounts:
        return TokenDimensionCounts(
            input_tokens=self.input_tokens + other.input_tokens,
            pure_output_tokens=self.pure_output_tokens + other.pure_output_tokens,
            reasoning_tokens=self.reasoning_tokens + other.reasoning_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cache_read_tokens=self.cache_read_tokens + other.cache_read_tokens,
            cache_write_tokens=self.cache_write_tokens + other.cache_write_tokens,
            requests=self.requests + other.requests,
        )


def normalize_breakdown(usage: TokenUsageBreakdown) -> TokenDimensionCounts:
    """Normalize a ``TokenUsageBreakdown`` into non-overlapping dimension counts."""
    in_tok = max(0, int(usage.input_tokens))
    raw_out = max(0, int(usage.output_tokens))
    cache_read = max(0, int(usage.cache_read_tokens))
    cache_write = max(0, int(usage.cache_write_tokens))
    reasoning = max(0, int(usage.reasoning_tokens))
    reqs = max(0, int(usage.requests))

    if usage.reasoning_included_in_output is True:
        pure_out = max(0, raw_out - reasoning)
        total_out = pure_out + reasoning
    elif usage.reasoning_included_in_output is None and reasoning > 0 and reasoning <= raw_out:
        pure_out = max(0, raw_out - reasoning)
        total_out = pure_out + reasoning
    else:
        pure_out = raw_out
        total_out = raw_out + reasoning

    return TokenDimensionCounts(
        input_tokens=in_tok,
        pure_output_tokens=pure_out,
        reasoning_tokens=reasoning,
        output_tokens=total_out,
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
        requests=reqs,
    )


def canonical_model_key(model: str) -> str:
    """Return a normalized lowercase key for cross-source model merging."""
    cleaned = (model or "").strip().lower()
    return cleaned or "unknown"


def short_model_label(model: str, max_len: int = 18) -> str:
    """Shorten a model ID for compact capsules and legend chips."""
    text = (model or "").strip() or "unknown"
    for prefix in ("anthropic/", "openai/", "google/", "models/", "claude-"):
        if text.lower().startswith(prefix):
            text = text[len(prefix) :]
            break
    text = _DATE_SUFFIX_RE.sub("", text)
    if len(text) <= max_len:
        return text
    return text[: max(1, max_len - 1)] + "…"


def classify_event_source(event: MeteredLedgerEvent) -> str:
    """Classify a ``MeteredLedgerEvent`` into a canonical ``TOKEN_SOURCE_KEYS`` key."""
    if event.account_id == CLAUDE_LOG_ACCOUNT_ID:
        return "claude_code"
    if event.account_id == CODEX_LOG_ACCOUNT_ID:
        return "codex"
    if event.account_id == ANTIGRAVITY_LOG_ACCOUNT_ID:
        return "antigravity"
    return "local_proxy"


@dataclass(frozen=True)
class ModelTokenStats:
    model: str
    model_key: str
    short_label: str
    sources: tuple[str, ...]
    usage: TokenDimensionCounts
    share_of_total: float
    last_event_at: datetime | None
    is_active: bool
    recent_delta_tokens: int


@dataclass(frozen=True)
class TokenActivityBucket:
    label: str
    start_at: datetime
    end_at: datetime
    usage: TokenDimensionCounts
    by_model: tuple[tuple[str, TokenDimensionCounts], ...]
    is_current: bool


@dataclass(frozen=True)
class TokenStatsSnapshot:
    range_key: str
    source_filter: str
    model_filter: str | None
    sort_key: str
    generated_at: datetime
    session_started_at: datetime
    totals: TokenDimensionCounts
    all_totals: TokenDimensionCounts
    models: tuple[ModelTokenStats, ...]
    all_models: tuple[ModelTokenStats, ...]
    buckets: tuple[TokenActivityBucket, ...]
    live_tokens_per_min: int
    live_active: bool
    active_model: str | None
    recent_delta_tokens: int
    available_sources: tuple[str, ...]
    available_models: tuple[str, ...]
    has_any_data: bool
    log_reader_active: bool
    proxy_running: bool


@dataclass(frozen=True)
class TokenIslandModelRow:
    model: str
    short_label: str
    total_tokens: int
    input_tokens: int
    output_tokens: int
    cache_tokens: int
    is_active: bool
    recent_delta: int


@dataclass(frozen=True)
class TokenIslandSummary:
    today_total: int
    session_total: int
    live_tokens_per_min: int
    recent_delta: int
    active_model: str | None
    active_model_short: str
    cache_hit_ratio: float
    is_live: bool
    has_data: bool
    top_models: tuple[TokenIslandModelRow, ...] = ()


@dataclass(frozen=True)
class _NormalizedEntry:
    model: str
    model_key: str
    source: str
    timestamp: datetime
    local_date: date
    usage: TokenDimensionCounts
    is_live_stream: bool


def _local_tz() -> Any:
    return None


def _collect_entries(
    state: MeteredViewState,
    tz: Any,
    *,
    now: datetime,
    local_today: date,
    utc_cutoff: datetime | None = None,
) -> tuple[list[_NormalizedEntry], bool]:
    events = getattr(state, "events", ())
    bills = getattr(state, "official_token_bills", ())
    has_any = bool(events or bills)
    if utc_cutoff is not None and events:
        idx = bisect_left(events, utc_cutoff, key=lambda ev: ev.timestamp)
        ev_slice = events[idx:]
    else:
        ev_slice = events

    acct_provider: dict[str, str] = {
        a.config.account_id: a.config.provider for a in getattr(state, "accounts", ())
    }
    needed_bill_tzs: list[Any] = [tz]
    for bill in bills:
        if isinstance(bill, OfficialDailyBill) and bill.usage.total_tokens > 0:
            btz = billing_tz_for_provider(acct_provider.get(bill.account_id, "")) or tz
            if btz not in needed_bill_tzs:
                needed_bill_tzs.append(btz)

    entries: list[_NormalizedEntry] = []
    proxy_acct_dates: set[tuple[str, str]] = set()
    proxy_triples: set[tuple[str, str, str]] = set()
    log_date_models_by_tz: dict[Any, set[tuple[str, str]]] = {t: set() for t in needed_bill_tzs}

    for ev in ev_slice:
        src = classify_event_source(ev)
        mkey = canonical_model_key(ev.model)
        dedup_key = _normalize_model_for_dedup(ev.model)
        local_dt = ev.timestamp.astimezone(tz)
        local_d = local_dt.date()
        if ev.source == "local_proxy":
            ev_btz = billing_tz_for_provider(ev.provider) or tz
            ev_bdate = ev.timestamp.astimezone(ev_btz).date().isoformat()
            proxy_acct_dates.add((ev_bdate, ev.account_id))
            proxy_triples.add((ev_bdate, ev.account_id, dedup_key))
        else:
            for btz in needed_bill_tzs:
                log_date_models_by_tz[btz].add((ev.timestamp.astimezone(btz).date().isoformat(), dedup_key))
        entries.append(
            _NormalizedEntry(
                model=ev.model,
                model_key=mkey,
                source=src,
                timestamp=ev.timestamp,
                local_date=local_d,
                usage=normalize_breakdown(ev.usage),
                is_live_stream=True,
            )
        )

    for bill in bills:
        if not isinstance(bill, OfficialDailyBill) or bill.usage.total_tokens <= 0:
            continue
        mkey = canonical_model_key(bill.model)
        dedup_mkey = _normalize_model_for_dedup(bill.model)
        btz = billing_tz_for_provider(acct_provider.get(bill.account_id, "")) or tz
        if bill.model.strip().lower() == "all" and (bill.date, bill.account_id) in proxy_acct_dates:
            continue
        if (bill.date, bill.account_id, dedup_mkey) in proxy_triples:
            continue
        if (bill.date, dedup_mkey) in log_date_models_by_tz.get(btz, ()):
            continue
        bill_d = date.fromisoformat(bill.date)
        bill_today_in_tz = now.astimezone(btz).date()
        effective_local_d = min(bill_d, local_today) if bill_d == bill_today_in_tz else bill_d
        local_noon = datetime(
            effective_local_d.year,
            effective_local_d.month,
            effective_local_d.day,
            12,
            0,
            tzinfo=tz,
        )
        if tz is None:
            local_noon = local_noon.astimezone()
        if effective_local_d == local_today:
            now_in_tz = now.astimezone(tz)
            if local_noon > now_in_tz:
                local_noon = now_in_tz
        bill_dt = local_noon.astimezone(UTC)
        entries.append(
            _NormalizedEntry(
                model=bill.model,
                model_key=mkey,
                source="official_bill",
                timestamp=bill_dt,
                local_date=effective_local_d,
                usage=normalize_breakdown(bill.usage),
                is_live_stream=False,
            )
        )
    return entries, has_any


def _filter_by_range(
    entries: list[_NormalizedEntry],
    *,
    range_key: str,
    local_today: date,
    session_started_at: datetime,
) -> list[_NormalizedEntry]:
    if range_key == "session":
        return [e for e in entries if e.is_live_stream and e.timestamp >= session_started_at]
    if range_key == "today":
        return [e for e in entries if e.local_date == local_today]
    days = {"7d": 7, "30d": 30, "90d": 90}.get(range_key, 1)
    cutoff = local_today - timedelta(days=days - 1)
    return [e for e in entries if cutoff <= e.local_date <= local_today]


def _aggregate_models(
    entries: list[_NormalizedEntry],
    *,
    now: datetime,
    sort_key: str,
    recent_window_sec: float,
) -> tuple[TokenDimensionCounts, tuple[ModelTokenStats, ...]]:
    totals = TokenDimensionCounts()
    by_key: dict[str, TokenDimensionCounts] = {}
    display_name: dict[str, str] = {}
    sources_map: dict[str, set[str]] = {}
    last_ts_map: dict[str, datetime] = {}
    recent_map: dict[str, int] = {}

    active_cutoff = now - timedelta(seconds=LIVE_ACTIVE_WINDOW_SECONDS)
    recent_cutoff = now - timedelta(seconds=recent_window_sec)

    for e in entries:
        totals = totals + e.usage
        prev = by_key.get(e.model_key)
        by_key[e.model_key] = e.usage if prev is None else (prev + e.usage)
        if e.model_key not in display_name or len(e.model) > len(display_name[e.model_key]):
            display_name[e.model_key] = e.model
        sources_map.setdefault(e.model_key, set()).add(e.source)
        if e.is_live_stream:
            prev_ts = last_ts_map.get(e.model_key)
            if prev_ts is None or e.timestamp > prev_ts:
                last_ts_map[e.model_key] = e.timestamp
            if e.timestamp >= recent_cutoff:
                recent_map[e.model_key] = recent_map.get(e.model_key, 0) + e.usage.total_tokens

    grand_total = totals.total_tokens
    models: list[ModelTokenStats] = []
    for mkey, usage in by_key.items():
        last_ts = last_ts_map.get(mkey)
        is_active = bool(last_ts is not None and last_ts >= active_cutoff)
        name = display_name[mkey]
        models.append(
            ModelTokenStats(
                model=name,
                model_key=mkey,
                short_label=short_model_label(name),
                sources=tuple(sorted(sources_map.get(mkey, ()))),
                usage=usage,
                share_of_total=(usage.total_tokens / grand_total) if grand_total > 0 else 0.0,
                last_event_at=last_ts,
                is_active=is_active,
                recent_delta_tokens=recent_map.get(mkey, 0),
            )
        )

    def _sort_tuple(item: ModelTokenStats) -> tuple[Any, ...]:
        if sort_key == "input":
            return (-item.usage.input_tokens, -item.usage.total_tokens, item.model_key)
        if sort_key == "output":
            return (-item.usage.output_tokens, -item.usage.total_tokens, item.model_key)
        if sort_key == "cache_read":
            return (-item.usage.cache_read_tokens, -item.usage.total_tokens, item.model_key)
        if sort_key == "recent":
            ts_val = item.last_event_at.timestamp() if item.last_event_at is not None else -1.0
            return (-ts_val, -item.usage.total_tokens, item.model_key)
        return (-item.usage.total_tokens, item.model_key)

    models.sort(key=_sort_tuple)
    return totals, tuple(models)


def _build_buckets(
    entries: list[_NormalizedEntry],
    *,
    range_key: str,
    now_local: datetime,
    tz: Any,
) -> tuple[TokenActivityBucket, ...]:
    specs: list[tuple[str, datetime, datetime, bool]] = []
    if range_key == "session":
        end_utc = now_local.astimezone(UTC).replace(second=0, microsecond=0)
        start_utc = end_utc - timedelta(minutes=29)
        for i in range(30):
            s_utc = start_utc + timedelta(minutes=i)
            s = s_utc.astimezone(tz)
            e = (s_utc + timedelta(minutes=1)).astimezone(tz)
            specs.append((s.strftime("%H:%M"), s, e, i == 29))
        start_bound, end_bound = specs[0][1], specs[-1][2]
    elif range_key == "today":
        today_d = now_local.date()
        if tz is None:
            start_bound = datetime(today_d.year, today_d.month, today_d.day, 0, 0).astimezone()
            next_d = today_d + timedelta(days=1)
            end_bound = datetime(next_d.year, next_d.month, next_d.day, 0, 0).astimezone()
        else:
            start_bound = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
            end_bound = start_bound + timedelta(days=1)
        for h in range(24):
            if tz is None:
                s = datetime(today_d.year, today_d.month, today_d.day, h, 0).astimezone()
                e = s + timedelta(hours=1)
            else:
                s = start_bound + timedelta(hours=h)
                e = s + timedelta(hours=1)
            specs.append((f"{h:02d}:00", s, e, h == now_local.hour))
    else:
        days = {"7d": 7, "30d": 30, "90d": 90}.get(range_key, 7)
        today_start = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
        first_day = today_start - timedelta(days=days - 1)
        for i in range(days):
            s = first_day + timedelta(days=i)
            e = s + timedelta(days=1)
            specs.append((s.strftime("%m-%d"), s, e, i == days - 1))
        start_bound, end_bound = specs[0][1], specs[-1][2]

    bucket_totals = [TokenDimensionCounts() for _ in specs]
    bucket_models: list[dict[str, TokenDimensionCounts]] = [{} for _ in specs]

    start_date = start_bound.date()
    for entry in entries:
        if range_key in ("session", "today"):
            ts_loc = entry.timestamp.astimezone(tz)
            if ts_loc < start_bound or ts_loc >= end_bound:
                continue
            if range_key == "session":
                idx = int((ts_loc - start_bound).total_seconds() // 60)
            else:
                idx = ts_loc.hour
        else:
            idx = (entry.local_date - start_date).days
        if 0 <= idx < len(specs):
            bucket_totals[idx] = bucket_totals[idx] + entry.usage
            bm = bucket_models[idx]
            prev = bm.get(entry.model_key)
            bm[entry.model_key] = entry.usage if prev is None else (prev + entry.usage)

    out: list[TokenActivityBucket] = []
    for idx, (label, s, e, is_cur) in enumerate(specs):
        sorted_bm = tuple(
            sorted(
                bucket_models[idx].items(),
                key=lambda kv: (-kv[1].total_tokens, kv[0]),
            )
        )
        out.append(
            TokenActivityBucket(
                label=label,
                start_at=s,
                end_at=e,
                usage=bucket_totals[idx],
                by_model=sorted_bm,
                is_current=is_cur,
            )
        )
    return tuple(out)


def build_token_stats(
    state: MeteredViewState,
    *,
    range_key: str = "today",
    source_filter: str = "all",
    model_filter: str | None = None,
    sort_key: str = "total",
    now: datetime | None = None,
    session_started_at: datetime | None = None,
    recent_window_sec: float = 15.0,
) -> TokenStatsSnapshot:
    """Aggregate per-model, per-dimension token statistics from ``MeteredViewState``."""
    rk = range_key if range_key in TOKEN_RANGE_KEYS else "today"
    sf = source_filter if source_filter in TOKEN_SOURCE_KEYS else "all"
    sk = sort_key if sort_key in TOKEN_SORT_KEYS else "total"
    current_now = now or datetime.now(UTC)
    tz = _local_tz()
    now_local = current_now.astimezone(tz)
    local_today = now_local.date()
    sess_start = session_started_at or (current_now - timedelta(hours=12))

    if rk == "session":
        utc_cutoff: datetime | None = sess_start - timedelta(seconds=1)
    elif rk == "today":
        utc_cutoff = current_now - timedelta(days=2)
    else:
        days = {"7d": 7, "30d": 30, "90d": 90}.get(rk, 90)
        utc_cutoff = current_now - timedelta(days=days + 2)

    all_entries, has_any = _collect_entries(
        state, tz, now=current_now, local_today=local_today, utc_cutoff=utc_cutoff
    )
    range_entries = _filter_by_range(
        all_entries,
        range_key=rk,
        local_today=local_today,
        session_started_at=sess_start,
    )
    available_sources = tuple(
        key for key in TOKEN_SOURCE_KEYS if key == "all" or any(e.source == key for e in range_entries)
    )
    if sf != "all" and sf not in available_sources:
        sf = "all"
    src_entries = range_entries if sf == "all" else [e for e in range_entries if e.source == sf]

    all_totals, all_models = _aggregate_models(
        src_entries,
        now=current_now,
        sort_key=sk,
        recent_window_sec=recent_window_sec,
    )
    available_models = tuple(m.model_key for m in all_models)
    mf = canonical_model_key(model_filter) if model_filter and model_filter.strip() else None

    focused_entries = src_entries if mf is None else [e for e in src_entries if e.model_key == mf]
    if mf is None:
        totals = all_totals
        models = all_models
    else:
        totals, models = _aggregate_models(
            focused_entries,
            now=current_now,
            sort_key=sk,
            recent_window_sec=recent_window_sec,
        )

    buckets = _build_buckets(focused_entries, range_key=rk, now_local=now_local, tz=tz)

    one_min_ago = current_now - timedelta(seconds=LIVE_RATE_WINDOW_SECONDS)
    active_cutoff = current_now - timedelta(seconds=LIVE_ACTIVE_WINDOW_SECONDS)
    recent_cutoff = current_now - timedelta(seconds=recent_window_sec)
    live_entries = [
        e
        for e in all_entries
        if e.is_live_stream
        and (sf == "all" or e.source == sf)
        and (mf is None or e.model_key == mf)
    ]
    live_tokens_per_min = sum(e.usage.total_tokens for e in live_entries if e.timestamp >= one_min_ago)
    recent_delta = sum(e.usage.total_tokens for e in live_entries if e.timestamp >= recent_cutoff)

    latest_live: _NormalizedEntry | None = None
    for e in live_entries:
        if latest_live is None or e.timestamp > latest_live.timestamp:
            latest_live = e
    live_active = bool(latest_live is not None and latest_live.timestamp >= active_cutoff)
    active_model = latest_live.model if live_active and latest_live is not None else None

    return TokenStatsSnapshot(
        range_key=rk,
        source_filter=sf,
        model_filter=mf,
        sort_key=sk,
        generated_at=current_now,
        session_started_at=sess_start,
        totals=totals,
        all_totals=all_totals,
        models=models,
        all_models=all_models,
        buckets=buckets,
        live_tokens_per_min=live_tokens_per_min,
        live_active=live_active,
        active_model=active_model,
        recent_delta_tokens=recent_delta,
        available_sources=available_sources,
        available_models=available_models,
        has_any_data=has_any,
        log_reader_active=bool(getattr(state, "log_reader_active", False)),
        proxy_running=bool(getattr(state, "proxy_running", False)),
    )


def build_token_island_summary(
    state: MeteredViewState,
    *,
    now: datetime | None = None,
    session_started_at: datetime | None = None,
) -> TokenIslandSummary:
    """Build compact today + session + Top-3 per-model summary for Agent Island."""
    current_now = now or datetime.now(UTC)
    tz = _local_tz()
    local_today = current_now.astimezone(tz).date()
    utc_cutoff = current_now - timedelta(days=2)
    if session_started_at is not None and session_started_at < utc_cutoff:
        utc_cutoff = session_started_at - timedelta(seconds=1)
    entries, _ = _collect_entries(
        state, tz, now=current_now, local_today=local_today, utc_cutoff=utc_cutoff
    )
    today_entries = [e for e in entries if e.local_date == local_today]
    today_totals, today_models = _aggregate_models(
        today_entries, now=current_now, sort_key="total", recent_window_sec=15.0
    )
    sess_total = today_totals.total_tokens
    if session_started_at is not None:
        sess_total = sum(
            e.usage.total_tokens for e in entries if e.is_live_stream and e.timestamp >= session_started_at
        )

    one_min_ago = current_now - timedelta(seconds=LIVE_RATE_WINDOW_SECONDS)
    active_cutoff = current_now - timedelta(seconds=LIVE_ACTIVE_WINDOW_SECONDS)
    recent_cutoff = current_now - timedelta(seconds=15.0)
    live_entries = [e for e in entries if e.is_live_stream]
    live_tpm = sum(e.usage.total_tokens for e in live_entries if e.timestamp >= one_min_ago)
    recent_delta = sum(e.usage.total_tokens for e in live_entries if e.timestamp >= recent_cutoff)
    latest_live: _NormalizedEntry | None = max(live_entries, key=lambda e: e.timestamp, default=None)
    is_live = bool(latest_live is not None and latest_live.timestamp >= active_cutoff)
    active_model = latest_live.model if is_live and latest_live is not None else None

    ordered = sorted(
        today_models,
        key=lambda m: (0 if m.is_active else 1, -m.usage.total_tokens, m.model_key),
    )[:3]
    top_rows = tuple(
        TokenIslandModelRow(
            model=m.model,
            short_label=m.short_label,
            total_tokens=m.usage.total_tokens,
            input_tokens=m.usage.input_tokens,
            output_tokens=m.usage.output_tokens,
            cache_tokens=m.usage.cache_total_tokens,
            is_active=m.is_active,
            recent_delta=m.recent_delta_tokens,
        )
        for m in ordered
    )
    active_short = short_model_label(active_model, 12) if active_model else ""
    return TokenIslandSummary(
        today_total=today_totals.total_tokens,
        session_total=sess_total,
        live_tokens_per_min=live_tpm,
        recent_delta=recent_delta,
        active_model=active_model,
        active_model_short=active_short,
        cache_hit_ratio=today_totals.cache_hit_ratio,
        is_live=is_live,
        has_data=today_totals.total_tokens > 0,
        top_models=top_rows,
    )
