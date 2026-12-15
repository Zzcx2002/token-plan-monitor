"""Shared CSV/JSON history exporters and redacted diagnostics builder."""
from __future__ import annotations

import csv
import io
import json
import platform
import sys
from bisect import bisect_left
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .. import __version__
from .atomic_io import atomic_write_text
from .history import HistoryEntry
from .history_chart import RANGE_DELTAS, RANGE_KEYS
from .models import datetime_to_iso
from .paths import data_directory, log_directory


def _safe_load_metered_prefs(storage: Any) -> Any:
    loader = getattr(storage, "load_metered_preferences", None)
    if not callable(loader):
        return None
    try:
        return loader()
    except Exception:
        return None


def _safe_load_agent_prefs(storage: Any) -> Any:
    loader = getattr(storage, "load_agent_preferences", None)
    if not callable(loader):
        return None
    try:
        return loader()
    except Exception:
        return None


def build_redacted_diagnostics(
    storage: Any,
    settings: Any,
    metered_prefs: Any = None,
    agent_prefs: Any = None,
) -> str:
    """Build a human-readable diagnostics summary with strictly zero secrets."""
    if metered_prefs is None:
        metered_prefs = _safe_load_metered_prefs(storage)
    if agent_prefs is None:
        agent_prefs = _safe_load_agent_prefs(storage)

    data_dir = getattr(storage, "data_dir", None) or data_directory()
    logs_dir = log_directory()

    effective = settings.effective_accounts() if hasattr(settings, "effective_accounts") else ()
    provider = getattr(settings, "provider", "unknown")
    region = getattr(settings, "region", "unknown")
    refresh_min = getattr(settings, "refresh_minutes", "unknown")

    lines = [
        f"Token Plan Monitor v{__version__}",
        f"OS: {platform.platform()} ({platform.machine()})",
        f"Python: {sys.version.split()[0]}",
        f"Active Plan: provider={provider}, region={region}, accounts={len(effective)}, refresh_minutes={refresh_min}",
    ]

    if metered_prefs is not None:
        acct_count = len(getattr(metered_prefs, "accounts", ()) or ())
        proxy = getattr(metered_prefs, "proxy", None)
        proxy_enabled = bool(getattr(proxy, "enabled", False)) if proxy is not None else False
        proxy_port = getattr(proxy, "port", None) or getattr(proxy, "listen_port", None)
        port_part = f", port={proxy_port}" if proxy_port is not None else ""
        lines.append(f"Metered: accounts={acct_count}, proxy_enabled={proxy_enabled}{port_part}")
    else:
        lines.append("Metered: unavailable")

    if agent_prefs is not None:
        agent_enabled = bool(getattr(agent_prefs, "enabled", False))
        enabled_agents = getattr(agent_prefs, "enabled_agents", ()) or ()
        cooldown = getattr(agent_prefs, "notify_cooldown_seconds", 30)
        lines.append(
            f"Agent Monitor: enabled={agent_enabled}, tracked={len(enabled_agents)}, cooldown={cooldown}s"
        )
    else:
        lines.append("Agent Monitor: unavailable")

    lines.append(f"Data Dir: {data_dir}")
    lines.append(f"Log Dir: {logs_dir}")
    return "\n".join(lines)


_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _csv_cell(value: Any) -> Any:
    if isinstance(value, str):
        stripped = value.lstrip()
        if value.startswith(_CSV_FORMULA_PREFIXES) or (
            stripped and stripped.startswith(_CSV_FORMULA_PREFIXES)
        ):
            return f"'{value}"
    return value


sanitize_csv_cell = _csv_cell


def filter_plan_history_entries(
    entries: Iterable[Any],
    *,
    range_key: str | None = "24h",
    kind: str | None = None,
    plan_type: str | None = None,
    now: datetime | None = None,
) -> list[Any]:
    """Filter plan HistoryEntry items to the active range, plan_type, and window kind."""
    start = end = None
    if range_key is not None:
        key = range_key if range_key in RANGE_DELTAS else RANGE_KEYS[0]
        end = now or datetime.now(UTC)
        start = end - RANGE_DELTAS[key]
    filtered: list[Any] = []
    for entry in entries:
        if start is not None and end is not None and not (start <= entry.queried_at <= end):
            continue
        if plan_type and entry.plan_type != plan_type:
            continue
        if kind:
            matched = tuple(w for w in entry.windows if w.kind == kind)
            if not matched:
                continue
            filtered.append(
                HistoryEntry(
                    queried_at=entry.queried_at,
                    account=entry.account,
                    plan_type=entry.plan_type,
                    windows=matched,
                )
            )
        else:
            filtered.append(entry)
    return filtered


def filter_metered_events(
    events: Iterable[Any],
    *,
    range_key: str | None = "24h",
    account_id: str | None = None,
    now: datetime | None = None,
) -> list[Any]:
    """Filter MeteredLedgerEvent items to the active range and optional account_id."""
    cutoff = None
    if range_key is not None:
        key = range_key if range_key in RANGE_DELTAS else RANGE_KEYS[0]
        current_now = (now or datetime.now(UTC)).astimezone()
        cutoff = current_now - RANGE_DELTAS[key]
    if (
        cutoff is not None
        and isinstance(events, Sequence)
        and len(events) >= 2
        and events[0].timestamp <= events[len(events) // 2].timestamp <= events[-1].timestamp
    ):
        idx = bisect_left(events, cutoff, key=lambda ev: ev.timestamp)
        candidate_events: Iterable[Any] = events[idx:]
    else:
        candidate_events = events
    return [
        ev
        for ev in candidate_events
        if (account_id is None or ev.account_id == account_id)
        and (cutoff is None or ev.timestamp.astimezone() >= cutoff)
    ]


def filter_metered_daily_buckets(
    buckets: Sequence[Any],
    range_days: int,
    *,
    account_id: str | None = None,
    now: datetime | None = None,
) -> list[Any]:
    """Filter ``DailyCostBucket`` items to the trailing ``range_days`` and optional ``account_id``."""
    if range_days <= 0:
        return []
    today = (now or datetime.now(UTC)).astimezone().date()
    cutoff_str = (today - timedelta(days=range_days - 1)).isoformat()
    return [
        bucket
        for bucket in buckets
        if bucket.date >= cutoff_str and (account_id is None or bucket.account_id == account_id)
    ]


def export_plan_history_csv(entries: Iterable[Any], path: str | Path) -> int:
    """Export plan HistoryEntry items to UTF-8-SIG CSV for Excel compatibility."""
    target = Path(path)
    entry_list = list(entries)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow([
        "queried_at",
        "account",
        "plan_type",
        "window_kind",
        "used_percent",
        "remaining_percent",
        "reset_at",
        "used",
        "quota",
        "label",
    ])
    for entry in entry_list:
        q_iso = datetime_to_iso(entry.queried_at)
        for w in entry.windows:
            writer.writerow([
                _csv_cell(c)
                for c in (
                    q_iso,
                    entry.account,
                    entry.plan_type,
                    w.kind,
                    f"{w.used_percent:.2f}",
                    f"{w.remaining_percent:.2f}",
                    datetime_to_iso(w.reset_at) if w.reset_at is not None else "",
                    "" if w.used is None else w.used,
                    "" if w.quota is None else w.quota,
                    w.label or "",
                )
            ])
    atomic_write_text(target, "\ufeff" + buf.getvalue())
    return len(entry_list)


def export_plan_history_json(entries: Iterable[Any], path: str | Path) -> int:
    """Export plan HistoryEntry items to formatted UTF-8 JSON."""
    target = Path(path)
    entry_list = list(entries)
    payload = [
        {
            "queried_at": datetime_to_iso(entry.queried_at),
            "account": entry.account,
            "plan_type": entry.plan_type,
            "windows": [w.to_dict() for w in entry.windows],
        }
        for entry in entry_list
    ]
    atomic_write_text(target, json.dumps(payload, ensure_ascii=False, indent=2))
    return len(entry_list)


def _dec_str(value: Any) -> str:
    return "" if value is None else str(value)


def export_metered_csv(events: Iterable[Any], path: str | Path) -> int:
    """Export MeteredLedgerEvent items to UTF-8-SIG CSV for Excel compatibility."""
    target = Path(path)
    event_list = list(events)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow([
        "timestamp",
        "event_id",
        "account_id",
        "provider",
        "model",
        "input_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "output_tokens",
        "reasoning_tokens",
        "total_tokens",
        "estimated_cost",
        "cache_saved_cost",
        "currency",
        "status_code",
        "latency_ms",
        "source",
    ])
    for ev in event_list:
        u = ev.usage
        writer.writerow([
            _csv_cell(c)
            for c in (
                datetime_to_iso(ev.timestamp),
                ev.event_id,
                ev.account_id,
                ev.provider,
                ev.model,
                u.input_tokens,
                u.cache_read_tokens,
                u.cache_write_tokens,
                u.output_tokens,
                u.reasoning_tokens,
                u.total_tokens,
                _dec_str(ev.estimated_cost),
                _dec_str(ev.cache_saved_cost),
                ev.currency,
                ev.status_code,
                ev.latency_ms,
                ev.source,
            )
        ])
    atomic_write_text(target, "\ufeff" + buf.getvalue())
    return len(event_list)


def export_metered_json(events: Iterable[Any], path: str | Path) -> int:
    """Export MeteredLedgerEvent items to formatted UTF-8 JSON."""
    target = Path(path)
    event_list = list(events)
    payload = [
        {
            "timestamp": datetime_to_iso(ev.timestamp),
            "event_id": ev.event_id,
            "account_id": ev.account_id,
            "provider": ev.provider,
            "model": ev.model,
            "usage": ev.usage.to_dict(),
            "estimated_cost": _dec_str(ev.estimated_cost) or None,
            "cache_saved_cost": _dec_str(ev.cache_saved_cost) or None,
            "currency": ev.currency,
            "status_code": ev.status_code,
            "latency_ms": ev.latency_ms,
            "source": ev.source,
        }
        for ev in event_list
    ]
    atomic_write_text(target, json.dumps(payload, ensure_ascii=False, indent=2))
    return len(event_list)


def export_metered_daily_buckets_csv(
    buckets: Sequence[Any],
    currency_code: str = "USD",
) -> str:
    """Serialize reconciled ``DailyCostBucket`` rows into formula-safe CSV text."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow([
        "date",
        "account_id",
        "currency",
        "status",
        "primary_cost",
        "official_cost",
        "estimated_cost",
        "cache_saved_cost",
        "input_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "output_tokens",
        "reasoning_tokens",
        "total_tokens",
        "requests",
    ])
    for b in buckets:
        u = b.usage
        writer.writerow([
            _csv_cell(b.date),
            _csv_cell(b.account_id),
            _csv_cell(b.currency or currency_code),
            _csv_cell(b.status),
            _csv_cell(_dec_str(b.primary_cost)),
            _csv_cell(_dec_str(b.official_cost)),
            _csv_cell(_dec_str(b.estimated_cost)),
            _csv_cell(_dec_str(b.cache_saved_cost)),
            u.input_tokens,
            u.cache_read_tokens,
            u.cache_write_tokens,
            u.output_tokens,
            u.reasoning_tokens,
            u.total_tokens,
            u.requests,
        ])
    return buf.getvalue()


def export_metered_daily_buckets_json(
    buckets: Sequence[Any],
    *,
    range_days: int,
    currency_code: str = "USD",
    exported_at: datetime | None = None,
) -> str:
    """Serialize reconciled ``DailyCostBucket`` rows and metadata into formatted JSON."""
    payload = {
        "exported_at": datetime_to_iso(exported_at or datetime.now(UTC)),
        "range_days": range_days,
        "currency": currency_code,
        "buckets": [
            {
                "date": b.date,
                "account_id": b.account_id,
                "currency": b.currency or currency_code,
                "status": b.status,
                "primary_cost": _dec_str(b.primary_cost),
                "official_cost": _dec_str(b.official_cost) or None,
                "estimated_cost": _dec_str(b.estimated_cost) or None,
                "cache_saved_cost": _dec_str(b.cache_saved_cost),
                "usage": b.usage.to_dict(),
            }
            for b in buckets
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)
