#![forbid(unsafe_code)]

//! Static Plan x CLI route table and validated region interpolation helpers.

use crate::error::{CoreError, CoreResult};
use crate::hookup::matrix::{
    ApiProtocol, ComplianceTier, ModelSourceKind, PlanCliRouteSpec, PlanScopeKind,
    QuotaDeductGuard, GENERAL_INTERACTIVE_NOTICE,
};
use crate::hookup::url_util::{
    normalize_single_trailing_dot, split_url, BAILIAN_CODING_HOSTS, BAILIAN_TOKEN_INTL_EXACT_HOST,
    MIMO_TOKEN_PLAN_HOSTS,
};
use crate::metered::proxy::router::double_percent_decode;
use crate::providers::models::validate_region;

const KEY_PREFIX_BAILIAN_CODING: &[&str] = &["sk-sp-"];
const KEY_PREFIX_MIMO_TOKEN: &[&str] = &["tp-", "ttp-", "tpp-"];

#[allow(clippy::too_many_arguments)]
const fn spec(
    plan_scope: PlanScopeKind,
    cli_target: &'static str,
    official_base_url_tpl: &'static str,
    api_mode: &'static str,
    protocol: ApiProtocol,
    auth_style: &'static str,
    default_model: &'static str,
    model_source: ModelSourceKind,
    quota_guard: QuotaDeductGuard,
    is_personal_data_auth: bool,
    key_pool_hint: &'static str,
    compliance_notice: &'static str,
) -> PlanCliRouteSpec {
    PlanCliRouteSpec {
        provider: plan_scope.provider(),
        plan_scope,
        cli_target,
        official_base_url_tpl,
        api_mode,
        protocol,
        auth_style,
        default_model,
        model_source,
        quota_guard,
        compliance_tier: ComplianceTier::GreenOfficialDirect,
        is_personal_data_auth,
        key_pool_hint,
        compliance_notice,
    }
}

const VOLC_CODING_PERSONAL_HINT: &str =
    "扣额核验：个人版与按量共用普通密钥池，已锁定专属路径，请勿改填按量地址。";
const VOLC_TEAM_HINT: &str = "扣额核验：请使用当前运行中的企业席位专属密钥并核对专属套餐地址。";
const VOLC_AGENT_PERSONAL_HINT: &str =
    "扣额核验：已锁定 Agent Plan 专属地址，请使用专属密钥并留意控制台超额后付费开关。";
const BAILIAN_CODING_HINT: &str = "扣额核验：百炼 Coding Plan 须使用专属 sk-sp- 前缀密钥。";
const BAILIAN_TOKEN_HINT: &str = "扣额核验：百炼 Token Plan 须使用对应专属推理密钥。";
const MIMO_TOKEN_HINT: &str =
    "扣额核验：小米 MiMo 套餐须使用 tp-/ttp-/tpp- 前缀密钥，严禁混用按量密钥。";

pub const PLAN_CLI_MATRIX: &[PlanCliRouteSpec] = &[
    // Volcengine Coding Plan (Personal)
    spec(
        PlanScopeKind::VolcCodingPersonal,
        "claude",
        "https://ark.{region}.volces.com/api/coding",
        "",
        ApiProtocol::AnthropicMessages,
        "api_key",
        "ark-code-latest",
        ModelSourceKind::LiveControlPlaneThenCache,
        QuotaDeductGuard::BlockPaygPathOnly,
        true,
        VOLC_CODING_PERSONAL_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    spec(
        PlanScopeKind::VolcCodingPersonal,
        "codex",
        "https://ark.{region}.volces.com/api/coding/v3",
        "responses",
        ApiProtocol::OpenAiResponses,
        "bearer",
        "ark-code-latest",
        ModelSourceKind::LiveControlPlaneThenCache,
        QuotaDeductGuard::BlockPaygPathOnly,
        true,
        VOLC_CODING_PERSONAL_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    spec(
        PlanScopeKind::VolcCodingPersonal,
        "hermes",
        "https://ark.{region}.volces.com/api/coding/v3",
        "chat_completions",
        ApiProtocol::OpenAiChatCompletions,
        "api_key",
        "ark-code-latest",
        ModelSourceKind::LiveControlPlaneThenCache,
        QuotaDeductGuard::BlockPaygPathOnly,
        true,
        VOLC_CODING_PERSONAL_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    spec(
        PlanScopeKind::VolcCodingPersonal,
        "openclaw",
        "https://ark.{region}.volces.com/api/coding/v3",
        "openai-completions",
        ApiProtocol::OpenAiChatCompletions,
        "api_key",
        "ark-code-latest",
        ModelSourceKind::LiveControlPlaneThenCache,
        QuotaDeductGuard::BlockPaygPathOnly,
        true,
        VOLC_CODING_PERSONAL_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    // Volcengine Coding Plan (Team)
    spec(
        PlanScopeKind::VolcCodingTeam,
        "claude",
        "https://ark.{region}.volces.com/api/coding",
        "",
        ApiProtocol::AnthropicMessages,
        "api_key",
        "ark-code-latest",
        ModelSourceKind::LiveControlPlaneThenCache,
        QuotaDeductGuard::BlockPaygAndRequireDedicatedKey,
        false,
        VOLC_TEAM_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    spec(
        PlanScopeKind::VolcCodingTeam,
        "codex",
        "https://ark.{region}.volces.com/api/coding/v3",
        "responses",
        ApiProtocol::OpenAiResponses,
        "bearer",
        "ark-code-latest",
        ModelSourceKind::LiveControlPlaneThenCache,
        QuotaDeductGuard::BlockPaygAndRequireDedicatedKey,
        false,
        VOLC_TEAM_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    spec(
        PlanScopeKind::VolcCodingTeam,
        "hermes",
        "https://ark.{region}.volces.com/api/coding/v3",
        "chat_completions",
        ApiProtocol::OpenAiChatCompletions,
        "api_key",
        "ark-code-latest",
        ModelSourceKind::LiveControlPlaneThenCache,
        QuotaDeductGuard::BlockPaygAndRequireDedicatedKey,
        false,
        VOLC_TEAM_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    spec(
        PlanScopeKind::VolcCodingTeam,
        "openclaw",
        "https://ark.{region}.volces.com/api/coding/v3",
        "openai-completions",
        ApiProtocol::OpenAiChatCompletions,
        "api_key",
        "ark-code-latest",
        ModelSourceKind::LiveControlPlaneThenCache,
        QuotaDeductGuard::BlockPaygAndRequireDedicatedKey,
        false,
        VOLC_TEAM_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    // Volcengine Agent Plan (Personal)
    spec(
        PlanScopeKind::VolcAgentPersonal,
        "claude",
        "https://ark.{region}.volces.com/api/plan",
        "",
        ApiProtocol::AnthropicMessages,
        "api_key",
        "ark-code-latest",
        ModelSourceKind::LiveControlPlaneThenCache,
        QuotaDeductGuard::BlockPaygAndRequireDedicatedKey,
        true,
        VOLC_AGENT_PERSONAL_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    spec(
        PlanScopeKind::VolcAgentPersonal,
        "codex",
        "https://ark.{region}.volces.com/api/plan/v3",
        "responses",
        ApiProtocol::OpenAiResponses,
        "bearer",
        "ark-code-latest",
        ModelSourceKind::LiveControlPlaneThenCache,
        QuotaDeductGuard::BlockPaygAndRequireDedicatedKey,
        true,
        VOLC_AGENT_PERSONAL_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    spec(
        PlanScopeKind::VolcAgentPersonal,
        "hermes",
        "https://ark.{region}.volces.com/api/plan/v3",
        "chat_completions",
        ApiProtocol::OpenAiChatCompletions,
        "api_key",
        "ark-code-latest",
        ModelSourceKind::LiveControlPlaneThenCache,
        QuotaDeductGuard::BlockPaygAndRequireDedicatedKey,
        true,
        VOLC_AGENT_PERSONAL_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    spec(
        PlanScopeKind::VolcAgentPersonal,
        "openclaw",
        "https://ark.{region}.volces.com/api/plan/v3",
        "openai-completions",
        ApiProtocol::OpenAiChatCompletions,
        "api_key",
        "ark-code-latest",
        ModelSourceKind::LiveControlPlaneThenCache,
        QuotaDeductGuard::BlockPaygAndRequireDedicatedKey,
        true,
        VOLC_AGENT_PERSONAL_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    // Volcengine Agent Plan (Team)
    spec(
        PlanScopeKind::VolcAgentTeam,
        "claude",
        "https://ark.{region}.volces.com/api/plan",
        "",
        ApiProtocol::AnthropicMessages,
        "api_key",
        "ark-code-latest",
        ModelSourceKind::LiveControlPlaneThenCache,
        QuotaDeductGuard::BlockPaygAndRequireDedicatedKey,
        false,
        VOLC_TEAM_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    spec(
        PlanScopeKind::VolcAgentTeam,
        "codex",
        "https://ark.{region}.volces.com/api/plan/v3",
        "responses",
        ApiProtocol::OpenAiResponses,
        "bearer",
        "ark-code-latest",
        ModelSourceKind::LiveControlPlaneThenCache,
        QuotaDeductGuard::BlockPaygAndRequireDedicatedKey,
        false,
        VOLC_TEAM_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    spec(
        PlanScopeKind::VolcAgentTeam,
        "hermes",
        "https://ark.{region}.volces.com/api/plan/v3",
        "chat_completions",
        ApiProtocol::OpenAiChatCompletions,
        "api_key",
        "ark-code-latest",
        ModelSourceKind::LiveControlPlaneThenCache,
        QuotaDeductGuard::BlockPaygAndRequireDedicatedKey,
        false,
        VOLC_TEAM_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    spec(
        PlanScopeKind::VolcAgentTeam,
        "openclaw",
        "https://ark.{region}.volces.com/api/plan/v3",
        "openai-completions",
        ApiProtocol::OpenAiChatCompletions,
        "api_key",
        "ark-code-latest",
        ModelSourceKind::LiveControlPlaneThenCache,
        QuotaDeductGuard::BlockPaygAndRequireDedicatedKey,
        false,
        VOLC_TEAM_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    // Bailian Coding Plan
    spec(
        PlanScopeKind::BailianCoding,
        "claude",
        "https://coding.dashscope.aliyuncs.com/apps/anthropic",
        "",
        ApiProtocol::AnthropicMessages,
        "api_key",
        "auto",
        ModelSourceKind::LiveInferenceKeyElseStatic,
        QuotaDeductGuard::BlockPaygAndKeyPrefix(KEY_PREFIX_BAILIAN_CODING),
        true,
        BAILIAN_CODING_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    spec(
        PlanScopeKind::BailianCoding,
        "codex",
        "https://coding.dashscope.aliyuncs.com/v1",
        "chat",
        ApiProtocol::OpenAiChatCompletions,
        "bearer",
        "auto",
        ModelSourceKind::LiveInferenceKeyElseStatic,
        QuotaDeductGuard::BlockPaygAndKeyPrefix(KEY_PREFIX_BAILIAN_CODING),
        true,
        BAILIAN_CODING_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    spec(
        PlanScopeKind::BailianCoding,
        "hermes",
        "https://coding.dashscope.aliyuncs.com/v1",
        "chat_completions",
        ApiProtocol::OpenAiChatCompletions,
        "api_key",
        "auto",
        ModelSourceKind::LiveInferenceKeyElseStatic,
        QuotaDeductGuard::BlockPaygAndKeyPrefix(KEY_PREFIX_BAILIAN_CODING),
        true,
        BAILIAN_CODING_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    spec(
        PlanScopeKind::BailianCoding,
        "openclaw",
        "https://coding.dashscope.aliyuncs.com/v1",
        "openai-completions",
        ApiProtocol::OpenAiChatCompletions,
        "api_key",
        "auto",
        ModelSourceKind::LiveInferenceKeyElseStatic,
        QuotaDeductGuard::BlockPaygAndKeyPrefix(KEY_PREFIX_BAILIAN_CODING),
        true,
        BAILIAN_CODING_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    // Bailian Token Plan
    spec(
        PlanScopeKind::BailianToken,
        "claude",
        "https://token-plan.{region}.maas.aliyuncs.com/apps/anthropic",
        "",
        ApiProtocol::AnthropicMessages,
        "api_key",
        "auto",
        ModelSourceKind::LiveInferenceKeyElseStatic,
        QuotaDeductGuard::BlockPaygAndRequireDedicatedKey,
        true,
        BAILIAN_TOKEN_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    spec(
        PlanScopeKind::BailianToken,
        "codex",
        "https://token-plan.{region}.maas.aliyuncs.com/compatible-mode/v1",
        "responses",
        ApiProtocol::OpenAiResponses,
        "bearer",
        "auto",
        ModelSourceKind::LiveInferenceKeyElseStatic,
        QuotaDeductGuard::BlockPaygAndRequireDedicatedKey,
        true,
        BAILIAN_TOKEN_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    spec(
        PlanScopeKind::BailianToken,
        "hermes",
        "https://token-plan.{region}.maas.aliyuncs.com/compatible-mode/v1",
        "chat_completions",
        ApiProtocol::OpenAiChatCompletions,
        "api_key",
        "auto",
        ModelSourceKind::LiveInferenceKeyElseStatic,
        QuotaDeductGuard::BlockPaygAndRequireDedicatedKey,
        true,
        BAILIAN_TOKEN_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    spec(
        PlanScopeKind::BailianToken,
        "openclaw",
        "https://token-plan.{region}.maas.aliyuncs.com/compatible-mode/v1",
        "openai-completions",
        ApiProtocol::OpenAiChatCompletions,
        "api_key",
        "auto",
        ModelSourceKind::LiveInferenceKeyElseStatic,
        QuotaDeductGuard::BlockPaygAndRequireDedicatedKey,
        true,
        BAILIAN_TOKEN_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    // Xiaomi MiMo Token Plan
    spec(
        PlanScopeKind::MimoToken,
        "claude",
        "https://token-plan-{region}.xiaomimimo.com/anthropic",
        "",
        ApiProtocol::AnthropicMessages,
        "api_key",
        "mimo-v2.6-pro",
        ModelSourceKind::LivePlanKeyThenStatic,
        QuotaDeductGuard::BlockPaygAndKeyPrefix(KEY_PREFIX_MIMO_TOKEN),
        true,
        MIMO_TOKEN_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    spec(
        PlanScopeKind::MimoToken,
        "codex",
        "https://token-plan-{region}.xiaomimimo.com/v1",
        "responses",
        ApiProtocol::OpenAiResponses,
        "bearer",
        "mimo-v2.6-pro",
        ModelSourceKind::LivePlanKeyThenStatic,
        QuotaDeductGuard::BlockPaygAndKeyPrefix(KEY_PREFIX_MIMO_TOKEN),
        true,
        MIMO_TOKEN_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    spec(
        PlanScopeKind::MimoToken,
        "hermes",
        "https://token-plan-{region}.xiaomimimo.com/v1",
        "chat_completions",
        ApiProtocol::OpenAiChatCompletions,
        "api_key",
        "mimo-v2.6-pro",
        ModelSourceKind::LivePlanKeyThenStatic,
        QuotaDeductGuard::BlockPaygAndKeyPrefix(KEY_PREFIX_MIMO_TOKEN),
        true,
        MIMO_TOKEN_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
    spec(
        PlanScopeKind::MimoToken,
        "openclaw",
        "https://token-plan-{region}.xiaomimimo.com/v1",
        "openai-completions",
        ApiProtocol::OpenAiChatCompletions,
        "api_key",
        "mimo-v2.6-pro",
        ModelSourceKind::LivePlanKeyThenStatic,
        QuotaDeductGuard::BlockPaygAndKeyPrefix(KEY_PREFIX_MIMO_TOKEN),
        true,
        MIMO_TOKEN_HINT,
        GENERAL_INTERACTIVE_NOTICE,
    ),
];

pub fn lookup_plan_cli_route(
    plan_scope: PlanScopeKind,
    cli_target: &str,
) -> Option<&'static PlanCliRouteSpec> {
    PLAN_CLI_MATRIX
        .iter()
        .find(|s| s.plan_scope == plan_scope && s.cli_target == cli_target)
}

pub fn resolve_route_base_url(spec: &PlanCliRouteSpec, region: &str) -> CoreResult<String> {
    let candidate = if region.trim().is_empty() {
        spec.plan_scope.default_region()
    } else {
        region.trim()
    };
    let valid =
        validate_region(spec.provider, candidate).map_err(|e| CoreError::Validation(e.message))?;
    Ok(spec.official_base_url_tpl.replace("{region}", &valid))
}

pub fn resolve_route_base_url_for_mode(
    spec: &PlanCliRouteSpec,
    region: &str,
    api_mode: &str,
) -> CoreResult<String> {
    let mode_lower = api_mode.trim().to_ascii_lowercase();
    let is_anthropic = matches!(
        mode_lower.as_str(),
        "anthropic_messages" | "anthropic-messages"
    );
    if is_anthropic && matches!(spec.cli_target, "hermes" | "openclaw") {
        if let Some(anthropic_spec) = lookup_plan_cli_route(spec.plan_scope, "claude") {
            return resolve_route_base_url(anthropic_spec, region);
        }
    }
    resolve_route_base_url(spec, region)
}

fn matches_plan_path(path: &str) -> bool {
    let mut stack: Vec<&str> = Vec::new();
    for seg in path.split(['/', '\\']) {
        match seg {
            "" | "." => {}
            ".." => {
                stack.pop();
            }
            s => stack.push(s),
        }
    }
    stack.len() >= 2
        && stack[0].eq_ignore_ascii_case("api")
        && (stack[1].eq_ignore_ascii_case("coding") || stack[1].eq_ignore_ascii_case("plan"))
}

/// Shared Plan-domain/path blacklist used by `metered::proxy::router` (`FR-COMP-01`).
#[inline(never)]
pub fn is_plan_endpoint_for_proxy_blacklist(raw_url: &str) -> bool {
    let trimmed = raw_url.trim();
    let Some((_, after_scheme)) = trimmed.split_once("://") else {
        return false;
    };
    let before_qf = after_scheme.split(['?', '#']).next().unwrap_or("");
    let (authority, path) = match before_qf.find(['/', '\\']) {
        Some(idx) => (&before_qf[..idx], &before_qf[idx..]),
        None => (before_qf, ""),
    };
    let hostport = authority.rsplit_once('@').map_or(authority, |(_, hp)| hp);
    let raw_host = if let Some(rest) = hostport.strip_prefix('[') {
        rest.split(']').next().unwrap_or("")
    } else {
        hostport.rsplit_once(':').map_or(hostport, |(h, _)| h)
    };
    let host = raw_host.trim_end_matches('.').to_ascii_lowercase();
    if BAILIAN_CODING_HOSTS.contains(&host.as_str())
        || host == BAILIAN_TOKEN_INTL_EXACT_HOST
        || MIMO_TOKEN_PLAN_HOSTS.contains(&host.as_str())
        || (host.starts_with("token-plan.") && host.ends_with(".maas.aliyuncs.com"))
        || (host.starts_with("token-plan-") && host.ends_with(".xiaomimimo.com"))
    {
        return true;
    }
    if matches_plan_path(path) {
        return true;
    }
    matches_plan_path(&double_percent_decode(path))
}

/// Canonicalize a validated Plan Base URL before persistence (`M-2`).
pub fn canonicalize_plan_base_url(raw: &str) -> CoreResult<String> {
    let trimmed = raw.trim();
    if trimmed.is_empty()
        || trimmed
            .chars()
            .any(|c| c.is_whitespace() || (c as u32) < 32 || (c as u32) == 127)
        || trimmed.contains('?')
        || trimmed.contains('#')
        || trimmed.contains('\\')
    {
        return Err(CoreError::Validation(
            "套餐地址不能为空，且不能包含空格、控制字符、反斜杠、查询参数或锚点".to_string(),
        ));
    }
    let parsed =
        split_url(trimmed).map_err(|_| CoreError::Validation("套餐地址格式无效".to_string()))?;
    if parsed.has_userinfo || parsed.scheme != "https" || !parsed.port.is_none_or(|p| p == 443) {
        return Err(CoreError::Validation(
            "已拦截：套餐模式仅允许无凭据的 HTTPS 默认 443 端口地址".to_string(),
        ));
    }
    let Some(host) = parsed
        .hostname
        .as_deref()
        .and_then(normalize_single_trailing_dot)
    else {
        return Err(CoreError::Validation(
            "套餐地址缺少主机名或包含非法多点后缀".to_string(),
        ));
    };
    let path = parsed.path.trim_end_matches('/').to_ascii_lowercase();
    Ok(format!("https://{host}{path}"))
}
