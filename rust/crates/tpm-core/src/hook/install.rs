#![forbid(unsafe_code)]

//! Atomic multi-CLI L1 Hook installer & remover with `guard_safe_config_path`,
//! `with_external_config_lock`, `.bak.<ts>` backup, `D-40` closed-source IDE refusal,
//! and byte-for-byte reverse rollback journal on failure.

use std::fs;
use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use serde_json::{json, Map, Value};

use crate::atomic_io::{
    atomic_write_bytes, backup_file, guard_safe_config_path, read_file_bounded,
    with_external_config_lock, BACKUP_KEEP_COUNT, MAX_CONFIG_FILE_BYTES,
};
use crate::error::{CoreError, CoreResult};
use crate::hook::install_rollback::{reverse_rollback_hook_states, CapturedHookPreState};
pub use crate::hook::install_rollback::{rollback_hook_journal, uninstall_l1_hooks_atomic};
use crate::hookup::claude_code::parse_settings_document;
use crate::hookup::probe::HookupEnv;
use crate::providers::signing::sha256_hex;
use crate::schema::read_json_value;

pub const CLAUDE_HOOK_EVENTS: &[&str] = &["UserPromptSubmit", "Stop", "Notification"];
pub const GEMINI_HOOK_EVENTS: &[&str] = &["BeforeTool", "AfterAgent", "Notification"];
pub const COPILOT_HOOK_EVENTS: &[&str] = &["userPromptSubmitted", "preToolUse", "sessionEnd"];

pub const HOOK_INSTALL_TARGET_IDS: &[&str] =
    &["claude_code", "qwen_code", "gemini_cli", "copilot_cli"];

/// Closed-source IDE / desktop agents where private config mutation is strictly forbidden (`D-40`).
pub const CLOSED_SOURCE_IDE_AGENTS: &[&str] =
    &["cursor", "windsurf", "trae", "qoder", "kiro", "antigravity"];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HookInstallTarget {
    ClaudeCode,
    QwenCode,
    GeminiCli,
    CopilotCli,
}

impl HookInstallTarget {
    pub fn from_agent_id(agent_id: &str) -> Option<Self> {
        match agent_id.trim() {
            "claude_code" | "claude" => Some(Self::ClaudeCode),
            "qwen_code" | "qwen" => Some(Self::QwenCode),
            "gemini_cli" | "gemini" => Some(Self::GeminiCli),
            "copilot_cli" | "copilot" => Some(Self::CopilotCli),
            _ => None,
        }
    }

    pub const fn agent_id(self) -> &'static str {
        match self {
            Self::ClaudeCode => "claude_code",
            Self::QwenCode => "qwen_code",
            Self::GeminiCli => "gemini_cli",
            Self::CopilotCli => "copilot_cli",
        }
    }

    pub fn resolve_path(self, home: &Path, env: &HookupEnv) -> PathBuf {
        match self {
            Self::ClaudeCode => env.claude_settings_path(home),
            Self::QwenCode => env.qwen_config_path(home),
            Self::GeminiCli => home.join(".gemini").join("settings.json"),
            Self::CopilotCli => home.join(".copilot").join("hooks").join("tpm-hooks.json"),
        }
    }

    pub fn hook_command(self, exe_path: &str) -> String {
        format!("\"{exe_path}\" agent-hook --agent {}", self.agent_id())
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HookRollbackEntry {
    pub agent_id: String,
    pub file_path: PathBuf,
    pub backup_path: Option<PathBuf>,
    pub existed_before: bool,
    pub pre_write_digest: String,
    pub post_write_digest: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HookInstallReport {
    pub succeeded: bool,
    pub installed_agents: Vec<String>,
    pub failed_agent: Option<String>,
    pub error_zh: Option<String>,
    pub rolled_back: bool,
    pub rollback_errors: Vec<String>,
    pub journal: Vec<HookRollbackEntry>,
}

impl HookInstallReport {
    pub(crate) fn fail_preflight(agent_id: Option<&str>, msg: String) -> Self {
        Self {
            succeeded: false,
            installed_agents: Vec::new(),
            failed_agent: agent_id.map(ToString::to_string),
            error_zh: Some(msg),
            rolled_back: false,
            rollback_errors: Vec::new(),
            journal: Vec::new(),
        }
    }
}

fn json_contains_antigravity_hook(val: &Value) -> bool {
    match val {
        Value::String(s) => s.contains("agent-hook") && s.contains("antigravity"),
        Value::Array(arr) => arr.iter().any(json_contains_antigravity_hook),
        Value::Object(map) => map.values().any(json_contains_antigravity_hook),
        _ => false,
    }
}

/// Parse `~/.gemini/config/hooks.json` and return `true` if a TPM Antigravity hook exists.
pub fn has_tpm_antigravity_hook(hooks_path: &Path) -> bool {
    if guard_safe_config_path(hooks_path).is_err() {
        return false;
    }
    let Ok(Some(doc)) = read_json_value(hooks_path) else {
        return false;
    };
    let Some(obj) = doc.as_object() else {
        return false;
    };
    obj.get("token-plan-monitor")
        .and_then(Value::as_object)
        .is_some_and(|m| !m.is_empty())
        || json_contains_antigravity_hook(&doc)
}

fn is_tpm_command_for_agent(entry: &Value, agent_id: &str) -> bool {
    if entry
        .get("command")
        .and_then(Value::as_str)
        .is_some_and(|cmd| cmd.contains("agent-hook") && cmd.contains(agent_id))
    {
        return true;
    }
    if entry
        .get("bash")
        .and_then(Value::as_str)
        .is_some_and(|cmd| cmd.contains("agent-hook") && cmd.contains(agent_id))
    {
        return true;
    }
    entry
        .get("hooks")
        .and_then(Value::as_array)
        .is_some_and(|hooks| {
            hooks.iter().any(|h| {
                h.get("command")
                    .and_then(Value::as_str)
                    .is_some_and(|cmd| cmd.contains("agent-hook") && cmd.contains(agent_id))
            })
        })
}

fn events_for_target(target: HookInstallTarget) -> &'static [&'static str] {
    match target {
        HookInstallTarget::ClaudeCode | HookInstallTarget::QwenCode => CLAUDE_HOOK_EVENTS,
        HookInstallTarget::GeminiCli => GEMINI_HOOK_EVENTS,
        HookInstallTarget::CopilotCli => COPILOT_HOOK_EVENTS,
    }
}

/// Check if `path` contains a Token Plan Monitor hook entry for `target`.
pub fn has_tpm_hook_for_target(target: HookInstallTarget, path: &Path) -> bool {
    if guard_safe_config_path(path).is_err() {
        return false;
    }
    let Ok(Some(doc)) = read_json_value(path) else {
        return false;
    };
    let Some(hooks_map) = doc.get("hooks").and_then(Value::as_object) else {
        return false;
    };
    events_for_target(target).iter().any(|ev| {
        hooks_map
            .get(*ev)
            .and_then(Value::as_array)
            .is_some_and(|arr| {
                arr.iter()
                    .any(|e| is_tpm_command_for_agent(e, target.agent_id()))
            })
    })
}

/// Parse `~/.claude/settings.json` and return `true` only if a TPM Claude Code hook exists.
pub fn has_tpm_claude_hook(settings_path: &Path) -> bool {
    has_tpm_hook_for_target(HookInstallTarget::ClaudeCode, settings_path)
}

fn merge_command_hook_events(
    doc: &mut Map<String, Value>,
    events: &[&str],
    agent_id: &str,
    command: &str,
) {
    let hooks_obj = doc
        .entry("hooks".to_string())
        .or_insert_with(|| Value::Object(Map::new()));
    if !hooks_obj.is_object() {
        *hooks_obj = Value::Object(Map::new());
    }
    let Some(hooks_map) = hooks_obj.as_object_mut() else {
        return;
    };
    let tpm_entry = json!({
        "matcher": "",
        "hooks": [{ "type": "command", "command": command }]
    });
    for &ev in events {
        let arr_val = hooks_map
            .entry(ev.to_string())
            .or_insert_with(|| Value::Array(Vec::new()));
        if !arr_val.is_array() {
            *arr_val = Value::Array(Vec::new());
        }
        if let Some(arr) = arr_val.as_array_mut() {
            arr.retain(|e| !is_tpm_command_for_agent(e, agent_id));
            arr.push(tpm_entry.clone());
        }
    }
}

fn merge_copilot_hook_install(doc: &mut Map<String, Value>, command: &str) {
    doc.entry("version".to_string()).or_insert_with(|| json!(1));
    let hooks_obj = doc
        .entry("hooks".to_string())
        .or_insert_with(|| Value::Object(Map::new()));
    if !hooks_obj.is_object() {
        *hooks_obj = Value::Object(Map::new());
    }
    let Some(hooks_map) = hooks_obj.as_object_mut() else {
        return;
    };
    let tpm_entry = json!({ "type": "command", "bash": command, "powershell": command });
    for &ev in COPILOT_HOOK_EVENTS {
        let arr_val = hooks_map
            .entry(ev.to_string())
            .or_insert_with(|| Value::Array(Vec::new()));
        if !arr_val.is_array() {
            *arr_val = Value::Array(Vec::new());
        }
        if let Some(arr) = arr_val.as_array_mut() {
            arr.retain(|e| !is_tpm_command_for_agent(e, "copilot_cli"));
            arr.push(tpm_entry.clone());
        }
    }
}

pub fn merge_hook_install_for_target(
    target: HookInstallTarget,
    doc: &mut Map<String, Value>,
    command: &str,
) {
    match target {
        HookInstallTarget::ClaudeCode => {
            merge_command_hook_events(doc, CLAUDE_HOOK_EVENTS, "claude_code", command);
        }
        HookInstallTarget::QwenCode => {
            merge_command_hook_events(doc, CLAUDE_HOOK_EVENTS, "qwen_code", command);
        }
        HookInstallTarget::GeminiCli => {
            merge_command_hook_events(doc, GEMINI_HOOK_EVENTS, "gemini_cli", command);
        }
        HookInstallTarget::CopilotCli => merge_copilot_hook_install(doc, command),
    }
}

/// Merge Token Plan Monitor Claude Code hook entries preserving all other keys & hooks.
pub fn merge_claude_hook_install(doc: &mut Map<String, Value>, command: &str) {
    merge_command_hook_events(doc, CLAUDE_HOOK_EVENTS, "claude_code", command);
}

/// Remove only Token Plan Monitor's hook entries for `target`, preserving user keys & hooks.
pub fn merge_hook_remove_for_target(
    target: HookInstallTarget,
    doc: &mut Map<String, Value>,
) -> usize {
    let mut removed = 0usize;
    let Some(hooks_map) = doc.get_mut("hooks").and_then(Value::as_object_mut) else {
        return 0;
    };
    for &ev in events_for_target(target) {
        if let Some(arr) = hooks_map.get_mut(ev).and_then(Value::as_array_mut) {
            let before = arr.len();
            arr.retain(|e| !is_tpm_command_for_agent(e, target.agent_id()));
            removed += before.saturating_sub(arr.len());
        }
    }
    removed
}

/// Remove only Token Plan Monitor's Claude Code hook entries, preserving all user keys & hooks.
pub fn merge_claude_hook_remove(doc: &mut Map<String, Value>) -> usize {
    merge_hook_remove_for_target(HookInstallTarget::ClaudeCode, doc)
}

pub(crate) fn hook_now_secs() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

type SettingsJsoncDoc = (Map<String, Value>, Option<Vec<u8>>);

pub(crate) fn read_settings_jsonc_bytes(settings_path: &Path) -> CoreResult<SettingsJsoncDoc> {
    if !settings_path.exists() {
        return Ok((Map::new(), None));
    }
    let raw = read_file_bounded(settings_path, MAX_CONFIG_FILE_BYTES)?;
    let text = std::str::from_utf8(&raw)
        .map_err(|_| CoreError::Validation("配置文件不是有效 UTF-8 文本".to_string()))?;
    let clean = text.strip_prefix('\u{feff}').unwrap_or(text);
    let doc = parse_settings_document(clean, false)?;
    Ok((doc, Some(raw)))
}

fn lock_root_for<'a>(data_dir: Option<&'a Path>, settings_path: &'a Path) -> &'a Path {
    data_dir.unwrap_or_else(|| settings_path.parent().unwrap_or(Path::new(".")))
}

#[inline(never)]
fn mutate_claude_hook_file(
    data_dir: Option<&Path>,
    settings_path: &Path,
    require_existing: bool,
    mutate: &mut dyn FnMut(&mut Map<String, Value>) -> usize,
) -> Result<usize, String> {
    guard_safe_config_path(settings_path).map_err(|e| e.to_user_zh())?;
    if require_existing && !settings_path.is_file() {
        return Ok(0);
    }
    let lock_dir = lock_root_for(data_dir, settings_path);
    with_external_config_lock(lock_dir, settings_path, Duration::from_secs(10), |_| {
        let (mut doc, raw_opt) = read_settings_jsonc_bytes(settings_path)?;
        let changed = mutate(&mut doc);
        if changed > 0 {
            if let Some(parent) = settings_path.parent() {
                fs::create_dir_all(parent).map_err(CoreError::Io)?;
            }
            if let Some(ref raw) = raw_opt {
                backup_file(settings_path, hook_now_secs(), Some(raw), BACKUP_KEEP_COUNT)?;
            }
            let mut bytes =
                serde_json::to_vec_pretty(&Value::Object(doc)).map_err(CoreError::Json)?;
            bytes.push(b'\n');
            atomic_write_bytes(settings_path, &bytes, true)?;
        }
        Ok(changed)
    })
    .map_err(|e| e.to_user_zh())
}

pub fn install_claude_hook_file_in(
    data_dir: Option<&Path>,
    settings_path: &Path,
    command: &str,
) -> Result<(), String> {
    mutate_claude_hook_file(data_dir, settings_path, false, &mut |doc| {
        merge_claude_hook_install(doc, command);
        1
    })
    .map(|_| ())
}

pub fn remove_claude_hook_file_in(
    data_dir: Option<&Path>,
    settings_path: &Path,
) -> Result<usize, String> {
    mutate_claude_hook_file(data_dir, settings_path, true, &mut merge_claude_hook_remove)
}

/// Atomically install L1 hooks for supported open CLIs with `.bak.<ts>` backups,
/// `guard_safe_config_path`, `with_external_config_lock`, `D-40` closed-source refusal,
/// and reverse byte-for-byte rollback on any error.
pub fn install_l1_hooks_atomic(
    data_dir: &Path,
    home: &Path,
    env: &HookupEnv,
    agent_ids: &[String],
    exe_path: &str,
) -> HookInstallReport {
    install_l1_hooks_atomic_with_writer(data_dir, home, env, agent_ids, exe_path, |path, bytes| {
        atomic_write_bytes(path, bytes, true)
    })
}

pub(crate) fn install_l1_hooks_atomic_with_writer<F>(
    data_dir: &Path,
    home: &Path,
    env: &HookupEnv,
    agent_ids: &[String],
    exe_path: &str,
    mut write_fn: F,
) -> HookInstallReport
where
    F: FnMut(&Path, &[u8]) -> CoreResult<()>,
{
    if agent_ids.is_empty() {
        return HookInstallReport {
            succeeded: true,
            installed_agents: Vec::new(),
            failed_agent: None,
            error_zh: None,
            rolled_back: false,
            rollback_errors: Vec::new(),
            journal: Vec::new(),
        };
    }

    let mut plan: Vec<(HookInstallTarget, PathBuf)> = Vec::with_capacity(agent_ids.len());
    for raw_id in agent_ids {
        let id = raw_id.trim();
        if CLOSED_SOURCE_IDE_AGENTS.contains(&id) {
            return HookInstallReport::fail_preflight(
                Some(id),
                format!("按 D-40 安全约束，禁止自动写入闭源应用配置：{id}"),
            );
        }
        let Some(target) = HookInstallTarget::from_agent_id(id) else {
            return HookInstallReport::fail_preflight(
                Some(id),
                format!("该 Agent 不支持自动安装 L1 Hook：{id}"),
            );
        };
        let path = target.resolve_path(home, env);
        if let Err(err) = guard_safe_config_path(&path) {
            return HookInstallReport::fail_preflight(
                Some(target.agent_id()),
                format!("不安全的配置路径：{}", err.to_user_zh()),
            );
        }
        plan.push((target, path));
    }

    let mut snaps: Vec<CapturedHookPreState> = Vec::with_capacity(plan.len());
    let mut journal: Vec<HookRollbackEntry> = Vec::with_capacity(plan.len());
    let mut installed_agents: Vec<String> = Vec::with_capacity(plan.len());
    let now_ts = hook_now_secs();

    for (target, path) in plan {
        let cmd = target.hook_command(exe_path);
        let step_res: CoreResult<(CapturedHookPreState, HookRollbackEntry)> =
            with_external_config_lock(data_dir, &path, Duration::from_secs(10), |_| {
                guard_safe_config_path(&path)?;
                let (mut doc, raw_opt) = read_settings_jsonc_bytes(&path)?;
                let pre_digest = raw_opt
                    .as_deref()
                    .map(sha256_hex)
                    .unwrap_or_else(|| sha256_hex(&[]));
                merge_hook_install_for_target(target, &mut doc, &cmd);
                if let Some(parent) = path.parent() {
                    fs::create_dir_all(parent).map_err(CoreError::Io)?;
                }
                let bak_path = match raw_opt.as_deref() {
                    Some(raw) => backup_file(&path, now_ts, Some(raw), BACKUP_KEEP_COUNT)?,
                    None => None,
                };
                let mut bytes =
                    serde_json::to_vec_pretty(&Value::Object(doc)).map_err(CoreError::Json)?;
                bytes.push(b'\n');
                write_fn(&path, &bytes)?;
                let post_digest = sha256_hex(&bytes);
                let existed_before = raw_opt.is_some();
                Ok((
                    CapturedHookPreState {
                        path: path.clone(),
                        raw_before: raw_opt,
                    },
                    HookRollbackEntry {
                        agent_id: target.agent_id().to_string(),
                        file_path: path.clone(),
                        backup_path: bak_path,
                        existed_before,
                        pre_write_digest: pre_digest,
                        post_write_digest: post_digest,
                    },
                ))
            });

        match step_res {
            Ok((snap, entry)) => {
                snaps.push(snap);
                journal.push(entry);
                installed_agents.push(target.agent_id().to_string());
            }
            Err(err) => {
                let rollback_errors = reverse_rollback_hook_states(data_dir, &snaps);
                let rolled_back = rollback_errors.is_empty();
                return HookInstallReport {
                    succeeded: false,
                    installed_agents: Vec::new(),
                    failed_agent: Some(target.agent_id().to_string()),
                    error_zh: Some(format!("写入 Hook 失败：{}", err.to_user_zh())),
                    rolled_back,
                    rollback_errors,
                    journal: Vec::new(),
                };
            }
        }
    }

    HookInstallReport {
        succeeded: true,
        installed_agents,
        failed_agent: None,
        error_zh: None,
        rolled_back: false,
        rollback_errors: Vec::new(),
        journal,
    }
}
