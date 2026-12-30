#![forbid(unsafe_code)]

//! Executable/command-line normalization, candidate scoping, and daemon/self filters.

use crate::agent::catalog::{all_catalog_entries, catalog_entry_for, AgentCatalogEntry};
use crate::schema::agents::AgentPreferences;
use serde::{Deserialize, Serialize};
use std::collections::HashSet;

pub(crate) const INTERPRETER_NAMES: &[&str] = &[
    "node", "nodejs", "bun", "deno", "python", "python3", "uv", "npx", "pnpm",
];

pub(crate) const IGNORED_BINARIES: &[&str] = &[
    "rg",
    "grep",
    "egrep",
    "fgrep",
    "ps",
    "top",
    "htop",
    "pgrep",
    "pkill",
    "git",
    "vim",
    "nvim",
    "vi",
    "nano",
    "less",
    "more",
    "cat",
    "tail",
    "head",
    "sed",
    "awk",
    "find",
    "ls",
    "zsh",
    "bash",
    "sh",
    "fish",
    "tmux",
    "screen",
    "tokenplanmonitor",
    "token-plan-monitor",
    "token_plan_monitor",
];

const SELF_PROCESS_NAMES: &[&str] = &[
    "token_plan_monitor",
    "token-plan-monitor",
    "tokenplanmonitor",
];

pub(crate) const CODEX_DAEMON_SUBCOMMANDS: &[&str] =
    &["app-server", "exec-server", "mcp-server", "mcp"];
pub(crate) const CODEX_VALUE_FLAGS: &[&str] = &[
    "-c",
    "--config",
    "-m",
    "--model",
    "-p",
    "--profile",
    "--cd",
    "-i",
    "--image",
    "-s",
    "--sandbox",
    "-a",
    "--ask-for-approval",
];
const SCRIPT_EXTS: &[&str] = &[".js", ".mjs", ".cjs", ".ts", ".py"];
pub(crate) const ORCA_PATH_MARKERS: &[&str] = &[
    "/orca/agy-sessions/",
    "/orca/codex-runtime-home/",
    "/orca/workspaces/",
    "/.orca/",
];
pub(crate) const IDE_EXCLUDED_TYPES: &[&str] = &[
    "--type=gpu-process",
    "--type=renderer",
    "--type=crashpad-handler",
    "--type=zygote",
    "--type=ppapi",
    "--type=broker",
];
pub(crate) const IDE_WORKER_MARKERS: &[&str] = &[
    "--type=extensionhost",
    "--type=extension-host",
    "extensionhost",
    "extension-host",
    "ai-worker",
    "cursor-agent",
    "node.mojom.nodeservice",
];
pub(crate) const TRAE_CLI_NAMES: &[&str] = &[
    "traex",
    "traex-code-mode-host",
    "trae-cli",
    "traecli",
    "trae-agent",
];
pub(crate) const QODER_CLI_NAMES: &[&str] = &["qodercli", "qoderclicn"];
pub(crate) const QODER_CLI_PREFIXES: &[&str] = &["qodercli-", "qoderclicn-"];
pub(crate) const KIRO_CLI_NAMES: &[&str] = &["kiro-cli"];

/// One OS process observation.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ProcessSample {
    pub pid: u32,
    pub ppid: u32,
    pub cpu_percent: f64,
    pub comm: String,
    #[serde(default)]
    pub args: String,
}

/// Result of matching a single OS process to an agent entry or custom spec.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct MatchResult {
    pub agent_id: String,
    pub label: String,
    pub cpu_threshold: f64,
    pub is_ide_host: bool,
}

/// Normalize an executable name: strip quotes, normalize slashes, take basename,
/// lowercase, and strip trailing `.exe`.
pub fn normalize_exe_name(comm: &str) -> String {
    let trimmed = comm
        .trim()
        .trim_matches(|c| c == '"' || c == '\'')
        .trim()
        .replace('\\', "/");
    let stripped = trimmed.trim_end_matches('/');
    if stripped.is_empty() || (stripped.len() == 2 && stripped.ends_with(':')) {
        return String::new();
    }
    let base = stripped
        .rsplit('/')
        .next()
        .unwrap_or(stripped)
        .to_lowercase();
    base.strip_suffix(".exe").unwrap_or(&base).to_string()
}

/// Split a command line into tokens, handling quoted paths with spaces.
pub fn split_cmdline_tokens(cmdline: &str) -> Vec<String> {
    let mut tokens: Vec<String> = Vec::new();
    let mut buf = String::new();
    let mut quote: Option<char> = None;
    let mut in_token = false;
    for ch in cmdline.chars() {
        if let Some(q) = quote {
            if ch == q {
                quote = None;
            } else {
                buf.push(ch);
            }
        } else if ch == '"' || ch == '\'' {
            quote = Some(ch);
            in_token = true;
        } else if ch.is_whitespace() {
            if in_token {
                tokens.push(std::mem::take(&mut buf));
                in_token = false;
            }
        } else {
            buf.push(ch);
            in_token = true;
        }
    }
    if in_token {
        tokens.push(buf);
    }
    tokens
}

/// Return Windows candidate executable names scoped to enabled + custom agents.
pub fn candidate_exes_for(prefs: Option<&AgentPreferences>) -> HashSet<String> {
    let mut exes: HashSet<String> = HashSet::new();
    let Some(p) = prefs else {
        for entry in all_catalog_entries() {
            for &name in entry.process_names {
                exes.insert(name.to_string());
            }
            crate::agent::detector_r12b::push_r12b_candidate_exes(entry.agent_id, &mut |s| {
                exes.insert(s.to_string());
            });
        }
        for &interp in INTERPRETER_NAMES {
            exes.insert(interp.to_string());
        }
        exes.insert("cmd".to_string());
        return exes;
    };
    let mut needs_interpreters = false;
    for aid in &p.enabled_agents {
        let Some(entry) = catalog_entry_for(aid) else {
            continue;
        };
        for &name in entry.process_names {
            exes.insert(name.to_string());
        }
        crate::agent::detector_r12b::push_r12b_candidate_exes(aid, &mut |s| {
            exes.insert(s.to_string());
        });
        if aid == "hermes" {
            exes.insert("cmd".to_string());
        }
        if !entry.is_ide_host && !entry.process_names.is_empty() {
            needs_interpreters = true;
        }
    }
    if !p.custom_agents.is_empty() {
        needs_interpreters = true;
        for spec in &p.custom_agents {
            let pat = spec.pattern.trim().to_lowercase();
            if pat.is_empty() {
                continue;
            }
            if let Some(first) = split_cmdline_tokens(&pat).first() {
                let norm = normalize_exe_name(first);
                if !norm.is_empty() {
                    exes.insert(norm);
                }
            }
        }
    }
    if needs_interpreters {
        for &interp in INTERPRETER_NAMES {
            exes.insert(interp.to_string());
        }
    }
    exes
}

/// Return lowercase command-line markers scoped to enabled + custom agents.
pub fn candidate_markers_for(prefs: Option<&AgentPreferences>) -> HashSet<String> {
    let mut markers: HashSet<String> = HashSet::new();
    let add_entry = |entry: &AgentCatalogEntry, set: &mut HashSet<String>| {
        for &tok in entry.process_names.iter().chain(entry.arg_markers.iter()) {
            if !tok.is_empty() {
                set.insert(tok.to_lowercase().replace('\\', "/"));
            }
        }
        crate::agent::detector_r12b::push_r12b_candidate_markers(entry.agent_id, &mut |s| {
            set.insert(s.to_lowercase().replace('\\', "/"));
        });
    };
    let Some(p) = prefs else {
        for entry in all_catalog_entries() {
            add_entry(entry, &mut markers);
        }
        return markers;
    };
    for aid in &p.enabled_agents {
        if let Some(entry) = catalog_entry_for(aid) {
            add_entry(entry, &mut markers);
        }
    }
    for spec in &p.custom_agents {
        let cleaned = spec
            .pattern
            .trim()
            .trim_matches(|c| c == '"' || c == '\'')
            .to_lowercase()
            .replace('\\', "/");
        let m = cleaned.strip_suffix(".exe").unwrap_or(&cleaned);
        if !m.is_empty() {
            markers.insert(m.to_string());
        }
    }
    markers
}

pub(crate) fn is_interpreter(name: &str) -> bool {
    INTERPRETER_NAMES.contains(&name)
}

fn has_self_tag(token: &str) -> bool {
    SELF_PROCESS_NAMES.iter().any(|tag| token.contains(tag))
}

pub(crate) fn is_self_process(exe: &str, args_lower: &str, tokens: Option<&[String]>) -> bool {
    if has_self_tag(exe) {
        return true;
    }
    if !args_lower.contains("token") {
        return false;
    }
    let owned_toks;
    let toks: &[String] = match tokens {
        Some(t) => t,
        None => {
            owned_toks = split_cmdline_tokens(args_lower);
            &owned_toks
        }
    };
    let Some((first_tok, mut rest)) = toks.split_first() else {
        return false;
    };
    if is_interpreter(exe) && normalize_exe_name(first_tok) != exe {
        for (idx, tok) in rest.iter().enumerate() {
            if has_self_tag(tok) || has_self_tag(&normalize_exe_name(tok)) {
                return true;
            }
            if normalize_exe_name(tok) == exe {
                rest = &rest[idx + 1..];
                break;
            }
            if tok.starts_with('-') {
                break;
            }
        }
    }
    if has_self_tag(first_tok) || has_self_tag(&normalize_exe_name(first_tok)) {
        return true;
    }
    if is_interpreter(exe) {
        let mut i = 0usize;
        while i < rest.len() {
            let tok = &rest[i];
            if tok == "-m" {
                return rest
                    .get(i + 1)
                    .is_some_and(|m| has_self_tag(m) || has_self_tag(&normalize_exe_name(m)));
            }
            if let Some(m) = tok.strip_prefix("-m") {
                if !m.is_empty() {
                    return has_self_tag(m) || has_self_tag(&normalize_exe_name(m));
                }
            }
            if tok.starts_with('-') {
                i += 1;
                continue;
            }
            return has_self_tag(tok) || has_self_tag(&normalize_exe_name(tok));
        }
    }
    false
}

pub(crate) fn strip_script_ext(name: &str) -> &str {
    for &ext in SCRIPT_EXTS {
        if let Some(stripped) = name.strip_suffix(ext) {
            return stripped;
        }
    }
    name
}

fn is_daemon_subcommand(
    args_lower: &str,
    subcommands: &[&str],
    value_flags: &[&str],
    tokens: Option<&[String]>,
) -> bool {
    let owned_toks;
    let toks: &[String] = match tokens {
        Some(t) => t,
        None => {
            owned_toks = split_cmdline_tokens(args_lower);
            &owned_toks
        }
    };
    let Some(first) = toks.first() else {
        return false;
    };
    let mut i = 1usize;
    let first_exe = normalize_exe_name(first);
    if is_interpreter(&first_exe) {
        let mut consumed_entry = false;
        while i < toks.len() && toks[i].starts_with('-') {
            if toks[i] == "-c" || toks[i] == "-m" {
                i += 2;
                consumed_entry = true;
                break;
            }
            i += 1;
        }
        if !consumed_entry {
            i += 1;
        }
    } else if first_exe == "cmd" {
        while i < toks.len() && toks[i].starts_with('/') {
            i += 1;
        }
        i += 1;
    }
    while i < toks.len() {
        let tok = toks[i].as_str();
        if value_flags.contains(&tok) {
            i += 2;
            continue;
        }
        if tok.starts_with('-') {
            i += 1;
            continue;
        }
        return subcommands.contains(&tok);
    }
    false
}

pub(crate) fn is_codex_daemon(args_lower: &str, tokens: Option<&[String]>) -> bool {
    is_daemon_subcommand(
        args_lower,
        CODEX_DAEMON_SUBCOMMANDS,
        CODEX_VALUE_FLAGS,
        tokens,
    )
}

pub(crate) fn is_gateway_daemon(args_lower: &str, tokens: Option<&[String]>) -> bool {
    is_daemon_subcommand(args_lower, &["gateway"], &[], tokens)
}
