from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from token_plan_monitor.metered.log_reader import _parse_codex_line
from token_plan_monitor.metered.models import (
    METERED_PROVIDER_BAILIAN,
    METERED_PROVIDER_DEEPSEEK,
    METERED_PROVIDER_OPENAI_COMPAT,
    METERED_PROVIDER_VOLCENGINE,
    METERED_PROVIDER_XIAOMI_MIMO,
    TokenUsageBreakdown,
)
from token_plan_monitor.metered.pricing import (
    ModelPriceRule,
    estimate_cost,
    match_price_rule,
)
from token_plan_monitor.metered.proxy_parser import (
    _SSEUsageAccumulator,
    extract_usage_from_payload,
)

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def test_token_boundary_matching_and_multi_segment_normalization():
    # Boundary characters: exact, '-', '.', '@', ':'
    assert match_price_rule("*", "gpt-5").rule_id == "builtin.global.gpt-5"
    assert match_price_rule("*", "gpt-5-20260101").rule_id == "builtin.global.gpt-5"
    assert match_price_rule("*", "gpt-5@latest").rule_id == "builtin.global.gpt-5"
    assert match_price_rule("*", "gpt-5:free").rule_id == "builtin.global.gpt-5"
    # Must NOT match non-boundary suffix like gpt-50
    assert match_price_rule("*", "gpt-50") is None

    # Colliding prefixes resolve to most specific variant
    assert match_price_rule("*", "claude-opus-4-6").input_per_m == Decimal("5.0")
    assert match_price_rule("*", "claude-opus-4-5-20251101").input_per_m == Decimal("5.0")
    assert match_price_rule("*", "claude-opus-4-1").input_per_m == Decimal("15.0")
    assert match_price_rule("*", "claude-opus-4").input_per_m == Decimal("15.0")
    assert match_price_rule("*", "claude-haiku-4-5-20251001").input_per_m == Decimal("1.0")
    assert match_price_rule("*", "claude-haiku-4").input_per_m == Decimal("0.8")
    assert match_price_rule("*", "claude-3-5-haiku-20241022").input_per_m == Decimal("0.8")
    assert match_price_rule("*", "claude-3-7-sonnet-20250219").input_per_m == Decimal("3.0")

    assert match_price_rule("*", "gpt-5-nano").input_per_m == Decimal("0.05")
    assert match_price_rule("*", "gpt-5-mini").input_per_m == Decimal("0.25")
    assert match_price_rule("*", "gpt-4.1-nano").input_per_m == Decimal("0.10")
    assert match_price_rule("*", "gpt-4.1-mini").input_per_m == Decimal("0.40")
    assert match_price_rule("*", "gpt-4o-mini").input_per_m == Decimal("0.15")
    assert match_price_rule("*", "gpt-4o").input_per_m == Decimal("2.50")
    assert match_price_rule("*", "o3-mini").input_per_m == Decimal("1.10")
    assert match_price_rule("*", "o3-pro").input_per_m == Decimal("20.0")

    # Multi-segment model IDs normalized via rsplit("/", 1)[-1]
    assert match_price_rule("*", "openrouter/anthropic/claude-opus-4-6").rule_id == "builtin.global.claude-opus-4-6"
    assert (
        match_price_rule(METERED_PROVIDER_OPENAI_COMPAT, "accounts/fireworks/models/deepseek-v3").rule_id
        == "builtin.volcengine.deepseek-v3"
    )


def test_cn_open_weight_families_and_cross_provider_fallback():
    assert match_price_rule(METERED_PROVIDER_BAILIAN, "qwen3-max-2026").rule_id == "builtin.bailian.qwen3-max"
    assert match_price_rule(METERED_PROVIDER_VOLCENGINE, "doubao-seed-2-0-pro-260215").rule_id == "builtin.volcengine.doubao-seed-2-0-pro"
    assert match_price_rule("*", "kimi-k2-0905-preview").rule_id == "builtin.global.kimi-k2"
    assert match_price_rule("*", "glm-4.5-air").rule_id == "builtin.global.glm-4.5"
    assert match_price_rule("*", "glm-4.7").rule_id == "builtin.global.glm-4.7"
    assert match_price_rule("*", "glm-5").rule_id == "builtin.global.glm-5"
    assert match_price_rule("*", "minimax-m1").rule_id == "builtin.global.minimax-m1"
    assert match_price_rule("*", "minimax-m2.5").rule_id == "builtin.global.minimax-m2.5"

    # Cross-provider fallback for openai_compatible and local_log
    for src in (METERED_PROVIDER_OPENAI_COMPAT, "local_log"):
        assert match_price_rule(src, "deepseek-chat").provider == METERED_PROVIDER_DEEPSEEK
        assert match_price_rule(src, "qwen3-max").provider == METERED_PROVIDER_BAILIAN
        assert match_price_rule(src, "doubao-seed-2-0-pro").provider == METERED_PROVIDER_VOLCENGINE
        assert match_price_rule(src, "mimo-v2-pro").provider == METERED_PROVIDER_XIAOMI_MIMO

    # Direct provider does NOT cross-fallback to another provider's exclusive rule
    assert match_price_rule(METERED_PROVIDER_DEEPSEEK, "qwen-max") is None


def test_reasoning_included_in_output_totals_and_cost():
    # Case 1: reasoning_included_in_output=False (e.g. Gemini) even when reasoning <= output
    u_sep = TokenUsageBreakdown(
        input_tokens=1_000_000,
        output_tokens=500_000,
        reasoning_tokens=200_000,
        requests=1,
        reasoning_included_in_output=False,
    )
    assert u_sep.total_tokens == 1_700_000
    est_sep = estimate_cost("*", "gpt-5", u_sep, NOW)
    # 1.25 + (0.5 + 0.2) * 10.0 = 8.25
    assert est_sep.cost == Decimal("8.250000")

    # Case 2: reasoning_included_in_output=True (e.g. OpenAI)
    u_inc = TokenUsageBreakdown(
        input_tokens=1_000_000,
        output_tokens=500_000,
        reasoning_tokens=200_000,
        requests=1,
        reasoning_included_in_output=True,
    )
    assert u_inc.total_tokens == 1_500_000
    est_inc = estimate_cost("*", "gpt-5", u_inc, NOW)
    # 1.25 + 0.5 * 10.0 = 6.25
    assert est_inc.cost == Decimal("6.250000")

    # With explicit reasoning_per_m override, included reasoning is split from output
    custom_rule = ModelPriceRule(
        rule_id="custom.split",
        provider="*",
        model_prefix="gpt-5",
        currency="USD",
        input_per_m=Decimal("1.0"),
        output_per_m=Decimal("10.0"),
        reasoning_per_m=Decimal("2.0"),
    )
    est_split = estimate_cost("*", "gpt-5", u_inc, NOW, overrides=(custom_rule,))
    # 1.0 + 0.3 * 10.0 + 0.2 * 2.0 = 4.40
    assert est_split.cost == Decimal("4.400000")

    # Round-trip & identity addition preserve reasoning_included_in_output
    restored = TokenUsageBreakdown.from_dict(u_sep.to_dict())
    assert restored == u_sep
    summed = TokenUsageBreakdown() + u_inc
    assert summed.reasoning_included_in_output is True


def test_proxy_parser_cache_write_and_reasoning_flag():
    # OpenAI-compatible with cache_creation_input_tokens and reasoning_tokens
    _, u_oai = extract_usage_from_payload(
        {
            "model": "qwen3-max",
            "usage": {
                "prompt_tokens": 1000,
                "completion_tokens": 300,
                "cache_creation_input_tokens": 250,
                "completion_tokens_details": {"reasoning_tokens": 100},
            },
        }
    )
    assert u_oai is not None
    assert u_oai.cache_write_tokens == 250
    assert u_oai.reasoning_tokens == 100
    assert u_oai.reasoning_included_in_output is True

    # Anthropic separate thinking_tokens
    _, u_ant = extract_usage_from_payload(
        {
            "model": "claude-sonnet-4-5",
            "usage": {
                "input_tokens": 100,
                "output_tokens": 50,
                "thinking_tokens": 40,
            },
        }
    )
    assert u_ant is not None
    assert u_ant.reasoning_included_in_output is False
    assert u_ant.total_tokens == 190

    # SSE accumulator preserves reasoning_included_in_output
    acc = _SSEUsageAccumulator()
    chunk = (
        b'data: {"model":"gpt-5","usage":{"prompt_tokens":100,"completion_tokens":50,'
        b'"completion_tokens_details":{"reasoning_tokens":20}}}\n\n'
    )
    acc.feed_bytes(chunk)
    _, sse_u = acc.finish()
    assert sse_u is not None
    assert sse_u.reasoning_included_in_output is True


def test_codex_log_nested_cached_tokens_details(tmp_path: Path):
    for details_key in ("input_tokens_details", "prompt_tokens_details"):
        line = json.dumps(
            {
                "id": f"cx-{details_key}",
                "timestamp": "2026-12-01T12:00:00Z",
                "model": "gpt-5",
                "usage": {
                    "input_tokens": 1000,
                    "output_tokens": 200,
                    details_key: {"cached_tokens": 400},
                },
            }
        )
        ev = _parse_codex_line(line, path=tmp_path / "rollout.jsonl", offset_hint=0, overrides=())
        assert ev is not None
        assert ev.usage.cache_read_tokens == 400
        assert ev.usage.input_tokens == 600
        assert ev.usage.reasoning_included_in_output is True
