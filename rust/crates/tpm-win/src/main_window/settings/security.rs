#![forbid(unsafe_code)]

//! Strict URL scheme + parsed host validation for hookup confirmation guards (MEDIUM-1)
//! and atomic Claude Code `settings.json` Hook install/remove helpers (HIGH-2).

#[cfg(test)]
use std::path::Path;

pub use tpm_core::hook::install::{
    has_tpm_antigravity_hook, has_tpm_claude_hook, install_claude_hook_file_in,
    remove_claude_hook_file_in,
};
use tpm_core::hookup::url_util::{is_exact_official_remote_host, split_url, MIMO_TOKEN_PLAN_HOSTS};
use tpm_core::http::is_loopback_host;
#[cfg(test)]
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

/// Strict SSRF host guard failing closed on zone IDs (`%`) and `.internal` hosts.
pub fn is_forbidden_ssrf_host(host: &str) -> bool {
    let h = host
        .trim()
        .trim_start_matches('[')
        .trim_end_matches(']')
        .trim_end_matches('.');
    h.is_empty()
        || h.contains('%')
        || h.to_ascii_lowercase().ends_with(".internal")
        || tpm_core::metered::proxy::ssrf::is_forbidden_host(h)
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

#[cfg(test)]
pub fn install_claude_hook_file(settings_path: &Path, command: &str) -> Result<(), String> {
    install_claude_hook_file_in(None, settings_path, command)
}

#[cfg(test)]
pub fn remove_claude_hook_file(settings_path: &Path) -> Result<usize, String> {
    remove_claude_hook_file_in(None, settings_path)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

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
