from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from token_plan_monitor.metered_models import (
    METERED_PROVIDER_DEEPSEEK,
    METERED_PROVIDER_XIAOMI_MIMO,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered_pricing import (
    ModelPriceRule,
    estimate_cost,
    is_deepseek_off_peak,
)


def test_deepseek_peak_vs_off_peak_and_cache_savings():
    # 2026-12-01 is Tuesday. Peak UTC: 01:00-04:00 & 06:00-10:00
    peak_dt = datetime(2026, 12, 1, 2, 30, tzinfo=UTC)
    off_peak_dt = datetime(2026, 12, 1, 12, 30, tzinfo=UTC)
    weekend_dt = datetime(2026, 12, 5, 2, 30, tzinfo=UTC)

    assert not is_deepseek_off_peak(peak_dt)
    assert is_deepseek_off_peak(off_peak_dt)
    assert is_deepseek_off_peak(weekend_dt)

    usage = TokenUsageBreakdown(
        input_tokens=500_000,
        output_tokens=250_000,
        cache_read_tokens=1_000_000,
        requests=10,
    )
    peak_est = estimate_cost(METERED_PROVIDER_DEEPSEEK, "deepseek-chat", usage, peak_dt)
    off_est = estimate_cost(METERED_PROVIDER_DEEPSEEK, "deepseek-chat", usage, off_peak_dt)

    assert peak_est.off_peak_applied is False
    assert off_est.off_peak_applied is True
    # Peak: 0.5*2.0 + 0.25*8.0 + 1.0*0.2 = 1.0 + 2.0 + 0.2 = 3.2 CNY
    assert peak_est.cost == Decimal("3.200000")
    # Off-peak is exact 0.5x
    assert off_est.cost == Decimal("1.600000")
    assert peak_est.cache_saved == Decimal("1.800000")
    assert off_est.cache_saved == Decimal("0.900000")


def test_user_override_precedence_and_unpriced_honesty():
    now = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    usage = TokenUsageBreakdown(input_tokens=1_000_000, output_tokens=1_000_000, requests=1)

    unpriced = estimate_cost(METERED_PROVIDER_XIAOMI_MIMO, "unknown-brand-new-model", usage, now)
    assert unpriced.cost is None
    assert unpriced.rule_id is None

    override = ModelPriceRule(
        rule_id="custom.mimo.pro",
        provider=METERED_PROVIDER_XIAOMI_MIMO,
        model_prefix="mimo-v2.6-pro",
        currency="CNY",
        input_per_m=Decimal("10"),
        output_per_m=Decimal("20"),
    )
    est = estimate_cost(
        METERED_PROVIDER_XIAOMI_MIMO,
        "mimo-v2.6-pro-preview",
        usage,
        now,
        overrides=(override,),
    )
    assert est.rule_id == "custom.mimo.pro"
    assert est.cost == Decimal("30.000000")


def test_negative_prices_and_non_positive_multiplier_rejected():
    import pytest

    with pytest.raises(ValueError):
        ModelPriceRule(
            rule_id="bad.neg",
            provider="*",
            model_prefix="gpt-5",
            currency="USD",
            input_per_m=Decimal("-1"),
            output_per_m=Decimal("1"),
        )
    with pytest.raises(ValueError):
        ModelPriceRule(
            rule_id="bad.mult",
            provider="*",
            model_prefix="gpt-5",
            currency="USD",
            input_per_m=Decimal("1"),
            output_per_m=Decimal("1"),
            off_peak_multiplier=Decimal("0"),
        )
