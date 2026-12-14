"""Pure parsers for Codex subscription rate-limit payloads (app-server RPC and session JSONL)."""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from ..core.models import ParseError, QuotaWindow, UsageSnapshot, parse_reset_time
from .http_common import optional_number

_PLAN_TYPE_LABELS: dict[str, str] = {
    "plus": "Codex Plus",
    "pro": "Codex Pro",
    "ultra": "Codex Ultra",
    "max": "Codex Max",
    "team": "Codex Team",
    "business": "Codex Business",
    "enterprise": "Codex Enterprise",
    "edu": "Codex Edu",
    "lite": "Codex Lite",
    "go": "Codex Go",
    "free": "Codex Free",
}


def _format_codex_plan_name(plan_type: Any) -> str:
    if not isinstance(plan_type, str):
        return "Codex"
    cleaned = plan_type.strip()
    if not cleaned:
        return "Codex"
    mapped = _PLAN_TYPE_LABELS.get(cleaned.lower())
    if mapped:
        return mapped
    if cleaned.isascii() and cleaned.islower():
        return f"Codex {cleaned.title()}"
    return f"Codex {cleaned}"


def _format_window_label(minutes: float, expected_minutes: int) -> str | None:
    if abs(minutes - expected_minutes) <= 5:
        return None
    whole = int(round(minutes))
    if whole <= 0:
        return None
    if whole >= 1440 and whole % 1440 == 0:
        return f"{whole // 1440} 天"
    if whole >= 60 and whole % 60 == 0:
        return f"{whole // 60} 小时"
    return f"{whole} 分钟"


def _has_valid_window(rl: Mapping[str, Any]) -> bool:
    return (
        _extract_window(rl.get("primary"), "five_hour", 300) is not None
        or _extract_window(rl.get("secondary"), "weekly", 10080) is not None
    )


def _unwrap_rate_limits(raw: Mapping[str, Any]) -> Mapping[str, Any] | None:
    if isinstance(raw.get("result"), Mapping):
        raw = raw["result"]
    by_id = raw.get("rateLimitsByLimitId")
    if isinstance(by_id, Mapping) and by_id:
        if isinstance(by_id.get("codex"), Mapping) and _has_valid_window(by_id["codex"]):
            return by_id["codex"]
        for val in by_id.values():
            if isinstance(val, Mapping) and _has_valid_window(val):
                return val
    for key in ("rateLimits", "rate_limits"):
        candidate = raw.get(key)
        if isinstance(candidate, Mapping) and _has_valid_window(candidate):
            return candidate
    payload = raw.get("payload")
    if isinstance(payload, Mapping):
        rl = payload.get("rate_limits") or payload.get("rateLimits")
        if isinstance(rl, Mapping) and _has_valid_window(rl):
            return rl
    if _has_valid_window(raw):
        return raw
    return None


def _extract_window(
    bucket: Any,
    default_kind: str,
    expected_minutes: int,
) -> QuotaWindow | None:
    if not isinstance(bucket, Mapping):
        return None
    used_pct = optional_number(
        bucket.get("used_percent") if "used_percent" in bucket else bucket.get("usedPercent")
    )
    if used_pct is None or used_pct < 0:
        return None
    win_mins = optional_number(
        bucket.get("window_minutes")
        if "window_minutes" in bucket
        else bucket.get("windowDurationMins")
    )
    label = _format_window_label(win_mins, expected_minutes) if win_mins is not None else None
    raw_reset = bucket.get("resets_at") if "resets_at" in bucket else bucket.get("resetsAt")
    try:
        reset_at = parse_reset_time(raw_reset)
    except ParseError:
        reset_at = None
    return QuotaWindow(
        kind=default_kind,
        used_percent=used_pct,
        reset_at=reset_at,
        quota=None,
        used=None,
        label=label,
    )


def parse_codex_rate_limits(raw: Mapping[str, Any], queried_at: datetime) -> UsageSnapshot:
    """Parse Codex ``rateLimits`` / ``rate_limits`` payload into a ``UsageSnapshot``."""
    rl = _unwrap_rate_limits(raw)
    if rl is None:
        raise ParseError("Codex 配额响应缺少有效的限流窗口")
    windows: list[QuotaWindow] = []
    primary = _extract_window(rl.get("primary"), "five_hour", 300)
    if primary is not None:
        windows.append(primary)
    secondary = _extract_window(rl.get("secondary"), "weekly", 10080)
    if secondary is not None:
        windows.append(secondary)
    if not windows:
        raise ParseError("Codex 配额响应缺少有效的限流窗口")
    plan_type = rl.get("plan_type") if "plan_type" in rl else rl.get("planType")
    if plan_type is None:
        for container in (raw, raw.get("result"), raw.get("payload"), raw.get("rateLimits"), raw.get("rate_limits")):
            if isinstance(container, Mapping):
                plan_type = container.get("plan_type") if "plan_type" in container else container.get("planType")
                if plan_type is not None:
                    break
    return UsageSnapshot(
        plan_type="codex_plan",
        plan_name=_format_codex_plan_name(plan_type),
        queried_at=queried_at,
        windows=tuple(windows),
    )


def extract_latest_rate_limits_from_jsonl_lines(
    lines: Iterable[str],
) -> tuple[dict[str, Any], datetime | None] | None:
    """Scan JSONL lines in reverse and return the newest valid ``rate_limits`` dict."""
    buffered = list(lines)
    fallback: tuple[dict[str, Any], datetime | None] | None = None
    for line in reversed(buffered):
        if "rate_limits" not in line:
            continue
        text = line.strip()
        if not text:
            continue
        try:
            obj = json.loads(text)
        except (ValueError, TypeError):
            continue
        if not isinstance(obj, dict):
            continue
        payload = obj.get("payload")
        if obj.get("type") == "event_msg" and isinstance(payload, dict):
            if payload.get("type") != "token_count":
                continue
            rl = payload.get("rate_limits")
        elif isinstance(payload, dict) and isinstance(payload.get("rate_limits"), dict):
            rl = payload.get("rate_limits")
        elif isinstance(obj.get("rate_limits"), dict):
            rl = obj.get("rate_limits")
        else:
            continue

        if not isinstance(rl, dict) or not _has_valid_window(rl):
            continue

        ts: datetime | None = None
        raw_ts = obj.get("timestamp")
        if raw_ts is not None:
            try:
                ts = parse_reset_time(raw_ts)
            except ParseError:
                ts = None

        limit_id = str(rl.get("limit_id") or rl.get("limitId") or "").strip().lower()
        if limit_id in ("", "codex"):
            return rl, ts
        if fallback is None:
            fallback = (rl, ts)
    return fallback
