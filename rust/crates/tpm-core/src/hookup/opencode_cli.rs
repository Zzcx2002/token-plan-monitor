#![forbid(unsafe_code)]

//! Pure-JSON/JSONC configuration writer for OpenCode (`opencode.json` / `opencode.jsonc`).
//!
//! Security invariants:
//! - Zero `std::env::var` calls (callers inject env overrides explicitly).
//! - Preserves unmanaged `provider.*` and top-level keys (`mcp`, `permission`, etc.).
//! - NEVER touches `auth.json` or `opencode.db`.
//! - Direct `api_key` writes are never echoed into `Debug`, previews, or journals.

use std::fs;
use std::path::{Path, PathBuf};
use std::time::Duration;

use serde_json::{json, Map, Value};

use crate::atomic_io::{
    atomic_write_bytes, backup_file, guard_safe_config_path, is_unsafe_path, read_file_bounded,
    with_external_config_lock, BACKUP_KEEP_COUNT, MAX_CONFIG_FILE_BYTES,
};
use crate::error::{CoreError, CoreResult};
use crate::hookup::catalog_parse::is_valid_model_id;
use crate::hookup::claude_code::{encode_pretty_json, strip_jsonc};
use crate::hookup::codex_cli::normalize_codex_base_url;
use crate::hookup::url_util::{
    expand_tilde, is_valid_env_key, parse_validated_base_url, require_verified_base_url,
};
use crate::providers::signing::sha256_hex;
use crate::providers::{PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO};

pub const OPENCODE_SCHEMA_URL: &str = "https://opencode.ai/config.json";
pub const OPENCODE_CUSTOM_PROVIDER_ID: &str = "tpm-custom";
pub const OPENCODE_MANAGED_PREFIX: &str = "tpm-";
pub const OPENCODE_NPM_COMPATIBLE: &str = "@ai-sdk/openai-compatible";
pub const OPENCODE_NPM_OPENAI: &str = "@ai-sdk/openai";
pub const VALID_OPENCODE_API_MODES: &[&str] = &["openai-completions", "openai-responses"];
pub const VALID_OPENCODE_AUTH_STYLES: &[&str] = &["api_key", "env_key"];

#[derive(Clone, PartialEq, Eq)]
pub struct OpenCodeApplyRequest {
    pub provider: String,
    pub provider_id: String,
    pub provider_name: String,
    pub base_url: String,
    pub model: String,
    pub api_mode: String,
    pub auth_style: String,
    pub api_key: String,
    pub env_key: String,
    pub rewritten_from: Option<String>,
    pub base_url_verified: bool,
}

impl std::fmt::Debug for OpenCodeApplyRequest {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("OpenCodeApplyRequest")
            .field("provider", &self.provider)
            .field("provider_id", &self.provider_id)
            .field("provider_name", &self.provider_name)
            .field("base_url", &self.base_url)
            .field("model", &self.model)
            .field("api_mode", &self.api_mode)
            .field("auth_style", &self.auth_style)
            .field("api_key", &"<redacted>")
            .field("env_key", &self.env_key)
            .field("rewritten_from", &self.rewritten_from)
            .field("base_url_verified", &self.base_url_verified)
            .finish()
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OpenCodeApplyResult {
    pub config_path: PathBuf,
    pub backup_path: Option<PathBuf>,
    pub provider_id: String,
    pub model: String,
    pub api_mode: String,
    pub npm_package: String,
    pub auth_style: String,
    pub created: bool,
    pub written_digest: String,
    pub restored_default: bool,
}

pub fn opencode_provider_id(provider: &str) -> &'static str {
    match provider {
        PROVIDER_VOLCENGINE => "tpm-volcengine",
        PROVIDER_BAILIAN => "tpm-bailian",
        PROVIDER_XIAOMI_MIMO => "tpm-mimo",
        _ => OPENCODE_CUSTOM_PROVIDER_ID,
    }
}

pub fn opencode_npm_for_mode(api_mode: &str) -> CoreResult<&'static str> {
    match api_mode.trim().to_ascii_lowercase().as_str() {
        "" | "openai-completions" => Ok(OPENCODE_NPM_COMPATIBLE),
        "openai-responses" => Ok(OPENCODE_NPM_OPENAI),
        other => Err(CoreError::Validation(format!(
            "不支持的 OpenCode 协议模式：{other}"
        ))),
    }
}

pub fn normalize_opencode_base_url(
    raw: &str,
    provider: &str,
) -> CoreResult<(String, Option<String>)> {
    normalize_codex_base_url(raw, provider)
}

/// Resolve the active OpenCode configuration file path without reading process env.
/// Precedence: `OPENCODE_CONFIG` > `XDG_CONFIG_HOME/opencode/` > `<home>/.config/opencode/`.
#[inline(never)]
pub fn resolve_opencode_config_path(
    opencode_config_env: Option<&str>,
    xdg_config_home_env: Option<&str>,
    home: &Path,
) -> PathBuf {
    if let Some(raw) = opencode_config_env.map(str::trim).filter(|s| !s.is_empty()) {
        return expand_tilde(raw, home);
    }
    let dir = xdg_config_home_env
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(|raw| expand_tilde(raw, home).join("opencode"))
        .unwrap_or_else(|| home.join(".config").join("opencode"));
    let json = dir.join("opencode.json");
    if json.exists() {
        return json;
    }
    let jsonc = dir.join("opencode.jsonc");
    if !is_unsafe_path(&jsonc) && jsonc.exists() {
        return jsonc;
    }
    json
}

fn is_valid_provider_id(id: &str) -> bool {
    !id.is_empty()
        && id.len() <= 64
        && id.starts_with(OPENCODE_MANAGED_PREFIX)
        && id
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-' | b'.'))
}

/// Fail closed before locking if `path` is empty, lacks a filename, is unsafe, or is a directory.
pub(crate) fn validate_opencode_target_path(path: &Path) -> CoreResult<()> {
    let raw_str = path.to_str();
    let missing_name = path.as_os_str().is_empty()
        || raw_str.is_some_and(|s| s.ends_with('/') || s.ends_with('\\'))
        || path
            .file_name()
            .and_then(|s| s.to_str())
            .is_none_or(|n| n.trim().is_empty());
    if missing_name {
        return Err(CoreError::Validation(
            "OpenCode 配置文件路径无效，缺少有效文件名".to_string(),
        ));
    }
    guard_safe_config_path(path)?;
    if let Ok(meta) = fs::symlink_metadata(path) {
        if meta.is_dir() {
            return Err(CoreError::Validation(
                "OpenCode 配置文件路径不能是目录，请指定具体配置文件".to_string(),
            ));
        }
    }
    Ok(())
}

/// Parse an OpenCode JSON/JSONC document and report whether comments or trailing commas existed.
pub fn parse_opencode_document(text: &str) -> CoreResult<(Map<String, Value>, bool)> {
    let stripped = strip_jsonc(text)?;
    let had_comments = stripped != text;
    let val: Value = serde_json::from_str(&stripped)
        .map_err(|_| CoreError::Validation("OpenCode 配置文件不是有效的 JSON 对象".to_string()))?;
    match val {
        Value::Object(map) => Ok((map, had_comments)),
        _ => Err(CoreError::Validation(
            "OpenCode 配置文件顶层必须是 JSON 对象".to_string(),
        )),
    }
}

/// Inspect `(model_id, baseURL)` from an OpenCode JSON/JSONC document without mutating disk.
pub fn inspect_opencode_document(text: &str) -> CoreResult<(Option<String>, Option<String>)> {
    let (doc, _) = parse_opencode_document(text)?;
    if let Some(prov_val) = doc.get("provider") {
        if !prov_val.is_object() {
            return Err(CoreError::Validation(
                "OpenCode 配置文件中的 provider 字段必须是 JSON 对象".to_string(),
            ));
        }
    }
    let model_raw = doc.get("model").and_then(Value::as_str);
    let (pid, old_model) = match model_raw.and_then(|s| s.split_once('/')) {
        Some((p, m)) => (Some(p), Some(m.to_string())),
        None => (None, model_raw.map(ToString::to_string)),
    };
    let old_base_url = pid
        .and_then(|id| {
            doc.get("provider")
                .and_then(Value::as_object)
                .and_then(|p| p.get(id))
                .and_then(Value::as_object)
                .and_then(|entry| entry.get("options"))
                .and_then(Value::as_object)
                .and_then(|opts| opts.get("baseURL"))
                .and_then(Value::as_str)
        })
        .map(ToString::to_string);
    Ok((old_model, old_base_url))
}

type ReadOpenCodeBytes = (Option<Map<String, Value>>, bool, String, Option<Vec<u8>>);

fn read_opencode_bytes(path: &Path) -> CoreResult<ReadOpenCodeBytes> {
    validate_opencode_target_path(path)?;
    if !path.exists() {
        return Ok((None, false, String::new(), None));
    }
    let raw = read_file_bounded(path, MAX_CONFIG_FILE_BYTES)?;
    let raw_str = std::str::from_utf8(&raw)
        .map_err(|_| CoreError::Validation("OpenCode 配置文件不是有效的 UTF-8 文本".to_string()))?;
    let text = raw_str.strip_prefix('\u{feff}').unwrap_or(raw_str);
    let (doc, had_comments) = parse_opencode_document(text)?;
    let digest = sha256_hex(&raw);
    Ok((Some(doc), had_comments, digest, Some(raw)))
}

fn validate_request(
    req: &OpenCodeApplyRequest,
) -> CoreResult<(&'static str, &'static str, &'static str, String, String)> {
    let pid = req.provider_id.trim();
    if !is_valid_provider_id(pid) {
        return Err(CoreError::Validation(format!(
            "无效的 OpenCode 服务商标识：{pid}"
        )));
    }
    let mode_lower = req.api_mode.trim().to_ascii_lowercase();
    let eff_mode = match mode_lower.as_str() {
        "" | "openai-completions" => "openai-completions",
        "openai-responses" => "openai-responses",
        other => {
            return Err(CoreError::Validation(format!(
                "不支持的 OpenCode 协议模式：{other}"
            )));
        }
    };
    let npm_pkg = opencode_npm_for_mode(eff_mode)?;
    let auth_lower = req.auth_style.trim().to_ascii_lowercase();
    let eff_auth = match auth_lower.as_str() {
        "" | "api_key" => "api_key",
        "env_key" => "env_key",
        other => {
            return Err(CoreError::Validation(format!(
                "不支持的 OpenCode 认证方式：{other}"
            )));
        }
    };
    let model = req.model.trim();
    if model.is_empty() || !is_valid_model_id(model) {
        return Err(CoreError::Validation(
            "模型 ID 不能为空且只能包含合法字符".to_string(),
        ));
    }
    let (normalized_url, _) = parse_validated_base_url(&req.base_url)?;
    require_verified_base_url(&normalized_url, req.base_url_verified, "OpenCode")?;
    let api_key_value = if eff_auth == "env_key" {
        let ek = req.env_key.trim();
        if !is_valid_env_key(ek) {
            return Err(CoreError::Validation("环境变量名格式无效".to_string()));
        }
        format!("{{env:{ek}}}")
    } else {
        let key = req.api_key.trim();
        if key.is_empty() {
            return Err(CoreError::Validation("API Key 不能为空".to_string()));
        }
        if req.api_key.contains(['\r', '\n']) || key.bytes().any(|b| !(33..=126).contains(&b)) {
            return Err(CoreError::Validation(
                "API Key 包含空白、换行或非 ASCII 非法字符".to_string(),
            ));
        }
        key.to_string()
    };
    Ok((eff_mode, npm_pkg, eff_auth, normalized_url, api_key_value))
}

fn clone_child_object(
    parent: &Map<String, Value>,
    key: &str,
    err_msg: &str,
) -> CoreResult<Map<String, Value>> {
    match parent.get(key) {
        None => Ok(Map::new()),
        Some(Value::Object(map)) => Ok(map.clone()),
        Some(_) => Err(CoreError::Validation(err_msg.to_string())),
    }
}

/// Merge a validated OpenCode provider entry without clobbering unmanaged providers or top-level keys.
pub fn plan_opencode_patch(
    current: Option<&Map<String, Value>>,
    request: &OpenCodeApplyRequest,
) -> CoreResult<Map<String, Value>> {
    let (_, npm_pkg, _, normalized_url, api_key_value) = validate_request(request)?;
    let pid = request.provider_id.trim();
    let model = request.model.trim();
    let provider_name = {
        let trimmed = request.provider_name.trim();
        if trimmed.is_empty() {
            pid
        } else {
            trimmed
        }
    };

    let mut doc = current.cloned().unwrap_or_default();
    if !doc.contains_key("$schema") {
        doc.insert(
            "$schema".to_string(),
            Value::String(OPENCODE_SCHEMA_URL.to_string()),
        );
    }

    let mut providers = clone_child_object(
        &doc,
        "provider",
        "OpenCode 配置文件中的 provider 字段必须是 JSON 对象",
    )?;
    let mut entry = clone_child_object(
        &providers,
        pid,
        "OpenCode 配置文件中的 provider 子项必须是 JSON 对象",
    )?;
    let mut options = clone_child_object(
        &entry,
        "options",
        "OpenCode 配置文件中的 options 字段必须是 JSON 对象",
    )?;
    let mut models = clone_child_object(
        &entry,
        "models",
        "OpenCode 配置文件中的 models 字段必须是 JSON 对象",
    )?;
    let mut model_obj = match models.get(model) {
        None => json!({ "name": model })
            .as_object()
            .cloned()
            .unwrap_or_default(),
        Some(Value::Object(existing)) => {
            let mut m = existing.clone();
            if !m.contains_key("name") {
                m.insert("name".to_string(), Value::String(model.to_string()));
            }
            m
        }
        Some(_) => {
            return Err(CoreError::Validation(
                "OpenCode 配置文件中的模型配置项必须是 JSON 对象".to_string(),
            ));
        }
    };
    if !model_obj.contains_key("name") {
        model_obj.insert("name".to_string(), Value::String(model.to_string()));
    }
    models.insert(model.to_string(), Value::Object(model_obj));

    options.insert("baseURL".to_string(), Value::String(normalized_url));
    options.insert("apiKey".to_string(), Value::String(api_key_value));

    entry.insert("npm".to_string(), Value::String(npm_pkg.to_string()));
    entry.insert("name".to_string(), Value::String(provider_name.to_string()));
    entry.insert("options".to_string(), Value::Object(options));
    entry.insert("models".to_string(), Value::Object(models));

    providers.insert(pid.to_string(), Value::Object(entry));
    doc.insert("provider".to_string(), Value::Object(providers));
    doc.insert("model".to_string(), Value::String(format!("{pid}/{model}")));
    Ok(doc)
}

/// Remove only `tpm-*` managed providers and `tpm-*/...` top-level `model`.
pub fn plan_opencode_restore(doc: &Map<String, Value>) -> CoreResult<(Map<String, Value>, bool)> {
    let mut next = doc.clone();
    if let Some(prov_val) = next.get_mut("provider") {
        match prov_val {
            Value::Object(provs) => {
                provs.retain(|k, _| !k.starts_with(OPENCODE_MANAGED_PREFIX));
            }
            _ => {
                return Err(CoreError::Validation(
                    "OpenCode 配置文件中的 provider 字段必须是 JSON 对象".to_string(),
                ));
            }
        }
    }
    if next
        .get("model")
        .and_then(Value::as_str)
        .is_some_and(|m| m.starts_with(OPENCODE_MANAGED_PREFIX) && m.contains('/'))
    {
        next.remove("model");
    }
    let changed = &next != doc;
    Ok((next, changed))
}

/// Lock -> TOCTOU check -> patch -> backup -> atomic write for OpenCode configuration.
#[inline(never)]
pub fn apply_opencode_config(
    data_dir: &Path,
    config_path: &Path,
    request: &OpenCodeApplyRequest,
    now_secs: f64,
    expected_version: Option<&str>,
) -> CoreResult<OpenCodeApplyResult> {
    validate_opencode_target_path(config_path)?;
    let (eff_mode, npm_pkg, eff_auth, _, _) = validate_request(request)?;
    with_external_config_lock(data_dir, config_path, Duration::from_secs(10), |_| {
        let (doc_opt, had_comments, mut digest, raw_bytes) = read_opencode_bytes(config_path)?;
        if let Some(expected) = expected_version {
            if expected != digest {
                return Err(CoreError::Validation(
                    "OpenCode 配置文件刚刚被其他程序修改，请重新确认后再操作".to_string(),
                ));
            }
        }
        let created = doc_opt.is_none();
        let merged = plan_opencode_patch(doc_opt.as_ref(), request)?;
        let unchanged =
            expected_version.is_some() && doc_opt.as_ref() == Some(&merged) && !had_comments;
        let mut backup_path = None;
        if !unchanged {
            if let Some(ref raw) = raw_bytes {
                backup_path = backup_file(config_path, now_secs, Some(raw), BACKUP_KEEP_COUNT)?;
            }
            let payload = encode_pretty_json(&merged)?;
            atomic_write_bytes(config_path, &payload, true)?;
            digest = sha256_hex(&payload);
        }
        Ok(OpenCodeApplyResult {
            config_path: config_path.to_path_buf(),
            backup_path,
            provider_id: request.provider_id.trim().to_string(),
            model: request.model.trim().to_string(),
            api_mode: eff_mode.to_string(),
            npm_package: npm_pkg.to_string(),
            auth_style: eff_auth.to_string(),
            created,
            written_digest: digest,
            restored_default: false,
        })
    })
}

/// Lock -> TOCTOU check -> backup -> remove only `tpm-*` managed entries in OpenCode config.
#[inline(never)]
pub fn restore_opencode_default(
    data_dir: &Path,
    config_path: &Path,
    now_secs: f64,
    expected_version: Option<&str>,
) -> CoreResult<OpenCodeApplyResult> {
    validate_opencode_target_path(config_path)?;
    with_external_config_lock(data_dir, config_path, Duration::from_secs(10), |_| {
        let (doc_opt, _had_comments, mut digest, raw_bytes) = read_opencode_bytes(config_path)?;
        if let Some(expected) = expected_version {
            if expected != digest {
                return Err(CoreError::Validation(
                    "OpenCode 配置文件刚刚被其他程序修改，请重新确认后再操作".to_string(),
                ));
            }
        }
        let Some(doc) = doc_opt else {
            return Ok(OpenCodeApplyResult {
                config_path: config_path.to_path_buf(),
                backup_path: None,
                provider_id: String::new(),
                model: String::new(),
                api_mode: String::new(),
                npm_package: String::new(),
                auth_style: String::new(),
                created: false,
                written_digest: String::new(),
                restored_default: true,
            });
        };
        let (restored, changed) = plan_opencode_restore(&doc)?;
        let mut backup_path = None;
        if changed {
            backup_path = backup_file(
                config_path,
                now_secs,
                raw_bytes.as_deref(),
                BACKUP_KEEP_COUNT,
            )?;
            let payload = encode_pretty_json(&restored)?;
            atomic_write_bytes(config_path, &payload, true)?;
            digest = sha256_hex(&payload);
        }
        Ok(OpenCodeApplyResult {
            config_path: config_path.to_path_buf(),
            backup_path,
            provider_id: String::new(),
            model: String::new(),
            api_mode: String::new(),
            npm_package: String::new(),
            auth_style: String::new(),
            created: false,
            written_digest: digest,
            restored_default: true,
        })
    })
}
