#![forbid(unsafe_code)]

//! Codex CLI configuration writer (`config.toml` comment-preserving text patcher)
//! (parity with `src/token_plan_monitor/core/codex_cli.py`).
//!
//! Security invariant: NEVER reads or writes `~/.codex/auth.json`.

use std::collections::HashSet;
use std::path::{Path, PathBuf};
use std::time::Duration;

use crate::atomic_io::{
    atomic_write_bytes, backup_file, guard_safe_config_path, read_file_bounded,
    with_external_config_lock, BACKUP_KEEP_COUNT, MAX_CONFIG_FILE_BYTES,
};
use crate::error::{CoreError, CoreResult};
use crate::hookup::codex_toml::{filter_or_replace_keys, split_toml_sections, toml_quote};
use crate::hookup::url_util::{
    codex_provider_for_base_url, parse_validated_base_url, require_verified_base_url, unsplit_url,
    MIMO_TOKEN_PLAN_HOSTS,
};
use crate::providers::signing::sha256_hex;
use crate::providers::{PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO};

pub const VALID_WIRE_APIS: &[&str] = &["responses", "chat"];
pub const VALID_AUTH_STYLES: &[&str] = &["bearer", "env_key"];
pub const VALID_REASONING_EFFORTS: &[&str] = &["", "low", "medium", "high"];
const MANAGED_PROVIDER_IDS: &[&str] = &["volcengine", "bailian", "mimo"];

fn is_managed_codex_provider_id(id: &str) -> bool {
    MANAGED_PROVIDER_IDS.contains(&id) || id.starts_with("tpm-")
}
const MANAGED_PROVIDER_KEYS: &[&str] = &[
    "name",
    "base_url",
    "wire_api",
    "requires_openai_auth",
    "experimental_bearer_token",
    "env_key",
];

#[derive(Clone, PartialEq, Eq)]
pub struct CodexApplyRequest {
    pub provider: String,
    pub provider_id: String,
    pub provider_name: String,
    pub base_url: String,
    pub model: String,
    pub wire_api: String,
    pub auth_style: String,
    pub api_key: String,
    pub env_key: String,
    pub reasoning_effort: String,
    pub rewritten_from: Option<String>,
    pub base_url_verified: bool,
}

impl std::fmt::Debug for CodexApplyRequest {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("CodexApplyRequest")
            .field("provider", &self.provider)
            .field("provider_id", &self.provider_id)
            .field("base_url", &self.base_url)
            .field("model", &self.model)
            .field("wire_api", &self.wire_api)
            .field("auth_style", &self.auth_style)
            .field("api_key", &"<redacted>")
            .finish()
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CodexApplyResult {
    pub config_path: PathBuf,
    pub backup_path: Option<PathBuf>,
    pub provider_id: String,
    pub model: String,
    pub wire_api: String,
    pub auth_style: String,
    pub created: bool,
    pub written_digest: String,
    pub restored_default: bool,
}

pub fn resolve_codex_config_path(codex_home: Option<&str>, home: &Path) -> PathBuf {
    let raw = codex_home.map(str::trim).unwrap_or("");
    let root = if raw.is_empty() {
        home.join(".codex")
    } else if raw == "~" {
        home.to_path_buf()
    } else if let Some(rest) = raw.strip_prefix("~/").or_else(|| raw.strip_prefix("~\\")) {
        home.join(rest)
    } else {
        PathBuf::from(raw)
    };
    root.join("config.toml")
}

/// Validate and normalize an OpenAI/Responses Base URL for Codex CLI
/// (exact parity with `core/codex_cli.py::normalize_codex_base_url`).
pub fn normalize_codex_base_url(raw: &str, provider: &str) -> CoreResult<(String, Option<String>)> {
    let (trimmed, parsed) = parse_validated_base_url(raw)?;
    let recognized = codex_provider_for_base_url(&trimmed);
    if let Some(rec) = recognized {
        if rec != provider {
            return Err(CoreError::Validation(
                "Base URL 与所选服务商不匹配".to_string(),
            ));
        }
    }

    let mut path = parsed.path.trim_end_matches('/').to_string();
    let mut rewritten_from: Option<String> = None;
    let host = parsed.hostname.as_deref().unwrap_or("");
    if matches!(host, "127.0.0.1" | "localhost") && path.starts_with("/p/") && path.ends_with("/v1")
    {
        return Ok((trimmed, None));
    }

    for suffix in ["/responses", "/chat/completions"] {
        if let Some(stripped) = path.strip_suffix(suffix) {
            path = stripped.to_string();
            rewritten_from = Some(raw.trim().to_string());
            break;
        }
    }

    if provider == PROVIDER_XIAOMI_MIMO
        && (MIMO_TOKEN_PLAN_HOSTS.contains(&host) || host == "api.xiaomimimo.com")
    {
        if matches!(path.as_str(), "" | "/anthropic") {
            path = "/v1".to_string();
            rewritten_from = Some(raw.trim().to_string());
        }
    } else if provider == PROVIDER_BAILIAN
        && recognized == Some(PROVIDER_BAILIAN)
        && matches!(path.as_str(), "" | "/apps/anthropic")
    {
        path = if host.starts_with("coding") {
            "/v1".to_string()
        } else {
            "/compatible-mode/v1".to_string()
        };
        rewritten_from = Some(raw.trim().to_string());
    } else if provider == PROVIDER_VOLCENGINE
        && recognized == Some(PROVIDER_VOLCENGINE)
        && matches!(path.as_str(), "/api/plan" | "/api/coding")
    {
        path.push_str("/v3");
        rewritten_from = Some(raw.trim().to_string());
    }

    let normalized = unsplit_url(&parsed.scheme, &parsed.netloc, &path, "", "");
    Ok((normalized, rewritten_from))
}

fn render_provider_section(
    provider_id: &str,
    existing_lines: Option<&[String]>,
    request: &CodexApplyRequest,
) -> CoreResult<Vec<String>> {
    let (auth_key, auth_raw) = if request.auth_style == "bearer" {
        ("experimental_bearer_token", request.api_key.as_str())
    } else {
        ("env_key", request.env_key.as_str())
    };
    let managed = vec![
        crate::error::join2("name = ", &toml_quote(&request.provider_name)?),
        crate::error::join2("base_url = ", &toml_quote(&request.base_url)?),
        crate::error::join2("wire_api = ", &toml_quote(&request.wire_api)?),
        "requires_openai_auth = false".to_string(),
        crate::error::join3(auth_key, " = ", &toml_quote(auth_raw)?),
    ];
    let Some(existing) = existing_lines.filter(|s| !s.is_empty()) else {
        let mut section = vec![crate::error::join3("[model_providers.", provider_id, "]")];
        section.extend(managed);
        return Ok(section);
    };

    let removals: HashSet<&str> = MANAGED_PROVIDER_KEYS.iter().copied().collect();
    let mut preserved_tail = filter_or_replace_keys(&existing[1..], &[], &removals, false);
    while preserved_tail.first().is_some_and(|l| l.trim().is_empty()) {
        preserved_tail.remove(0);
    }
    while preserved_tail.last().is_some_and(|l| l.trim().is_empty()) {
        preserved_tail.pop();
    }
    let mut section = vec![existing[0].clone()];
    section.extend(managed);
    section.extend(preserved_tail);
    Ok(section)
}

/// Apply `request` to `original_text` while preserving comments and unrelated tables
/// (exact parity with `core/codex_cli.py::patch_codex_toml`).
#[inline(never)]
pub fn patch_codex_toml(original_text: &str, request: &CodexApplyRequest) -> CoreResult<String> {
    if !VALID_WIRE_APIS.contains(&request.wire_api.as_str()) {
        return Err(CoreError::Validation(crate::error::join2(
            "不支持的 wire_api：",
            &request.wire_api,
        )));
    }
    if !VALID_AUTH_STYLES.contains(&request.auth_style.as_str()) {
        return Err(CoreError::Validation(crate::error::join2(
            "不支持的认证方式：",
            &request.auth_style,
        )));
    }
    if !VALID_REASONING_EFFORTS.contains(&request.reasoning_effort.as_str()) {
        return Err(CoreError::Validation(crate::error::join2(
            "不支持的推理强度：",
            &request.reasoning_effort,
        )));
    }
    if !original_text.trim().is_empty() {
        toml::from_str::<toml::Table>(original_text).map_err(|e| {
            CoreError::Validation(crate::error::join2(
                "Codex 配置文件 TOML 语法无效：",
                &e.to_string(),
            ))
        })?;
    }

    let (root_lines, sections) = split_toml_sections(original_text);
    let mut root_updates = vec![
        ("model_provider", toml_quote(&request.provider_id)?),
        ("model", toml_quote(&request.model)?),
    ];
    let mut root_removals: HashSet<&str> = HashSet::new();
    if !request.reasoning_effort.is_empty() {
        root_updates.push((
            "model_reasoning_effort",
            toml_quote(&request.reasoning_effort)?,
        ));
    } else {
        root_removals.insert("model_reasoning_effort");
    }

    let patched_root = filter_or_replace_keys(&root_lines, &root_updates, &root_removals, true);

    let target_path = vec!["model_providers".to_string(), request.provider_id.clone()];
    let mut found = false;
    let mut patched_sections = Vec::new();
    for (sec_path, sec_lines) in sections {
        if sec_path.as_ref() == Some(&target_path) {
            found = true;
            patched_sections.push(render_provider_section(
                &request.provider_id,
                Some(&sec_lines),
                request,
            )?);
        } else {
            patched_sections.push(sec_lines);
        }
    }
    if !found {
        patched_sections.push(render_provider_section(
            &request.provider_id,
            None,
            request,
        )?);
    }

    let mut parts = Vec::new();
    let root_block = patched_root.join("\n").trim_end_matches('\n').to_string();
    if !root_block.is_empty() {
        parts.push(root_block);
    }
    for sec in patched_sections {
        let sec_block = sec.join("\n").trim_matches('\n').to_string();
        if !sec_block.is_empty() {
            parts.push(sec_block);
        }
    }
    let mut rendered = parts.join("\n\n");
    rendered.push('\n');

    let verified: toml::Table = toml::from_str(&rendered).map_err(|e| {
        CoreError::Validation(crate::error::join2(
            "生成的 Codex TOML 校验失败：",
            &e.to_string(),
        ))
    })?;
    let expected_auth_key = if request.auth_style == "bearer" {
        "experimental_bearer_token"
    } else {
        "env_key"
    };
    let expected_auth_val = if request.auth_style == "bearer" {
        request.api_key.as_str()
    } else {
        request.env_key.as_str()
    };
    let mp = verified
        .get("model_providers")
        .and_then(toml::Value::as_table)
        .and_then(|t| t.get(&request.provider_id))
        .and_then(toml::Value::as_table);

    let ok = verified.get("model_provider").and_then(toml::Value::as_str)
        == Some(request.provider_id.as_str())
        && verified.get("model").and_then(toml::Value::as_str) == Some(request.model.as_str())
        && mp.is_some_and(|m| {
            m.get("base_url").and_then(toml::Value::as_str) == Some(request.base_url.as_str())
                && m.get("wire_api").and_then(toml::Value::as_str)
                    == Some(request.wire_api.as_str())
                && m.get("requires_openai_auth").and_then(toml::Value::as_bool) == Some(false)
                && m.get(expected_auth_key).and_then(toml::Value::as_str) == Some(expected_auth_val)
        });
    if !ok {
        return Err(CoreError::Validation(
            "生成的 Codex TOML 回环校验不一致".to_string(),
        ));
    }
    Ok(rendered)
}

/// Remove top-level `model_provider` (and custom `model` if managed) while preserving all sections.
#[inline(never)]
pub fn patch_restore_openai_default(original_text: &str) -> CoreResult<String> {
    let parsed: toml::Table = if original_text.trim().is_empty() {
        toml::Table::new()
    } else {
        toml::from_str(original_text)
            .map_err(|e| CoreError::Validation(format!("Codex 配置文件 TOML 语法无效：{e}")))?
    };

    let mut removals: HashSet<&str> = HashSet::from(["model_provider"]);
    if parsed
        .get("model_provider")
        .and_then(toml::Value::as_str)
        .is_some_and(is_managed_codex_provider_id)
    {
        removals.insert("model");
    }

    let (root_lines, sections) = split_toml_sections(original_text);
    let cleaned_root = filter_or_replace_keys(&root_lines, &[], &removals, false);

    let mut parts = Vec::new();
    let root_block = cleaned_root.join("\n").trim_end_matches('\n').to_string();
    if !root_block.is_empty() {
        parts.push(root_block);
    }
    for (_, sec) in sections {
        let sec_block = sec.join("\n").trim_matches('\n').to_string();
        if !sec_block.is_empty() {
            parts.push(sec_block);
        }
    }
    let rendered = if parts.is_empty() {
        String::new()
    } else {
        let mut s = parts.join("\n\n");
        s.push('\n');
        s
    };

    let verified: toml::Table = toml::from_str(&rendered).map_err(|e| {
        CoreError::Validation(crate::error::join2(
            "恢复默认后的 TOML 校验失败：",
            &e.to_string(),
        ))
    })?;
    if verified.contains_key("model_provider") {
        return Err(CoreError::Validation(
            "未能移除顶层 model_provider 配置".to_string(),
        ));
    }
    Ok(rendered)
}

fn read_codex_bytes(path: &Path) -> CoreResult<(toml::Table, String, Vec<u8>, String)> {
    guard_safe_config_path(path)?;
    if !path.exists() {
        return Ok((toml::Table::new(), String::new(), Vec::new(), String::new()));
    }
    let raw = read_file_bounded(path, MAX_CONFIG_FILE_BYTES)?;
    let raw_str = std::str::from_utf8(&raw)
        .map_err(|_| CoreError::Validation("Codex 配置文件不是有效的 UTF-8 文本".to_string()))?;
    let text = raw_str.strip_prefix('\u{feff}').unwrap_or(raw_str);
    let parsed: toml::Table = toml::from_str(text)
        .map_err(|e| CoreError::Validation(format!("Codex 配置文件 TOML 语法无效：{e}")))?;
    let digest = sha256_hex(&raw);
    Ok((parsed, text.to_string(), raw, digest))
}

#[inline(never)]
pub fn apply_codex_request(
    data_dir: &Path,
    config_path: &Path,
    request: &CodexApplyRequest,
    now_secs: f64,
    expected_version: Option<&str>,
) -> CoreResult<CodexApplyResult> {
    require_verified_base_url(&request.base_url, request.base_url_verified, "Codex")?;
    with_external_config_lock(data_dir, config_path, Duration::from_secs(10), |_| {
        let (_doc, current_text, raw_bytes, current_digest) = read_codex_bytes(config_path)?;
        if let Some(expected) = expected_version {
            if expected != current_digest {
                return Err(CoreError::Validation(
                    "Codex 配置文件刚刚被其他程序修改，请重新确认后再写入".to_string(),
                ));
            }
        }
        let created = current_digest.is_empty();
        let patched = patch_codex_toml(&current_text, request)?;
        let encoded = patched.as_bytes();
        let backup_path = if !created {
            backup_file(config_path, now_secs, Some(&raw_bytes), BACKUP_KEEP_COUNT)?
        } else {
            None
        };
        atomic_write_bytes(config_path, encoded, true)?;
        Ok(CodexApplyResult {
            config_path: config_path.to_path_buf(),
            backup_path,
            provider_id: request.provider_id.clone(),
            model: request.model.clone(),
            wire_api: request.wire_api.clone(),
            auth_style: request.auth_style.clone(),
            created,
            written_digest: sha256_hex(encoded),
            restored_default: false,
        })
    })
}

#[inline(never)]
pub fn restore_codex_openai_default(
    data_dir: &Path,
    config_path: &Path,
    now_secs: f64,
    expected_version: Option<&str>,
) -> CoreResult<CodexApplyResult> {
    with_external_config_lock(data_dir, config_path, Duration::from_secs(10), |_| {
        let (doc, current_text, raw_bytes, current_digest) = read_codex_bytes(config_path)?;
        if let Some(expected) = expected_version {
            if expected != current_digest {
                return Err(CoreError::Validation(
                    "Codex 配置文件刚刚被其他程序修改，请重新确认后再操作".to_string(),
                ));
            }
        }
        if current_digest.is_empty() {
            return Ok(CodexApplyResult {
                config_path: config_path.to_path_buf(),
                backup_path: None,
                provider_id: "openai".to_string(),
                model: String::new(),
                wire_api: "responses".to_string(),
                auth_style: "openai".to_string(),
                created: false,
                written_digest: String::new(),
                restored_default: true,
            });
        }
        let patched = patch_restore_openai_default(&current_text)?;
        let encoded = patched.as_bytes();
        let backup_path = backup_file(config_path, now_secs, Some(&raw_bytes), BACKUP_KEEP_COUNT)?;
        atomic_write_bytes(config_path, encoded, true)?;
        let was_managed = doc
            .get("model_provider")
            .and_then(toml::Value::as_str)
            .is_some_and(is_managed_codex_provider_id);
        let model = if was_managed {
            String::new()
        } else {
            doc.get("model")
                .and_then(toml::Value::as_str)
                .unwrap_or("")
                .to_string()
        };
        Ok(CodexApplyResult {
            config_path: config_path.to_path_buf(),
            backup_path,
            provider_id: "openai".to_string(),
            model,
            wire_api: "responses".to_string(),
            auth_style: "openai".to_string(),
            created: false,
            written_digest: sha256_hex(encoded),
            restored_default: true,
        })
    })
}
