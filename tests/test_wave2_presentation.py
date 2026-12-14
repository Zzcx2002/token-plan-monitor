from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from token_plan_monitor.agent.presentation import AgentChip, format_agent_chip_meta
from token_plan_monitor.core.models import MonitorViewState, QuotaWindow, UsageSnapshot
from token_plan_monitor.core.plan_presentation import (
    disambiguate_titles,
    plan_aggregate_status_meta,
    plan_overview_header_meta,
    resolved_plan_status,
    status_tone_role,
)
from token_plan_monitor.core.plan_profiles import MultiPlanViewState
from token_plan_monitor.metered.log_reader import LOCAL_LOG_ACCOUNT_IDS
from token_plan_monitor.metered.models import (
    MeteredAccountConfig,
    MeteredAccountState,
    ModelCostSummary,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.presentation import (
    build_metered_proxy_url,
    format_metered_model_row_meta,
    metered_history_columns,
    metered_history_subtitle,
    select_primary_proxy_account,
)


def _plan_state(
    target_id: str,
    *,
    status: str = "ok",
    used: float = 20.0,
    is_refreshing: bool = False,
) -> MonitorViewState:
    snap = (
        UsageSnapshot(
            plan_type="agent_plan",
            plan_name="Agent Plan Large",
            queried_at=datetime(2026, 12, 10, 8, 0, tzinfo=UTC),
            windows=(QuotaWindow(kind="five_hour", used_percent=used),),
        )
        if status in ("ok", "stale")
        else None
    )
    return MonitorViewState(
        target_id=target_id,
        account_id=target_id,
        status=status,
        snapshot=snap,
        is_refreshing=is_refreshing,
    )


def test_plan_aggregate_status_meta_and_core_plan_helpers():
    assert plan_aggregate_status_meta(None) == ("未配置", "muted")

    unconf = MultiPlanViewState(items=(_plan_state("t1", status="unconfigured"),))
    assert plan_aggregate_status_meta(unconf) == ("未配置", "muted")

    ok_multi = MultiPlanViewState(
        items=(_plan_state("t1", used=20.0), _plan_state("t2", used=30.0)),
        active_target_id="t1",
    )
    assert plan_aggregate_status_meta(ok_multi) == ("数据正常", "ok")

    warn_multi = MultiPlanViewState(
        items=(_plan_state("t1", used=20.0), _plan_state("t2", used=92.0)),
        active_target_id="t1",
    )
    assert plan_aggregate_status_meta(warn_multi) == ("需关注", "warning")

    err_multi = MultiPlanViewState(
        items=(_plan_state("t1", used=92.0), _plan_state("t2", status="error")),
        active_target_id="t1",
    )
    assert plan_aggregate_status_meta(err_multi) == ("部分异常", "error")

    refreshing = MultiPlanViewState(
        items=(_plan_state("t1", status="error"), _plan_state("t2", used=20.0)),
        is_refreshing=True,
    )
    assert plan_aggregate_status_meta(refreshing) == ("正在刷新", "info")

    title, subtitle = plan_overview_header_meta(ok_multi)
    assert title == "全部套餐（2）"
    assert subtitle == "正常 2 · 缓存 0 · 异常 0"
    assert disambiguate_titles(["火山", "火山"], ["a1", "a2"]) == ["火山 (a1)", "火山 (a2)"]


def test_latest_plan_updated_text_uses_freshest_snapshot_across_all_plans():
    from token_plan_monitor.core.plan_presentation import latest_plan_updated_text

    older = datetime(2026, 12, 10, 8, 0, tzinfo=UTC)
    newer = datetime(2026, 12, 10, 9, 30, tzinfo=UTC)

    def state_with_snapshot(target_id: str, queried_at: datetime) -> MonitorViewState:
        return MonitorViewState(
            target_id=target_id,
            account_id=target_id,
            status="ok",
            snapshot=UsageSnapshot(
                plan_type="agent_plan",
                plan_name="Agent Plan Large",
                queried_at=queried_at,
                windows=(QuotaWindow(kind="five_hour", used_percent=20.0),),
            ),
        )

    # The active plan carries the older timestamp; the inactive plan is fresher.
    multi = MultiPlanViewState(
        items=(state_with_snapshot("t1", older), state_with_snapshot("t2", newer)),
        active_target_id="t1",
    )
    expected = f"最近更新 {newer.astimezone().strftime('%H:%M')}"
    assert latest_plan_updated_text(multi) == expected

    # Items without snapshots (error/unconfigured) do not break the aggregation.
    mixed = MultiPlanViewState(
        items=(
            state_with_snapshot("t1", older),
            MonitorViewState(target_id="t2", account_id="t2", status="error", snapshot=None),
        ),
        active_target_id="t2",
    )
    assert latest_plan_updated_text(mixed) == f"最近更新 {older.astimezone().strftime('%H:%M')}"

    # No data anywhere -> empty string instead of a fabricated timestamp.
    empty = MultiPlanViewState(
        items=(
            MonitorViewState(target_id="t1", account_id="t1", status="unconfigured"),
            MonitorViewState(target_id="t2", account_id="t2", status="empty"),
        )
    )
    assert latest_plan_updated_text(empty) == ""


def test_plan_overview_header_three_way_health_counts():
    mixed = MultiPlanViewState(
        items=(
            _plan_state("t1"),
            _plan_state("t2", status="stale"),
            _plan_state("t3", status="error"),
        ),
        active_target_id="t1",
    )
    title, subtitle = plan_overview_header_meta(mixed)
    assert title == "全部套餐（3）"
    # A cached (stale) plan is reported separately instead of counting as ready.
    assert subtitle == "正常 1 · 缓存 1 · 异常 1"

    setup_slots = MultiPlanViewState(
        items=(
            _plan_state("t1"),
            _plan_state("t2", status="unconfigured"),
            _plan_state("t3", status="empty"),
        ),
        active_target_id="t1",
    )
    title, subtitle = plan_overview_header_meta(setup_slots)
    # Total still counts every slot; pre-data states have no health bucket yet.
    assert title == "全部套餐（3）"
    assert subtitle == "正常 1 · 缓存 0 · 异常 0"
    assert resolved_plan_status(_plan_state("t1", used=20.0)) == ("数据正常", "ok")
    assert status_tone_role(_plan_state("t1", used=20.0)) == ("数据正常", "ok")


def test_build_metered_proxy_url_handles_v1_and_account_types():
    v1_cfg = MeteredAccountConfig(
        account_id="acct-v1",
        provider="openai_compatible",
        label="OpenAI Compat",
        base_url="https://api.example.com/v1/",
    )
    assert build_metered_proxy_url(18765, v1_cfg) == "http://127.0.0.1:18765/p/acct-v1/v1"

    plain_cfg = MeteredAccountConfig(
        account_id="acct-ds",
        provider="deepseek",
        label="DeepSeek",
        base_url="https://api.deepseek.com",
    )
    assert build_metered_proxy_url(18765, plain_cfg) == "http://127.0.0.1:18765/p/acct-ds"

    state = MeteredAccountState(config=v1_cfg)
    assert build_metered_proxy_url(9000, state) == "http://127.0.0.1:9000/p/acct-v1/v1"
    assert build_metered_proxy_url(9000, None) == "http://127.0.0.1:9000/p/default"


def test_select_primary_proxy_account_from_configs_and_states():
    log_id = next(iter(LOCAL_LOG_ACCOUNT_IDS))
    log_cfg = MeteredAccountConfig(account_id=log_id, provider="openai_compatible", label="本地日志")
    disabled_cfg = MeteredAccountConfig(
        account_id="ds-off", provider="deepseek", label="Disabled", enabled=False
    )
    no_url_cfg = MeteredAccountConfig(
        account_id="compat-empty", provider="openai_compatible", label="Empty"
    )
    valid_cfg = MeteredAccountConfig(account_id="ds-on", provider="deepseek", label="DeepSeek")

    assert select_primary_proxy_account([log_cfg, disabled_cfg, no_url_cfg]) is None
    assert select_primary_proxy_account([log_cfg, disabled_cfg, no_url_cfg, valid_cfg]) is valid_cfg

    states = [MeteredAccountState(config=log_cfg), MeteredAccountState(config=valid_cfg)]
    assert select_primary_proxy_account(states) is valid_cfg


def test_metered_model_row_meta_and_history_exports():
    zero_priced = ModelCostSummary(
        model="free-model",
        currency="CNY",
        cost=Decimal("0"),
        usage=TokenUsageBreakdown(input_tokens=1000),
        has_unpriced=False,
    )
    assert format_metered_model_row_meta(zero_priced) == "1.0K · ¥0.00"

    unpriced = ModelCostSummary(
        model="unpriced-model",
        currency="USD",
        cost=Decimal("0"),
        usage=TokenUsageBreakdown(input_tokens=1500),
        has_unpriced=True,
    )
    assert format_metered_model_row_meta(unpriced) == "1.5K · 未配置单价"

    mixed = ModelCostSummary(
        model="mixed-model",
        currency="USD",
        cost=Decimal("0.25"),
        usage=TokenUsageBreakdown(),
        has_unpriced=True,
    )
    assert format_metered_model_row_meta(mixed) == "— · $0.25（含未配置单价）"

    assert [k for k, _ in metered_history_columns()] == ["bucket", "source", "cost", "tokens", "cache"]
    assert "官方账单" in metered_history_subtitle("cost")
    assert "输入" in metered_history_subtitle("tokens")
    assert "缓存" in metered_history_subtitle("cache_rate")


def test_format_agent_chip_meta_variants():
    base_kwargs = dict(
        agent_id="claude",
        label="Claude Code",
        short_label="Claude",
        phase="running",
        phase_label="运行中",
        tone_role="info",
        detail="Edit main.py",
        source_label="Hook",
        elapsed_text="12s",
        sf_symbol="terminal",
    )

    plain = AgentChip(**base_kwargs)
    assert format_agent_chip_meta(plain) == ("Claude 运行中", "Claude Code · 运行中（Edit main.py）")

    sub = AgentChip(**base_kwargs, is_subagent=True, subagent_type="Explore", lead_is_subagent=True)
    assert format_agent_chip_meta(sub) == ("Claude ↳ Explore 运行中", "Claude Code · 运行中（Edit main.py）")

    waiting_lead_sub = AgentChip(
        **base_kwargs,
        subagent_count=2,
        subagent_waiting_count=1,
        lead_is_subagent=True,
        subagent_summary="↳ Explore · 待审批",
    )
    text, tip = format_agent_chip_meta(waiting_lead_sub)
    assert text == "Claude 运行中 · ↳2 · 子待审批"
    assert tip == "Claude Code · 运行中（Edit main.py）\n↳ Explore · 待审批"

    lead_sub_multi = AgentChip(
        **base_kwargs,
        subagent_count=3,
        subagent_type="Plan",
        lead_is_subagent=True,
    )
    assert format_agent_chip_meta(lead_sub_multi)[0] == "Claude ↳ Plan 运行中 · ↳3"

    lead_parent_subs = AgentChip(**{**base_kwargs, "detail": ""}, subagent_count=2)
    assert format_agent_chip_meta(lead_parent_subs) == ("Claude 运行中 · ↳2", "Claude Code · 运行中")
