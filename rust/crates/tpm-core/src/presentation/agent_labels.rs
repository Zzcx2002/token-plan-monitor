#![forbid(unsafe_code)]

//! Unified agent elapsed formatting and subagent role/title normalization SSOT (`Wave R10D-0`).
//! Pure presentation logic decoupled from `tpm_core::agent::*` Golden Oracle contracts.

use std::collections::BTreeMap;

use super::labels::{humanize_display_label, sanitize_display_label};

const KNOWN_BADGES: &[&str] = &[
    "探索", "调研", "规划", "审查", "验证", "调试", "执行", "命令", "产品", "设计",
];
const INTERNAL_ID_PREFIXES: &[&str] = &[
    "call_", "call-", "grp_", "grp-", "ctx_", "ctx-", "task_", "task-", "agent_", "agent-",
];
const LIFECYCLE_NOISE: &[&str] = &[
    "working",
    "running",
    "dispatched",
    "pending",
    "starting",
    "active",
    "waiting",
    "done",
    "completed",
    "idle",
    "subagent",
    "sub",
];

fn fallback_badge(is_orca_dispatch: bool) -> &'static str {
    if is_orca_dispatch {
        "执行"
    } else {
        "子代理"
    }
}

/// Format elapsed seconds as `MM:SS` (`< 3600s`) or `HhMM` (`>= 3600s`), matching Python `00af3ac`.
pub fn format_agent_elapsed_display(total_secs: u64) -> String {
    let mut out = String::with_capacity(8);
    if total_secs < 3600 {
        crate::error::push_u64_2(&mut out, total_secs / 60);
        out.push(':');
        crate::error::push_u64_2(&mut out, total_secs % 60);
    } else {
        crate::error::push_u64(&mut out, total_secs / 3600);
        out.push('h');
        crate::error::push_u64_2(&mut out, (total_secs % 3600) / 60);
    }
    out
}

/// Resolve displayed elapsed time gated strictly on active phases and an available base duration.
pub fn resolve_agent_elapsed(
    is_active_phase: bool,
    elapsed_base_secs: Option<u64>,
    tick_delta_secs: u64,
) -> String {
    match (is_active_phase, elapsed_base_secs) {
        (true, Some(base)) => format_agent_elapsed_display(base.saturating_add(tick_delta_secs)),
        _ => String::new(),
    }
}

fn is_internal_id(raw: &str) -> bool {
    let lower = raw.trim().to_ascii_lowercase();
    if lower.is_empty() {
        return false;
    }
    if INTERNAL_ID_PREFIXES
        .iter()
        .any(|p| lower.strip_prefix(p).is_some_and(|r| !r.is_empty()))
    {
        return true;
    }
    let mut hex = 0usize;
    for b in lower.bytes() {
        if b.is_ascii_hexdigit() {
            hex += 1;
        } else if b != b'-' {
            return false;
        }
    }
    hex >= 8
}

fn is_lifecycle_noise(raw: &str) -> bool {
    let lower = raw.trim().to_ascii_lowercase();
    LIFECYCLE_NOISE.contains(&lower.as_str()) || raw.trim() == "子代理"
}

fn lookup_badge_token(lower: &str) -> Option<&'static str> {
    Some(match lower {
        "explore" | "explorer" | "search" | "searcher" => "探索",
        "research" | "researcher" | "investigate" | "investigator" => "调研",
        "plan" | "planner" | "planning" | "architect" | "architecture" => "规划",
        "review" | "reviewer" | "audit" | "auditor" => "审查",
        "verify" | "verifier" | "verification" | "test" | "tester" | "testing" | "qa" => "验证",
        "debug" | "debugger" | "troubleshoot" => "调试",
        "worker" | "exec" | "execute" | "executor" | "coder" | "coding" | "developer" | "dev"
        | "builder" | "build" | "implement" | "implementer" | "general" => "执行",
        "bash" | "shell" | "cli" | "terminal" | "cmd" | "command" => "命令",
        "pm" | "product" => "产品",
        "design" | "designer" | "ui" | "ux" => "设计",
        _ => return None,
    })
}

fn lookup_generic_phrase(phrase: &str) -> Option<&'static str> {
    Some(match phrase {
        "codebase researcher" | "codebase explorer" | "code explorer" => "探索",
        "code reviewer" | "code review" => "审查",
        "test runner" | "qa verifier" | "qa tester" => "验证",
        "general purpose" => "执行",
        "shell command" | "cli runner" | "bash runner" => "命令",
        "product manager" => "产品",
        "ui designer" | "ux designer" | "ui ux" => "设计",
        _ => return None,
    })
}

fn infer_camel_badge(token: &str) -> Option<&'static str> {
    let bytes = token.as_bytes();
    let (mut parts, mut start) = (Vec::new(), 0usize);
    for i in 1..bytes.len() {
        let (prev, cur) = (bytes[i - 1], bytes[i]);
        let next_lo = bytes.get(i + 1).is_some_and(u8::is_ascii_lowercase);
        if cur.is_ascii_uppercase()
            && (!prev.is_ascii() || prev.is_ascii_lowercase() || prev.is_ascii_digit() || next_lo)
        {
            parts.push(&token[start..i]);
            start = i;
        }
    }
    parts.push(&token[start..]);
    parts
        .iter()
        .rev()
        .find_map(|p| lookup_badge_token(&p.to_ascii_lowercase()))
}

fn exact_badge(tok: &str) -> Option<&'static str> {
    if KNOWN_BADGES.contains(&tok) {
        KNOWN_BADGES.iter().copied().find(|&b| b == tok)
    } else {
        lookup_badge_token(&tok.to_ascii_lowercase())
    }
}

fn token_badge(tok: &str) -> Option<&'static str> {
    exact_badge(tok).or_else(|| infer_camel_badge(tok))
}

fn is_coarse_sep(c: char) -> bool {
    c.is_whitespace() || matches!(c, '→' | '/' | ',' | ';' | '|' | ':')
}

fn trim_enclosing_punct(s: &str) -> &str {
    s.trim_matches(|c: char| !c.is_alphanumeric())
}

fn strip_embedded_id_tail(chunk: &str) -> &str {
    for (idx, c) in chunk.char_indices() {
        if matches!(c, '_' | '-') {
            let tail = &chunk[idx + c.len_utf8()..];
            if !tail.is_empty() && is_internal_id(tail) {
                return chunk[..idx].trim_end_matches(['_', '-']);
            }
        }
    }
    chunk
}

fn extract_role_tokens(raw: &str) -> Vec<&str> {
    let mut tokens = Vec::new();
    for raw_chunk in raw.split(is_coarse_sep) {
        let chunk = trim_enclosing_punct(raw_chunk);
        if chunk.is_empty() || is_internal_id(chunk) {
            continue;
        }
        let head = strip_embedded_id_tail(chunk);
        if head.is_empty() || is_internal_id(head) {
            continue;
        }
        for piece in head.split('_') {
            let piece = trim_enclosing_punct(piece);
            if piece.is_empty() || is_internal_id(piece) {
                continue;
            }
            for seg in piece.split('-') {
                let t = trim_enclosing_punct(seg);
                if !t.is_empty()
                    && t.chars().any(char::is_alphanumeric)
                    && !is_lifecycle_noise(t)
                    && !is_internal_id(t)
                {
                    tokens.push(t);
                }
            }
        }
    }
    tokens
}

fn strip_forbidden_chars(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len());
    let mut prev_space = true;
    for c in raw.chars() {
        let is_sep = c == '_' || c == '→' || c.is_whitespace();
        if is_sep {
            if !prev_space {
                out.push(' ');
                prev_space = true;
            }
        } else {
            out.push(c);
            prev_space = false;
        }
    }
    out.trim().to_string()
}

fn format_custom_name(tokens: &[&str]) -> Option<String> {
    let parts: Vec<String> = tokens
        .iter()
        .filter_map(|&seg| {
            let cleaned = match seg.to_ascii_lowercase().as_str() {
                "pm" => "PM".to_string(),
                "ui" => "UI".to_string(),
                "ux" => "UX".to_string(),
                "qa" => "QA".to_string(),
                _ => humanize_display_label(seg),
            };
            let safe = strip_forbidden_chars(&cleaned);
            (!safe.is_empty()).then_some(safe)
        })
        .collect();
    let joined = strip_forbidden_chars(&parts.join(" "));
    (!joined.is_empty()).then_some(joined)
}

/// Normalize a raw subagent role into `(pure_zh_badge, optional_custom_name)`.
/// Uses two-stage splitting so internal IDs, punctuation, and `snake_case` are handled cleanly.
pub fn normalize_subagent_role_zh(
    raw_role: &str,
    is_orca_dispatch: bool,
) -> (String, Option<String>) {
    let fb = fallback_badge(is_orca_dispatch);
    let trimmed = raw_role.trim();
    let core = trim_enclosing_punct(trimmed);
    if trimmed.is_empty()
        || core.is_empty()
        || core == "子代理"
        || is_internal_id(trimmed)
        || is_internal_id(core)
    {
        return (fb.to_string(), None);
    }
    if KNOWN_BADGES.contains(&core) {
        return (core.to_string(), None);
    }
    let tokens = extract_role_tokens(trimmed);
    if tokens.is_empty() {
        return (fb.to_string(), None);
    }
    if tokens.len() == 1 {
        let tok = tokens[0];
        if tok.eq_ignore_ascii_case("agent") {
            return (fb.to_string(), None);
        }
        if let Some(badge) = exact_badge(tok) {
            return (badge.to_string(), None);
        }
        return (
            infer_camel_badge(tok).unwrap_or(fb).to_string(),
            format_custom_name(&tokens),
        );
    }
    if tokens
        .last()
        .is_some_and(|t| t.eq_ignore_ascii_case("agent"))
    {
        let prefix = &tokens[..tokens.len() - 1];
        if prefix.iter().all(|s| s.eq_ignore_ascii_case("agent")) {
            return (fb.to_string(), None);
        }
        let prefix_phrase = prefix
            .iter()
            .map(|s| s.to_ascii_lowercase())
            .collect::<Vec<_>>()
            .join(" ");
        if let Some(badge) = lookup_generic_phrase(&prefix_phrase) {
            return (badge.to_string(), None);
        }
        if let Some(badge) = exact_badge(prefix[0]) {
            if prefix.iter().all(|s| exact_badge(s) == Some(badge)) {
                return (badge.to_string(), None);
            }
        }
    }
    let phrase = tokens
        .iter()
        .map(|s| s.to_ascii_lowercase())
        .collect::<Vec<_>>()
        .join(" ");
    if let Some(badge) = lookup_generic_phrase(&phrase) {
        return (badge.to_string(), None);
    }
    let matched = tokens.iter().rev().find_map(|s| token_badge(s));
    if let Some(badge) = matched {
        if tokens.iter().all(|s| exact_badge(s) == Some(badge)) {
            return (badge.to_string(), None);
        }
    }
    (
        matched.unwrap_or(fb).to_string(),
        format_custom_name(&tokens),
    )
}

fn clean_title_fragment(raw: &str, reject_noise: bool) -> String {
    if !reject_noise {
        let trimmed = strip_forbidden_chars(raw);
        let core = trim_enclosing_punct(&trimmed);
        if trimmed.is_empty()
            || core.is_empty()
            || is_internal_id(raw)
            || is_internal_id(core)
            || is_internal_id(&trimmed)
        {
            return String::new();
        }
        let sanitized = if raw.contains('_') {
            sanitize_display_label(&raw.replace('→', " "))
        } else {
            trimmed
        };
        let clean = strip_forbidden_chars(&sanitized);
        let clean_core = trim_enclosing_punct(&clean);
        return if clean_core.is_empty() || is_internal_id(&clean) || is_internal_id(clean_core) {
            String::new()
        } else {
            clean
        };
    }
    let mut parts = Vec::new();
    for raw_chunk in raw.split(is_coarse_sep) {
        let chunk = trim_enclosing_punct(raw_chunk);
        if chunk.is_empty() || is_internal_id(chunk) {
            continue;
        }
        let head = strip_embedded_id_tail(chunk);
        if head.is_empty() || is_internal_id(head) {
            continue;
        }
        let has_us = head.contains('_');
        let has_dash = head.contains('-');
        if !has_us && !has_dash {
            if !is_lifecycle_noise(head) {
                parts.push(head.to_string());
            }
            continue;
        }
        let mut any_dropped = head.len() != chunk.len();
        let mut surviving = Vec::new();
        for piece in head.split('_') {
            let piece = trim_enclosing_punct(piece);
            if piece.is_empty() || is_internal_id(piece) {
                any_dropped = true;
                continue;
            }
            for seg in piece.split('-') {
                let t = trim_enclosing_punct(seg);
                if t.is_empty()
                    || !t.chars().any(char::is_alphanumeric)
                    || is_internal_id(t)
                    || is_lifecycle_noise(t)
                {
                    any_dropped = true;
                } else {
                    surviving.push(t);
                }
            }
        }
        if surviving.is_empty() {
            continue;
        }
        if !has_us && !any_dropped {
            parts.push(head.to_string());
        } else if has_us {
            if let Some(name) = format_custom_name(&surviving) {
                parts.push(name);
            }
        } else {
            parts.push(surviving.join(" "));
        }
    }
    if parts.len() == 1 && parts[0].eq_ignore_ascii_case("agent") {
        return String::new();
    }
    let clean = strip_forbidden_chars(&parts.join(" "));
    let clean_core = trim_enclosing_punct(&clean);
    if clean_core.is_empty() || is_internal_id(&clean) || is_internal_id(clean_core) {
        String::new()
    } else {
        clean
    }
}

/// Format subagent display title using the frozen priority chain (zero `_`, zero `→`, zero raw IDs).
pub fn format_subagent_title(
    brand_short: &str,
    custom_name: Option<&str>,
    child_ws: &str,
    parent_ws: &str,
    is_orphan: bool,
) -> String {
    let brand = clean_title_fragment(brand_short, false);
    let custom = custom_name
        .map(|s| clean_title_fragment(s, true))
        .filter(|s| !s.is_empty() && (brand.is_empty() || !s.eq_ignore_ascii_case(&brand)));
    let ws = clean_title_fragment(child_ws, false);
    let pws = clean_title_fragment(parent_ws, false);
    let has_ws = !ws.is_empty()
        && (brand.is_empty() || !ws.eq_ignore_ascii_case(&brand))
        && (is_orphan || pws.is_empty() || !ws.eq_ignore_ascii_case(&pws));
    let join_brand = |tail: String| {
        if brand.is_empty() {
            tail
        } else {
            format!("{brand} · {tail}")
        }
    };
    if let Some(name) = custom {
        let tail = if has_ws && !name.eq_ignore_ascii_case(&ws) {
            format!("{name} ({ws})")
        } else {
            name
        };
        return join_brand(tail);
    }
    if has_ws {
        return join_brand(ws);
    }
    if brand.is_empty() {
        "子代理".to_string()
    } else {
        brand
    }
}

/// Append `#1`, `#2`, ... in stable order only when `(brand_id, subagent_kind, title)` collides.
pub fn disambiguate_sibling_titles(siblings: &[(&str, &str, &str)]) -> Vec<String> {
    let mut totals: BTreeMap<(&str, &str, &str), usize> = BTreeMap::new();
    for &(brand, kind, title) in siblings {
        *totals.entry((brand, kind, title.trim())).or_insert(0) += 1;
    }
    let mut seen: BTreeMap<(&str, &str, &str), usize> = BTreeMap::new();
    siblings
        .iter()
        .map(|&(brand, kind, title)| {
            let clean = title.trim();
            let key = (brand, kind, clean);
            if totals.get(&key).copied().unwrap_or(0) < 2 {
                return clean.to_string();
            }
            let n = seen.entry(key).and_modify(|v| *v += 1).or_insert(1);
            let mut s = String::with_capacity(clean.len() + 8);
            if !clean.is_empty() {
                s.push_str(clean);
                s.push_str(" · ");
            }
            s.push('#');
            crate::error::push_u64(&mut s, *n as u64);
            s
        })
        .collect()
}

#[cfg(test)]
#[path = "agent_labels_tests.rs"]
mod tests;
