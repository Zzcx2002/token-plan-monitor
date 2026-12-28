#![forbid(unsafe_code)]

//! Non-secret 3-file Hookup preference JSON I/O (`claude.json` / `codex.json` / `hookup_prefs.json`)
//! including `batch_selected_clis: Option<Vec<String>>` selection persistence (ZERO plaintext keys).

use std::path::Path;

use serde_json::{Map, Value};
use tpm_core::atomic_io::atomic_write_bytes;
use tpm_core::hookup::batch::BATCH_CLI_ORDER;
use tpm_core::schema::config::SCHEMA_VERSION;
use tpm_core::schema::read_json_value;

use crate::main_window::settings::hookup_drafts::save_current_hookup_draft;
use crate::main_window::settings::SettingsState;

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
pub(crate) fn apply_prefs_fallback(st: &mut SettingsState, cli: &str, provider: &str) -> bool {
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
    if let Some(m) = load_json_map(&data_dir.join("claude.json")) {
        st.hookup_prefs_claude = m;
    }
    if let Some(m) = load_json_map(&data_dir.join("codex.json")) {
        st.hookup_prefs_codex = m;
    }
    if let Some(m) = load_json_map(&data_dir.join("hookup_prefs.json")) {
        st.hookup_prefs_generic = m;
        apply_persisted_batch_selection(st);
    }
}

/// Persist non-secret per-`(cli_target, provider)` preferences (ZERO plaintext API keys).
#[inline(never)]
pub fn persist_hookup_prefs(st: &mut SettingsState, data_dir: &Path) -> Result<(), String> {
    save_current_hookup_draft(st);
    let prov = st.hookup_provider.clone();
    write_batch_selection_field(st);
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
            save_json_map(&data_dir.join("claude.json"), &mut st.hookup_prefs_claude)?;
            if st.hookup_batch.selection_initialized {
                let _ = save_json_map(
                    &data_dir.join("hookup_prefs.json"),
                    &mut st.hookup_prefs_generic,
                );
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
            if st.hookup_batch.selection_initialized {
                let _ = save_json_map(
                    &data_dir.join("hookup_prefs.json"),
                    &mut st.hookup_prefs_generic,
                );
            }
            Ok(())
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
