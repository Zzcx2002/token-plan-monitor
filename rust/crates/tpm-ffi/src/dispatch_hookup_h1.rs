#![forbid(unsafe_code)]

//! Wave H1 `tpm_runtime_dispatch_json` sub-commands (`hookup_probe_auth`,
//! `hookup_resolve_context`). Zero new C-ABI exports (`TPM_FFI_ABI_VERSION == 2`).

use serde_json::{json, Value};
use tpm_core::__serde::Serialize;
use tpm_core::hookup::probe_auth::{
    HookupProbeAuthRequest, HookupProbeAuthResponse, HookupProbeAuthStatus,
};
use tpm_core::hookup::resolve_context::{
    resolve_hookup_context, HookupResolveContext, HookupResolveContextRequest, ResolvedHookupTarget,
};

use crate::vault_write::zeroize_string;
use crate::TpmRuntime;

fn opt_str(obj: &serde_json::Map<String, Value>, key: &str) -> Option<String> {
    obj.get(key)
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(ToString::to_string)
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct ProbeAuthDto<'a> {
    ok: bool,
    status: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    http_status: Option<u16>,
    #[serde(skip_serializing_if = "Option::is_none")]
    endpoint_probed: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    latency_ms: Option<u64>,
    message_zh: &'a str,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct ResolvedTargetDto<'a> {
    cli_target: &'a str,
    config_path: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    auth_profiles_path: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    models_path: Option<&'a str>,
    api_mode: &'a str,
    base_url: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    env_override_used: Option<&'a str>,
    supports_restore_default: bool,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct ResolveContextDto<'a> {
    ok: bool,
    canonical_scope_slug: &'a str,
    key_pool_hint: &'a str,
    key_placeholder: &'a str,
    vault_saved: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    vault_masked_suffix: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    vault_read_error: Option<&'a str>,
    default_model: &'a str,
    known_allowlist: &'a [String],
    resolved_targets: Vec<ResolvedTargetDto<'a>>,
}

fn serialize_probe_response(resp: &HookupProbeAuthResponse) -> String {
    let dto = ProbeAuthDto {
        ok: true,
        status: resp.status.as_str(),
        http_status: resp.http_status,
        endpoint_probed: resp.endpoint_probed.as_deref(),
        latency_ms: resp.latency_ms,
        message_zh: &resp.message_zh,
    };
    serde_json::to_string(&dto).unwrap_or_else(|_| {
        r#"{"ok":false,"status":"network_error","message_zh":"序列化鉴权探活结果失败"}"#.to_string()
    })
}

fn serialize_context(ctx: &HookupResolveContext) -> String {
    let targets = ctx
        .resolved_targets
        .iter()
        .map(|t: &ResolvedHookupTarget| ResolvedTargetDto {
            cli_target: &t.cli_target,
            config_path: &t.config_path,
            auth_profiles_path: t.auth_profiles_path.as_deref(),
            models_path: t.models_path.as_deref(),
            api_mode: &t.api_mode,
            base_url: &t.base_url,
            env_override_used: t.env_override_used.as_deref(),
            supports_restore_default: t.supports_restore_default,
        })
        .collect();
    let dto = ResolveContextDto {
        ok: true,
        canonical_scope_slug: &ctx.canonical_scope_slug,
        key_pool_hint: &ctx.key_pool_hint,
        key_placeholder: &ctx.key_placeholder,
        vault_saved: ctx.vault_saved,
        vault_masked_suffix: ctx.vault_masked_suffix.as_deref(),
        vault_read_error: ctx.vault_read_error.as_deref(),
        default_model: &ctx.default_model,
        known_allowlist: &ctx.known_allowlist,
        resolved_targets: targets,
    };
    serde_json::to_string(&dto)
        .unwrap_or_else(|_| r#"{"ok":false,"error_zh":"序列化 Hookup 上下文失败"}"#.to_string())
}

fn handle_probe_auth(rt: &TpmRuntime, payload: &serde_json::Map<String, Value>) -> String {
    let mut api_key = opt_str(payload, "api_key");
    let req = HookupProbeAuthRequest {
        provider: opt_str(payload, "provider").unwrap_or_default(),
        plan_scope: opt_str(payload, "plan_scope").unwrap_or_default(),
        account_id: opt_str(payload, "account_id"),
        account_plan_scope: opt_str(payload, "account_plan_scope"),
        api_mode: opt_str(payload, "api_mode").unwrap_or_default(),
        base_url: opt_str(payload, "base_url").unwrap_or_default(),
        api_key: api_key.clone(),
        env_key: opt_str(payload, "env_key"),
        model: opt_str(payload, "model"),
        allow_unofficial_manual: payload
            .get("allow_unofficial_manual")
            .and_then(Value::as_bool)
            .unwrap_or(false),
        is_manual_mode: opt_str(payload, "mode").is_some_and(|m| m.eq_ignore_ascii_case("manual")),
    };
    #[cfg(any(windows, target_os = "macos"))]
    let resp = tpm_core::hookup::probe_auth::probe_hookup_auth(&req, rt.vault.as_ref());
    #[cfg(not(any(windows, target_os = "macos")))]
    let resp = {
        let _ = rt;
        HookupProbeAuthResponse {
            status: HookupProbeAuthStatus::NetworkError,
            http_status: None,
            endpoint_probed: None,
            latency_ms: None,
            message_zh: "当前平台暂不支持默认 HTTPS 鉴权探活传输层".to_string(),
        }
    };
    if let Some(ref mut s) = api_key {
        zeroize_string(s);
    }
    let _ = HookupProbeAuthStatus::Verified;
    serialize_probe_response(&resp)
}

fn handle_resolve_context(rt: &TpmRuntime, payload: &serde_json::Map<String, Value>) -> String {
    let cli_targets = payload
        .get("cli_targets")
        .and_then(Value::as_array)
        .map(|arr| {
            arr.iter()
                .filter_map(Value::as_str)
                .map(|s| s.trim().to_string())
                .filter(|s| !s.is_empty())
                .collect()
        })
        .unwrap_or_default();
    let req = HookupResolveContextRequest {
        provider: opt_str(payload, "provider").unwrap_or_default(),
        plan_scope: opt_str(payload, "plan_scope").unwrap_or_default(),
        account_id: opt_str(payload, "account_id"),
        account_plan_scope: opt_str(payload, "account_plan_scope"),
        region: opt_str(payload, "region"),
        is_team: payload.get("is_team").and_then(Value::as_bool),
        cli_targets,
        openclaw_agent_id: opt_str(payload, "openclaw_agent_id"),
        home_override: opt_str(payload, "home_override"),
    };
    match resolve_hookup_context(&req, rt.vault.as_ref(), Some(&rt.data_dir)) {
        Ok(ctx) => serialize_context(&ctx),
        Err(e) => json!({"ok": false, "error_zh": e.to_user_zh()}).to_string(),
    }
}

pub(crate) fn handle_hookup_h1_cmd(
    rt: &TpmRuntime,
    cmd: &str,
    payload: &serde_json::Map<String, Value>,
) -> Option<String> {
    match cmd {
        "hookup_probe_auth" => Some(handle_probe_auth(rt, payload)),
        "hookup_resolve_context" => Some(handle_resolve_context(rt, payload)),
        _ => None,
    }
}
