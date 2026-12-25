#![forbid(unsafe_code)]

//! 3-way managed restore-default for Claude Code `settings.json`.
//! Strictly preserves user `hooks`, `permissions`, `mcpServers`, and unrelated `env` keys.

use std::collections::BTreeMap;
use std::fmt;
use std::path::{Path, PathBuf};
use std::time::Duration;

use serde_json::{Map, Value};

use crate::atomic_io::{
    atomic_write_bytes, backup_file, guard_safe_config_path, with_external_config_lock,
    BACKUP_KEEP_COUNT,
};
use crate::error::{CoreError, CoreResult};
use crate::hookup::claude_code::{
    encode_pretty_json, read_document_bytes, ALL_TIER_KEYS, ENV_AUTH_TOKEN, ENV_AUTO_MODE,
    ENV_BASE_URL, ENV_MODEL, ENV_SHADOWING_KEY, ENV_SUBAGENT,
};
use crate::providers::signing::sha256_hex;

/// Snapshot of TPM-managed fields before apply, enabling 3-way restore without clobbering hooks.
#[derive(Clone, Default, PartialEq, Eq)]
pub struct ClaudeManagedBaseline {
    pub prior_top_model: Option<String>,
    pub prior_env: BTreeMap<String, Option<String>>,
}

impl fmt::Debug for ClaudeManagedBaseline {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let redacted_env: BTreeMap<&str, Option<&str>> = self
            .prior_env
            .iter()
            .map(|(k, v)| {
                let shown = if k == ENV_AUTH_TOKEN || k == ENV_SHADOWING_KEY {
                    v.as_ref().map(|_| "<redacted>")
                } else {
                    v.as_deref()
                };
                (k.as_str(), shown)
            })
            .collect();
        f.debug_struct("ClaudeManagedBaseline")
            .field("prior_top_model", &self.prior_top_model)
            .field("prior_env", &redacted_env)
            .finish()
    }
}

impl ClaudeManagedBaseline {
    /// Capture managed keys from an existing `settings.json` document (no secret logging).
    pub fn capture(doc: Option<&Map<String, Value>>) -> Self {
        let Some(map) = doc else {
            return Self::default();
        };
        let prior_top_model = map
            .get("model")
            .and_then(Value::as_str)
            .map(ToString::to_string);
        let env = map.get("env").and_then(Value::as_object);
        let mut prior_env = BTreeMap::new();
        for key in managed_env_keys() {
            let val = env
                .and_then(|e| e.get(key))
                .and_then(Value::as_str)
                .map(ToString::to_string);
            prior_env.insert(key.to_string(), val);
        }
        Self {
            prior_top_model,
            prior_env,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ClaudeRestoreResult {
    pub settings_path: PathBuf,
    pub backup_path: Option<PathBuf>,
    pub restored_keys: Vec<String>,
    pub removed_keys: Vec<String>,
    pub written_digest: String,
    pub changed: bool,
}

fn managed_env_keys() -> Vec<&'static str> {
    let mut keys = vec![
        ENV_BASE_URL,
        ENV_AUTH_TOKEN,
        ENV_SHADOWING_KEY,
        ENV_MODEL,
        ENV_AUTO_MODE,
        ENV_SUBAGENT,
    ];
    for &k in ALL_TIER_KEYS {
        if !keys.contains(&k) {
            keys.push(k);
        }
    }
    keys
}

/// Apply 3-way restore to a parsed `settings.json` object, preserving `hooks` and unrelated keys.
pub fn plan_claude_managed_restore(
    current: &Map<String, Value>,
    baseline: Option<&ClaudeManagedBaseline>,
) -> (Map<String, Value>, Vec<String>, Vec<String>) {
    let mut next = current.clone();
    let mut restored = Vec::new();
    let mut removed = Vec::new();

    let had_env = matches!(next.get("env"), Some(Value::Object(_)));
    let mut env = match next.get("env").cloned() {
        Some(Value::Object(m)) => m,
        _ => Map::new(),
    };
    let mut touched_env = false;
    for key in managed_env_keys() {
        let prev_opt = baseline
            .and_then(|b| b.prior_env.get(key))
            .and_then(Option::as_deref);
        let cur_opt = env.get(key);
        match (prev_opt, cur_opt) {
            (Some(prev), Some(cur)) => {
                let target_val = Value::String(prev.to_string());
                if cur != &target_val {
                    env.insert(key.to_string(), target_val);
                    restored.push(key.to_string());
                    touched_env = true;
                }
            }
            (Some(prev), None) => {
                env.insert(key.to_string(), Value::String(prev.to_string()));
                restored.push(key.to_string());
                touched_env = true;
            }
            (None, Some(_)) => {
                env.remove(key);
                removed.push(key.to_string());
                touched_env = true;
            }
            (None, None) => {}
        }
    }
    if touched_env || had_env {
        if env.is_empty() {
            next.remove("env");
        } else {
            next.insert("env".to_string(), Value::Object(env));
        }
    }

    match (
        baseline.and_then(|b| b.prior_top_model.as_deref()),
        next.get("model"),
    ) {
        (Some(prev), Some(cur)) => {
            let target_val = Value::String(prev.to_string());
            if cur != &target_val {
                next.insert("model".to_string(), target_val);
                restored.push("model".to_string());
            }
        }
        (Some(prev), None) => {
            next.insert("model".to_string(), Value::String(prev.to_string()));
            restored.push("model".to_string());
        }
        (None, Some(_)) => {
            next.remove("model");
            removed.push("model".to_string());
        }
        (None, None) => {}
    }

    (next, restored, removed)
}

/// Lock -> TOCTOU check -> backup -> 3-way restore -> atomic write for Claude Code `settings.json`.
#[inline(never)]
pub fn restore_claude_managed_default(
    data_dir: &Path,
    settings_path: &Path,
    baseline: Option<&ClaudeManagedBaseline>,
    now_secs: f64,
    expected_version: Option<&str>,
) -> CoreResult<ClaudeRestoreResult> {
    guard_safe_config_path(settings_path)?;
    with_external_config_lock(data_dir, settings_path, Duration::from_secs(10), |_| {
        let (doc_opt, had_comments, digest, raw_opt) = read_document_bytes(settings_path)?;
        if let Some(expected) = expected_version {
            if expected != digest {
                return Err(CoreError::Validation(
                    "配置已被其他程序修改，请重新查看并确认".to_string(),
                ));
            }
        }
        let Some(ref current) = doc_opt else {
            return Ok(ClaudeRestoreResult {
                settings_path: settings_path.to_path_buf(),
                backup_path: None,
                restored_keys: Vec::new(),
                removed_keys: Vec::new(),
                written_digest: String::new(),
                changed: false,
            });
        };
        let (next_doc, restored_keys, removed_keys) =
            plan_claude_managed_restore(current, baseline);
        if &next_doc == current && !had_comments {
            return Ok(ClaudeRestoreResult {
                settings_path: settings_path.to_path_buf(),
                backup_path: None,
                restored_keys,
                removed_keys,
                written_digest: digest,
                changed: false,
            });
        }
        let backup_path = match raw_opt {
            Some(ref raw) => backup_file(settings_path, now_secs, Some(raw), BACKUP_KEEP_COUNT)?,
            None => None,
        };
        let payload = encode_pretty_json(&next_doc)?;
        atomic_write_bytes(settings_path, &payload, true)?;
        Ok(ClaudeRestoreResult {
            settings_path: settings_path.to_path_buf(),
            backup_path,
            restored_keys,
            removed_keys,
            written_digest: sha256_hex(&payload),
            changed: true,
        })
    })
}
