#![forbid(unsafe_code)]

//! Single-source static Plan x CLI route matrix, anti-PAYG quota guard,
//! exact official Plan host helpers, and pure-Chinese compliance disclosures.

use crate::hookup::catalog_parse::is_valid_model_id;
pub use crate::hookup::matrix_table::{
    bailian_coding_endpoint_from_base_url, bailian_coding_host_for_endpoint, lookup_plan_cli_route,
    normalize_bailian_coding_endpoint, BAILIAN_CODING_ENDPOINT_CN, BAILIAN_CODING_ENDPOINT_INTL,
    BAILIAN_CODING_HOST_CN, BAILIAN_CODING_HOST_INTL, BAILIAN_CODING_QUOTA_BEIJING_ONLY_HINT,
    PLAN_CLI_MATRIX,
};
pub use crate::hookup::matrix_url::{
    canonicalize_plan_base_url, is_plan_endpoint_for_proxy_blacklist, resolve_route_base_url,
    resolve_route_base_url_for_mode,
};
use crate::hookup::targets::get_hookup_target;
use crate::hookup::url_util::{
    is_exact_bailian_coding_host, is_exact_bailian_token_host, is_exact_volc_ark_host,
    is_valid_env_key, normalize_single_trailing_dot, split_url, MIMO_TOKEN_PLAN_HOSTS,
};
use crate::http::is_loopback_host;
use crate::metered::proxy::ssrf::is_forbidden_host;
use crate::providers::{PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO};

pub const GENERAL_INTERACTIVE_NOTICE: &str =
    "合规说明：本次仅在本机写入直连官方套餐地址的配置文件（不经中转代理、不修改客户端标识）；请仅限本人交互式编程或智能体使用，勿用于共享、转售或无人值守自动化后端。";
pub const PERSONAL_DATA_PRIVACY_NOTICE: &str =
    "隐私提示：个人版套餐适用官方数据授权协议，交互内容可能用于模型优化；涉密或商业保密项目请改用企业版或按量付费。";
pub const ENTERPRISE_DATA_PRIVACY_NOTICE: &str =
    "隐私说明：企业版套餐承诺不留存交互数据用于模型优化，请确认使用本人已分配且处于运行中的席位专属密钥。";
pub const VOLC_AGENT_OVERAGE_NOTICE: &str =
    "费用提醒：火山方舟 Agent Plan 控制台设有“超额后付费”开关，额度耗尽后若开启将转按量扣费；请仅作只读核对，本工具不会代开该开关。";
pub const PLAN_AGREEMENT_REQUIRED_NOTICE: &str =
    "需本人确认协议：检测到三方渠道首用需签署数据授权协议，请前往厂商官方控制台完成签署后再重试，本工具不会代签或绕过协议。";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PlanScopeKind {
    VolcCodingPersonal,
    VolcCodingTeam,
    VolcAgentPersonal,
    VolcAgentTeam,
    BailianCoding,
    BailianToken,
    MimoToken,
}

impl PlanScopeKind {
    pub const ALL: &[Self] = &[
        Self::VolcCodingPersonal,
        Self::VolcCodingTeam,
        Self::VolcAgentPersonal,
        Self::VolcAgentTeam,
        Self::BailianCoding,
        Self::BailianToken,
        Self::MimoToken,
    ];

    pub const fn provider(self) -> &'static str {
        match self {
            Self::VolcCodingPersonal
            | Self::VolcCodingTeam
            | Self::VolcAgentPersonal
            | Self::VolcAgentTeam => PROVIDER_VOLCENGINE,
            Self::BailianCoding | Self::BailianToken => PROVIDER_BAILIAN,
            Self::MimoToken => PROVIDER_XIAOMI_MIMO,
        }
    }

    pub const fn plan_type_str(self) -> &'static str {
        match self {
            Self::VolcCodingPersonal | Self::VolcCodingTeam | Self::BailianCoding => "coding_plan",
            Self::VolcAgentPersonal | Self::VolcAgentTeam => "agent_plan",
            Self::BailianToken | Self::MimoToken => "token_plan",
        }
    }

    pub const fn canonical_scope_slug(self) -> &'static str {
        match self {
            Self::VolcCodingPersonal | Self::BailianCoding => "coding_plan",
            Self::VolcCodingTeam => "coding_plan_team",
            Self::VolcAgentPersonal => "agent_plan",
            Self::VolcAgentTeam => "agent_plan_team",
            Self::BailianToken | Self::MimoToken => "token_plan",
        }
    }

    pub const fn is_team(self) -> bool {
        matches!(self, Self::VolcCodingTeam | Self::VolcAgentTeam)
    }

    pub const fn is_volc_agent(self) -> bool {
        matches!(self, Self::VolcAgentPersonal | Self::VolcAgentTeam)
    }

    pub const fn default_region(self) -> &'static str {
        match self {
            Self::MimoToken => "cn",
            _ => "cn-beijing",
        }
    }

    pub fn from_provider_and_scope(provider: &str, scope: &str, is_team: bool) -> Option<Self> {
        match (provider.trim(), scope.trim(), is_team) {
            (PROVIDER_VOLCENGINE, "coding_plan", false) => Some(Self::VolcCodingPersonal),
            (PROVIDER_VOLCENGINE, "coding_plan", true) => Some(Self::VolcCodingTeam),
            (PROVIDER_VOLCENGINE, "agent_plan", false) => Some(Self::VolcAgentPersonal),
            (PROVIDER_VOLCENGINE, "agent_plan", true) => Some(Self::VolcAgentTeam),
            (PROVIDER_BAILIAN, "coding_plan", _) => Some(Self::BailianCoding),
            (PROVIDER_BAILIAN, "token_plan", _) => Some(Self::BailianToken),
            (PROVIDER_XIAOMI_MIMO, "token_plan", _) => Some(Self::MimoToken),
            _ => None,
        }
    }

    pub const fn display_label(self) -> &'static str {
        match self {
            Self::VolcCodingPersonal => "火山方舟 Coding Plan（个人版）",
            Self::VolcCodingTeam => "火山方舟 Coding Plan（企业版）",
            Self::VolcAgentPersonal => "火山方舟 Agent Plan（个人版）",
            Self::VolcAgentTeam => "火山方舟 Agent Plan（企业版）",
            Self::BailianCoding => "阿里云百炼 Coding Plan",
            Self::BailianToken => "阿里云百炼 Token Plan",
            Self::MimoToken => "小米 MiMo Token Plan",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ApiProtocol {
    AnthropicMessages,
    OpenAiResponses,
    OpenAiChatCompletions,
}

impl ApiProtocol {
    pub const fn display_label(self) -> &'static str {
        match self {
            Self::AnthropicMessages => "Anthropic",
            Self::OpenAiResponses => "OpenAI Responses",
            Self::OpenAiChatCompletions => "OpenAI Chat",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ModelSourceKind {
    LiveControlPlaneThenCache,
    LivePlanKeyThenStatic,
    LiveInferenceKeyElseStatic,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum QuotaDeductGuard {
    BlockPaygPathOnly,
    BlockPaygAndRequireDedicatedKey,
    BlockPaygAndKeyPrefix(&'static [&'static str]),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ComplianceTier {
    GreenOfficialDirect,
    YellowConditionalNotice,
    RedBlocked,
}

#[derive(Debug, Clone, Copy)]
pub struct PlanCliRouteSpec {
    pub provider: &'static str,
    pub plan_scope: PlanScopeKind,
    pub cli_target: &'static str,
    pub official_base_url_tpl: &'static str,
    pub api_mode: &'static str,
    pub protocol: ApiProtocol,
    pub auth_style: &'static str,
    pub default_model: &'static str,
    pub model_source: ModelSourceKind,
    pub quota_guard: QuotaDeductGuard,
    pub compliance_tier: ComplianceTier,
    pub is_personal_data_auth: bool,
    pub key_pool_hint: &'static str,
    pub compliance_notice: &'static str,
}

pub fn is_official_plan_host_for_provider(provider: &str, host: &str) -> bool {
    let Some(clean) = normalize_single_trailing_dot(host) else {
        return false;
    };
    match provider {
        PROVIDER_VOLCENGINE => is_exact_volc_ark_host(&clean),
        PROVIDER_BAILIAN => {
            is_exact_bailian_coding_host(&clean) || is_exact_bailian_token_host(&clean)
        }
        PROVIDER_XIAOMI_MIMO => MIMO_TOKEN_PLAN_HOSTS.contains(&clean.as_str()),
        _ => false,
    }
}

pub fn compliance_disclosures_for(plan_scope: PlanScopeKind) -> Vec<&'static str> {
    let mut out = Vec::with_capacity(4);
    out.push(GENERAL_INTERACTIVE_NOTICE);
    if plan_scope.is_team() {
        out.push(ENTERPRISE_DATA_PRIVACY_NOTICE);
    } else {
        out.push(PERSONAL_DATA_PRIVACY_NOTICE);
    }
    if plan_scope.is_volc_agent() {
        out.push(VOLC_AGENT_OVERAGE_NOTICE);
    }
    out
}

#[derive(Clone)]
pub struct QuotaGuardInput<'a> {
    pub plan_scope: PlanScopeKind,
    pub cli_target: &'static str,
    pub base_url: &'a str,
    pub api_mode: &'a str,
    pub auth_style: &'a str,
    pub api_key: &'a str,
    pub env_key: &'a str,
    pub model: &'a str,
    pub known_allowlist: Option<&'a [String]>,
    pub custom_headers: &'a [(String, String)],
    pub plan_agreement_required: bool,
}

impl std::fmt::Debug for QuotaGuardInput<'_> {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("QuotaGuardInput")
            .field("plan_scope", &self.plan_scope)
            .field("cli_target", &self.cli_target)
            .field("base_url", &self.base_url)
            .field("api_mode", &self.api_mode)
            .field("auth_style", &self.auth_style)
            .field("api_key", &"<redacted>")
            .field("env_key", &self.env_key)
            .field("model", &self.model)
            .field("plan_agreement_required", &self.plan_agreement_required)
            .finish()
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum QuotaGuardVerdict {
    Allow {
        tier: ComplianceTier,
        notices: Vec<&'static str>,
    },
    AllowWithWarning {
        out_of_allowlist: bool,
        warnings: Vec<String>,
        notices: Vec<&'static str>,
    },
    Block(String),
}

fn is_anthropic_request(cli_target: &str, mode_lower: &str) -> bool {
    get_hookup_target(cli_target).is_ok_and(|t| t.is_anthropic_mode(mode_lower))
}

fn validate_cli_mode_and_auth(
    cli_target: &str,
    mode_lower: &str,
    auth_lower: &str,
) -> Result<(), &'static str> {
    let Ok(spec) = get_hookup_target(cli_target) else {
        return Err("已拦截：协议模式与目标客户端不兼容");
    };
    if !spec.supports_api_mode(mode_lower) {
        return Err("已拦截：协议模式与目标客户端不兼容");
    }
    if !spec.supports_auth_style(auth_lower) {
        return Err("已拦截：鉴权方式与目标客户端不兼容");
    }
    Ok(())
}

fn check_plan_host_and_path(
    scope: PlanScopeKind,
    cli_target: &str,
    api_mode: &str,
    host: &str,
    path: &str,
) -> Result<(), &'static str> {
    let want_anthropic = is_anthropic_request(cli_target, api_mode);
    match scope {
        PlanScopeKind::VolcCodingPersonal | PlanScopeKind::VolcCodingTeam => {
            if !is_exact_volc_ark_host(host) {
                return Err("火山方舟套餐地址必须是官方 ark.<地域>.volces.com 域名");
            }
            if path == "/api/plan" || path.starts_with("/api/plan/") {
                return Err("已拦截：Coding Plan 与 Agent Plan 端点不匹配");
            }
            let ok = if want_anthropic {
                path == "/api/coding"
            } else {
                path == "/api/coding/v3"
            };
            if !ok {
                return Err("火山方舟 Coding Plan 路径与当前协议不匹配（Anthropic 用 /api/coding，OpenAI 用 /api/coding/v3）");
            }
        }
        PlanScopeKind::VolcAgentPersonal | PlanScopeKind::VolcAgentTeam => {
            if !is_exact_volc_ark_host(host) {
                return Err("火山方舟套餐地址必须是官方 ark.<地域>.volces.com 域名");
            }
            if path == "/api/coding" || path.starts_with("/api/coding/") {
                return Err("已拦截：Agent Plan 与 Coding Plan 端点不匹配");
            }
            let ok = if want_anthropic {
                path == "/api/plan"
            } else {
                path == "/api/plan/v3"
            };
            if !ok {
                return Err("火山方舟 Agent Plan 路径与当前协议不匹配（Anthropic 用 /api/plan，OpenAI 用 /api/plan/v3）");
            }
        }
        PlanScopeKind::BailianCoding => {
            if is_exact_bailian_token_host(host) {
                return Err("已拦截：百炼 Coding Plan 不能混用 Token Plan 地址");
            }
            if !is_exact_bailian_coding_host(host) {
                return Err("百炼 Coding Plan 仅允许使用官方 coding.dashscope.aliyuncs.com 或 coding-intl.dashscope.aliyuncs.com");
            }
            if matches!(
                api_mode.trim(),
                "responses" | "openai-responses" | "openai_responses" | "codex_responses"
            ) {
                return Err("已拦截：百炼 Coding Plan 不支持 Responses 协议，请改用 Chat 协议");
            }
            let ok = if want_anthropic {
                path == "/apps/anthropic"
            } else {
                path == "/v1"
            };
            if !ok {
                return Err("百炼 Coding Plan 路径与当前协议不匹配（Anthropic 用 /apps/anthropic，OpenAI 用 /v1）");
            }
        }
        PlanScopeKind::BailianToken => {
            if is_exact_bailian_coding_host(host) {
                return Err("已拦截：百炼 Token Plan 不能混用 Coding Plan 地址");
            }
            if !is_exact_bailian_token_host(host) {
                return Err("百炼 Token Plan 仅允许使用官方 token-plan 专属域名");
            }
            let ok = if want_anthropic {
                path == "/apps/anthropic"
            } else {
                path == "/compatible-mode/v1"
            };
            if !ok {
                return Err("百炼 Token Plan 路径与当前协议不匹配（Anthropic 用 /apps/anthropic，OpenAI 用 /compatible-mode/v1）");
            }
        }
        PlanScopeKind::MimoToken => {
            if !MIMO_TOKEN_PLAN_HOSTS.contains(&host) {
                return Err("小米 MiMo 套餐仅允许使用官方三个 token-plan 区域域名");
            }
            let ok = if want_anthropic {
                path == "/anthropic"
            } else {
                path == "/v1"
            };
            if !ok {
                return Err(
                    "小米 MiMo 套餐路径与当前协议不匹配（Anthropic 用 /anthropic，OpenAI 用 /v1）",
                );
            }
        }
    }
    Ok(())
}

/// Evaluate unbypassable anti-PAYG, compliance, protocol, key, and allowlist rules (`D-38`).
#[inline(never)]
pub fn evaluate_quota_guard(input: &QuotaGuardInput<'_>) -> QuotaGuardVerdict {
    if input.plan_agreement_required {
        return QuotaGuardVerdict::Block(PLAN_AGREEMENT_REQUIRED_NOTICE.to_string());
    }
    for (name, _) in input.custom_headers {
        if is_forbidden_client_fingerprint_header(name) {
            return QuotaGuardVerdict::Block(
                "已拦截：禁止伪造 User-Agent 或客户端指纹请求头".to_string(),
            );
        }
    }
    let Some(spec) = lookup_plan_cli_route(input.plan_scope, input.cli_target) else {
        return QuotaGuardVerdict::Block("未找到对应的套餐与客户端路由规则".to_string());
    };
    let raw_url = input.base_url.trim();
    if raw_url.is_empty()
        || raw_url
            .chars()
            .any(|c| c.is_whitespace() || (c as u32) < 32 || (c as u32) == 127)
        || raw_url.contains('?')
        || raw_url.contains('#')
    {
        return QuotaGuardVerdict::Block(
            "套餐地址不能为空，且不能包含空格、控制字符、查询参数或锚点".to_string(),
        );
    }
    let Ok(parsed) = split_url(raw_url) else {
        return QuotaGuardVerdict::Block("套餐地址格式无效".to_string());
    };
    if parsed.has_userinfo {
        return QuotaGuardVerdict::Block("已拦截：套餐地址不能包含用户名或密码".to_string());
    }
    if parsed.scheme != "https" {
        return QuotaGuardVerdict::Block("已拦截：套餐模式仅允许使用 HTTPS 官方地址".to_string());
    }
    if !parsed.port.is_none_or(|p| p == 443) {
        return QuotaGuardVerdict::Block("已拦截：套餐模式仅允许使用默认 443 端口".to_string());
    }
    let Some(host) = parsed
        .hostname
        .as_deref()
        .and_then(normalize_single_trailing_dot)
    else {
        return QuotaGuardVerdict::Block("套餐地址缺少主机名或包含非法多点后缀".to_string());
    };
    let path = parsed.path.trim_end_matches('/').to_ascii_lowercase();
    if is_loopback_host(&host) || path.starts_with("/p/") {
        return QuotaGuardVerdict::Block(
            "已拦截：套餐模式禁止挂接本地代理或回环地址，请直连官方套餐端点".to_string(),
        );
    }
    if is_forbidden_host(&host) {
        return QuotaGuardVerdict::Block(
            "已拦截：禁止向内网、链路本地或保留地址发起连接".to_string(),
        );
    }
    let mode_lower = input.api_mode.trim().to_ascii_lowercase();
    let auth_lower = input.auth_style.trim().to_ascii_lowercase();
    if let Err(msg) = validate_cli_mode_and_auth(input.cli_target, &mode_lower, &auth_lower) {
        return QuotaGuardVerdict::Block(msg.to_string());
    }
    if (host.ends_with(".volces.com")
        && (path == "/api/v3"
            || path.starts_with("/api/v3/")
            || path == "/api/compatible"
            || path.starts_with("/api/compatible/")))
        || host == "dashscope.aliyuncs.com"
        || host == "api.xiaomimimo.com"
        || path == "/api/paas/v4"
        || path.starts_with("/api/paas/v4/")
    {
        return QuotaGuardVerdict::Block(
            "已拦截：检测到按量计费端点，套餐模式禁止写入以防静默按量扣费".to_string(),
        );
    }
    if let Err(msg) = check_plan_host_and_path(
        input.plan_scope,
        input.cli_target,
        &mode_lower,
        &host,
        &path,
    ) {
        return QuotaGuardVerdict::Block(msg.to_string());
    }
    let eff_auth = if auth_lower.is_empty() {
        spec.auth_style
    } else {
        auth_lower.as_str()
    };
    if eff_auth == "env_key" {
        if !is_valid_env_key(input.env_key.trim()) {
            return QuotaGuardVerdict::Block("环境变量名格式无效".to_string());
        }
    } else {
        let key_raw = input.api_key;
        let key = key_raw.trim();
        if key.is_empty() {
            return QuotaGuardVerdict::Block("API Key 不能为空".to_string());
        }
        if key_raw.contains(['\r', '\n']) || key.bytes().any(|b| !(33..=126).contains(&b)) {
            return QuotaGuardVerdict::Block(
                "API Key 包含空白、换行或非 ASCII 非法字符".to_string(),
            );
        }
        if let QuotaDeductGuard::BlockPaygAndKeyPrefix(prefixes) = spec.quota_guard {
            let lower = key.to_ascii_lowercase();
            if !prefixes.iter().any(|p| lower.starts_with(p)) {
                return QuotaGuardVerdict::Block(spec.key_pool_hint.to_string());
            }
        }
    }
    let model = input.model.trim();
    if model.is_empty() || !is_valid_model_id(model) {
        return QuotaGuardVerdict::Block("模型 ID 不能为空且只能包含合法字符".to_string());
    }
    let model_lower = model.to_ascii_lowercase();
    if model_lower.starts_with("ep-") {
        return QuotaGuardVerdict::Block(
            "已拦截：套餐模式禁止填入 ep- 推理接入点 ID，请选用套餐模型或 ark-code-latest"
                .to_string(),
        );
    }
    if spec.provider == PROVIDER_VOLCENGINE && model_lower == "auto" {
        return QuotaGuardVerdict::Block(
            "已拦截：不能把控制面 auto 直接写入客户端模型字段，请改填 ark-code-latest".to_string(),
        );
    }
    let mut notices = compliance_disclosures_for(input.plan_scope);
    notices.push(spec.key_pool_hint);
    if let Some(allowlist) = input.known_allowlist {
        let always_ok = spec.provider == PROVIDER_VOLCENGINE && model == "ark-code-latest";
        if !allowlist.is_empty() && !always_ok && !allowlist.iter().any(|m| m == model) {
            return QuotaGuardVerdict::AllowWithWarning {
                out_of_allowlist: true,
                warnings: vec![
                    "所选模型不在当前套餐实时目录中，可能触发 403 或额外费用；请二次确认后再写入。"
                        .to_string(),
                ],
                notices,
            };
        }
    }
    QuotaGuardVerdict::Allow {
        tier: spec.compliance_tier,
        notices,
    }
}

/// Return the canonical vault/hookup scope slug for `kind`.
pub const fn scope_slug_for_kind(kind: PlanScopeKind) -> &'static str {
    kind.canonical_scope_slug()
}

/// Expanded `D-39` forbidden client-fingerprint header guard.
pub fn is_forbidden_client_fingerprint_header(name: &str) -> bool {
    let lower = name.trim().to_ascii_lowercase();
    matches!(
        lower.as_str(),
        "user-agent" | "anthropic-beta" | "x-app" | "originator" | "sec-ch-ua"
    ) || lower.starts_with("x-client-")
        || lower.starts_with("x-stainless-")
        || lower.starts_with("sec-ch-ua-")
}

#[cfg(test)]
mod h3_header_tests {
    use super::*;

    #[test]
    fn d39_forbidden_headers_reject_client_fingerprints() {
        for bad in [
            "User-Agent",
            "x-client-foo",
            "X-Stainless-Lang",
            "anthropic-beta",
            "x-app",
            "originator",
            "sec-ch-ua",
            "sec-ch-ua-platform",
        ] {
            assert!(is_forbidden_client_fingerprint_header(bad), "{bad}");
        }
        for ok in ["content-type", "accept", "x-custom-trace"] {
            assert!(!is_forbidden_client_fingerprint_header(ok), "{ok}");
        }
        assert_eq!(
            scope_slug_for_kind(PlanScopeKind::VolcCodingTeam),
            "coding_plan_team"
        );
    }
}
