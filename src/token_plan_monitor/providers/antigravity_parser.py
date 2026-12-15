"""Pure payload parsers for Antigravity Language Server quota responses."""
from __future__ import annotations

import math
import re
from datetime import datetime
from typing import Any

from ..core.models import ParseError, QuotaWindow, UsageSnapshot, parse_reset_time


def _parse_fraction(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    if not math.isfinite(f):
        return None
    return max(0.0, min(1.0, f))


def _parse_reset(raw: Any) -> datetime | None:
    try:
        return parse_reset_time(raw)
    except ParseError:
        return None


def _extract_quota_fraction(obj: dict[str, Any]) -> tuple[float, datetime | None] | None:
    """Extract (remaining_fraction, reset_at), defaulting omitted proto3 0.0 when resetTime exists."""
    reset_at = _parse_reset(obj.get("resetTime"))
    if "remainingFraction" in obj:
        raw_frac = obj["remainingFraction"]
        if raw_frac is None:
            return None
        frac = _parse_fraction(raw_frac)
        if frac is None:
            return None
    elif reset_at is not None and reset_at.timestamp() > 0:
        frac = 0.0
    else:
        return None
    return frac, reset_at


def _is_tighter(
    candidate: tuple[float, datetime | None],
    current: tuple[float, datetime | None] | None,
) -> bool:
    """Deterministic tightness comparison: higher usage wins; ties prefer earlier non-None reset."""
    if current is None:
        return True
    if candidate[0] != current[0]:
        return candidate[0] > current[0]
    if candidate[1] is None:
        return False
    if current[1] is None:
        return True
    return candidate[1] < current[1]


_OPENAI_O_SERIES_RE = re.compile(r"(?:^|[^a-z0-9])o[34](?:$|[^a-z0-9])")


def _classify_model_group(name: str) -> str:
    lower = name.lower()
    if any(k in lower for k in ("claude", "sonnet", "opus", "haiku", "gpt")) or _OPENAI_O_SERIES_RE.search(lower):
        return "claude_gpt"
    if "flash" in lower or "lite" in lower:
        return "gemini_flash"
    return "gemini_pro"


def _extract_model_buckets(configs: list[Any]) -> dict[str, tuple[float, datetime | None]]:
    """Aggregate clientModelConfigs into tightest used_percent per model family."""
    buckets: dict[str, tuple[float, datetime | None]] = {}
    for item in configs:
        if not isinstance(item, dict):
            continue
        quota_info = item.get("quotaInfo")
        if not isinstance(quota_info, dict):
            continue
        parsed = _extract_quota_fraction(quota_info)
        if parsed is None:
            continue
        frac, reset_at = parsed
        used_percent = round(max(0.0, min(100.0, (1.0 - frac) * 100.0)), 2)
        alias = item.get("modelOrAlias")
        alias_model = alias.get("model") if isinstance(alias, dict) else None
        name = str(item.get("label") or alias_model or item.get("model") or "")
        group = _classify_model_group(name)
        candidate = (used_percent, reset_at)
        if _is_tighter(candidate, buckets.get(group)):
            buckets[group] = candidate
    return buckets


def _extract_plan_name(
    plan_info: dict[str, Any] | None,
    user_tier: dict[str, Any] | None = None,
) -> str:
    if isinstance(user_tier, dict):
        tier_name = str(user_tier.get("name") or user_tier.get("description") or "").strip()
        if tier_name:
            return tier_name[:40]
    if isinstance(plan_info, dict):
        raw_name = str(plan_info.get("planName") or plan_info.get("teamsTier") or "").strip()
        if raw_name:
            return raw_name[:40]
    return "Antigravity"


def extract_antigravity_plan_name(payload: dict[str, Any]) -> str | None:
    """Return a non-generic Antigravity tier/plan name from ``GetUserStatus``/summary payload."""
    if not isinstance(payload, dict):
        return None
    raw_user_status = payload.get("userStatus")
    root: dict[str, Any] = raw_user_status if isinstance(raw_user_status, dict) else payload
    raw_plan_status = root.get("planStatus")
    plan_status: dict[str, Any] | None = raw_plan_status if isinstance(raw_plan_status, dict) else None
    raw_plan_info = plan_status.get("planInfo") if plan_status is not None else None
    if not isinstance(raw_plan_info, dict):
        raw_root_plan_info = root.get("planInfo")
        plan_info: dict[str, Any] | None = raw_root_plan_info if isinstance(raw_root_plan_info, dict) else None
    else:
        plan_info = raw_plan_info
    raw_user_tier = root.get("userTier")
    user_tier: dict[str, Any] | None = raw_user_tier if isinstance(raw_user_tier, dict) else None
    name = _extract_plan_name(plan_info, user_tier)
    if not name or name.casefold() == "antigravity":
        return None
    return name


def _has_google_one_credits(user_tier: dict[str, Any] | None) -> bool:
    if not isinstance(user_tier, dict):
        return False
    credits = user_tier.get("availableCredits")
    if not isinstance(credits, list):
        return False
    return any(
        isinstance(item, dict) and str(item.get("creditType") or "").strip().upper() == "GOOGLE_ONE_AI"
        for item in credits
    )


def _build_windows_from_payload(
    *,
    configs: list[Any],
    plan_status: dict[str, Any] | None,
    plan_info: dict[str, Any] | None,
    queried_at: datetime,
    explicit_five_hour: dict[str, Any] | None = None,
    explicit_weekly: dict[str, Any] | None = None,
    user_tier: dict[str, Any] | None = None,
) -> UsageSnapshot | None:
    windows: list[QuotaWindow] = []
    buckets = _extract_model_buckets(configs)

    if explicit_five_hour is not None:
        parsed_5h = _extract_quota_fraction(explicit_five_hour)
        if parsed_5h is not None:
            frac, reset_at = parsed_5h
            windows.append(
                QuotaWindow(
                    kind="five_hour",
                    used_percent=round((1.0 - frac) * 100.0, 2),
                    reset_at=reset_at,
                    label="5 小时",
                )
            )
    elif "gemini_pro" in buckets:
        used_p, reset_at = buckets["gemini_pro"]
        windows.append(QuotaWindow(kind="five_hour", used_percent=used_p, reset_at=reset_at, label="Gemini 主模型"))

    if explicit_weekly is not None:
        parsed_wk = _extract_quota_fraction(explicit_weekly)
        if parsed_wk is not None:
            frac, reset_at = parsed_wk
            windows.append(
                QuotaWindow(
                    kind="weekly",
                    used_percent=round((1.0 - frac) * 100.0, 2),
                    reset_at=reset_at,
                    label="每周",
                )
            )
    elif "claude_gpt" in buckets:
        used_p, reset_at = buckets["claude_gpt"]
        windows.append(QuotaWindow(kind="weekly", used_percent=used_p, reset_at=reset_at, label="Claude · GPT"))

    # Third slot: prefer AI Credits if reported (unless Google One AI tier supersedes legacy Windsurf fields),
    # otherwise fall back to Gemini Flash bucket.
    credits_added = False
    if (
        not _has_google_one_credits(user_tier)
        and isinstance(plan_status, dict)
        and isinstance(plan_info, dict)
    ):
        avail = plan_status.get("availablePromptCredits")
        monthly = plan_info.get("monthlyPromptCredits")
        if (
            not isinstance(avail, bool)
            and not isinstance(monthly, bool)
            and isinstance(avail, (int, float))
            and isinstance(monthly, (int, float))
            and monthly > 0
            and math.isfinite(avail)
            and math.isfinite(monthly)
        ):
            used = max(0.0, float(monthly) - max(0.0, float(avail)))
            used_p = round(min(100.0, used / float(monthly) * 100.0), 2)
            windows.append(
                QuotaWindow(
                    kind="monthly",
                    used_percent=used_p,
                    quota=float(monthly),
                    used=used,
                    label="AI Credits",
                )
            )
            credits_added = True

    if not credits_added and "gemini_flash" in buckets:
        used_p, reset_at = buckets["gemini_flash"]
        windows.append(QuotaWindow(kind="monthly", used_percent=used_p, reset_at=reset_at, label="Gemini Flash"))

    if not windows:
        return None

    return UsageSnapshot(
        plan_type="antigravity_plan",
        queried_at=queried_at,
        windows=tuple(windows),
        plan_name=_extract_plan_name(plan_info, user_tier),
    )


def _is_third_party_group(group: dict[str, Any], buckets: list[Any]) -> bool:
    text = f"{group.get('displayName') or ''} {group.get('description') or ''}".lower()
    if any(k in text for k in ("claude", "gpt", "sonnet", "opus", "haiku")) or _OPENAI_O_SERIES_RE.search(text):
        return True
    return any(
        isinstance(b, dict) and str(b.get("bucketId") or "").strip().lower().startswith("3p")
        for b in buckets
    )


def _bucket_window_kind(bucket: dict[str, Any]) -> str | None:
    win = str(bucket.get("window") or "").strip().lower()
    bid = str(bucket.get("bucketId") or "").strip().lower()
    if win in ("5h", "five_hour", "5_hour") or "5h" in bid:
        return "five_hour"
    if win in ("weekly", "week", "7d") or "weekly" in bid:
        return "weekly"
    return None


def _pick_tighter(
    current: tuple[float, datetime | None] | None,
    candidate: tuple[float, datetime | None],
) -> tuple[float, datetime | None]:
    return candidate if current is None or _is_tighter(candidate, current) else current


def _collect_group_buckets(groups: list[Any]) -> dict[str, Any]:
    primary_5h: tuple[float, datetime | None] | None = None
    primary_weekly: tuple[float, datetime | None] | None = None
    tp_5h: tuple[float, datetime | None] | None = None
    tp_weekly: tuple[float, datetime | None] | None = None
    third_party_buckets: list[tuple[float, datetime | None]] = []
    has_third_party = False

    for group in groups:
        if not isinstance(group, dict):
            continue
        buckets = group.get("buckets")
        if not isinstance(buckets, list):
            continue
        is_3p = _is_third_party_group(group, buckets)
        if is_3p:
            has_third_party = True
        for bucket in buckets:
            if not isinstance(bucket, dict):
                continue
            parsed = _extract_quota_fraction(bucket)
            if parsed is None:
                continue
            frac, reset_at = parsed
            entry = (round(max(0.0, min(100.0, (1.0 - frac) * 100.0)), 2), reset_at)
            kind = _bucket_window_kind(bucket)
            if is_3p:
                third_party_buckets.append(entry)
                if kind == "five_hour":
                    tp_5h = _pick_tighter(tp_5h, entry)
                elif kind == "weekly":
                    tp_weekly = _pick_tighter(tp_weekly, entry)
            elif kind == "five_hour":
                primary_5h = _pick_tighter(primary_5h, entry)
            elif kind == "weekly":
                primary_weekly = _pick_tighter(primary_weekly, entry)

    return {
        "primary_5h": primary_5h,
        "primary_weekly": primary_weekly,
        "tp_5h": tp_5h,
        "tp_weekly": tp_weekly,
        "third_party_buckets": third_party_buckets,
        "has_third_party": has_third_party,
    }


def _build_summary_windows(collected: dict[str, Any]) -> list[QuotaWindow]:
    primary_5h = collected["primary_5h"]
    primary_weekly = collected["primary_weekly"]
    tp_5h = collected["tp_5h"]
    tp_weekly = collected["tp_weekly"]
    third_party_buckets = collected["third_party_buckets"]
    has_third_party = collected["has_third_party"]

    def _tightest_3p() -> QuotaWindow:
        tightest = third_party_buckets[0]
        for candidate in third_party_buckets[1:]:
            if _is_tighter(candidate, tightest):
                tightest = candidate
        return QuotaWindow(kind="monthly", used_percent=tightest[0], reset_at=tightest[1], label="Claude · GPT")

    windows: list[QuotaWindow] = []
    if primary_5h is not None or primary_weekly is not None:
        if primary_5h is not None:
            windows.append(QuotaWindow(
                kind="five_hour", used_percent=primary_5h[0], reset_at=primary_5h[1],
                label="Gemini 5 小时" if has_third_party else "5 小时",
            ))
        if primary_weekly is not None:
            windows.append(QuotaWindow(
                kind="weekly", used_percent=primary_weekly[0], reset_at=primary_weekly[1],
                label="Gemini 每周" if has_third_party else "每周",
            ))
        if third_party_buckets:
            windows.append(_tightest_3p())
    elif third_party_buckets:
        if tp_5h is not None:
            windows.append(QuotaWindow(
                kind="five_hour", used_percent=tp_5h[0], reset_at=tp_5h[1], label="Claude · GPT 5 小时",
            ))
        if tp_weekly is not None:
            windows.append(QuotaWindow(
                kind="weekly", used_percent=tp_weekly[0], reset_at=tp_weekly[1], label="Claude · GPT 每周",
            ))
        if not windows:
            windows.append(_tightest_3p())
    return windows


def _parse_quota_summary_groups(
    groups: list[Any],
    queried_at: datetime,
    *,
    plan_info: dict[str, Any] | None = None,
    user_tier: dict[str, Any] | None = None,
) -> UsageSnapshot | None:
    windows = _build_summary_windows(_collect_group_buckets(groups))
    if not windows:
        return None
    return UsageSnapshot(
        plan_type="antigravity_plan",
        queried_at=queried_at,
        windows=tuple(windows),
        plan_name=_extract_plan_name(plan_info, user_tier),
    )


def parse_antigravity_quota_summary(payload: dict[str, Any], queried_at: datetime) -> UsageSnapshot | None:
    if not isinstance(payload, dict):
        return None
    if isinstance(payload.get("response"), dict):
        summary = payload["response"]
    elif isinstance(payload.get("quotaSummary"), dict):
        summary = payload["quotaSummary"]
    else:
        summary = payload
    plan_status = summary.get("planStatus") if isinstance(summary.get("planStatus"), dict) else None
    plan_info = summary.get("planInfo") if isinstance(summary.get("planInfo"), dict) else None
    user_tier = summary.get("userTier") if isinstance(summary.get("userTier"), dict) else None
    groups = summary.get("groups")
    if isinstance(groups, list):
        grouped_snap = _parse_quota_summary_groups(
            groups,
            queried_at,
            plan_info=plan_info,
            user_tier=user_tier,
        )
        if grouped_snap is not None:
            return grouped_snap
    configs = summary.get("clientModelConfigs")
    if not isinstance(configs, list):
        configs = summary.get("modelQuotas") if isinstance(summary.get("modelQuotas"), list) else []
    five_h = summary.get("fiveHourQuota") if isinstance(summary.get("fiveHourQuota"), dict) else None
    weekly = summary.get("weeklyQuota") if isinstance(summary.get("weeklyQuota"), dict) else None
    return _build_windows_from_payload(
        configs=configs,
        plan_status=plan_status,
        plan_info=plan_info,
        queried_at=queried_at,
        explicit_five_hour=five_h,
        explicit_weekly=weekly,
        user_tier=user_tier,
    )


def parse_antigravity_user_status(payload: dict[str, Any], queried_at: datetime) -> UsageSnapshot | None:
    if not isinstance(payload, dict):
        return None
    raw_user_status = payload.get("userStatus")
    user_status: dict[str, Any] = raw_user_status if isinstance(raw_user_status, dict) else payload
    cascade = user_status.get("cascadeModelConfigData")
    configs = cascade.get("clientModelConfigs") if isinstance(cascade, dict) else []
    if not isinstance(configs, list):
        configs = []
    raw_plan_status = user_status.get("planStatus")
    plan_status: dict[str, Any] | None = raw_plan_status if isinstance(raw_plan_status, dict) else None
    raw_plan_info = plan_status.get("planInfo") if plan_status is not None else None
    plan_info: dict[str, Any] | None = raw_plan_info if isinstance(raw_plan_info, dict) else None
    if plan_info is None:
        raw_root_plan_info = user_status.get("planInfo")
        if isinstance(raw_root_plan_info, dict):
            plan_info = raw_root_plan_info
    raw_user_tier = user_status.get("userTier")
    user_tier: dict[str, Any] | None = raw_user_tier if isinstance(raw_user_tier, dict) else None
    return _build_windows_from_payload(
        configs=configs,
        plan_status=plan_status,
        plan_info=plan_info,
        queried_at=queried_at,
        user_tier=user_tier,
    )


def parse_antigravity_model_configs(payload: dict[str, Any], queried_at: datetime) -> UsageSnapshot | None:
    if not isinstance(payload, dict):
        return None
    configs = payload.get("clientModelConfigs")
    if not isinstance(configs, list):
        return None
    return _build_windows_from_payload(
        configs=configs,
        plan_status=None,
        plan_info=None,
        queried_at=queried_at,
    )
