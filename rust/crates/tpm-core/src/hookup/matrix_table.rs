#![forbid(unsafe_code)]

//! Declarative Plan x CLI route matrix composed from 7 `PLAN_SCOPE_SPECS` x 9 `HOOKUP_TARGETS`.

use crate::hookup::matrix::{
    ApiProtocol, ComplianceTier, ModelSourceKind, PlanCliRouteSpec, PlanScopeKind,
    QuotaDeductGuard, GENERAL_INTERACTIVE_NOTICE,
};
use crate::hookup::targets::{CliTarget, HOOKUP_TARGETS};

pub const BAILIAN_CODING_ENDPOINT_CN: &str = "cn";
pub const BAILIAN_CODING_ENDPOINT_INTL: &str = "intl";
pub const BAILIAN_CODING_HOST_CN: &str = "coding.dashscope.aliyuncs.com";
pub const BAILIAN_CODING_HOST_INTL: &str = "coding-intl.dashscope.aliyuncs.com";
pub const BAILIAN_CODING_QUOTA_BEIJING_ONLY_HINT: &str =
    "说明：百炼额度监控仅支持中国内地（北京）节点；国际站仅用于 CLI 接入推理端点。";

pub fn normalize_bailian_coding_endpoint(raw: &str) -> crate::error::CoreResult<&'static str> {
    match raw.trim().to_ascii_lowercase().as_str() {
        "" | "cn" | "cn-beijing" | "domestic" | "coding.dashscope.aliyuncs.com" => {
            Ok(BAILIAN_CODING_ENDPOINT_CN)
        }
        "intl" | "international" | "coding-intl" | "coding-intl.dashscope.aliyuncs.com" => {
            Ok(BAILIAN_CODING_ENDPOINT_INTL)
        }
        _ => Err(crate::error::CoreError::Validation(
            "百炼 Coding Plan 仅支持国内站（cn）或国际站（intl）接入端点".to_string(),
        )),
    }
}

pub const fn bailian_coding_host_for_endpoint(endpoint: &str) -> &'static str {
    let bytes = endpoint.as_bytes();
    if bytes.len() == 4
        && (bytes[0] == b'i' || bytes[0] == b'I')
        && (bytes[1] == b'n' || bytes[1] == b'N')
        && (bytes[2] == b't' || bytes[2] == b'T')
        && (bytes[3] == b'l' || bytes[3] == b'L')
    {
        BAILIAN_CODING_HOST_INTL
    } else {
        BAILIAN_CODING_HOST_CN
    }
}

pub fn bailian_coding_endpoint_from_base_url(base_url: &str) -> Option<&'static str> {
    let parsed = crate::hookup::url_util::split_url(base_url.trim()).ok()?;
    let host = parsed
        .hostname
        .as_deref()?
        .trim_end_matches('.')
        .to_ascii_lowercase();
    if host == BAILIAN_CODING_HOST_INTL {
        Some(BAILIAN_CODING_ENDPOINT_INTL)
    } else if host == BAILIAN_CODING_HOST_CN {
        Some(BAILIAN_CODING_ENDPOINT_CN)
    } else {
        None
    }
}

const KEY_PREFIX_BAILIAN_CODING: &[&str] = &["sk-sp-"];
const KEY_PREFIX_MIMO_TOKEN: &[&str] = crate::vault::MIMO_PLAN_KEY_PREFIXES;

const VOLC_CODING_PERSONAL_HINT: &str =
    "扣额核验：个人版与按量共用普通密钥池，已锁定专属路径，请勿改填按量地址。";
const VOLC_TEAM_HINT: &str = "扣额核验：请使用当前运行中的企业席位专属密钥并核对专属套餐地址。";
const VOLC_AGENT_PERSONAL_HINT: &str =
    "扣额核验：已锁定 Agent Plan 专属地址，请使用专属密钥并留意控制台超额后付费开关。";
const BAILIAN_CODING_HINT: &str = "扣额核验：百炼 Coding Plan 须使用专属 sk-sp- 前缀密钥。";
const BAILIAN_TOKEN_HINT: &str = "扣额核验：百炼 Token Plan 须使用对应专属推理密钥。";
const MIMO_TOKEN_HINT: &str =
    "扣额核验：小米 MiMo 套餐须使用 tp-/ttp-/tpp- 前缀密钥，严禁混用按量密钥。";

#[derive(Clone, Copy)]
struct PlanScopeTemplate {
    plan_scope: PlanScopeKind,
    anthropic_url_tpl: &'static str,
    openai_url_tpl: &'static str,
    codex_api_mode: &'static str,
    codex_protocol: ApiProtocol,
    default_model: &'static str,
    model_source: ModelSourceKind,
    quota_guard: QuotaDeductGuard,
    is_personal_data_auth: bool,
    key_pool_hint: &'static str,
}

const PLAN_SCOPE_SPECS: [PlanScopeTemplate; 7] = [
    PlanScopeTemplate {
        plan_scope: PlanScopeKind::VolcCodingPersonal,
        anthropic_url_tpl: "https://ark.{region}.volces.com/api/coding",
        openai_url_tpl: "https://ark.{region}.volces.com/api/coding/v3",
        codex_api_mode: "responses",
        codex_protocol: ApiProtocol::OpenAiResponses,
        default_model: "ark-code-latest",
        model_source: ModelSourceKind::LiveControlPlaneThenCache,
        quota_guard: QuotaDeductGuard::BlockPaygPathOnly,
        is_personal_data_auth: true,
        key_pool_hint: VOLC_CODING_PERSONAL_HINT,
    },
    PlanScopeTemplate {
        plan_scope: PlanScopeKind::VolcCodingTeam,
        anthropic_url_tpl: "https://ark.{region}.volces.com/api/coding",
        openai_url_tpl: "https://ark.{region}.volces.com/api/coding/v3",
        codex_api_mode: "responses",
        codex_protocol: ApiProtocol::OpenAiResponses,
        default_model: "ark-code-latest",
        model_source: ModelSourceKind::LiveControlPlaneThenCache,
        quota_guard: QuotaDeductGuard::BlockPaygAndRequireDedicatedKey,
        is_personal_data_auth: false,
        key_pool_hint: VOLC_TEAM_HINT,
    },
    PlanScopeTemplate {
        plan_scope: PlanScopeKind::VolcAgentPersonal,
        anthropic_url_tpl: "https://ark.{region}.volces.com/api/plan",
        openai_url_tpl: "https://ark.{region}.volces.com/api/plan/v3",
        codex_api_mode: "responses",
        codex_protocol: ApiProtocol::OpenAiResponses,
        default_model: "ark-code-latest",
        model_source: ModelSourceKind::LiveControlPlaneThenCache,
        quota_guard: QuotaDeductGuard::BlockPaygAndRequireDedicatedKey,
        is_personal_data_auth: true,
        key_pool_hint: VOLC_AGENT_PERSONAL_HINT,
    },
    PlanScopeTemplate {
        plan_scope: PlanScopeKind::VolcAgentTeam,
        anthropic_url_tpl: "https://ark.{region}.volces.com/api/plan",
        openai_url_tpl: "https://ark.{region}.volces.com/api/plan/v3",
        codex_api_mode: "responses",
        codex_protocol: ApiProtocol::OpenAiResponses,
        default_model: "ark-code-latest",
        model_source: ModelSourceKind::LiveControlPlaneThenCache,
        quota_guard: QuotaDeductGuard::BlockPaygAndRequireDedicatedKey,
        is_personal_data_auth: false,
        key_pool_hint: VOLC_TEAM_HINT,
    },
    PlanScopeTemplate {
        plan_scope: PlanScopeKind::BailianCoding,
        anthropic_url_tpl: "https://{bailian_coding_host}/apps/anthropic",
        openai_url_tpl: "https://{bailian_coding_host}/v1",
        codex_api_mode: "chat",
        codex_protocol: ApiProtocol::OpenAiChatCompletions,
        default_model: "auto",
        model_source: ModelSourceKind::LiveInferenceKeyElseStatic,
        quota_guard: QuotaDeductGuard::BlockPaygAndKeyPrefix(KEY_PREFIX_BAILIAN_CODING),
        is_personal_data_auth: true,
        key_pool_hint: BAILIAN_CODING_HINT,
    },
    PlanScopeTemplate {
        plan_scope: PlanScopeKind::BailianToken,
        anthropic_url_tpl: "https://token-plan.{region}.maas.aliyuncs.com/apps/anthropic",
        openai_url_tpl: "https://token-plan.{region}.maas.aliyuncs.com/compatible-mode/v1",
        codex_api_mode: "responses",
        codex_protocol: ApiProtocol::OpenAiResponses,
        default_model: "auto",
        model_source: ModelSourceKind::LiveInferenceKeyElseStatic,
        quota_guard: QuotaDeductGuard::BlockPaygAndRequireDedicatedKey,
        is_personal_data_auth: true,
        key_pool_hint: BAILIAN_TOKEN_HINT,
    },
    PlanScopeTemplate {
        plan_scope: PlanScopeKind::MimoToken,
        anthropic_url_tpl: "https://token-plan-{region}.xiaomimimo.com/anthropic",
        openai_url_tpl: "https://token-plan-{region}.xiaomimimo.com/v1",
        codex_api_mode: "responses",
        codex_protocol: ApiProtocol::OpenAiResponses,
        default_model: "mimo-v2.6-pro",
        model_source: ModelSourceKind::LivePlanKeyThenStatic,
        quota_guard: QuotaDeductGuard::BlockPaygAndKeyPrefix(KEY_PREFIX_MIMO_TOKEN),
        is_personal_data_auth: true,
        key_pool_hint: MIMO_TOKEN_HINT,
    },
];

const PLACEHOLDER_ROUTE: PlanCliRouteSpec = PlanCliRouteSpec {
    provider: "",
    plan_scope: PlanScopeKind::VolcCodingPersonal,
    cli_target: "",
    official_base_url_tpl: "",
    api_mode: "",
    protocol: ApiProtocol::OpenAiChatCompletions,
    auth_style: "",
    default_model: "",
    model_source: ModelSourceKind::LiveControlPlaneThenCache,
    quota_guard: QuotaDeductGuard::BlockPaygPathOnly,
    compliance_tier: ComplianceTier::GreenOfficialDirect,
    is_personal_data_auth: false,
    key_pool_hint: "",
    compliance_notice: GENERAL_INTERACTIVE_NOTICE,
};

const ROUTE_COUNT: usize = PLAN_SCOPE_SPECS.len() * 9;
const _: () = assert!(HOOKUP_TARGETS.len() == 9);

const fn build_plan_cli_matrix() -> [PlanCliRouteSpec; ROUTE_COUNT] {
    let mut out = [PLACEHOLDER_ROUTE; ROUTE_COUNT];
    let mut s = 0usize;
    while s < PLAN_SCOPE_SPECS.len() {
        let scope = PLAN_SCOPE_SPECS[s];
        let mut t = 0usize;
        while t < HOOKUP_TARGETS.len() {
            let target = HOOKUP_TARGETS[t];
            let (url_tpl, api_mode, protocol, auth_style) = match target.target {
                CliTarget::Claude => (
                    scope.anthropic_url_tpl,
                    "",
                    ApiProtocol::AnthropicMessages,
                    "api_key",
                ),
                CliTarget::Codex => (
                    scope.openai_url_tpl,
                    scope.codex_api_mode,
                    scope.codex_protocol,
                    "bearer",
                ),
                _ => (
                    scope.openai_url_tpl,
                    target.default_api_mode,
                    ApiProtocol::OpenAiChatCompletions,
                    target.default_auth_style,
                ),
            };
            out[s * 9 + t] = PlanCliRouteSpec {
                provider: scope.plan_scope.provider(),
                plan_scope: scope.plan_scope,
                cli_target: target.id,
                official_base_url_tpl: url_tpl,
                api_mode,
                protocol,
                auth_style,
                default_model: scope.default_model,
                model_source: scope.model_source,
                quota_guard: scope.quota_guard,
                compliance_tier: ComplianceTier::GreenOfficialDirect,
                is_personal_data_auth: scope.is_personal_data_auth,
                key_pool_hint: scope.key_pool_hint,
                compliance_notice: GENERAL_INTERACTIVE_NOTICE,
            };
            t += 1;
        }
        s += 1;
    }
    out
}

const MATRIX_DATA: [PlanCliRouteSpec; ROUTE_COUNT] = build_plan_cli_matrix();

pub const PLAN_CLI_MATRIX: &[PlanCliRouteSpec] = &MATRIX_DATA;

pub fn lookup_plan_cli_route(
    plan_scope: PlanScopeKind,
    cli_target: &str,
) -> Option<&'static PlanCliRouteSpec> {
    PLAN_CLI_MATRIX
        .iter()
        .find(|s| s.plan_scope == plan_scope && s.cli_target == cli_target)
}
