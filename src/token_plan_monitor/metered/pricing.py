"""Pure tiered token pricing engine for pay-as-you-go API models.

Supports:
- Input / Output / Cache Read / Cache Write / Reasoning per-1M-token rates
- Token-boundary prefix matching with multi-segment normalization & cross-provider fallback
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


_BOUNDARY_CHARS = frozenset({"-", ".", "@", ":"})
_CROSS_PROVIDER_SOURCES = frozenset({METERED_PROVIDER_OPENAI_COMPAT, "local_log"})


def _rule(
    rule_id: str,
    provider: str,
    model_prefix: str,
    currency: str,
    inp: str,
    out: str,
    cr: str | None = None,
    cw: str | None = None,
) -> ModelPriceRule:
    return ModelPriceRule(
        rule_id=rule_id,
        provider=provider,
        model_prefix=model_prefix,
        currency=currency,
        input_per_m=Decimal(inp),
        output_per_m=Decimal(out),
        cache_read_per_m=Decimal(cr) if cr is not None else None,
        cache_write_per_m=Decimal(cw) if cw is not None else None,
    )


# Built-in reference catalog (per 1M tokens). Users can override any entry.
BUILTIN_PRICE_RULES: tuple[ModelPriceRule, ...] = (
    # --- DeepSeek Official (CNY, unified V3/R1 pricing) ---
    _rule("builtin.deepseek.chat", METERED_PROVIDER_DEEPSEEK, "deepseek-chat", "CNY", "2.0", "8.0", "0.2"),
    _rule("builtin.deepseek.reasoner", METERED_PROVIDER_DEEPSEEK, "deepseek-reasoner", "CNY", "2.0", "8.0", "0.2"),
    _rule("builtin.deepseek.flash", METERED_PROVIDER_DEEPSEEK, "deepseek-flash", "CNY", "2.1", "8.4", "0.04"),
    _rule("builtin.deepseek.v4-pro", METERED_PROVIDER_DEEPSEEK, "deepseek-v4-pro", "CNY", "9.5", "28.5", "0.32"),
    # --- Xiaomi MiMo Official (CNY) ---
    _rule("builtin.mimo.v2.6-pro", METERED_PROVIDER_XIAOMI_MIMO, "mimo-v2.6-pro", "CNY", "4.0", "16.0", "1.0"),
    _rule("builtin.mimo.v2-pro", METERED_PROVIDER_XIAOMI_MIMO, "mimo-v2-pro", "CNY", "3.0", "12.0", "0.75"),
    _rule("builtin.mimo.v2-flash", METERED_PROVIDER_XIAOMI_MIMO, "mimo-v2-flash", "CNY", "0.7", "2.1", "0.18"),
    # --- Volcengine Ark (CNY reference rates) ---
    _rule("builtin.volcengine.doubao-seed-2-0-pro", METERED_PROVIDER_VOLCENGINE, "doubao-seed-2-0-pro", "CNY", "3.2", "16.0", "0.64"),
    _rule("builtin.volcengine.doubao-seed-2-0-lite", METERED_PROVIDER_VOLCENGINE, "doubao-seed-2-0-lite", "CNY", "0.6", "3.6", "0.12"),
    _rule("builtin.volcengine.doubao-seed-2-0-mini", METERED_PROVIDER_VOLCENGINE, "doubao-seed-2-0-mini", "CNY", "0.2", "2.0", "0.04"),
    _rule("builtin.volcengine.doubao-seed-2", METERED_PROVIDER_VOLCENGINE, "doubao-seed-2", "CNY", "0.8", "8.0", "0.16"),
    _rule("builtin.volcengine.doubao-seed-1-6", METERED_PROVIDER_VOLCENGINE, "doubao-seed-1-6", "CNY", "0.8", "8.0", "0.16"),
    _rule("builtin.volcengine.doubao-1-5-pro", METERED_PROVIDER_VOLCENGINE, "doubao-1-5-pro", "CNY", "0.8", "2.0", "0.16"),
    _rule("builtin.volcengine.deepseek-v3", METERED_PROVIDER_VOLCENGINE, "deepseek-v3", "CNY", "2.0", "8.0", "0.5"),
    _rule("builtin.volcengine.deepseek-r1", METERED_PROVIDER_VOLCENGINE, "deepseek-r1", "CNY", "2.0", "8.0", "0.5"),
    # --- Aliyun Bailian (CNY reference rates) ---
    _rule("builtin.bailian.qwen3.8-max", METERED_PROVIDER_BAILIAN, "qwen3.8-max", "CNY", "2.4", "9.6", "0.48"),
    _rule("builtin.bailian.qwen3.8-flash", METERED_PROVIDER_BAILIAN, "qwen3.8-flash", "CNY", "0.15", "1.5", "0.03"),
    _rule("builtin.bailian.qwen3-coder-plus", METERED_PROVIDER_BAILIAN, "qwen3-coder-plus", "CNY", "2.0", "8.0", "0.4"),
    _rule("builtin.bailian.qwen3-max", METERED_PROVIDER_BAILIAN, "qwen3-max", "CNY", "2.4", "9.6", "0.48"),
    _rule("builtin.bailian.qwen3-235b", METERED_PROVIDER_BAILIAN, "qwen3-235b", "CNY", "2.0", "8.0", "0.4"),
    _rule("builtin.bailian.qwen3-plus", METERED_PROVIDER_BAILIAN, "qwen3-plus", "CNY", "0.8", "2.0", "0.16"),
    _rule("builtin.bailian.qwen3-flash", METERED_PROVIDER_BAILIAN, "qwen3-flash", "CNY", "0.15", "1.5", "0.03"),
    _rule("builtin.bailian.qwen3", METERED_PROVIDER_BAILIAN, "qwen3", "CNY", "0.8", "2.0", "0.16"),
    _rule("builtin.bailian.qwen-max", METERED_PROVIDER_BAILIAN, "qwen-max", "CNY", "2.4", "9.6", "0.48"),
    _rule("builtin.bailian.qwen-plus", METERED_PROVIDER_BAILIAN, "qwen-plus", "CNY", "0.8", "2.0", "0.16"),
    _rule("builtin.bailian.qwen-turbo", METERED_PROVIDER_BAILIAN, "qwen-turbo", "CNY", "0.3", "0.6", "0.06"),
    # --- CN Open-weight / Multi-provider (CNY reference rates) ---
    _rule("builtin.global.deepseek-v3", "*", "deepseek-v3", "USD", "0.27", "1.10", "0.07"),
    _rule("builtin.global.deepseek-r1", "*", "deepseek-r1", "USD", "0.55", "2.19", "0.14"),
    _rule("builtin.global.kimi-k2-thinking", "*", "kimi-k2-thinking", "CNY", "4.0", "16.0", "1.0"),
    _rule("builtin.global.kimi-k2.5", "*", "kimi-k2.5", "CNY", "4.0", "16.0", "1.0"),
    _rule("builtin.global.kimi-k2", "*", "kimi-k2", "CNY", "4.0", "16.0", "1.0"),
    _rule("builtin.global.glm-5", "*", "glm-5", "CNY", "4.0", "16.0", "1.0"),
    _rule("builtin.global.glm-4.7", "*", "glm-4.7", "CNY", "2.0", "8.0", "0.4"),
    _rule("builtin.global.glm-4.5", "*", "glm-4.5", "CNY", "2.0", "8.0", "0.4"),
    _rule("builtin.global.minimax-m2.5", "*", "minimax-m2.5", "CNY", "2.1", "8.4", "0.21"),
    _rule("builtin.global.minimax-m2", "*", "minimax-m2", "CNY", "2.1", "8.4", "0.21"),
    _rule("builtin.global.minimax-m1", "*", "minimax-m1", "CNY", "1.0", "8.0", "0.2"),
    # --- Global / Claude Code & Codex passive log reference rates (USD) ---
    _rule("builtin.global.claude-opus-4-6", "*", "claude-opus-4-6", "USD", "5.0", "25.0", "0.5", "6.25"),
    _rule("builtin.global.claude-opus-4-5", "*", "claude-opus-4-5", "USD", "5.0", "25.0", "0.5", "6.25"),
    _rule("builtin.global.claude-opus-4-1", "*", "claude-opus-4-1", "USD", "15.0", "75.0", "1.5", "18.75"),
    _rule("builtin.global.claude-opus-4", "*", "claude-opus-4", "USD", "15.0", "75.0", "1.5", "18.75"),
    _rule("builtin.global.claude-sonnet-4-6", "*", "claude-sonnet-4-6", "USD", "3.0", "15.0", "0.3", "3.75"),
    _rule("builtin.global.claude-sonnet-4-5", "*", "claude-sonnet-4-5", "USD", "3.0", "15.0", "0.3", "3.75"),
    _rule("builtin.global.claude-sonnet-4", "*", "claude-sonnet-4", "USD", "3.0", "15.0", "0.3", "3.75"),
    _rule("builtin.global.claude-3-7-sonnet", "*", "claude-3-7-sonnet", "USD", "3.0", "15.0", "0.3", "3.75"),
    _rule("builtin.global.claude-3-5-sonnet", "*", "claude-3-5-sonnet", "USD", "3.0", "15.0", "0.3", "3.75"),
    _rule("builtin.global.claude-haiku-4-5", "*", "claude-haiku-4-5", "USD", "1.0", "5.0", "0.1", "1.25"),
    _rule("builtin.global.claude-haiku-4", "*", "claude-haiku-4", "USD", "0.8", "4.0", "0.08", "1.0"),
    _rule("builtin.global.claude-3-5-haiku", "*", "claude-3-5-haiku", "USD", "0.8", "4.0", "0.08", "1.0"),
    _rule("builtin.global.gpt-5-nano", "*", "gpt-5-nano", "USD", "0.05", "0.4", "0.005"),
    _rule("builtin.global.gpt-5-mini", "*", "gpt-5-mini", "USD", "0.25", "2.0", "0.025"),
    _rule("builtin.global.gpt-5", "*", "gpt-5", "USD", "1.25", "10.0", "0.125"),
    _rule("builtin.global.gpt-4.1-nano", "*", "gpt-4.1-nano", "USD", "0.10", "0.40", "0.025"),
    _rule("builtin.global.gpt-4.1-mini", "*", "gpt-4.1-mini", "USD", "0.40", "1.60", "0.10"),
    _rule("builtin.global.gpt-4.1", "*", "gpt-4.1", "USD", "2.0", "8.0", "0.5"),
    _rule("builtin.global.gpt-4o-mini", "*", "gpt-4o-mini", "USD", "0.15", "0.60", "0.075"),
    _rule("builtin.global.gpt-4o", "*", "gpt-4o", "USD", "2.50", "10.0", "1.25"),
    _rule("builtin.global.o3-mini", "*", "o3-mini", "USD", "1.10", "4.40", "0.55"),
    _rule("builtin.global.o3-pro", "*", "o3-pro", "USD", "20.0", "80.0"),
    _rule("builtin.global.o3", "*", "o3", "USD", "2.0", "8.0", "0.5"),
    _rule("builtin.global.o4-mini", "*", "o4-mini", "USD", "1.1", "4.4", "0.275"),
    _rule("builtin.global.gemini-4-neon", "*", "gemini-4-neon", "USD", "3.0", "15.0", "0.15"),
    _rule("builtin.global.gemini-3.1-pro", "*", "gemini-3.1-pro", "USD", "2.0", "12.0", "0.20"),
    _rule("builtin.global.gemini-3-pro", "*", "gemini-3-pro", "USD", "2.0", "12.0", "0.20"),
    _rule("builtin.global.gemini-3-flash", "*", "gemini-3-flash", "USD", "0.5", "3.0", "0.05"),
    _rule("builtin.global.gemini-2.5-pro", "*", "gemini-2.5-pro", "USD", "1.25", "10.0", "0.125"),
    _rule("builtin.global.gemini-2.5-flash-lite", "*", "gemini-2.5-flash-lite", "USD", "0.10", "0.40", "0.01"),
    _rule("builtin.global.gemini-2.5-flash", "*", "gemini-2.5-flash", "USD", "0.30", "2.50", "0.03"),
)


def _matches_prefix(candidate: str, prefix: str) -> bool:
    if candidate == prefix:
        return True
    if not candidate.startswith(prefix):
        return False
    if prefix and prefix[-1] in _BOUNDARY_CHARS:
        return True
    return candidate[len(prefix)] in _BOUNDARY_CHARS


def _is_off_peak(off_peak_fn: str | None, timestamp: datetime) -> bool:
    if off_peak_fn is None:
        return True
    if off_peak_fn == "deepseek_utc":
        utc_dt = timestamp.astimezone(UTC) if timestamp.tzinfo is not None else timestamp.replace(tzinfo=UTC)
        minute_of_day = utc_dt.hour * 60 + utc_dt.minute
        return minute_of_day >= (16 * 60 + 30) or minute_of_day < 30
    return False


def match_price_rule(
    provider: str,
    model: str,
    overrides: Iterable[ModelPriceRule] = (),
    *,
    currency: str | None = None,
) -> ModelPriceRule | None:
    """Find the most specific matching rule (user overrides first, then built-in)."""
    normalized_model = (model or "").strip().lower()
    if not normalized_model:
        return None
    allow_cross = provider in _CROSS_PROVIDER_SOURCES
    norm_currency = normalize_currency(currency) if currency else None

    def _pick(rules: Iterable[ModelPriceRule], candidate: str) -> ModelPriceRule | None:
        exact_provider: list[ModelPriceRule] = []
        wildcard: list[ModelPriceRule] = []
        cross_provider: list[ModelPriceRule] = []
        for rule in rules:
            if not _matches_prefix(candidate, rule.model_prefix):
                continue
            if rule.provider == provider:
                exact_provider.append(rule)
            elif rule.provider == "*":
                wildcard.append(rule)
            elif allow_cross:
                cross_provider.append(rule)
        if norm_currency:
            for bucket in (exact_provider, wildcard, cross_provider):
                matched_curr = [r for r in bucket if r.currency == norm_currency]
                if matched_curr:
                    return max(matched_curr, key=lambda r: len(r.model_prefix))
        buckets = (
            (exact_provider, cross_provider, wildcard)
            if allow_cross and norm_currency is None
            else (exact_provider, wildcard, cross_provider)
        )
        for bucket in buckets:
            if bucket:
                return max(bucket, key=lambda r: len(r.model_prefix))
        return None

    overrides_tuple = tuple(overrides)
    matched = _pick(overrides_tuple, normalized_model) or _pick(BUILTIN_PRICE_RULES, normalized_model)
    if matched is None and "/" in normalized_model:
        stripped = normalized_model.rsplit("/", 1)[-1].strip()
        if stripped:
            matched = _pick(overrides_tuple, stripped) or _pick(BUILTIN_PRICE_RULES, stripped)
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
    norm_currency = normalize_currency(fallback_currency) if fallback_currency else "CNY"
    rule = match_price_rule(provider, model, overrides, currency=norm_currency)
    if rule is None:
        return PriceEstimate(
            cost=None,
            cache_saved=None,
            currency=norm_currency,
            rule_id=None,
            off_peak_applied=False,
        )

    multiplier = Decimal("1")
    off_peak_applied = False
    if rule.off_peak_multiplier is not None and _is_off_peak(rule.off_peak_fn, timestamp):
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

    if usage.reasoning_included_in_output is True:
        if rule.reasoning_per_m is not None and usage.reasoning_tokens > 0:
            billed_output_tokens = max(0, usage.output_tokens - usage.reasoning_tokens)
            extra_reasoning_tokens = usage.reasoning_tokens
        else:
            billed_output_tokens = usage.output_tokens
            extra_reasoning_tokens = 0
    elif usage.reasoning_included_in_output is False:
        billed_output_tokens = usage.output_tokens
        extra_reasoning_tokens = usage.reasoning_tokens
    else:
        # Legacy fallback heuristic when reasoning_included_in_output is None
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
