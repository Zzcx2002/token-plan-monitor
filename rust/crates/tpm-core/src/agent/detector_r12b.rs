#![forbid(unsafe_code)]

//! Wave R12B process-matching specializations kept separate from `detector_rules.rs`
//! so every file stays well under 600 LOC and `AGENT_CATALOG` v2 stays Oracle-frozen.

use crate::agent::detector_tokens::{
    is_interpreter, normalize_exe_name, split_cmdline_tokens, IDE_EXCLUDED_TYPES,
};

const KIMI_SCRIPT_MARKERS: &[&str] = &[".kimi-native-entry.cjs", "@moonshot-ai/kimi", "/.bin/kimi"];
const DSH_SCRIPT_MARKERS: &[&str] = &["@deepseek-ai/dsh", "/.bin/dsh"];
const COPILOT_SCRIPT_MARKERS: &[&str] = &["@github/copilot", "/.bin/copilot"];

fn is_excluded_electron_helper(exe: &str, args_lower: &str) -> bool {
    if exe.contains("crashpad") || exe.contains("shipit") || exe.contains("helper") {
        return true;
    }
    if IDE_EXCLUDED_TYPES.iter().any(|t| args_lower.contains(t)) {
        return true;
    }
    args_lower.contains("--type=utility")
        || args_lower.contains("--type=gpu-process")
        || args_lower.contains("--type=renderer")
}

fn norm_has_any_marker(args_lower: &str, markers: &[&str]) -> bool {
    let norm = args_lower.replace('\\', "/");
    markers.iter().any(|m| norm.contains(m))
}

fn owns_tokens<'a>(
    args_lower: &str,
    tokens: Option<&'a [String]>,
    buf: &'a mut Vec<String>,
) -> &'a [String] {
    match tokens {
        Some(t) => t,
        None => {
            *buf = split_cmdline_tokens(args_lower);
            buf.as_slice()
        }
    }
}

fn first_script_token(exe: &str, args_lower: &str, tokens: Option<&[String]>) -> Option<String> {
    let mut owned = Vec::new();
    let toks = owns_tokens(args_lower, tokens, &mut owned);
    let skip_first = toks
        .first()
        .is_some_and(|first| normalize_exe_name(first) == exe);
    let mut iter = toks.iter().skip(usize::from(skip_first));
    while let Some(tok) = iter.next() {
        let low = tok.as_str();
        if low == "--" {
            return iter.next().map(|s| s.replace('\\', "/"));
        }
        if matches!(low, "-e" | "--eval" | "-p" | "--print" | "-c") {
            return None;
        }
        if matches!(
            low,
            "-r" | "--require" | "--import" | "--loader" | "--conditions" | "--env-file" | "-m"
        ) {
            let _ = iter.next();
            continue;
        }
        if low.starts_with('-') {
            continue;
        }
        return Some(low.replace('\\', "/"));
    }
    None
}

fn match_kimi_code(exe: &str, args_lower: &str, tokens: Option<&[String]>) -> bool {
    if matches!(exe, "kimi" | "kimi-code") {
        return true;
    }
    is_interpreter(exe)
        && first_script_token(exe, args_lower, tokens)
            .is_some_and(|tok| norm_has_any_marker(&tok, KIMI_SCRIPT_MARKERS))
}

fn match_zcode(exe: &str, args_lower: &str) -> bool {
    if is_excluded_electron_helper(exe, args_lower) {
        return false;
    }
    crate::hookup::zcode_probe::is_zcode_process(exe, args_lower)
}

fn match_dsh(exe: &str, args_lower: &str, tokens: Option<&[String]>) -> bool {
    if is_excluded_electron_helper(exe, args_lower) {
        return false;
    }
    if matches!(exe, "dsh" | "dsh.cmd") {
        return true;
    }
    if exe == "cmd" {
        let mut owned = Vec::new();
        let toks = owns_tokens(args_lower, tokens, &mut owned);
        let Some(flag_idx) = toks.iter().position(|t| matches!(t.as_str(), "/c" | "/k")) else {
            return false;
        };
        return toks.get(flag_idx + 1).is_some_and(|cmd_tok| {
            let base = normalize_exe_name(cmd_tok);
            matches!(base.as_str(), "dsh" | "dsh.cmd")
        });
    }
    if matches!(exe, "node" | "nodejs") {
        return first_script_token(exe, args_lower, tokens)
            .is_some_and(|tok| norm_has_any_marker(&tok, DSH_SCRIPT_MARKERS));
    }
    if exe == "deepseek harness" {
        let norm = args_lower.replace('\\', "/");
        return norm.contains("--expose-internals")
            && (norm.contains("dsh-desktop-host") || norm.contains("cli.js"));
    }
    false
}

fn match_copilot_cli(exe: &str, args_lower: &str, tokens: Option<&[String]>) -> bool {
    if exe == "copilot" {
        return true;
    }
    if exe == "gh" {
        let mut owned = Vec::new();
        let toks = owns_tokens(args_lower, tokens, &mut owned);
        let skip_first = toks
            .first()
            .is_some_and(|first| normalize_exe_name(first) == "gh");
        return toks
            .iter()
            .skip(usize::from(skip_first))
            .find(|t| !t.starts_with('-'))
            .is_some_and(|sub| sub == "copilot");
    }
    is_interpreter(exe)
        && first_script_token(exe, args_lower, tokens)
            .is_some_and(|tok| norm_has_any_marker(&tok, COPILOT_SCRIPT_MARKERS))
}

/// Specialized Wave R12B matcher invoked before generic `AGENT_CATALOG` checks.
/// Returns `Some(matched)` when the agent uses a specialized rule, or `None` to fall through.
pub(crate) fn match_r12b_agent(
    agent_id: &str,
    exe: &str,
    args_lower: &str,
    tokens: Option<&[String]>,
) -> Option<bool> {
    match agent_id {
        // Strictly process-free VS Code extension agents: never match any OS process.
        "cline" | "roo_code" => Some(false),
        // Fix native Windows `mimo.exe` without mutating v2 `AGENT_CATALOG` Oracle fixture data.
        "mimo_code" if exe == "mimo" => Some(true),
        "kimi_code" => Some(match_kimi_code(exe, args_lower, tokens)),
        "zcode" => Some(match_zcode(exe, args_lower)),
        "dsh" => Some(match_dsh(exe, args_lower, tokens)),
        "copilot_cli" => Some(match_copilot_cli(exe, args_lower, tokens)),
        _ => None,
    }
}

/// Extra executable stem candidates for Wave R12B agents and the `mimo.exe` fix.
pub(crate) fn push_r12b_candidate_exes(agent_id: &str, push: &mut dyn FnMut(&str)) {
    match agent_id {
        "mimo_code" => push("mimo"),
        "dsh" => {
            for name in ["dsh", "dsh.cmd", "deepseek harness", "cmd"] {
                push(name);
            }
        }
        "zcode" => {
            for name in ["zcode", "zcode preview"] {
                push(name);
            }
        }
        "copilot_cli" => {
            for name in ["copilot", "gh"] {
                push(name);
            }
        }
        _ => {}
    }
}

/// Extra lowercase command-line marker candidates for Wave R12B agents.
pub(crate) fn push_r12b_candidate_markers(agent_id: &str, push: &mut dyn FnMut(&str)) {
    match agent_id {
        "mimo_code" => push("mimo"),
        "kimi_code" => {
            for m in KIMI_SCRIPT_MARKERS {
                push(m);
            }
        }
        "dsh" => {
            for m in DSH_SCRIPT_MARKERS {
                push(m);
            }
            push("dsh-desktop-host");
        }
        "copilot_cli" => {
            for m in COPILOT_SCRIPT_MARKERS {
                push(m);
            }
        }
        _ => {}
    }
}
