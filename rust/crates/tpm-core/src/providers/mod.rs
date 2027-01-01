#![forbid(unsafe_code)]

//! Subscription quota providers (5 vendors), shared models, registry metadata,
//! and request signers (Volcengine SigV4 HMAC-SHA256 + Aliyun ACS3-HMAC-SHA256).

pub mod agy_cli;
pub mod antigravity;
pub mod antigravity_discovery;
pub mod antigravity_parser;
pub mod bailian;
pub mod bailian_client;
pub mod codex;
pub mod common;
pub mod mimo;
pub mod models;
pub mod plan_tier;
pub mod registry;
pub mod signing;
pub mod volcengine;

#[cfg(test)]
mod codex_tests;
#[cfg(test)]
mod tests;

pub use bailian_client::BailianClient;
pub use common::{
    classify_http_error, decode_json_response, is_auth_error, is_no_plan_provider_error,
    is_permission_denied_auth_error, optional_number, query_two_plans, require_number, safe_error,
};
pub use mimo::MIMO_TOKEN_PLAN_HOSTS;
pub use models::{
    api_key_credentials, canonical_plan_tier_token, classify_plan_tier_bucket, datetime_to_iso,
    default_region_for, extract_plan_tier, parse_reset_time, provider_label,
    sanitize_plan_tier_override, validate_region, Credentials, ErrorCategory, PlanIdentity,
    PlanTierBucket, ProviderErrorDetail, ProviderResult, ProviderStatus, QuotaWindow,
    UsageSnapshot, DEFAULT_ABSENT_PLAN_TTL_SECS, PROVIDER_ANTIGRAVITY, PROVIDER_BAILIAN,
    PROVIDER_CODEX, PROVIDER_DEFAULT_REGIONS, PROVIDER_IDS, PROVIDER_VOLCENGINE,
    PROVIDER_XIAOMI_MIMO,
};
pub use registry::{get_provider, ClaudeModelOption, ProviderSpec, PROVIDERS};
