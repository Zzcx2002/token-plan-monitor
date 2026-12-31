#![forbid(unsafe_code)]

//! Agent-specific process matching rules (Hermes ACP, IDE/CLI variants, custom specs).

use crate::agent::catalog::AgentCatalogEntry;
use crate::agent::detector_tokens::{
    is_codex_daemon, is_gateway_daemon, is_interpreter, is_self_process, normalize_exe_name,
    split_cmdline_tokens, strip_script_ext, CODEX_DAEMON_SUBCOMMANDS, CODEX_VALUE_FLAGS,
    IDE_EXCLUDED_TYPES, IDE_WORKER_MARKERS, IGNORED_BINARIES, INTERPRETER_NAMES, KIRO_CLI_NAMES,
    ORCA_PATH_MARKERS, QODER_CLI_NAMES, QODER_CLI_PREFIXES, TRAE_CLI_NAMES,
};
use crate::agent::detector_tokens::{MatchResult, ProcessSample};
use crate::schema::agents::CustomAgentSpec;

fn is_hermes_acp_wrapper(exe: &str, args_lower: &str, tokens: Option<&[String]>) -> bool {
    if !matches!(exe, "cmd" | "python" | "python3") || !args_lower.contains("hermes") {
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
    if is_gateway_daemon(args_lower, Some(toks)) {
        return false;
    }
    if exe == "cmd" {
        let rest = if toks.len() > 1 { &toks[1..] } else { &[] };
        let has_hermes_cmd = rest.iter().any(|t| {
            let n = normalize_exe_name(t);
            let n = n.strip_suffix(".cmd").unwrap_or(&n);
            let n = n.strip_suffix(".bat").unwrap_or(n);
            matches!(n, "hermes" | "hermes-acp" | "hermes-agent")
        });
        return has_hermes_cmd && rest.iter().any(|t| t == "acp");
    }
    let has_acp = toks.len() > 1 && toks[1..].iter().any(|t| t == "acp");
    let has_hermes = args_lower.contains("hermes_cli")
        || args_lower.contains("hermes_acp")
        || args_lower.contains("hermes-acp");
    has_hermes || has_acp
}

fn is_language_server(exe: &str) -> bool {
    exe == "language_server" || exe.starts_with("language_server_")
}

fn is_antigravity_acp(exe: &str, args_lower: &str) -> bool {
    if !matches!(exe, "agy" | "antigravity") {
        return false;
    }
    let norm = args_lower.replace('\\', "/");
    if norm.contains("/orca/agy-sessions/") {
        return true;
    }
    let toks = split_cmdline_tokens(&norm);
    toks.len() > 1 && toks[1..].iter().any(|t| t == "acp")
}

pub(crate) fn detect_host_app(
    pid: u32,
    args_lower: &str,
    samples: &[ProcessSample],
) -> &'static str {
    let norm = args_lower.replace('\\', "/");
    if ORCA_PATH_MARKERS.iter().any(|m| norm.contains(m)) {
        return "orca";
    }
    let mut cur_ppid = samples
        .iter()
        .find(|s| s.pid == pid)
        .map(|s| s.ppid)
        .unwrap_or(0);
    let mut visited: Vec<u32> = vec![pid];
    while cur_ppid > 1 && !visited.contains(&cur_ppid) {
        visited.push(cur_ppid);
        let Some(parent) = samples.iter().find(|s| s.pid == cur_ppid) else {
            break;
        };
        let p_exe = normalize_exe_name(&parent.comm);
        if p_exe == "orca" || parent.comm.trim().to_lowercase().starts_with("orca helper") {
            return "orca";
        }
        cur_ppid = parent.ppid;
    }
    ""
}

fn ide_worker_spec(agent_id: &str) -> Option<(&'static [&'static str], &'static [&'static str])> {
    match agent_id {
        "cursor" => Some((&["cursor"], &["cursor"])),
        "trae" => Some((&["trae", "trae cn"], &["trae"])),
        "qoder" => Some((&["qoder", "qoder cn"], &["qoder"])),
        "windsurf" => Some((&["windsurf"], &["windsurf", "codeium"])),
        "kiro" => Some((&["kiro"], &["kiro"])),
        _ => None,
    }
}

fn is_qoder_cli_name(name: &str) -> bool {
    QODER_CLI_NAMES.contains(&name) || QODER_CLI_PREFIXES.iter().any(|p| name.starts_with(p))
}

fn parse_interp_tokens(tokens: &[String]) -> Vec<(String, String, String)> {
    let mut out = Vec::new();
    for tok in tokens.iter().skip(1) {
        if tok.starts_with('-') {
            continue;
        }
        let tok_norm = tok.replace('\\', "/");
        let tok_base = normalize_exe_name(&tok_norm);
        let stripped = strip_script_ext(&tok_base).to_string();
        out.push((tok_norm, tok_base, stripped));
        if out.len() >= 5 {
            break;
        }
    }
    out
}

fn is_ide_cli_variant(
    agent_id: &str,
    exe: &str,
    args_lower: &str,
    interp_tokens: Option<&[(String, String, String)]>,
) -> bool {
    if !matches!(agent_id, "trae" | "qoder" | "kiro") {
        return false;
    }
    if (agent_id == "trae" && TRAE_CLI_NAMES.contains(&exe))
        || (agent_id == "qoder" && is_qoder_cli_name(exe))
        || (agent_id == "kiro" && KIRO_CLI_NAMES.contains(&exe))
    {
        return true;
    }
    if !is_interpreter(exe) {
        return false;
    }
    let owned;
    let parsed: &[(String, String, String)] = match interp_tokens {
        Some(p) => p,
        None => {
            let toks = split_cmdline_tokens(args_lower);
            owned = parse_interp_tokens(&toks);
            &owned
        }
    };
    parsed.iter().any(|(tok_norm, _base, stripped)| {
        let s = stripped.as_str();
        (agent_id == "trae" && TRAE_CLI_NAMES.contains(&s))
            || (agent_id == "qoder" && (is_qoder_cli_name(s) || tok_norm.contains("@qoder/")))
            || (agent_id == "kiro" && KIRO_CLI_NAMES.contains(&s))
    })
}

fn is_ide_worker(agent_id: &str, exe: &str, args_lower: &str) -> bool {
    let Some((ide_exes, brand_tokens)) = ide_worker_spec(agent_id) else {
        return false;
    };
    if exe.contains("crashpad")
        || exe.contains("shipit")
        || exe.contains("gpu")
        || exe.contains("renderer")
    {
        return false;
    }
    if IDE_EXCLUDED_TYPES.iter().any(|t| args_lower.contains(t)) {
        return false;
    }
    if exe.contains("helper") {
        return brand_tokens.iter().any(|t| exe.contains(t)) && exe.contains("(plugin)");
    }
    if ide_exes.contains(&exe) {
        return args_lower.contains("--type=")
            && IDE_WORKER_MARKERS.iter().any(|m| args_lower.contains(m));
    }
    if is_interpreter(exe) {
        return brand_tokens.iter().any(|t| args_lower.contains(t))
            && IDE_WORKER_MARKERS.iter().any(|m| args_lower.contains(m));
    }
    false
}

pub(crate) fn is_explicit_subagent_cli(agent_id: &str, args_lower: &str) -> bool {
    let toks = split_cmdline_tokens(args_lower);
    let Some(first) = toks.first() else {
        return false;
    };
    if agent_id == "claude_code" {
        return toks.len() > 1 && toks[1..].iter().any(|t| t == "-p" || t == "--print");
    }
    if agent_id == "codex" {
        let mut i = 1usize;
        if is_interpreter(&normalize_exe_name(first)) {
            while i < toks.len() && toks[i].starts_with('-') {
                i += 1;
            }
            i += 1;
        }
        while i < toks.len() {
            let tok = toks[i].as_str();
            if CODEX_VALUE_FLAGS.contains(&tok) {
                i += 2;
                continue;
            }
            if tok.starts_with('-') {
                i += 1;
                continue;
            }
            return tok == "exec";
        }
    }
    false
}

pub(crate) fn build_match_candidates(
    enabled_entries: &[&AgentCatalogEntry],
    custom_specs: &[CustomAgentSpec],
) -> (Vec<String>, Vec<String>) {
    let mut exes: Vec<String> = Vec::new();
    let mut push_u = |s: &str| {
        if !exes.iter().any(|x| x == s) {
            exes.push(s.to_string());
        }
    };
    for &s in INTERPRETER_NAMES
        .iter()
        .chain(["cmd"].iter())
        .chain(TRAE_CLI_NAMES.iter())
        .chain(QODER_CLI_NAMES.iter())
        .chain(KIRO_CLI_NAMES.iter())
    {
        push_u(s);
    }
    for entry in enabled_entries {
        for &n in entry.process_names {
            push_u(n);
        }
        crate::agent::detector_r12b::push_r12b_candidate_exes(entry.agent_id, &mut push_u);
        push_u(entry.agent_id);
    }
    let mut custom_prefixes = Vec::new();
    for spec in custom_specs {
        let clean = spec
            .pattern
            .trim()
            .trim_matches(|c| c == '"' || c == '\'')
            .to_lowercase()
            .replace('\\', "/");
        let pat = clean.strip_suffix(".exe").unwrap_or(&clean);
        if !pat.is_empty() {
            push_u(pat);
            custom_prefixes.push(format!("{pat}-"));
        }
    }
    (exes, custom_prefixes)
}

#[allow(clippy::too_many_arguments)]
fn match_entry(
    exe: &str,
    args_lower: &str,
    entry: &AgentCatalogEntry,
    tokens: Option<&[String]>,
    interp_tokens: Option<&[(String, String, String)]>,
    is_gateway: Option<bool>,
    is_codex_d: Option<bool>,
) -> bool {
    if let Some(hit) =
        crate::agent::detector_r12b::match_r12b_agent(entry.agent_id, exe, args_lower, tokens)
    {
        return hit;
    }
    if ide_worker_spec(entry.agent_id).is_some() && is_ide_worker(entry.agent_id, exe, args_lower) {
        return true;
    }
    if exe.contains("helper") || exe.contains("crashpad") || exe.contains("shipit") {
        return false;
    }
    if is_language_server(exe) {
        return match entry.agent_id {
            "antigravity" => args_lower.contains("antigravity") || args_lower.contains("agy"),
            "windsurf" => args_lower.contains("windsurf") || args_lower.contains("codeium"),
            _ => false,
        };
    }
    if entry.agent_id == "qoder" && is_qoder_cli_name(exe) {
        return true;
    }
    if entry.agent_id == "hermes" && is_hermes_acp_wrapper(exe, args_lower, tokens) {
        return true;
    }
    if entry.process_names.contains(&exe) {
        if entry.agent_id == "codex"
            && is_codex_d.unwrap_or_else(|| is_codex_daemon(args_lower, tokens))
        {
            return false;
        }
        if matches!(entry.agent_id, "hermes" | "openclaw")
            && is_gateway.unwrap_or_else(|| is_gateway_daemon(args_lower, tokens))
        {
            return false;
        }
        if entry.is_ide_host
            && !is_ide_cli_variant(entry.agent_id, exe, args_lower, interp_tokens)
            && args_lower.contains("--type=")
        {
            return false;
        }
        return true;
    }
    if is_interpreter(exe) {
        if matches!(entry.agent_id, "hermes" | "openclaw")
            && is_gateway.unwrap_or_else(|| is_gateway_daemon(args_lower, tokens))
        {
            return false;
        }
        let owned;
        let parsed: &[(String, String, String)] = match interp_tokens {
            Some(p) => p,
            None => {
                let owned_t;
                let t = match tokens {
                    Some(toks) => toks,
                    None => {
                        owned_t = split_cmdline_tokens(args_lower);
                        &owned_t
                    }
                };
                owned = parse_interp_tokens(t);
                &owned
            }
        };
        let codex_daemon = || {
            entry.agent_id == "codex"
                && is_codex_d.unwrap_or_else(|| is_codex_daemon(args_lower, tokens))
        };
        for (tok_norm, token_base, stripped_base) in parsed {
            if entry.process_names.contains(&token_base.as_str())
                || entry.process_names.contains(&stripped_base.as_str())
                || (entry.agent_id == "qoder" && is_qoder_cli_name(stripped_base))
            {
                return !codex_daemon();
            }
            for &marker in entry.arg_markers {
                let m_norm = marker.replace('\\', "/");
                let hit = tok_norm == &m_norm
                    || tok_norm.ends_with(&m_norm)
                    || if m_norm.ends_with('/') {
                        tok_norm.contains(&m_norm)
                    } else {
                        tok_norm.contains(&format!("{m_norm}/"))
                    };
                if hit {
                    return !codex_daemon();
                }
            }
        }
    }
    if entry.is_ide_host
        && !args_lower.contains("--type=")
        && (exe == entry.agent_id || entry.process_names.contains(&exe))
    {
        let args_norm = args_lower.replace('\\', "/");
        if entry
            .arg_markers
            .iter()
            .filter(|m| m.contains(".app"))
            .any(|m| args_norm.contains(&m.replace('\\', "/")))
        {
            return true;
        }
    }
    false
}

/// Match a single OS process against enabled built-in entries and custom specs.
pub fn match_process(
    sample: &ProcessSample,
    enabled_entries: &[&AgentCatalogEntry],
    custom_specs: &[CustomAgentSpec],
) -> Option<MatchResult> {
    let (cand_exes, custom_prefixes) = build_match_candidates(enabled_entries, custom_specs);
    match_process_with_candidates(
        sample,
        enabled_entries,
        custom_specs,
        &cand_exes,
        &custom_prefixes,
    )
}

pub(crate) fn match_process_with_candidates(
    sample: &ProcessSample,
    enabled_entries: &[&AgentCatalogEntry],
    custom_specs: &[CustomAgentSpec],
    cand_exes: &[String],
    custom_prefixes: &[String],
) -> Option<MatchResult> {
    let exe = normalize_exe_name(&sample.comm);
    if exe.is_empty() || IGNORED_BINARIES.contains(&exe.as_str()) {
        return None;
    }
    let in_cands = cand_exes.contains(&exe)
        || exe.starts_with("language_server_")
        || QODER_CLI_PREFIXES.iter().any(|p| exe.starts_with(p))
        || (exe.contains("helper") && exe.contains("(plugin)"))
        || (!custom_prefixes.is_empty()
            && exe.contains('-')
            && custom_prefixes.iter().any(|p| exe.starts_with(p)));
    if !in_cands {
        return None;
    }

    let args_lower = if sample.args.is_empty() {
        sample.comm.to_lowercase()
    } else {
        sample.args.to_lowercase()
    };
    let is_interp = is_interpreter(&exe);
    let tokens_opt = (is_interp || exe == "cmd").then(|| split_cmdline_tokens(&args_lower));
    let tokens_slice = tokens_opt.as_deref();
    if is_self_process(&exe, &args_lower, tokens_slice) {
        return None;
    }
    let interp_opt = is_interp
        .then(|| tokens_slice.map(parse_interp_tokens))
        .flatten();
    let interp_slice = interp_opt.as_deref();
    let is_gateway = if is_interp {
        Some(args_lower.contains("gateway") && is_gateway_daemon(&args_lower, tokens_slice))
    } else {
        None
    };
    let is_codex_d = if is_interp {
        Some(
            CODEX_DAEMON_SUBCOMMANDS
                .iter()
                .any(|s| args_lower.contains(s))
                && is_codex_daemon(&args_lower, tokens_slice),
        )
    } else {
        None
    };

    for &entry in enabled_entries {
        if match_entry(
            &exe,
            &args_lower,
            entry,
            tokens_slice,
            interp_slice,
            is_gateway,
            is_codex_d,
        ) {
            if entry.agent_id == "antigravity" && is_antigravity_acp(&exe, &args_lower) {
                return Some(MatchResult {
                    agent_id: entry.agent_id.to_string(),
                    label: entry.label.to_string(),
                    cpu_threshold: 3.5,
                    is_ide_host: false,
                });
            }
            if is_ide_cli_variant(entry.agent_id, &exe, &args_lower, interp_slice) {
                return Some(MatchResult {
                    agent_id: entry.agent_id.to_string(),
                    label: entry.label.to_string(),
                    cpu_threshold: 3.5,
                    is_ide_host: false,
                });
            }
            let threshold = if (matches!(entry.agent_id, "antigravity" | "windsurf")
                && is_language_server(&exe))
                || (ide_worker_spec(entry.agent_id).is_some()
                    && is_ide_worker(entry.agent_id, &exe, &args_lower))
            {
                4.0
            } else {
                entry.cpu_active_threshold
            };
            return Some(MatchResult {
                agent_id: entry.agent_id.to_string(),
                label: entry.label.to_string(),
                cpu_threshold: threshold,
                is_ide_host: entry.is_ide_host,
            });
        }
    }

    for spec in custom_specs {
        let clean = spec
            .pattern
            .trim()
            .trim_matches(|c| c == '"' || c == '\'')
            .to_lowercase()
            .replace('\\', "/");
        let pat = clean.strip_suffix(".exe").unwrap_or(&clean);
        if pat.is_empty() {
            continue;
        }
        if exe == pat || exe.starts_with(&format!("{pat}-")) {
            return Some(MatchResult {
                agent_id: spec.agent_id.clone(),
                label: spec.label.clone(),
                cpu_threshold: 3.5,
                is_ide_host: false,
            });
        }
        if let Some(parsed) = interp_slice {
            for (tok_norm, token_base, stripped_base) in parsed {
                if token_base == pat
                    || stripped_base == pat
                    || token_base.starts_with(&format!("{pat}-"))
                    || (pat.contains('/')
                        && (tok_norm == pat
                            || tok_norm.ends_with(&format!("/{pat}"))
                            || tok_norm.contains(&format!("/{pat}/"))))
                {
                    return Some(MatchResult {
                        agent_id: spec.agent_id.clone(),
                        label: spec.label.clone(),
                        cpu_threshold: 3.5,
                        is_ide_host: false,
                    });
                }
            }
        }
    }
    None
}
