#![forbid(unsafe_code)]

//! Validated `(cli_target, provider, plan_scope)` `hookup_prefs.json` helpers and atomic
//! provider/CLI switch resets (`item:262 #3`). Prevents `anthropic_messages` + `/api/plan`
//! cross-poisoning while remaining backward-compatible with legacy `targets[cli][provider]`.

use std::path::Path;

use crate::error::{CoreError, CoreResult};
use crate::hookup::matrix::{
    bailian_coding_endpoint_from_base_url, bailian_coding_host_for_endpoint, lookup_plan_cli_route,
    normalize_bailian_coding_endpoint, resolve_route_base_url_for_mode, PlanScopeKind,
    BAILIAN_CODING_ENDPOINT_CN, BAILIAN_CODING_ENDPOINT_INTL,
};
use crate::hookup::resolve_context::{key_placeholder_for_scope, resolve_plan_scope_kind};
use crate::hookup::targets::get_hookup_target;
use crate::hookup::url_util::split_url;
use crate::schema::hookup::{GenericHookupPrefs, HookupPrefsFile};
use crate::schema::{read_json_value, write_schema_json};

pub const HOOKUP_PREFS_FILENAME: &str = "hookup_prefs.json";
pub const BAILIAN_CODING_ENDPOINT_PREF_KEY: &str = "bailian_coding_endpoint";

/// Load `hookup_prefs.json`; returns default only when missing, propagating I/O or JSON errors.
pub fn load_hookup_prefs_file(data_dir: &Path) -> CoreResult<HookupPrefsFile> {
    let path = data_dir.join(HOOKUP_PREFS_FILENAME);
    match read_json_value(&path)? {
        None => Ok(HookupPrefsFile::default()),
        Some(val) => serde_json::from_value(val).map_err(CoreError::Json),
    }
}

/// Persist `hookup_prefs.json` atomically.
pub fn save_hookup_prefs_file(data_dir: &Path, file: &HookupPrefsFile) -> CoreResult<()> {
    let path = data_dir.join(HOOKUP_PREFS_FILENAME);
    write_schema_json(&path, file, true)
}

/// Read persisted Bailian Coding Plan endpoint (`"cn"` or `"intl"`).
pub fn read_bailian_coding_endpoint_pref(file: &HookupPrefsFile) -> &'static str {
    if let Some(raw) = file
        .extra
        .get(BAILIAN_CODING_ENDPOINT_PREF_KEY)
        .and_then(serde_json::Value::as_str)
    {
        if let Ok(norm) = normalize_bailian_coding_endpoint(raw) {
            return norm;
        }
    }
    for prov_map in file.scoped_targets.values() {
        if let Some(pref) = prov_map.get("bailian").and_then(|s| s.get("coding_plan")) {
            if let Some(ep) = bailian_coding_endpoint_from_base_url(&pref.base_url) {
                return ep;
            }
        }
    }
    BAILIAN_CODING_ENDPOINT_CN
}

/// Validate and store the Bailian Coding Plan endpoint (`"cn"` or `"intl"`) in `hookup_prefs.json`.
pub fn write_bailian_coding_endpoint_pref(
    file: &mut HookupPrefsFile,
    endpoint: &str,
) -> CoreResult<&'static str> {
    let norm = normalize_bailian_coding_endpoint(endpoint)?;
    file.extra.insert(
        BAILIAN_CODING_ENDPOINT_PREF_KEY.to_string(),
        serde_json::Value::String(norm.to_string()),
    );
    Ok(norm)
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HookupSwitchState {
    pub provider: String,
    pub plan_scope: PlanScopeKind,
    pub canonical_scope_slug: String,
    pub is_team: bool,
    pub cli_target: String,
    pub api_mode: String,
    pub auth_style: String,
    pub base_url: String,
    pub default_model: String,
    pub key_pool_hint: String,
    pub key_placeholder: String,
}

fn url_matches_scope_and_mode(
    kind: PlanScopeKind,
    cli_target: &str,
    api_mode: &str,
    raw_url: &str,
) -> bool {
    let trimmed = raw_url.trim();
    if trimmed.is_empty() {
        return false;
    }
    let Ok(parsed) = split_url(trimmed) else {
        return false;
    };
    if parsed.scheme != "https" || parsed.has_userinfo || !parsed.port.is_none_or(|p| p == 443) {
        return false;
    }
    let host = parsed
        .hostname
        .as_deref()
        .unwrap_or("")
        .trim_end_matches('.')
        .to_ascii_lowercase();
    let path = parsed.path.trim_end_matches('/').to_ascii_lowercase();
    let want_anthropic = get_hookup_target(cli_target).is_ok_and(|t| t.is_anthropic_mode(api_mode));
    match kind {
        PlanScopeKind::VolcCodingPersonal | PlanScopeKind::VolcCodingTeam => {
            host.starts_with("ark.")
                && host.ends_with(".volces.com")
                && if want_anthropic {
                    path == "/api/coding"
                } else {
                    path == "/api/coding/v3"
                }
        }
        PlanScopeKind::VolcAgentPersonal | PlanScopeKind::VolcAgentTeam => {
            host.starts_with("ark.")
                && host.ends_with(".volces.com")
                && if want_anthropic {
                    path == "/api/plan"
                } else {
                    path == "/api/plan/v3"
                }
        }
        PlanScopeKind::BailianCoding => {
            matches!(
                host.as_str(),
                "coding.dashscope.aliyuncs.com" | "coding-intl.dashscope.aliyuncs.com"
            ) && if want_anthropic {
                path == "/apps/anthropic"
            } else {
                path == "/v1"
            }
        }
        PlanScopeKind::BailianToken => {
            (host == "token-plan.maas.qianwenaiapi.com"
                || (host.starts_with("token-plan.") && host.ends_with(".maas.aliyuncs.com")))
                && if want_anthropic {
                    path == "/apps/anthropic"
                } else {
                    path == "/compatible-mode/v1"
                }
        }
        PlanScopeKind::MimoToken => {
            matches!(
                host.as_str(),
                "token-plan-cn.xiaomimimo.com"
                    | "token-plan-sgp.xiaomimimo.com"
                    | "token-plan-ams.xiaomimimo.com"
            ) && if want_anthropic {
                path == "/anthropic"
            } else {
                path == "/v1"
            }
        }
    }
}

/// Validate and sanitize a single preference entry against `(cli_target, plan_scope_kind)`.
/// Always recomputes `base_url` via `matrix::lookup_plan_cli_route` when empty or mismatched.
pub fn validate_and_sanitize_pref(
    cli_target: &str,
    plan_scope_kind: PlanScopeKind,
    region: &str,
    pref: &GenericHookupPrefs,
) -> Option<GenericHookupPrefs> {
    let target = get_hookup_target(cli_target).ok()?;
    let spec = lookup_plan_cli_route(plan_scope_kind, cli_target)?;
    let eff_region = if region.trim().is_empty() {
        plan_scope_kind.default_region()
    } else {
        region.trim()
    };

    let raw_mode = pref.api_mode.trim().to_ascii_lowercase();
    let mut api_mode = if !raw_mode.is_empty() && target.supports_api_mode(&raw_mode) {
        raw_mode
    } else if cli_target == "claude" {
        "anthropic_messages".to_string()
    } else {
        spec.api_mode.to_string()
    };
    if matches!(plan_scope_kind, PlanScopeKind::BailianCoding)
        && matches!(
            api_mode.as_str(),
            "responses" | "openai-responses" | "openai_responses" | "codex_responses"
        )
    {
        api_mode = spec.api_mode.to_string();
    }

    let raw_auth = pref.auth_style.trim().to_ascii_lowercase();
    let auth_style = if !raw_auth.is_empty() && target.supports_auth_style(&raw_auth) {
        raw_auth
    } else {
        spec.auth_style.to_string()
    };

    let expected_bailian_host = (plan_scope_kind == PlanScopeKind::BailianCoding
        && !region.trim().is_empty())
    .then(|| normalize_bailian_coding_endpoint(region).ok())
    .flatten()
    .map(bailian_coding_host_for_endpoint);
    let url_host_ok = match expected_bailian_host {
        Some(want_host) => split_url(pref.base_url.trim())
            .ok()
            .and_then(|p| p.hostname)
            .is_some_and(|h| h.trim_end_matches('.').eq_ignore_ascii_case(want_host)),
        None => true,
    };
    let base_url = if url_host_ok
        && url_matches_scope_and_mode(plan_scope_kind, cli_target, &api_mode, &pref.base_url)
    {
        pref.base_url.trim().trim_end_matches('/').to_string()
    } else {
        resolve_route_base_url_for_mode(spec, eff_region, &api_mode).ok()?
    };

    let mut clean = pref.clone();
    clean.api_mode = api_mode;
    clean.auth_style = auth_style;
    clean.base_url = base_url;
    Some(clean)
}

/// Read validated preferences keyed by `(cli_target, provider, plan_scope)`,
/// with backward-compatible fallback to legacy `targets[cli][provider]` when scope matches.
pub fn read_scoped_hookup_pref(
    file: &HookupPrefsFile,
    cli_target: &str,
    provider: &str,
    plan_scope_kind: PlanScopeKind,
    region: &str,
) -> Option<GenericHookupPrefs> {
    let slug = plan_scope_kind.canonical_scope_slug();
    if let Some(scoped) = file
        .scoped_targets
        .get(cli_target)
        .and_then(|p| p.get(provider))
        .and_then(|s| s.get(slug))
    {
        return validate_and_sanitize_pref(cli_target, plan_scope_kind, region, scoped);
    }
    let legacy = file.targets.get(cli_target).and_then(|p| p.get(provider))?;
    // Reject legacy entries whose non-empty base_url clearly belongs to a different scope.
    if !legacy.base_url.trim().is_empty() {
        let lower = legacy.base_url.to_ascii_lowercase();
        let wrong_volc = (matches!(
            plan_scope_kind,
            PlanScopeKind::VolcCodingPersonal | PlanScopeKind::VolcCodingTeam
        ) && lower.contains("/api/plan"))
            || (matches!(
                plan_scope_kind,
                PlanScopeKind::VolcAgentPersonal | PlanScopeKind::VolcAgentTeam
            ) && lower.contains("/api/coding"));
        let wrong_bailian = (plan_scope_kind == PlanScopeKind::BailianCoding
            && lower.contains("token-plan."))
            || (plan_scope_kind == PlanScopeKind::BailianToken
                && (lower.contains("coding.dashscope") || lower.contains("coding-intl.dashscope")));
        if wrong_volc || wrong_bailian {
            return None;
        }
    }
    validate_and_sanitize_pref(cli_target, plan_scope_kind, region, legacy)
}

/// Validate/sanitize and persist preferences strictly under `scoped_targets[cli][provider][scope]`.
pub fn write_scoped_hookup_pref(
    file: &mut HookupPrefsFile,
    cli_target: &str,
    provider: &str,
    plan_scope_kind: PlanScopeKind,
    region: &str,
    pref: &GenericHookupPrefs,
) -> CoreResult<GenericHookupPrefs> {
    let clean = validate_and_sanitize_pref(cli_target, plan_scope_kind, region, pref)
        .ok_or_else(|| CoreError::Validation("无效的 Hookup 偏好设置组合".to_string()))?;
    let slug = plan_scope_kind.canonical_scope_slug();
    file.scoped_targets
        .entry(cli_target.to_string())
        .or_default()
        .entry(provider.to_string())
        .or_default()
        .insert(slug.to_string(), clean.clone());
    let _ = BAILIAN_CODING_ENDPOINT_INTL;
    Ok(clean)
}

/// Atomically reset Hookup state when switching provider: clears `is_team` and recomputes
/// `api_mode`, `auth_style`, `base_url`, `default_model`, `key_pool_hint`, `key_placeholder`.
pub fn reset_for_provider_switch(
    cli_target: &str,
    new_provider: &str,
    preferred_scope: Option<&str>,
    region: &str,
) -> CoreResult<HookupSwitchState> {
    let prov = new_provider.trim();
    let default_scope = match prov {
        "xiaomi_mimo" => "token_plan",
        _ => "coding_plan",
    };
    let kind = preferred_scope
        .and_then(|s| resolve_plan_scope_kind(prov, s, Some(false)).ok())
        .map_or_else(
            || resolve_plan_scope_kind(prov, default_scope, Some(false)),
            Ok,
        )?;
    build_switch_state(kind, cli_target, None, region)
}

/// Atomically recompute `api_mode` and `base_url` together when changing CLI target or protocol.
pub fn reset_for_cli_or_mode_change(
    plan_scope_kind: PlanScopeKind,
    cli_target: &str,
    requested_api_mode: Option<&str>,
    region: &str,
) -> CoreResult<HookupSwitchState> {
    build_switch_state(plan_scope_kind, cli_target, requested_api_mode, region)
}

fn build_switch_state(
    kind: PlanScopeKind,
    cli_target: &str,
    requested_mode: Option<&str>,
    region: &str,
) -> CoreResult<HookupSwitchState> {
    let target = get_hookup_target(cli_target)?;
    let spec = lookup_plan_cli_route(kind, cli_target)
        .ok_or_else(|| CoreError::Validation("未找到对应的套餐与客户端路由规则".to_string()))?;
    let eff_region = if region.trim().is_empty() {
        kind.default_region()
    } else {
        region.trim()
    };
    let req_mode = requested_mode
        .map(|s| s.trim().to_ascii_lowercase())
        .unwrap_or_default();
    let api_mode = if !req_mode.is_empty() && target.supports_api_mode(&req_mode) {
        req_mode
    } else if cli_target == "claude" {
        "anthropic_messages".to_string()
    } else {
        spec.api_mode.to_string()
    };
    let api_mode = if kind == PlanScopeKind::BailianCoding
        && matches!(
            api_mode.as_str(),
            "responses" | "openai-responses" | "openai_responses" | "codex_responses"
        ) {
        spec.api_mode.to_string()
    } else {
        api_mode
    };
    let base_url = resolve_route_base_url_for_mode(spec, eff_region, &api_mode)?;
    Ok(HookupSwitchState {
        provider: kind.provider().to_string(),
        plan_scope: kind,
        canonical_scope_slug: kind.canonical_scope_slug().to_string(),
        is_team: kind.is_team(),
        cli_target: cli_target.to_string(),
        api_mode,
        auth_style: spec.auth_style.to_string(),
        base_url,
        default_model: spec.default_model.to_string(),
        key_pool_hint: spec.key_pool_hint.to_string(),
        key_placeholder: key_placeholder_for_scope(kind).to_string(),
    })
}
