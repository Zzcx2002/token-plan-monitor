from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from token_plan_monitor.metered.models import (
    METERED_PROVIDER_DEEPSEEK,
    METERED_PROVIDER_XIAOMI_MIMO,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.pricing import (
    ModelPriceRule,
    estimate_cost,
)


def test_deepseek_unified_pricing_and_cache_savings():
    # DeepSeek V3/R1 unified pricing (no off-peak discount window)
    dt1 = datetime(2026, 12, 1, 2, 30, tzinfo=UTC)
    dt2 = datetime(2026, 12, 1, 12, 30, tzinfo=UTC)

    usage = TokenUsageBreakdown(
        input_tokens=500_000,
        output_tokens=250_000,
        cache_read_tokens=1_000_000,
        requests=10,
    )
    est1 = estimate_cost(METERED_PROVIDER_DEEPSEEK, "deepseek-chat", usage, dt1)
    est2 = estimate_cost(METERED_PROVIDER_DEEPSEEK, "deepseek-chat", usage, dt2)
    r1_est = estimate_cost(METERED_PROVIDER_DEEPSEEK, "deepseek-reasoner", usage, dt1)

    assert est1.off_peak_applied is False
    assert est2.off_peak_applied is False
    # 0.5*2.0 + 0.25*8.0 + 1.0*0.2 = 1.0 + 2.0 + 0.2 = 3.2 CNY
    assert est1.cost == Decimal("3.200000")
    assert est2.cost == Decimal("3.200000")
    assert r1_est.cost == Decimal("3.200000")
    assert est1.cache_saved == Decimal("1.800000")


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
