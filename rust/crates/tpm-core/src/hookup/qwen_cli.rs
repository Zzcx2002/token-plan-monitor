#![forbid(unsafe_code)]

//! JSON/JSONC configuration writer for Qwen Code (`QwenLM/qwen-code` v0.33.1).
//! Target: `%USERPROFILE%\.qwen\settings.json` (`QWEN_HOME` override, `$version: 4`).

use std::collections::HashSet;
use std::fmt;
use std::path::{Path, PathBuf};
use std::time::Duration;

use serde_json::{json, Map, Value};

use crate::atomic_io::{
    atomic_write_bytes, backup_file, with_external_config_lock, BACKUP_KEEP_COUNT,
};
use crate::error::{CoreError, CoreResult};
use crate::hookup::catalog_parse::is_valid_model_id;
use crate::hookup::claude_code::{encode_pretty_json, strip_jsonc};
use crate::hookup::hermes_cli::normalize_hermes_base_url;
use crate::hookup::url_util::{
    expand_tilde, is_valid_env_key, read_hookup_utf8_cas, require_verified_base_url,
    validate_hookup_api_key, validate_hookup_file_path, validate_managed_provider_id,
};
use crate::providers::signing::sha256_hex;
use crate::providers::{PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO};

pub const QWEN_SETTINGS_VERSION: u64 = 4;
pub const QWEN_MANAGED_PREFIX: &str = "tpm-";
pub const QWEN_CUSTOM_PROVIDER_ID: &str = "tpm-custom";
pub const QWEN_MANAGED_DESC_PREFIX: &str = "TokenPlanMonitor (tpm-";
pub const QWEN_MANAGED_ENV_PREFIX: &str = "TPM_";
pub const VALID_QWEN_API_MODES: &[&str] = &[
    "openai-completions",
    "openai-responses",
    "anthropic-messages",
];
pub const VALID_QWEN_AUTH_STYLES: &[&str] = &["api_key", "env_key"];
const LABEL: &str = "Qwen Code settings.json";

#[derive(Clone, PartialEq, Eq)]
pub struct QwenApplyRequest {
    pub provider: String,
    pub provider_id: String,
    pub provider_name: String,
    pub base_url: String,
    pub model: String,
    pub api_mode: String,
    pub auth_style: String,
    pub api_key: String,
    pub env_key: String,
    pub base_url_verified: bool,
}

impl fmt::Debug for QwenApplyRequest {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("QwenApplyRequest")
            .field("provider", &self.provider)
            .field("provider_id", &self.provider_id)
            .field("model", &self.model)
            .field("api_mode", &self.api_mode)
            .field("auth_style", &self.auth_style)
            .field("api_key", &"<redacted>")
            .finish()
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct QwenApplyResult {
    pub config_path: PathBuf,
    pub backup_path: Option<PathBuf>,
    pub provider_id: String,
    pub model: String,
    pub api_mode: String,
    pub auth_style: String,
    pub created: bool,
    pub written_digest: String,
    pub restored_default: bool,
}

fn err_v(msg: impl Into<String>) -> CoreError {
    CoreError::Validation(msg.into())
}

pub fn qwen_provider_id(provider: &str) -> &'static str {
    match provider {
        PROVIDER_VOLCENGINE => "tpm-volcengine",
        PROVIDER_BAILIAN => "tpm-bailian",
        PROVIDER_XIAOMI_MIMO => "tpm-mimo",
        _ => QWEN_CUSTOM_PROVIDER_ID,
    }
}

pub fn qwen_managed_env_key(provider_id: &str) -> String {
    let body = provider_id
        .trim()
        .strip_prefix(QWEN_MANAGED_PREFIX)
        .unwrap_or(provider_id.trim());
    let slug: String = body
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() {
                c.to_ascii_uppercase()
            } else {
                '_'
            }
        })
        .collect();
    format!("{QWEN_MANAGED_ENV_PREFIX}{slug}_API_KEY")
}

/// Precedence: `QWEN_HOME` (`~` expansion) > `<home>/.qwen`, file `settings.json`.
pub fn resolve_qwen_config_path(qwen_home: Option<&str>, home: &Path) -> PathBuf {
    let raw = qwen_home.map(str::trim).unwrap_or("");
    let dir = if raw.is_empty() {
        home.join(".qwen")
    } else {
        expand_tilde(raw, home)
    };
    dir.join("settings.json")
}

pub fn normalize_qwen_base_url(
    raw: &str,
    provider: &str,
    api_mode: &str,
) -> CoreResult<(String, Option<String>)> {
    let m = if api_mode.trim().eq_ignore_ascii_case("anthropic-messages") {
        "anthropic_messages"
    } else {
        "chat_completions"
    };
    normalize_hermes_base_url(raw, provider, m)
}

type ValidQwen = (&'static str, &'static str, String, String, String);

fn validate_req(req: &QwenApplyRequest) -> CoreResult<ValidQwen> {
    validate_managed_provider_id(req.provider_id.trim(), QWEN_MANAGED_PREFIX, "Qwen Code")?;
    let mode = match req.api_mode.trim().to_ascii_lowercase().as_str() {
        "" | "openai-completions" => "openai-completions",
        "openai-responses" => "openai-responses",
        "anthropic-messages" => "anthropic-messages",
        o => return Err(err_v(format!("不支持的 Qwen Code 协议模式：{o}"))),
    };
    let auth = match req.auth_style.trim().to_ascii_lowercase().as_str() {
        "" | "api_key" => "api_key",
        "env_key" => "env_key",
        o => return Err(err_v(format!("不支持的 Qwen Code 认证方式：{o}"))),
    };
    let model = req.model.trim();
    if model.is_empty() || !is_valid_model_id(model) {
        return Err(err_v("模型 ID 不能为空且只能包含合法字符"));
    }
    let (url, _) = normalize_qwen_base_url(&req.base_url, &req.provider, mode)?;
    require_verified_base_url(&url, req.base_url_verified, "Qwen Code")?;
    let cred = if auth == "env_key" {
        let ek = req.env_key.trim();
        if !is_valid_env_key(ek) {
            return Err(err_v("环境变量名格式无效"));
        }
        ek.to_string()
    } else {
        validate_hookup_api_key(&req.api_key)?
    };
    Ok((mode, auth, url, cred, model.to_string()))
}

pub fn parse_qwen_document(text: &str) -> CoreResult<(Map<String, Value>, bool)> {
    let stripped = strip_jsonc(text)?;
    let had_comments = stripped != text;
    let Value::Object(doc) = serde_json::from_str::<Value>(&stripped)
        .map_err(|_| err_v("Qwen Code settings.json 不是有效的 JSON 对象"))?
    else {
        return Err(err_v("Qwen Code settings.json 顶层必须是 JSON 对象"));
    };
    if let Some(mp) = doc.get("modelProviders") {
        let obj = mp
            .as_object()
            .ok_or_else(|| err_v("Qwen Code modelProviders 必须是 JSON 对象"))?;
        for b in ["openai", "anthropic"] {
            if obj.get(b).is_some_and(|v| !v.is_array()) {
                return Err(err_v(format!("Qwen Code modelProviders.{b} 必须是数组")));
            }
        }
    }
    Ok((doc, had_comments))
}

pub fn inspect_qwen_document(text: &str) -> CoreResult<(Option<String>, Option<String>)> {
    let (doc, _) = parse_qwen_document(text)?;
    let model = doc
        .get("model")
        .and_then(|m| m.get("name")?.as_str())
        .map(ToString::to_string);
    let sel = doc
        .get("security")
        .and_then(|s| s.get("auth")?.get("selectedType")?.as_str());
    let buckets: &[&str] = if sel == Some("anthropic") {
        &["anthropic", "openai"]
    } else {
        &["openai", "anthropic"]
    };
    let url = model.as_deref().and_then(|m| {
        let mp = doc.get("modelProviders")?.as_object()?;
        buckets.iter().find_map(|b| {
            mp.get(*b)?
                .as_array()?
                .iter()
                .find(|e| e.get("id").and_then(Value::as_str) == Some(m))?
                .get("baseUrl")?
                .as_str()
                .map(ToString::to_string)
        })
    });
    Ok((model, url))
}

fn is_tpm_entry(val: &Value) -> bool {
    let d = val.get("description").and_then(Value::as_str).unwrap_or("");
    let e = val.get("envKey").and_then(Value::as_str).unwrap_or("");
    d.starts_with(QWEN_MANAGED_DESC_PREFIX)
        || matches!(
            e,
            "TPM_VOLCENGINE_API_KEY"
                | "TPM_BAILIAN_API_KEY"
                | "TPM_MIMO_API_KEY"
                | "TPM_CUSTOM_API_KEY"
        )
}

fn ensure_obj<'a>(
    p: &'a mut Map<String, Value>,
    k: &str,
) -> CoreResult<&'a mut Map<String, Value>> {
    p.entry(k.to_string())
        .or_insert_with(|| Value::Object(Map::new()))
        .as_object_mut()
        .ok_or_else(|| err_v(format!("Qwen Code {k} 必须是 JSON 对象")))
}

fn ensure_arr<'a>(p: &'a mut Map<String, Value>, k: &str) -> CoreResult<&'a mut Vec<Value>> {
    p.entry(k.to_string())
        .or_insert_with(|| Value::Array(Vec::new()))
        .as_array_mut()
        .ok_or_else(|| err_v(format!("Qwen Code {k} 必须是数组")))
}

pub fn plan_qwen_patch(
    cur: Option<&Map<String, Value>>,
    req: &QwenApplyRequest,
) -> CoreResult<Map<String, Value>> {
    let (mode, auth, url, cred, model) = validate_req(req)?;
    let pid = req.provider_id.trim();
    let disp = if req.provider_name.trim().is_empty() {
        pid
    } else {
        req.provider_name.trim()
    };
    let desc = format!("TokenPlanMonitor ({pid})");
    let (bucket, sel_type, wire) = match mode {
        "anthropic-messages" => ("anthropic", "anthropic", None),
        "openai-responses" => ("openai", "openai", Some("responses")),
        _ => ("openai", "openai", Some("chat-completions")),
    };
    let env_key = if auth == "env_key" {
        cred.clone()
    } else {
        qwen_managed_env_key(pid)
    };
    let mut doc = cur.cloned().unwrap_or_default();
    doc.entry("$version".to_string())
        .or_insert_with(|| json!(QWEN_SETTINGS_VERSION));
    let mut entry = Map::new();
    entry.insert("id".into(), json!(model));
    entry.insert("name".into(), json!(format!("{model} ({disp})")));
    entry.insert("description".into(), json!(desc));
    entry.insert("baseUrl".into(), json!(url));
    if let Some(wa) = wire {
        entry.insert("wireApi".into(), json!(wa));
    }
    entry.insert("envKey".into(), json!(env_key));
    let arr = ensure_arr(ensure_obj(&mut doc, "modelProviders")?, bucket)?;
    let hit = arr.iter().position(|e| {
        e.get("id").and_then(Value::as_str) == Some(model.as_str())
            && (e.get("description").and_then(Value::as_str) == Some(desc.as_str())
                || (is_tpm_entry(e)
                    && e.get("baseUrl").and_then(Value::as_str) == Some(url.as_str())))
    });
    if let Some(i) = hit {
        arr[i] = Value::Object(entry);
    } else {
        arr.push(Value::Object(entry));
    }
    if auth == "api_key" {
        ensure_obj(&mut doc, "env")?.insert(env_key, json!(cred));
    }
    ensure_obj(ensure_obj(&mut doc, "security")?, "auth")?
        .insert("selectedType".into(), json!(sel_type));
    ensure_obj(&mut doc, "model")?.insert("name".into(), json!(model));
    Ok(doc)
}

pub fn plan_qwen_restore(doc: &Map<String, Value>) -> CoreResult<(Map<String, Value>, bool)> {
    let mut next = doc.clone();
    let (mut removed, mut managed_env_keys, mut removed_in_bucket, mut rem) = (
        HashSet::new(),
        HashSet::new(),
        [false, false],
        [false, false],
    );
    if let Some(mp) = next
        .get_mut("modelProviders")
        .and_then(Value::as_object_mut)
    {
        for (i, b) in ["openai", "anthropic"].iter().enumerate() {
            if let Some(arr) = mp.get_mut(*b).and_then(Value::as_array_mut) {
                let before = arr.len();
                arr.retain(|e| {
                    if is_tpm_entry(e) {
                        if let Some(id) = e.get("id").and_then(Value::as_str) {
                            removed.insert(id.to_string());
                        }
                        if let Some(ek) = e.get("envKey").and_then(Value::as_str) {
                            if ek.starts_with(QWEN_MANAGED_ENV_PREFIX) {
                                managed_env_keys.insert(ek.to_string());
                            }
                        }
                        false
                    } else {
                        true
                    }
                });
                removed_in_bucket[i] = arr.len() != before;
                rem[i] = !arr.is_empty();
            }
        }
    }
    if let Some(env) = next.get_mut("env").and_then(Value::as_object_mut) {
        env.retain(|k, _| !managed_env_keys.contains(k));
    }
    if next
        .get("model")
        .and_then(|m| m.get("name")?.as_str())
        .is_some_and(|n| removed.contains(n))
    {
        if let Some(m) = next.get_mut("model").and_then(Value::as_object_mut) {
            m.remove("name");
        }
    }
    if let Some(auth) = next
        .get_mut("security")
        .and_then(|s| s.get_mut("auth")?.as_object_mut())
    {
        if matches!(
            (
                auth.get("selectedType").and_then(Value::as_str),
                removed_in_bucket,
                rem
            ),
            (Some("openai"), [true, _], [false, _]) | (Some("anthropic"), [_, true], [_, false])
        ) {
            auth.remove("selectedType");
        }
    }
    let changed = &next != doc;
    Ok((next, changed))
}

#[inline(never)]
pub fn apply_qwen_config(
    data_dir: &Path,
    path: &Path,
    req: &QwenApplyRequest,
    now_secs: f64,
    expected: Option<&str>,
) -> CoreResult<QwenApplyResult> {
    validate_hookup_file_path(path, LABEL)?;
    let (mode, auth, _, _, model) = validate_req(req)?;
    with_external_config_lock(data_dir, path, Duration::from_secs(10), |_| {
        let (raw, text, mut digest) = read_hookup_utf8_cas(path, LABEL, expected)?;
        let (doc_opt, hc) = match raw {
            Some(_) => {
                let (d, h) = parse_qwen_document(&text)?;
                (Some(d), h)
            }
            None => (None, false),
        };
        let merged = plan_qwen_patch(doc_opt.as_ref(), req)?;
        let mut backup_path = None;
        if !(expected.is_some() && doc_opt.as_ref() == Some(&merged) && !hc) {
            if let Some(ref b) = raw {
                backup_path = backup_file(path, now_secs, Some(b), BACKUP_KEEP_COUNT)?;
            }
            let payload = encode_pretty_json(&merged)?;
            atomic_write_bytes(path, &payload, true)?;
            digest = sha256_hex(&payload);
        }
        Ok(QwenApplyResult {
            config_path: path.to_path_buf(),
            backup_path,
            provider_id: req.provider_id.trim().into(),
            model,
            api_mode: mode.into(),
            auth_style: auth.into(),
            created: raw.is_none(),
            written_digest: digest,
            restored_default: false,
        })
    })
}

#[inline(never)]
pub fn restore_qwen_default(
    data_dir: &Path,
    path: &Path,
    now_secs: f64,
    expected: Option<&str>,
) -> CoreResult<QwenApplyResult> {
    validate_hookup_file_path(path, LABEL)?;
    with_external_config_lock(data_dir, path, Duration::from_secs(10), |_| {
        let (raw, text, mut digest) = read_hookup_utf8_cas(path, LABEL, expected)?;
        let mut backup_path = None;
        if raw.is_some() {
            let (doc, _) = parse_qwen_document(&text)?;
            let (restored, changed) = plan_qwen_restore(&doc)?;
            if changed {
                backup_path = backup_file(path, now_secs, raw.as_deref(), BACKUP_KEEP_COUNT)?;
                let payload = encode_pretty_json(&restored)?;
                atomic_write_bytes(path, &payload, true)?;
                digest = sha256_hex(&payload);
            }
        }
        Ok(QwenApplyResult {
            config_path: path.to_path_buf(),
            backup_path,
            written_digest: digest,
            restored_default: true,
            ..Default::default()
        })
    })
}

#[cfg(test)]
mod h3_restore_tests {
    use super::*;

    #[test]
    fn qwen_restore_deletes_only_registered_managed_env_keys() {
        let doc: Map<String, Value> = serde_json::from_value(json!({
            "$version": 4,
            "modelProviders": {
                "openai": [
                    {
                        "id": "ark-code-latest",
                        "description": "TokenPlanMonitor (tpm-volcengine)",
                        "envKey": "TPM_VOLCENGINE_KEY"
                    },
                    {
                        "id": "user-model",
                        "description": "Custom User Entry",
                        "envKey": "TPM_CUSTOM_KEEP"
                    }
                ]
            },
            "env": {
                "TPM_VOLCENGINE_KEY": "secret-remove",
                "TPM_CUSTOM_KEEP": "user-keep",
                "OTHER_KEY": "keep"
            },
            "model": { "name": "ark-code-latest" },
            "security": { "auth": { "selectedType": "openai" } }
        }))
        .unwrap_or_default();
        let (restored, changed) = plan_qwen_restore(&doc).unwrap_or_default();
        assert!(changed);
        let env = restored.get("env").and_then(Value::as_object);
        assert!(env.is_some_and(|e| !e.contains_key("TPM_VOLCENGINE_KEY")));
        assert!(
            env.is_some_and(
                |e| e.get("TPM_CUSTOM_KEEP").and_then(Value::as_str) == Some("user-keep")
            )
        );
        assert!(env.is_some_and(|e| e.get("OTHER_KEY").and_then(Value::as_str) == Some("keep")));
    }
}
