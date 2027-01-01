#![forbid(unsafe_code)]

//! Non-secret 3-file Hookup preference JSON I/O (`claude.json` / `codex.json` / `hookup_prefs.json`)
//! including `batch_selected_clis: Option<Vec<String>>` selection persistence (ZERO plaintext keys).

use std::path::Path;

use serde_json::{Map, Value};
use tpm_core::atomic_io::atomic_write_bytes;
use tpm_core::hookup::batch::BATCH_CLI_ORDER;
use tpm_core::hookup::prefs::{
    read_scoped_hookup_pref, reset_for_cli_or_mode_change, reset_for_provider_switch,
    validate_and_sanitize_pref, write_scoped_hookup_pref,
};
use tpm_core::schema::config::SCHEMA_VERSION;
use tpm_core::schema::hookup::{GenericHookupPrefs, HookupPrefsFile};
use tpm_core::schema::read_json_value;

use crate::main_window::settings::hookup_drafts::{
    resolve_plan_region, resolve_plan_scope_kind, save_current_hookup_draft,
};
use crate::main_window::settings::SettingsState;

#[inline(never)]
fn load_json_map_checked(path: &Path) -> (Option<Map<String, Value>>, Option<String>) {
    match read_json_value(path) {
        Ok(Some(Value::Object(m))) => (Some(m), None),
        Ok(None) => (None, None),
        Ok(Some(_)) => (
            None,
            Some(format!(
                "偏好文件 {} 格式异常，未覆盖原文件",
                path.file_name().and_then(|s| s.to_str()).unwrap_or("prefs")
            )),
        ),
        Err(e) => (
            None,
            Some(format!(
                "读取偏好文件 {} 失败：{e}",
                path.file_name().and_then(|s| s.to_str()).unwrap_or("prefs")
            )),
        ),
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
pub(crate) fn apply_prefs_fallback(st: &mut SettingsState, cli: &str, provider: &str) -> bool {
    let scope_opt = resolve_plan_scope_kind(st);
    if cli != "claude" && cli != "codex" {
        if let Some(scope) = scope_opt {
            let region = resolve_plan_region(st, scope);
            let file: HookupPrefsFile =
                serde_json::from_value(Value::Object(st.hookup_prefs_generic.clone()))
                    .unwrap_or_default();
            if let Some(clean) = read_scoped_hookup_pref(&file, cli, provider, scope, &region) {
                st.hookup_model = if !clean.custom_model.is_empty() {
                    clean.custom_model
                } else {
                    clean.model
                };
                if !clean.base_url.is_empty() {
                    st.hookup_base_url = clean.base_url;
                }
                if !clean.api_mode.is_empty() {
                    st.hookup_api_mode = clean.api_mode;
                }
                if !clean.auth_style.is_empty() {
                    st.hookup_auth_style = clean.auth_style;
                }
                st.hookup_env_key = clean.env_key;
                st.hookup_reasoning_effort = clean.reasoning_effort;
                return true;
            }
            return false;
        }
    }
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
    let mut raw = GenericHookupPrefs {
        model: map_str(p, "model").to_string(),
        custom_model: map_str(p, "custom_model").to_string(),
        base_url: map_str(p, "base_url").to_string(),
        api_mode: map_str(
            p,
            if cli == "codex" {
                "wire_api"
            } else {
                "api_mode"
            },
        )
        .to_string(),
        auth_style: map_str(p, "auth_style").to_string(),
        env_key: map_str(p, "env_key").to_string(),
        reasoning_effort: map_str(p, "reasoning_effort").to_string(),
        extra: std::collections::BTreeMap::new(),
    };
    if let Some(scope) = scope_opt {
        let region = resolve_plan_region(st, scope);
        if let Some(sanitized) = validate_and_sanitize_pref(cli, scope, &region, &raw) {
            raw = sanitized;
        }
    }
    st.hookup_model = if !raw.custom_model.is_empty() {
        raw.custom_model
    } else {
        raw.model
    };
    if !raw.base_url.is_empty() {
        st.hookup_base_url = raw.base_url;
    }
    if cli == "claude" {
        st.hookup_subagent_model = map_nonempty(p, "subagent_custom_model", "subagent_model");
        st.hookup_auto_mode_model = map_nonempty(p, "auto_mode_custom_model", "auto_mode_model");
    } else {
        if !raw.api_mode.is_empty() {
            st.hookup_api_mode = raw.api_mode;
        }
        if !raw.auth_style.is_empty() {
            st.hookup_auth_style = raw.auth_style;
        }
        st.hookup_env_key = raw.env_key;
        st.hookup_reasoning_effort = raw.reasoning_effort;
    }
    true
}

/// Atomically reset Hookup fields when switching provider (`is_team = false`, linked mode+URL).
pub(crate) fn apply_provider_switch_reset(st: &mut SettingsState, new_provider: &str) {
    st.hookup_plan_is_team = false;
    st.hookup_plan_scope_override.clear();
    st.hookup_region_override.clear();
    st.hookup_probe_auth_result = None;
    let pref_scope = st
        .plan_accounts
        .iter()
        .find(|a| Some(a.account_id.as_str()) == st.hookup_plan_account_id.as_deref())
        .map(|a| a.plan_scope.as_str());
    if let Ok(sw) = reset_for_provider_switch(&st.hookup_cli, new_provider, pref_scope, "") {
        st.hookup_api_mode = sw.api_mode;
        st.hookup_auth_style = sw.auth_style;
        st.hookup_base_url = sw.base_url;
        st.hookup_model = sw.default_model;
    }
}

/// Atomically recompute `api_mode` and `base_url` together when switching CLI/scope/team/mode.
pub(crate) fn apply_cli_or_mode_reset(
    st: &mut SettingsState,
    cli_target: &str,
    requested_mode: Option<&str>,
) {
    st.hookup_probe_auth_result = None;
    if st.hookup_source_kind == "proxy" {
        return;
    }
    if let Some(scope) = resolve_plan_scope_kind(st) {
        let region = resolve_plan_region(st, scope);
        if let Ok(sw) = reset_for_cli_or_mode_change(scope, cli_target, requested_mode, &region) {
            st.hookup_api_mode = sw.api_mode;
            st.hookup_auth_style = sw.auth_style;
            st.hookup_base_url = if scope == tpm_core::hookup::matrix::PlanScopeKind::BailianCoding
            {
                let host = tpm_core::hookup::matrix::bailian_coding_host_for_endpoint(
                    &st.hookup_bailian_coding_endpoint,
                );
                sw.base_url
                    .replace(tpm_core::hookup::matrix::BAILIAN_CODING_HOST_CN, host)
                    .replace(tpm_core::hookup::matrix::BAILIAN_CODING_HOST_INTL, host)
            } else {
                sw.base_url
            };
            if st.hookup_model.trim().is_empty() {
                st.hookup_model = sw.default_model;
            }
        }
    }
}

/// Persist one target CLI's non-secret scoped preference without poisoning other CLI slots.
pub(crate) fn persist_batch_target_pref(
    st: &mut SettingsState,
    data_dir: &Path,
    cli: &str,
    provider: &str,
    scope: tpm_core::hookup::matrix::PlanScopeKind,
    region: &str,
    pref: &GenericHookupPrefs,
) -> Result<(), String> {
    if cli == "claude" || cli == "codex" {
        return Ok(());
    }
    let mut file: HookupPrefsFile =
        serde_json::from_value(Value::Object(st.hookup_prefs_generic.clone())).unwrap_or_default();
    let _ = write_scoped_hookup_pref(&mut file, cli, provider, scope, region, pref);
    if let Ok(Value::Object(map)) = serde_json::to_value(&file) {
        st.hookup_prefs_generic = map;
    }
    write_batch_selection_field(st);
    save_json_map(
        &data_dir.join("hookup_prefs.json"),
        &mut st.hookup_prefs_generic,
    )
}

/// Read persisted `batch_selected_clis` (`None` preserves installed-only smart defaults, `D-40`).
pub(crate) fn apply_persisted_batch_selection(st: &mut SettingsState) {
    let Some(arr) = st
        .hookup_prefs_generic
        .get("batch_selected_clis")
        .and_then(Value::as_array)
    else {
        return;
    };
    st.hookup_batch.selected_clis.clear();
    for item in arr {
        if let Some(id) = item.as_str() {
            if BATCH_CLI_ORDER.contains(&id) {
                st.hookup_batch.selected_clis.insert(id.to_string());
            }
        }
    }
    st.hookup_batch.selection_initialized = true;
}

fn write_batch_selection_field(st: &mut SettingsState) {
    if st.hookup_batch.selection_initialized {
        let ordered: Vec<Value> = st
            .hookup_batch
            .selected_ordered()
            .into_iter()
            .map(|id| Value::String(id.to_string()))
            .collect();
        st.hookup_prefs_generic
            .insert("batch_selected_clis".to_string(), Value::Array(ordered));
    }
}

/// Persist only the multi-CLI batch selection subset into `hookup_prefs.json` (zero secrets).
#[inline(never)]
pub fn persist_batch_selection(st: &mut SettingsState, data_dir: &Path) -> Result<(), String> {
    write_batch_selection_field(st);
    save_json_map(
        &data_dir.join("hookup_prefs.json"),
        &mut st.hookup_prefs_generic,
    )
}

#[inline(never)]
pub fn hydrate_hookup_prefs(st: &mut SettingsState, data_dir: &Path) {
    let mut warnings: Vec<String> = Vec::new();
    let (mc, wc) = load_json_map_checked(&data_dir.join("claude.json"));
    if let Some(m) = mc {
        st.hookup_prefs_claude = m;
    }
    if let Some(w) = wc {
        warnings.push(w);
    }
    let (mx, wx) = load_json_map_checked(&data_dir.join("codex.json"));
    if let Some(m) = mx {
        st.hookup_prefs_codex = m;
    }
    if let Some(w) = wx {
        warnings.push(w);
    }
    let (mg, wg) = load_json_map_checked(&data_dir.join("hookup_prefs.json"));
    if let Some(m) = mg {
        st.hookup_prefs_generic = m;
        apply_persisted_batch_selection(st);
        let file: HookupPrefsFile =
            serde_json::from_value(Value::Object(st.hookup_prefs_generic.clone()))
                .unwrap_or_default();
        st.hookup_bailian_coding_endpoint =
            tpm_core::hookup::prefs::read_bailian_coding_endpoint_pref(&file).to_string();
    }
    if let Some(w) = wg {
        warnings.push(w);
    }
    st.hookup_prefs_warning_zh = (!warnings.is_empty()).then(|| warnings.join("；"));
}

/// Update Bailian Coding Plan endpoint (`cn` / `intl`), persist `hookup_prefs.json` honestly,
/// and refresh `st.hookup_base_url`.
pub(crate) fn select_bailian_coding_endpoint(
    st: &mut SettingsState,
    ep: &str,
    data_dir: Option<&Path>,
) {
    let norm = tpm_core::hookup::matrix::normalize_bailian_coding_endpoint(ep)
        .unwrap_or(tpm_core::hookup::matrix::BAILIAN_CODING_ENDPOINT_CN);
    st.hookup_bailian_coding_endpoint = norm.to_string();
    let mut file: HookupPrefsFile =
        serde_json::from_value(Value::Object(st.hookup_prefs_generic.clone())).unwrap_or_default();
    if let Err(err) = tpm_core::hookup::prefs::write_bailian_coding_endpoint_pref(&mut file, norm) {
        st.hookup_prefs_warning_zh = Some(format!("接入节点偏好无效：{err}"));
        return;
    }
    if let Ok(Value::Object(map)) = serde_json::to_value(&file) {
        st.hookup_prefs_generic = map;
    }
    if let Some(dir) = data_dir {
        match save_json_map(&dir.join("hookup_prefs.json"), &mut st.hookup_prefs_generic) {
            Ok(()) => st.hookup_prefs_warning_zh = None,
            Err(err) => {
                st.hookup_prefs_warning_zh = Some(format!("接入节点偏好保存失败：{err}"));
            }
        }
    }
    st.hookup_base_url =
        crate::main_window::settings::hookup_drafts::derive_hookup_url_from_matrix(st);
}

/// Persist non-secret per-`(cli_target, provider)` preferences (ZERO plaintext API keys).
#[inline(never)]
pub fn persist_hookup_prefs(st: &mut SettingsState, data_dir: &Path) -> Result<(), String> {
    save_current_hookup_draft(st);
    let prov = st.hookup_provider.clone();
    write_batch_selection_field(st);
    let active_cli = st.hookup_cli.clone();
    match active_cli.as_str() {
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
            save_json_map(&data_dir.join("claude.json"), &mut st.hookup_prefs_claude)?;
            if st.hookup_batch.selection_initialized
                || st
                    .hookup_prefs_generic
                    .contains_key("bailian_coding_endpoint")
            {
                save_json_map(
                    &data_dir.join("hookup_prefs.json"),
                    &mut st.hookup_prefs_generic,
                )?;
            }
            Ok(())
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
            save_json_map(&data_dir.join("codex.json"), &mut st.hookup_prefs_codex)?;
            if st.hookup_batch.selection_initialized
                || st
                    .hookup_prefs_generic
                    .contains_key("bailian_coding_endpoint")
            {
                save_json_map(
                    &data_dir.join("hookup_prefs.json"),
                    &mut st.hookup_prefs_generic,
                )?;
            }
            Ok(())
        }
        cli => {
            let mut pref = GenericHookupPrefs {
                model: st.hookup_model.clone(),
                custom_model: String::new(),
                base_url: st.hookup_base_url.clone(),
                api_mode: st.hookup_api_mode.clone(),
                auth_style: st.hookup_auth_style.clone(),
                env_key: st.hookup_env_key.clone(),
                reasoning_effort: st.hookup_reasoning_effort.clone(),
                extra: std::collections::BTreeMap::new(),
            };
            if let Some(scope) = resolve_plan_scope_kind(st) {
                let region = resolve_plan_region(st, scope);
                let mut file: HookupPrefsFile =
                    serde_json::from_value(Value::Object(st.hookup_prefs_generic.clone()))
                        .unwrap_or_default();
                if let Ok(clean) =
                    write_scoped_hookup_pref(&mut file, cli, &prov, scope, &region, &pref)
                {
                    pref = clean;
                }
                if let Ok(Value::Object(map)) = serde_json::to_value(&file) {
                    st.hookup_prefs_generic = map;
                }
                write_batch_selection_field(st);
            }
            if let Some(entry) = ensure_sub_obj(&mut st.hookup_prefs_generic, "targets")
                .and_then(|t| ensure_sub_obj(t, cli))
                .and_then(|c| ensure_sub_obj(c, &prov))
            {
                set_str(entry, "model", &pref.model);
                set_str(entry, "custom_model", "");
                set_str(entry, "base_url", &pref.base_url);
                set_str(entry, "api_mode", &pref.api_mode);
                set_str(entry, "auth_style", &pref.auth_style);
                set_str(entry, "env_key", &pref.env_key);
                set_str(entry, "reasoning_effort", &pref.reasoning_effort);
            }
            save_json_map(
                &data_dir.join("hookup_prefs.json"),
                &mut st.hookup_prefs_generic,
            )
        }
    }
}
