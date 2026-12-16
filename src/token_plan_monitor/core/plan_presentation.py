"""Shared multi-plan presentation helpers for Windows and macOS surfaces."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from ..agent.presentation import agent_hover_line, agent_menu_entries
from .brand_icons import provider_brand_icon
from .models import (
    PROVIDER_ANTIGRAVITY,
    PROVIDER_BAILIAN,
    PROVIDER_CODEX,
    PROVIDER_VOLCENGINE,
    PROVIDER_XIAOMI_MIMO,
    MonitorViewState,
)
from .plan_profiles import MultiPlanViewState
from .presentation import (
    PLAN_LABELS,
    card_title,
    display_remaining,
    hover_summary,
    menu_context_line,
    menu_window_line,
    quota_display,
    window_label,
)

_SHORT_PROVIDER_PREFIX = {
    PROVIDER_VOLCENGINE: "方舟",
    PROVIDER_BAILIAN: "百炼",
    PROVIDER_ANTIGRAVITY: "",
    PROVIDER_XIAOMI_MIMO: "MiMo",
    PROVIDER_CODEX: "",
}
_COMPACT_TIER_PROVIDERS = frozenset((PROVIDER_ANTIGRAVITY, PROVIDER_CODEX, PROVIDER_XIAOMI_MIMO))
_TIER_KEYWORDS = {
    "ultra": "Ultra",
    "max": "Max",
    "plus": "Plus",
    "pro": "Pro",
    "enterprise": "Enterprise",
    "business": "Business",
    "teams": "Teams",
    "team": "Team",
    "edu": "Edu",
    "lite": "Lite",
    "go": "Go",
    "free": "Free",
}
_TIER_RE = re.compile(r"[A-Za-z0-9]+")


def _extract_compact_tier(plan_name: str | None) -> str:
    if not plan_name:
        return ""
    for token in _TIER_RE.findall(plan_name):
        mapped = _TIER_KEYWORDS.get(token.casefold())
        if mapped:
            return mapped
    return ""


@dataclass(frozen=True)
class PlanSummaryRow:
    """Compact cross-platform summary row for one monitored plan target."""

    target_id: str
    account_id: str
    provider: str
    plan_type: str
    title: str
    short_label: str
    status: str
    tone: str
    lowest_remaining: float | None
    lowest_text: str
    readings_summary: str
    is_active: bool
    is_refreshing: bool


def plan_display_title(state: MonitorViewState, *, compact: bool = False) -> str:
    """Return full or compact display title for a monitored plan target."""
    if not compact:
        return card_title(state)
    plan_key = state.snapshot.plan_type if state.snapshot else (state.plan_type_filter or "")
    plan_part = PLAN_LABELS.get(plan_key, plan_key) if plan_key else ""
    if state.provider in _COMPACT_TIER_PROVIDERS and state.snapshot is not None:
        tier = _extract_compact_tier(state.snapshot.plan_name)
        if tier and plan_part and tier.casefold() not in plan_part.casefold():
            plan_part = f"{plan_part} {tier}"
    label = (state.account_label or "").strip()
    if label:
        if plan_part:
            if plan_part.casefold() in label.casefold():
                return label
            if label.casefold() in plan_part.casefold():
                return plan_part
            return f"{label} · {plan_part}"
        return label
    if plan_part:
        prefix = _SHORT_PROVIDER_PREFIX.get(state.provider, state.provider_label)
        return f"{prefix} {plan_part}".strip() if prefix else plan_part
    return state.provider_label


def plan_short_label(state: MonitorViewState) -> str:
    """Short pill/tab label for multi-plan switchers."""
    return plan_display_title(state, compact=True)


def multi_plan_summary_rows(
    multi: MultiPlanViewState, now: datetime | None = None
) -> tuple[PlanSummaryRow, ...]:
    """Build ordered summary rows for all targets in ``multi``."""
    now = now or datetime.now(UTC)
    active_state = multi.active_state
    active_id = active_state.target_id if active_state is not None else multi.active_target_id
    rows: list[PlanSummaryRow] = []
    for item in multi.items:
        display = quota_display(item, now=now)
        lowest_reading = (
            min(display.readings, key=lambda row: row.window.remaining_percent)
            if display.readings
            else None
        )
        lowest_remaining = (
            display_remaining(lowest_reading.window) if lowest_reading is not None else None
        )
        lowest_text = (
            f"{window_label(lowest_reading)} {lowest_reading.value}"
            if lowest_reading is not None
            else display.status
        )
        readings_summary = (
            " · ".join(f"{window_label(row)} {row.value}" for row in display.readings)
            if display.readings
            else display.status
        )
        plan_type = item.snapshot.plan_type if item.snapshot else (item.plan_type_filter or "")
        rows.append(
            PlanSummaryRow(
                target_id=item.target_id,
                account_id=item.account_id,
                provider=item.provider,
                plan_type=plan_type,
                title=plan_display_title(item, compact=False),
                short_label=plan_short_label(item),
                status=display.status,
                tone=display.tone,
                lowest_remaining=lowest_remaining,
                lowest_text=lowest_text,
                readings_summary=readings_summary,
                is_active=(item.target_id == active_id),
                is_refreshing=item.is_refreshing,
            )
        )
    return tuple(rows)


def multi_plan_hover_summary(
    multi: MultiPlanViewState,
    now: datetime | None = None,
    *,
    agent_snapshot: Any = None,
) -> str:
    """Concise multi-plan tooltip / hover text; delegates single-target states directly."""
    now = now or datetime.now(UTC)
    if len(multi.items) <= 1:
        active = multi.active_state
        if active is not None:
            return hover_summary(active, quota_display(active, now=now), agent_snapshot=agent_snapshot)
        return "尚未连接"
    rows = multi_plan_summary_rows(multi, now=now)
    lines = [f"已监控 {len(rows)} 个套餐"]
    for row in rows[:4]:
        lines.append(f"{row.short_label} · {row.lowest_text}")
    if len(rows) > 4:
        lines.append(f"…另 {len(rows) - 4} 个套餐")
    agent_line = agent_hover_line(agent_snapshot)
    if agent_line:
        lines.append(agent_line)
    return "\n".join(lines)


def multi_plan_menu_entries(
    multi: MultiPlanViewState,
    now: datetime | None = None,
    *,
    agent_snapshot: Any = None,
) -> list[tuple[str, str | None]]:
    """Tray/context-menu summary entries ``(text, brand_icon_id)`` across monitored plan targets."""
    now = now or datetime.now(UTC)
    if len(multi.items) <= 1:
        active = multi.active_state
        if active is not None:
            display = quota_display(active, now=now)
            entries: list[tuple[str, str | None]] = [
                (menu_context_line(active, display), provider_brand_icon(active.provider)),
                *((menu_window_line(row), None) for row in display.readings),
            ]
            entries.extend(agent_menu_entries(agent_snapshot))
            return entries
        return [("状态：尚未连接", None)]
    rows = multi_plan_summary_rows(multi, now=now)
    entries = [
        (f"{'● ' if row.is_active else ''}{row.title}：{row.readings_summary}", provider_brand_icon(row.provider))
        for row in rows
    ]
    entries.extend(agent_menu_entries(agent_snapshot))
    return entries


def multi_plan_menu_lines(
    multi: MultiPlanViewState,
    now: datetime | None = None,
    *,
    agent_snapshot: Any = None,
) -> list[str]:
    """Tray/context-menu summary lines across all monitored plan targets."""
    return [text for text, _ in multi_plan_menu_entries(multi, now=now, agent_snapshot=agent_snapshot)]


def aggregate_tray_tone(
    multi: MultiPlanViewState, now: datetime | None = None
) -> str:
    """Aggregate tray tone across all targets by severity: error > warning > ok > unconfigured."""
    now = now or datetime.now(UTC)
    if not multi.items:
        return "unconfigured"
    if len(multi.items) == 1:
        return quota_display(multi.items[0], now=now).tone
    tones = [quota_display(item, now=now).tone for item in multi.items]
    configured_tones = [tone for tone in tones if tone != "unconfigured"]
    if not configured_tones:
        return "unconfigured"
    if "error" in configured_tones:
        return "error"
    if "warning" in configured_tones:
        return "warning"
    return "ok"


def disambiguate_titles(titles: Sequence[str], hints: Sequence[str] | None = None) -> list[str]:
    """Ensure duplicate labels are strictly unique while keeping 1:1 indices."""
    raw = [str(t) for t in titles]
    counts = Counter(raw)
    if all(c == 1 for c in counts.values()):
        return raw
    norm_hints = [
        (hints[i] or "").strip() if hints is not None and i < len(hints) else ""
        for i in range(len(raw))
    ]
    hint_counts = Counter((t, h) for t, h in zip(raw, norm_hints) if counts[t] > 1 and h)
    used = {t for t, c in counts.items() if c == 1}
    out: list[str] = []
    dup_idx: Counter[str] = Counter()
    for title, h in zip(raw, norm_hints):
        if counts[title] == 1:
            out.append(title)
            continue
        dup_idx[title] += 1
        if h and hint_counts[(title, h)] == 1:
            cand = f"{title} ({h})"
        elif h or hints is not None:
            cand = f"{title} #{dup_idx[title]}"
        elif dup_idx[title] == 1:
            cand = title
        else:
            cand = f"{title} #{dup_idx[title]}"
        n = max(2, dup_idx[title])
        while cand in used:
            cand, n = f"{title} #{n}", n + 1
        used.add(cand)
        out.append(cand)
    return out


def status_tone_role(state: MonitorViewState, display: Any = None) -> tuple[str, str]:
    """Return ``(text, role)`` delegated to :func:`resolved_plan_status`."""
    return resolved_plan_status(state, display)


def resolved_plan_status(state: MonitorViewState, display: Any = None) -> tuple[str, str]:
    """Keep badge label and semantic color aligned across all plan surfaces."""
    display = display or quota_display(state)
    if state.is_refreshing:
        return "刷新中", "info"
    if state.status == "empty":
        return display.status, "muted"
    role = display.tone if display.tone in ("ok", "warning", "error", "info") else "muted"
    if display.status == "数据正常":
        if any(row.tone == "error" for row in display.readings):
            return "额度耗尽", "error"
        if role == "warning" and any(row.risk for row in display.readings):
            return "额度偏低", "warning"
    return display.status, role


_AGGREGATE_STATUS_MAP: dict[str, tuple[str, str]] = {
    "error": ("部分异常", "error"),
    "warning": ("需关注", "warning"),
    "ok": ("数据正常", "ok"),
}


def plan_aggregate_status_meta(
    multi_state: MultiPlanViewState | None,
    *,
    now: datetime | None = None,
) -> tuple[str, str]:
    """Return ``(pill_text, pill_tone)`` summarizing a multi-plan state."""
    if multi_state is None:
        return "未配置", "muted"
    if multi_state.is_refreshing:
        return "正在刷新", "info"
    agg_tone = aggregate_tray_tone(multi_state, now=now)
    return _AGGREGATE_STATUS_MAP.get(agg_tone, ("未配置", "muted"))


def latest_plan_updated_text(multi_state: MultiPlanViewState) -> str:
    """Return the freshest plan's update stamp, or ``""`` when no plan has data.

    Mirrors the single-plan footer format from ``quota_display``
    (``更新于/上次记录 %m-%d %H:%M``): the newest ``queried_at`` across all
    items wins, and a cached or stale snapshot is labelled ``上次记录`` so a
    day-old timestamp cannot pass as fresh. Reads ``snapshot.queried_at``
    directly instead of re-running ``quota_display`` for every item, so the
    all-plans header no longer reuses the active plan's older timestamp.
    """
    latest: tuple[datetime, bool] | None = None
    for item in multi_state.items:
        snapshot = getattr(item, "snapshot", None)
        queried_at = getattr(snapshot, "queried_at", None)
        if not isinstance(queried_at, datetime):
            continue
        historical = bool(getattr(item, "snapshot_from_cache", False)) or (
            getattr(item, "status", None) == "stale"
        )
        if latest is None or queried_at > latest[0]:
            latest = (queried_at, historical)
    if latest is None:
        return ""
    stamp = latest[0].astimezone().strftime("%m-%d %H:%M")
    return f"上次记录 {stamp}" if latest[1] else f"更新于 {stamp}"


def plan_overview_header_meta(
    multi_state: MultiPlanViewState | None,
    *,
    fallback_state: MonitorViewState | None = None,
) -> tuple[str, str]:
    """Return ``(title, subtitle)`` for the multi-plan overview header."""
    if multi_state is not None and multi_state.has_multiple:
        total = len(multi_state.items)
        ok_count = sum(1 for it in multi_state.items if it.status in ("ok", "stale"))
        return f"全部套餐（{total}）", f"已就绪 {ok_count}/{total}"
    active = multi_state.active_state if multi_state is not None else fallback_state
    if active is not None:
        return card_title(active), active.provider_label
    return "套餐用量", ""


def primary_quota_menu_action(
    display: Any,
    multi_state: MultiPlanViewState | None,
    *,
    overview_mode: str | None = None,
    card_plan_mode: str | None = None,
) -> tuple[str, str, bool]:
    """Return ``(label, icon, enabled)`` for tray/card primary quota action."""
    if multi_state is not None and multi_state.has_multiple:
        eff_mode = overview_mode if overview_mode is not None else multi_state.overview_mode
        if eff_mode == "all" or card_plan_mode == "stacked":
            if any(it.status != "unconfigured" for it in multi_state.items):
                return (
                    "刷新中…" if multi_state.is_refreshing else "立即刷新",
                    "refresh",
                    not multi_state.is_refreshing,
                )
            return ("连接账号", "settings", True)
    return (
        display.action,
        "refresh" if display.command == "refresh" else "settings",
        bool(display.action_enabled),
    )
