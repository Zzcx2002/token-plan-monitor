#![forbid(unsafe_code)]

//! Wave H1 `tpm_runtime_dispatch_json` sub-commands (`hookup_probe_auth`,
//! `hookup_resolve_context`). Zero new C-ABI exports (`TPM_FFI_ABI_VERSION == 2`).

use serde_json::{json, Value};
use tpm_core::__serde::Serialize;
use tpm_core::hookup::matrix::BAILIAN_CODING_QUOTA_BEIJING_ONLY_HINT;
use tpm_core::hookup::prefs::{
    load_hookup_prefs_file, read_bailian_coding_endpoint_pref, save_hookup_prefs_file,
    write_bailian_coding_endpoint_pref, write_scoped_hookup_pref,
};
use tpm_core::hookup::probe_auth::{
    HookupProbeAuthRequest, HookupProbeAuthResponse, HookupProbeAuthStatus,
};
use tpm_core::hookup::resolve_context::{
    resolve_hookup_context, resolve_plan_scope_kind, HookupResolveContext,
    HookupResolveContextRequest, ResolvedHookupTarget,
};
use tpm_core::schema::hookup::GenericHookupPrefs;

use crate::dispatch::err_json_kind;
use crate::vault_write::zeroize_string;
use crate::TpmRuntime;

pub(crate) fn classify_core_error_kind(err: &tpm_core::error::CoreError) -> &'static str {
    use tpm_core::error::CoreError;
    match err {
        CoreError::Vault(_) => "vault_error",
        CoreError::Io(_) | CoreError::UnsafePath(_) | CoreError::LockTimeout(_) => "io_error",
        CoreError::Json(_) => "prefs_error",
        CoreError::Validation(msg)
            if msg.contains("被其他程序修改") || msg.contains("已被删除或移动") =>
        {
            "toctou_conflict"
        }
        _ => "validation_error",
    }
}

pub(crate) fn classify_report_error_kind(msg: &str) -> &'static str {
    if msg.contains("被其他程序修改") || msg.contains("已被删除或移动") {
        "toctou_conflict"
    } else if msg.contains("读写配置文件失败")
        || msg.contains("符号链接")
        || msg.contains("锁等待超时")
    {
        "io_error"
    } else if msg.contains("凭据") || msg.contains("密钥库") {
        "vault_error"
    } else {
        "validation_error"
    }
}

pub(crate) fn typed_err_json(kind: &str, safe_msg: &str) -> Value {
    if kind == "vault_error" {
        json!({"ok": false, "error_zh": safe_msg, "error_kind": kind, "vault_error_zh": safe_msg})
    } else {
        json!({"ok": false, "error_zh": safe_msg, "error_kind": kind})
    }
}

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
    #[serde(skip_serializing_if = "Option::is_none")]
    error_kind: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    vault_error_zh: Option<&'a str>,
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
    #[serde(skip_serializing_if = "Option::is_none")]
    saved_model: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    saved_api_mode: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    saved_base_url: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    saved_auth_style: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    saved_env_key: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    saved_reasoning_effort: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    saved_subagent_model: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    saved_auto_mode_model: Option<&'a str>,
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
    #[serde(skip_serializing_if = "Option::is_none")]
    vault_error_zh: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    prefs_warning_zh: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    bailian_coding_endpoint: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    quota_region_hint_zh: Option<&'a str>,
    default_model: &'a str,
    known_allowlist: &'a [String],
    resolved_targets: Vec<ResolvedTargetDto<'a>>,
    saved_prefs_present: bool,
}

fn serialize_probe_response(resp: &HookupProbeAuthResponse) -> String {
    let is_vault_err = resp.message_zh.contains("密钥库") || resp.message_zh.contains("凭据");
    let dto = ProbeAuthDto {
        ok: true,
        status: resp.status.as_str(),
        http_status: resp.http_status,
        endpoint_probed: resp.endpoint_probed.as_deref(),
        latency_ms: resp.latency_ms,
        error_kind: is_vault_err.then_some("vault_error"),
        vault_error_zh: is_vault_err.then_some(resp.message_zh.as_str()),
        message_zh: &resp.message_zh,
    };
    serde_json::to_string(&dto).unwrap_or_else(|_| {
        r#"{"ok":false,"status":"network_error","message_zh":"序列化鉴权探活结果失败"}"#.to_string()
    })
}

fn serialize_context(ctx: &HookupResolveContext) -> String {
    fn ne(s: &str) -> Option<&str> {
        (!s.trim().is_empty()).then_some(s)
    }
    let targets = ctx
        .resolved_targets
        .iter()
        .map(|t: &ResolvedHookupTarget| {
            let sp = t.saved_pref.as_ref();
            ResolvedTargetDto {
                cli_target: &t.cli_target,
                config_path: &t.config_path,
                auth_profiles_path: t.auth_profiles_path.as_deref(),
                models_path: t.models_path.as_deref(),
                api_mode: &t.api_mode,
                base_url: &t.base_url,
                env_override_used: t.env_override_used.as_deref(),
                supports_restore_default: t.supports_restore_default,
                saved_model: sp.and_then(|p| ne(&p.model)),
                saved_api_mode: sp.and_then(|p| ne(&p.api_mode)),
                saved_base_url: sp.and_then(|p| ne(&p.base_url)),
                saved_auth_style: sp.and_then(|p| ne(&p.auth_style)),
                saved_env_key: sp.and_then(|p| ne(&p.env_key)),
                saved_reasoning_effort: sp.and_then(|p| ne(&p.reasoning_effort)),
                saved_subagent_model: sp
                    .and_then(|p| p.extra.get("subagent_model"))
                    .and_then(Value::as_str)
                    .and_then(ne),
                saved_auto_mode_model: sp
                    .and_then(|p| p.extra.get("auto_mode_model"))
                    .and_then(Value::as_str)
                    .and_then(ne),
            }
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
        vault_error_zh: ctx.vault_read_error.as_deref(),
        prefs_warning_zh: ctx.prefs_warning_zh.as_deref(),
        bailian_coding_endpoint: ctx.bailian_coding_endpoint.as_deref(),
        quota_region_hint_zh: ctx.quota_region_hint_zh.as_deref(),
        default_model: &ctx.default_model,
        known_allowlist: &ctx.known_allowlist,
        resolved_targets: targets,
        saved_prefs_present: ctx.saved_prefs_present,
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
        bailian_coding_endpoint: opt_str(payload, "bailian_coding_endpoint"),
    };
    match resolve_hookup_context(&req, rt.vault.as_ref(), Some(&rt.data_dir)) {
        Ok(ctx) => serialize_context(&ctx),
        Err(e) => {
            let kind = classify_core_error_kind(&e);
            let msg = e.to_user_zh();
            err_json_kind(
                kind,
                &msg,
                (kind == "vault_error").then_some(msg.as_str()),
                None,
            )
        }
    }
}

fn handle_hookup_prefs(
    rt: &TpmRuntime,
    payload: &serde_json::Map<String, Value>,
    force_write: bool,
) -> String {
    let mut pf = match load_hookup_prefs_file(&rt.data_dir) {
        Ok(f) => f,
        Err(e) => {
            let msg = format!("读取 hookup_prefs.json 失败：{}", e.to_user_zh());
            return err_json_kind("prefs_error", &msg, None, Some(&msg));
        }
    };
    let action = opt_str(payload, "action").unwrap_or_else(|| "get".to_string());
    let has_ep = opt_str(payload, "bailian_coding_endpoint").is_some();
    let has_pref = payload.get("pref").is_some_and(Value::is_object);
    let has_targets = payload.get("targets").is_some_and(Value::is_array);
    let is_write =
        force_write || action.eq_ignore_ascii_case("set") || has_ep || has_pref || has_targets;
    let mut saved_count = 0usize;
    if is_write {
        if let Some(ep) = opt_str(payload, "bailian_coding_endpoint") {
            if let Err(e) = write_bailian_coding_endpoint_pref(&mut pf, &ep) {
                return err_json_kind(classify_core_error_kind(&e), &e.to_user_zh(), None, None);
            }
        }
        let entries: Vec<serde_json::Map<String, Value>> =
            if let Some(arr) = payload.get("targets").and_then(Value::as_array) {
                arr.iter().filter_map(|v| v.as_object().cloned()).collect()
            } else if has_pref {
                vec![payload.clone()]
            } else {
                Vec::new()
            };
        for item in &entries {
            let owned_pref: Value;
            let pref_val = match item.get("pref") {
                Some(v) => v,
                None => {
                    owned_pref = Value::Object(item.clone());
                    &owned_pref
                }
            };
            let Some(cli) = opt_str(item, "cli_target") else {
                return err_json_kind("validation_error", "缺少 cli_target", None, None);
            };
            let Some(prov) = opt_str(item, "provider").or_else(|| opt_str(payload, "provider"))
            else {
                return err_json_kind("validation_error", "缺少 provider", None, None);
            };
            let scope_raw = opt_str(item, "plan_scope")
                .or_else(|| opt_str(payload, "plan_scope"))
                .unwrap_or_default();
            let is_team = item
                .get("is_team")
                .or_else(|| payload.get("is_team"))
                .and_then(Value::as_bool);
            let kind = match resolve_plan_scope_kind(&prov, &scope_raw, is_team) {
                Ok(k) => k,
                Err(e) => {
                    return err_json_kind(
                        classify_core_error_kind(&e),
                        &e.to_user_zh(),
                        None,
                        None,
                    );
                }
            };
            let pref: GenericHookupPrefs = match serde_json::from_value(pref_val.clone()) {
                Ok(p) => p,
                Err(e) => {
                    return err_json_kind(
                        "validation_error",
                        &format!("Hookup 偏好格式无效：{e}"),
                        None,
                        None,
                    );
                }
            };
            let region = opt_str(item, "region")
                .or_else(|| opt_str(payload, "region"))
                .unwrap_or_else(|| {
                    if kind == tpm_core::hookup::matrix::PlanScopeKind::BailianCoding {
                        read_bailian_coding_endpoint_pref(&pf).to_string()
                    } else {
                        String::new()
                    }
                });
            if let Err(e) = write_scoped_hookup_pref(&mut pf, &cli, &prov, kind, &region, &pref) {
                return err_json_kind(classify_core_error_kind(&e), &e.to_user_zh(), None, None);
            }
            saved_count += 1;
        }
        if let Err(e) = save_hookup_prefs_file(&rt.data_dir, &pf) {
            let msg = format!("保存 hookup_prefs.json 失败：{}", e.to_user_zh());
            return err_json_kind(classify_core_error_kind(&e), &msg, None, Some(&msg));
        }
        rt.invalidate_meta_cache();
    }
    let ep = read_bailian_coding_endpoint_pref(&pf);
    json!({
        "ok": true,
        "saved_count": saved_count,
        "bailian_coding_endpoint": ep,
        "quota_region_hint_zh": BAILIAN_CODING_QUOTA_BEIJING_ONLY_HINT,
    })
    .to_string()
}

pub(crate) fn handle_hookup_h1_cmd(
    rt: &TpmRuntime,
    cmd: &str,
    payload: &serde_json::Map<String, Value>,
) -> Option<String> {
    match cmd {
        "hookup_probe_auth" => Some(handle_probe_auth(rt, payload)),
        "hookup_resolve_context" => Some(handle_resolve_context(rt, payload)),
        "hookup_prefs" => Some(handle_hookup_prefs(rt, payload, false)),
        "hookup_save_prefs" => Some(handle_hookup_prefs(rt, payload, true)),
        "hookup_fetch_catalog" => Some(crate::dispatch_hookup_catalog::handle_fetch_catalog(
            rt, payload,
        )),
        _ => None,
    }
}
