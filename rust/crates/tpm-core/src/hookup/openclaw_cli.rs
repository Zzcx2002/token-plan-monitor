#![forbid(unsafe_code)]

//! Pure-JSON three-file configuration merger for OpenClaw (`openclaw.json`,
//! `auth-profiles.json`, and conditional `models.json`) with reverse-order atomic
//! rollback (parity with `src/token_plan_monitor/core/openclaw_cli.py`).
//!
//! Security invariant: NEVER modifies OAuth profiles or unrelated providers.

use std::path::{Path, PathBuf};

use serde_json::{json, Map, Value};

use crate::error::{CoreError, CoreResult};
use crate::hookup::hermes_cli::normalize_hermes_base_url;
pub use crate::hookup::openclaw_io::{apply_openclaw_config, restore_openclaw_default};
use crate::hookup::url_util::{is_valid_env_key, parse_validated_base_url};
use crate::providers::{PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO};

pub const OPENCLAW_CUSTOM_PROVIDER_ID: &str = "tpm-custom";
pub const OPENCLAW_MANAGED_PREFIX: &str = "tpm-";
pub const VALID_OPENCLAW_APIS: &[&str] = &[
    "openai-completions",
    "openai-responses",
    "anthropic-messages",
];
pub const VALID_OPENCLAW_AUTH_STYLES: &[&str] = &["api_key", "env_key"];

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OpenClawPaths {
    pub config_path: PathBuf,
    pub auth_profiles_path: PathBuf,
    pub models_path: PathBuf,
    pub state_dir: PathBuf,
    pub agent_id: String,
}

#[derive(Clone, PartialEq, Eq)]
pub struct OpenClawApplyRequest {
    pub provider: String,
    pub provider_id: String,
    pub provider_name: String,
    pub base_url: String,
    pub model: String,
    pub api: String,
    pub auth_style: String,
    pub api_key: String,
    pub env_key: String,
    pub agent_id: String,
    pub rewritten_from: Option<String>,
    pub base_url_verified: bool,
}

impl std::fmt::Debug for OpenClawApplyRequest {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("OpenClawApplyRequest")
            .field("provider", &self.provider)
            .field("provider_id", &self.provider_id)
            .field("base_url", &self.base_url)
            .field("model", &self.model)
            .field("api", &self.api)
            .field("auth_style", &self.auth_style)
            .field("api_key", &"<redacted>")
            .finish()
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OpenClawApplyResult {
    pub paths: OpenClawPaths,
    pub backup_paths: Vec<PathBuf>,
    pub provider_id: String,
    pub model: String,
    pub api: String,
    pub auth_style: String,
    pub created: bool,
    pub written_digest: String,
    pub models_json_synced: bool,
    pub restored_default: bool,
}

pub fn openclaw_provider_id(provider: &str) -> &'static str {
    match provider {
        PROVIDER_VOLCENGINE => "tpm-volcengine",
        PROVIDER_BAILIAN => "tpm-bailian",
        PROVIDER_XIAOMI_MIMO => "tpm-mimo",
        _ => OPENCLAW_CUSTOM_PROVIDER_ID,
    }
}

pub fn normalize_openclaw_base_url(
    raw: &str,
    provider: &str,
    api: &str,
) -> CoreResult<(String, Option<String>)> {
    let mode = if api == "anthropic-messages" {
        "anthropic_messages"
    } else {
        "chat_completions"
    };
    normalize_hermes_base_url(raw, provider, mode)
}

fn is_valid_id(s: &str, allow_dot: bool) -> bool {
    !s.is_empty()
        && s.len() <= 64
        && s.bytes().all(|b| {
            b.is_ascii_alphanumeric() || b == b'_' || b == b'-' || (allow_dot && b == b'.')
        })
}

fn expand_tilde(raw: &str, home: &Path) -> PathBuf {
    if raw == "~" {
        home.to_path_buf()
    } else if let Some(rest) = raw.strip_prefix("~/").or_else(|| raw.strip_prefix("~\\")) {
        home.join(rest)
    } else {
        PathBuf::from(raw)
    }
}

pub fn resolve_openclaw_paths(
    state_dir_env: Option<&str>,
    home_env: Option<&str>,
    config_path_env: Option<&str>,
    home: &Path,
    agent_id: &str,
) -> CoreResult<OpenClawPaths> {
    let clean_agent = if agent_id.trim().is_empty() {
        "main"
    } else {
        agent_id.trim()
    };
    if !is_valid_id(clean_agent, false) {
        return Err(CoreError::Validation(format!(
            "无效的 OpenClaw agent_id：{agent_id}"
        )));
    }
    let state_raw = state_dir_env
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .or_else(|| home_env.map(str::trim).filter(|s| !s.is_empty()));
    let state_dir = state_raw
        .map(|s| expand_tilde(s, home))
        .unwrap_or_else(|| home.join(".openclaw"));
    let config_path = config_path_env
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(|s| expand_tilde(s, home))
        .unwrap_or_else(|| state_dir.join("openclaw.json"));
    let agent_dir = state_dir.join("agents").join(clean_agent).join("agent");
    Ok(OpenClawPaths {
        config_path,
        auth_profiles_path: agent_dir.join("auth-profiles.json"),
        models_path: agent_dir.join("models.json"),
        state_dir,
        agent_id: clean_agent.to_string(),
    })
}

fn validate_request(req: &OpenClawApplyRequest) -> CoreResult<()> {
    if !is_valid_id(&req.provider_id, true) {
        return Err(CoreError::Validation(format!(
            "无效的 OpenClaw Provider ID：{}",
            req.provider_id
        )));
    }
    if !VALID_OPENCLAW_APIS.contains(&req.api.as_str()) {
        return Err(CoreError::Validation(format!(
            "不支持的 OpenClaw api 协议：{}",
            req.api
        )));
    }
    if !VALID_OPENCLAW_AUTH_STYLES.contains(&req.auth_style.as_str()) {
        return Err(CoreError::Validation(format!(
            "不支持的 OpenClaw 认证方式：{}",
            req.auth_style
        )));
    }
    if req.model.trim().is_empty()
        || req
            .model
            .chars()
            .any(|c| (c as u32) < 32 || (c as u32) == 127)
    {
        return Err(CoreError::Validation("模型 ID 无效".to_string()));
    }
    parse_validated_base_url(&req.base_url)?;
    if req.auth_style == "api_key" {
        if req.api_key.trim().is_empty()
            || req
                .api_key
                .chars()
                .any(|c| (c as u32) < 32 || (c as u32) == 127)
        {
            return Err(CoreError::Validation(
                "API Key 无效或包含控制字符".to_string(),
            ));
        }
    } else if !is_valid_env_key(req.env_key.trim()) {
        return Err(CoreError::Validation("环境变量名格式无效".to_string()));
    }
    Ok(())
}

fn ensure_dict<'a>(
    parent: &'a mut Map<String, Value>,
    key: &str,
    label: &str,
) -> CoreResult<&'a mut Map<String, Value>> {
    let entry = parent
        .entry(key.to_string())
        .or_insert_with(|| Value::Object(Map::new()));
    entry
        .as_object_mut()
        .ok_or_else(|| CoreError::Validation(format!("{label} 字段必须是 JSON 对象")))
}

fn upsert_model_list(existing: Option<&Value>, model_id: &str) -> Vec<Value> {
    let mut items = Vec::new();
    let mut found = false;
    if let Some(Value::Array(arr)) = existing {
        for entry in arr {
            if let Some(obj) = entry.as_object() {
                let mut cloned = obj.clone();
                if cloned.get("id").and_then(Value::as_str) == Some(model_id) {
                    cloned
                        .entry("name".to_string())
                        .or_insert_with(|| Value::String(model_id.to_string()));
                    found = true;
                }
                items.push(Value::Object(cloned));
            }
        }
    }
    if !found {
        items.push(json!({"id": model_id, "name": model_id}));
    }
    items
}

pub type OpenClawPatchPlan = (
    Map<String, Value>,
    Option<Map<String, Value>>,
    Option<Map<String, Value>>,
);

/// Compute patched `(openclaw.json, Option<auth-profiles.json>, Option<models.json>)`.
pub fn plan_openclaw_patch(
    config_doc: &Map<String, Value>,
    auth_doc: Option<&Map<String, Value>>,
    models_doc: Option<&Map<String, Value>>,
    request: &OpenClawApplyRequest,
) -> CoreResult<OpenClawPatchPlan> {
    validate_request(request)?;
    let pid = &request.provider_id;
    let profile_key = format!("{pid}:default");
    let model_ref = format!("{pid}/{}", request.model);

    let mut cfg = config_doc.clone();
    let models_sec = ensure_dict(&mut cfg, "models", "openclaw.json models")?;
    let has_mode = models_sec
        .get("mode")
        .and_then(Value::as_str)
        .is_some_and(|s| !s.trim().is_empty());
    if !has_mode {
        models_sec.insert("mode".to_string(), Value::String("merge".to_string()));
    }
    let providers_sec = ensure_dict(models_sec, "providers", "models.providers")?;
    let prov_entry = ensure_dict(providers_sec, pid, &format!("models.providers.{pid}"))?;
    prov_entry.insert(
        "baseUrl".to_string(),
        Value::String(request.base_url.clone()),
    );
    prov_entry.insert("api".to_string(), Value::String(request.api.clone()));
    prov_entry.insert("auth".to_string(), Value::String("api-key".to_string()));
    let api_key_val = if request.auth_style == "api_key" {
        Value::String(request.api_key.clone())
    } else {
        json!({
            "source": "env",
            "provider": "default",
            "id": request.env_key.trim(),
        })
    };
    prov_entry.insert("apiKey".to_string(), api_key_val);
    let updated_models = upsert_model_list(prov_entry.get("models"), &request.model);
    prov_entry.insert("models".to_string(), Value::Array(updated_models));

    let agents_sec = ensure_dict(&mut cfg, "agents", "agents")?;
    let defaults = ensure_dict(agents_sec, "defaults", "agents.defaults")?;
    if let Some(model_obj) = defaults.get_mut("model").and_then(Value::as_object_mut) {
        model_obj.insert("primary".to_string(), Value::String(model_ref.clone()));
    } else {
        defaults.insert("model".to_string(), json!({"primary": model_ref}));
    }
    let defaults_models = ensure_dict(defaults, "models", "agents.defaults.models")?;
    if !defaults_models
        .get(&model_ref)
        .is_some_and(Value::is_object)
    {
        defaults_models.insert(model_ref, Value::Object(Map::new()));
    }

    if request.auth_style == "api_key" {
        let auth_sec = ensure_dict(&mut cfg, "auth", "auth")?;
        let profiles = ensure_dict(auth_sec, "profiles", "auth.profiles")?;
        profiles.insert(
            profile_key.clone(),
            json!({"provider": pid, "mode": "api_key"}),
        );
    } else if let Some(profiles) = cfg
        .get_mut("auth")
        .and_then(Value::as_object_mut)
        .and_then(|a| a.get_mut("profiles"))
        .and_then(Value::as_object_mut)
    {
        profiles.remove(&profile_key);
    }

    let next_auth = if request.auth_style == "api_key" {
        let mut na = match auth_doc {
            Some(existing) => existing.clone(),
            None => {
                let mut m = Map::new();
                m.insert("version".to_string(), serde_json::Value::from(1));
                m.insert("profiles".to_string(), Value::Object(Map::new()));
                m
            }
        };
        na.entry("version".to_string())
            .or_insert_with(|| serde_json::Value::from(1));
        let profiles = ensure_dict(&mut na, "profiles", "auth-profiles.json profiles")?;
        profiles.insert(
            profile_key.clone(),
            json!({
                "type": "api_key",
                "provider": pid,
                "key": request.api_key,
            }),
        );
        Some(na)
    } else if let Some(existing) = auth_doc {
        if existing
            .get("profiles")
            .and_then(Value::as_object)
            .is_some_and(|p| p.contains_key(&profile_key))
        {
            let mut na = existing.clone();
            if let Some(p) = na.get_mut("profiles").and_then(Value::as_object_mut) {
                p.remove(&profile_key);
            }
            Some(na)
        } else {
            None
        }
    } else {
        None
    };

    let next_models = if let Some(existing) = models_doc {
        if existing
            .get("providers")
            .and_then(Value::as_object)
            .is_some_and(|p| p.contains_key(pid))
        {
            let mut nm = existing.clone();
            let provs = ensure_dict(&mut nm, "providers", "models.json providers")?;
            let me = ensure_dict(provs, pid, &format!("models.json providers.{pid}"))?;
            me.insert(
                "baseUrl".to_string(),
                Value::String(request.base_url.clone()),
            );
            me.insert("api".to_string(), Value::String(request.api.clone()));
            let mlist = upsert_model_list(me.get("models"), &request.model);
            me.insert("models".to_string(), Value::Array(mlist));
            if request.auth_style == "api_key" {
                me.insert("apiKey".to_string(), Value::String(request.api_key.clone()));
            } else {
                me.remove("apiKey");
            }
            Some(nm)
        } else {
            None
        }
    } else {
        None
    };

    Ok((cfg, next_auth, next_models))
}

fn is_managed_ref(val: Option<&Value>) -> bool {
    val.and_then(Value::as_str)
        .is_some_and(|s| s.starts_with(OPENCLAW_MANAGED_PREFIX) && s.contains('/'))
}

type JsonMap = Map<String, Value>;
pub type OpenClawRestorePlan = (Option<JsonMap>, Option<JsonMap>, Option<JsonMap>);

/// Compute restored documents removing all `tpm-*` managed entries while leaving OAuth intact.
pub fn plan_openclaw_restore(
    cfg: Option<&JsonMap>,
    auth: Option<&JsonMap>,
    models: Option<&JsonMap>,
) -> OpenClawRestorePlan {
    let next_cfg = cfg.and_then(|orig| {
        let mut c = orig.clone();
        if let Some(provs) = c
            .get_mut("models")
            .and_then(Value::as_object_mut)
            .and_then(|m| m.get_mut("providers"))
            .and_then(Value::as_object_mut)
        {
            provs.retain(|k, _| !k.starts_with(OPENCLAW_MANAGED_PREFIX));
        }
        if let Some(profiles) = c
            .get_mut("auth")
            .and_then(Value::as_object_mut)
            .and_then(|a| a.get_mut("profiles"))
            .and_then(Value::as_object_mut)
        {
            profiles.retain(|k, _| !k.starts_with(OPENCLAW_MANAGED_PREFIX));
        }
        if let Some(defaults) = c
            .get_mut("agents")
            .and_then(Value::as_object_mut)
            .and_then(|a| a.get_mut("defaults"))
            .and_then(Value::as_object_mut)
        {
            if let Some(dm) = defaults.get_mut("models").and_then(Value::as_object_mut) {
                dm.retain(|k, _| !(k.starts_with(OPENCLAW_MANAGED_PREFIX) && k.contains('/')));
            }
            if let Some(mc) = defaults.get_mut("model").and_then(Value::as_object_mut) {
                if is_managed_ref(mc.get("primary")) {
                    let fb = mc
                        .get("fallbacks")
                        .and_then(Value::as_array)
                        .and_then(|arr| {
                            arr.iter().find_map(|item| {
                                let s = item.as_str()?;
                                if !(s.starts_with(OPENCLAW_MANAGED_PREFIX) && s.contains('/')) {
                                    Some(s.to_string())
                                } else {
                                    None
                                }
                            })
                        })
                        .filter(|s| !s.is_empty());
                    if let Some(fallback) = fb {
                        mc.insert("primary".to_string(), Value::String(fallback));
                    } else {
                        mc.remove("primary");
                    }
                }
            }
        }
        if &c != orig {
            Some(c)
        } else {
            None
        }
    });

    let strip_managed_key = |doc: Option<&Map<String, Value>>, key: &str| {
        doc.and_then(|orig| {
            let has_managed = orig
                .get(key)
                .and_then(Value::as_object)
                .is_some_and(|m| m.keys().any(|k| k.starts_with(OPENCLAW_MANAGED_PREFIX)));
            if !has_managed {
                return None;
            }
            let mut cloned = orig.clone();
            if let Some(m) = cloned.get_mut(key).and_then(Value::as_object_mut) {
                m.retain(|k, _| !k.starts_with(OPENCLAW_MANAGED_PREFIX));
            }
            Some(cloned)
        })
    };

    let next_auth = strip_managed_key(auth, "profiles");
    let next_models = strip_managed_key(models, "providers");
    (next_cfg, next_auth, next_models)
}
