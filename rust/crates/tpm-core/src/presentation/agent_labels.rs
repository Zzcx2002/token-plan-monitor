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
        "plan" | "planner" | "architect" | "architecture" => "规划",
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

fn lookup_generic_phrase(phrase: &str, fb: &'static str) -> Option<&'static str> {
    Some(match phrase {
        "codebase researcher"
        | "codebase explorer"
        | "code explorer"
        | "explore agent"
        | "search agent" => "探索",
        "research agent" => "调研",
        "plan agent" | "planning agent" => "规划",
        "code reviewer" | "code review" | "review agent" | "audit agent" => "审查",
        "test runner" | "verify agent" | "qa agent" | "qa verifier" | "qa tester" => "验证",
        "debug agent" => "调试",
        "general purpose" => "执行",
        "shell command" | "cli runner" | "bash runner" => "命令",
        "product manager" => "产品",
        "ui designer" | "ux designer" | "ui ux" => "设计",
        "sub agent" => fb,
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
            && (prev.is_ascii_lowercase() || prev.is_ascii_digit() || next_lo)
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
/// Splits on `_`, `-`, `→`, and whitespace before vocabulary lookup so `snake_case` is preserved.
pub fn normalize_subagent_role_zh(
    raw_role: &str,
    is_orca_dispatch: bool,
) -> (String, Option<String>) {
    let fb = fallback_badge(is_orca_dispatch);
    let trimmed = raw_role.trim();
    if trimmed.is_empty() || trimmed == "子代理" || is_internal_id(trimmed) {
        return (fb.to_string(), None);
    }
    if KNOWN_BADGES.contains(&trimmed) {
        return (trimmed.to_string(), None);
    }
    let tokens: Vec<&str> = trimmed
        .split(|c: char| matches!(c, '_' | '-' | '→') || c.is_whitespace())
        .filter(|s| {
            !s.is_empty()
                && s.chars().any(char::is_alphanumeric)
                && !is_lifecycle_noise(s)
                && !is_internal_id(s)
        })
        .collect();
    if tokens.is_empty() {
        return (fb.to_string(), None);
    }
    if tokens.len() == 1 {
        let tok = tokens[0];
        if KNOWN_BADGES.contains(&tok) {
            return (tok.to_string(), None);
        }
        if let Some(badge) = lookup_badge_token(&tok.to_ascii_lowercase()) {
            return (badge.to_string(), None);
        }
        return (
            infer_camel_badge(tok).unwrap_or(fb).to_string(),
            format_custom_name(&tokens),
        );
    }
    let lowers: Vec<String> = tokens.iter().map(|s| s.to_ascii_lowercase()).collect();
    if let Some(badge) = lookup_generic_phrase(&lowers.join(" "), fb) {
        return (badge.to_string(), None);
    }
    let matched = lowers.iter().rev().find_map(|s| lookup_badge_token(s));
    if let Some(badge) = matched {
        if lowers.iter().all(|s| lookup_badge_token(s) == Some(badge)) {
            return (badge.to_string(), None);
        }
    }
    (
        matched.unwrap_or(fb).to_string(),
        format_custom_name(&tokens),
    )
}

fn clean_title_fragment(raw: &str, reject_noise: bool) -> String {
    let trimmed = strip_forbidden_chars(raw);
    if trimmed.is_empty() || is_internal_id(raw) || is_internal_id(&trimmed) {
        return String::new();
    }
    if reject_noise
        && !raw
            .split(|c: char| matches!(c, '_' | '-' | '→') || c.is_whitespace())
            .filter(|s| !s.is_empty())
            .any(|s| !is_lifecycle_noise(s) && !is_internal_id(s))
    {
        return String::new();
    }
    let sanitized = if raw.contains('_') {
        sanitize_display_label(&raw.replace('→', " "))
    } else {
        trimmed
    };
    let clean = strip_forbidden_chars(&sanitized);
    if is_internal_id(&clean) {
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
        .filter(|s| !s.is_empty());
    let ws = clean_title_fragment(child_ws, false);
    let pws = clean_title_fragment(parent_ws, false);
    let has_ws = !ws.is_empty() && (is_orphan || pws.is_empty() || !ws.eq_ignore_ascii_case(&pws));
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
    for &key in siblings {
        *totals.entry(key).or_insert(0) += 1;
    }
    let mut seen: BTreeMap<(&str, &str, &str), usize> = BTreeMap::new();
    siblings
        .iter()
        .map(|&key @ (_, _, title)| {
            if totals.get(&key).copied().unwrap_or(0) < 2 {
                return title.to_string();
            }
            let n = seen.entry(key).and_modify(|v| *v += 1).or_insert(1);
            let mut s = String::with_capacity(title.len() + 8);
            if !title.is_empty() {
                s.push_str(title);
                s.push_str(" · ");
            }
            s.push('#');
            crate::error::push_u64(&mut s, *n as u64);
            s
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn elapsed_format_and_active_gating() {
        for (s, exp) in [
            (0, "00:00"),
            (5, "00:05"),
            (59, "00:59"),
            (60, "01:00"),
            (83, "01:23"),
            (192, "03:12"),
            (3599, "59:59"),
            (3600, "1h00"),
            (3900, "1h05"),
            (36000, "10h00"),
        ] {
            assert_eq!(format_agent_elapsed_display(s), exp, "secs={s}");
        }
        assert_eq!(resolve_agent_elapsed(true, Some(5), 0), "00:05");
        assert_eq!(resolve_agent_elapsed(true, Some(5), 78), "01:23");
        assert_eq!(resolve_agent_elapsed(true, Some(3595), 5), "1h00");
        assert_eq!(
            resolve_agent_elapsed(true, Some(u64::MAX), 10),
            "5124095576030431h00"
        );
        assert_eq!(resolve_agent_elapsed(false, Some(42), 10), "");
        assert_eq!(resolve_agent_elapsed(true, None, 10), "");
        assert_eq!(resolve_agent_elapsed(false, None, 0), "");
    }

    #[test]
    fn normalize_role_handles_separators_camel_noise_ids_and_gate9() {
        let cases = [
            ("explore", false, "探索", None),
            ("Explore", false, "探索", None),
            ("codebase_researcher", false, "探索", None),
            ("researcher", false, "调研", None),
            ("planner", false, "规划", None),
            ("code_reviewer", false, "审查", None),
            ("code-reviewer", false, "审查", None),
            ("Verifier", false, "验证", None),
            ("test_runner", false, "验证", None),
            ("debugger", false, "调试", None),
            ("general-purpose", false, "执行", None),
            ("Worker", false, "执行", None),
            ("CLI", false, "命令", None),
            ("bash_runner", false, "命令", None),
            ("product_manager", false, "产品", None),
            ("ui_designer", false, "设计", None),
            ("Track1Worker", true, "执行", Some("Track1Worker")),
            ("SchemaVerifier", false, "验证", Some("SchemaVerifier")),
            ("PM Audit", false, "审查", Some("PM Audit")),
            (
                "Database Debugger",
                false,
                "调试",
                Some("Database Debugger"),
            ),
            ("Backend Worker", true, "执行", Some("Backend Worker")),
            ("pm_audit", false, "审查", Some("PM Audit")),
            ("mystery_kind", false, "子代理", Some("Mystery Kind")),
            ("custom_role", false, "子代理", Some("Custom Role")),
            ("审查", false, "审查", None),
            ("子代理", false, "子代理", None),
            ("子代理", true, "执行", None),
            ("explore_a1b2c3d4", false, "探索", None),
            ("working_code_reviewer", true, "审查", None),
            ("pm→audit", false, "审查", Some("PM Audit")),
        ];
        for (raw, is_orca, exp_badge, exp_custom) in cases {
            let (badge, custom) = normalize_subagent_role_zh(raw, is_orca);
            assert!(
                KNOWN_BADGES.contains(&badge.as_str()) || badge == "子代理",
                "{raw}->{badge}"
            );
            assert!(!badge.contains('_') && !badge.contains('→'));
            assert_eq!(
                (badge.as_str(), custom.as_deref()),
                (exp_badge, exp_custom),
                "raw={raw}"
            );
            if let Some(name) = custom {
                assert!(
                    !name.contains('_') && !name.contains('→'),
                    "raw={raw}->{name}"
                );
            }
        }
        for noise in [
            "",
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
            "call_1234",
            "grp-1",
            "ctx_abc",
            "task_a1b2c3d4",
            "agent-42",
            "a1b2c3d4",
            "550e8400-e29b-41d4-a716-446655440000",
        ] {
            assert_eq!(
                normalize_subagent_role_zh(noise, false),
                ("子代理".into(), None),
                "{noise}"
            );
            assert_eq!(
                normalize_subagent_role_zh(noise, true),
                ("执行".into(), None),
                "{noise}"
            );
        }
    }

    #[test]
    fn title_priority_and_sibling_disambiguation() {
        assert_eq!(
            format_subagent_title("Codex", Some("Track1Worker"), "elkhorn", "elkhorn", false),
            "Codex · Track1Worker"
        );
        assert_eq!(
            format_subagent_title("Codex", Some("Track1Worker"), "elkhorn", "saithe", false),
            "Codex · Track1Worker (elkhorn)"
        );
        assert_eq!(
            format_subagent_title("Codex", Some("elkhorn"), "elkhorn", "saithe", false),
            "Codex · elkhorn"
        );
        assert_eq!(
            format_subagent_title("Antigravity", None, "elephantfish", "saithe", false),
            "Antigravity · elephantfish"
        );
        assert_eq!(
            format_subagent_title("Codex", None, "walrus", "walrus", true),
            "Codex · walrus"
        );
        assert_eq!(
            format_subagent_title("Claude", None, "saithe", "saithe", false),
            "Claude"
        );
        assert_eq!(
            format_subagent_title("Claude", Some("working"), "saithe", "saithe", false),
            "Claude"
        );
        assert_eq!(
            format_subagent_title("Claude", Some("task_a1b2c3d4"), "diatom", "saithe", false),
            "Claude · diatom"
        );
        let dirty = format_subagent_title("Claude", Some("my_role→x"), "ws_a", "ws_b", false);
        assert!(!dirty.contains('_') && !dirty.contains('→'), "{dirty}");
        assert_eq!(format_subagent_title("", None, "", "", false), "子代理");

        assert!(disambiguate_sibling_titles(&[]).is_empty());
        assert_eq!(
            disambiguate_sibling_titles(&[("claude", "探索", "Claude")]),
            vec!["Claude"]
        );
        assert_eq!(
            disambiguate_sibling_titles(&[
                ("claude", "探索", "Claude"),
                ("claude", "审查", "Claude"),
                ("codex", "探索", "Claude"),
            ]),
            vec!["Claude", "Claude", "Claude"]
        );
        assert_eq!(
            disambiguate_sibling_titles(&[
                ("claude", "探索", "Claude"),
                ("codex", "执行", "Codex · elkhorn"),
                ("claude", "探索", "Claude"),
                ("claude", "探索", "Claude"),
            ]),
            vec![
                "Claude · #1",
                "Codex · elkhorn",
                "Claude · #2",
                "Claude · #3"
            ]
        );
        assert_eq!(
            disambiguate_sibling_titles(&[
                ("codex", "执行", "Codex · elkhorn"),
                ("codex", "执行", "Codex · elkhorn")
            ]),
            vec!["Codex · elkhorn · #1", "Codex · elkhorn · #2"]
        );
    }
}
