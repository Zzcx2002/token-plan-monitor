#![forbid(unsafe_code)]

//! Zero-YAML-library Rung-3 configuration patcher for Hermes Agent (`config.yaml`)
//! (parity with `src/token_plan_monitor/core/hermes_cli.py`).
//!
//! Security invariant: preserves comments and nested indentation, strips legacy
//! `model.{base_url,api_key,api_mode}`, and NEVER reads or writes `.env`.

use std::path::{Path, PathBuf};
use std::time::Duration;

use serde_json::Value;

use crate::atomic_io::{
    atomic_write_bytes, backup_file, guard_safe_config_path, read_file_bounded,
    with_external_config_lock, BACKUP_KEEP_COUNT, MAX_CONFIG_FILE_BYTES,
};
use crate::error::{CoreError, CoreResult};
use crate::hookup::claude_code::ANTHROPIC_PATH;
use crate::hookup::codex_cli::normalize_codex_base_url;
pub use crate::hookup::hermes_yaml::read_hermes_config;
use crate::hookup::hermes_yaml::{
    is_valid_slug, match_child_key, match_top_key, parse_yaml_scalar, patch_mapping_block,
    split_provider_subs, split_sub_trivia, split_top_blocks, split_trivia, strip_inline_comment,
    upsert_top_block, yaml_str,
};
use crate::hookup::url_util::{
    codex_provider_for_base_url, is_valid_env_key, parse_validated_base_url, provider_for_base_url,
    require_verified_base_url, unsplit_url, MIMO_TOKEN_PLAN_HOSTS,
};
use crate::providers::signing::sha256_hex;
use crate::providers::{PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO};

pub const HERMES_CUSTOM_PROVIDER_SLUG: &str = "tpm-custom";
pub const HERMES_MANAGED_PREFIX: &str = "tpm-";
pub const VALID_HERMES_API_MODES: &[&str] =
    &["chat_completions", "codex_responses", "anthropic_messages"];
pub const VALID_HERMES_AUTH_STYLES: &[&str] = &["api_key", "env_key"];
pub const VALID_HERMES_REASONING_EFFORTS: &[&str] = &["", "low", "medium", "high"];
const MODEL_STRIP_KEYS: &[&str] = &["base_url", "api_key", "api_mode"];

#[derive(Clone, PartialEq, Eq)]
pub struct HermesApplyRequest {
    pub provider: String,
    pub slug: String,
    pub provider_name: String,
    pub base_url: String,
    pub model: String,
    pub api_mode: String,
    pub auth_style: String,
    pub api_key: String,
    pub env_key: String,
    pub reasoning_effort: String,
    pub rewritten_from: Option<String>,
    pub base_url_verified: bool,
}

impl std::fmt::Debug for HermesApplyRequest {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("HermesApplyRequest")
            .field("provider", &self.provider)
            .field("slug", &self.slug)
            .field("base_url", &self.base_url)
            .field("model", &self.model)
            .field("api_mode", &self.api_mode)
            .field("auth_style", &self.auth_style)
            .field("api_key", &"<redacted>")
            .finish()
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HermesApplyResult {
    pub config_path: PathBuf,
    pub backup_path: Option<PathBuf>,
    pub slug: String,
    pub model: String,
    pub api_mode: String,
    pub auth_style: String,
    pub created: bool,
    pub written_digest: String,
    pub restored_default: bool,
}

pub fn hermes_provider_slug(provider: &str) -> &'static str {
    match provider {
        PROVIDER_VOLCENGINE => "tpm-volcengine",
        PROVIDER_BAILIAN => "tpm-bailian",
        PROVIDER_XIAOMI_MIMO => "tpm-mimo",
        _ => HERMES_CUSTOM_PROVIDER_SLUG,
    }
}

pub fn resolve_hermes_config_path(
    hermes_home: Option<&str>,
    local_app_data: Option<&str>,
    home: &Path,
    is_windows: bool,
) -> PathBuf {
    if let Some(raw) = hermes_home.map(str::trim).filter(|s| !s.is_empty()) {
        return expand_tilde(raw, home).join("config.yaml");
    }
    if is_windows {
        let base = local_app_data
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .map(|s| expand_tilde(s, home))
            .unwrap_or_else(|| home.join("AppData").join("Local"));
        return base.join("hermes").join("config.yaml");
    }
    home.join(".hermes").join("config.yaml")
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

pub fn normalize_hermes_base_url(
    raw: &str,
    provider: &str,
    api_mode: &str,
) -> CoreResult<(String, Option<String>)> {
    if api_mode != "anthropic_messages" {
        return normalize_codex_base_url(raw, provider);
    }
    let (trimmed, parsed) = parse_validated_base_url(raw)?;
    let recognized =
        provider_for_base_url(&trimmed).or_else(|| codex_provider_for_base_url(&trimmed));
    if let Some(rec) = recognized {
        if rec != provider {
            return Err(CoreError::Validation(
                "Base URL 与所选服务商不匹配".to_string(),
            ));
        }
    }
    let mut path = parsed.path.trim_end_matches('/').to_string();
    let mut rewritten: Option<String> = None;
    for suffix in ["/v1/messages", "/messages"] {
        if let Some(stripped) = path.strip_suffix(suffix) {
            path = stripped.to_string();
            rewritten = Some(raw.trim().to_string());
            break;
        }
    }
    let host = parsed.hostname.as_deref().unwrap_or("");
    if provider == PROVIDER_XIAOMI_MIMO
        && (MIMO_TOKEN_PLAN_HOSTS.contains(&host) || host == "api.xiaomimimo.com")
        && matches!(path.as_str(), "" | "/v1")
    {
        path = "/anthropic".to_string();
        rewritten = Some(raw.trim().to_string());
    } else if provider == PROVIDER_BAILIAN
        && recognized == Some(PROVIDER_BAILIAN)
        && matches!(path.as_str(), "" | "/compatible-mode/v1" | "/v1")
    {
        path = ANTHROPIC_PATH.to_string();
        rewritten = Some(raw.trim().to_string());
    } else if provider == PROVIDER_VOLCENGINE
        && recognized == Some(PROVIDER_VOLCENGINE)
        && matches!(path.as_str(), "/api/plan/v3" | "/api/coding/v3")
    {
        path = path.trim_end_matches("/v3").to_string();
        rewritten = Some(raw.trim().to_string());
    }
    Ok((
        unsplit_url(&parsed.scheme, &parsed.netloc, &path, "", ""),
        rewritten,
    ))
}

fn validate_request(req: &HermesApplyRequest) -> CoreResult<()> {
    if !is_valid_slug(&req.slug) || req.slug == "custom" {
        return Err(CoreError::Validation(format!(
            "无效的 Hermes Provider 标识：{}",
            req.slug
        )));
    }
    if !VALID_HERMES_API_MODES.contains(&req.api_mode.as_str())
        || !VALID_HERMES_AUTH_STYLES.contains(&req.auth_style.as_str())
        || !VALID_HERMES_REASONING_EFFORTS.contains(&req.reasoning_effort.as_str())
        || req.model.trim().is_empty()
    {
        return Err(CoreError::Validation(
            "Hermes 模型、api_mode、认证方式或 reasoning_effort 无效".to_string(),
        ));
    }
    parse_validated_base_url(&req.base_url)?;
    if req.auth_style == "api_key" {
        if req.api_key.trim().is_empty() {
            return Err(CoreError::Validation("API Key 不能为空".to_string()));
        }
    } else if !is_valid_env_key(req.env_key.trim()) {
        return Err(CoreError::Validation("环境变量名格式无效".to_string()));
    }
    Ok(())
}

fn render_provider_entry(req: &HermesApplyRequest, indent: &str) -> CoreResult<Vec<String>> {
    let ch = format!("{indent}  ");
    let auth = if req.auth_style == "api_key" {
        format!("{ch}api_key: {}", yaml_str(&req.api_key)?)
    } else {
        format!("{ch}key_env: {}", yaml_str(req.env_key.trim())?)
    };
    let display_name = if req.provider_name.is_empty() {
        &req.slug
    } else {
        &req.provider_name
    };
    Ok(vec![
        format!("{indent}{}:", req.slug),
        format!("{ch}name: {}", yaml_str(display_name)?),
        format!("{ch}base_url: {}", yaml_str(&req.base_url)?),
        format!("{ch}api_mode: {}", yaml_str(&req.api_mode)?),
        format!("{ch}default_model: {}", yaml_str(&req.model)?),
        auth,
    ])
}

fn patch_providers_block(
    lines: Option<&[String]>,
    req: &HermesApplyRequest,
) -> CoreResult<Vec<String>> {
    let Some(lines) = lines else {
        let mut out = vec!["providers:".to_string()];
        out.extend(render_provider_entry(req, "  ")?);
        return Ok(out);
    };
    let (body, trivia) = split_trivia(lines);
    let (indent, subs) = split_provider_subs(body)?;
    let rendered = render_provider_entry(req, &indent)?;
    let mut out = vec!["providers:".to_string()];
    let mut replaced = false;
    for (slug, seg) in subs {
        if slug.as_deref() == Some(req.slug.as_str()) {
            let (_, seg_trivia) = split_sub_trivia(&seg);
            if !replaced {
                out.extend(rendered.iter().cloned());
                replaced = true;
            }
            out.extend(seg_trivia.iter().cloned());
        } else {
            out.extend(seg);
        }
    }
    if !replaced {
        out.extend(rendered);
    }
    out.extend(trivia.iter().cloned());
    Ok(out)
}

/// Produce patched `config.yaml` text preserving comments, indentation, and line endings
/// (exact parity with `core/hermes_cli.py::plan_hermes_patch`).
#[inline(never)]
pub fn plan_hermes_patch(current_text: &str, request: &HermesApplyRequest) -> CoreResult<String> {
    validate_request(request)?;
    let nl = if current_text.contains("\r\n") {
        "\r\n"
    } else {
        "\n"
    };
    let (preamble, mut blocks) = split_top_blocks(current_text);
    let prov_existing = blocks
        .iter()
        .find(|(k, _)| k == "providers")
        .map(|(_, l)| l.clone());
    let model_existing = blocks
        .iter()
        .find(|(k, _)| k == "model")
        .map(|(_, l)| l.clone());
    let agent_existing = blocks
        .iter()
        .find(|(k, _)| k == "agent")
        .map(|(_, l)| l.clone());

    let new_provs = patch_providers_block(prov_existing.as_deref(), request)?;
    upsert_top_block(&mut blocks, "providers", new_provs);

    let new_model = patch_mapping_block(
        "model",
        model_existing.as_deref(),
        &[("provider", &request.slug), ("default", &request.model)],
        MODEL_STRIP_KEYS,
    )?;
    upsert_top_block(&mut blocks, "model", new_model);

    if !request.reasoning_effort.is_empty() {
        let new_agent = patch_mapping_block(
            "agent",
            agent_existing.as_deref(),
            &[("reasoning_effort", &request.reasoning_effort)],
            &[],
        )?;
        upsert_top_block(&mut blocks, "agent", new_agent);
    }

    let mut all_lines = preamble;
    for (_, seg) in blocks {
        all_lines.extend(seg);
    }
    let patched = format!("{}{nl}", all_lines.join(nl));

    let verified = read_hermes_config(&patched);
    let vm = verified.get("model").and_then(Value::as_object);
    let ve = verified
        .get("providers")
        .and_then(Value::as_object)
        .and_then(|p| p.get(&request.slug))
        .and_then(Value::as_object);
    let ok = vm.and_then(|m| m.get("provider")).and_then(Value::as_str)
        == Some(request.slug.as_str())
        && vm.and_then(|m| m.get("default")).and_then(Value::as_str)
            == Some(request.model.as_str())
        && ve.and_then(|e| e.get("base_url")).and_then(Value::as_str)
            == Some(request.base_url.as_str())
        && ve.and_then(|e| e.get("api_mode")).and_then(Value::as_str)
            == Some(request.api_mode.as_str());
    if !ok {
        return Err(CoreError::Validation(
            "回读校验失败：生成的 Hermes 配置与预期不一致".to_string(),
        ));
    }
    Ok(patched)
}

/// Produce restored `config.yaml` removing all `tpm-*` managed providers and `model.provider`.
#[inline(never)]
pub fn plan_hermes_restore_default(current_text: &str) -> CoreResult<String> {
    let nl = if current_text.contains("\r\n") {
        "\r\n"
    } else {
        "\n"
    };
    let (preamble, mut blocks) = split_top_blocks(current_text);
    for (key, lines) in blocks.iter_mut() {
        let (body, trivia) = split_trivia(lines);
        if key == "providers" {
            let (_, subs) = split_provider_subs(body)?;
            let mut kept = Vec::new();
            for (slug, seg) in subs {
                if slug
                    .as_deref()
                    .is_some_and(|s| s.starts_with(HERMES_MANAGED_PREFIX))
                {
                    let (_, seg_trivia) = split_sub_trivia(&seg);
                    kept.extend(seg_trivia.iter().cloned());
                } else {
                    kept.extend(seg);
                }
            }
            let has_child = kept.iter().any(|x| match_child_key(x).is_some());
            let mut new_block = if has_child {
                let mut v = vec!["providers:".to_string()];
                v.extend(kept);
                v
            } else {
                vec!["providers: {}".to_string()]
            };
            new_block.extend(trivia.iter().cloned());
            *lines = new_block;
        } else if key == "model" {
            let inline = body
                .first()
                .and_then(|l| match_top_key(l))
                .map(|(_, rest)| strip_inline_comment(rest))
                .unwrap_or_default();
            if !inline.is_empty() && !matches!(inline.as_str(), "{}" | "null" | "~") {
                continue;
            }
            let mut child_indent: Option<usize> = None;
            let mut kept = Vec::new();
            for ln in body.iter().skip(1) {
                if !ln.trim().is_empty() && !ln.trim_start().starts_with('#') {
                    if let Some((ind, ck, rest)) = match_child_key(ln) {
                        let ci = *child_indent.get_or_insert(ind.len());
                        if ind.len() == ci
                            && ck == "provider"
                            && parse_yaml_scalar(rest).starts_with(HERMES_MANAGED_PREFIX)
                        {
                            continue;
                        }
                    }
                }
                kept.push(ln.clone());
            }
            let has_child = kept.iter().any(|x| match_child_key(x).is_some());
            let mut new_block = if has_child {
                let mut v = vec!["model:".to_string()];
                v.extend(kept);
                v
            } else {
                vec!["model: {}".to_string()]
            };
            new_block.extend(trivia.iter().cloned());
            *lines = new_block;
        }
    }
    let mut all_lines = preamble;
    for (_, seg) in blocks {
        all_lines.extend(seg);
    }
    Ok(format!("{}{nl}", all_lines.join(nl)))
}

fn read_hermes_bytes(path: &Path) -> CoreResult<(String, Vec<u8>, String)> {
    guard_safe_config_path(path)?;
    if !path.exists() {
        return Ok((String::new(), Vec::new(), String::new()));
    }
    let raw = read_file_bounded(path, MAX_CONFIG_FILE_BYTES)?;
    let text = std::str::from_utf8(&raw).map_err(|_| {
        CoreError::Validation("无法读取 Hermes 配置文件或 UTF-8 解码失败".to_string())
    })?;
    let clean = text.strip_prefix('\u{feff}').unwrap_or(text);
    Ok((clean.to_string(), raw.clone(), sha256_hex(&raw)))
}

#[inline(never)]
pub fn apply_hermes_config(
    data_dir: &Path,
    config_path: &Path,
    request: &HermesApplyRequest,
    now_secs: f64,
    expected_version: Option<&str>,
) -> CoreResult<HermesApplyResult> {
    require_verified_base_url(&request.base_url, request.base_url_verified, "Hermes")?;
    with_external_config_lock(data_dir, config_path, Duration::from_secs(10), |_| {
        let (cur, raw, digest) = read_hermes_bytes(config_path)?;
        if let Some(expected) = expected_version {
            if expected != digest {
                return Err(CoreError::Validation(
                    "Hermes 配置文件刚刚被其他程序修改，请重新确认后再操作".to_string(),
                ));
            }
        }
        let created = digest.is_empty();
        let patched = plan_hermes_patch(&cur, request)?;
        let encoded = patched.as_bytes();
        let backup = if !created {
            backup_file(config_path, now_secs, Some(&raw), BACKUP_KEEP_COUNT)?
        } else {
            None
        };
        atomic_write_bytes(config_path, encoded, true)?;
        Ok(HermesApplyResult {
            config_path: config_path.to_path_buf(),
            backup_path: backup,
            slug: request.slug.clone(),
            model: request.model.clone(),
            api_mode: request.api_mode.clone(),
            auth_style: request.auth_style.clone(),
            created,
            written_digest: sha256_hex(encoded),
            restored_default: false,
        })
    })
}

#[inline(never)]
pub fn restore_hermes_default(
    data_dir: &Path,
    config_path: &Path,
    now_secs: f64,
    expected_version: Option<&str>,
) -> CoreResult<HermesApplyResult> {
    with_external_config_lock(data_dir, config_path, Duration::from_secs(10), |_| {
        let (cur, raw, digest) = read_hermes_bytes(config_path)?;
        if let Some(expected) = expected_version {
            if expected != digest {
                return Err(CoreError::Validation(
                    "Hermes 配置文件刚刚被其他程序修改，请重新确认后再操作".to_string(),
                ));
            }
        }
        if digest.is_empty() {
            return Ok(HermesApplyResult {
                config_path: config_path.to_path_buf(),
                backup_path: None,
                slug: String::new(),
                model: String::new(),
                api_mode: String::new(),
                auth_style: String::new(),
                created: false,
                written_digest: String::new(),
                restored_default: true,
            });
        }
        let restored = plan_hermes_restore_default(&cur)?;
        let encoded = restored.as_bytes();
        let backup = backup_file(config_path, now_secs, Some(&raw), BACKUP_KEEP_COUNT)?;
        atomic_write_bytes(config_path, encoded, true)?;
        Ok(HermesApplyResult {
            config_path: config_path.to_path_buf(),
            backup_path: backup,
            slug: String::new(),
            model: String::new(),
            api_mode: String::new(),
            auth_style: String::new(),
            created: false,
            written_digest: sha256_hex(encoded),
            restored_default: true,
        })
    })
}
