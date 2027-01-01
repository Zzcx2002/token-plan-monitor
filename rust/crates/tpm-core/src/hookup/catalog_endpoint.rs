#![forbid(unsafe_code)]

//! Endpoint resolution and strict official host/protocol mapping for live Plan
//! model catalog queries.

use crate::error::{CoreError, CoreResult};
use crate::hookup::catalog_parse::strip_endpoint_suffixes;
use crate::hookup::url_util::{
    is_exact_bailian_coding_host, is_exact_bailian_token_host, is_exact_official_remote_host,
    is_exact_volc_ark_host, normalize_single_trailing_dot, parse_validated_base_url, split_url,
    DEEPSEEK_OFFICIAL_HOST, MIMO_TOKEN_PLAN_HOSTS,
};
use crate::http::is_loopback_host;
use crate::metered::proxy::router::{double_percent_decode, has_unsafe_path};
use crate::metered::proxy::ssrf::is_forbidden_host;
use crate::providers::models::{PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO};
use crate::vault::validate_metered_account_id;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CatalogProtocol {
    OpenAi,
    Anthropic,
    VolcengineOpenApi,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CatalogEndpoint {
    pub models_url: String,
    pub origin: String,
    pub protocol: CatalogProtocol,
    pub volc_action: Option<&'static str>,
    pub volc_region: String,
    pub is_official_for_provider: bool,
    pub is_official_remote_host: bool,
    pub is_own_local_proxy: bool,
}

pub fn is_own_local_proxy_url(base_url: &str, running_proxy_port: Option<u16>) -> bool {
    let Some(expected_port) = running_proxy_port.filter(|&p| p > 0) else {
        return false;
    };
    let Ok(parsed) = split_url(base_url.trim()) else {
        return false;
    };
    let host = parsed.hostname.as_deref().unwrap_or("");
    if parsed.scheme != "http"
        || parsed.has_userinfo
        || !is_loopback_host(host)
        || parsed.port != Some(expected_port)
        || has_unsafe_path(&parsed.path)
    {
        return false;
    }
    let mut parts = parsed.path.split('/').filter(|s| !s.is_empty());
    matches!(
        (parts.next(), parts.next()),
        (Some("p"), Some(id)) if validate_metered_account_id(id).is_ok()
    )
}

fn matches_payg_v3_or_compatible(path: &str) -> bool {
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
        && (stack[1].eq_ignore_ascii_case("v3") || stack[1].eq_ignore_ascii_case("compatible"))
}

pub(crate) fn is_plan_forbidden_payg_path(raw_path: &str) -> bool {
    matches_payg_v3_or_compatible(raw_path)
        || matches_payg_v3_or_compatible(&double_percent_decode(raw_path))
}

pub fn resolve_catalog_endpoint(
    base_url: &str,
    provider: &str,
    plan_scope: &str,
    running_proxy_port: Option<u16>,
) -> CoreResult<CatalogEndpoint> {
    resolve_catalog_endpoint_for_source(base_url, provider, plan_scope, "", running_proxy_port)
}

pub fn resolve_catalog_endpoint_for_source(
    base_url: &str,
    provider: &str,
    plan_scope: &str,
    source_kind: &str,
    running_proxy_port: Option<u16>,
) -> CoreResult<CatalogEndpoint> {
    let (_, parsed) = parse_validated_base_url(base_url)?;
    let Some(host) = parsed
        .hostname
        .as_deref()
        .and_then(normalize_single_trailing_dot)
    else {
        return Err(CoreError::Validation(
            "模型目录地址缺少主机名或包含非法多点后缀".to_string(),
        ));
    };
    let default_port = if parsed.scheme == "https" { 443 } else { 80 };
    let origin = match parsed.port {
        Some(p) if p != default_port => format!("{}://{host}:{p}", parsed.scheme),
        _ => format!("{}://{host}", parsed.scheme),
    };
    let prefix = format!("{}://{}", parsed.scheme, parsed.netloc);
    let raw_path = strip_endpoint_suffixes(&parsed.path);
    let path_owned = raw_path.to_ascii_lowercase();
    let path = path_owned.as_str();

    if is_own_local_proxy_url(base_url, running_proxy_port) {
        let acct = raw_path
            .split('/')
            .filter(|s| !s.is_empty())
            .nth(1)
            .ok_or_else(|| CoreError::Validation("本地代理地址缺少按量账号 ID".to_string()))?;
        let acct = validate_metered_account_id(acct)
            .map_err(|_| CoreError::Validation("本地代理账号 ID 格式无效".to_string()))?;
        return Ok(CatalogEndpoint {
            models_url: format!("{prefix}/p/{acct}/v1/models"),
            origin,
            protocol: CatalogProtocol::OpenAi,
            volc_action: None,
            volc_region: String::new(),
            is_official_for_provider: false,
            is_official_remote_host: false,
            is_own_local_proxy: true,
        });
    }
    if host.contains('%')
        || host.contains('\\')
        || host.to_ascii_lowercase().ends_with(".internal")
        || is_loopback_host(&host)
        || is_forbidden_host(&host)
    {
        return Err(CoreError::Validation(
            "已拦截：禁止向本机或内网地址查询模型目录".to_string(),
        ));
    }
    if source_kind.trim().eq_ignore_ascii_case("plan") && is_plan_forbidden_payg_path(&parsed.path)
    {
        return Err(CoreError::Validation(
            "已拦截：套餐模式禁止向按量计费端点（/api/v3 或 /api/compatible）查询模型目录"
                .to_string(),
        ));
    }
    let https_std_port =
        parsed.scheme == "https" && !parsed.has_userinfo && parsed.port.is_none_or(|p| p == 443);
    let is_official_remote_host = is_exact_official_remote_host(&parsed);

    if is_exact_volc_ark_host(&host) {
        let host_region = host.split('.').nth(1).unwrap_or("cn-beijing").to_string();
        let (models_path, action) =
            if matches!(path, "/api/plan" | "/api/plan/v3" | "/api/plan/v3/models") {
                ("/api/plan/v3/models", Some("ListArkAgentPlanModel"))
            } else if matches!(
                path,
                "/api/coding" | "/api/coding/v3" | "/api/coding/v3/models"
            ) {
                ("/api/coding/v3/models", Some("ListArkCodingPlanModel"))
            } else if matches!(path, "/api/compatible" | "/api/v3" | "/api/v3/models") {
                let inferred = match plan_scope {
                    "agent_plan" | "agent_plan_team" => Some("ListArkAgentPlanModel"),
                    "coding_plan" | "coding_plan_team" => Some("ListArkCodingPlanModel"),
                    _ => None,
                };
                ("/api/v3/models", inferred)
            } else {
                let tail = if path.ends_with("/models") {
                    path.to_string()
                } else {
                    format!("{path}/models")
                };
                return Ok(CatalogEndpoint {
                    models_url: format!("{prefix}{tail}"),
                    origin,
                    protocol: CatalogProtocol::OpenAi,
                    volc_action: None,
                    volc_region: host_region,
                    is_official_for_provider: false,
                    is_official_remote_host,
                    is_own_local_proxy: false,
                });
            };
        let protocol = if action.is_some() && provider == PROVIDER_VOLCENGINE {
            CatalogProtocol::VolcengineOpenApi
        } else {
            CatalogProtocol::OpenAi
        };
        return Ok(CatalogEndpoint {
            models_url: format!("{prefix}{models_path}"),
            origin,
            protocol,
            volc_action: action,
            volc_region: host_region,
            is_official_for_provider: provider == PROVIDER_VOLCENGINE && https_std_port,
            is_official_remote_host,
            is_own_local_proxy: false,
        });
    }
    if MIMO_TOKEN_PLAN_HOSTS.contains(&host.as_str()) {
        let derived = if matches!(
            path,
            "" | "/anthropic" | "/anthropic/v1" | "/v1" | "/v1/models"
        ) {
            "/v1/models".to_string()
        } else if path.ends_with("/models") {
            path.to_string()
        } else {
            format!("{path}/models")
        };
        return Ok(CatalogEndpoint {
            models_url: format!("{prefix}{derived}"),
            origin,
            protocol: CatalogProtocol::OpenAi,
            volc_action: None,
            volc_region: String::new(),
            is_official_for_provider: provider == PROVIDER_XIAOMI_MIMO && https_std_port,
            is_official_remote_host,
            is_own_local_proxy: false,
        });
    }
    if is_exact_bailian_coding_host(&host) {
        let derived = if matches!(
            path,
            "" | "/apps/anthropic" | "/apps/anthropic/v1" | "/v1" | "/v1/models"
        ) {
            "/v1/models".to_string()
        } else if path.ends_with("/models") {
            path.to_string()
        } else {
            format!("{path}/models")
        };
        return Ok(CatalogEndpoint {
            models_url: format!("{prefix}{derived}"),
            origin,
            protocol: CatalogProtocol::OpenAi,
            volc_action: None,
            volc_region: String::new(),
            is_official_for_provider: provider == PROVIDER_BAILIAN && https_std_port,
            is_official_remote_host,
            is_own_local_proxy: false,
        });
    }
    if is_exact_bailian_token_host(&host) {
        let derived = if matches!(
            path,
            "" | "/apps/anthropic"
                | "/apps/anthropic/v1"
                | "/compatible-mode/v1"
                | "/compatible-mode/v1/models"
        ) {
            "/compatible-mode/v1/models".to_string()
        } else if path.ends_with("/models") {
            path.to_string()
        } else {
            format!("{path}/models")
        };
        return Ok(CatalogEndpoint {
            models_url: format!("{prefix}{derived}"),
            origin,
            protocol: CatalogProtocol::OpenAi,
            volc_action: None,
            volc_region: String::new(),
            is_official_for_provider: provider == PROVIDER_BAILIAN && https_std_port,
            is_official_remote_host,
            is_own_local_proxy: false,
        });
    }
    if host == "api.anthropic.com" {
        let derived = if matches!(path, "" | "/v1" | "/v1/models") {
            "/v1/models".to_string()
        } else if path.ends_with("/models") {
            path.to_string()
        } else {
            format!("{path}/models")
        };
        return Ok(CatalogEndpoint {
            models_url: format!("{prefix}{derived}"),
            origin,
            protocol: CatalogProtocol::Anthropic,
            volc_action: None,
            volc_region: String::new(),
            is_official_for_provider: false,
            is_official_remote_host,
            is_own_local_proxy: false,
        });
    }
    if host == DEEPSEEK_OFFICIAL_HOST {
        let derived = if matches!(path, "" | "/models") {
            "/models".to_string()
        } else if path == "/v1" {
            "/v1/models".to_string()
        } else {
            format!("{path}/models")
        };
        return Ok(CatalogEndpoint {
            models_url: format!("{prefix}{derived}"),
            origin,
            protocol: CatalogProtocol::OpenAi,
            volc_action: None,
            volc_region: String::new(),
            is_official_for_provider: false,
            is_official_remote_host,
            is_own_local_proxy: false,
        });
    }
    // Preserve original path case for non-official third-party custom gateways (R2-L1).
    let derived = if let Some(idx) = path.find("/apps/anthropic") {
        format!("{}/compatible-mode/v1/models", &raw_path[..idx])
    } else if path.ends_with("/anthropic/v1") {
        let cut = raw_path.len() - "/anthropic/v1".len();
        format!("{}/v1/models", &raw_path[..cut])
    } else if path.ends_with("/anthropic") {
        let cut = raw_path.len() - "/anthropic".len();
        format!("{}/v1/models", &raw_path[..cut])
    } else if path.ends_with("/models") {
        raw_path.to_string()
    } else if raw_path.is_empty() {
        "/v1/models".to_string()
    } else {
        format!("{raw_path}/models")
    };
    Ok(CatalogEndpoint {
        models_url: format!("{prefix}{derived}"),
        origin,
        protocol: CatalogProtocol::OpenAi,
        volc_action: None,
        volc_region: String::new(),
        is_official_for_provider: false,
        is_official_remote_host,
        is_own_local_proxy: false,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn custom_gateway_preserves_original_path_case() -> CoreResult<()> {
        let ep =
            resolve_catalog_endpoint("https://gw.example.com/MyGateway/v1", "custom", "", None)?;
        assert_eq!(ep.models_url, "https://gw.example.com/MyGateway/v1/models");
        let ep2 = resolve_catalog_endpoint(
            "https://gw.example.com/TeamA/apps/anthropic",
            "custom",
            "",
            None,
        )?;
        assert_eq!(
            ep2.models_url,
            "https://gw.example.com/TeamA/compatible-mode/v1/models"
        );
        let ep3 =
            resolve_catalog_endpoint("https://gw.example.com/TeamB/Anthropic", "custom", "", None)?;
        assert_eq!(ep3.models_url, "https://gw.example.com/TeamB/v1/models");
        let ep4 = resolve_catalog_endpoint(
            "https://ark.cn-beijing.volces.com/API/CODING",
            "volcengine",
            "coding_plan",
            None,
        )?;
        assert_eq!(
            ep4.models_url,
            "https://ark.cn-beijing.volces.com/api/coding/v3/models"
        );
        Ok(())
    }

    #[test]
    fn rejects_zone_id_and_internal_hosts() {
        for bad in [
            "https://[fe80::1%25eth0]/v1",
            "https://metadata.google.internal/v1",
            "https://8.8.8.8%25foo/v1",
            "https://metadata.google.internal%25x/v1",
        ] {
            assert!(
                resolve_catalog_endpoint(bad, "custom", "", None).is_err(),
                "expected SSRF block for {bad}"
            );
        }
    }

    #[test]
    fn plan_source_rejects_payg_v3_and_compatible_paths() {
        for bad in [
            "https://ark.cn-beijing.volces.com/api/v3",
            "https://ark.cn-beijing.volces.com/api/v3/models",
            "https://ark.cn-beijing.volces.com/api/compatible",
            "https://ark.cn-beijing.volces.com/api/compatible/v1",
            "https://ark.cn-beijing.volces.com/api/./v3",
            "https://ark.cn-beijing.volces.com/api/coding/../v3",
            "https://ark.cn-beijing.volces.com/api/plan/../compatible",
            "https://ark.cn-beijing.volces.com/api\\v3",
            "https://ark.cn-beijing.volces.com/api\\compatible",
            "https://ark.cn-beijing.volces.com/api/coding/%2e%2e/v3",
            "https://ark.cn-beijing.volces.com/api/coding/%252e%252e/v3",
            "https://ark.cn-beijing.volces.com/api/%25763",
            "https://ark.cn-beijing.volces.com/api/%2563ompatible",
            "https://ark.cn-beijing.volces.com/api/coding/..%255cv3",
            "https://ark.cn-beijing.volces.com\\api\\v3",
        ] {
            assert!(
                resolve_catalog_endpoint_for_source(
                    bad,
                    "volcengine",
                    "coding_plan",
                    "plan",
                    None,
                )
                .is_err(),
                "expected D-39 plan block for {bad}"
            );
        }
        for ok in [
            "https://ark.cn-beijing.volces.com/api/coding",
            "https://ark.cn-beijing.volces.com/api/coding/v3",
            "https://ark.cn-beijing.volces.com/api/plan",
            "https://ark.cn-beijing.volces.com/api/plan/v3",
        ] {
            assert!(
                resolve_catalog_endpoint_for_source(ok, "volcengine", "coding_plan", "plan", None,)
                    .is_ok(),
                "expected valid plan path for {ok}"
            );
        }
        assert!(resolve_catalog_endpoint_for_source(
            "https://ark.cn-beijing.volces.com/api/v3",
            "volcengine",
            "",
            "manual",
            None,
        )
        .is_ok());
    }
}
