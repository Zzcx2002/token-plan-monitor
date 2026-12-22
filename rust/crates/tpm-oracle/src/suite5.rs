#![forbid(unsafe_code)]

//! Golden Oracle Suite 5 runner: 4-CLI hookup writers (Claude Code, Codex CLI,
//! Hermes Agent, OpenClaw), comment/section preservation, sentinel non-mutation
//! (`auth.json`, `.env`, OAuth profiles), MiMo domain/key guards, and presets.

use std::fs;
use std::path::{Path, PathBuf};

use serde_json::{json, Map, Value};
use tpm_core::error::{CoreError, CoreResult};
use tpm_core::hookup::claude_code::{
    apply_claude_request, mark_onboarding_completed, normalize_claude_base_url, ClaudeApplyRequest,
};
use tpm_core::hookup::codex_cli::{
    apply_codex_request, normalize_codex_base_url, restore_codex_openai_default, CodexApplyRequest,
};
use tpm_core::hookup::hermes_cli::{
    apply_hermes_config, normalize_hermes_base_url, read_hermes_config, restore_hermes_default,
    HermesApplyRequest,
};
use tpm_core::hookup::openclaw_cli::{
    apply_openclaw_config, normalize_openclaw_base_url, restore_openclaw_default,
    OpenClawApplyRequest, OpenClawPaths,
};
use tpm_core::hookup::presets::{
    derive_hookup_preset, is_mimo_official_token_plan_url, is_reusable_mimo_monitor_key,
    HookupSourceOption,
};

struct TempWorkDir(PathBuf);

impl TempWorkDir {
    fn new(tag: &str) -> CoreResult<Self> {
        let dir = std::env::temp_dir().join(format!(
            "tpm-oracle-s5-{tag}-{}",
            uuid::Uuid::new_v4().simple()
        ));
        fs::create_dir_all(&dir)?;
        Ok(Self(dir))
    }

    fn path(&self) -> &Path {
        &self.0
    }
}

impl Drop for TempWorkDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn req_str<'a>(obj: &'a Map<String, Value>, key: &str) -> CoreResult<&'a str> {
    obj.get(key)
        .and_then(Value::as_str)
        .ok_or_else(|| CoreError::Validation(format!("missing string field '{key}'")))
}

fn opt_str<'a>(obj: &'a Map<String, Value>, key: &str) -> Option<&'a str> {
    obj.get(key).and_then(Value::as_str)
}

fn opt_bool(obj: &Map<String, Value>, key: &str, default: bool) -> bool {
    obj.get(key).and_then(Value::as_bool).unwrap_or(default)
}

pub fn run_suite5_fixture(fixture: &Value) -> CoreResult<Value> {
    let obj = fixture
        .as_object()
        .ok_or_else(|| CoreError::Validation("fixture must be JSON object".to_string()))?;
    let op = req_str(obj, "op")?;
    let input = obj
        .get("input")
        .and_then(Value::as_object)
        .ok_or_else(|| CoreError::Validation("fixture missing 'input' object".to_string()))?;

    match op {
        "claude_normalize_url" => {
            let raw = req_str(input, "raw")?;
            let provider = req_str(input, "provider")?;
            match normalize_claude_base_url(raw, provider) {
                Ok((normalized, rewritten_from)) => Ok(json!({
                    "ok": true,
                    "normalized": normalized,
                    "rewritten_from": rewritten_from,
                })),
                Err(_) => Ok(json!({ "ok": false })),
            }
        }
        "claude_apply" => run_claude_apply(input),
        "codex_normalize_url" => {
            let raw = req_str(input, "raw")?;
            let provider = req_str(input, "provider")?;
            match normalize_codex_base_url(raw, provider) {
                Ok((normalized, rewritten_from)) => Ok(json!({
                    "ok": true,
                    "normalized": normalized,
                    "rewritten_from": rewritten_from,
                })),
                Err(_) => Ok(json!({ "ok": false })),
            }
        }
        "codex_apply" => run_codex_apply(input),
        "codex_restore" => run_codex_restore(input),
        "hermes_normalize_url" => {
            let raw = req_str(input, "raw")?;
            let provider = req_str(input, "provider")?;
            let api_mode = req_str(input, "api_mode")?;
            match normalize_hermes_base_url(raw, provider, api_mode) {
                Ok((normalized, rewritten_from)) => Ok(json!({
                    "ok": true,
                    "normalized": normalized,
                    "rewritten_from": rewritten_from,
                })),
                Err(_) => Ok(json!({ "ok": false })),
            }
        }
        "hermes_apply" => run_hermes_apply(input),
        "hermes_restore" => run_hermes_restore(input),
        "openclaw_normalize_url" => {
            let raw = req_str(input, "raw")?;
            let provider = req_str(input, "provider")?;
            let api = req_str(input, "api")?;
            match normalize_openclaw_base_url(raw, provider, api) {
                Ok((normalized, rewritten_from)) => Ok(json!({
                    "ok": true,
                    "normalized": normalized,
                    "rewritten_from": rewritten_from,
                })),
                Err(_) => Ok(json!({ "ok": false })),
            }
        }
        "openclaw_apply" => run_openclaw_apply(input),
        "openclaw_restore" => run_openclaw_restore(input),
        "mimo_guards" => run_mimo_guards(input),
        "derive_preset" => run_derive_preset(input),
        other => Err(CoreError::Validation(format!("unknown suite5 op: {other}"))),
    }
}

fn run_claude_apply(input: &Map<String, Value>) -> CoreResult<Value> {
    let tmp = TempWorkDir::new("claude")?;
    let data_dir = tmp.path().join("data");
    let settings_path = tmp.path().join(".claude").join("settings.json");
    let claude_json_path = tmp.path().join(".claude.json");

    if let Some(init_text) = opt_str(input, "initial_settings_text") {
        if let Some(parent) = settings_path.parent() {
            fs::create_dir_all(parent)?;
        }
        fs::write(&settings_path, init_text.as_bytes())?;
    }
    if let Some(init_onb) = opt_str(input, "initial_claude_json_text") {
        fs::write(&claude_json_path, init_onb.as_bytes())?;
    }

    let req_obj = input
        .get("request")
        .and_then(Value::as_object)
        .ok_or_else(|| CoreError::Validation("missing request".to_string()))?;
    let request = ClaudeApplyRequest {
        provider: req_str(req_obj, "provider")?.to_string(),
        base_url: req_str(req_obj, "base_url")?.to_string(),
        model: req_str(req_obj, "model")?.to_string(),
        api_key: req_str(req_obj, "api_key")?.to_string(),
        rewritten_from: opt_str(req_obj, "rewritten_from").map(ToString::to_string),
        base_url_verified: opt_bool(req_obj, "base_url_verified", true),
        auto_mode_model: opt_str(req_obj, "auto_mode_model")
            .unwrap_or("")
            .to_string(),
        auto_mode_model_lightweight: opt_bool(req_obj, "auto_mode_model_lightweight", true),
        subagent_model: opt_str(req_obj, "subagent_model").unwrap_or("").to_string(),
    };

    let now_secs = 1_700_000_100.0;
    let res = match apply_claude_request(&data_dir, &request, &settings_path, now_secs, None) {
        Ok(r) => r,
        Err(_) => return Ok(json!({ "ok": false })),
    };

    let settings_json: Value = serde_json::from_str(&fs::read_to_string(&settings_path)?)?;
    let mut set_keys = res.set_keys;
    let mut added_keys = res.added_keys;
    let mut removed_keys = res.removed_keys;
    set_keys.sort();
    added_keys.sort();
    removed_keys.sort();

    let mut out = json!({
        "ok": true,
        "settings_json": settings_json,
        "set_keys": set_keys,
        "added_keys": added_keys,
        "removed_keys": removed_keys,
        "preserved_env_keys": res.preserved_env_keys,
        "created": res.created,
        "backup_created": res.backup_path.is_some(),
    });

    if opt_bool(input, "mark_onboarding", false) {
        let onb_ok = mark_onboarding_completed(&data_dir, &claude_json_path, now_secs);
        if let Some(m) = out.as_object_mut() {
            m.insert("onboarding_ok".to_string(), Value::Bool(onb_ok));
            if claude_json_path.exists() {
                if let Ok(text) = fs::read_to_string(&claude_json_path) {
                    if let Ok(val) = serde_json::from_str::<Value>(&text) {
                        m.insert("claude_json".to_string(), val);
                    } else {
                        m.insert("claude_json_raw".to_string(), Value::String(text));
                    }
                }
            }
        }
    }

    Ok(out)
}

fn run_codex_apply(input: &Map<String, Value>) -> CoreResult<Value> {
    let tmp = TempWorkDir::new("codex-apply")?;
    let data_dir = tmp.path().join("data");
    let codex_dir = tmp.path().join(".codex");
    fs::create_dir_all(&codex_dir)?;
    let config_path = codex_dir.join("config.toml");
    let auth_path = codex_dir.join("auth.json");

    if let Some(init) = opt_str(input, "initial_toml") {
        fs::write(&config_path, init.as_bytes())?;
    }
    let sentinel = opt_str(input, "auth_json_sentinel");
    if let Some(s) = sentinel {
        fs::write(&auth_path, s.as_bytes())?;
    }

    let req_obj = input
        .get("request")
        .and_then(Value::as_object)
        .ok_or_else(|| CoreError::Validation("missing request".to_string()))?;
    let request = CodexApplyRequest {
        provider: req_str(req_obj, "provider")?.to_string(),
        provider_id: req_str(req_obj, "provider_id")?.to_string(),
        provider_name: req_str(req_obj, "provider_name")?.to_string(),
        base_url: req_str(req_obj, "base_url")?.to_string(),
        model: req_str(req_obj, "model")?.to_string(),
        wire_api: opt_str(req_obj, "wire_api")
            .unwrap_or("responses")
            .to_string(),
        auth_style: opt_str(req_obj, "auth_style")
            .unwrap_or("bearer")
            .to_string(),
        api_key: opt_str(req_obj, "api_key").unwrap_or("").to_string(),
        env_key: opt_str(req_obj, "env_key").unwrap_or("").to_string(),
        reasoning_effort: opt_str(req_obj, "reasoning_effort")
            .unwrap_or("")
            .to_string(),
        rewritten_from: opt_str(req_obj, "rewritten_from").map(ToString::to_string),
        base_url_verified: opt_bool(req_obj, "base_url_verified", true),
    };

    let res = match apply_codex_request(&data_dir, &config_path, &request, 1_700_000_200.0, None) {
        Ok(r) => r,
        Err(_) => return Ok(json!({ "ok": false })),
    };

    let toml_text = fs::read_to_string(&config_path)?;
    let auth_unchanged = match sentinel {
        Some(expected) => fs::read_to_string(&auth_path).ok().as_deref() == Some(expected),
        None => !auth_path.exists(),
    };
    Ok(json!({
        "ok": true,
        "toml_text": toml_text,
        "auth_json_unchanged": auth_unchanged,
        "created": res.created,
        "backup_created": res.backup_path.is_some(),
    }))
}

fn run_codex_restore(input: &Map<String, Value>) -> CoreResult<Value> {
    let tmp = TempWorkDir::new("codex-restore")?;
    let data_dir = tmp.path().join("data");
    let codex_dir = tmp.path().join(".codex");
    fs::create_dir_all(&codex_dir)?;
    let config_path = codex_dir.join("config.toml");
    let auth_path = codex_dir.join("auth.json");

    if let Some(init) = opt_str(input, "initial_toml") {
        fs::write(&config_path, init.as_bytes())?;
    }
    let sentinel = opt_str(input, "auth_json_sentinel");
    if let Some(s) = sentinel {
        fs::write(&auth_path, s.as_bytes())?;
    }

    let res = match restore_codex_openai_default(&data_dir, &config_path, 1_700_000_250.0, None) {
        Ok(r) => r,
        Err(_) => return Ok(json!({ "ok": false })),
    };

    let toml_text = if config_path.exists() {
        fs::read_to_string(&config_path)?
    } else {
        String::new()
    };
    let auth_unchanged = match sentinel {
        Some(expected) => fs::read_to_string(&auth_path).ok().as_deref() == Some(expected),
        None => !auth_path.exists(),
    };
    Ok(json!({
        "ok": true,
        "toml_text": toml_text,
        "auth_json_unchanged": auth_unchanged,
        "restored_default": res.restored_default,
        "model": res.model,
    }))
}

fn run_hermes_apply(input: &Map<String, Value>) -> CoreResult<Value> {
    let tmp = TempWorkDir::new("hermes-apply")?;
    let data_dir = tmp.path().join("data");
    let hermes_dir = tmp.path().join(".hermes");
    fs::create_dir_all(&hermes_dir)?;
    let config_path = hermes_dir.join("config.yaml");
    let env_path = hermes_dir.join(".env");

    if let Some(init) = opt_str(input, "initial_yaml") {
        fs::write(&config_path, init.as_bytes())?;
    }
    let sentinel = opt_str(input, "env_sentinel");
    if let Some(s) = sentinel {
        fs::write(&env_path, s.as_bytes())?;
    }

    let req_obj = input
        .get("request")
        .and_then(Value::as_object)
        .ok_or_else(|| CoreError::Validation("missing request".to_string()))?;
    let request = HermesApplyRequest {
        provider: req_str(req_obj, "provider")?.to_string(),
        slug: req_str(req_obj, "slug")?.to_string(),
        provider_name: req_str(req_obj, "provider_name")?.to_string(),
        base_url: req_str(req_obj, "base_url")?.to_string(),
        model: req_str(req_obj, "model")?.to_string(),
        api_mode: opt_str(req_obj, "api_mode")
            .unwrap_or("chat_completions")
            .to_string(),
        auth_style: opt_str(req_obj, "auth_style")
            .unwrap_or("api_key")
            .to_string(),
        api_key: opt_str(req_obj, "api_key").unwrap_or("").to_string(),
        env_key: opt_str(req_obj, "env_key").unwrap_or("").to_string(),
        reasoning_effort: opt_str(req_obj, "reasoning_effort")
            .unwrap_or("")
            .to_string(),
        rewritten_from: opt_str(req_obj, "rewritten_from").map(ToString::to_string),
        base_url_verified: opt_bool(req_obj, "base_url_verified", true),
    };

    let res = match apply_hermes_config(&data_dir, &config_path, &request, 1_700_000_300.0, None) {
        Ok(r) => r,
        Err(_) => return Ok(json!({ "ok": false })),
    };

    let yaml_text = fs::read_to_string(&config_path)?;
    let parsed_config = Value::Object(read_hermes_config(&yaml_text));
    let env_unchanged = match sentinel {
        Some(expected) => fs::read_to_string(&env_path).ok().as_deref() == Some(expected),
        None => !env_path.exists(),
    };
    Ok(json!({
        "ok": true,
        "yaml_text": yaml_text,
        "parsed_config": parsed_config,
        "env_unchanged": env_unchanged,
        "created": res.created,
        "backup_created": res.backup_path.is_some(),
    }))
}

fn run_hermes_restore(input: &Map<String, Value>) -> CoreResult<Value> {
    let tmp = TempWorkDir::new("hermes-restore")?;
    let data_dir = tmp.path().join("data");
    let hermes_dir = tmp.path().join(".hermes");
    fs::create_dir_all(&hermes_dir)?;
    let config_path = hermes_dir.join("config.yaml");
    let env_path = hermes_dir.join(".env");

    if let Some(init) = opt_str(input, "initial_yaml") {
        fs::write(&config_path, init.as_bytes())?;
    }
    let sentinel = opt_str(input, "env_sentinel");
    if let Some(s) = sentinel {
        fs::write(&env_path, s.as_bytes())?;
    }

    let res = match restore_hermes_default(&data_dir, &config_path, 1_700_000_350.0, None) {
        Ok(r) => r,
        Err(_) => return Ok(json!({ "ok": false })),
    };

    let yaml_text = if config_path.exists() {
        fs::read_to_string(&config_path)?
    } else {
        String::new()
    };
    let env_unchanged = match sentinel {
        Some(expected) => fs::read_to_string(&env_path).ok().as_deref() == Some(expected),
        None => !env_path.exists(),
    };
    Ok(json!({
        "ok": true,
        "yaml_text": yaml_text,
        "env_unchanged": env_unchanged,
        "restored_default": res.restored_default,
    }))
}

fn build_openclaw_paths(root: &Path) -> OpenClawPaths {
    let state_dir = root.join(".openclaw");
    let agent_dir = state_dir.join("agents").join("main").join("agent");
    OpenClawPaths {
        config_path: state_dir.join("openclaw.json"),
        auth_profiles_path: agent_dir.join("auth-profiles.json"),
        models_path: agent_dir.join("models.json"),
        state_dir,
        agent_id: "main".to_string(),
    }
}

fn seed_json_file(path: &Path, val: Option<&Value>) -> CoreResult<()> {
    if let Some(v) = val.filter(|v| !v.is_null()) {
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent)?;
        }
        let text = if let Some(raw) = v.as_str() {
            raw.to_string()
        } else {
            format!("{}\n", serde_json::to_string_pretty(v)?)
        };
        fs::write(path, text.as_bytes())?;
    }
    Ok(())
}

fn read_opt_json(path: &Path) -> CoreResult<Value> {
    if !path.exists() {
        return Ok(Value::Null);
    }
    let text = fs::read_to_string(path)?;
    Ok(serde_json::from_str(&text)?)
}

fn run_openclaw_apply(input: &Map<String, Value>) -> CoreResult<Value> {
    let tmp = TempWorkDir::new("openclaw-apply")?;
    let data_dir = tmp.path().join("data");
    let paths = build_openclaw_paths(tmp.path());
    seed_json_file(&paths.config_path, input.get("initial_config"))?;
    seed_json_file(&paths.auth_profiles_path, input.get("initial_auth"))?;
    seed_json_file(&paths.models_path, input.get("initial_models"))?;

    let req_obj = input
        .get("request")
        .and_then(Value::as_object)
        .ok_or_else(|| CoreError::Validation("missing request".to_string()))?;
    let request = OpenClawApplyRequest {
        provider: req_str(req_obj, "provider")?.to_string(),
        provider_id: req_str(req_obj, "provider_id")?.to_string(),
        provider_name: req_str(req_obj, "provider_name")?.to_string(),
        base_url: req_str(req_obj, "base_url")?.to_string(),
        model: req_str(req_obj, "model")?.to_string(),
        api: opt_str(req_obj, "api")
            .unwrap_or("openai-completions")
            .to_string(),
        auth_style: opt_str(req_obj, "auth_style")
            .unwrap_or("api_key")
            .to_string(),
        api_key: opt_str(req_obj, "api_key").unwrap_or("").to_string(),
        env_key: opt_str(req_obj, "env_key").unwrap_or("").to_string(),
        agent_id: opt_str(req_obj, "agent_id").unwrap_or("main").to_string(),
        rewritten_from: opt_str(req_obj, "rewritten_from").map(ToString::to_string),
        base_url_verified: opt_bool(req_obj, "base_url_verified", true),
    };

    let res = match apply_openclaw_config(&data_dir, &paths, &request, 1_700_000_400.0, None) {
        Ok(r) => r,
        Err(_) => return Ok(json!({ "ok": false })),
    };

    Ok(json!({
        "ok": true,
        "config_json": read_opt_json(&paths.config_path)?,
        "auth_json": read_opt_json(&paths.auth_profiles_path)?,
        "models_json": read_opt_json(&paths.models_path)?,
        "models_json_synced": res.models_json_synced,
        "created": res.created,
        "backup_count": res.backup_paths.len(),
    }))
}

fn run_openclaw_restore(input: &Map<String, Value>) -> CoreResult<Value> {
    let tmp = TempWorkDir::new("openclaw-restore")?;
    let data_dir = tmp.path().join("data");
    let paths = build_openclaw_paths(tmp.path());
    seed_json_file(&paths.config_path, input.get("initial_config"))?;
    seed_json_file(&paths.auth_profiles_path, input.get("initial_auth"))?;
    seed_json_file(&paths.models_path, input.get("initial_models"))?;

    let res = match restore_openclaw_default(&data_dir, &paths, 1_700_000_450.0, None) {
        Ok(r) => r,
        Err(_) => return Ok(json!({ "ok": false })),
    };

    Ok(json!({
        "ok": true,
        "config_json": read_opt_json(&paths.config_path)?,
        "auth_json": read_opt_json(&paths.auth_profiles_path)?,
        "models_json": read_opt_json(&paths.models_path)?,
        "models_json_synced": res.models_json_synced,
        "restored_default": res.restored_default,
    }))
}

fn run_mimo_guards(input: &Map<String, Value>) -> CoreResult<Value> {
    let url_results: Vec<bool> = input
        .get("urls")
        .and_then(Value::as_array)
        .map(|arr| {
            arr.iter()
                .map(|v| is_mimo_official_token_plan_url(v.as_str().unwrap_or("")))
                .collect()
        })
        .unwrap_or_default();
    let key_results: Vec<bool> = input
        .get("keys")
        .and_then(Value::as_array)
        .map(|arr| {
            arr.iter()
                .map(|v| is_reusable_mimo_monitor_key(v.as_str()))
                .collect()
        })
        .unwrap_or_default();
    Ok(json!({
        "url_results": url_results,
        "key_results": key_results,
    }))
}

fn run_derive_preset(input: &Map<String, Value>) -> CoreResult<Value> {
    let target_id = req_str(input, "target_id")?;
    let opt_val = input
        .get("option")
        .ok_or_else(|| CoreError::Validation("missing option".to_string()))?;
    let option: HookupSourceOption = serde_json::from_value(opt_val.clone())?;
    let api_mode = opt_str(input, "api_mode").unwrap_or("");
    let proxy_running = opt_bool(input, "proxy_running", false);
    let proxy_port = input
        .get("proxy_port")
        .and_then(Value::as_u64)
        .and_then(|p| u16::try_from(p).ok());
    let proxy_token = opt_str(input, "proxy_token").unwrap_or("");
    let has_existing_key = opt_bool(input, "has_existing_key", false);

    match derive_hookup_preset(
        target_id,
        &option,
        api_mode,
        proxy_running,
        proxy_port,
        proxy_token,
        has_existing_key,
    ) {
        Ok(preset) => Ok(json!({
            "ok": true,
            "preset": preset,
        })),
        Err(_) => Ok(json!({ "ok": false })),
    }
}
