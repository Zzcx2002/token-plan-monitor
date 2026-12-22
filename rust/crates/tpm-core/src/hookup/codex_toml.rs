#![forbid(unsafe_code)]

//! Low-level TOML comment-preserving scanner and line-range helpers for `codex_cli`.

use std::collections::HashSet;

use crate::error::{CoreError, CoreResult};

pub type TomlSection = (Option<Vec<String>>, Vec<String>);

pub fn toml_quote(value: &str) -> CoreResult<String> {
    if value
        .chars()
        .any(|ch| (ch as u32) < 32 || (ch as u32) == 127)
    {
        return Err(CoreError::Validation("配置值包含非法控制字符".to_string()));
    }
    let escaped = value.replace('\\', "\\\\").replace('"', "\\\"");
    Ok(format!("\"{escaped}\""))
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TripleQuote {
    Double,
    Single,
}

impl TripleQuote {
    fn delimiter(self) -> &'static str {
        match self {
            Self::Double => "\"\"\"",
            Self::Single => "'''",
        }
    }

    fn quote_char(self) -> char {
        match self {
            Self::Double => '"',
            Self::Single => '\'',
        }
    }
}

pub fn advance_toml_scan_state(
    line: &str,
    mut triple_quote: Option<TripleQuote>,
    mut bracket_depth: usize,
) -> (Option<TripleQuote>, usize) {
    let bytes = line.as_bytes();
    let n = bytes.len();
    let mut i = 0;
    let mut in_single: Option<u8> = None;

    while i < n {
        let ch = bytes[i];
        if let Some(tq) = triple_quote {
            if bytes[i..].starts_with(tq.delimiter().as_bytes()) {
                let q = tq.quote_char() as u8;
                i += 3;
                let mut extra = 0;
                while extra < 2 && i < n && bytes[i] == q {
                    i += 1;
                    extra += 1;
                }
                triple_quote = None;
                continue;
            }
            if tq == TripleQuote::Double && ch == b'\\' {
                i += 2;
                continue;
            }
            i += 1;
            continue;
        }
        if let Some(q) = in_single {
            if q == b'"' && ch == b'\\' {
                i += 2;
                continue;
            }
            if ch == q {
                in_single = None;
            }
            i += 1;
            continue;
        }
        if ch == b'#' {
            break;
        }
        if bytes[i..].starts_with(b"\"\"\"") {
            triple_quote = Some(TripleQuote::Double);
            i += 3;
            continue;
        }
        if bytes[i..].starts_with(b"'''") {
            triple_quote = Some(TripleQuote::Single);
            i += 3;
            continue;
        }
        if ch == b'"' || ch == b'\'' {
            in_single = Some(ch);
            i += 1;
            continue;
        }
        if ch == b'[' || ch == b'{' {
            bracket_depth += 1;
        } else if (ch == b']' || ch == b'}') && bracket_depth > 0 {
            bracket_depth -= 1;
        }
        i += 1;
    }
    (triple_quote, bracket_depth)
}

pub fn parse_table_header_path(line: &str) -> Option<Vec<String>> {
    let stripped = line.trim_start();
    if !stripped.starts_with('[') {
        return None;
    }
    let probe = format!("{stripped}\n");
    let parsed: toml::Table = toml::from_str(&probe).ok()?;
    let mut parts = Vec::new();
    let mut cur = toml::Value::Table(parsed);
    loop {
        match cur {
            toml::Value::Table(tbl) if tbl.len() == 1 => {
                let (k, v) = tbl.into_iter().next()?;
                parts.push(k);
                cur = v;
            }
            toml::Value::Array(arr) if arr.len() == 1 => {
                if let Some(toml::Value::Table(t)) = arr.first() {
                    if t.is_empty() {
                        return Some(parts);
                    }
                }
                return if parts.is_empty() { None } else { Some(parts) };
            }
            toml::Value::Table(tbl) if tbl.is_empty() => {
                return if parts.is_empty() { None } else { Some(parts) };
            }
            _ => return if parts.is_empty() { None } else { Some(parts) },
        }
    }
}

pub fn parse_assignment_key(line: &str) -> Option<String> {
    let stripped = line.trim_start();
    if stripped.is_empty() || stripped.starts_with('#') || stripped.starts_with('[') {
        return None;
    }
    let bytes = stripped.as_bytes();
    let mut in_quote: Option<u8> = None;
    let mut eq_idx: Option<usize> = None;
    let mut i = 0;
    while i < bytes.len() {
        let ch = bytes[i];
        if let Some(q) = in_quote {
            if q == b'"' && ch == b'\\' {
                i += 2;
                continue;
            }
            if ch == q {
                in_quote = None;
            }
        } else if ch == b'"' || ch == b'\'' {
            in_quote = Some(ch);
        } else if ch == b'=' {
            eq_idx = Some(i);
            break;
        } else if ch == b'#' {
            return None;
        }
        i += 1;
    }
    let eq = eq_idx?;
    if eq == 0 {
        return None;
    }
    let lhs = stripped[..eq].trim();
    if lhs.is_empty() {
        return None;
    }
    let probe = format!("{lhs} = 0\n");
    let parsed: toml::Table = toml::from_str(&probe).ok()?;
    if parsed.len() == 1 {
        let (k, v) = parsed.into_iter().next()?;
        if !v.is_table() {
            return Some(k);
        }
    }
    None
}

pub fn split_toml_sections(text: &str) -> (Vec<String>, Vec<TomlSection>) {
    let mut root_lines = Vec::new();
    let mut sections = Vec::new();
    let mut current_path: Option<Vec<String>> = None;
    let mut current_lines: Vec<String> = Vec::new();
    let mut in_root = true;
    let mut triple_quote = None;
    let mut bracket_depth = 0;

    for line in text.lines() {
        if triple_quote.is_none() && bracket_depth == 0 {
            if let Some(header_path) = parse_table_header_path(line) {
                if in_root {
                    root_lines = current_lines;
                    in_root = false;
                } else {
                    sections.push((current_path, current_lines));
                }
                current_path = Some(header_path);
                current_lines = vec![line.to_string()];
                (triple_quote, bracket_depth) =
                    advance_toml_scan_state(line, triple_quote, bracket_depth);
                continue;
            }
        }
        current_lines.push(line.to_string());
        (triple_quote, bracket_depth) = advance_toml_scan_state(line, triple_quote, bracket_depth);
    }

    if in_root {
        root_lines = current_lines;
    } else {
        sections.push((current_path, current_lines));
    }
    (root_lines, sections)
}

pub fn filter_or_replace_keys(
    lines: &[String],
    updates: &[(&str, String)],
    removals: &HashSet<&str>,
    append_missing: bool,
) -> Vec<String> {
    let mut remaining: Vec<(&str, String)> = updates.to_vec();
    let mut out = Vec::new();
    let mut triple_quote = None;
    let mut bracket_depth = 0;
    let mut skip_continuation = false;

    for line in lines {
        if skip_continuation {
            (triple_quote, bracket_depth) =
                advance_toml_scan_state(line, triple_quote, bracket_depth);
            if triple_quote.is_none() && bracket_depth == 0 {
                skip_continuation = false;
            }
            continue;
        }
        if triple_quote.is_none() && bracket_depth == 0 {
            if let Some(key) = parse_assignment_key(line) {
                let rem_idx = remaining.iter().position(|(k, _)| *k == key);
                if rem_idx.is_some() || removals.contains(key.as_str()) {
                    if let Some(idx) = rem_idx {
                        let (_, val) = remaining.remove(idx);
                        out.push(format!("{key} = {val}"));
                    }
                    let (tq, bd) = advance_toml_scan_state(line, None, 0);
                    if tq.is_some() || bd > 0 {
                        triple_quote = tq;
                        bracket_depth = bd;
                        skip_continuation = true;
                    }
                    continue;
                }
            }
        }
        out.push(line.clone());
        (triple_quote, bracket_depth) = advance_toml_scan_state(line, triple_quote, bracket_depth);
    }

    if append_missing && !remaining.is_empty() {
        let mut insert_at = out.len();
        while insert_at > 0 && out[insert_at - 1].trim().is_empty() {
            insert_at -= 1;
        }
        let added: Vec<String> = remaining
            .into_iter()
            .map(|(k, v)| format!("{k} = {v}"))
            .collect();
        let tail = out.split_off(insert_at);
        out.extend(added);
        out.extend(tail);
    }
    out
}
