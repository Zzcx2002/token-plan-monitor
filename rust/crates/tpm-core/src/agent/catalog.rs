#![forbid(unsafe_code)]

//! Built-in v2 catalog of all 14 local AI coding agents and string sanitizers.
//! Exact parity with `src/token_plan_monitor/core/agent_prefs.py`.

use std::collections::HashSet;

use serde::Serialize;

use crate::error::{CoreError, CoreResult};
use crate::schema::agents::{is_safe_pattern, CustomAgentSpec};

/// Built-in descriptor for a supported local AI coding agent.
#[derive(Debug, Clone, Copy, PartialEq, Serialize)]
pub struct AgentCatalogEntry {
    pub agent_id: &'static str,
    pub label: &'static str,
    pub short_label: &'static str,
    pub sf_symbol: &'static str,
    pub default_enabled: bool,
    pub supports_claude_hook: bool,
    pub process_names: &'static [&'static str],
    pub arg_markers: &'static [&'static str],
    pub cpu_active_threshold: f64,
    pub is_ide_host: bool,
    pub brand_icon: &'static str,
}

/// Complete v2 built-in catalog (14 agents).
pub const AGENT_CATALOG: &[AgentCatalogEntry] = &[
    AgentCatalogEntry {
        agent_id: "claude_code",
        label: "Claude Code",
        short_label: "Claude",
        sf_symbol: "terminal.fill",
        default_enabled: true,
        supports_claude_hook: true,
        process_names: &["claude", "claude-code"],
        arg_markers: &[
            "@anthropic-ai/claude-code",
            "/.bin/claude",
            "/claude.js",
            "/claude.mjs",
            "/claude.cjs",
            "\\claude.exe",
        ],
        cpu_active_threshold: 3.5,
        is_ide_host: false,
        brand_icon: "claude_code",
    },
    AgentCatalogEntry {
        agent_id: "codex",
        label: "Codex",
        short_label: "Codex",
        sf_symbol: "chevron.left.forwardslash.chevron.right",
        default_enabled: true,
        supports_claude_hook: false,
        process_names: &["codex"],
        arg_markers: &[
            "@openai/codex",
            "/.bin/codex",
            "/codex.js",
            "/codex.mjs",
            "/codex.cjs",
            "\\codex.exe",
        ],
        cpu_active_threshold: 3.5,
        is_ide_host: false,
        brand_icon: "codex",
    },
    AgentCatalogEntry {
        agent_id: "antigravity",
        label: "Antigravity",
        short_label: "Antigravity",
        sf_symbol: "sparkles",
        default_enabled: true,
        supports_claude_hook: false,
        process_names: &[
            "antigravity",
            "agy",
            "language_server",
            "language_server_macos_arm",
            "language_server_macos_x64",
            "language_server_windows_x64",
        ],
        arg_markers: &["antigravity.app", "antigravity", "agy"],
        cpu_active_threshold: 12.0,
        is_ide_host: true,
        brand_icon: "antigravity",
    },
    AgentCatalogEntry {
        agent_id: "mimo_code",
        label: "MiMo Code",
        short_label: "MiMo",
        sf_symbol: "terminal",
        default_enabled: true,
        supports_claude_hook: false,
        process_names: &["mimocode", "mimo-code"],
        arg_markers: &["mimocode", "mimo-code"],
        cpu_active_threshold: 3.5,
        is_ide_host: false,
        brand_icon: "xiaomi_mimo",
    },
    AgentCatalogEntry {
        agent_id: "cursor",
        label: "Cursor",
        short_label: "Cursor",
        sf_symbol: "cursorarrow.rays",
        default_enabled: false,
        supports_claude_hook: false,
        process_names: &["cursor", "cursor-agent"],
        arg_markers: &["cursor.app", "cursor-agent"],
        cpu_active_threshold: 12.0,
        is_ide_host: true,
        brand_icon: "cursor",
    },
    AgentCatalogEntry {
        agent_id: "opencode",
        label: "OpenCode",
        short_label: "OpenCode",
        sf_symbol: "command",
        default_enabled: false,
        supports_claude_hook: false,
        process_names: &["opencode"],
        arg_markers: &[
            "@opencode-ai/",
            "/.bin/opencode",
            "/opencode.js",
            "/opencode.mjs",
        ],
        cpu_active_threshold: 3.5,
        is_ide_host: false,
        brand_icon: "opencode",
    },
    AgentCatalogEntry {
        agent_id: "gemini_cli",
        label: "Gemini CLI",
        short_label: "Gemini",
        sf_symbol: "wand.and.stars",
        default_enabled: false,
        supports_claude_hook: false,
        process_names: &["gemini"],
        arg_markers: &[
            "@google/gemini-cli",
            "/.bin/gemini",
            "/gemini.js",
            "/gemini.mjs",
        ],
        cpu_active_threshold: 3.5,
        is_ide_host: false,
        brand_icon: "gemini_cli",
    },
    AgentCatalogEntry {
        agent_id: "hermes",
        label: "Hermes",
        short_label: "Hermes",
        sf_symbol: "bolt.horizontal.fill",
        default_enabled: true,
        supports_claude_hook: false,
        process_names: &["hermes", "hermes-acp", "hermes-agent"],
        arg_markers: &[
            "hermes-acp",
            "hermes-agent",
            "hermes_cli",
            "/.bin/hermes",
            "/bin/hermes",
            "\\hermes.exe",
            "\\hermes-acp.exe",
        ],
        cpu_active_threshold: 3.5,
        is_ide_host: false,
        brand_icon: "hermes",
    },
    AgentCatalogEntry {
        agent_id: "trae",
        label: "Trae",
        short_label: "Trae",
        sf_symbol: "sparkles.rectangle.stack",
        default_enabled: true,
        supports_claude_hook: false,
        process_names: &[
            "trae",
            "trae cn",
            "traex",
            "traex-code-mode-host",
            "trae-cli",
            "traecli",
            "trae-agent",
        ],
        arg_markers: &[
            "trae.app",
            "trae cn.app",
            "traecli",
            "traex",
            "trae-cli",
            "trae-agent",
        ],
        cpu_active_threshold: 12.0,
        is_ide_host: true,
        brand_icon: "trae",
    },
    AgentCatalogEntry {
        agent_id: "qoder",
        label: "Qoder",
        short_label: "Qoder",
        sf_symbol: "chevron.left.forwardslash.chevron.right",
        default_enabled: true,
        supports_claude_hook: false,
        process_names: &["qoder", "qoder cn", "qodercli", "qoderclicn"],
        arg_markers: &[
            "qoder.app",
            "qoder cn.app",
            "qodercli",
            "qoderclicn",
            "@qoder/",
        ],
        cpu_active_threshold: 12.0,
        is_ide_host: true,
        brand_icon: "qoder",
    },
    AgentCatalogEntry {
        agent_id: "openclaw",
        label: "OpenClaw",
        short_label: "OpenClaw",
        sf_symbol: "terminal",
        default_enabled: true,
        supports_claude_hook: false,
        process_names: &["openclaw", "openclaw-gateway"],
        arg_markers: &["openclaw", "@openclaw/", "/.bin/openclaw", "\\openclaw.ps1"],
        cpu_active_threshold: 3.5,
        is_ide_host: false,
        brand_icon: "openclaw",
    },
    AgentCatalogEntry {
        agent_id: "windsurf",
        label: "Windsurf",
        short_label: "Windsurf",
        sf_symbol: "wind",
        default_enabled: false,
        supports_claude_hook: false,
        process_names: &[
            "windsurf",
            "language_server",
            "language_server_macos_arm",
            "language_server_macos_x64",
            "language_server_windows_x64",
        ],
        arg_markers: &["windsurf.app", "windsurf", "codeium"],
        cpu_active_threshold: 12.0,
        is_ide_host: true,
        brand_icon: "windsurf",
    },
    AgentCatalogEntry {
        agent_id: "kiro",
        label: "Kiro",
        short_label: "Kiro",
        sf_symbol: "sparkle",
        default_enabled: false,
        supports_claude_hook: false,
        process_names: &["kiro", "kiro-cli"],
        arg_markers: &["kiro.app", "kiro-cli", "kiro"],
        cpu_active_threshold: 12.0,
        is_ide_host: true,
        brand_icon: "kiro",
    },
    AgentCatalogEntry {
        agent_id: "qwen_code",
        label: "Qwen Code",
        short_label: "Qwen",
        sf_symbol: "terminal",
        default_enabled: false,
        supports_claude_hook: false,
        process_names: &["qwen", "qwen-code"],
        arg_markers: &[
            "@qwen-code/qwen-code",
            "/.bin/qwen",
            "/qwen.js",
            "/qwen.mjs",
            "\\qwen.exe",
        ],
        cpu_active_threshold: 3.5,
        is_ide_host: false,
        brand_icon: "qwen",
    },
];

/// Extended Wave R12B built-in catalog entries (kept separate from `AGENT_CATALOG`
/// so `tpm-oracle` v2 fixtures stay strictly 0 diff).
pub const AGENT_CATALOG_V3_EXTRA: &[AgentCatalogEntry] = &[
    AgentCatalogEntry {
        agent_id: "kimi_code",
        label: "Kimi Code",
        short_label: "Kimi",
        sf_symbol: "terminal",
        default_enabled: true,
        supports_claude_hook: false,
        process_names: &["kimi", "kimi-code"],
        arg_markers: &[".kimi-native-entry.cjs", "/.bin/kimi", "\\kimi.exe"],
        cpu_active_threshold: 3.5,
        is_ide_host: false,
        brand_icon: "kimi",
    },
    AgentCatalogEntry {
        agent_id: "zcode",
        label: "ZCode",
        short_label: "ZCode",
        sf_symbol: "terminal",
        default_enabled: true,
        supports_claude_hook: false,
        process_names: &["zcode", "zcode preview"],
        arg_markers: &["zcode.cjs", "@zcode/cli", "apps/zcode-cli"],
        cpu_active_threshold: 3.5,
        is_ide_host: false,
        brand_icon: "zcode",
    },
    AgentCatalogEntry {
        agent_id: "minimax_code",
        label: "MiniMax Code",
        short_label: "MiniMax",
        sf_symbol: "terminal",
        default_enabled: true,
        supports_claude_hook: false,
        process_names: &["mcode", "minimax", "minimax-code", "minimax agent"],
        arg_markers: &["mcode-tools", "minimax-code", "/.bin/mcode"],
        cpu_active_threshold: 3.5,
        is_ide_host: false,
        brand_icon: "minimax",
    },
    AgentCatalogEntry {
        agent_id: "dsh",
        label: "DeepSeek Harness",
        short_label: "DSH",
        sf_symbol: "terminal",
        default_enabled: true,
        supports_claude_hook: false,
        process_names: &["dsh", "deepseek harness"],
        arg_markers: &["@deepseek-ai/dsh", "/.bin/dsh", "dsh-desktop-host"],
        cpu_active_threshold: 3.5,
        is_ide_host: false,
        brand_icon: "deepseek",
    },
    AgentCatalogEntry {
        agent_id: "copilot_cli",
        label: "GitHub Copilot CLI",
        short_label: "Copilot",
        sf_symbol: "terminal",
        default_enabled: false,
        supports_claude_hook: false,
        process_names: &["copilot"],
        arg_markers: &["@github/copilot", "/.bin/copilot"],
        cpu_active_threshold: 3.5,
        is_ide_host: false,
        brand_icon: "github_copilot",
    },
    AgentCatalogEntry {
        agent_id: "cline",
        label: "Cline",
        short_label: "Cline",
        sf_symbol: "sparkles",
        default_enabled: false,
        supports_claude_hook: false,
        process_names: &[],
        arg_markers: &[],
        cpu_active_threshold: 3.5,
        is_ide_host: false,
        brand_icon: "cline",
    },
    AgentCatalogEntry {
        agent_id: "roo_code",
        label: "Roo Code",
        short_label: "Roo",
        sf_symbol: "sparkles",
        default_enabled: false,
        supports_claude_hook: false,
        process_names: &[],
        arg_markers: &[],
        cpu_active_threshold: 3.5,
        is_ide_host: false,
        brand_icon: "roo_code",
    },
];

pub fn all_catalog_entries() -> impl Iterator<Item = &'static AgentCatalogEntry> {
    AGENT_CATALOG.iter().chain(AGENT_CATALOG_V3_EXTRA.iter())
}

pub fn catalog_entry_for(agent_id: &str) -> Option<&'static AgentCatalogEntry> {
    AGENT_CATALOG
        .iter()
        .chain(AGENT_CATALOG_V3_EXTRA.iter())
        .find(|e| e.agent_id == agent_id)
}

pub fn agent_display_label(agent_id: &str, short: bool) -> String {
    if let Some(entry) = catalog_entry_for(agent_id) {
        return if short {
            entry.short_label.to_string()
        } else {
            entry.label.to_string()
        };
    }
    if let Some(raw) = agent_id.strip_prefix("custom:") {
        if short && raw.chars().count() > 14 {
            return raw.chars().take(14).collect();
        }
        return raw.to_string();
    }
    agent_id.to_string()
}

pub fn agent_sf_symbol(agent_id: &str) -> &'static str {
    catalog_entry_for(agent_id)
        .map(|e| e.sf_symbol)
        .unwrap_or("cpu")
}

pub fn agent_brand_icon_id(agent_id: &str) -> &'static str {
    catalog_entry_for(agent_id)
        .map(|e| e.brand_icon)
        .unwrap_or("")
}

/// Replace ASCII control characters with spaces, collapse whitespace, and bound length (with `…`).
pub fn sanitize_detail(text: &str, max_length: usize) -> String {
    let collapsed = collapse_control_and_ws(text);
    let len = collapsed.chars().count();
    if len > max_length {
        let keep = max_length.saturating_sub(1).max(1);
        let prefix: String = collapsed.chars().take(keep).collect();
        return format!("{}…", prefix.trim_end());
    }
    collapsed
}

/// Strip control characters and collapse whitespace, bounding length without ellipsis.
pub fn sanitize_id(text: &str, max_length: usize) -> String {
    let collapsed = collapse_control_and_ws(text);
    let len = collapsed.chars().count();
    if len > max_length {
        let prefix: String = collapsed.chars().take(max_length).collect();
        return prefix.trim_end().to_string();
    }
    collapsed
}

fn collapse_control_and_ws(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut prev_ws = true;
    for ch in text.chars() {
        let is_ctrl = (ch as u32) <= 0x1F || (ch as u32) == 0x7F;
        if is_ctrl || ch.is_whitespace() {
            if !prev_ws {
                out.push(' ');
                prev_ws = true;
            }
        } else {
            out.push(ch);
            prev_ws = false;
        }
    }
    if out.ends_with(' ') {
        out.pop();
    }
    out
}

/// Parse comma/newline-separated process keywords into validated `CustomAgentSpec`s.
pub fn parse_custom_patterns(text: &str) -> CoreResult<Vec<CustomAgentSpec>> {
    let raw = text.trim();
    if raw.is_empty() {
        return Ok(Vec::new());
    }
    let mut specs: Vec<CustomAgentSpec> = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();
    for part in raw.split([',', '，', '\n']) {
        let token = part.trim();
        if token.is_empty() {
            continue;
        }
        if token.chars().count() > 40 || !is_safe_pattern(token) {
            return Err(CoreError::Validation(format!(
                "invalid custom process keyword: {token}"
            )));
        }
        let slug = make_custom_slug(token);
        if !seen.insert(slug.clone()) {
            continue;
        }
        specs.push(CustomAgentSpec {
            agent_id: format!("custom:{slug}"),
            label: sanitize_detail(token, 40),
            pattern: sanitize_detail(&token.to_lowercase(), 40),
            extra: Default::default(),
        });
    }
    Ok(specs)
}

pub(crate) fn make_custom_slug(token: &str) -> String {
    let mut slug = String::new();
    let mut prev_dash = false;
    for ch in token.to_lowercase().chars() {
        let allowed = ch.is_ascii_alphanumeric() || matches!(ch, '.' | '_' | '-');
        if allowed {
            slug.push(ch);
            prev_dash = false;
        } else if !prev_dash {
            slug.push('-');
            prev_dash = true;
        }
    }
    let trimmed = slug.trim_matches('-');
    let base = if trimmed.is_empty() {
        "custom"
    } else {
        trimmed
    };
    base.chars().take(32).collect()
}

pub fn format_custom_patterns(specs: &[CustomAgentSpec]) -> String {
    specs
        .iter()
        .map(|s| s.label.as_str())
        .collect::<Vec<_>>()
        .join(", ")
}
