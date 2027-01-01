#![forbid(unsafe_code)]

//! Online Hookup model catalog fetch command (`"hookup_fetch_catalog"`, macOS `P1-5`)
//! backed by `tpm-core`'s 24h `models.json` cache with freshness/badge metadata.
//!
//! Strictly ZERO new C-ABI exports (`TPM_FFI_ABI_VERSION == 2`).

use std::time::{SystemTime, UNIX_EPOCH};

use serde_json::Value;
use tpm_core::__serde::Serialize;
use tpm_core::hookup::catalog::{
    fetch_hookup_models_now, load_models_cache, resolve_catalog_endpoint_for_source,
    save_models_cache, CatalogFetchRequest, CATALOG_CACHE_STALE_SECS,
};
use tpm_core::hookup::catalog_parse::CatalogModelEntry;
use tpm_core::http::{default_transport, HttpTransport};

use crate::vault_write::zeroize_string;
use crate::TpmRuntime;

fn now_epoch_secs() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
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
struct CatalogModelDto<'a> {
    id: &'a str,
    display_name: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    description: Option<&'a str>,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct HookupCatalogResponseDto<'a> {
    ok: bool,
    models: Vec<CatalogModelDto<'a>>,
    model_ids: Vec<&'a str>,
    source: &'a str,
    source_badge: &'a str,
    cache_hit: bool,
    is_stale: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    fetched_at_secs: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    cache_age_secs: Option<f64>,
    cache_ttl_secs: f64,
    resolved_url_key: &'a str,
    notice: &'a str,
    is_error: bool,
    plan_agreement_required: bool,
}

fn cache_age(fetched_at: Option<f64>, now_secs: f64) -> Option<f64> {
    fetched_at.map(|ts| (now_secs - ts).max(0.0))
}

pub(crate) fn handle_fetch_catalog_with_transport(
    rt: &TpmRuntime,
    payload: &serde_json::Map<String, Value>,
    transport: &dyn HttpTransport,
    now_secs: f64,
) -> String {
    let provider = opt_str(payload, "provider").unwrap_or_else(|| "volcengine".to_string());
    let cli_id = opt_str(payload, "cli_target")
        .or_else(|| opt_str(payload, "cli_id"))
        .unwrap_or_else(|| "claude".to_string());
    let api_mode = opt_str(payload, "api_mode").unwrap_or_else(|| "anthropic_messages".to_string());
    let source_kind = opt_str(payload, "source_kind")
        .or_else(|| opt_str(payload, "mode"))
        .unwrap_or_else(|| "plan".to_string());
    let base_url = opt_str(payload, "base_url").unwrap_or_default();
    let region = opt_str(payload, "region").unwrap_or_default();
    let plan_scope = opt_str(payload, "plan_scope").unwrap_or_else(|| "coding_plan".to_string());
    let plan_account_id =
        opt_str(payload, "account_id").or_else(|| opt_str(payload, "plan_account_id"));
    let force_refresh = payload
        .get("force_refresh")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let allow_unofficial_manual = payload
        .get("allow_unofficial_manual")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let running_proxy_port = payload
        .get("running_proxy_port")
        .and_then(Value::as_u64)
        .and_then(|p| u16::try_from(p).ok());
    let cache_scope = if matches!(cli_id.as_str(), "codex" | "openai") {
        "codex"
    } else {
        "anthropic"
    };
    let url_key = resolve_catalog_endpoint_for_source(
        &base_url,
        &provider,
        &plan_scope,
        &source_kind,
        running_proxy_port,
    )
    .map(|ep| ep.models_url)
    .unwrap_or_else(|_| base_url.trim_end_matches('/').to_string());
    let cached = load_models_cache(&rt.data_dir, &provider, cache_scope, &url_key, now_secs).ok();
    let cached_ids: Vec<String> = cached.as_ref().map(|s| s.ids.clone()).unwrap_or_default();

    if !force_refresh {
        if let Some(ref snap) = cached {
            if !snap.ids.is_empty() && !snap.is_stale {
                let models: Vec<CatalogModelDto<'_>> = snap
                    .ids
                    .iter()
                    .map(|id| CatalogModelDto {
                        id: id.as_str(),
                        display_name: id.as_str(),
                        description: None,
                    })
                    .collect();
                let model_ids: Vec<&str> = snap.ids.iter().map(String::as_str).collect();
                let dto = HookupCatalogResponseDto {
                    ok: true,
                    models,
                    model_ids,
                    source: "local_cache",
                    source_badge: snap.source_badge,
                    cache_hit: true,
                    is_stale: false,
                    fetched_at_secs: snap.fetched_at,
                    cache_age_secs: cache_age(snap.fetched_at, now_secs),
                    cache_ttl_secs: CATALOG_CACHE_STALE_SECS,
                    resolved_url_key: &url_key,
                    notice: "已命中 24 小时本地模型缓存。",
                    is_error: false,
                    plan_agreement_required: false,
                };
                return serde_json::to_string(&dto).unwrap_or_else(|_| {
                    r#"{"ok":false,"error_zh":"序列化模型缓存失败"}"#.to_string()
                });
            }
        }
    }

    let mut manual_key = opt_str(payload, "api_key")
        .or_else(|| opt_str(payload, "manual_api_key"))
        .unwrap_or_default();
    let req = CatalogFetchRequest {
        provider: provider.clone(),
        cli_id,
        api_mode,
        source_kind,
        base_url,
        region,
        plan_scope,
        plan_account_id,
        manual_api_key: manual_key.clone(),
        running_proxy_port,
        allow_unofficial_manual,
    };
    let outcome = fetch_hookup_models_now(&req, transport, rt.vault.as_ref(), &cached_ids);
    zeroize_string(&mut manual_key);

    let eff_url_key = if outcome.resolved_url_key.is_empty() {
        url_key.as_str()
    } else {
        outcome.resolved_url_key.as_str()
    };
    let mut fetched_at_secs = cached.as_ref().and_then(|s| s.fetched_at);
    let mut is_stale = cached.as_ref().is_some_and(|s| s.is_stale);
    if !outcome.is_error
        && outcome.source == tpm_core::hookup::catalog_parse::ModelListSource::LiveOnline
        && !outcome.models.is_empty()
    {
        let fresh_ids: Vec<String> = outcome.models.iter().map(|m| m.id.clone()).collect();
        if save_models_cache(
            &rt.data_dir,
            &provider,
            cache_scope,
            eff_url_key,
            &fresh_ids,
            now_secs,
        )
        .is_ok()
        {
            fetched_at_secs = Some(now_secs);
            is_stale = false;
        }
    }
    let models: Vec<CatalogModelDto<'_>> = outcome
        .models
        .iter()
        .map(|m: &CatalogModelEntry| CatalogModelDto {
            id: &m.id,
            display_name: &m.label,
            description: None,
        })
        .collect();
    let model_ids: Vec<&str> = outcome.models.iter().map(|m| m.id.as_str()).collect();
    let source_slug = match outcome.source {
        tpm_core::hookup::catalog_parse::ModelListSource::LiveOnline => "live_online",
        tpm_core::hookup::catalog_parse::ModelListSource::LocalCache => "local_cache",
        tpm_core::hookup::catalog_parse::ModelListSource::StaticFallback => "static_fallback",
        tpm_core::hookup::catalog_parse::ModelListSource::Empty => "empty",
    };
    let dto = HookupCatalogResponseDto {
        ok: !outcome.plan_agreement_required,
        models,
        model_ids,
        source: source_slug,
        source_badge: outcome.source_badge,
        cache_hit: false,
        is_stale,
        fetched_at_secs,
        cache_age_secs: cache_age(fetched_at_secs, now_secs),
        cache_ttl_secs: CATALOG_CACHE_STALE_SECS,
        resolved_url_key: eff_url_key,
        notice: &outcome.notice,
        is_error: outcome.is_error,
        plan_agreement_required: outcome.plan_agreement_required,
    };
    serde_json::to_string(&dto)
        .unwrap_or_else(|_| r#"{"ok":false,"error_zh":"序列化模型目录失败"}"#.to_string())
}

pub(crate) fn handle_fetch_catalog(
    rt: &TpmRuntime,
    payload: &serde_json::Map<String, Value>,
) -> String {
    let transport = default_transport();
    handle_fetch_catalog_with_transport(rt, payload, &transport, now_epoch_secs())
}
