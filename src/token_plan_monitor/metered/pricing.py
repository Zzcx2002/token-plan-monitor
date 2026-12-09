"""Pure tiered token pricing engine for pay-as-you-go API models.

Supports:
- Input / Output / Cache Read / Cache Write / Reasoning per-1M-token rates
- DeepSeek peak vs off-peak 50% discount window (UTC Mon-Fri 01:00-04:00 & 06:00-10:00 peak)
- User-defined pricing overrides persisted in ``metered_pricing.json``
- Honesty rule: if no price rule matches a model, return ``cost=None`` rather
  than inventing a fallback price.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from .models import (
    METERED_PROVIDER_BAILIAN,
    METERED_PROVIDER_DEEPSEEK,
    METERED_PROVIDER_OPENAI_COMPAT,
    METERED_PROVIDER_VOLCENGINE,
    METERED_PROVIDER_XIAOMI_MIMO,
    TokenUsageBreakdown,
    decimal_to_str,
    normalize_currency,
    optional_decimal,
    parse_decimal,
)

ONE_MILLION = Decimal("1000000")
CATALOG_UPDATED_AT = "2026-12-01"


@dataclass(frozen=True)
class ModelPriceRule:
    """Per-million-token pricing definition for one model prefix."""

    rule_id: str
    provider: str  # provider id or "*" for global/log-reader fallback
    model_prefix: str
    currency: str
    input_per_m: Decimal
    output_per_m: Decimal
    cache_read_per_m: Decimal | None = None
    cache_write_per_m: Decimal | None = None
    reasoning_per_m: Decimal | None = None
    off_peak_multiplier: Decimal | None = None
    off_peak_fn: str | None = None  # e.g. "deepseek_utc"
    catalog_date: str = CATALOG_UPDATED_AT

    def __post_init__(self) -> None:
        if not self.rule_id.strip() or not self.model_prefix.strip():
            raise ValueError("rule_id and model_prefix must be non-empty")
        in_p = parse_decimal(self.input_per_m, field_name="input_per_m")
        out_p = parse_decimal(self.output_per_m, field_name="output_per_m")
        cr_p = optional_decimal(self.cache_read_per_m, field_name="cache_read_per_m")
        cw_p = optional_decimal(self.cache_write_per_m, field_name="cache_write_per_m")
        rs_p = optional_decimal(self.reasoning_per_m, field_name="reasoning_per_m")
        mult = optional_decimal(self.off_peak_multiplier, field_name="off_peak_multiplier")
        for label_name, val in (
            ("input_per_m", in_p),
            ("output_per_m", out_p),
            ("cache_read_per_m", cr_p),
            ("cache_write_per_m", cw_p),
            ("reasoning_per_m", rs_p),
        ):
            if val is not None and val < Decimal("0"):
                raise ValueError(f"{label_name} must be non-negative")
        if mult is not None and mult <= Decimal("0"):
            raise ValueError("off_peak_multiplier must be positive")
        object.__setattr__(self, "model_prefix", self.model_prefix.strip().lower())
        object.__setattr__(self, "currency", normalize_currency(self.currency))
        object.__setattr__(self, "input_per_m", in_p)
        object.__setattr__(self, "output_per_m", out_p)
        object.__setattr__(self, "cache_read_per_m", cr_p)
        object.__setattr__(self, "cache_write_per_m", cw_p)
        object.__setattr__(self, "reasoning_per_m", rs_p)
        object.__setattr__(self, "off_peak_multiplier", mult)

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "provider": self.provider,
            "model_prefix": self.model_prefix,
            "currency": self.currency,
            "input_per_m": decimal_to_str(self.input_per_m),
            "output_per_m": decimal_to_str(self.output_per_m),
            "cache_read_per_m": decimal_to_str(self.cache_read_per_m),
            "cache_write_per_m": decimal_to_str(self.cache_write_per_m),
            "reasoning_per_m": decimal_to_str(self.reasoning_per_m),
            "off_peak_multiplier": decimal_to_str(self.off_peak_multiplier),
            "off_peak_fn": self.off_peak_fn,
            "catalog_date": self.catalog_date,
        }

    @classmethod
    def from_dict(cls, value: Any) -> ModelPriceRule:
        if not isinstance(value, dict):
            raise ValueError("ModelPriceRule must be an object")
        return cls(
            rule_id=str(value["rule_id"]),
            provider=str(value.get("provider") or "*"),
            model_prefix=str(value["model_prefix"]),
            currency=str(value.get("currency") or "CNY"),
            input_per_m=parse_decimal(value["input_per_m"], field_name="input_per_m"),
            output_per_m=parse_decimal(value["output_per_m"], field_name="output_per_m"),
            cache_read_per_m=optional_decimal(value.get("cache_read_per_m")),
            cache_write_per_m=optional_decimal(value.get("cache_write_per_m")),
            reasoning_per_m=optional_decimal(value.get("reasoning_per_m")),
            off_peak_multiplier=optional_decimal(value.get("off_peak_multiplier")),
            off_peak_fn=value.get("off_peak_fn"),
            catalog_date=str(value.get("catalog_date") or CATALOG_UPDATED_AT),
        )


@dataclass(frozen=True)
class PriceEstimate:
    cost: Decimal | None
    cache_saved: Decimal | None
    currency: str
    rule_id: str | None
    off_peak_applied: bool = False


def is_deepseek_off_peak(timestamp: datetime) -> bool:
    """DeepSeek off-peak discount window.

    Peak hours are UTC 01:00-04:00 and 06:00-10:00, Monday through Friday.
    All other hours (including weekends) are off-peak (0.5x).
    """
    utc_dt = timestamp.astimezone(UTC) if timestamp.tzinfo else timestamp.replace(tzinfo=UTC)
    if utc_dt.weekday() >= 5:
        return True
    hour = utc_dt.hour
    in_peak = (1 <= hour < 4) or (6 <= hour < 10)
    return not in_peak


_OFF_PEAK_FUNCS = {
    "deepseek_utc": is_deepseek_off_peak,
}


# Built-in reference catalog (per 1M tokens). Users can override any entry.
BUILTIN_PRICE_RULES: tuple[ModelPriceRule, ...] = (
    # --- DeepSeek Official (CNY, peak rates with 0.5x off-peak window) ---
    ModelPriceRule(
        rule_id="builtin.deepseek.chat",
        provider=METERED_PROVIDER_DEEPSEEK,
        model_prefix="deepseek-chat",
        currency="CNY",
        input_per_m=Decimal("2.0"),
        output_per_m=Decimal("8.0"),
        cache_read_per_m=Decimal("0.2"),
        off_peak_multiplier=Decimal("0.5"),
        off_peak_fn="deepseek_utc",
    ),
    ModelPriceRule(
        rule_id="builtin.deepseek.reasoner",
        provider=METERED_PROVIDER_DEEPSEEK,
        model_prefix="deepseek-reasoner",
        currency="CNY",
        input_per_m=Decimal("4.0"),
        output_per_m=Decimal("16.0"),
        cache_read_per_m=Decimal("1.0"),
        off_peak_multiplier=Decimal("0.5"),
        off_peak_fn="deepseek_utc",
    ),
    ModelPriceRule(
        rule_id="builtin.deepseek.flash",
        provider=METERED_PROVIDER_DEEPSEEK,
        model_prefix="deepseek-flash",
        currency="CNY",
        input_per_m=Decimal("2.1"),
        output_per_m=Decimal("8.4"),
        cache_read_per_m=Decimal("0.04"),
        off_peak_multiplier=Decimal("0.5"),
        off_peak_fn="deepseek_utc",
    ),
    ModelPriceRule(
        rule_id="builtin.deepseek.v4-pro",
        provider=METERED_PROVIDER_DEEPSEEK,
        model_prefix="deepseek-v4-pro",
        currency="CNY",
        input_per_m=Decimal("9.5"),
        output_per_m=Decimal("28.5"),
        cache_read_per_m=Decimal("0.32"),
        off_peak_multiplier=Decimal("0.5"),
        off_peak_fn="deepseek_utc",
    ),
    # --- Xiaomi MiMo Official (CNY) ---
    ModelPriceRule(
        rule_id="builtin.mimo.v2.6-pro",
        provider=METERED_PROVIDER_XIAOMI_MIMO,
        model_prefix="mimo-v2.6-pro",
        currency="CNY",
        input_per_m=Decimal("4.0"),
        output_per_m=Decimal("16.0"),
        cache_read_per_m=Decimal("1.0"),
    ),
    ModelPriceRule(
        rule_id="builtin.mimo.v2-pro",
        provider=METERED_PROVIDER_XIAOMI_MIMO,
        model_prefix="mimo-v2-pro",
        currency="CNY",
        input_per_m=Decimal("3.0"),
        output_per_m=Decimal("12.0"),
        cache_read_per_m=Decimal("0.75"),
    ),
    ModelPriceRule(
        rule_id="builtin.mimo.v2-flash",
        provider=METERED_PROVIDER_XIAOMI_MIMO,
        model_prefix="mimo-v2-flash",
        currency="CNY",
        input_per_m=Decimal("0.7"),
        output_per_m=Decimal("2.1"),
        cache_read_per_m=Decimal("0.18"),
    ),
    # --- Volcengine Ark (CNY reference rates) ---
    ModelPriceRule(
        rule_id="builtin.volcengine.doubao-seed-1-6",
        provider=METERED_PROVIDER_VOLCENGINE,
        model_prefix="doubao-seed-1-6",
        currency="CNY",
        input_per_m=Decimal("0.8"),
        output_per_m=Decimal("8.0"),
        cache_read_per_m=Decimal("0.16"),
    ),
    ModelPriceRule(
        rule_id="builtin.volcengine.doubao-1-5-pro",
        provider=METERED_PROVIDER_VOLCENGINE,
        model_prefix="doubao-1-5-pro",
        currency="CNY",
        input_per_m=Decimal("0.8"),
        output_per_m=Decimal("2.0"),
        cache_read_per_m=Decimal("0.16"),
    ),
    ModelPriceRule(
        rule_id="builtin.volcengine.deepseek-v3",
        provider=METERED_PROVIDER_VOLCENGINE,
        model_prefix="deepseek-v3",
        currency="CNY",
        input_per_m=Decimal("2.0"),
        output_per_m=Decimal("8.0"),
        cache_read_per_m=Decimal("0.5"),
    ),
    ModelPriceRule(
        rule_id="builtin.volcengine.deepseek-r1",
        provider=METERED_PROVIDER_VOLCENGINE,
        model_prefix="deepseek-r1",
        currency="CNY",
        input_per_m=Decimal("4.0"),
        output_per_m=Decimal("16.0"),
        cache_read_per_m=Decimal("1.0"),
    ),
    # --- Aliyun Bailian (CNY reference rates) ---
    ModelPriceRule(
        rule_id="builtin.bailian.qwen3.8-max",
        provider=METERED_PROVIDER_BAILIAN,
        model_prefix="qwen3.8-max",
        currency="CNY",
        input_per_m=Decimal("2.4"),
        output_per_m=Decimal("9.6"),
        cache_read_per_m=Decimal("0.48"),
    ),
    ModelPriceRule(
        rule_id="builtin.bailian.qwen3.8-flash",
        provider=METERED_PROVIDER_BAILIAN,
        model_prefix="qwen3.8-flash",
        currency="CNY",
        input_per_m=Decimal("0.15"),
        output_per_m=Decimal("1.5"),
        cache_read_per_m=Decimal("0.03"),
    ),
    ModelPriceRule(
        rule_id="builtin.bailian.qwen-max",
        provider=METERED_PROVIDER_BAILIAN,
        model_prefix="qwen-max",
        currency="CNY",
        input_per_m=Decimal("2.4"),
        output_per_m=Decimal("9.6"),
        cache_read_per_m=Decimal("0.48"),
    ),
    ModelPriceRule(
        rule_id="builtin.bailian.qwen-plus",
        provider=METERED_PROVIDER_BAILIAN,
        model_prefix="qwen-plus",
        currency="CNY",
        input_per_m=Decimal("0.8"),
        output_per_m=Decimal("2.0"),
        cache_read_per_m=Decimal("0.16"),
    ),
    ModelPriceRule(
        rule_id="builtin.bailian.qwen-turbo",
        provider=METERED_PROVIDER_BAILIAN,
        model_prefix="qwen-turbo",
        currency="CNY",
        input_per_m=Decimal("0.3"),
        output_per_m=Decimal("0.6"),
        cache_read_per_m=Decimal("0.06"),
    ),
    # --- Global / Claude Code & Codex passive log reference rates (USD) ---
    ModelPriceRule(
        rule_id="builtin.global.claude-opus-4",
        provider="*",
        model_prefix="claude-opus-4",
        currency="USD",
        input_per_m=Decimal("15.0"),
        output_per_m=Decimal("75.0"),
        cache_read_per_m=Decimal("1.5"),
        cache_write_per_m=Decimal("18.75"),
    ),
    ModelPriceRule(
        rule_id="builtin.global.claude-sonnet-4",
        provider="*",
        model_prefix="claude-sonnet-4",
        currency="USD",
        input_per_m=Decimal("3.0"),
        output_per_m=Decimal("15.0"),
        cache_read_per_m=Decimal("0.3"),
        cache_write_per_m=Decimal("3.75"),
    ),
    ModelPriceRule(
        rule_id="builtin.global.claude-haiku-4",
        provider="*",
        model_prefix="claude-haiku-4",
        currency="USD",
        input_per_m=Decimal("0.8"),
        output_per_m=Decimal("4.0"),
        cache_read_per_m=Decimal("0.08"),
        cache_write_per_m=Decimal("1.0"),
    ),
    ModelPriceRule(
        rule_id="builtin.global.gpt-5",
        provider="*",
        model_prefix="gpt-5",
        currency="USD",
        input_per_m=Decimal("1.25"),
        output_per_m=Decimal("10.0"),
        cache_read_per_m=Decimal("0.125"),
    ),
    ModelPriceRule(
        rule_id="builtin.global.gpt-4.1",
        provider="*",
        model_prefix="gpt-4.1",
        currency="USD",
        input_per_m=Decimal("2.0"),
        output_per_m=Decimal("8.0"),
        cache_read_per_m=Decimal("0.5"),
    ),
    ModelPriceRule(
        rule_id="builtin.global.o3",
        provider="*",
        model_prefix="o3",
        currency="USD",
        input_per_m=Decimal("2.0"),
        output_per_m=Decimal("8.0"),
        cache_read_per_m=Decimal("0.5"),
    ),
    ModelPriceRule(
        rule_id="builtin.global.o4-mini",
        provider="*",
        model_prefix="o4-mini",
        currency="USD",
        input_per_m=Decimal("1.1"),
        output_per_m=Decimal("4.4"),
        cache_read_per_m=Decimal("0.275"),
    ),
    ModelPriceRule(
        rule_id="builtin.global.gemini-4-neon",
        provider="*",
        model_prefix="gemini-4-neon",
        currency="USD",
        input_per_m=Decimal("3.0"),
        output_per_m=Decimal("15.0"),
        cache_read_per_m=Decimal("0.15"),
    ),
    ModelPriceRule(
        rule_id="builtin.global.gemini-3.1-pro",
        provider="*",
        model_prefix="gemini-3.1-pro",
        currency="USD",
        input_per_m=Decimal("2.0"),
        output_per_m=Decimal("12.0"),
        cache_read_per_m=Decimal("0.20"),
    ),
    ModelPriceRule(
        rule_id="builtin.global.gemini-3-pro",
        provider="*",
        model_prefix="gemini-3-pro",
        currency="USD",
        input_per_m=Decimal("2.0"),
        output_per_m=Decimal("12.0"),
        cache_read_per_m=Decimal("0.20"),
    ),
    ModelPriceRule(
        rule_id="builtin.global.gemini-3-flash",
        provider="*",
        model_prefix="gemini-3-flash",
        currency="USD",
        input_per_m=Decimal("0.5"),
        output_per_m=Decimal("3.0"),
        cache_read_per_m=Decimal("0.05"),
    ),
    ModelPriceRule(
        rule_id="builtin.global.gemini-2.5-pro",
        provider="*",
        model_prefix="gemini-2.5-pro",
        currency="USD",
        input_per_m=Decimal("1.25"),
        output_per_m=Decimal("10.0"),
        cache_read_per_m=Decimal("0.125"),
    ),
    ModelPriceRule(
        rule_id="builtin.global.gemini-2.5-flash-lite",
        provider="*",
        model_prefix="gemini-2.5-flash-lite",
        currency="USD",
        input_per_m=Decimal("0.10"),
        output_per_m=Decimal("0.40"),
        cache_read_per_m=Decimal("0.01"),
    ),
    ModelPriceRule(
        rule_id="builtin.global.gemini-2.5-flash",
        provider="*",
        model_prefix="gemini-2.5-flash",
        currency="USD",
        input_per_m=Decimal("0.30"),
        output_per_m=Decimal("2.50"),
        cache_read_per_m=Decimal("0.03"),
    ),
)


def match_price_rule(
    provider: str,
    model: str,
    overrides: Iterable[ModelPriceRule] = (),
) -> ModelPriceRule | None:
    """Find the most specific matching rule (user overrides first, then built-in)."""
    normalized_model = (model or "").strip().lower()
    if not normalized_model:
        return None

    def _pick(rules: Iterable[ModelPriceRule], candidate: str) -> ModelPriceRule | None:
        exact_provider: list[ModelPriceRule] = []
        wildcard: list[ModelPriceRule] = []
        for rule in rules:
            if not candidate.startswith(rule.model_prefix):
                continue
            if rule.provider == provider:
                exact_provider.append(rule)
            elif rule.provider == "*" or (
                provider == METERED_PROVIDER_OPENAI_COMPAT and rule.provider == "*"
            ):
                wildcard.append(rule)
        if exact_provider:
            return max(exact_provider, key=lambda r: len(r.model_prefix))
        if wildcard:
            return max(wildcard, key=lambda r: len(r.model_prefix))
        return None

    matched = _pick(overrides, normalized_model) or _pick(BUILTIN_PRICE_RULES, normalized_model)
    if matched is None and "/" in normalized_model:
        stripped = normalized_model.split("/", 1)[1].strip()
        if stripped:
            matched = _pick(overrides, stripped) or _pick(BUILTIN_PRICE_RULES, stripped)
    return matched


def estimate_cost(
    provider: str,
    model: str,
    usage: TokenUsageBreakdown,
    timestamp: datetime,
    *,
    overrides: Iterable[ModelPriceRule] = (),
    fallback_currency: str = "CNY",
) -> PriceEstimate:
    """Estimate cost and cache savings using tiered rates + optional off-peak discount."""
    rule = match_price_rule(provider, model, overrides)
    if rule is None:
        return PriceEstimate(
            cost=None,
            cache_saved=None,
            currency=normalize_currency(fallback_currency),
            rule_id=None,
            off_peak_applied=False,
        )

    multiplier = Decimal("1")
    off_peak_applied = False
    if rule.off_peak_fn and rule.off_peak_multiplier is not None:
        fn = _OFF_PEAK_FUNCS.get(rule.off_peak_fn)
        if fn is not None and fn(timestamp):
            multiplier = rule.off_peak_multiplier
            off_peak_applied = True

    input_rate = rule.input_per_m * multiplier
    output_rate = rule.output_per_m * multiplier
    cache_read_rate = (
        rule.cache_read_per_m if rule.cache_read_per_m is not None else rule.input_per_m
    ) * multiplier
    cache_write_rate = (
        rule.cache_write_per_m if rule.cache_write_per_m is not None else rule.input_per_m
    ) * multiplier
    reasoning_rate = (
        rule.reasoning_per_m if rule.reasoning_per_m is not None else rule.output_per_m
    ) * multiplier

    # Avoid double-counting reasoning tokens when caller already includes them in output_tokens;
    # when reasoning_tokens > output_tokens they are disjoint and billed in full.
    billed_output_tokens = usage.output_tokens
    extra_reasoning_tokens = usage.reasoning_tokens if usage.reasoning_tokens > usage.output_tokens else 0
    if rule.reasoning_per_m is not None and usage.reasoning_tokens > 0 and usage.reasoning_tokens <= usage.output_tokens:
        billed_output_tokens = usage.output_tokens - usage.reasoning_tokens
        extra_reasoning_tokens = usage.reasoning_tokens

    total = (
        Decimal(usage.input_tokens) * input_rate
        + Decimal(billed_output_tokens) * output_rate
        + Decimal(usage.cache_read_tokens) * cache_read_rate
        + Decimal(usage.cache_write_tokens) * cache_write_rate
        + Decimal(extra_reasoning_tokens) * reasoning_rate
    ) / ONE_MILLION

    cache_saved: Decimal | None = None
    if usage.cache_read_tokens > 0 and cache_read_rate < input_rate:
        cache_saved = (
            Decimal(usage.cache_read_tokens) * (input_rate - cache_read_rate)
        ) / ONE_MILLION

    return PriceEstimate(
        cost=total.quantize(Decimal("0.000001")),
        cache_saved=cache_saved.quantize(Decimal("0.000001")) if cache_saved is not None else None,
        currency=rule.currency,
        rule_id=rule.rule_id,
        off_peak_applied=off_peak_applied,
    )
