#![forbid(unsafe_code)]

//! Pure, side-effect-free redacted `old -> new` diff preview and secret masking helpers.
//! Invariant: ZERO disk writes and ZERO network calls.

use std::path::{Path, PathBuf};

use serde_json::Value;

use crate::atomic_io::{guard_safe_config_path, read_file_bounded, MAX_CONFIG_FILE_BYTES};
use crate::error::{CoreError, CoreResult};
use crate::hookup::claude_code::{parse_settings_document, ENV_BASE_URL, ENV_MODEL};
use crate::hookup::hermes_cli::read_hermes_config;
use crate::hookup::matrix::{
    compliance_disclosures_for, lookup_plan_cli_route, ApiProtocol, PlanScopeKind,
    QuotaGuardVerdict,
};
use crate::providers::signing::sha256_hex;

pub const BACKUP_POLICY_LABEL: &str = "写入前生成 .bak.<时间戳> 备份（保留最近 5 份）";

/// Mask a secret key for display (e.g. `sk-a3123456789f2c` -> `sk-a3•••9f2c`).
pub fn mask_secret_for_display(secret: &str) -> String {
    let trimmed = secret.trim();
    if trimmed.is_empty() {
        return String::new();
    }
    let chars: Vec<char> = trimmed.chars().collect();
    let len = chars.len();
    if len <= 8 {
        return "••••".to_string();
    }
    if len <= 11 {
        let head: String = chars[..3].iter().collect();
        let tail: String = chars[len - 3..].iter().collect();
        return format!("{head}•••{tail}");
    }
    let head: String = chars[..5].iter().collect();
    let tail: String = chars[len - 4..].iter().collect();
    format!("{head}•••{tail}")
}

/// Replace any secret substring of length >= 4 in `text` with `<redacted>`.
pub fn redact_secret_in_text(text: &str, secrets: &[&str]) -> String {
    let mut out = text.to_string();
    for secret in secrets {
        let s = secret.trim();
        if s.len() >= 4 && out.contains(s) {
            out = out.replace(s, "<redacted>");
        }
    }
    out
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ExistingCliSnapshot {
    pub exists: bool,
    pub digest: String,
    pub old_model: Option<String>,
    pub old_base_url: Option<String>,
}

/// Read-only syntax validation and SHA-256 digest capture for optional JSON object files.
pub fn inspect_optional_json_object(path: &Path, label: &str) -> CoreResult<String> {
    guard_safe_config_path(path)?;
    if !path.exists() {
        return Ok(String::new());
    }
    let raw = read_file_bounded(path, MAX_CONFIG_FILE_BYTES)?;
    let raw_str = std::str::from_utf8(&raw)
        .map_err(|_| CoreError::Validation(format!("{label} 不是有效 UTF-8 文本")))?;
    let text = raw_str.strip_prefix('\u{feff}').unwrap_or(raw_str);
    let val: Value = serde_json::from_str(text)
        .map_err(|_| CoreError::Validation(format!("{label} JSON 语法无效")))?;
    if !val.is_object() {
        return Err(CoreError::Validation(format!(
            "{label} 顶层必须是 JSON 对象"
        )));
    }
    Ok(sha256_hex(&raw))
}

/// Strictly read-only inspection of an existing CLI config file (validates syntax).
#[inline(never)]
pub fn inspect_existing_cli_state(
    cli_target: &str,
    path: &Path,
) -> CoreResult<ExistingCliSnapshot> {
    if cli_target == "opencode" {
        crate::hookup::opencode_cli::validate_opencode_target_path(path)?;
    } else if matches!(
        cli_target,
        "kimi_code" | "zcode" | "minimax_code" | "qwen_code"
    ) {
        let label = match cli_target {
            "kimi_code" => "Kimi Code 配置文件",
            "zcode" => "ZCode 配置文件",
            "minimax_code" => "MiniMax Code 配置文件",
            _ => "Qwen Code 配置文件",
        };
        crate::hookup::url_util::validate_hookup_file_path(path, label)?;
    } else {
        guard_safe_config_path(path)?;
    }
    if !path.exists() {
        return Ok(ExistingCliSnapshot {
            exists: false,
            digest: String::new(),
            old_model: None,
            old_base_url: None,
        });
    }
    let raw = read_file_bounded(path, MAX_CONFIG_FILE_BYTES)?;
    let raw_str = std::str::from_utf8(&raw).map_err(|_| {
        CoreError::Validation(format!("{} 配置文件不是有效 UTF-8 文本", cli_target))
    })?;
    let text = raw_str.strip_prefix('\u{feff}').unwrap_or(raw_str);
    let digest = sha256_hex(&raw);

    let (old_model, old_base_url) = match cli_target {
        "claude" => {
            let doc = parse_settings_document(text, false)?;
            let env = doc.get("env").and_then(Value::as_object);
            let m = env
                .and_then(|e| e.get(ENV_MODEL))
                .and_then(Value::as_str)
                .or_else(|| doc.get("model").and_then(Value::as_str))
                .map(ToString::to_string);
            let u = env
                .and_then(|e| e.get(ENV_BASE_URL))
                .and_then(Value::as_str)
                .map(ToString::to_string);
            (m, u)
        }
        "codex" => {
            let tbl: toml::Table = toml::from_str(text).map_err(|_| {
                CoreError::Validation(
                    "Codex 配置文件 TOML 语法无效，请检查并修正后重试".to_string(),
                )
            })?;
            let m = tbl
                .get("model")
                .and_then(toml::Value::as_str)
                .map(ToString::to_string);
            let u = tbl
                .get("model_provider")
                .and_then(toml::Value::as_str)
                .and_then(|pid| {
                    tbl.get("model_providers")
                        .and_then(toml::Value::as_table)
                        .and_then(|p| p.get(pid))
                        .and_then(toml::Value::as_table)
                        .and_then(|entry| entry.get("base_url"))
                        .and_then(toml::Value::as_str)
                })
                .map(ToString::to_string);
            (m, u)
        }
        "hermes" => {
            if !text.trim().is_empty() {
                let (_, blocks) = crate::hookup::hermes_yaml::split_top_blocks(text);
                if blocks.is_empty()
                    && text
                        .lines()
                        .map(str::trim)
                        .any(|l| !l.is_empty() && !l.starts_with('#') && !l.contains(':'))
                {
                    return Err(CoreError::Validation(
                        "Hermes 配置文件 YAML 语法无效".to_string(),
                    ));
                }
                if let Some((_, prov_lines)) = blocks.iter().find(|(k, _)| k == "providers") {
                    crate::hookup::hermes_yaml::split_provider_subs(prov_lines)?;
                }
            }
            let doc = read_hermes_config(text);
            let prov_id = doc
                .get("model")
                .and_then(Value::as_object)
                .and_then(|m| m.get("provider"))
                .and_then(Value::as_str);
            let m = doc
                .get("model")
                .and_then(Value::as_object)
                .and_then(|m| m.get("default"))
                .and_then(Value::as_str)
                .map(ToString::to_string);
            let u = prov_id
                .and_then(|pid| {
                    doc.get("providers")
                        .and_then(Value::as_object)
                        .and_then(|p| p.get(pid))
                        .and_then(Value::as_object)
                        .and_then(|entry| entry.get("base_url"))
                        .and_then(Value::as_str)
                })
                .map(ToString::to_string);
            (m, u)
        }
        "openclaw" => {
            let val: Value = serde_json::from_str(text).map_err(|_| {
                CoreError::Validation(
                    "OpenClaw openclaw.json JSON 语法无效，请检查并修正后重试".to_string(),
                )
            })?;
            let Some(doc) = val.as_object() else {
                return Err(CoreError::Validation(
                    "OpenClaw openclaw.json 顶层必须是 JSON 对象".to_string(),
                ));
            };
            let primary = doc
                .get("agents")
                .and_then(Value::as_object)
                .and_then(|a| a.get("defaults"))
                .and_then(Value::as_object)
                .and_then(|d| d.get("model"))
                .and_then(Value::as_object)
                .and_then(|m| m.get("primary"))
                .and_then(Value::as_str);
            let (pid, m) = match primary.and_then(|s| s.split_once('/')) {
                Some((p, model)) => (Some(p), Some(model.to_string())),
                None => (None, primary.map(ToString::to_string)),
            };
            let u = pid
                .and_then(|id| {
                    doc.get("models")
                        .and_then(Value::as_object)
                        .and_then(|m| m.get("providers"))
                        .and_then(Value::as_object)
                        .and_then(|p| p.get(id))
                        .and_then(Value::as_object)
                        .and_then(|entry| entry.get("baseUrl"))
                        .and_then(Value::as_str)
                })
                .map(ToString::to_string);
            (m, u)
        }
        "opencode" => crate::hookup::opencode_cli::inspect_opencode_document(text)?,
        "kimi_code" => crate::hookup::kimi_cli::inspect_kimi_document(text)?,
        "zcode" => crate::hookup::zcode_cli::inspect_zcode_document(text)?,
        "minimax_code" => crate::hookup::minimax_cli::inspect_minimax_document(text)?,
        "qwen_code" => crate::hookup::qwen_cli::inspect_qwen_document(text)?,
        other => {
            return Err(CoreError::Validation(format!("未知的接入目标：{other}")));
        }
    };

    Ok(ExistingCliSnapshot {
        exists: true,
        digest,
        old_model,
        old_base_url,
    })
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CliDiffPreviewEntry {
    pub cli_target: &'static str,
    pub resolved_path: PathBuf,
    pub will_create: bool,
    pub protocol_label: &'static str,
    pub normalized_base_url: String,
    pub billing_attribution: &'static str,
    pub old_model: Option<String>,
    pub new_model: String,
    pub out_of_allowlist: bool,
    pub masked_key: String,
    pub backup_policy: &'static str,
    pub warnings: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DryRunPreview {
    pub plan_scope: PlanScopeKind,
    pub entries: Vec<CliDiffPreviewEntry>,
    pub disclosures: Vec<&'static str>,
}

pub struct PreviewEntryInput<'a> {
    pub cli_target: &'static str,
    pub resolved_path: &'a Path,
    pub snapshot: &'a ExistingCliSnapshot,
    pub normalized_base_url: &'a str,
    pub api_mode: &'a str,
    pub new_model: &'a str,
    pub api_key: &'a str,
    pub verdict: &'a QuotaGuardVerdict,
}

fn protocol_label_for(cli_target: &str, api_mode: &str, fallback: ApiProtocol) -> &'static str {
    if cli_target == "claude" {
        return ApiProtocol::AnthropicMessages.display_label();
    }
    match api_mode.trim().to_ascii_lowercase().as_str() {
        "responses" | "codex_responses" | "openai-responses" | "openai_responses" => {
            ApiProtocol::OpenAiResponses.display_label()
        }
        "chat"
        | "chat_completions"
        | "openai"
        | "openai-completions"
        | "openai-chat-completions" => ApiProtocol::OpenAiChatCompletions.display_label(),
        "anthropic" | "anthropic_messages" | "anthropic-messages" => {
            ApiProtocol::AnthropicMessages.display_label()
        }
        _ => fallback.display_label(),
    }
}

/// Build a zero-write, redacted `DryRunPreview` from validated inputs.
pub fn build_dry_run_preview(
    plan_scope: PlanScopeKind,
    inputs: &[PreviewEntryInput<'_>],
) -> CoreResult<DryRunPreview> {
    let mut entries = Vec::with_capacity(inputs.len());
    for item in inputs {
        let spec = lookup_plan_cli_route(plan_scope, item.cli_target)
            .ok_or_else(|| CoreError::Validation("未找到对应的套餐与客户端路由规则".to_string()))?;
        let (billing_attribution, out_of_allowlist, warnings) = match item.verdict {
            QuotaGuardVerdict::Allow { .. } => ("套餐抵扣", false, Vec::new()),
            QuotaGuardVerdict::AllowWithWarning {
                out_of_allowlist,
                warnings,
                ..
            } => ("套餐抵扣", *out_of_allowlist, warnings.clone()),
            QuotaGuardVerdict::Block(reason) => {
                return Err(CoreError::Validation(reason.clone()));
            }
        };
        entries.push(CliDiffPreviewEntry {
            cli_target: item.cli_target,
            resolved_path: item.resolved_path.to_path_buf(),
            will_create: !item.snapshot.exists,
            protocol_label: protocol_label_for(item.cli_target, item.api_mode, spec.protocol),
            normalized_base_url: item.normalized_base_url.to_string(),
            billing_attribution,
            old_model: item.snapshot.old_model.clone(),
            new_model: item.new_model.to_string(),
            out_of_allowlist,
            masked_key: mask_secret_for_display(item.api_key),
            backup_policy: BACKUP_POLICY_LABEL,
            warnings,
        });
    }
    Ok(DryRunPreview {
        plan_scope,
        entries,
        disclosures: compliance_disclosures_for(plan_scope),
    })
}
