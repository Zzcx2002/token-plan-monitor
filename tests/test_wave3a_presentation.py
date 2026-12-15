from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

from token_plan_monitor.core.models import MonitorViewState, QuotaWindow, UsageSnapshot
from token_plan_monitor.core.plan_presentation import (
    plan_display_title,
    resolved_plan_status,
    status_tone_role,
)
from token_plan_monitor.core.presentation import hover_summary
from token_plan_monitor.metered.log_reader import LOCAL_LOG_ACCOUNT_IDS
from token_plan_monitor.metered.models import (
    MeteredAccountConfig,
    MeteredAccountState,
    MeteredViewState,
    ModelCostSummary,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.presentation import (
    format_metered_model_row_meta,
    metered_card_view_model,
    metered_details_view_model,
    metered_history_columns,
    metered_history_subtitle,
    metered_hover_line,
    metered_menu_lines,
    select_proxy_banner_account,
)


def _plan_state(
    *,
    status: str = "ok",
    used: float = 20.0,
    is_refreshing: bool = False,
    snapshot_from_cache: bool = False,
    account_label: str = "",
    plan_name: str = "Agent Plan Large",
) -> MonitorViewState:
    snap = UsageSnapshot(
        plan_type="agent_plan",
        plan_name=plan_name,
        queried_at=datetime(2026, 12, 10, 8, 0, tzinfo=UTC),
        windows=(QuotaWindow(kind="five_hour", used_percent=used),),
    )
    return MonitorViewState(
        status=status,
        snapshot=snap,
        is_refreshing=is_refreshing,
        snapshot_from_cache=snapshot_from_cache,
        account_label=account_label,
    )


def test_resolved_plan_status_and_status_tone_role_parity():
    refreshing_stale = _plan_state(status="stale", is_refreshing=True)
    refreshing_cached = _plan_state(snapshot_from_cache=True, is_refreshing=True)
    assert resolved_plan_status(refreshing_stale) == ("刷新中", "info")
    assert resolved_plan_status(refreshing_cached) == ("刷新中", "info")
    assert status_tone_role(refreshing_stale) == ("刷新中", "info")

    exhausted = _plan_state(used=100.0)
    assert resolved_plan_status(exhausted) == ("额度耗尽", "error")
    assert status_tone_role(exhausted) == ("额度耗尽", "error")

    low_quota = _plan_state(used=95.0)
    assert resolved_plan_status(low_quota) == ("额度偏低", "warning")
    assert status_tone_role(low_quota) == ("额度偏低", "warning")

    healthy = _plan_state(used=20.0)
    assert resolved_plan_status(healthy) == ("数据正常", "ok")
    assert status_tone_role(healthy) == ("数据正常", "ok")

    err = MonitorViewState(status="error")
    assert resolved_plan_status(err) == ("查询失败", "error")
    assert status_tone_role(err) == ("查询失败", "error")


def test_hover_summary_matches_plan_display_title():
    labeled = _plan_state(account_label="主力账号", plan_name="Agent Plan Large")
    assert hover_summary(labeled).startswith(f"{plan_display_title(labeled)} · 数据正常\n")

    deduped = _plan_state(account_label="Agent Plan Large", plan_name="Agent Plan Large")
    assert hover_summary(deduped).startswith("Agent Plan Large · 数据正常\n")


def test_metered_kpi_title_empty_currency_and_hint():
    usd_cfg = MeteredAccountConfig(
        account_id="oai-usd",
        provider="openai_compatible",
        label="OpenAI USD",
        base_url="https://api.example.com/v1",
        currency="USD",
    )
    usd_acct = MeteredAccountState(config=usd_cfg, status="ok", display_currency="USD")
    view = MeteredViewState(accounts=(usd_acct,), total_tokens_month=12_500)

    card_vm = metered_card_view_model(view)
    assert card_vm.columns[0].value == "$0.00"
    assert card_vm.columns[1].value == "$0.00"

    det_vm = metered_details_view_model(view)
    assert det_vm.kpis[0].value == "$0.00"
    assert det_vm.kpis[1].value == "$0.00"
    assert det_vm.kpis[2].title == "本月 Token"
    assert det_vm.kpis[2].value == "12.5K"

    assert metered_hover_line(view) == "按量 API：今日 $0.00 · 本月 $0.00"
    assert metered_menu_lines(view)[0] == "按量 API · 今日 $0.00 / 本月 $0.00"

    cached_acct = replace(
        usd_acct,
        month_usage=TokenUsageBreakdown(input_tokens=500, cache_read_tokens=500),
    )
    det_cached = metered_details_view_model(MeteredViewState(accounts=(cached_acct,)))
    assert det_cached.kpis[2].title == "缓存命中率"

    empty_vm = metered_details_view_model(MeteredViewState())
    assert "设置 → 按量」" in empty_vm.empty_hint
    assert "设置 → 按量 API" not in empty_vm.empty_hint


def test_metered_menu_lines_skip_disabled_accounts():
    from token_plan_monitor.metered.models import MeteredBalance

    enabled = MeteredAccountState(
        config=MeteredAccountConfig(account_id="ds-on", provider="deepseek", label="启用号"),
        balance=MeteredBalance(currency="CNY", total_available=Decimal("12")),
    )
    disabled = MeteredAccountState(
        config=MeteredAccountConfig(
            account_id="ds-off", provider="deepseek", label="停用号", enabled=False
        ),
        balance=MeteredBalance(currency="CNY", total_available=Decimal("999")),
    )
    lines = metered_menu_lines(MeteredViewState(accounts=(enabled, disabled)))
    assert any("启用号" in line for line in lines)
    assert not any("停用号" in line for line in lines)


def test_select_proxy_banner_account_filters_correctly():
    log_id = next(iter(LOCAL_LOG_ACCOUNT_IDS))
    log_acct = MeteredAccountState(
        config=MeteredAccountConfig(account_id=log_id, provider="openai_compatible", label="本地日志")
    )
    disabled_acct = MeteredAccountState(
        config=MeteredAccountConfig(
            account_id="ds-off", provider="deepseek", label="DeepSeek Off", enabled=False
        )
    )
    no_url_compat = MeteredAccountState(
        config=MeteredAccountConfig(account_id="oai-empty", provider="openai_compatible", label="无URL")
    )
    valid_acct = MeteredAccountState(
        config=MeteredAccountConfig(account_id="ds-on", provider="deepseek", label="DeepSeek")
    )

    assert select_proxy_banner_account([log_acct, disabled_acct, no_url_compat]) is None
    assert select_proxy_banner_account([log_acct, disabled_acct, no_url_compat, valid_acct]) is valid_acct


def test_format_metered_model_row_meta_and_history_helpers():
    priced = ModelCostSummary(
        model="deepseek-chat",
        currency="CNY",
        cost=Decimal("0.0123"),
        usage=TokenUsageBreakdown(input_tokens=1000, output_tokens=500),
    )
    assert format_metered_model_row_meta(priced, precise=True) == "1.5K · ¥0.0123"
    assert format_metered_model_row_meta(priced, precise=False) == "1.5K · ¥0.01"

    unpriced = ModelCostSummary(
        model="custom-model",
        currency="USD",
        cost=Decimal("0"),
        usage=TokenUsageBreakdown(input_tokens=2000),
        has_unpriced=True,
    )
    assert format_metered_model_row_meta(unpriced) == "2.0K · 未配置单价"

    partial_unpriced = ModelCostSummary(
        model="mixed-model",
        currency="USD",
        cost=Decimal("1.50"),
        usage=TokenUsageBreakdown(input_tokens=2000),
        has_unpriced=True,
    )
    assert "未配置单价" in format_metered_model_row_meta(partial_unpriced)

    assert "官方账单" in metered_history_subtitle("cost")
    assert "输入" in metered_history_subtitle("tokens")
    assert "缓存" in metered_history_subtitle("cache_rate")
    cols = metered_history_columns()
    assert [k for k, _ in cols] == ["bucket", "source", "cost", "tokens", "cache"]
