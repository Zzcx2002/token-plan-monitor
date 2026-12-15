from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from ..agent.presentation import agent_hover_line, agent_menu_lines
from .alerts import AlertEvent
from .history_chart import ChartGeometry, ChartSample
from .models import WINDOW_ORDER, MonitorViewState, QuotaWindow, WindowTrend
from .trends import MIN_RATE_PERCENT_PER_HOUR

if TYPE_CHECKING:
    from ..agent.activity import AgentActivitySnapshot

WINDOW_LABELS = {"five_hour": "5 小时", "weekly": "每周", "monthly": "每月"}
STATUS_LABELS = {
    "empty": "暂无数据",
    "unconfigured": "尚未连接",
    "ok": "数据正常",
    "stale": "刷新失败",
    "error": "查询失败",
}
PLAN_LABELS = {
    "agent_plan": "Agent Plan",
    "coding_plan": "Coding Plan",
    "token_plan": "Token Plan",
    "antigravity_plan": "Antigravity",
    "codex_plan": "Codex",
}


def window_label(window_or_kind: QuotaWindow | QuotaReading | str) -> str:
    """Return custom bucket label when present, else standard period label."""
    if isinstance(window_or_kind, QuotaReading):
        window_or_kind = window_or_kind.window
    if isinstance(window_or_kind, QuotaWindow):
        if window_or_kind.label:
            return window_or_kind.label
        return WINDOW_LABELS.get(window_or_kind.kind, window_or_kind.kind)
    return WINDOW_LABELS.get(window_or_kind, window_or_kind)


def status_text(state: MonitorViewState) -> str:
    if state.is_refreshing:
        return "正在重试…" if state.status in ("stale", "error") else "正在刷新…"
    if state.status == "ok" and state.snapshot_from_cache:
        return "待核验"
    return STATUS_LABELS.get(state.status, state.status)


def state_tone(state: MonitorViewState) -> str:
    return quota_display(state).tone


def _windows(state: MonitorViewState) -> dict[str, QuotaWindow]:
    if state.snapshot is None:
        return {}
    return {window.kind: window for window in state.snapshot.windows}


def display_remaining(window: QuotaWindow) -> float:
    """Remaining percent clamped for DISPLAY only.

    The model keeps the reported value: overage pushes used past quota and
    remaining goes negative. Charts clamp for drawing, alerts and trends read
    the raw number; text surfaces use this so the UI never shows "剩余 -3.2%".
    """
    return remaining_percent(window.used_percent)


def remaining_percent(used_percent: float) -> float:
    return max(0.0, min(100.0, 100 - used_percent))


def compact_remaining(state: MonitorViewState, kind: str) -> str:
    window = _windows(state).get(kind)
    return f"{display_remaining(window):.1f}%" if window is not None else "—"


def primary_action(state: MonitorViewState) -> tuple[str, str]:
    if state.status == "unconfigured":
        return "连接账号", "check-credentials"
    if state.error_category in ("authentication", "configuration"):
        return "检查凭据", "check-credentials"
    if state.is_refreshing:
        return status_text(state), "refresh"
    if state.status in ("stale", "error"):
        return "重试", "refresh"
    return "立即刷新", "refresh"


HEADROOM_LEVELS = ("abundant", "steady", "tight", "critical")


def headroom_level(window: QuotaWindow, tone: str, risk: str = "",
                   threshold_percent: float = 10.0) -> str:
    """Classify remaining quota into a 4-tier visual headroom spectrum."""
    remaining = display_remaining(window)
    if tone == "error" or remaining <= 0.0:
        return "critical"
    if window.remaining_percent < threshold_percent or (tone == "warning" and risk == "偏低"):
        return "critical"
    if risk == "重置待确认" or remaining < 30.0:
        return "tight"
    if remaining < 60.0:
        return "steady"
    return "abundant"


def headroom_for_reading(row: QuotaReading, threshold_percent: float = 10.0) -> str:
    if row.headroom in HEADROOM_LEVELS:
        return row.headroom
    return headroom_level(row.window, row.tone, row.risk, threshold_percent)


@dataclass(frozen=True)
class QuotaReading:
    window: QuotaWindow
    value: str
    risk: str
    tone: str
    reset: str
    forecast: str
    trend: WindowTrend | None
    headroom: str = ""

    @property
    def kind(self) -> str:
        return self.window.kind

    @property
    def summary(self) -> str:
        return " · ".join(part for part in (self.risk, self.reset, self.forecast) if part)


@dataclass(frozen=True)
class QuotaDisplay:
    readings: tuple[QuotaReading, ...]
    status: str
    updated: str
    tone: str
    action: str
    command: str
    action_enabled: bool
    alert_threshold_percent: float = 10.0


def quota_display(state: MonitorViewState, now: datetime | None = None) -> QuotaDisplay:
    now = now or datetime.now(UTC)
    historical = state.snapshot_from_cache or state.status == "stale"
    windows = _windows(state)
    trends = {trend.kind: trend for trend in state.trends}
    readings = []
    for kind in WINDOW_ORDER:
        if kind not in windows:
            continue
        window = windows[kind]
        reset_at = window.reset_at
        reset_pending = reset_at is not None and reset_at <= now
        reset = reset_countdown(reset_at, now) if reset_at and not reset_pending else ""
        risk, tone = "", "neutral"
        value = f"{display_remaining(window):.1f}%"
        if reset_pending:
            risk, tone = "重置待确认", "warning"
        elif window.remaining_percent <= 0:
            risk, tone = "已耗尽", "error"
        elif window.remaining_percent < state.alert_threshold_percent:
            risk, tone = "偏低", "warning"
            if round(window.remaining_percent, 1) == state.alert_threshold_percent:
                value = f"<{state.alert_threshold_percent}%"
        trend = trends.get(kind) if not historical and not reset_pending and state.status == "ok" else None
        forecast = ""
        if trend and trend.exhausted_at:
            exhausted_at = trend.exhausted_at
            if exhausted_at <= now:
                trend = replace(trend, exhausted_at=None, resets_before_exhaustion=None)
            elif trend.resets_before_exhaustion is False:
                forecast = f"预计 {_short_time(exhausted_at, now)} 耗尽"
        headroom = headroom_level(window, tone, risk, state.alert_threshold_percent)
        readings.append(QuotaReading(window, value, risk, tone, reset, forecast, trend, headroom))

    updated = ""
    if state.snapshot:
        stamp = state.snapshot.queried_at.astimezone().strftime("%m-%d %H:%M")
        previous = historical or any(row.risk == "重置待确认" for row in readings)
        updated = f"{'上次记录' if previous else '更新于'} {stamp}"
    tone = state.status if state.status in ("unconfigured", "error") else "ok"
    if state.status == "stale" or state.snapshot_from_cache or any(row.risk for row in readings):
        tone = "warning"
    status = status_text(state)
    if status == STATUS_LABELS["ok"] and any(row.risk == "重置待确认" for row in readings):
        status = "周期待核验"
    action, command = primary_action(state)
    return QuotaDisplay(tuple(readings), status, updated, tone, action, command,
                        command != "refresh" or not state.is_refreshing,
                        float(state.alert_threshold_percent))


def card_shows_updated(state: MonitorViewState, display: QuotaDisplay | None = None) -> bool:
    """Only surface timestamps on the compact card when data is stale, cached, or pending reset."""
    display = display or quota_display(state)
    if not display.updated:
        return False
    return (
        state.status in ("stale", "error")
        or state.snapshot_from_cache
        or any(row.risk == "重置待确认" for row in display.readings)
    )


def detail_caption(row: QuotaReading, unit_label: str) -> str:
    """Concise inline detail summary without filler strings like '未知' or '仅提供百分比'."""
    parts = [part for part in (row.risk, row.reset) if part]
    window = row.window
    if window.quota is not None and window.used is not None:
        rem_abs = max(0.0, window.quota - window.used)
        parts.append(f"剩 {format_number(rem_abs)} / {format_number(window.quota)} {unit_label}")
    return " · ".join(parts)


def lowest_windows(state: MonitorViewState) -> frozenset[str]:
    """Kinds sitting at the lowest remaining percentage of the snapshot.

    Shared by the desktop cards on both platforms so the "· 最低" marker
    follows the same rule; empty when there is no snapshot.
    """
    windows = state.snapshot.windows if state.snapshot else ()
    if not windows:
        return frozenset()
    lowest = min(window.remaining_percent for window in windows)
    return frozenset(window.kind for window in windows
                     if window.remaining_percent == lowest)


def card_title(state: MonitorViewState) -> str:
    """Desktop-card title: account label or provider plus active plan/tier when known."""
    account_label = (state.account_label or "").strip()
    if state.snapshot is None:
        return account_label or state.provider_label
    plan = state.snapshot.plan_name or PLAN_LABELS.get(
        state.snapshot.plan_type, state.snapshot.plan_type
    )
    if account_label:
        if plan.casefold() in account_label.casefold():
            return account_label
        if account_label.casefold() in plan.casefold():
            return plan
        return f"{account_label} · {plan}"
    if state.provider_label.casefold() in plan.casefold():
        return plan
    return f"{state.provider_label} · {plan}"


def hover_summary(
    state: MonitorViewState,
    display: QuotaDisplay | None = None,
    *,
    agent_snapshot: AgentActivitySnapshot | None = None,
) -> str:
    display = display or quota_display(state)
    heading = f"{card_title(state)} · {display.status}"
    if display.readings:
        detail = " · ".join(
            f"{window_label(row)} 剩余 {row.value}{' ' + row.risk if row.risk else ''}"
            for row in display.readings
        )
        text = f"{heading}\n{detail}\n{display.updated}"
    elif state.status == "unconfigured":
        text = f"{heading}\n打开设置以查询容量"
    elif state.is_refreshing:
        text = f"{heading}\n正在获取最新容量"
    elif state.status == "error":
        text = f"{heading}\n可右键重试或打开详情"
    else:
        text = f"{heading}\n尚未获取容量数据"
    agent_line = agent_hover_line(agent_snapshot)
    return f"{text}\n{agent_line}" if agent_line else text


def truncate_utf16(text: str, max_units: int = 127) -> str:
    encoded = text.encode("utf-16-le")
    if len(encoded) <= max_units * 2:
        return text
    return encoded[: max_units * 2].decode("utf-16-le", errors="ignore")


def tray_tooltip(
    state: MonitorViewState,
    display: QuotaDisplay | None = None,
    *,
    agent_snapshot: AgentActivitySnapshot | None = None,
) -> str:
    return truncate_utf16(hover_summary(state, display, agent_snapshot=agent_snapshot))


def menu_context_line(state: MonitorViewState, display: QuotaDisplay | None = None) -> str:
    display = display or quota_display(state)
    if not display.updated:
        return f"状态：{display.status}"
    return f"{display.status} · {display.updated}"


def menu_window_line(row: QuotaReading) -> str:
    parts = [f"{window_label(row)}：剩余 {row.value}"]
    if row.risk:
        parts.append(row.risk)
    parts.append(f"已用 {row.window.used_percent:.1f}%")
    return " · ".join(parts)


def menu_lines(
    state: MonitorViewState,
    *,
    agent_snapshot: AgentActivitySnapshot | None = None,
) -> tuple[str, ...]:
    display = quota_display(state)
    lines = [menu_context_line(state, display), *(menu_window_line(row) for row in display.readings)]
    lines.extend(agent_menu_lines(agent_snapshot))
    return tuple(lines)


def format_datetime(value: datetime) -> str:
    return value.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def format_number(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:.3f}".rstrip("0").rstrip(".")


def reset_countdown(value: datetime | None, now: datetime | None = None) -> str:
    """Human-friendly countdown until ``value``, or empty string when unknown/past."""
    if value is None:
        return ""
    seconds = (value - (now or datetime.now(UTC))).total_seconds()
    if seconds <= 0:
        return ""
    total_minutes = int(seconds // 60)
    if total_minutes < 1:
        return "不到 1 分钟后重置"
    if total_minutes < 60:
        return f"{total_minutes} 分钟后重置"
    total_hours, mins = divmod(total_minutes, 60)
    if total_hours < 24:
        return f"{total_hours} 小时 {mins} 分钟后重置" if mins else f"{total_hours} 小时后重置"
    days, hours = divmod(total_hours, 24)
    return f"{days} 天 {hours} 小时后重置" if hours else f"{days} 天后重置"


def _short_time(value: datetime, now: datetime | None = None) -> str:
    local = value.astimezone()
    if local.date() != (now or datetime.now(UTC)).astimezone().date():
        return local.strftime("%m-%d %H:%M")
    return local.strftime("%H:%M")


def alert_notification(event: AlertEvent, provider_name: str) -> tuple[str, str]:
    """Title and body for a system notification; the single copy source for
    every platform's notifier."""
    label = event.window_label or WINDOW_LABELS.get(event.kind, event.kind)
    account_label = (event.account_label or "").strip()
    if account_label:
        plan_text = event.plan_name or PLAN_LABELS.get(event.plan_type, event.plan_type)
        if plan_text and plan_text.casefold() not in account_label.casefold():
            source_prefix = f"{account_label} · {plan_text}"
        else:
            source_prefix = account_label
    else:
        source_prefix = provider_name
    shown = max(0.0, min(100.0, event.remaining_percent))
    if event.category == "reset":
        title = f"{source_prefix} · {label}窗口已重置"
        body = f"剩余回到 {shown:.1f}%，新周期开始。"
    else:
        title = f"{source_prefix} · {label}额度偏低"
        body = f"剩余 {shown:.1f}%，低于阈值 {event.threshold_percent}%。"
    if event.exhausted_at is not None:
        body += f" 预计 {_short_time(event.exhausted_at)} 耗尽"
        if event.resets_before_exhaustion is False:
            body += "（早于重置）"
        body += "。"
    return title, body


def trend_line(trend: WindowTrend | None, window: QuotaWindow, unit_label: str) -> str:
    """One honest caption line per window. Empty string hides the line (no
    history at all); thin evidence and idle consumption say so in words, and
    every prediction is marked 预计/约 -- never a fabricated absolute."""
    if trend is None:
        return ""
    if trend.percent_per_hour is None:
        return "记录不足，持续使用后可预测"
    if trend.percent_per_hour <= MIN_RATE_PERCENT_PER_HOUR:
        return "近期无消耗"
    rate_text = f"消耗约 {trend.percent_per_hour:.1f}%/小时"
    if trend.absolute_per_hour is not None:
        rate_text += f"（约 {format_number(trend.absolute_per_hour)} {unit_label}/小时）"
    if trend.exhausted_at is None:
        return rate_text
    if trend.resets_before_exhaustion:
        return rate_text + " · 预计重置前不会耗尽"
    line = rate_text + f" · 预计 {_short_time(trend.exhausted_at)} 耗尽"
    if window.reset_at is not None:
        line += f"（早于 {_short_time(window.reset_at)} 重置）"
    return line


# --- History window ----------------------------------------------------------
# Single copy source for the 用量历史 window, same rules as trend_line: values
# lead, predictions stay marked, and percent-only plans never gain a
# fabricated absolute amount.

HISTORY_WINDOW_TITLE = "用量历史"
HISTORY_RANGE_LABELS = {"24h": "24小时", "7d": "7天", "30d": "30天", "90d": "90天"}
HISTORY_EMPTY_UNCONFIGURED = "请先连接账号，成功查询后此处展示用量曲线。"
HISTORY_EMPTY_NO_DATA = "尚无历史记录：成功查询一次后开始记录。"
HISTORY_THIN = "记录不足，持续使用后此处显示曲线。"
HISTORY_THRESHOLD_LABEL = "告警线"
HISTORY_RESET_LABEL = "重置"
HISTORY_TABLE_TITLE = "数据列表"
HISTORY_TABLE_COLLAPSE = "收起数据列表"
HISTORY_TABLE_HEADERS = {"time": "时间", "remaining": "剩余 %", "percent": "已用 %", "absolute": "绝对值"}


def window_labels_for_state(state: MonitorViewState) -> dict[str, str]:
    labels = dict(WINDOW_LABELS)
    for row in state.history:
        for w in row.windows:
            if w.label:
                labels[w.kind] = w.label
    if state.snapshot:
        for w in state.snapshot.windows:
            if w.label:
                labels[w.kind] = w.label
    return labels


def history_chart_title(kind: str, label: str | None = None) -> str:
    return f"{label or WINDOW_LABELS[kind]} · 剩余 %"


def history_plans(state: MonitorViewState) -> tuple[str, ...]:
    current = (state.snapshot.plan_type,) if state.snapshot else ()
    return tuple(dict.fromkeys((*current, *(row.plan_type for row in reversed(state.history)))))


def history_windows(state: MonitorViewState, plan: str | None) -> tuple[str, ...]:
    kinds = {window.kind for row in state.history if row.plan_type == plan for window in row.windows}
    if state.snapshot and state.snapshot.plan_type == plan:
        kinds.update(window.kind for window in state.snapshot.windows)
    return tuple(kind for kind in WINDOW_ORDER if kind in kinds)


def history_coverage(geometry: ChartGeometry) -> str:
    if not geometry.samples:
        return "所选时段没有这个周期的记录。"
    first = history_table_time(geometry.samples[0].queried_at)
    last = history_table_time(geometry.samples[-1].queried_at)
    span = f"{first} – {last}" if first != last else first
    return f"记录 {span} · {geometry.sample_count} 次采样"


def history_context_line(state: MonitorViewState, plan: str | None = None) -> str:
    parts = [state.provider_label, state.region, state.account_label or "当前账号"]
    plans = history_plans(state)
    plan = plan or (plans[0] if plans else None)
    if plan:
        parts.append(PLAN_LABELS.get(plan, plan))
    # "更新于" names the data's age, not the last attempt: a failed refresh
    # keeps the previous snapshot, and labelling it with the failure time
    # disagreed with the tray menu (menu_context_line) for the same state.
    updated = max((row.queried_at for row in state.history if row.plan_type == plan),
                  default=None)
    if (state.snapshot and state.snapshot.plan_type == plan
            and (updated is None or state.snapshot.queried_at > updated)):
        updated = state.snapshot.queried_at
    if updated:
        parts.append(f"更新于 {format_datetime(updated)}")
    elif state.last_attempt_at:
        parts.append(f"上次尝试 {format_datetime(state.last_attempt_at)}")
    else:
        parts.append(status_text(state))
    return " · ".join(parts)


def history_empty_text(state: MonitorViewState, empty_reason: str | None) -> str:
    if state.status == "unconfigured":
        return HISTORY_EMPTY_UNCONFIGURED
    if empty_reason == "thin":
        return HISTORY_THIN
    return HISTORY_EMPTY_NO_DATA


def history_axis_time(value: datetime, range_key: str) -> str:
    local = value.astimezone()
    return local.strftime("%H:%M" if range_key == "24h" else "%m-%d")


def history_table_time(value: datetime) -> str:
    return value.astimezone().strftime("%m-%d %H:%M")


def history_threshold_label(threshold_percent: float) -> str:
    return f"{HISTORY_THRESHOLD_LABEL} · 剩余 {threshold_percent:.0f}%"


def history_absolute_header(unit_label: str) -> str:
    return f"{HISTORY_TABLE_HEADERS['absolute']}（{unit_label}）"


def history_tooltip_lines(sample: ChartSample, unit_label: str) -> tuple[str, ...]:
    """Value leads, label follows; the absolute line appears ONLY when this
    sample reported both quota and used -- never a fabricated amount."""
    lines = [
        f"剩余 {remaining_percent(sample.used_percent):.1f}% · 已用 {sample.used_percent:.1f}%",
        history_table_time(sample.queried_at),
    ]
    if sample.quota is not None and sample.used is not None:
        lines.append(
            f"{unit_label} {format_number(sample.used)} / {format_number(sample.quota)}"
        )
    return tuple(lines)


def history_chart_accessibility(
    kind: str, latest: ChartSample | None, range_key: str
) -> str:
    label = (
        f"{WINDOW_LABELS[kind]}剩余百分比曲线，范围{HISTORY_RANGE_LABELS[range_key]}"
    )
    if latest is None:
        return label + "，暂无记录"
    return label + f"，最新剩余 {remaining_percent(latest.used_percent):.1f}%"
