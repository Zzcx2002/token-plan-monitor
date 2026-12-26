#![forbid(unsafe_code)]

//! Per-`(cli_target, provider)` independent drafts, 3-file prefs persistence
//! (`claude.json` / `codex.json` / `hookup_prefs.json`, zero plaintext keys),
//! `matrix` route derivation, and cache-first catalog loading.

use std::path::Path;
use std::time::{SystemTime, UNIX_EPOCH};

use serde_json::{Map, Value};
use tpm_core::atomic_io::atomic_write_bytes;
use tpm_core::hookup::catalog::{load_models_cache, resolve_catalog_endpoint, CatalogFetchRequest};
use tpm_core::hookup::catalog_parse::{
    merge_with_static_catalog, static_fallback_models, CatalogModelEntry, ModelListSource,
};
use tpm_core::hookup::diff_preview::inspect_existing_cli_state;
use tpm_core::hookup::matrix::{
    lookup_plan_cli_route, resolve_route_base_url, resolve_route_base_url_for_mode, PlanScopeKind,
};
use tpm_core::hookup::presets::{resolve_metered_proxy_fill, MeteredSourceInfo};
use tpm_core::hookup::url_util::provider_for_base_url;
use tpm_core::schema::config::SCHEMA_VERSION;
use tpm_core::schema::read_json_value;

use crate::main_window::settings::hookup_paths::HookupEnv;
use crate::main_window::settings::hookup_probe::cli_capabilities;
use crate::main_window::settings::SettingsState;

/// Non-secret in-memory draft keyed by `(cli_target, provider)`.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct HookupDraft {
    pub cli: String,
    pub provider: String,
    pub model: String,
    pub base_url: String,
    pub api_mode: String,
    pub auth_style: String,
    pub reasoning_effort: String,
    pub env_key: String,
    pub subagent_model: String,
    pub auto_mode_model: String,
    pub region_override: String,
    pub openclaw_agent_id: String,
    pub plan_account_id: Option<String>,
    pub plan_scope_override: String,
    pub plan_is_team: bool,
}

fn now_secs() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

pub(crate) fn linked_plan_account(
    st: &SettingsState,
) -> Option<&tpm_core::schema::config::PlanAccountConfig> {
    if let Some(id) = st.hookup_plan_account_id.as_deref() {
        if let Some(acc) = st
            .plan_accounts
            .iter()
            .find(|a| a.account_id == id && a.provider == st.hookup_provider)
        {
            return Some(acc);
        }
    }
    st.plan_accounts
        .iter()
        .find(|a| a.provider == st.hookup_provider && a.enabled)
        .or_else(|| {
            st.plan_accounts
                .iter()
                .find(|a| a.provider == st.hookup_provider)
        })
}

pub(crate) fn is_account_team(acc: &tpm_core::schema::config::PlanAccountConfig) -> bool {
    acc.plan_scope.ends_with("_team")
        || acc
            .extra
            .get("is_team")
            .and_then(serde_json::Value::as_bool)
            .unwrap_or(false)
}

/// Resolve the active [`PlanScopeKind`] from provider, linked account scope, override, and team flag.
pub fn resolve_plan_scope_kind(st: &SettingsState) -> Option<PlanScopeKind> {
    let acc = linked_plan_account(st);
    let raw_scope = if !st.hookup_plan_scope_override.trim().is_empty() {
        st.hookup_plan_scope_override.trim()
    } else if let Some(a) = acc {
        a.plan_scope.trim()
    } else {
        ""
    };
    let canonical = match raw_scope {
        "agent_plan" | "agent" | "agent_plan_team" => "agent_plan",
        "coding_plan" | "coding" | "coding_plan_team" => "coding_plan",
        "token_plan" | "token" => "token_plan",
        _ => match st.hookup_provider.as_str() {
            "volcengine" | "bailian" => "coding_plan",
            "xiaomi_mimo" => "token_plan",
            _ => return None,
        },
    };
    let is_team = st.hookup_plan_is_team || acc.is_some_and(is_account_team);
    PlanScopeKind::from_provider_and_scope(&st.hookup_provider, canonical, is_team)
}

pub fn resolve_plan_region(st: &SettingsState, scope: PlanScopeKind) -> String {
    if !st.hookup_region_override.trim().is_empty() {
        return st.hookup_region_override.trim().to_string();
    }
    if let Some(acc) = linked_plan_account(st) {
        let r = acc.region.trim();
        if !r.is_empty() && r != "local" {
            return r.to_string();
        }
    }
    scope.default_region().to_string()
}

/// Derive canonical Base URL via `tpm_core::hookup::matrix` (or `presets::resolve_metered_proxy_fill`
/// strictly in `"proxy"` source mode).
#[inline(never)]
pub fn derive_hookup_url_from_matrix(st: &SettingsState) -> String {
    if st.hookup_source_kind == "proxy" {
        let port = st.met_proxy_port.trim().parse::<u16>().ok();
        let sources: Vec<MeteredSourceInfo> = st
            .metered_accounts
            .iter()
            .map(|a| MeteredSourceInfo {
                account_id: a.account_id.clone(),
                provider: a.provider.clone(),
                label: a.label.clone(),
                enabled: a.enabled,
                proxy_inject_key: a.proxy_inject_key,
                allow_unauthenticated_passthrough: a.allow_unauthenticated_passthrough,
            })
            .collect();
        if let Ok(preset) = resolve_metered_proxy_fill(
            &st.hookup_cli,
            &st.hookup_provider,
            &sources,
            st.met_proxy_enabled,
            port,
            "",
            None,
            &st.hookup_api_mode,
            false,
        ) {
            if !preset.base_url.is_empty() {
                return preset.base_url;
            }
        }
        let p = port.unwrap_or(tpm_core::schema::metered::DEFAULT_PROXY_PORT);
        return format!("http://127.0.0.1:{p}");
    }
    let Some(scope) = resolve_plan_scope_kind(st) else {
        return String::new();
    };
    let Some(spec) = lookup_plan_cli_route(scope, &st.hookup_cli) else {
        return String::new();
    };
    let region = resolve_plan_region(st, scope);
    resolve_route_base_url_for_mode(spec, &region, &st.hookup_api_mode)
        .or_else(|_| resolve_route_base_url(spec, &region))
        .unwrap_or_default()
}

#[inline(never)]
fn load_json_map(path: &Path) -> Option<Map<String, Value>> {
    match read_json_value(path) {
        Ok(Some(Value::Object(m))) => Some(m),
        _ => None,
    }
}

#[inline(never)]
fn save_json_map(path: &Path, map: &mut Map<String, Value>) -> Result<(), String> {
    map.entry("schema_version".to_string())
        .or_insert_with(|| Value::from(SCHEMA_VERSION));
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let mut bytes = serde_json::to_vec_pretty(map).map_err(|e| e.to_string())?;
    bytes.push(b'\n');
    atomic_write_bytes(path, &bytes, true).map_err(|e| e.to_string())
}

#[inline(never)]
fn map_str<'a>(obj: &'a Map<String, Value>, key: &str) -> &'a str {
    obj.get(key).and_then(Value::as_str).unwrap_or("")
}

#[inline(never)]
fn map_nonempty(obj: &Map<String, Value>, primary: &str, fallback: &str) -> String {
    let p = map_str(obj, primary);
    if !p.is_empty() {
        p.to_string()
    } else {
        map_str(obj, fallback).to_string()
    }
}

#[inline(never)]
fn ensure_sub_obj<'a>(
    parent: &'a mut Map<String, Value>,
    key: &str,
) -> Option<&'a mut Map<String, Value>> {
    if !parent.get(key).is_some_and(Value::is_object) {
        parent.insert(key.to_string(), Value::Object(Map::new()));
    }
    parent.get_mut(key).and_then(Value::as_object_mut)
}

#[inline(never)]
fn set_str(obj: &mut Map<String, Value>, key: &str, val: &str) {
    obj.insert(key.to_string(), Value::String(val.to_string()));
}

#[inline(never)]
pub fn save_current_hookup_draft(st: &mut SettingsState) {
    let draft = HookupDraft {
        cli: st.hookup_cli.clone(),
        provider: st.hookup_provider.clone(),
        model: st.hookup_model.clone(),
        base_url: st.hookup_base_url.clone(),
        api_mode: st.hookup_api_mode.clone(),
        auth_style: st.hookup_auth_style.clone(),
        reasoning_effort: st.hookup_reasoning_effort.clone(),
        env_key: st.hookup_env_key.clone(),
        subagent_model: st.hookup_subagent_model.clone(),
        auto_mode_model: st.hookup_auto_mode_model.clone(),
        region_override: st.hookup_region_override.clone(),
        openclaw_agent_id: st.hookup_openclaw_agent_id.clone(),
        plan_account_id: st.hookup_plan_account_id.clone(),
        plan_scope_override: st.hookup_plan_scope_override.clone(),
        plan_is_team: st.hookup_plan_is_team,
    };
    if let Some(existing) = st
        .hookup_drafts
        .iter_mut()
        .find(|d| d.cli == draft.cli && d.provider == draft.provider)
    {
        *existing = draft;
    } else {
        st.hookup_drafts.push(draft);
    }
}

#[inline(never)]
fn apply_prefs_fallback(st: &mut SettingsState, cli: &str, provider: &str) -> bool {
    let p_opt = match cli {
        "claude" => st
            .hookup_prefs_claude
            .get("providers")
            .and_then(Value::as_object)
            .and_then(|m| m.get(provider))
            .and_then(Value::as_object),
        "codex" => st
            .hookup_prefs_codex
            .get("providers")
            .and_then(Value::as_object)
            .and_then(|m| m.get(provider))
            .and_then(Value::as_object),
        _ => st
            .hookup_prefs_generic
            .get("targets")
            .and_then(Value::as_object)
            .and_then(|m| m.get(cli))
            .and_then(Value::as_object)
            .and_then(|m| m.get(provider))
            .and_then(Value::as_object),
    };
    let Some(p) = p_opt else {
        return false;
    };
    st.hookup_model = map_nonempty(p, "custom_model", "model");
    let bu = map_str(p, "base_url");
    if !bu.is_empty() {
        st.hookup_base_url = bu.to_string();
    }
    if cli == "claude" {
        st.hookup_subagent_model = map_nonempty(p, "subagent_custom_model", "subagent_model");
        st.hookup_auto_mode_model = map_nonempty(p, "auto_mode_custom_model", "auto_mode_model");
    } else {
        let mode_key = if cli == "codex" {
            "wire_api"
        } else {
            "api_mode"
        };
        let mode = map_str(p, mode_key);
        if !mode.is_empty() {
            st.hookup_api_mode = mode.to_string();
        }
        let auth = map_str(p, "auth_style");
        if !auth.is_empty() {
            st.hookup_auth_style = auth.to_string();
        }
        st.hookup_env_key = map_str(p, "env_key").to_string();
        st.hookup_reasoning_effort = map_str(p, "reasoning_effort").to_string();
    }
    true
}

/// Seed priority: `draft -> live probe -> persisted prefs -> matrix route default`.
#[inline(never)]
pub fn seed_hookup_fields_for_context(
    st: &mut SettingsState,
    home_override: Option<&Path>,
    data_dir: Option<&Path>,
) {
    let cli = st.hookup_cli.clone();
    let provider = st.hookup_provider.clone();
    let caps = cli_capabilities(&cli);

    if let Some(draft) = st
        .hookup_drafts
        .iter()
        .find(|d| d.cli == cli && d.provider == provider)
        .cloned()
    {
        st.hookup_model = draft.model;
        st.hookup_base_url = draft.base_url;
        st.hookup_api_mode = draft.api_mode;
        st.hookup_auth_style = draft.auth_style;
        st.hookup_reasoning_effort = draft.reasoning_effort;
        st.hookup_env_key = draft.env_key;
        st.hookup_subagent_model = draft.subagent_model;
        st.hookup_auto_mode_model = draft.auto_mode_model;
        st.hookup_region_override = draft.region_override;
        if !draft.openclaw_agent_id.is_empty() {
            st.hookup_openclaw_agent_id = draft.openclaw_agent_id;
        }
        if st.hookup_source_kind == "plan" {
            if let Some(ref draft_id) = draft.plan_account_id {
                let valid = st
                    .plan_accounts
                    .iter()
                    .any(|a| a.account_id == *draft_id && a.provider == provider && a.enabled);
                if valid {
                    st.hookup_plan_account_id = Some(draft_id.clone());
                }
            }
        }
        st.hookup_plan_scope_override = draft.plan_scope_override;
        st.hookup_plan_is_team = draft.plan_is_team;
    } else {
        st.hookup_model.clear();
        st.hookup_base_url.clear();
        st.hookup_env_key.clear();
        st.hookup_reasoning_effort.clear();
        st.hookup_subagent_model.clear();
        st.hookup_auto_mode_model.clear();
        st.hookup_region_override.clear();

        let mut seeded = false;
        let probe_home = if let Some(h) = home_override {
            Some(h.to_path_buf())
        } else if cfg!(test) {
            None
        } else {
            std::env::var_os("USERPROFILE")
                .or_else(|| std::env::var_os("HOME"))
                .map(std::path::PathBuf::from)
        };
        if let Some(home) = probe_home {
            let path = HookupEnv::for_home(home_override).cli_primary_path(&cli, &home);
            if let Ok(snap) = inspect_existing_cli_state(&cli, &path) {
                let matches_prov = snap
                    .old_base_url
                    .as_deref()
                    .and_then(provider_for_base_url)
                    .is_some_and(|p| p == provider);
                if snap.exists && matches_prov {
                    if let Some(m) = snap.old_model {
                        st.hookup_model = m;
                    }
                    if let Some(u) = snap.old_base_url {
                        st.hookup_base_url = u;
                    }
                    seeded = true;
                }
            }
        }
        if !seeded {
            seeded = apply_prefs_fallback(st, &cli, &provider);
        }
        if let Some(scope) = resolve_plan_scope_kind(st) {
            if let Some(spec) = lookup_plan_cli_route(scope, &cli) {
                if st.hookup_model.trim().is_empty() {
                    st.hookup_model = spec.default_model.to_string();
                }
                if !spec.api_mode.is_empty() && !seeded {
                    st.hookup_api_mode = spec.api_mode.to_string();
                }
                if !spec.auth_style.is_empty() && !seeded {
                    st.hookup_auth_style = spec.auth_style.to_string();
                }
            }
        }
        if st.hookup_base_url.trim().is_empty() {
            st.hookup_base_url = derive_hookup_url_from_matrix(st);
        }
    }

    if !caps.api_modes.is_empty() && !caps.api_modes.contains(&st.hookup_api_mode.as_str()) {
        st.hookup_api_mode = caps.api_modes[0].to_string();
    }
    if !caps.auth_styles.is_empty() && !caps.auth_styles.contains(&st.hookup_auth_style.as_str()) {
        st.hookup_auth_style = caps.auth_styles[0].to_string();
    }
    reload_cached_or_static_models(st, data_dir);
}

#[inline(never)]
pub fn hydrate_hookup_prefs(st: &mut SettingsState, data_dir: &Path) {
    if let Some(m) = load_json_map(&data_dir.join("claude.json")) {
        st.hookup_prefs_claude = m;
    }
    if let Some(m) = load_json_map(&data_dir.join("codex.json")) {
        st.hookup_prefs_codex = m;
    }
    if let Some(m) = load_json_map(&data_dir.join("hookup_prefs.json")) {
        st.hookup_prefs_generic = m;
    }
}

/// Persist non-secret per-`(cli_target, provider)` preferences (ZERO plaintext API keys).
#[inline(never)]
pub fn persist_hookup_prefs(st: &mut SettingsState, data_dir: &Path) -> Result<(), String> {
    save_current_hookup_draft(st);
    let prov = st.hookup_provider.clone();
    match st.hookup_cli.as_str() {
        "claude" => {
            if let Some(entry) = ensure_sub_obj(&mut st.hookup_prefs_claude, "providers")
                .and_then(|p| ensure_sub_obj(p, &prov))
            {
                set_str(entry, "model", &st.hookup_model);
                set_str(entry, "custom_model", "");
                set_str(entry, "base_url", &st.hookup_base_url);
                set_str(entry, "subagent_model", &st.hookup_subagent_model);
                set_str(entry, "subagent_custom_model", "");
                set_str(entry, "auto_mode_model", &st.hookup_auto_mode_model);
                set_str(entry, "auto_mode_custom_model", "");
            }
            save_json_map(&data_dir.join("claude.json"), &mut st.hookup_prefs_claude)
        }
        "codex" => {
            if let Some(entry) = ensure_sub_obj(&mut st.hookup_prefs_codex, "providers")
                .and_then(|p| ensure_sub_obj(p, &prov))
            {
                set_str(entry, "model", &st.hookup_model);
                set_str(entry, "custom_model", "");
                set_str(entry, "base_url", &st.hookup_base_url);
                set_str(entry, "wire_api", &st.hookup_api_mode);
                set_str(entry, "auth_style", &st.hookup_auth_style);
                set_str(entry, "env_key", &st.hookup_env_key);
                set_str(entry, "reasoning_effort", &st.hookup_reasoning_effort);
            }
            save_json_map(&data_dir.join("codex.json"), &mut st.hookup_prefs_codex)
        }
        cli => {
            if let Some(entry) = ensure_sub_obj(&mut st.hookup_prefs_generic, "targets")
                .and_then(|t| ensure_sub_obj(t, cli))
                .and_then(|c| ensure_sub_obj(c, &prov))
            {
                set_str(entry, "model", &st.hookup_model);
                set_str(entry, "custom_model", "");
                set_str(entry, "base_url", &st.hookup_base_url);
                set_str(entry, "api_mode", &st.hookup_api_mode);
                set_str(entry, "auth_style", &st.hookup_auth_style);
                set_str(entry, "env_key", &st.hookup_env_key);
                set_str(entry, "reasoning_effort", &st.hookup_reasoning_effort);
            }
            save_json_map(
                &data_dir.join("hookup_prefs.json"),
                &mut st.hookup_prefs_generic,
            )
        }
    }
}

pub fn cache_scope_for(cli_id: &str, api_mode: &str) -> &'static str {
    if cli_id == "codex"
        || matches!(
            api_mode,
            "chat_completions" | "codex_responses" | "openai-completions" | "openai-responses"
        )
    {
        "codex"
    } else {
        "claude"
    }
}

/// Cache-first model loader (`models.json` -> static fallback -> empty; zero network).
#[inline(never)]
pub fn reload_cached_or_static_models(st: &mut SettingsState, data_dir: Option<&Path>) {
    st.hookup_models_cache_stale = false;
    let scope = cache_scope_for(&st.hookup_cli, &st.hookup_api_mode);
    let proxy_port = (st.hookup_source_kind == "proxy" && st.met_proxy_enabled)
        .then(|| st.met_proxy_port.trim().parse::<u16>().ok())
        .flatten();
    let url_key = resolve_catalog_endpoint(
        &st.hookup_base_url,
        &st.hookup_provider,
        resolve_plan_scope_kind(st)
            .map(PlanScopeKind::plan_type_str)
            .unwrap_or(""),
        proxy_port,
    )
    .map(|ep| ep.models_url)
    .unwrap_or_default();

    if let Some(dir) = data_dir {
        if let Ok(snap) = load_models_cache(dir, &st.hookup_provider, scope, &url_key, now_secs()) {
            if !snap.ids.is_empty() {
                let raw: Vec<CatalogModelEntry> = snap
                    .ids
                    .into_iter()
                    .map(|id| CatalogModelEntry {
                        label: tpm_core::presentation::brand::format_model_display_name(&id),
                        id,
                        lightweight: false,
                        multiplier: None,
                    })
                    .collect();
                st.hookup_catalog_models =
                    merge_with_static_catalog(&st.hookup_provider, raw, false);
                st.hookup_models_source = ModelListSource::LocalCache;
                st.hookup_models_source_badge = ModelListSource::LocalCache.badge_label();
                st.hookup_models_cache_stale = snap.is_stale;
                return;
            }
        }
    }
    let fallback = static_fallback_models(&st.hookup_provider);
    if !fallback.is_empty() {
        st.hookup_catalog_models = fallback;
        st.hookup_models_source = ModelListSource::StaticFallback;
        st.hookup_models_source_badge = ModelListSource::StaticFallback.badge_label();
    } else {
        st.hookup_catalog_models.clear();
        st.hookup_models_source = ModelListSource::Empty;
        st.hookup_models_source_badge = ModelListSource::Empty.badge_label();
    }
}

/// Build a secret-redacted [`CatalogFetchRequest`] (Vault secrets are read ephemerally on worker).
pub fn build_catalog_fetch_request(
    st: &SettingsState,
    allow_unofficial_manual: bool,
) -> CatalogFetchRequest {
    let scope_opt = resolve_plan_scope_kind(st);
    let region = scope_opt
        .map(|s| resolve_plan_region(st, s))
        .unwrap_or_else(|| st.hookup_region_override.clone());
    let plan_scope = scope_opt
        .map(|s| s.plan_type_str().to_string())
        .unwrap_or_default();
    let running_proxy_port = (st.hookup_source_kind == "proxy" && st.met_proxy_enabled)
        .then(|| st.met_proxy_port.trim().parse::<u16>().ok())
        .flatten();
    // MiMo D-HM-3: read-only single-use Vault key ONLY; never pass unrelated manual key as write reuse.
    let manual_api_key = if st.hookup_provider == "xiaomi_mimo" && st.hookup_source_kind == "plan" {
        String::new()
    } else {
        st.hookup_api_key.clone()
    };
    CatalogFetchRequest {
        provider: st.hookup_provider.clone(),
        cli_id: st.hookup_cli.clone(),
        api_mode: st.hookup_api_mode.clone(),
        source_kind: st.hookup_source_kind.clone(),
        base_url: st.hookup_base_url.clone(),
        region,
        plan_scope,
        plan_account_id: st.hookup_plan_account_id.clone(),
        manual_api_key,
        running_proxy_port,
        allow_unofficial_manual,
    }
}
