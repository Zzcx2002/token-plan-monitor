"""Summary header builder for FloatingMenu tray and desktop-card menus."""
from __future__ import annotations

from collections.abc import Callable

from ..agent.activity import AgentActivitySnapshot
from ..agent.presentation import agent_chips
from ..core.brand_icons import agent_brand_icon, metered_account_brand_icon, provider_brand_icon
from ..core.models import MonitorViewState
from ..core.plan_presentation import resolved_plan_status
from ..core.plan_profiles import MultiPlanViewState
from ..core.presentation import (
    QuotaDisplay,
    card_title,
    display_remaining,
    headroom_for_reading,
    window_label,
)
from ..metered.log_reader import LOCAL_LOG_ACCOUNT_IDS
from ..metered.models import MeteredViewState
from ..metered.presentation import format_currency_pairs, format_money, format_points_chip
from .popup_menu import MenuSummaryHeader, MenuSummaryQuota


def build_menu_summary_header(
    state: MonitorViewState,
    display: QuotaDisplay,
    *,
    metered_state: MeteredViewState | None = None,
    agent_snapshot: AgentActivitySnapshot | None = None,
    multi_state: MultiPlanViewState | None = None,
    on_click: Callable[[], None] | None = None,
) -> MenuSummaryHeader:
    """Build a structured telemetry header for tray and desktop-card menus."""
    quotas = tuple(
        MenuSummaryQuota(
            label=window_label(row), value=row.value, remaining=display_remaining(row.window),
            headroom=headroom_for_reading(row, state.alert_threshold_percent),
            tone=row.tone, risk=row.risk, threshold=float(state.alert_threshold_percent),
        )
        for row in display.readings
    )
    metered_line = ""
    metered_rows: list[tuple[str, str | None]] = []
    if metered_state is not None and metered_state.accounts:
        today_val, today_approx = format_currency_pairs(metered_state.totals_today, approx=metered_state.approx_today)
        month_val, month_approx = format_currency_pairs(metered_state.totals_month, approx=metered_state.approx_month)
        today_text = f"≈{today_val}" if today_approx else today_val
        month_text = f"≈{month_val}" if month_approx else month_val
        metered_line = f"按量 · 今日 {today_text} · 本月 {month_text}"
        non_log = [
            acct
            for acct in metered_state.accounts
            if acct.config.enabled and acct.config.account_id not in LOCAL_LOG_ACCOUNT_IDS
        ]
        for acct in non_log[:4]:
            avail = acct.balance.effective_available if acct.balance is not None else None
            if avail is not None and acct.balance is not None:
                detail = f"余额 {format_money(avail, acct.balance.currency)}"
            elif acct.balance is not None and acct.balance.points:
                detail = format_points_chip(acct.balance.points[0])
            elif acct.today_cost > 0:
                detail = f"今日 {format_money(acct.today_cost, acct.display_currency)}"
            else:
                detail = f"本月 {format_money(acct.month_cost, acct.display_currency)}"
            icon = metered_account_brand_icon(acct.config.provider, acct.config.account_id) or "__network__"
            metered_rows.append((f"{acct.config.label} · {detail}", icon))
        if len(non_log) > 4:
            metered_rows.append((f"+{len(non_log) - 4} 个按量账户", None))
    agent_line = ""
    agent_tone = "info"
    lead_agent_icon: str | None = None
    if agent_snapshot is not None:
        chips, overflow = agent_chips(agent_snapshot, max_visible=1, include_idle=False)
        if chips:
            lead = chips[0]
            lead_agent_icon = agent_brand_icon(lead.agent_id)
            if lead.is_subagent:
                head = f"{lead.short_label} · {lead.subagent_type} {lead.phase_label}"
            elif lead.lead_is_subagent:
                head = f"{lead.short_label} ↳ {lead.subagent_type} {lead.phase_label}"
            else:
                head = f"{lead.short_label} {lead.phase_label}"
            parts = [head]
            if not lead.is_subagent and lead.subagent_count > (1 if lead.lead_is_subagent else 0):
                parts.append(f"{lead.subagent_count} 子代理")
            if overflow > 0:
                parts.append(f"+{overflow}")
            agent_line = " · ".join(parts)
            agent_tone = (
                "warning" if lead.phase == "waiting_approval"
                else "subagent" if (lead.is_subagent or lead.lead_is_subagent) and lead.phase == "running"
                else lead.tone_role
            )
    status, status_tone = resolved_plan_status(state, display)
    updated_text = display.updated
    if multi_state is not None and multi_state.has_multiple:
        tag = f"共 {len(multi_state.items)} 个套餐"
        updated_text = f"{tag} · {updated_text}" if updated_text else tag
    return MenuSummaryHeader(
        title=card_title(state), status=status, status_tone=status_tone,
        quotas=quotas, metered_line=metered_line, agent_line=agent_line,
        agent_tone=agent_tone, updated=updated_text, on_click=on_click,
        brand_icon=provider_brand_icon(state.provider),
        agent_brand_icon=lead_agent_icon,
        metered_rows=tuple(metered_rows),
    )
