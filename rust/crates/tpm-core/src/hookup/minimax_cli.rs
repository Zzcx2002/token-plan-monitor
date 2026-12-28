#![forbid(unsafe_code)]

//! Comment-preserving YAML writer for MiniMax Code (`MiniMax-AI/minimax-code` v0.8.5).
//! Target: `%USERPROFILE%\.minimax\config.yaml` (top-level `custom_provider:`, NEVER `provider.minimax`).

use std::fmt;
use std::path::{Path, PathBuf};
use std::time::Duration;

use crate::atomic_io::{
    atomic_write_bytes, backup_file, with_external_config_lock, BACKUP_KEEP_COUNT,
};
use crate::error::{CoreError, CoreResult};
use crate::hookup::catalog_parse::is_valid_model_id;
use crate::hookup::hermes_cli::normalize_hermes_base_url;
use crate::hookup::hermes_yaml::{
    is_valid_slug, is_yaml_key_char, match_child_key, match_top_key, parse_yaml_scalar,
    split_sub_trivia, split_top_blocks, split_trivia, strip_inline_comment, upsert_top_block,
    yaml_str,
};
use crate::hookup::url_util::{
    expand_tilde, non_empty_trimmed, read_hookup_utf8_cas, require_verified_base_url,
    validate_hookup_api_key, validate_hookup_file_path,
};
use crate::providers::signing::sha256_hex;
use crate::providers::{PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO};

pub const MINIMAX_MANAGED_PREFIX: &str = "tpm-";
pub const MINIMAX_CUSTOM_PROVIDER_ID: &str = "tpm-custom";
pub const MINIMAX_CUSTOM_ROOT: &str = "custom_provider";
pub const MINIMAX_DEFAULT_MODEL_PREFIX: &str = "custom_provider:tpm-";
pub const VALID_MINIMAX_API_MODES: &[&str] = &[
    "openai-completions",
    "openai-responses",
    "anthropic-messages",
];
pub const VALID_MINIMAX_AUTH_STYLES: &[&str] = &["api_key"];
const STALE_KEYS: &[&str] = &[
    "defaultModelVariant",
    "defaultModelThinking",
    "defaultModelContextWindow",
];
const LABEL: &str = "MiniMax Code 配置文件";

#[derive(Clone, PartialEq, Eq)]
pub struct MiniMaxApplyRequest {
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

impl fmt::Debug for MiniMaxApplyRequest {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("MiniMaxApplyRequest")
            .field("provider", &self.provider)
            .field("provider_id", &self.provider_id)
            .field("model", &self.model)
            .field("api_mode", &self.api_mode)
            .field("api_key", &"<redacted>")
            .finish()
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct MiniMaxApplyResult {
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

pub fn minimax_provider_id(provider: &str) -> &'static str {
    match provider {
        PROVIDER_VOLCENGINE => "tpm-volcengine",
        PROVIDER_BAILIAN => "tpm-bailian",
        PROVIDER_XIAOMI_MIMO => "tpm-mimo",
        _ => MINIMAX_CUSTOM_PROVIDER_ID,
    }
}

/// Precedence: `MINIMAX_DATA_DIR` > `MAVIS_DATA_DIR` > `MINIMAX_PROFILE` > `<home>/.minimax`.
pub fn resolve_minimax_config_path(
    data_dir: Option<&str>,
    mavis_dir: Option<&str>,
    profile: Option<&str>,
    home: &Path,
) -> PathBuf {
    if let Some(dir) = non_empty_trimmed(data_dir).or_else(|| non_empty_trimmed(mavis_dir)) {
        return expand_tilde(dir, home).join("config.yaml");
    }
    if let Some(p) = non_empty_trimmed(profile) {
        return home.join(format!(".minimax-{p}")).join("config.yaml");
    }
    home.join(".minimax").join("config.yaml")
}

pub fn normalize_minimax_base_url(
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

fn validate_req(req: &MiniMaxApplyRequest) -> CoreResult<(&'static str, String, String, String)> {
    let pid = req.provider_id.trim();
    if !is_valid_slug(pid) || !pid.starts_with(MINIMAX_MANAGED_PREFIX) {
        return Err(err_v(format!("无效的 MiniMax Code 服务商标识：{pid}")));
    }
    let mode = match req.api_mode.trim().to_ascii_lowercase().as_str() {
        "" | "openai-completions" => "openai-completions",
        "openai-responses" => "openai-responses",
        "anthropic-messages" => "anthropic-messages",
        o => return Err(err_v(format!("不支持的 MiniMax Code 协议模式：{o}"))),
    };
    if !matches!(
        req.auth_style.trim().to_ascii_lowercase().as_str(),
        "" | "api_key"
    ) {
        return Err(err_v("MiniMax Code 仅支持直写 API Key"));
    }
    let model = req.model.trim();
    if model.is_empty() || !is_valid_model_id(model) {
        return Err(err_v("模型 ID 不能为空且只能包含合法字符"));
    }
    let (url, _) = normalize_minimax_base_url(&req.base_url, &req.provider, mode)?;
    require_verified_base_url(&url, req.base_url_verified, "MiniMax Code")?;
    Ok((
        mode,
        url,
        validate_hookup_api_key(&req.api_key)?,
        model.to_string(),
    ))
}

type SubList = Vec<(Option<String>, Vec<String>)>;

fn split_cp_subs(body: &[String]) -> CoreResult<(String, SubList)> {
    let inline = body
        .first()
        .and_then(|l| match_top_key(l))
        .map(|(_, r)| strip_inline_comment(r))
        .unwrap_or_default();
    if !inline.is_empty() && !matches!(inline.as_str(), "{}" | "null" | "~" | "None") {
        return Err(err_v(
            "不支持单行流式 custom_provider 映射，请展开为多行 YAML 块",
        ));
    }
    let (mut subs, mut indent, mut s_ind) = (SubList::new(), "  ".to_string(), None::<usize>);
    for ln in body.iter().skip(1) {
        if !ln.trim().is_empty() && !ln.trim_start().starts_with('#') {
            if let Some((ind, slug, _)) = match_child_key(ln) {
                if s_ind.is_none_or(|si| ind.len() <= si) {
                    s_ind = Some(ind.len());
                    indent = ind.to_string();
                    subs.push((Some(slug.to_string()), vec![ln.clone()]));
                    continue;
                }
            }
        }
        if let Some((_, last)) = subs.last_mut() {
            last.push(ln.clone());
        } else {
            subs.push((None, vec![ln.clone()]));
        }
    }
    Ok((indent, subs))
}

type YamlDoc = (Vec<String>, Vec<(String, Vec<String>)>);

fn validate_yaml(text: &str) -> CoreResult<YamlDoc> {
    let (pre, blks) = split_top_blocks(text);
    if !text.trim().is_empty()
        && blks.is_empty()
        && text
            .lines()
            .map(str::trim)
            .any(|l| !l.is_empty() && !l.starts_with('#') && !l.contains(':'))
    {
        return Err(err_v("MiniMax Code 配置文件 YAML 语法无效"));
    }
    if let Some((_, ls)) = blks.iter().find(|(k, _)| k == MINIMAX_CUSTOM_ROOT) {
        let _ = split_cp_subs(split_trivia(ls).0)?;
    }
    Ok((pre, blks))
}

fn join_yaml(pre: &[String], blocks: &[(String, Vec<String>)]) -> String {
    let mut ls: Vec<String> = pre.to_vec();
    for (_, b) in blocks {
        ls.extend(b.iter().cloned());
    }
    while ls.last().is_some_and(|l| l.trim().is_empty()) {
        ls.pop();
    }
    if ls.is_empty() {
        String::new()
    } else {
        format!("{}\n", ls.join("\n"))
    }
}

pub fn inspect_minimax_document(text: &str) -> CoreResult<(Option<String>, Option<String>)> {
    let (_, blocks) = validate_yaml(text)?;
    let dm = blocks
        .iter()
        .find(|(k, _)| k == "defaultModel")
        .and_then(|(_, ls)| match_top_key(ls.first()?))
        .map(|(_, r)| parse_yaml_scalar(r))
        .filter(|s| !s.is_empty());
    let (pid, model) = match dm
        .as_deref()
        .and_then(|s| s.strip_prefix("custom_provider:"))
        .and_then(|r| r.split_once('/'))
    {
        Some((p, m)) => (Some(p.to_string()), Some(m.to_string())),
        None => (None, dm),
    };
    let mut url = None;
    if let (Some(target), Some((_, cp))) = (
        pid.as_deref(),
        blocks.iter().find(|(k, _)| k == MINIMAX_CUSTOM_ROOT),
    ) {
        if let Ok((_, subs)) = split_cp_subs(split_trivia(cp).0) {
            if let Some((_, sl)) = subs.iter().find(|(k, _)| k.as_deref() == Some(target)) {
                let (mut in_opts, mut oi) = (false, 0usize);
                for ln in sl.iter().skip(1) {
                    if let Some((ind, k, rest)) = match_child_key(ln) {
                        if k == "options" {
                            in_opts = true;
                            oi = ind.len();
                            continue;
                        }
                        if in_opts && ind.len() <= oi {
                            in_opts = false;
                        }
                        if in_opts && k == "baseURL" {
                            url = Some(parse_yaml_scalar(rest));
                            break;
                        }
                    }
                }
            }
        }
    }
    Ok((model, url))
}

pub fn plan_minimax_patch(text: &str, req: &MiniMaxApplyRequest) -> CoreResult<String> {
    let (pre, mut blocks) = validate_yaml(text)?;
    let (mode, url, key, model) = validate_req(req)?;
    let pid = req.provider_id.trim();
    let disp = if req.provider_name.trim().is_empty() {
        pid
    } else {
        req.provider_name.trim()
    };
    let new_dm = format!("custom_provider:{pid}/{model}");
    let (prev_dm, dm_triv) = match blocks.iter().find(|(k, _)| k == "defaultModel") {
        Some((_, ls)) => (
            ls.first()
                .and_then(|l| match_top_key(l))
                .map(|(_, r)| parse_yaml_scalar(r)),
            split_trivia(ls).1.to_vec(),
        ),
        None => (None, Vec::new()),
    };
    let mut dm_lines = vec![format!("defaultModel: {}", yaml_str(&new_dm)?)];
    dm_lines.extend(dm_triv);
    upsert_top_block(&mut blocks, "defaultModel", dm_lines);
    if prev_dm.as_deref() != Some(new_dm.as_str()) {
        blocks.retain(|(k, _)| !STALE_KEYS.contains(&k.as_str()));
    }
    let (ind, mut subs, triv) = match blocks.iter().find(|(k, _)| k == MINIMAX_CUSTOM_ROOT) {
        Some((_, ls)) => {
            let (b, t) = split_trivia(ls);
            let (i, s) = split_cp_subs(b)?;
            (i, s, t.to_vec())
        }
        None => ("  ".to_string(), Vec::new(), Vec::new()),
    };
    let mk = if model.bytes().all(is_yaml_key_char) {
        model.clone()
    } else {
        yaml_str(&model)?
    };
    let (i1, i2, i3) = (
        format!("{ind}  "),
        format!("{ind}    "),
        format!("{ind}      "),
    );
    let entry = vec![
        format!("{ind}{pid}:"),
        format!("{i1}name: {}", yaml_str(disp)?),
        format!("{i1}kind: \"custom\""),
        format!("{i1}enabled: true"),
        format!("{i1}api: {}", yaml_str(mode)?),
        format!("{i1}options:"),
        format!("{i2}apiKey: {}", yaml_str(&key)?),
        format!("{i2}baseURL: {}", yaml_str(&url)?),
        format!("{i2}authMode: \"api-key\""),
        format!("{i1}models:"),
        format!("{i2}{mk}:"),
        format!("{i3}name: {}", yaml_str(&model)?),
    ];
    if let Some((_, sl)) = subs.iter_mut().find(|(k, _)| k.as_deref() == Some(pid)) {
        let mut next = entry;
        next.extend(split_sub_trivia(sl).1.iter().cloned());
        *sl = next;
    } else {
        subs.push((Some(pid.to_string()), entry));
    }
    let mut cp = vec![format!("{MINIMAX_CUSTOM_ROOT}:")];
    for (_, ls) in subs {
        cp.extend(ls);
    }
    cp.extend(triv);
    upsert_top_block(&mut blocks, MINIMAX_CUSTOM_ROOT, cp);
    Ok(join_yaml(&pre, &blocks))
}

pub fn plan_minimax_restore(text: &str) -> CoreResult<(String, bool)> {
    let (pre, mut blocks) = validate_yaml(text)?;
    let mut changed = false;
    let drop_dm = blocks
        .iter()
        .find(|(k, _)| k == "defaultModel")
        .and_then(|(_, ls)| match_top_key(ls.first()?))
        .is_some_and(|(_, r)| parse_yaml_scalar(r).starts_with(MINIMAX_DEFAULT_MODEL_PREFIX));
    if drop_dm {
        blocks.retain(|(k, _)| k != "defaultModel" && !STALE_KEYS.contains(&k.as_str()));
        changed = true;
    }
    if let Some(pos) = blocks.iter().position(|(k, _)| k == MINIMAX_CUSTOM_ROOT) {
        let (body, triv) = split_trivia(&blocks[pos].1);
        let (_, mut subs) = split_cp_subs(body)?;
        let before = subs.len();
        subs.retain(|(k, _)| {
            !k.as_deref()
                .is_some_and(|s| s.starts_with(MINIMAX_MANAGED_PREFIX))
        });
        if subs.len() != before {
            changed = true;
            if subs.iter().any(|(k, _)| k.is_some()) {
                let mut cp = vec![format!("{MINIMAX_CUSTOM_ROOT}:")];
                for (_, ls) in subs {
                    cp.extend(ls);
                }
                cp.extend(triv.iter().cloned());
                blocks[pos].1 = cp;
            } else {
                blocks.remove(pos);
            }
        }
    }
    if !changed {
        Ok((text.to_string(), false))
    } else {
        Ok((join_yaml(&pre, &blocks), true))
    }
}

#[inline(never)]
pub fn apply_minimax_config(
    data_dir: &Path,
    path: &Path,
    req: &MiniMaxApplyRequest,
    now_secs: f64,
    expected: Option<&str>,
) -> CoreResult<MiniMaxApplyResult> {
    validate_hookup_file_path(path, LABEL)?;
    let (mode, _, _, model) = validate_req(req)?;
    with_external_config_lock(data_dir, path, Duration::from_secs(10), |_| {
        let (raw, text, mut digest) = read_hookup_utf8_cas(path, LABEL, expected)?;
        let next = plan_minimax_patch(&text, req)?;
        let mut backup_path = None;
        if !(expected.is_some() && raw.is_some() && next == text) {
            if let Some(ref b) = raw {
                backup_path = backup_file(path, now_secs, Some(b), BACKUP_KEEP_COUNT)?;
            }
            atomic_write_bytes(path, next.as_bytes(), true)?;
            digest = sha256_hex(next.as_bytes());
        }
        Ok(MiniMaxApplyResult {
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
pub fn restore_minimax_default(
    data_dir: &Path,
    path: &Path,
    now_secs: f64,
    expected: Option<&str>,
) -> CoreResult<MiniMaxApplyResult> {
    validate_hookup_file_path(path, LABEL)?;
    with_external_config_lock(data_dir, path, Duration::from_secs(10), |_| {
        let (raw, text, mut digest) = read_hookup_utf8_cas(path, LABEL, expected)?;
        let mut backup_path = None;
        if raw.is_some() {
            let (next, changed) = plan_minimax_restore(&text)?;
            if changed {
                backup_path = backup_file(path, now_secs, raw.as_deref(), BACKUP_KEEP_COUNT)?;
                atomic_write_bytes(path, next.as_bytes(), true)?;
                digest = sha256_hex(next.as_bytes());
            }
        }
        Ok(MiniMaxApplyResult {
            config_path: path.to_path_buf(),
            backup_path,
            written_digest: digest,
            restored_default: true,
            ..Default::default()
        })
    })
}
