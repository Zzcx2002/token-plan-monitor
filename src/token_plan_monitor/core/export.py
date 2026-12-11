"""Shared CSV/JSON history exporters and redacted diagnostics builder."""
from __future__ import annotations

import csv
import json
import platform
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .. import __version__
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
    if isinstance(value, str) and value.startswith(_CSV_FORMULA_PREFIXES):
        return f"'{value}"
    return value


def export_plan_history_csv(entries: Iterable[Any], path: str | Path) -> int:
    """Export plan HistoryEntry items to UTF-8-SIG CSV for Excel compatibility."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    entry_list = list(entries)
    with target.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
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
    return len(entry_list)


def export_plan_history_json(entries: Iterable[Any], path: str | Path) -> int:
    """Export plan HistoryEntry items to formatted UTF-8 JSON."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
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
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return len(entry_list)


def _dec_str(value: Any) -> str:
    return "" if value is None else str(value)


def export_metered_csv(events: Iterable[Any], path: str | Path) -> int:
    """Export MeteredLedgerEvent items to UTF-8-SIG CSV for Excel compatibility."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    event_list = list(events)
    with target.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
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
    return len(event_list)


def export_metered_json(events: Iterable[Any], path: str | Path) -> int:
    """Export MeteredLedgerEvent items to formatted UTF-8 JSON."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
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
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return len(event_list)
