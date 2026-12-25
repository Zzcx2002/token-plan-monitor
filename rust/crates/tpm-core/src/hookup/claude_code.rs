#![forbid(unsafe_code)]

//! Claude Code configuration writer (`settings.json` + `.claude.json` onboarding)
//! (parity with `src/token_plan_monitor/core/claude_code.py`).

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::time::Duration;

use serde_json::{Map, Value};

use crate::atomic_io::{
    atomic_write_bytes, backup_file, guard_safe_config_path, read_file_bounded,
    with_external_config_lock, BACKUP_KEEP_COUNT, MAX_CONFIG_FILE_BYTES,
};
use crate::error::{CoreError, CoreResult};
use crate::hookup::url_util::{
    parse_validated_base_url, provider_for_base_url, require_verified_base_url, unsplit_url,
    MIMO_TOKEN_PLAN_HOSTS,
};
use crate::providers::signing::sha256_hex;
use crate::providers::{PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO};

pub const ENV_BASE_URL: &str = "ANTHROPIC_BASE_URL";
pub const ENV_AUTH_TOKEN: &str = "ANTHROPIC_AUTH_TOKEN";
pub const ENV_MODEL: &str = "ANTHROPIC_MODEL";
pub const ENV_SUBAGENT: &str = "CLAUDE_CODE_SUBAGENT_MODEL";
pub const ENV_AUTO_MODE: &str = "CLAUDE_CODE_AUTO_MODE_MODEL";
pub const ENV_SHADOWING_KEY: &str = "ANTHROPIC_API_KEY";

pub const ANTHROPIC_PATH: &str = "/apps/anthropic";

pub const ALL_TIER_KEYS: &[&str] = &[
    "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "ANTHROPIC_DEFAULT_SONNET_MODEL",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL",
    ENV_SUBAGENT,
];

const ARK_PLAN_URLS: &[&str] = &[
    "https://ark.cn-beijing.volces.com/api/plan",
    "https://ark.cn-beijing.volces.com/api/coding",
];
const REWRITABLE_HOSTS: &[&str] = &["dashscope", "maas.aliyuncs.com", "token-plan"];

#[derive(Clone, PartialEq, Eq)]
pub struct ClaudeApplyRequest {
    pub provider: String,
    pub base_url: String,
    pub model: String,
    pub api_key: String,
    pub rewritten_from: Option<String>,
    pub base_url_verified: bool,
    pub auto_mode_model: String,
    pub auto_mode_model_lightweight: bool,
    pub subagent_model: String,
}

impl std::fmt::Debug for ClaudeApplyRequest {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("ClaudeApplyRequest")
            .field("provider", &self.provider)
            .field("base_url", &self.base_url)
            .field("model", &self.model)
            .field("api_key", &"<redacted>")
            .field("auto_mode_model", &self.auto_mode_model)
            .field("subagent_model", &self.subagent_model)
            .finish()
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EnvPatch {
    pub set: BTreeMap<String, String>,
    pub add_if_absent: BTreeMap<String, String>,
    pub remove: Vec<String>,
    pub top_level_model: String,
    pub tier_for_alias: Option<&'static str>,
    pub auto_mode_model: String,
    pub subagent_model: String,
}

impl EnvPatch {
    pub fn touched_env_keys(&self) -> Vec<&str> {
        let mut keys: Vec<&str> = self.set.keys().map(String::as_str).collect();
        keys.extend(self.add_if_absent.keys().map(String::as_str));
        keys.extend(self.remove.iter().map(String::as_str));
        keys
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ClaudeApplyResult {
    pub settings_path: PathBuf,
    pub backup_path: Option<PathBuf>,
    pub set_keys: Vec<String>,
    pub added_keys: Vec<String>,
    pub removed_keys: Vec<String>,
    pub preserved_env_keys: usize,
    pub created: bool,
    pub written_digest: String,
}

pub fn is_absent(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) => true,
        Some(Value::String(s)) => s.trim().is_empty(),
        _ => false,
    }
}

fn replace_compatible_mode_path(path: &str) -> String {
    let Some(idx) = path.find("/compatible-mode") else {
        return path.to_string();
    };
    let mut end = idx + "/compatible-mode".len();
    let tail = &path[end..];
    if let Some(after_v) = tail.strip_prefix("/v") {
        let digit_len = after_v.bytes().take_while(|b| b.is_ascii_digit()).count();
        if digit_len > 0 {
            end += 2 + digit_len;
        }
    }
    let mut replaced = String::with_capacity(path.len());
    replaced.push_str(&path[..idx]);
    replaced.push_str(ANTHROPIC_PATH);
    replaced.push_str(&path[end..]);
    replaced.trim_end_matches('/').to_string()
}

/// Normalize a Claude Code Anthropic-compatible Base URL
/// (exact parity with `core/claude_code.py::normalize_base_url`).
pub fn normalize_claude_base_url(
    raw: &str,
    provider: &str,
) -> CoreResult<(String, Option<String>)> {
    let (trimmed, parsed) = parse_validated_base_url(raw)?;
    if let Some(recognized) = provider_for_base_url(&trimmed) {
        if recognized != provider {
            return Err(CoreError::Validation(
                "Base URL 与所选服务商不匹配".to_string(),
            ));
        }
    }

    let host = parsed.hostname.as_deref().unwrap_or("");
    let path_no_slash = parsed.path.trim_end_matches('/');
    if matches!(host, "127.0.0.1" | "localhost")
        && parsed.path.starts_with("/p/")
        && path_no_slash.ends_with("/anthropic")
    {
        return Ok((trimmed, None));
    }

    if provider == PROVIDER_VOLCENGINE && ARK_PLAN_URLS.contains(&trimmed.as_str()) {
        return Ok((trimmed, None));
    }
    if provider == PROVIDER_XIAOMI_MIMO {
        if path_no_slash.ends_with("/anthropic") {
            return Ok((trimmed, None));
        }
        if MIMO_TOKEN_PLAN_HOSTS.contains(&host)
            && matches!(parsed.path.as_str(), "" | "/" | "/v1" | "/v1/")
        {
            return Ok((
                unsplit_url(&parsed.scheme, &parsed.netloc, "/anthropic", "", ""),
                Some(raw.trim().to_string()),
            ));
        }
        return Err(CoreError::Validation(format!(
            "Claude Code 需要 Anthropic 兼容地址，收到的是 {trimmed}；请使用以 /anthropic 结尾的地址"
        )));
    }
    if parsed.path.contains(ANTHROPIC_PATH) {
        return Ok((trimmed, None));
    }
    if provider == PROVIDER_BAILIAN && parsed.path.contains("/compatible-mode") {
        let new_path = replace_compatible_mode_path(&parsed.path);
        return Ok((
            unsplit_url(&parsed.scheme, &parsed.netloc, &new_path, "", ""),
            Some(raw.trim().to_string()),
        ));
    }
    if provider == PROVIDER_BAILIAN
        && REWRITABLE_HOSTS.iter().any(|part| host.contains(part))
        && matches!(parsed.path.as_str(), "" | "/")
    {
        return Ok((
            unsplit_url(&parsed.scheme, &parsed.netloc, ANTHROPIC_PATH, "", ""),
            Some(raw.trim().to_string()),
        ));
    }
    if provider == PROVIDER_VOLCENGINE {
        return Err(CoreError::Validation(
            "请选择方舟套餐对应的 Anthropic 地址，或填写兼容代理地址".to_string(),
        ));
    }
    Err(CoreError::Validation(format!(
        "Claude Code 需要 Anthropic 兼容地址，收到的是 {trimmed}；请使用以 {ANTHROPIC_PATH} 结尾的地址"
    )))
}

pub fn resolve_tier_key(model_value: Option<&Value>) -> Option<&'static str> {
    let s = model_value?.as_str()?.trim().to_ascii_lowercase();
    match s.as_str() {
        "opus" => Some("ANTHROPIC_DEFAULT_OPUS_MODEL"),
        "sonnet" => Some("ANTHROPIC_DEFAULT_SONNET_MODEL"),
        "haiku" => Some("ANTHROPIC_DEFAULT_HAIKU_MODEL"),
        _ => None,
    }
}

pub fn compute_env_patch(
    request: &ClaudeApplyRequest,
    current_document: Option<&Map<String, Value>>,
) -> EnvPatch {
    let empty = Map::new();
    let doc = current_document.unwrap_or(&empty);
    let env = doc.get("env").and_then(Value::as_object).unwrap_or(&empty);

    let mut set = BTreeMap::new();
    set.insert(ENV_BASE_URL.to_string(), request.base_url.clone());
    set.insert(ENV_AUTH_TOKEN.to_string(), request.api_key.clone());
    set.insert(ENV_MODEL.to_string(), request.model.clone());

    let alias_tier = resolve_tier_key(doc.get("model"));
    if let Some(tier) = alias_tier {
        set.insert(tier.to_string(), request.model.clone());
    }
    if !request.subagent_model.is_empty() {
        set.insert(ENV_SUBAGENT.to_string(), request.subagent_model.clone());
    }

    let mut add_if_absent = BTreeMap::new();
    for &key in ALL_TIER_KEYS {
        if !set.contains_key(key) && is_absent(env.get(key)) {
            add_if_absent.insert(key.to_string(), request.model.clone());
        }
    }

    if !request.auto_mode_model.is_empty() {
        set.insert(ENV_AUTO_MODE.to_string(), request.auto_mode_model.clone());
    }

    let mut remove = Vec::new();
    if env.contains_key(ENV_SHADOWING_KEY) {
        remove.push(ENV_SHADOWING_KEY.to_string());
    }

    EnvPatch {
        set,
        add_if_absent,
        remove,
        top_level_model: request.model.clone(),
        tier_for_alias: alias_tier,
        auto_mode_model: request.auto_mode_model.clone(),
        subagent_model: request.subagent_model.clone(),
    }
}

#[inline(never)]
pub fn merge_settings(document: &Map<String, Value>, patch: &EnvPatch) -> Map<String, Value> {
    let mut merged = document.clone();
    let mut env = merged
        .get("env")
        .and_then(Value::as_object)
        .cloned()
        .unwrap_or_default();

    for (k, v) in &patch.set {
        env.insert(k.clone(), Value::String(v.clone()));
    }
    for (k, v) in &patch.add_if_absent {
        if is_absent(env.get(k)) {
            env.insert(k.clone(), Value::String(v.clone()));
        }
    }
    for k in &patch.remove {
        env.remove(k);
    }

    merged.insert("env".to_string(), Value::Object(env));
    merged.insert(
        "model".to_string(),
        Value::String(patch.top_level_model.clone()),
    );
    merged
}

/// Remove `//` and `/* */` comments and trailing commas from JSONC, preserving string literals.
#[inline(never)]
pub fn strip_jsonc(text: &str) -> CoreResult<String> {
    let chars: Vec<char> = text.chars().collect();
    let len = chars.len();
    let mut uncommented = String::with_capacity(text.len());
    let mut i = 0;
    let mut in_string = false;

    while i < len {
        let ch = chars[i];
        let nxt = if i + 1 < len {
            Some(chars[i + 1])
        } else {
            None
        };
        if in_string {
            uncommented.push(ch);
            if ch == '\\' {
                if let Some(n) = nxt {
                    uncommented.push(n);
                }
                i += 2;
                continue;
            }
            if ch == '"' {
                in_string = false;
            }
            i += 1;
            continue;
        }
        if ch == '"' {
            in_string = true;
            uncommented.push(ch);
            i += 1;
            continue;
        }
        if ch == '/' && nxt == Some('/') {
            while i < len && chars[i] != '\n' {
                i += 1;
            }
            continue;
        }
        if ch == '/' && nxt == Some('*') {
            i += 2;
            let mut closed = false;
            while i + 1 < len {
                if chars[i] == '*' && chars[i + 1] == '/' {
                    i += 2;
                    closed = true;
                    break;
                }
                i += 1;
            }
            if !closed {
                return Err(CoreError::Validation(
                    "JSON 块注释未闭合（缺少 */）".to_string(),
                ));
            }
            continue;
        }
        uncommented.push(ch);
        i += 1;
    }

    let cchars: Vec<char> = uncommented.chars().collect();
    let clen = cchars.len();
    let mut output = String::with_capacity(uncommented.len());
    let mut idx = 0;
    in_string = false;
    while idx < clen {
        let ch = cchars[idx];
        if in_string {
            output.push(ch);
            if ch == '\\' {
                if idx + 1 < clen {
                    output.push(cchars[idx + 1]);
                }
                idx += 2;
                continue;
            }
            if ch == '"' {
                in_string = false;
            }
            idx += 1;
            continue;
        }
        if ch == '"' {
            in_string = true;
            output.push(ch);
            idx += 1;
            continue;
        }
        if ch == ',' {
            let mut look = idx + 1;
            while look < clen && cchars[look].is_whitespace() {
                look += 1;
            }
            if look < clen && matches!(cchars[look], '}' | ']') {
                idx += 1;
                continue;
            }
        }
        output.push(ch);
        idx += 1;
    }
    Ok(output)
}

pub fn parse_settings_document(text: &str, stripped: bool) -> CoreResult<Map<String, Value>> {
    let source = if stripped {
        text.to_string()
    } else {
        strip_jsonc(text)?
    };
    let val: Value = serde_json::from_str(&source)
        .map_err(|_| CoreError::Validation("settings.json 不是有效的 JSON 对象".to_string()))?;
    match val {
        Value::Object(map) => Ok(map),
        _ => Err(CoreError::Validation(
            "settings.json 顶层必须是 JSON 对象".to_string(),
        )),
    }
}

pub fn resolve_settings_path(claude_config_dir: Option<&str>, home: &Path) -> PathBuf {
    let cfg = claude_config_dir.map(str::trim).unwrap_or("");
    let base = if cfg.is_empty() {
        home.join(".claude")
    } else if cfg == "~" {
        home.to_path_buf()
    } else if let Some(rest) = cfg.strip_prefix("~/").or_else(|| cfg.strip_prefix("~\\")) {
        home.join(rest)
    } else {
        PathBuf::from(cfg)
    };
    base.join("settings.json")
}

pub fn resolve_onboarding_path(home: &Path) -> PathBuf {
    home.join(".claude.json")
}

type JsonMap = Map<String, Value>;
type ReadDocBytes = (Option<JsonMap>, bool, String, Option<Vec<u8>>);
type ReadDocVersion = (Option<JsonMap>, bool, String);
type OnboardingDoc = (JsonMap, Option<Vec<u8>>);

pub(crate) fn read_document_bytes(path: &Path) -> CoreResult<ReadDocBytes> {
    guard_safe_config_path(path)?;
    if !path.exists() {
        return Ok((None, false, String::new(), None));
    }
    let raw = read_file_bounded(path, MAX_CONFIG_FILE_BYTES)?;
    let raw_str = std::str::from_utf8(&raw)
        .map_err(|_| CoreError::Validation(format!("无法读取 {}", path.display())))?;
    let text = raw_str.strip_prefix('\u{feff}').unwrap_or(raw_str);
    let stripped = strip_jsonc(text)?;
    let had_comments = stripped != text;
    let doc = parse_settings_document(&stripped, true)?;
    let digest = sha256_hex(&raw);
    Ok((Some(doc), had_comments, digest, Some(raw)))
}

pub fn read_document_version(path: &Path) -> CoreResult<ReadDocVersion> {
    let (doc, had_comments, digest, _) = read_document_bytes(path)?;
    Ok((doc, had_comments, digest))
}

pub(crate) fn encode_pretty_json(doc: &Map<String, Value>) -> CoreResult<Vec<u8>> {
    let mut text = serde_json::to_string_pretty(&Value::Object(doc.clone()))?;
    text.push('\n');
    Ok(text.into_bytes())
}

/// Read -> validate -> patch -> backup -> atomic write for `settings.json`.
#[inline(never)]
pub fn apply_claude_request(
    data_dir: &Path,
    request: &ClaudeApplyRequest,
    settings_path: &Path,
    now_secs: f64,
    expected_version: Option<&str>,
) -> CoreResult<ClaudeApplyResult> {
    if request.api_key.trim().is_empty() {
        return Err(CoreError::Validation("API Key 不能为空".to_string()));
    }
    require_verified_base_url(&request.base_url, request.base_url_verified, "Claude Code")?;
    with_external_config_lock(data_dir, settings_path, Duration::from_secs(10), |_| {
        let (doc_opt, had_comments, mut digest, raw_bytes) = read_document_bytes(settings_path)?;
        if let Some(expected) = expected_version {
            if expected != digest {
                return Err(CoreError::Validation(
                    "配置已被其他程序修改，请重新查看并确认".to_string(),
                ));
            }
        }
        if let Some(ref doc) = doc_opt {
            if let Some(env_val) = doc.get("env") {
                if !env_val.is_object() {
                    return Err(CoreError::Validation(
                        "settings.json 的 env 不是 JSON 对象".to_string(),
                    ));
                }
            }
        }
        let patch = compute_env_patch(request, doc_opt.as_ref());
        let created = doc_opt.is_none();
        let empty = Map::new();
        let merged = merge_settings(doc_opt.as_ref().unwrap_or(&empty), &patch);

        let unchanged =
            expected_version.is_some() && doc_opt.as_ref() == Some(&merged) && !had_comments;
        let mut backup_path = None;
        if !unchanged {
            if let Some(ref raw) = raw_bytes {
                backup_path = backup_file(settings_path, now_secs, Some(raw), BACKUP_KEEP_COUNT)?;
            }
            let payload = encode_pretty_json(&merged)?;
            atomic_write_bytes(settings_path, &payload, true)?;
            digest = sha256_hex(&payload);
        }

        let touched = patch.touched_env_keys();
        let preserved_env_keys = merged
            .get("env")
            .and_then(Value::as_object)
            .map(|e| e.keys().filter(|k| !touched.contains(&k.as_str())).count())
            .unwrap_or(0);

        Ok(ClaudeApplyResult {
            settings_path: settings_path.to_path_buf(),
            backup_path,
            set_keys: patch.set.keys().cloned().collect(),
            added_keys: patch.add_if_absent.keys().cloned().collect(),
            removed_keys: patch.remove,
            preserved_env_keys,
            created,
            written_digest: digest,
        })
    })
}

fn read_onboarding_doc(path: &Path) -> Option<OnboardingDoc> {
    if !path.exists() {
        return Some((Map::new(), None));
    }
    let raw = read_file_bounded(path, MAX_CONFIG_FILE_BYTES).ok()?;
    let text = std::str::from_utf8(&raw).ok()?;
    let trimmed = text.strip_prefix('\u{feff}').unwrap_or(text);
    let Value::Object(map) = serde_json::from_str::<Value>(trimmed).ok()? else {
        return None;
    };
    Some((map, Some(raw)))
}

/// Set `hasCompletedOnboarding: true` in `.claude.json` without overwriting corrupt files.
pub fn mark_onboarding_completed(data_dir: &Path, claude_json_path: &Path, now_secs: f64) -> bool {
    if guard_safe_config_path(claude_json_path).is_err() {
        return false;
    }
    match read_onboarding_doc(claude_json_path) {
        None => return false,
        Some((doc, _))
            if doc.get("hasCompletedOnboarding").and_then(Value::as_bool) == Some(true) =>
        {
            return true;
        }
        _ => {}
    }
    let res =
        with_external_config_lock(data_dir, claude_json_path, Duration::from_secs(10), |_| {
            let Some((mut doc, raw_opt)) = read_onboarding_doc(claude_json_path) else {
                return Ok(false);
            };
            if doc.get("hasCompletedOnboarding").and_then(Value::as_bool) == Some(true) {
                return Ok(true);
            }
            doc.insert("hasCompletedOnboarding".to_string(), Value::Bool(true));
            if let Some(ref raw) = raw_opt {
                backup_file(claude_json_path, now_secs, Some(raw), BACKUP_KEEP_COUNT)?;
            }
            let payload = encode_pretty_json(&doc)?;
            atomic_write_bytes(claude_json_path, &payload, true)?;
            Ok(true)
        });
    res.unwrap_or(false)
}
