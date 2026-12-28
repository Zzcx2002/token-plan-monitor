#![forbid(unsafe_code)]

//! Comment-preserving TOML writer for Kimi Code (`MoonshotAI/kimi-code` v2.11.1).
//! Target: `%USERPROFILE%\.kimi-code\config.toml` (`KIMI_CODE_HOME` override).

use std::collections::HashSet;
use std::fmt;
use std::path::{Path, PathBuf};
use std::time::Duration;

use crate::atomic_io::{
    atomic_write_bytes, backup_file, with_external_config_lock, BACKUP_KEEP_COUNT,
};
use crate::error::{CoreError, CoreResult};
use crate::hookup::catalog_parse::is_valid_model_id;
use crate::hookup::codex_toml::{filter_or_replace_keys, split_toml_sections, toml_quote};
use crate::hookup::hermes_cli::normalize_hermes_base_url;
use crate::hookup::url_util::{
    expand_tilde, is_valid_env_key, read_hookup_utf8_cas, require_verified_base_url,
    validate_hookup_api_key, validate_hookup_file_path, validate_managed_provider_id,
};
use crate::providers::signing::sha256_hex;
use crate::providers::{PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO};

pub const KIMI_MANAGED_PREFIX: &str = "tpm-";
pub const KIMI_CUSTOM_PROVIDER_ID: &str = "tpm-custom";
pub const KIMI_DEFAULT_MAX_CONTEXT_SIZE: u64 = 262_144;
pub const VALID_KIMI_API_MODES: &[&str] = &["openai", "openai_responses", "anthropic"];
pub const VALID_KIMI_AUTH_STYLES: &[&str] = &["api_key", "env_key"];
const LABEL: &str = "Kimi Code 配置文件";

#[derive(Clone, PartialEq, Eq)]
pub struct KimiApplyRequest {
    pub provider: String,
    pub provider_id: String,
    pub provider_name: String,
    pub base_url: String,
    pub model: String,
    pub api_mode: String,
    pub auth_style: String,
    pub api_key: String,
    pub env_key: String,
    pub max_context_size: Option<u64>,
    pub base_url_verified: bool,
}

impl fmt::Debug for KimiApplyRequest {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("KimiApplyRequest")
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
pub struct KimiApplyResult {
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

pub fn kimi_provider_id(provider: &str) -> &'static str {
    match provider {
        PROVIDER_VOLCENGINE => "tpm-volcengine",
        PROVIDER_BAILIAN => "tpm-bailian",
        PROVIDER_XIAOMI_MIMO => "tpm-mimo",
        _ => KIMI_CUSTOM_PROVIDER_ID,
    }
}

pub fn resolve_kimi_config_path(kimi_code_home: Option<&str>, home: &Path) -> PathBuf {
    let raw = kimi_code_home.map(str::trim).unwrap_or("");
    let root = if raw.is_empty() {
        home.join(".kimi-code")
    } else {
        expand_tilde(raw, home)
    };
    root.join("config.toml")
}

pub fn normalize_kimi_base_url(
    raw: &str,
    provider: &str,
    api_mode: &str,
) -> CoreResult<(String, Option<String>)> {
    let m = if api_mode.trim().eq_ignore_ascii_case("anthropic") {
        "anthropic_messages"
    } else {
        "chat_completions"
    };
    normalize_hermes_base_url(raw, provider, m)
}

fn toml_key_seg(seg: &str) -> CoreResult<String> {
    let bare = !seg.is_empty()
        && seg
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-'));
    if bare {
        Ok(seg.to_string())
    } else {
        toml_quote(seg)
    }
}

type ValidKimi = (&'static str, &'static str, String, String, String);

fn validate_req(req: &KimiApplyRequest) -> CoreResult<ValidKimi> {
    validate_managed_provider_id(req.provider_id.trim(), KIMI_MANAGED_PREFIX, "Kimi Code")?;
    let mode = match req.api_mode.trim().to_ascii_lowercase().as_str() {
        "" | "openai" => "openai",
        "openai_responses" => "openai_responses",
        "anthropic" => "anthropic",
        o => return Err(err_v(format!("不支持的 Kimi Code 协议模式：{o}"))),
    };
    let auth = match req.auth_style.trim().to_ascii_lowercase().as_str() {
        "" | "api_key" => "api_key",
        "env_key" => "env_key",
        o => return Err(err_v(format!("不支持的 Kimi Code 认证方式：{o}"))),
    };
    let model = req.model.trim();
    if model.is_empty() || !is_valid_model_id(model) {
        return Err(err_v("模型 ID 不能为空且只能包含合法字符"));
    }
    if req.max_context_size == Some(0) {
        return Err(err_v("Kimi Code max_context_size 必须为正整数"));
    }
    let (url, _) = normalize_kimi_base_url(&req.base_url, &req.provider, mode)?;
    require_verified_base_url(&url, req.base_url_verified, "Kimi Code")?;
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

fn parse_tbl(text: &str) -> CoreResult<toml::Table> {
    if text.trim().is_empty() {
        return Ok(toml::Table::new());
    }
    toml::from_str(text).map_err(|_| err_v("Kimi Code 配置文件 TOML 语法无效"))
}

pub fn inspect_kimi_document(text: &str) -> CoreResult<(Option<String>, Option<String>)> {
    let tbl = parse_tbl(text)?;
    let alias = tbl.get("default_model").and_then(toml::Value::as_str);
    let m_ent = alias.and_then(|a| tbl.get("models")?.as_table()?.get(a)?.as_table());
    let model = m_ent
        .and_then(|m| m.get("model")?.as_str())
        .or_else(|| alias.and_then(|a| a.split_once('/').map(|(_, m)| m)))
        .or(alias)
        .map(ToString::to_string);
    let pid = m_ent
        .and_then(|m| m.get("provider")?.as_str())
        .or_else(|| alias.and_then(|a| a.split_once('/').map(|(p, _)| p)));
    let url = pid
        .and_then(|id| tbl.get("providers")?.as_table()?.get(id)?.as_table())
        .and_then(|e| e.get("base_url")?.as_str())
        .map(ToString::to_string);
    Ok((model, url))
}

fn join_sections(root: &[String], secs: &[(Option<Vec<String>>, Vec<String>)]) -> String {
    let mut parts = Vec::new();
    let r = root.join("\n").trim_end().to_string();
    if !r.is_empty() {
        parts.push(r);
    }
    for (_, ls) in secs {
        let b = ls.join("\n").trim_end().to_string();
        if !b.is_empty() {
            parts.push(b);
        }
    }
    if parts.is_empty() {
        String::new()
    } else {
        format!("{}\n", parts.join("\n\n"))
    }
}

fn upsert_sec(
    secs: &mut Vec<(Option<Vec<String>>, Vec<String>)>,
    path: Vec<String>,
    hdr: String,
    ups: &[(&str, String)],
    drop: &HashSet<&str>,
) {
    if let Some((_, ls)) = secs.iter_mut().find(|(p, _)| p.as_ref() == Some(&path)) {
        *ls = filter_or_replace_keys(ls, ups, drop, true);
    } else {
        let mut s = vec![hdr];
        s.extend(ups.iter().map(|(k, v)| format!("{k} = {v}")));
        secs.push((Some(path), s));
    }
}

pub fn plan_kimi_patch(text: &str, req: &KimiApplyRequest) -> CoreResult<String> {
    let tbl = parse_tbl(text)?;
    let (mode, auth, url, cred, model) = validate_req(req)?;
    let pid = req.provider_id.trim();
    let alias = format!("{pid}/{model}");
    let disp = if req.provider_name.trim().is_empty() {
        pid
    } else {
        req.provider_name.trim()
    };
    let prev_ctx = tbl
        .get("models")
        .and_then(|v| {
            v.as_table()?
                .get(&alias)?
                .as_table()?
                .get("max_context_size")
        })
        .and_then(toml::Value::as_integer)
        .and_then(|n| (n >= 1).then_some(n as u64));
    let ctx = req
        .max_context_size
        .or(prev_ctx)
        .unwrap_or(KIMI_DEFAULT_MAX_CONTEXT_SIZE);
    let (root, mut secs) = split_toml_sections(text);
    let next_root = filter_or_replace_keys(
        &root,
        &[("default_model", toml_quote(&alias)?)],
        &HashSet::new(),
        true,
    );
    secs.retain(|(p, _)| {
        !matches!(
            p.as_deref(),
            Some([r, k, sub, ..]) if r == "providers" && k == pid && sub == "oauth"
        )
    });
    let (ck, drop): (&str, HashSet<&str>) = if auth == "env_key" {
        ("api_key_env", ["api_key", "oauth"].into_iter().collect())
    } else {
        ("api_key", ["api_key_env", "oauth"].into_iter().collect())
    };
    let pu = [
        ("type", toml_quote(mode)?),
        ("display_name", toml_quote(disp)?),
        ("base_url", toml_quote(&url)?),
        (ck, toml_quote(&cred)?),
    ];
    let mu = [
        ("provider", toml_quote(pid)?),
        ("model", toml_quote(&model)?),
        ("max_context_size", ctx.to_string()),
    ];
    upsert_sec(
        &mut secs,
        vec!["providers".into(), pid.into()],
        format!("[providers.{}]", toml_key_seg(pid)?),
        &pu,
        &drop,
    );
    upsert_sec(
        &mut secs,
        vec!["models".into(), alias.clone()],
        format!("[models.{}]", toml_key_seg(&alias)?),
        &mu,
        &HashSet::new(),
    );
    let rendered = join_sections(&next_root, &secs);
    let _ = parse_tbl(&rendered)?;
    Ok(rendered)
}

pub fn plan_kimi_restore(text: &str) -> CoreResult<(String, bool)> {
    let tbl = parse_tbl(text)?;
    let mut removed = HashSet::new();
    if let Some(models) = tbl.get("models").and_then(toml::Value::as_table) {
        for (a, v) in models {
            let pm = v
                .as_table()
                .and_then(|t| t.get("provider")?.as_str())
                .is_some_and(|p| p.starts_with(KIMI_MANAGED_PREFIX));
            if a.starts_with(KIMI_MANAGED_PREFIX) || pm {
                removed.insert(a.clone());
            }
        }
    }
    let drop_def = tbl
        .get("default_model")
        .and_then(toml::Value::as_str)
        .is_some_and(|d| d.starts_with(KIMI_MANAGED_PREFIX) || removed.contains(d));
    let (root, mut secs) = split_toml_sections(text);
    let next_root = if drop_def {
        filter_or_replace_keys(&root, &[], &["default_model"].into_iter().collect(), false)
    } else {
        root
    };
    let orig = secs.len();
    secs.retain(|(p, _)| match p.as_deref() {
        Some([r, k, ..]) if r == "providers" && k.starts_with(KIMI_MANAGED_PREFIX) => false,
        Some([r, k, ..])
            if r == "models" && (k.starts_with(KIMI_MANAGED_PREFIX) || removed.contains(k)) =>
        {
            false
        }
        _ => true,
    });
    if !drop_def && secs.len() == orig {
        return Ok((text.to_string(), false));
    }
    let rendered = join_sections(&next_root, &secs);
    let _ = parse_tbl(&rendered)?;
    Ok((rendered, true))
}

#[inline(never)]
pub fn apply_kimi_config(
    data_dir: &Path,
    path: &Path,
    req: &KimiApplyRequest,
    now_secs: f64,
    expected: Option<&str>,
) -> CoreResult<KimiApplyResult> {
    validate_hookup_file_path(path, LABEL)?;
    let (mode, auth, _, _, model) = validate_req(req)?;
    with_external_config_lock(data_dir, path, Duration::from_secs(10), |_| {
        let (raw, text, mut digest) = read_hookup_utf8_cas(path, LABEL, expected)?;
        let next = plan_kimi_patch(&text, req)?;
        let mut backup_path = None;
        if !(expected.is_some() && raw.is_some() && next == text) {
            if let Some(ref b) = raw {
                backup_path = backup_file(path, now_secs, Some(b), BACKUP_KEEP_COUNT)?;
            }
            atomic_write_bytes(path, next.as_bytes(), true)?;
            digest = sha256_hex(next.as_bytes());
        }
        Ok(KimiApplyResult {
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
pub fn restore_kimi_default(
    data_dir: &Path,
    path: &Path,
    now_secs: f64,
    expected: Option<&str>,
) -> CoreResult<KimiApplyResult> {
    validate_hookup_file_path(path, LABEL)?;
    with_external_config_lock(data_dir, path, Duration::from_secs(10), |_| {
        let (raw, text, mut digest) = read_hookup_utf8_cas(path, LABEL, expected)?;
        let mut backup_path = None;
        if raw.is_some() {
            let (next, changed) = plan_kimi_restore(&text)?;
            if changed {
                backup_path = backup_file(path, now_secs, raw.as_deref(), BACKUP_KEEP_COUNT)?;
                atomic_write_bytes(path, next.as_bytes(), true)?;
                digest = sha256_hex(next.as_bytes());
            }
        }
        Ok(KimiApplyResult {
            config_path: path.to_path_buf(),
            backup_path,
            written_digest: digest,
            restored_default: true,
            ..Default::default()
        })
    })
}
