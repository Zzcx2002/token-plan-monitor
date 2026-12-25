#![forbid(unsafe_code)]

//! Strict URL scheme + parsed host validation for hookup confirmation guards (MEDIUM-1)
//! and atomic Claude Code `settings.json` Hook install/remove helpers (HIGH-2).

use std::path::Path;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use serde_json::{json, Map, Value};
use tpm_core::atomic_io::{
    atomic_write_bytes, backup_file, guard_safe_config_path, read_file_bounded,
    with_external_config_lock, BACKUP_KEEP_COUNT, MAX_CONFIG_FILE_BYTES,
};
use tpm_core::hookup::claude_code::parse_settings_document;
use tpm_core::hookup::url_util::{is_exact_official_remote_host, split_url, MIMO_TOKEN_PLAN_HOSTS};
use tpm_core::http::is_loopback_host;
use tpm_core::schema::read_json_value;

/// Extract `(scheme_lower, host_lower, port_opt)` safely without accepting userinfo spoofing.
pub fn parse_url_parts(raw: &str) -> Option<(String, String, Option<String>)> {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.bytes().any(|b| b <= 0x20 || b == 0x7F) {
        return None;
    }
    let sep = trimmed.find("://")?;
    let scheme = trimmed[..sep].to_ascii_lowercase();
    if scheme.is_empty() {
        return None;
    }
    let after_scheme = &trimmed[sep + 3..];
    let auth_end = after_scheme
        .find(['/', '?', '#', '\\'])
        .unwrap_or(after_scheme.len());
    let authority = &after_scheme[..auth_end];
    if authority.is_empty() {
        return None;
    }
    // Strip userinfo by taking everything strictly after the LAST `@` (blocks `volces.com@evil.com`).
    let host_port = match authority.rsplit_once('@') {
        Some((_, hp)) => hp,
        None => authority,
    };
    if host_port.is_empty() {
        return None;
    }
    let (host, port) = if let Some(rest) = host_port.strip_prefix('[') {
        let end = rest.find(']')?;
        let h = &rest[..end];
        let tail = &rest[end + 1..];
        let p = tail.strip_prefix(':').map(ToString::to_string);
        (
            crate::render::layout_kit::concat3("[", &h.to_ascii_lowercase(), "]"),
            p,
        )
    } else if let Some((h, p)) = host_port.rsplit_once(':') {
        if !p.is_empty() && p.bytes().all(|b| b.is_ascii_digit()) {
            (h.to_ascii_lowercase(), Some(p.to_string()))
        } else {
            (host_port.to_ascii_lowercase(), None)
        }
    } else {
        (host_port.to_ascii_lowercase(), None)
    };
    let clean_host = host.trim_end_matches('.').to_string();
    if clean_host.is_empty() {
        return None;
    }
    Some((scheme, clean_host, port))
}

/// Delegate SSRF check to `tpm_core::metered::proxy::ssrf::is_forbidden_host` (tests).
#[cfg(test)]
pub fn is_forbidden_ssrf_host(host: &str) -> bool {
    let h = host
        .trim()
        .trim_start_matches('[')
        .trim_end_matches(']')
        .trim_end_matches('.');
    let no_zone = h.split('%').next().unwrap_or(h);
    h.is_empty()
        || h.to_ascii_lowercase().ends_with(".internal")
        || tpm_core::metered::proxy::ssrf::is_forbidden_host(no_zone)
}

/// Validate an optional custom Base URL for a cloud plan account (`B-07`).
/// Delegates to `collector_live::validate_plan_base_url` as the single source of truth.
pub fn validate_plan_base_url(provider: &str, raw: &str) -> Result<Option<String>, String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return Ok(None);
    }
    crate::collector_live::validate_plan_base_url(provider, trimmed).map(|v| Some(v.origin))
}

/// Normalize and validate `plan_scope` against `tpm_core::schema::config::is_valid_plan_scope`.
pub fn normalize_plan_scope(provider: &str, raw: &str) -> Result<&'static str, String> {
    let canonical = match raw.trim() {
        "" | "all" => "all",
        "coding_plan" | "coding" => "coding_plan",
        "token_plan" | "token" => {
            if provider == "volcengine" {
                "agent_plan"
            } else {
                "token_plan"
            }
        }
        "agent_plan" | "agent" => "agent_plan",
        "antigravity_plan" => "antigravity_plan",
        "codex_plan" => "codex_plan",
        _ => return Err("套餐范围无效，仅支持全部、Coding 或 Token".to_string()),
    };
    if tpm_core::schema::config::is_valid_plan_scope(provider, canonical) {
        return Ok(canonical);
    }
    if provider == "xiaomi_mimo" && canonical == "coding_plan" {
        return Err("小米 MiMo 仅支持全部或 Token 套餐范围，不支持 Coding 套餐".to_string());
    }
    Err(format!(
        "{}不支持所选套餐范围，请切换为全部",
        crate::main_window::settings::friendly_provider_label(provider)
    ))
}

fn json_contains_antigravity_hook(val: &Value) -> bool {
    match val {
        Value::String(s) => s.contains("agent-hook") && s.contains("antigravity"),
        Value::Array(arr) => arr.iter().any(json_contains_antigravity_hook),
        Value::Object(map) => map.values().any(json_contains_antigravity_hook),
        _ => false,
    }
}

/// Parse `~/.gemini/config/hooks.json` and return `true` if a TPM Antigravity hook exists (`P2-2`).
pub fn has_tpm_antigravity_hook(hooks_path: &Path) -> bool {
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

/// Strictly check whether `raw` is a non-official HTTPS endpoint OR plaintext non-loopback HTTP.
/// Returns `true` for unparseable/spoofed/non-HTTP(S) URLs (fail-closed toward warning!).
pub fn is_non_official_https(raw: &str) -> bool {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return true;
    }
    let Ok(parsed) = split_url(trimmed) else {
        return true;
    };
    match parsed.scheme.as_str() {
        "http" => {
            let host = parsed.hostname.as_deref().unwrap_or("");
            parsed.has_userinfo || !is_loopback_host(host)
        }
        "https" => !is_exact_official_remote_host(&parsed),
        _ => true,
    }
}

/// Strictly verify `raw` is one of the 3 official Xiaomi MiMo Token Plan HTTPS hosts.
pub fn is_official_mimo_https(raw: &str) -> bool {
    let Ok(parsed) = split_url(raw.trim()) else {
        return false;
    };
    if parsed.scheme != "https" || parsed.has_userinfo || !parsed.port.is_none_or(|p| p == 443) {
        return false;
    }
    let host = parsed
        .hostname
        .as_deref()
        .unwrap_or("")
        .trim_end_matches('.')
        .to_ascii_lowercase();
    MIMO_TOKEN_PLAN_HOSTS.contains(&host.as_str())
}

/// Return safe canonical `scheme://host[:port]` origin (strips userinfo, path, query, fragment).
pub fn safe_url_origin(raw: &str) -> String {
    match parse_url_parts(raw) {
        Some((scheme, host, Some(port))) => format!("{scheme}://{host}:{port}"),
        Some((scheme, host, None)) => format!("{scheme}://{host}"),
        None => raw.trim().to_string(),
    }
}

const CLAUDE_HOOK_EVENTS: &[&str] = &["UserPromptSubmit", "Stop", "Notification"];

fn is_tpm_hook_entry(entry: &Value) -> bool {
    let Some(hooks) = entry.get("hooks").and_then(Value::as_array) else {
        return false;
    };
    hooks.iter().any(|h| {
        h.get("command")
            .and_then(Value::as_str)
            .is_some_and(|cmd| cmd.contains("agent-hook") && cmd.contains("claude_code"))
    })
}

/// Parse `~/.claude/settings.json` and return `true` only if a TPM Claude Code `agent-hook` entry exists.
pub fn has_tpm_claude_hook(settings_path: &Path) -> bool {
    let Ok(Some(doc)) = read_json_value(settings_path) else {
        return false;
    };
    let Some(hooks_map) = doc.get("hooks").and_then(Value::as_object) else {
        return false;
    };
    CLAUDE_HOOK_EVENTS.iter().any(|ev| {
        hooks_map
            .get(*ev)
            .and_then(Value::as_array)
            .is_some_and(|arr| arr.iter().any(is_tpm_hook_entry))
    })
}

/// Merge Token Plan Monitor Claude Code hook entries into `doc` preserving all other keys & hooks.
pub fn merge_claude_hook_install(doc: &mut Map<String, Value>, command: &str) {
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
    for &ev in CLAUDE_HOOK_EVENTS {
        let arr_val = hooks_map
            .entry(ev.to_string())
            .or_insert_with(|| Value::Array(Vec::new()));
        if !arr_val.is_array() {
            *arr_val = Value::Array(Vec::new());
        }
        if let Some(arr) = arr_val.as_array_mut() {
            arr.retain(|e| !is_tpm_hook_entry(e));
            arr.push(tpm_entry.clone());
        }
    }
}

/// Remove only Token Plan Monitor's Claude Code hook entries, preserving all user keys & hooks.
pub fn merge_claude_hook_remove(doc: &mut Map<String, Value>) -> usize {
    let mut removed = 0usize;
    let Some(hooks_map) = doc.get_mut("hooks").and_then(Value::as_object_mut) else {
        return 0;
    };
    for &ev in CLAUDE_HOOK_EVENTS {
        if let Some(arr) = hooks_map.get_mut(ev).and_then(Value::as_array_mut) {
            let before = arr.len();
            arr.retain(|e| !is_tpm_hook_entry(e));
            removed += before.saturating_sub(arr.len());
        }
    }
    removed
}

fn hook_now_secs() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

type SettingsJsoncDoc = (Map<String, Value>, Option<Vec<u8>>);

fn read_settings_jsonc_bytes(settings_path: &Path) -> Result<SettingsJsoncDoc, String> {
    if !settings_path.exists() {
        return Ok((Map::new(), None));
    }
    let raw = read_file_bounded(settings_path, MAX_CONFIG_FILE_BYTES).map_err(|e| {
        crate::render::layout_kit::concat2("读取 settings.json 失败：", &e.to_string())
    })?;
    let text = std::str::from_utf8(&raw)
        .map_err(|_| "读取 settings.json 失败：不是有效 UTF-8 文本".to_string())?;
    let clean = text.strip_prefix('\u{feff}').unwrap_or(text);
    let doc = parse_settings_document(clean, false).map_err(|e| {
        crate::render::layout_kit::concat2("读取 settings.json 失败：", &e.to_string())
    })?;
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
    use tpm_core::error::CoreError;
    guard_safe_config_path(settings_path)
        .map_err(|e| crate::render::layout_kit::concat2("路径安全检查失败：", &e.to_string()))?;
    if require_existing && !settings_path.is_file() {
        return Ok(0);
    }
    let lock_dir = lock_root_for(data_dir, settings_path);
    with_external_config_lock(lock_dir, settings_path, Duration::from_secs(10), |_| {
        let (mut doc, raw_opt) =
            read_settings_jsonc_bytes(settings_path).map_err(CoreError::Validation)?;
        let changed = mutate(&mut doc);
        if changed > 0 {
            if let Some(parent) = settings_path.parent() {
                std::fs::create_dir_all(parent)
                    .map_err(|e| CoreError::Validation(format!("创建目录失败：{e}")))?;
            }
            if let Some(ref raw) = raw_opt {
                backup_file(settings_path, hook_now_secs(), Some(raw), BACKUP_KEEP_COUNT)?;
            }
            let mut bytes = serde_json::to_vec_pretty(&Value::Object(doc))
                .map_err(|e| CoreError::Validation(format!("序列化 settings.json 失败：{e}")))?;
            bytes.push(b'\n');
            atomic_write_bytes(settings_path, &bytes, true)?;
        }
        Ok(changed)
    })
    .map_err(|e| e.to_string())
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

pub fn install_claude_hook_file(settings_path: &Path, command: &str) -> Result<(), String> {
    install_claude_hook_file_in(None, settings_path, command)
}

pub fn remove_claude_hook_file_in(
    data_dir: Option<&Path>,
    settings_path: &Path,
) -> Result<usize, String> {
    mutate_claude_hook_file(data_dir, settings_path, true, &mut merge_claude_hook_remove)
}

pub fn remove_claude_hook_file(settings_path: &Path) -> Result<usize, String> {
    remove_claude_hook_file_in(None, settings_path)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn non_official_https_blocks_substring_subdomain_and_userinfo_bypasses() {
        // Adversarial bypass attempts must ALL be flagged non-official.
        assert!(is_non_official_https("https://evil.com/?volces.com"));
        assert!(is_non_official_https(
            "https://api.xiaomimimo.com.evil.com/v1"
        ));
        assert!(is_non_official_https("https://volces.com@evil.com/v1"));
        assert!(is_non_official_https("https://evil.com/anthropic.com"));
        assert!(is_non_official_https("https://notopenai.com/v1"));
        assert_eq!(
            safe_url_origin("https://volces.com@evil.com:8443/v1?x=1"),
            "https://evil.com:8443"
        );

        // Exact official hosts pass; wildcard subdomains and PAYG MiMo host are flagged.
        assert!(!is_non_official_https(
            "https://ark.cn-beijing.volces.com/api/plan"
        ));
        assert!(!is_non_official_https("https://api.openai.com/v1"));
        assert!(!is_non_official_https(
            "https://token-plan-cn.xiaomimimo.com/anthropic"
        ));
        assert!(is_non_official_https("https://evil.aliyuncs.com/v1"));
        assert!(is_non_official_https("https://api.xiaomimimo.com/v1"));
        assert!(is_non_official_https("ftp://api.openai.com/v1"));
        assert!(!is_non_official_https("http://localhost:18765/v1"));
        assert!(!is_non_official_https("http://127.0.0.1:18765/v1"));
        // Plaintext non-loopback HTTP must be intercepted.
        assert!(is_non_official_https("http://api.xiaomimimo.com/v1"));
        assert!(is_non_official_https("http://evil.example/v1"));
        assert!(is_official_mimo_https(
            "https://token-plan-cn.xiaomimimo.com/v1"
        ));
        assert!(!is_official_mimo_https("https://api.xiaomimimo.com/v1"));
        assert!(!is_official_mimo_https(
            "http://token-plan-cn.xiaomimimo.com/v1"
        ));
        assert!(!is_official_mimo_https("https://evil.com/xiaomimimo.com"));
    }

    #[test]
    fn claude_hook_install_and_remove_preserve_user_keys_and_hooks() -> Result<(), String> {
        let dir = std::env::temp_dir().join(format!(
            "tpm-claude-hook-test-{}",
            uuid::Uuid::new_v4().simple()
        ));
        let path = dir.join("settings.json");
        std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
        let initial = json!({
            "theme": "dark",
            "hooks": {
                "UserPromptSubmit": [
                    { "matcher": "custom", "hooks": [{ "type": "command", "command": "echo user" }] }
                ]
            }
        });
        std::fs::write(
            &path,
            serde_json::to_string_pretty(&initial).map_err(|e| e.to_string())?,
        )
        .map_err(|e| e.to_string())?;

        let cmd = "\"TokenPlanMonitor.exe\" agent-hook --agent claude_code";
        install_claude_hook_file(&path, cmd)?;
        // Idempotent reinstall must not duplicate TPM entry.
        install_claude_hook_file(&path, cmd)?;
        let installed = read_json_value(&path)
            .map_err(|e| e.to_string())?
            .unwrap_or_default();
        assert_eq!(installed["theme"], "dark");
        let arr = installed["hooks"]["UserPromptSubmit"]
            .as_array()
            .ok_or("missing UserPromptSubmit array")?;
        assert_eq!(arr.len(), 2, "must keep user hook + exactly one TPM hook");

        let removed = remove_claude_hook_file(&path)?;
        assert_eq!(removed, 3);
        let after = read_json_value(&path)
            .map_err(|e| e.to_string())?
            .unwrap_or_default();
        assert_eq!(after["theme"], "dark");
        assert_eq!(
            after["hooks"]["UserPromptSubmit"].as_array().map(Vec::len),
            Some(1)
        );
        assert_eq!(
            after["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"],
            "echo user"
        );
        let _ = std::fs::remove_dir_all(&dir);
        Ok(())
    }
}
