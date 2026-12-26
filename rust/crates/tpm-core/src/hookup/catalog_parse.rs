#![forbid(unsafe_code)]

//! Pure JSON parsing, non-chat filtering, zero-regex model ID validation,
//! and static fallback merging for live Plan model catalog queries.

use serde_json::{Map, Value};

use crate::providers::models::{PROVIDER_BAILIAN, PROVIDER_XIAOMI_MIMO};
use crate::providers::registry::{ClaudeModelOption, BAILIAN_CLAUDE_MODELS, MIMO_CLAUDE_MODELS};

const TRAILING_ENDPOINT_SUFFIXES: &[&str] = &[
    "/v1/messages",
    "/messages",
    "/responses",
    "/chat/completions",
];

const NON_CHAT_SUBSTRINGS: &[&str] = &[
    "image",
    "video",
    "audio",
    "speech",
    "embedding",
    "rerank",
    "moderation",
    "dall-e",
    "whisper",
    "seedream",
    "seedance",
    "cosyvoice",
    "paraformer",
    "sambert",
    "stable-diffusion",
    "realtime",
    "babbage-002",
    "davinci-002",
];

const NON_CHAT_ITEM_TYPES: &[&str] = &[
    "embedding",
    "image",
    "audio",
    "video",
    "moderation",
    "tts",
    "asr",
    "rerank",
];

const NON_CHAT_DOMAINS: &[&str] = &[
    "imagegeneration",
    "videogeneration",
    "3dgeneration",
    "audio",
    "embedding",
];

const HEAVY_ID_MARKS: &[&str] = &["max", "pro", "ultra", "opus", "plus", "thinking"];

const VOLC_AUTH_MARKERS: &[&str] = &[
    "auth",
    "signature",
    "accessdenied",
    "denied",
    "unauthorized",
    "forbidden",
    "credential",
    "invalidaccesskey",
    "token",
];

const MULTIPLIER_KEYS: &[&str] = &[
    "Multiplier",
    "multiplier",
    "CreditMultiplier",
    "credit_multiplier",
    "AfpMultiplier",
    "afp_multiplier",
    "DeductionMultiplier",
    "deduction_multiplier",
];

/// Supplemental MiMo IDs kept here so `registry::MIMO_CLAUDE_MODELS` stays pinned for Oracle.
pub const MIMO_SUPPLEMENTAL_MODELS: &[ClaudeModelOption] = &[
    ClaudeModelOption {
        id: "mimo-v2.6-flash",
        label: "mimo-v2.6-flash · 轻量高速",
        lightweight: true,
    },
    ClaudeModelOption {
        id: "mimo-v2.6-pro-ultraspeed",
        label: "mimo-v2.6-pro-ultraspeed · 高速推理",
        lightweight: false,
    },
];

#[derive(Debug, Clone, PartialEq)]
pub struct CatalogModelEntry {
    pub id: String,
    pub label: String,
    pub lightweight: bool,
    /// Present ONLY when explicitly returned by the server payload (never hardcoded).
    pub multiplier: Option<f64>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ModelListSource {
    LiveOnline,
    LocalCache,
    StaticFallback,
    Empty,
}

impl ModelListSource {
    pub const fn badge_label(self) -> &'static str {
        match self {
            Self::LiveOnline => "实时查询",
            Self::LocalCache => "已缓存",
            Self::StaticFallback | Self::Empty => "内置目录回退",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum CatalogParseError {
    PlanAgreementRequired,
    Auth(String),
    Invalid(String),
}

/// Pure-byte model ID validation (`1..=128`, zero regex crate).
pub fn is_valid_model_id(id: &str) -> bool {
    let bytes = id.as_bytes();
    if bytes.is_empty() || bytes.len() > 128 {
        return false;
    }
    if !bytes[0].is_ascii_alphanumeric() {
        return false;
    }
    bytes[1..].iter().all(|b| {
        b.is_ascii_alphanumeric() || matches!(*b, b'.' | b'_' | b'-' | b':' | b'/' | b'@' | b'+')
    })
}

pub fn strip_endpoint_suffixes(path: &str) -> &str {
    let clean = path.trim_end_matches('/');
    for suffix in TRAILING_ENDPOINT_SUFFIXES {
        if let Some(prefix) = clean.strip_suffix(suffix) {
            return prefix;
        }
    }
    clean
}

fn is_non_chat_boundary_token(tok: &str) -> bool {
    if matches!(tok, "tts" | "asr" | "sora" | "flux" | "embed" | "decision") {
        return true;
    }
    if let Some(rest) = tok.strip_prefix("wan") {
        let rest = rest.strip_prefix('x').unwrap_or(rest);
        return rest.is_empty() || rest.bytes().all(|b| b.is_ascii_digit());
    }
    false
}

/// Pure-byte chat-model filter matching `model_catalog_http.py::is_chat_model`.
pub fn is_chat_model(model_id: &str, item: Option<&Map<String, Value>>) -> bool {
    if let Some(obj) = item {
        if let Some(t) = obj.get("type").and_then(Value::as_str) {
            if NON_CHAT_ITEM_TYPES.contains(&t.trim().to_ascii_lowercase().as_str()) {
                return false;
            }
        }
        let domain = obj
            .get("domain")
            .or_else(|| obj.get("Domain"))
            .and_then(Value::as_str);
        if let Some(d) = domain {
            if NON_CHAT_DOMAINS.contains(&d.trim().to_ascii_lowercase().as_str()) {
                return false;
            }
        }
        if let Some(outputs) = obj
            .get("modalities")
            .and_then(Value::as_object)
            .and_then(|m| m.get("output_modalities"))
            .and_then(Value::as_array)
        {
            let mut has_any = false;
            let mut has_text = false;
            for entry in outputs {
                if let Some(s) = entry.as_str().map(str::trim).filter(|s| !s.is_empty()) {
                    has_any = true;
                    if s.eq_ignore_ascii_case("text") {
                        has_text = true;
                    }
                }
            }
            if has_any && !has_text {
                return false;
            }
        }
    }
    let lowered = model_id.to_ascii_lowercase();
    if NON_CHAT_SUBSTRINGS.iter().any(|m| lowered.contains(m)) {
        return false;
    }
    !lowered
        .split(['-', '_', '/', '.'])
        .filter(|s| !s.is_empty())
        .any(is_non_chat_boundary_token)
}

pub fn looks_like_html(content_type: Option<&str>, body: &[u8]) -> bool {
    if content_type.is_some_and(|ct| ct.to_ascii_lowercase().contains("text/html")) {
        return true;
    }
    let trimmed = body
        .iter()
        .position(|b| !b.is_ascii_whitespace())
        .map(|i| &body[i..])
        .unwrap_or(&[]);
    let head = &trimmed[..trimmed.len().min(16)];
    let lower: Vec<u8> = head.iter().map(u8::to_ascii_lowercase).collect();
    lower.starts_with(b"<!doctype") || lower.starts_with(b"<html")
}

pub fn sanitize_error_snippet(raw: &str, max_chars: usize) -> String {
    let compact = raw.split_whitespace().collect::<Vec<_>>().join(" ");
    compact.chars().take(max_chars).collect()
}

pub(crate) fn is_agreement_required_marker(text: &str) -> bool {
    let lower = text.to_ascii_lowercase();
    lower.contains("plan_agreement_required")
        || lower.contains("agreementrequired")
        || lower.contains("dataauthorization")
}

fn is_volc_auth_error(code: &str) -> bool {
    let lower = code.to_ascii_lowercase();
    !lower.is_empty() && VOLC_AUTH_MARKERS.iter().any(|m| lower.contains(m))
}

pub fn extract_volc_openapi_error(payload: &Map<String, Value>) -> Option<(String, String)> {
    let err = payload
        .get("ResponseMetadata")
        .and_then(Value::as_object)
        .and_then(|m| m.get("Error"))
        .or_else(|| payload.get("Error"))
        .and_then(Value::as_object)?;
    let code = err
        .get("Code")
        .and_then(Value::as_str)
        .map(|s| sanitize_error_snippet(s, 80))
        .unwrap_or_default();
    let msg = err
        .get("Message")
        .and_then(Value::as_str)
        .map(|s| sanitize_error_snippet(s, 120))
        .unwrap_or_default();
    if code.is_empty() && msg.is_empty() {
        None
    } else {
        Some((code, msg))
    }
}

pub fn extract_payload_error(payload: &Map<String, Value>) -> Option<String> {
    if let Some(err) = payload.get("error") {
        if let Some(obj) = err.as_object() {
            let mut parts: Vec<String> = Vec::new();
            for key in ["code", "type", "message", "msg"] {
                if let Some(s) = obj.get(key).and_then(Value::as_str) {
                    let clean = sanitize_error_snippet(s, 120);
                    if !clean.is_empty() && !parts.contains(&clean) {
                        parts.push(clean);
                    }
                }
            }
            if !parts.is_empty() {
                return Some(parts.join(": "));
            }
        } else if let Some(s) = err.as_str() {
            let clean = sanitize_error_snippet(s, 120);
            if !clean.is_empty() {
                return Some(clean);
            }
        }
    }
    if payload.get("success").and_then(Value::as_bool) == Some(false) {
        for key in ["message", "msg"] {
            if let Some(s) = payload.get(key).and_then(Value::as_str) {
                let clean = sanitize_error_snippet(s, 120);
                if !clean.is_empty() {
                    return Some(clean);
                }
            }
        }
    }
    let has_list = ["data", "models", "items"]
        .iter()
        .any(|k| payload.contains_key(*k));
    if !has_list {
        if let Some(code) = payload.get("code") {
            let is_ok = matches!(code.as_i64(), Some(0 | 200))
                || matches!(code.as_str(), Some("0" | "200"));
            if !code.is_null() && !is_ok {
                let code_s = code
                    .as_str()
                    .map(|s| sanitize_error_snippet(s, 80))
                    .unwrap_or_else(|| sanitize_error_snippet(&code.to_string(), 80));
                let msg_s = payload
                    .get("message")
                    .or_else(|| payload.get("msg"))
                    .and_then(Value::as_str)
                    .map(|s| sanitize_error_snippet(s, 120))
                    .unwrap_or_default();
                let raw = if !code_s.is_empty() && !msg_s.is_empty() {
                    format!("{code_s}: {msg_s}")
                } else if !msg_s.is_empty() {
                    msg_s
                } else {
                    code_s
                };
                if !raw.is_empty() {
                    return Some(raw);
                }
            }
        }
    }
    None
}

fn extract_server_multiplier(item: &Map<String, Value>) -> Option<f64> {
    for key in MULTIPLIER_KEYS {
        if let Some(v) = item.get(*key) {
            let num = v
                .as_f64()
                .or_else(|| v.as_str().and_then(|s| s.trim().parse::<f64>().ok()));
            if let Some(n) = num.filter(|n| n.is_finite() && *n > 0.0) {
                return Some(n);
            }
        }
    }
    None
}

fn infer_lightweight(model_id: &str) -> bool {
    let lower = model_id.to_ascii_lowercase();
    !HEAVY_ID_MARKS.iter().any(|m| lower.contains(m))
}

fn build_entry(id: String, item: &Map<String, Value>) -> CatalogModelEntry {
    CatalogModelEntry {
        lightweight: infer_lightweight(&id),
        multiplier: extract_server_multiplier(item),
        label: id.clone(),
        id,
    }
}

pub fn parse_volcengine_plan_models(
    payload: &Value,
    include_auto_alias: bool,
    max_models: usize,
) -> Result<Vec<CatalogModelEntry>, CatalogParseError> {
    let Some(obj) = payload.as_object() else {
        return Err(CatalogParseError::Invalid(
            "火山方舟套餐模型响应不是 JSON 对象".to_string(),
        ));
    };
    if let Some((code, msg)) = extract_volc_openapi_error(obj) {
        if is_agreement_required_marker(&code) || is_agreement_required_marker(&msg) {
            return Err(CatalogParseError::PlanAgreementRequired);
        }
        if is_volc_auth_error(&code) {
            return Err(CatalogParseError::Auth(
                "火山方舟密钥鉴权失败，请检查账号页凭据".to_string(),
            ));
        }
        return Err(CatalogParseError::Invalid(
            crate::hookup::catalog_http::format_volc_api_error(&code, &msg),
        ));
    }
    let result = obj
        .get("Result")
        .map(|v| {
            v.as_object().ok_or_else(|| {
                CatalogParseError::Invalid("火山方舟套餐模型响应缺少 Result 对象".to_string())
            })
        })
        .transpose()?
        .unwrap_or(obj);
    let Some(datas) = result.get("Datas").and_then(Value::as_array) else {
        return Err(CatalogParseError::Invalid(
            "火山方舟套餐模型响应缺少 Datas 数组".to_string(),
        ));
    };
    let mut entries = Vec::new();
    for item_val in datas {
        if entries.len() >= max_models {
            break;
        }
        let Some(item) = item_val.as_object() else {
            continue;
        };
        let raw_id = item
            .get("ModelID")
            .or_else(|| item.get("model_id"))
            .or_else(|| item.get("id"))
            .and_then(Value::as_str);
        let Some(id) = raw_id.map(str::trim).filter(|s| !s.is_empty()) else {
            continue;
        };
        if !is_valid_model_id(id)
            || !is_chat_model(id, Some(item))
            || entries.iter().any(|e: &CatalogModelEntry| e.id == id)
        {
            continue;
        }
        entries.push(build_entry(id.to_string(), item));
    }
    if entries.is_empty() {
        return Err(CatalogParseError::Invalid("模型列表为空".to_string()));
    }
    if include_auto_alias && !entries.iter().any(|e| e.id == "ark-code-latest") {
        entries.insert(
            0,
            CatalogModelEntry {
                id: "ark-code-latest".to_string(),
                label: "ark-code-latest".to_string(),
                lightweight: false,
                multiplier: None,
            },
        );
        if entries.len() > max_models {
            entries.truncate(max_models);
        }
    }
    Ok(entries)
}

pub(crate) fn is_valid_anthropic_cursor(cursor: &str) -> bool {
    (1..=128).contains(&cursor.len())
        && cursor
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b':' | b'-'))
}

pub fn parse_openai_or_anthropic_models(
    payload: &Value,
    max_models: usize,
) -> Result<(Vec<CatalogModelEntry>, Option<String>), CatalogParseError> {
    let Some(obj) = payload.as_object() else {
        return Err(CatalogParseError::Invalid(
            "模型列表响应不是 JSON 对象".to_string(),
        ));
    };
    if let Some(err_msg) = extract_payload_error(obj) {
        if is_agreement_required_marker(&err_msg) {
            return Err(CatalogParseError::PlanAgreementRequired);
        }
        return Err(CatalogParseError::Invalid(
            crate::hookup::catalog_http::format_rest_api_error(&err_msg),
        ));
    }
    let (items, allow_name) = if let Some(v) = obj.get("data") {
        let Some(arr) = v.as_array() else {
            return Err(CatalogParseError::Invalid(
                "模型列表响应缺少 data 数组".to_string(),
            ));
        };
        (arr, false)
    } else if let Some(arr) = obj.get("models").and_then(Value::as_array) {
        (arr, true)
    } else if let Some(arr) = obj.get("items").and_then(Value::as_array) {
        (arr, true)
    } else {
        return Err(CatalogParseError::Invalid(
            "模型列表响应缺少 data 数组".to_string(),
        ));
    };

    let mut entries = Vec::new();
    for item_val in items {
        if entries.len() >= max_models {
            break;
        }
        let Some(item) = item_val.as_object() else {
            continue;
        };
        let raw_id = item.get("id").and_then(Value::as_str).or_else(|| {
            allow_name
                .then(|| item.get("name").and_then(Value::as_str))
                .flatten()
        });
        let Some(id) = raw_id.map(str::trim).filter(|s| !s.is_empty()) else {
            continue;
        };
        if !is_valid_model_id(id)
            || !is_chat_model(id, Some(item))
            || entries.iter().any(|e: &CatalogModelEntry| e.id == id)
        {
            continue;
        }
        entries.push(build_entry(id.to_string(), item));
    }

    let next_cursor = if obj.get("has_more").and_then(Value::as_bool) == Some(true) {
        match obj.get("last_id").and_then(Value::as_str) {
            Some("") | None => None,
            Some(raw) if is_valid_anthropic_cursor(raw) => Some(raw.to_string()),
            Some(_) => {
                return Err(CatalogParseError::Invalid(
                    "模型分页游标包含非法字符".to_string(),
                ));
            }
        }
    } else {
        None
    };
    Ok((entries, next_cursor))
}

fn static_slice_for(provider: &str) -> &'static [ClaudeModelOption] {
    match provider {
        PROVIDER_BAILIAN => BAILIAN_CLAUDE_MODELS,
        PROVIDER_XIAOMI_MIMO => MIMO_CLAUDE_MODELS,
        _ => &[],
    }
}

pub fn static_fallback_models(provider: &str) -> Vec<CatalogModelEntry> {
    let mut out: Vec<CatalogModelEntry> = static_slice_for(provider)
        .iter()
        .map(|o| CatalogModelEntry {
            id: o.id.to_string(),
            label: o.label.to_string(),
            lightweight: o.lightweight,
            multiplier: None,
        })
        .collect();
    if provider == PROVIDER_XIAOMI_MIMO {
        for sup in MIMO_SUPPLEMENTAL_MODELS {
            if !out.iter().any(|e| e.id == sup.id) {
                out.push(CatalogModelEntry {
                    id: sup.id.to_string(),
                    label: sup.label.to_string(),
                    lightweight: sup.lightweight,
                    multiplier: None,
                });
            }
        }
    }
    out
}

pub fn merge_with_static_catalog(
    provider: &str,
    live: Vec<CatalogModelEntry>,
    include_mimo_supplemental: bool,
) -> Vec<CatalogModelEntry> {
    let statics = static_slice_for(provider);
    let mut out = Vec::with_capacity(live.len());
    for opt in statics {
        if let Some(found) = live.iter().find(|e| e.id == opt.id) {
            out.push(CatalogModelEntry {
                id: opt.id.to_string(),
                label: opt.label.to_string(),
                lightweight: opt.lightweight,
                multiplier: found.multiplier,
            });
        }
    }
    if include_mimo_supplemental && provider == PROVIDER_XIAOMI_MIMO {
        for sup in MIMO_SUPPLEMENTAL_MODELS {
            if let Some(found) = live.iter().find(|e| e.id == sup.id) {
                if !out.iter().any(|e| e.id == sup.id) {
                    out.push(CatalogModelEntry {
                        id: sup.id.to_string(),
                        label: sup.label.to_string(),
                        lightweight: sup.lightweight,
                        multiplier: found.multiplier,
                    });
                }
            }
        }
    }
    for entry in live {
        if !out.iter().any(|e| e.id == entry.id) {
            out.push(entry);
        }
    }
    out.truncate(crate::hookup::catalog::CATALOG_MAX_MODELS);
    out
}
