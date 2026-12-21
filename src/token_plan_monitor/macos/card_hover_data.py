"""Pure Python view-model and geometry computation for the macOS desktop card hover preview."""
from __future__ import annotations

from dataclasses import dataclass

from ..agent.presentation import AgentChip, agent_chips
from ..core.brand_icons import metered_account_brand_icon, provider_brand_icon
from ..core.plan_presentation import (
    latest_plan_updated_text,
    multi_plan_summary_rows,
    plan_display_title,
)
from ..core.presentation import (
    QuotaReading,
    display_remaining,
    headroom_for_reading,
    window_label,
)
from ..metered.presentation import format_currency_pairs, metered_card_view_model

_MAX_ROWS = 4
_MAX_METERED_ROWS = 3


@dataclass(frozen=True)
class CardHoverPlanBarRow:
    """Structured quota reading row with inline headroom progress metadata."""

    label: str
    value: str
    used_text: str
    reset: str
    forecast: str
    remaining: float
    threshold: float
    tone: str
    risk: str
    headroom: str
    reading: QuotaReading | None = None


@dataclass(frozen=True)
class CardHoverOtherPlanRow:
    """Compact summary row for a non-active monitored plan."""

    label: str
    summary: str
    tone: str
    icon_id: str | None = None


@dataclass(frozen=True)
class CardHoverPreviewData:
    """Pure view-model for the floating card hover preview panel."""

    title: str
    badge: str
    badge_tone: str
    rows: tuple[tuple[str, str, str], ...]
    footer: str
    title_icon: str | None = None
    row_icons: tuple[str | None, ...] = ()
    footer_icon: str | None = None
    plan_bars: tuple[CardHoverPlanBarRow, ...] = ()
    empty_copy: tuple[str, str, str] | None = None
    other_plans: tuple[CardHoverOtherPlanRow, ...] = ()
    other_plans_overflow: int = 0
    metered_kpis: tuple[tuple[str, str], ...] = ()
    metered_empty_text: str = ""
    title_fallback_symbol: str | None = None
    row_fallback_symbols: tuple[str | None, ...] = ()
    row_dot_tones: tuple[str, ...] = ()
    row_value_tones: tuple[str, ...] = ()
    extra_rows_note: str = ""
    cross_mode_strip: tuple[str, str, str] | None = None
    agent_chips: tuple[AgentChip, ...] = ()
    agent_overflow: int = 0


def _empty_state_copy(state) -> tuple[str, str, str]:
    if state is None or getattr(state, "status", None) == "unconfigured":
        return "muted", "尚未连接账号", "点击桌面卡片打开设置连接账号"
    if getattr(state, "is_refreshing", False):
        return "info", "正在获取最新容量", "完成后将自动刷新剩余额度"
    if getattr(state, "status", None) == "error":
        return "error", "容量查询失败", "右键卡片可立即重试"
    return "muted", "尚无容量记录", "点击卡片查看详情或右键立即刷新"


def _allow_card_agents(ui) -> bool:
    agent_prefs = getattr(ui, "agent_preferences", None)
    if agent_prefs is None:
        return True
    return bool(getattr(agent_prefs, "enabled", False) and getattr(agent_prefs, "show_on_card", False))


def _resolve_plan_bars(state, display) -> tuple[CardHoverPlanBarRow, ...]:
    readings = getattr(display, "readings", ()) or ()
    threshold = float(getattr(state, "alert_threshold_percent", 10.0) if state is not None else 10.0)
    out: list[CardHoverPlanBarRow] = []
    for row in readings[:_MAX_ROWS]:
        out.append(
            CardHoverPlanBarRow(
                label=window_label(row),
                value=row.value,
                used_text=f"已用 {row.window.used_percent:.1f}%",
                reset=row.reset or "",
                forecast=row.forecast or "",
                remaining=display_remaining(row.window),
                threshold=threshold,
                tone=row.tone,
                risk=row.risk or "",
                headroom=headroom_for_reading(row, threshold),
                reading=row,
            )
        )
    return tuple(out)


def _metered_cross_strip(m_state) -> tuple[str, str, str] | None:
    if m_state is None or not getattr(m_state, "accounts", ()):
        return None
    today_text, _ = format_currency_pairs(m_state.totals_today, approx=m_state.approx_today)
    month_text, _ = format_currency_pairs(m_state.totals_month, approx=m_state.approx_month)
    return ("按量 API", f"今日 {today_text} · 本月 {month_text}", "metered")


def build_card_hover_preview_data(ui) -> CardHoverPreviewData:
    """Build structured telemetry data for plan or metered desktop card hover preview."""
    view_mode = getattr(ui, "view_mode", "plan")
    agent_snap = getattr(ui, "agent_snapshot", None) if _allow_card_agents(ui) else None
    chips, a_overflow = (
        agent_chips(agent_snap, max_visible=2, include_idle=False)
        if agent_snap is not None else ((), 0)
    )
    display = getattr(ui, "display", None)

    if view_mode == "metered":
        m_state = getattr(ui, "metered_state", None)
        plan_readings = getattr(display, "readings", ()) or ()
        cross_strip = (
            (f"套餐 · {' · '.join(f'{window_label(r)} {r.value}' for r in plan_readings)}", "", "muted")
            if plan_readings else None
        )
        if m_state is None or not getattr(m_state, "accounts", ()):
            return CardHoverPreviewData(
                "API 按量监控",
                "未配置",
                "muted",
                (),
                (display.updated if display is not None else ""),
                metered_empty_text="在「按量」设置页添加 API 账号",
                cross_mode_strip=cross_strip,
                agent_chips=chips,
                agent_overflow=a_overflow,
            )

        vm = metered_card_view_model(m_state)
        today_text, _ = format_currency_pairs(m_state.totals_today, approx=m_state.approx_today)
        month_text, _ = format_currency_pairs(m_state.totals_month, approx=m_state.approx_month)
        kpis = (("今日花费", today_text), ("本月累计", month_text))

        row_icons: list[str | None] = []
        row_fallbacks: list[str | None] = []
        row_dot_tones: list[str] = []
        row_val_tones: list[str] = []
        extra_note = ""
        if vm.account_rows:
            shown_accts = vm.account_rows[:_MAX_METERED_ROWS]
            rows_list: list[tuple[str, str, str]] = []
            for r in shown_accts:
                icon = metered_account_brand_icon(r.provider, r.account_id)
                fb = "network" if (icon is None and r.provider == "openai_compatible") else None
                rows_list.append((r.label, r.primary_value, r.secondary_text or ""))
                row_icons.append(icon)
                row_fallbacks.append(fb)
                row_dot_tones.append(r.dot_tone)
                row_val_tones.append(r.primary_tone)
            if len(vm.account_rows) > _MAX_METERED_ROWS:
                extra_note = f"另有 {len(vm.account_rows) - _MAX_METERED_ROWS} 个按量账号"
            rows = tuple(rows_list)
            single_acct = vm.account_rows[0] if len(vm.account_rows) == 1 else None
        else:
            rows = tuple((c.title, c.value, c.subtitle) for c in vm.columns[:3])
            single_acct = m_state.accounts[0].config if len(m_state.accounts) == 1 else None

        if single_acct is not None:
            title_icon = metered_account_brand_icon(single_acct.provider, single_acct.account_id)
            title_fb = "network" if (title_icon is None and single_acct.provider == "openai_compatible") else None
        else:
            title_icon = None
            title_fb = None

        footer = vm.updated_text or (display.updated if display is not None else "")
        return CardHoverPreviewData(
            vm.title,
            vm.status_badge,
            vm.status_tone,
            rows,
            footer,
            title_icon=title_icon,
            row_icons=tuple(row_icons),
            title_fallback_symbol=title_fb,
            row_fallback_symbols=tuple(row_fallbacks),
            row_dot_tones=tuple(row_dot_tones),
            row_value_tones=tuple(row_val_tones),
            extra_rows_note=extra_note,
            metered_kpis=kpis,
            cross_mode_strip=cross_strip,
            agent_chips=chips,
            agent_overflow=a_overflow,
        )

    multi = getattr(ui, "multi_state", None)
    m_state = getattr(ui, "metered_state", None)
    cross_strip = _metered_cross_strip(m_state)
    state = getattr(ui, "state", None)
    active_state = (
        multi.active_state
        if (multi is not None and getattr(multi, "has_multiple", False) and getattr(multi, "active_state", None) is not None)
        else state
    )
    readings = getattr(display, "readings", ()) or ()
    plan_bars = _resolve_plan_bars(active_state, display)
    empty_copy = _empty_state_copy(active_state) if not plan_bars else None
    rows = tuple((window_label(r), r.value, r.risk) for r in readings[:_MAX_ROWS])
    title = plan_display_title(active_state) if active_state is not None else "套餐监控"
    badge = display.status if display is not None else ""
    badge_tone = display.tone if display is not None else "neutral"
    title_icon = provider_brand_icon(active_state.provider) if active_state is not None else None

    other_plans: tuple[CardHoverOtherPlanRow, ...] = ()
    other_overflow = 0
    if multi is not None and getattr(multi, "has_multiple", False):
        summary_rows = tuple(r for r in multi_plan_summary_rows(multi) if not r.is_active)
        shown_other = summary_rows[:_MAX_ROWS]
        other_plans = tuple(
            CardHoverOtherPlanRow(
                label=r.short_label,
                summary=r.lowest_text or r.readings_summary,
                tone=r.tone,
                icon_id=provider_brand_icon(r.provider),
            )
            for r in shown_other
        )
        other_overflow = max(0, len(summary_rows) - _MAX_ROWS)
        footer = (display.updated if (display is not None and display.updated) else "") or latest_plan_updated_text(multi)
    else:
        footer = display.updated if display is not None else ""

    return CardHoverPreviewData(
        title,
        badge,
        badge_tone,
        rows,
        footer,
        title_icon=title_icon,
        plan_bars=plan_bars,
        empty_copy=empty_copy,
        other_plans=other_plans,
        other_plans_overflow=other_overflow,
        cross_mode_strip=cross_strip,
        agent_chips=chips,
        agent_overflow=a_overflow,
    )


def compute_hover_preview_frame(
    card_frame: tuple[float, float, float, float],
    preview_size: tuple[float, float],
    screen_visible_frame: tuple[float, float, float, float],
    *,
    gap: float = 8.0,
) -> tuple[float, float, float, float]:
    """Compute screen-clamped AppKit frame placing preview above card, or below if clipped."""
    cx, cy, cw, ch = card_frame
    pw, ph = preview_size
    vx, vy, vw, vh = screen_visible_frame
    margin = 8.0

    raw_x = cx + (cw - pw) / 2.0
    x = max(vx + margin, min(vx + vw - pw - margin, raw_x))

    above_y = cy + ch + gap
    if above_y + ph <= vy + vh - margin:
        y = above_y
    else:
        below_y = cy - ph - gap
        y = max(vy + margin, min(vy + vh - ph - margin, below_y))
    return (round(x, 1), round(y, 1), round(pw, 1), round(ph, 1))
