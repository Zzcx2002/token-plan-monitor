#![forbid(unsafe_code)]

//! Strict-JSON writer for ZCode (`zai-org/ZCode` v4.0.0).
//! Target: `%USERPROFILE%\.zcode\v2\provider_config.json` (NOT legacy `config.json`).

use std::fmt;
use std::path::{Path, PathBuf};
use std::time::Duration;

use serde_json::{json, Map, Value};

use crate::atomic_io::{
    atomic_write_bytes, backup_file, with_external_config_lock, BACKUP_KEEP_COUNT,
};
use crate::error::{CoreError, CoreResult};
use crate::hookup::catalog_parse::is_valid_model_id;
use crate::hookup::claude_code::encode_pretty_json;
use crate::hookup::hermes_cli::normalize_hermes_base_url;
use crate::hookup::url_util::{
    expand_tilde, non_empty_trimmed, read_hookup_utf8_cas, require_verified_base_url,
    validate_hookup_api_key, validate_hookup_file_path, validate_managed_provider_id,
};
use crate::hookup::zcode_probe::{probe_zcode_running, ZCodeProbeResult, ZCODE_RUNNING_BLOCK_MSG};
use crate::providers::signing::sha256_hex;
use crate::providers::{PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO};

pub const ZCODE_SCHEMA_VERSION: u64 = 1;
pub const ZCODE_MANAGED_PREFIX: &str = "tpm-";
pub const ZCODE_CUSTOM_PROVIDER_ID: &str = "tpm-custom";
pub const ZCODE_PERSONAL_GROUP: &str = "standard-personal";
pub const VALID_ZCODE_API_MODES: &[&str] = &[
    "openai-chat-completions",
    "openai-responses",
    "anthropic-messages",
];
pub const VALID_ZCODE_AUTH_STYLES: &[&str] = &["api_key"];
const LABEL: &str = "ZCode provider_config.json";

#[derive(Clone, PartialEq, Eq)]
pub struct ZCodeApplyRequest {
    pub provider: String,
    pub provider_id: String,
    pub provider_name: String,
    pub base_url: String,
    pub model: String,
    pub api_mode: String,
    pub auth_style: String,
    pub api_key: String,
    pub base_url_verified: bool,
}

impl fmt::Debug for ZCodeApplyRequest {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("ZCodeApplyRequest")
            .field("provider", &self.provider)
            .field("provider_id", &self.provider_id)
            .field("model", &self.model)
            .field("api_mode", &self.api_mode)
            .field("api_key", &"<redacted>")
            .finish()
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ZCodeApplyResult {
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

pub fn zcode_provider_id(provider: &str) -> &'static str {
    match provider {
        PROVIDER_VOLCENGINE => "tpm-volcengine",
        PROVIDER_BAILIAN => "tpm-bailian",
        PROVIDER_XIAOMI_MIMO => "tpm-mimo",
        _ => ZCODE_CUSTOM_PROVIDER_ID,
    }
}

/// Precedence: `ZCODE_PERSONAL_PROVIDER_CONFIG_FILE` > `ZCODE_DATA_BASE_DIR` > `HOME` > `%USERPROFILE%`.
pub fn resolve_zcode_config_path(
    personal: Option<&str>,
    data_base: Option<&str>,
    home_env: Option<&str>,
    userprofile: &Path,
) -> PathBuf {
    if let Some(raw) = non_empty_trimmed(personal) {
        return expand_tilde(raw, userprofile);
    }
    let base = non_empty_trimmed(data_base)
        .or_else(|| non_empty_trimmed(home_env))
        .map(|s| expand_tilde(s, userprofile))
        .unwrap_or_else(|| userprofile.to_path_buf());
    base.join(".zcode").join("v2").join("provider_config.json")
}

pub fn normalize_zcode_base_url(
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

fn validate_req(req: &ZCodeApplyRequest) -> CoreResult<(&'static str, String, String, String)> {
    validate_managed_provider_id(req.provider_id.trim(), ZCODE_MANAGED_PREFIX, "ZCode")?;
    let mode = match req.api_mode.trim().to_ascii_lowercase().as_str() {
        "" | "openai-chat-completions" => "openai-chat-completions",
        "openai-responses" => "openai-responses",
        "anthropic-messages" => "anthropic-messages",
        o => return Err(err_v(format!("不支持的 ZCode 协议模式：{o}"))),
    };
    if !matches!(
        req.auth_style.trim().to_ascii_lowercase().as_str(),
        "" | "api_key"
    ) {
        return Err(err_v("ZCode 仅支持直写 API Key"));
    }
    let model = req.model.trim();
    if model.is_empty() || !is_valid_model_id(model) {
        return Err(err_v("模型 ID 不能为空且只能包含合法字符"));
    }
    let (url, _) = normalize_zcode_base_url(&req.base_url, &req.provider, mode)?;
    require_verified_base_url(&url, req.base_url_verified, "ZCode")?;
    Ok((
        mode,
        url,
        validate_hookup_api_key(&req.api_key)?,
        model.to_string(),
    ))
}

/// Strict JSON parse enforcing `schemaVersion == 1` (no comments, fail closed on `> 1`).
pub fn parse_zcode_document(text: &str) -> CoreResult<Map<String, Value>> {
    let Value::Object(doc) = serde_json::from_str::<Value>(text)
        .map_err(|_| err_v("ZCode provider_config.json 不是有效的严格 JSON"))?
    else {
        return Err(err_v("ZCode provider_config.json 顶层必须是 JSON 对象"));
    };
    match doc.get("schemaVersion").and_then(Value::as_u64) {
        Some(ZCODE_SCHEMA_VERSION) => {}
        Some(v) => {
            return Err(err_v(format!(
                "不支持的 ZCode schemaVersion：{v}（仅支持版本 1）"
            )))
        }
        None => {
            return Err(err_v(
                "ZCode provider_config.json 缺少有效的 schemaVersion: 1",
            ))
        }
    }
    let cfg = doc
        .get("config")
        .and_then(Value::as_object)
        .ok_or_else(|| err_v("ZCode provider_config.json 缺少 config 对象"))?;
    if cfg
        .get("providerConfigRules")
        .and_then(|r| r.get("providerRules"))
        .is_some_and(|v| !v.is_array())
    {
        return Err(err_v("ZCode providerRules 必须是数组"));
    }
    Ok(doc)
}

pub fn inspect_zcode_document(text: &str) -> CoreResult<(Option<String>, Option<String>)> {
    let doc = parse_zcode_document(text)?;
    let cfg = doc.get("config").and_then(Value::as_object);
    let sel = cfg.and_then(|c| c.get("defaultModelSelection")?.as_object());
    let pid = sel.and_then(|s| s.get("providerId")?.as_str());
    let model = sel
        .and_then(|s| s.get("modelId")?.as_str())
        .map(ToString::to_string);
    let url = pid
        .and_then(|id| {
            cfg?.get("providerConfigRules")?
                .get("providerRules")?
                .as_array()?
                .iter()
                .find(|e| e.get("providerId").and_then(Value::as_str) == Some(id))?
                .get("config")?
                .get("api")?
                .get("baseUrl")?
                .as_str()
        })
        .map(ToString::to_string);
    Ok((model, url))
}

fn ensure_obj<'a>(
    p: &'a mut Map<String, Value>,
    k: &str,
) -> CoreResult<&'a mut Map<String, Value>> {
    p.entry(k.to_string())
        .or_insert_with(|| Value::Object(Map::new()))
        .as_object_mut()
        .ok_or_else(|| err_v(format!("ZCode {k} 必须是 JSON 对象")))
}

fn ensure_arr<'a>(p: &'a mut Map<String, Value>, k: &str) -> CoreResult<&'a mut Vec<Value>> {
    p.entry(k.to_string())
        .or_insert_with(|| Value::Array(Vec::new()))
        .as_array_mut()
        .ok_or_else(|| err_v(format!("ZCode {k} 必须是数组")))
}

pub fn plan_zcode_patch(
    cur: Option<&Map<String, Value>>,
    req: &ZCodeApplyRequest,
) -> CoreResult<Map<String, Value>> {
    let (mode, url, key, model) = validate_req(req)?;
    let pid = req.provider_id.trim();
    let disp = if req.provider_name.trim().is_empty() {
        pid
    } else {
        req.provider_name.trim()
    };
    let mut doc = cur.cloned().unwrap_or_default();
    doc.insert("schemaVersion".into(), json!(ZCODE_SCHEMA_VERSION));
    let cfg = ensure_obj(&mut doc, "config")?;
    let rules = ensure_arr(ensure_obj(cfg, "providerConfigRules")?, "providerRules")?;
    let mut mids: Vec<String> = Vec::new();
    let idx = rules
        .iter()
        .position(|e| e.get("providerId").and_then(Value::as_str) == Some(pid));
    if let Some(arr) = idx.and_then(|i| rules[i].get("config")?.get("personalModelIds")?.as_array())
    {
        for s in arr.iter().filter_map(Value::as_str) {
            if !mids.iter().any(|m| m == s) {
                mids.push(s.into());
            }
        }
    }
    if !mids.iter().any(|m| m == &model) {
        mids.push(model.clone());
    }
    let entry = json!({
        "providerId": pid, "providerName": disp, "enabled": true,
        "config": { "group": ZCODE_PERSONAL_GROUP, "access": { "type": "api-key", "apiKey": key }, "api": { "type": mode, "baseUrl": url }, "personalModelIds": mids }
    });
    if let Some(i) = idx {
        rules[i] = entry;
    } else {
        rules.push(entry);
    }
    let mr = ensure_obj(cfg, "modelConfigRules")?;
    let _ = ensure_arr(mr, "providerModelRules")?;
    let _ = ensure_arr(mr, "manualProviderModelRules")?;
    cfg.insert(
        "defaultModelSelection".into(),
        json!({ "providerId": pid, "modelId": model }),
    );
    Ok(doc)
}

pub fn plan_zcode_restore(doc: &Map<String, Value>) -> CoreResult<(Map<String, Value>, bool)> {
    let mut next = doc.clone();
    let is_tpm = |v: &Value| {
        v.get("providerId")
            .and_then(Value::as_str)
            .is_some_and(|s| s.starts_with(ZCODE_MANAGED_PREFIX))
    };
    if let Some(cfg) = next.get_mut("config").and_then(Value::as_object_mut) {
        if let Some(arr) = cfg
            .get_mut("providerConfigRules")
            .and_then(|r| r.get_mut("providerRules"))
            .and_then(Value::as_array_mut)
        {
            arr.retain(|e| !is_tpm(e));
        }
        if let Some(order) = cfg.get_mut("providerOrder").and_then(Value::as_array_mut) {
            order.retain(|v| {
                !v.as_str()
                    .is_some_and(|s| s.starts_with(ZCODE_MANAGED_PREFIX))
            });
        }
        if let Some(mr) = cfg
            .get_mut("modelConfigRules")
            .and_then(Value::as_object_mut)
        {
            for k in ["providerModelRules", "manualProviderModelRules"] {
                if let Some(arr) = mr.get_mut(k).and_then(Value::as_array_mut) {
                    arr.retain(|e| !is_tpm(e));
                }
            }
        }
        if cfg.get("defaultModelSelection").is_some_and(is_tpm) {
            cfg.remove("defaultModelSelection");
        }
    }
    let changed = &next != doc;
    Ok((next, changed))
}

fn check_probe<F: Fn() -> CoreResult<ZCodeProbeResult>>(probe: &F) -> CoreResult<()> {
    let r = probe().map_err(|_| err_v(ZCODE_RUNNING_BLOCK_MSG))?;
    if r.running || r.lock_dir_present {
        return Err(err_v(ZCODE_RUNNING_BLOCK_MSG));
    }
    Ok(())
}

#[inline(never)]
pub fn apply_zcode_config_with_probe<F: Fn() -> CoreResult<ZCodeProbeResult>>(
    data_dir: &Path,
    path: &Path,
    req: &ZCodeApplyRequest,
    now_secs: f64,
    expected: Option<&str>,
    probe: F,
) -> CoreResult<ZCodeApplyResult> {
    validate_hookup_file_path(path, LABEL)?;
    let (mode, _, _, model) = validate_req(req)?;
    check_probe(&probe)?;
    with_external_config_lock(data_dir, path, Duration::from_secs(10), |_| {
        check_probe(&probe)?;
        let (raw, text, mut digest) = read_hookup_utf8_cas(path, LABEL, expected)?;
        let doc_opt = raw
            .as_ref()
            .map(|_| parse_zcode_document(&text))
            .transpose()?;
        let merged = plan_zcode_patch(doc_opt.as_ref(), req)?;
        let mut backup_path = None;
        if !(expected.is_some() && doc_opt.as_ref() == Some(&merged)) {
            if let Some(ref b) = raw {
                backup_path = backup_file(path, now_secs, Some(b), BACKUP_KEEP_COUNT)?;
            }
            let payload = encode_pretty_json(&merged)?;
            atomic_write_bytes(path, &payload, true)?;
            digest = sha256_hex(&payload);
        }
        Ok(ZCodeApplyResult {
            config_path: path.to_path_buf(),
            backup_path,
            provider_id: req.provider_id.trim().into(),
            model,
            api_mode: mode.into(),
            auth_style: "api_key".into(),
            created: raw.is_none(),
            written_digest: digest,
            restored_default: false,
        })
    })
}

#[inline(never)]
pub fn apply_zcode_config(
    data_dir: &Path,
    path: &Path,
    req: &ZCodeApplyRequest,
    now_secs: f64,
    expected: Option<&str>,
) -> CoreResult<ZCodeApplyResult> {
    apply_zcode_config_with_probe(data_dir, path, req, now_secs, expected, || {
        probe_zcode_running(Some(path))
    })
}

#[inline(never)]
pub fn restore_zcode_default_with_probe<F: Fn() -> CoreResult<ZCodeProbeResult>>(
    data_dir: &Path,
    path: &Path,
    now_secs: f64,
    expected: Option<&str>,
    probe: F,
) -> CoreResult<ZCodeApplyResult> {
    validate_hookup_file_path(path, LABEL)?;
    check_probe(&probe)?;
    with_external_config_lock(data_dir, path, Duration::from_secs(10), |_| {
        check_probe(&probe)?;
        let (raw, text, mut digest) = read_hookup_utf8_cas(path, LABEL, expected)?;
        let mut backup_path = None;
        if raw.is_some() {
            let (restored, changed) = plan_zcode_restore(&parse_zcode_document(&text)?)?;
            if changed {
                backup_path = backup_file(path, now_secs, raw.as_deref(), BACKUP_KEEP_COUNT)?;
                let payload = encode_pretty_json(&restored)?;
                atomic_write_bytes(path, &payload, true)?;
                digest = sha256_hex(&payload);
            }
        }
        Ok(ZCodeApplyResult {
            config_path: path.to_path_buf(),
            backup_path,
            written_digest: digest,
            restored_default: true,
            ..Default::default()
        })
    })
}

#[inline(never)]
pub fn restore_zcode_default(
    data_dir: &Path,
    path: &Path,
    now_secs: f64,
    expected: Option<&str>,
) -> CoreResult<ZCodeApplyResult> {
    restore_zcode_default_with_probe(data_dir, path, now_secs, expected, || {
        probe_zcode_running(Some(path))
    })
}
