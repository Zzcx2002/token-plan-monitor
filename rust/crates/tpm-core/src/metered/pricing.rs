#![forbid(unsafe_code)]

//! Pure tiered token pricing engine for pay-as-you-go API models.
//!
//! Exact parity with frozen Python `src/token_plan_monitor/metered/pricing.py`:
//! - 6-decimal `MidpointNearestEven` quantization via `tpm_core::decimal`
//! - Token-boundary prefix matching, vendor-prefix stripping, and cross-provider fallback
//! - `deepseek_utc` off-peak window (UTC 16:30..00:30)
//! - 3-state `reasoning_included_in_output` zero-double-counting
//! - Honesty rule: unmatched models return `cost = None` (never invent fallback prices).

use std::collections::BTreeMap;
use std::sync::OnceLock;

use chrono::{DateTime, Timelike, Utc};
use rust_decimal::Decimal;

use crate::decimal::{decimal_to_str, parse_decimal_str, quantize_cost_6dp};
use crate::error::{CoreError, CoreResult};
use crate::metered::pricing_catalog::{
    BuiltinPriceRuleSpec, BUILTIN_PRICE_RULE_SPECS, CATALOG_UPDATED_AT,
    METERED_PROVIDER_OPENAI_COMPAT,
};
use crate::schema::metered::{normalize_currency, ModelPriceRule as SchemaPriceRule};
use crate::schema::metered_ledger::TokenUsageBreakdown;

const ONE_MILLION: Decimal = Decimal::from_parts(1_000_000, 0, 0, false, 0);

/// Validated per-1M-token pricing rule with exact `Decimal` rates.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PriceRule {
    pub rule_id: String,
    pub provider: String,
    pub model_prefix: String,
    pub currency: String,
    pub input_per_m: Decimal,
    pub output_per_m: Decimal,
    pub cache_read_per_m: Option<Decimal>,
    pub cache_write_per_m: Option<Decimal>,
    pub reasoning_per_m: Option<Decimal>,
    pub off_peak_multiplier: Option<Decimal>,
    pub off_peak_fn: Option<String>,
    pub catalog_date: String,
}

impl PriceRule {
    #[allow(clippy::too_many_arguments)]
    pub fn new(
        rule_id: impl Into<String>,
        provider: impl Into<String>,
        model_prefix: impl Into<String>,
        currency: impl AsRef<str>,
        input_per_m: Decimal,
        output_per_m: Decimal,
        cache_read_per_m: Option<Decimal>,
        cache_write_per_m: Option<Decimal>,
        reasoning_per_m: Option<Decimal>,
        off_peak_multiplier: Option<Decimal>,
        off_peak_fn: Option<String>,
        catalog_date: impl Into<String>,
    ) -> CoreResult<Self> {
        let rid = rule_id.into();
        let prefix = model_prefix.into();
        if rid.trim().is_empty() || prefix.trim().is_empty() {
            return Err(CoreError::Validation(
                "rule_id and model_prefix must be non-empty".to_string(),
            ));
        }
        for (name, val) in [
            ("input_per_m", Some(input_per_m)),
            ("output_per_m", Some(output_per_m)),
            ("cache_read_per_m", cache_read_per_m),
            ("cache_write_per_m", cache_write_per_m),
            ("reasoning_per_m", reasoning_per_m),
        ] {
            if let Some(d) = val {
                if d.is_sign_negative() {
                    return Err(CoreError::Validation(format!(
                        "{name} must be non-negative"
                    )));
                }
            }
        }
        if let Some(mult) = off_peak_multiplier {
            if mult <= Decimal::ZERO {
                return Err(CoreError::Validation(
                    "off_peak_multiplier must be positive".to_string(),
                ));
            }
        }
        let cat_raw = catalog_date.into();
        let cat = if cat_raw.trim().is_empty() {
            CATALOG_UPDATED_AT.to_string()
        } else {
            cat_raw
        };
        let prov_raw = provider.into();
        let prov = if prov_raw.trim().is_empty() {
            "*".to_string()
        } else {
            prov_raw
        };
        Ok(Self {
            rule_id: rid,
            provider: prov,
            model_prefix: prefix.trim().to_ascii_lowercase(),
            currency: normalize_currency(Some(currency.as_ref()), "CNY"),
            input_per_m,
            output_per_m,
            cache_read_per_m,
            cache_write_per_m,
            reasoning_per_m,
            off_peak_multiplier,
            off_peak_fn,
            catalog_date: cat,
        })
    }

    pub fn from_schema(rule: &SchemaPriceRule) -> CoreResult<Self> {
        let parse_opt = |raw: &Option<String>, field: &str| -> CoreResult<Option<Decimal>> {
            match raw.as_deref() {
                None => Ok(None),
                Some(s) if s.trim().is_empty() => Ok(None),
                Some(s) => parse_decimal_str(s, field).map(Some),
            }
        };
        Self::new(
            rule.rule_id.clone(),
            rule.provider.clone(),
            rule.model_prefix.clone(),
            &rule.currency,
            parse_decimal_str(&rule.input_per_m, "input_per_m")?,
            parse_decimal_str(&rule.output_per_m, "output_per_m")?,
            parse_opt(&rule.cache_read_per_m, "cache_read_per_m")?,
            parse_opt(&rule.cache_write_per_m, "cache_write_per_m")?,
            parse_opt(&rule.reasoning_per_m, "reasoning_per_m")?,
            parse_opt(&rule.off_peak_multiplier, "off_peak_multiplier")?,
            rule.off_peak_fn.clone(),
            rule.catalog_date.clone(),
        )
    }

    pub fn to_schema(&self) -> SchemaPriceRule {
        SchemaPriceRule {
            rule_id: self.rule_id.clone(),
            provider: self.provider.clone(),
            model_prefix: self.model_prefix.clone(),
            currency: self.currency.clone(),
            input_per_m: decimal_to_str(self.input_per_m),
            output_per_m: decimal_to_str(self.output_per_m),
            cache_read_per_m: self.cache_read_per_m.map(decimal_to_str),
            cache_write_per_m: self.cache_write_per_m.map(decimal_to_str),
            reasoning_per_m: self.reasoning_per_m.map(decimal_to_str),
            off_peak_multiplier: self.off_peak_multiplier.map(decimal_to_str),
            off_peak_fn: self.off_peak_fn.clone(),
            catalog_date: self.catalog_date.clone(),
            extra: BTreeMap::new(),
        }
    }

    fn from_builtin_spec(spec: &BuiltinPriceRuleSpec) -> CoreResult<Self> {
        let parse_opt = |raw: Option<&str>, field: &str| -> CoreResult<Option<Decimal>> {
            match raw {
                None => Ok(None),
                Some(s) => parse_decimal_str(s, field).map(Some),
            }
        };
        Self::new(
            spec.rule_id,
            spec.provider,
            spec.model_prefix,
            spec.currency,
            parse_decimal_str(spec.input_per_m, "input_per_m")?,
            parse_decimal_str(spec.output_per_m, "output_per_m")?,
            parse_opt(spec.cache_read_per_m, "cache_read_per_m")?,
            parse_opt(spec.cache_write_per_m, "cache_write_per_m")?,
            parse_opt(spec.reasoning_per_m, "reasoning_per_m")?,
            parse_opt(spec.off_peak_multiplier, "off_peak_multiplier")?,
            spec.off_peak_fn.map(str::to_string),
            spec.catalog_date,
        )
    }
}

/// Result of pricing one token usage record.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PriceEstimate {
    pub cost: Option<Decimal>,
    pub cache_saved: Option<Decimal>,
    pub currency: String,
    pub rule_id: Option<String>,
    pub off_peak_applied: bool,
}

/// Return the parsed 68 built-in pricing rules (initialized once).
pub fn builtin_price_rules() -> &'static [PriceRule] {
    static RULES: OnceLock<Vec<PriceRule>> = OnceLock::new();
    RULES.get_or_init(|| {
        let mut out = Vec::with_capacity(BUILTIN_PRICE_RULE_SPECS.len());
        for spec in BUILTIN_PRICE_RULE_SPECS {
            if let Ok(rule) = PriceRule::from_builtin_spec(spec) {
                out.push(rule);
            }
        }
        out
    })
}

fn is_boundary_char(ch: char) -> bool {
    matches!(ch, '-' | '.' | '@' | ':')
}

fn matches_prefix(candidate: &str, prefix: &str) -> bool {
    if candidate == prefix {
        return true;
    }
    let Some(rest) = candidate.strip_prefix(prefix) else {
        return false;
    };
    if prefix.chars().last().is_some_and(is_boundary_char) {
        return true;
    }
    rest.chars().next().is_some_and(is_boundary_char)
}

pub fn is_off_peak(off_peak_fn: Option<&str>, timestamp: DateTime<Utc>) -> bool {
    match off_peak_fn {
        None => true,
        Some("deepseek_utc") => {
            let minute_of_day = timestamp.hour() * 60 + timestamp.minute();
            !(30..(16 * 60 + 30)).contains(&minute_of_day)
        }
        Some(_) => false,
    }
}

fn pick_longest<'a>(rules: &[&'a PriceRule]) -> Option<&'a PriceRule> {
    // Match Python's `max(bucket, key=lambda r: len(r.model_prefix))`:
    // Python's `max` returns the FIRST element achieving the maximum key.
    let mut best: Option<&'a PriceRule> = None;
    let mut best_len: usize = 0;
    for &rule in rules {
        let len = rule.model_prefix.chars().count();
        if best.is_none() || len > best_len {
            best = Some(rule);
            best_len = len;
        }
    }
    best
}

fn pick_rule<'a>(
    rules: &'a [PriceRule],
    provider: &str,
    candidate: &str,
    allow_cross: bool,
    norm_currency: Option<&str>,
) -> Option<&'a PriceRule> {
    let mut exact_provider = Vec::new();
    let mut wildcard = Vec::new();
    let mut cross_provider = Vec::new();
    for rule in rules {
        if !matches_prefix(candidate, &rule.model_prefix) {
            continue;
        }
        if rule.provider == provider {
            exact_provider.push(rule);
        } else if rule.provider == "*" {
            wildcard.push(rule);
        } else if allow_cross {
            cross_provider.push(rule);
        }
    }

    if let Some(curr) = norm_currency {
        for bucket in [&exact_provider, &wildcard, &cross_provider] {
            let matched: Vec<&PriceRule> = bucket
                .iter()
                .copied()
                .filter(|r| r.currency == curr)
                .collect();
            if !matched.is_empty() {
                return pick_longest(&matched);
            }
        }
    }

    let ordered: [&Vec<&PriceRule>; 3] = if allow_cross && norm_currency.is_none() {
        [&exact_provider, &cross_provider, &wildcard]
    } else {
        [&exact_provider, &wildcard, &cross_provider]
    };
    for bucket in ordered {
        if !bucket.is_empty() {
            return pick_longest(bucket);
        }
    }
    None
}

/// Find the most specific matching rule (user overrides first, then built-in catalog).
pub fn match_price_rule<'a>(
    provider: &str,
    model: &str,
    overrides: &'a [PriceRule],
    currency: Option<&str>,
) -> Option<&'a PriceRule>
where
    'static: 'a,
{
    let normalized_model = model.trim().to_ascii_lowercase();
    if normalized_model.is_empty() {
        return None;
    }
    let allow_cross = matches!(provider, METERED_PROVIDER_OPENAI_COMPAT | "local_log");
    let norm_curr = currency
        .filter(|c| !c.trim().is_empty())
        .map(|c| normalize_currency(Some(c), "CNY"));
    let norm_curr_ref = norm_curr.as_deref();
    let builtins = builtin_price_rules();

    let matched = pick_rule(
        overrides,
        provider,
        &normalized_model,
        allow_cross,
        norm_curr_ref,
    )
    .or_else(|| {
        pick_rule(
            builtins,
            provider,
            &normalized_model,
            allow_cross,
            norm_curr_ref,
        )
    });
    if matched.is_some() {
        return matched;
    }

    if let Some((_, tail)) = normalized_model.rsplit_once('/') {
        let stripped = tail.trim();
        if !stripped.is_empty() {
            return pick_rule(overrides, provider, stripped, allow_cross, norm_curr_ref)
                .or_else(|| pick_rule(builtins, provider, stripped, allow_cross, norm_curr_ref));
        }
    }
    None
}

/// Estimate cost and cache savings using tiered rates + optional off-peak discount.
pub fn estimate_cost(
    provider: &str,
    model: &str,
    usage: &TokenUsageBreakdown,
    timestamp: DateTime<Utc>,
    overrides: &[PriceRule],
    fallback_currency: &str,
) -> PriceEstimate {
    let norm_currency = if fallback_currency.trim().is_empty() {
        "CNY".to_string()
    } else {
        normalize_currency(Some(fallback_currency), "CNY")
    };
    let Some(rule) = match_price_rule(provider, model, overrides, Some(&norm_currency)) else {
        return PriceEstimate {
            cost: None,
            cache_saved: None,
            currency: norm_currency,
            rule_id: None,
            off_peak_applied: false,
        };
    };

    let (multiplier, off_peak_applied) = match rule.off_peak_multiplier {
        Some(mult) if is_off_peak(rule.off_peak_fn.as_deref(), timestamp) => (mult, true),
        _ => (Decimal::ONE, false),
    };

    let input_rate = rule.input_per_m * multiplier;
    let output_rate = rule.output_per_m * multiplier;
    let cache_read_rate = rule.cache_read_per_m.unwrap_or(rule.input_per_m) * multiplier;
    let cache_write_rate = rule.cache_write_per_m.unwrap_or(rule.input_per_m) * multiplier;
    let reasoning_rate = rule.reasoning_per_m.unwrap_or(rule.output_per_m) * multiplier;

    let (billed_output_tokens, extra_reasoning_tokens) = match usage.reasoning_included_in_output {
        Some(true) => {
            if rule.reasoning_per_m.is_some() && usage.reasoning_tokens > 0 {
                (
                    (usage.output_tokens - usage.reasoning_tokens).max(0),
                    usage.reasoning_tokens,
                )
            } else {
                (usage.output_tokens, 0)
            }
        }
        Some(false) => (usage.output_tokens, usage.reasoning_tokens),
        None => {
            if rule.reasoning_per_m.is_some()
                && usage.reasoning_tokens > 0
                && usage.reasoning_tokens <= usage.output_tokens
            {
                (
                    usage.output_tokens - usage.reasoning_tokens,
                    usage.reasoning_tokens,
                )
            } else {
                let extra = if usage.reasoning_tokens > usage.output_tokens {
                    usage.reasoning_tokens
                } else {
                    0
                };
                (usage.output_tokens, extra)
            }
        }
    };

    let total = (Decimal::from(usage.input_tokens) * input_rate
        + Decimal::from(billed_output_tokens) * output_rate
        + Decimal::from(usage.cache_read_tokens) * cache_read_rate
        + Decimal::from(usage.cache_write_tokens) * cache_write_rate
        + Decimal::from(extra_reasoning_tokens) * reasoning_rate)
        / ONE_MILLION;

    let cache_saved = if usage.cache_read_tokens > 0 && cache_read_rate < input_rate {
        let saved =
            (Decimal::from(usage.cache_read_tokens) * (input_rate - cache_read_rate)) / ONE_MILLION;
        Some(quantize_cost_6dp(saved))
    } else {
        None
    };

    PriceEstimate {
        cost: Some(quantize_cost_6dp(total)),
        cache_saved,
        currency: rule.currency.clone(),
        rule_id: Some(rule.rule_id.clone()),
        off_peak_applied,
    }
}

/// Compute quantized cost for one usage event (returns `None` when no rule matches).
pub fn compute_cost(
    provider: &str,
    model: &str,
    usage: &TokenUsageBreakdown,
    timestamp: DateTime<Utc>,
    overrides: &[PriceRule],
    fallback_currency: &str,
) -> Option<Decimal> {
    estimate_cost(
        provider,
        model,
        usage,
        timestamp,
        overrides,
        fallback_currency,
    )
    .cost
}

/// Compute quantized cache savings for one usage event (returns `None` when no savings apply).
pub fn compute_cache_saved(
    provider: &str,
    model: &str,
    usage: &TokenUsageBreakdown,
    timestamp: DateTime<Utc>,
    overrides: &[PriceRule],
    fallback_currency: &str,
) -> Option<Decimal> {
    estimate_cost(
        provider,
        model,
        usage,
        timestamp,
        overrides,
        fallback_currency,
    )
    .cache_saved
}
