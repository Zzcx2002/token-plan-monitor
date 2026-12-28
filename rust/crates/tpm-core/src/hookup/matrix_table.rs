#![forbid(unsafe_code)]

//! Declarative Plan x CLI route matrix composed from 7 `PLAN_SCOPE_SPECS` x 9 `HOOKUP_TARGETS`.

use crate::hookup::matrix::{
    ApiProtocol, ComplianceTier, ModelSourceKind, PlanCliRouteSpec, PlanScopeKind,
    QuotaDeductGuard, GENERAL_INTERACTIVE_NOTICE,
};
use crate::hookup::targets::{CliTarget, HOOKUP_TARGETS};

const KEY_PREFIX_BAILIAN_CODING: &[&str] = &["sk-sp-"];
const KEY_PREFIX_MIMO_TOKEN: &[&str] = &["tp-", "ttp-", "tpp-"];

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
        anthropic_url_tpl: "https://coding.dashscope.aliyuncs.com/apps/anthropic",
        openai_url_tpl: "https://coding.dashscope.aliyuncs.com/v1",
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
