#![forbid(unsafe_code)]

//! Built-in 68-rule reference pricing catalog (per 1M tokens), migrated verbatim
//! from frozen Python `src/token_plan_monitor/metered/pricing.py`.

pub const CATALOG_UPDATED_AT: &str = "2026-12-01";

pub const METERED_PROVIDER_VOLCENGINE: &str = "volcengine_metered";
pub const METERED_PROVIDER_BAILIAN: &str = "bailian_metered";
pub const METERED_PROVIDER_DEEPSEEK: &str = "deepseek";
pub const METERED_PROVIDER_XIAOMI_MIMO: &str = "xiaomi_mimo";
pub const METERED_PROVIDER_OPENAI_COMPAT: &str = "openai_compatible";

/// Static specification of one built-in price rule (parsed into `Decimal` on lookup).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BuiltinPriceRuleSpec {
    pub rule_id: &'static str,
    pub provider: &'static str,
    pub model_prefix: &'static str,
    pub currency: &'static str,
    pub input_per_m: &'static str,
    pub output_per_m: &'static str,
    pub cache_read_per_m: Option<&'static str>,
    pub cache_write_per_m: Option<&'static str>,
    pub reasoning_per_m: Option<&'static str>,
    pub off_peak_multiplier: Option<&'static str>,
    pub off_peak_fn: Option<&'static str>,
    pub catalog_date: &'static str,
}

#[allow(clippy::too_many_arguments)]
const fn rule(
    rule_id: &'static str,
    provider: &'static str,
    model_prefix: &'static str,
    currency: &'static str,
    input_per_m: &'static str,
    output_per_m: &'static str,
    cache_read_per_m: Option<&'static str>,
    cache_write_per_m: Option<&'static str>,
) -> BuiltinPriceRuleSpec {
    BuiltinPriceRuleSpec {
        rule_id,
        provider,
        model_prefix,
        currency,
        input_per_m,
        output_per_m,
        cache_read_per_m,
        cache_write_per_m,
        reasoning_per_m: None,
        off_peak_multiplier: None,
        off_peak_fn: None,
        catalog_date: CATALOG_UPDATED_AT,
    }
}

/// All 68 built-in per-1M-token pricing rules in exact catalog order.
#[rustfmt::skip]
pub const BUILTIN_PRICE_RULE_SPECS: &[BuiltinPriceRuleSpec] = &[
    // --- DeepSeek Official (CNY, unified V3/R1 pricing) ---
    rule("builtin.deepseek.chat", METERED_PROVIDER_DEEPSEEK, "deepseek-chat", "CNY", "2.0", "8.0", Some("0.2"), None),
    rule("builtin.deepseek.reasoner", METERED_PROVIDER_DEEPSEEK, "deepseek-reasoner", "CNY", "2.0", "8.0", Some("0.2"), None),
    rule("builtin.deepseek.flash", METERED_PROVIDER_DEEPSEEK, "deepseek-flash", "CNY", "2.1", "8.4", Some("0.04"), None),
    rule("builtin.deepseek.v4-pro", METERED_PROVIDER_DEEPSEEK, "deepseek-v4-pro", "CNY", "9.5", "28.5", Some("0.32"), None),
    // --- Xiaomi MiMo Official (CNY) ---
    rule("builtin.mimo.v2.6-pro", METERED_PROVIDER_XIAOMI_MIMO, "mimo-v2.6-pro", "CNY", "4.0", "16.0", Some("1.0"), None),
    rule("builtin.mimo.v2-pro", METERED_PROVIDER_XIAOMI_MIMO, "mimo-v2-pro", "CNY", "3.0", "12.0", Some("0.75"), None),
    rule("builtin.mimo.v2-flash", METERED_PROVIDER_XIAOMI_MIMO, "mimo-v2-flash", "CNY", "0.7", "2.1", Some("0.18"), None),
    // --- Volcengine Ark (CNY reference rates) ---
    rule("builtin.volcengine.doubao-seed-2-0-pro", METERED_PROVIDER_VOLCENGINE, "doubao-seed-2-0-pro", "CNY", "3.2", "16.0", Some("0.64"), None),
    rule("builtin.volcengine.doubao-seed-2-0-lite", METERED_PROVIDER_VOLCENGINE, "doubao-seed-2-0-lite", "CNY", "0.6", "3.6", Some("0.12"), None),
    rule("builtin.volcengine.doubao-seed-2-0-mini", METERED_PROVIDER_VOLCENGINE, "doubao-seed-2-0-mini", "CNY", "0.2", "2.0", Some("0.04"), None),
    rule("builtin.volcengine.doubao-seed-2", METERED_PROVIDER_VOLCENGINE, "doubao-seed-2", "CNY", "0.8", "8.0", Some("0.16"), None),
    rule("builtin.volcengine.doubao-seed-1-6", METERED_PROVIDER_VOLCENGINE, "doubao-seed-1-6", "CNY", "0.8", "8.0", Some("0.16"), None),
    rule("builtin.volcengine.doubao-1-5-pro", METERED_PROVIDER_VOLCENGINE, "doubao-1-5-pro", "CNY", "0.8", "2.0", Some("0.16"), None),
    rule("builtin.volcengine.deepseek-v3", METERED_PROVIDER_VOLCENGINE, "deepseek-v3", "CNY", "2.0", "8.0", Some("0.5"), None),
    rule("builtin.volcengine.deepseek-r1", METERED_PROVIDER_VOLCENGINE, "deepseek-r1", "CNY", "2.0", "8.0", Some("0.5"), None),
    // --- Aliyun Bailian (CNY reference rates) ---
    rule("builtin.bailian.qwen3.8-max", METERED_PROVIDER_BAILIAN, "qwen3.8-max", "CNY", "2.4", "9.6", Some("0.48"), None),
    rule("builtin.bailian.qwen3.8-flash", METERED_PROVIDER_BAILIAN, "qwen3.8-flash", "CNY", "0.15", "1.5", Some("0.03"), None),
    rule("builtin.bailian.qwen3-coder-plus", METERED_PROVIDER_BAILIAN, "qwen3-coder-plus", "CNY", "2.0", "8.0", Some("0.4"), None),
    rule("builtin.bailian.qwen3-max", METERED_PROVIDER_BAILIAN, "qwen3-max", "CNY", "2.4", "9.6", Some("0.48"), None),
    rule("builtin.bailian.qwen3-235b", METERED_PROVIDER_BAILIAN, "qwen3-235b", "CNY", "2.0", "8.0", Some("0.4"), None),
    rule("builtin.bailian.qwen3-plus", METERED_PROVIDER_BAILIAN, "qwen3-plus", "CNY", "0.8", "2.0", Some("0.16"), None),
    rule("builtin.bailian.qwen3-flash", METERED_PROVIDER_BAILIAN, "qwen3-flash", "CNY", "0.15", "1.5", Some("0.03"), None),
    rule("builtin.bailian.qwen3", METERED_PROVIDER_BAILIAN, "qwen3", "CNY", "0.8", "2.0", Some("0.16"), None),
    rule("builtin.bailian.qwen-max", METERED_PROVIDER_BAILIAN, "qwen-max", "CNY", "2.4", "9.6", Some("0.48"), None),
    rule("builtin.bailian.qwen-plus", METERED_PROVIDER_BAILIAN, "qwen-plus", "CNY", "0.8", "2.0", Some("0.16"), None),
    rule("builtin.bailian.qwen-turbo", METERED_PROVIDER_BAILIAN, "qwen-turbo", "CNY", "0.3", "0.6", Some("0.06"), None),
    // --- CN Open-weight / Multi-provider ---
    rule("builtin.global.deepseek-v3", "*", "deepseek-v3", "USD", "0.27", "1.10", Some("0.07"), None),
    rule("builtin.global.deepseek-r1", "*", "deepseek-r1", "USD", "0.55", "2.19", Some("0.14"), None),
    rule("builtin.global.kimi-k2-thinking", "*", "kimi-k2-thinking", "CNY", "4.0", "16.0", Some("1.0"), None),
    rule("builtin.global.kimi-k2.5", "*", "kimi-k2.5", "CNY", "4.0", "16.0", Some("1.0"), None),
    rule("builtin.global.kimi-k2", "*", "kimi-k2", "CNY", "4.0", "16.0", Some("1.0"), None),
    rule("builtin.global.glm-5", "*", "glm-5", "CNY", "4.0", "16.0", Some("1.0"), None),
    rule("builtin.global.glm-4.7", "*", "glm-4.7", "CNY", "2.0", "8.0", Some("0.4"), None),
    rule("builtin.global.glm-4.5", "*", "glm-4.5", "CNY", "2.0", "8.0", Some("0.4"), None),
    rule("builtin.global.minimax-m2.5", "*", "minimax-m2.5", "CNY", "2.1", "8.4", Some("0.21"), None),
    rule("builtin.global.minimax-m2", "*", "minimax-m2", "CNY", "2.1", "8.4", Some("0.21"), None),
    rule("builtin.global.minimax-m1", "*", "minimax-m1", "CNY", "1.0", "8.0", Some("0.2"), None),
    // --- Global / Claude Code & Codex passive log reference rates (USD) ---
    rule("builtin.global.claude-opus-4-6", "*", "claude-opus-4-6", "USD", "5.0", "25.0", Some("0.5"), Some("6.25")),
    rule("builtin.global.claude-opus-4-5", "*", "claude-opus-4-5", "USD", "5.0", "25.0", Some("0.5"), Some("6.25")),
    rule("builtin.global.claude-opus-4-1", "*", "claude-opus-4-1", "USD", "15.0", "75.0", Some("1.5"), Some("18.75")),
    rule("builtin.global.claude-opus-4", "*", "claude-opus-4", "USD", "15.0", "75.0", Some("1.5"), Some("18.75")),
    rule("builtin.global.claude-sonnet-4-6", "*", "claude-sonnet-4-6", "USD", "3.0", "15.0", Some("0.3"), Some("3.75")),
    rule("builtin.global.claude-sonnet-4-5", "*", "claude-sonnet-4-5", "USD", "3.0", "15.0", Some("0.3"), Some("3.75")),
    rule("builtin.global.claude-sonnet-4", "*", "claude-sonnet-4", "USD", "3.0", "15.0", Some("0.3"), Some("3.75")),
    rule("builtin.global.claude-3-7-sonnet", "*", "claude-3-7-sonnet", "USD", "3.0", "15.0", Some("0.3"), Some("3.75")),
    rule("builtin.global.claude-3-5-sonnet", "*", "claude-3-5-sonnet", "USD", "3.0", "15.0", Some("0.3"), Some("3.75")),
    rule("builtin.global.claude-haiku-4-5", "*", "claude-haiku-4-5", "USD", "1.0", "5.0", Some("0.1"), Some("1.25")),
    rule("builtin.global.claude-haiku-4", "*", "claude-haiku-4", "USD", "0.8", "4.0", Some("0.08"), Some("1.0")),
    rule("builtin.global.claude-3-5-haiku", "*", "claude-3-5-haiku", "USD", "0.8", "4.0", Some("0.08"), Some("1.0")),
    rule("builtin.global.gpt-5-nano", "*", "gpt-5-nano", "USD", "0.05", "0.4", Some("0.005"), None),
    rule("builtin.global.gpt-5-mini", "*", "gpt-5-mini", "USD", "0.25", "2.0", Some("0.025"), None),
    rule("builtin.global.gpt-5", "*", "gpt-5", "USD", "1.25", "10.0", Some("0.125"), None),
    rule("builtin.global.gpt-4.1-nano", "*", "gpt-4.1-nano", "USD", "0.10", "0.40", Some("0.025"), None),
    rule("builtin.global.gpt-4.1-mini", "*", "gpt-4.1-mini", "USD", "0.40", "1.60", Some("0.10"), None),
    rule("builtin.global.gpt-4.1", "*", "gpt-4.1", "USD", "2.0", "8.0", Some("0.5"), None),
    rule("builtin.global.gpt-4o-mini", "*", "gpt-4o-mini", "USD", "0.15", "0.60", Some("0.075"), None),
    rule("builtin.global.gpt-4o", "*", "gpt-4o", "USD", "2.50", "10.0", Some("1.25"), None),
    rule("builtin.global.o3-mini", "*", "o3-mini", "USD", "1.10", "4.40", Some("0.55"), None),
    rule("builtin.global.o3-pro", "*", "o3-pro", "USD", "20.0", "80.0", None, None),
    rule("builtin.global.o3", "*", "o3", "USD", "2.0", "8.0", Some("0.5"), None),
    rule("builtin.global.o4-mini", "*", "o4-mini", "USD", "1.1", "4.4", Some("0.275"), None),
    rule("builtin.global.gemini-4-neon", "*", "gemini-4-neon", "USD", "3.0", "15.0", Some("0.15"), None),
    rule("builtin.global.gemini-3.1-pro", "*", "gemini-3.1-pro", "USD", "2.0", "12.0", Some("0.20"), None),
    rule("builtin.global.gemini-3-pro", "*", "gemini-3-pro", "USD", "2.0", "12.0", Some("0.20"), None),
    rule("builtin.global.gemini-3-flash", "*", "gemini-3-flash", "USD", "0.5", "3.0", Some("0.05"), None),
    rule("builtin.global.gemini-2.5-pro", "*", "gemini-2.5-pro", "USD", "1.25", "10.0", Some("0.125"), None),
    rule("builtin.global.gemini-2.5-flash-lite", "*", "gemini-2.5-flash-lite", "USD", "0.10", "0.40", Some("0.01"), None),
    rule("builtin.global.gemini-2.5-flash", "*", "gemini-2.5-flash", "USD", "0.30", "2.50", Some("0.03"), None),
];
