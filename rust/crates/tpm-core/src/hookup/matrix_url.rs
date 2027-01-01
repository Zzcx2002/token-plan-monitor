#![forbid(unsafe_code)]

//! Validated Plan route URL interpolation, proxy blacklist checks, and URL canonicalization.

use crate::error::{CoreError, CoreResult};
use crate::hookup::matrix::{PlanCliRouteSpec, PlanScopeKind};
use crate::hookup::matrix_table::{
    bailian_coding_host_for_endpoint, lookup_plan_cli_route, normalize_bailian_coding_endpoint,
};
use crate::hookup::targets::{get_hookup_target, CliTarget};
use crate::hookup::url_util::{
    normalize_single_trailing_dot, split_url, BAILIAN_CODING_HOSTS, BAILIAN_TOKEN_INTL_EXACT_HOST,
    MIMO_TOKEN_PLAN_HOSTS,
};
use crate::metered::proxy::router::double_percent_decode;
use crate::providers::models::validate_region;

pub fn resolve_route_base_url(spec: &PlanCliRouteSpec, region: &str) -> CoreResult<String> {
    if spec.plan_scope == PlanScopeKind::BailianCoding {
        let ep = normalize_bailian_coding_endpoint(region)?;
        let host = bailian_coding_host_for_endpoint(ep);
        return Ok(spec
            .official_base_url_tpl
            .replace("{bailian_coding_host}", host));
    }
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
    if let Ok(target) = get_hookup_target(spec.cli_target) {
        if target.target != CliTarget::Claude
            && target.supports_anthropic_mode()
            && target.is_anthropic_mode(api_mode)
        {
            if let Some(anthropic_spec) = lookup_plan_cli_route(spec.plan_scope, "claude") {
                return resolve_route_base_url(anthropic_spec, region);
            }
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
