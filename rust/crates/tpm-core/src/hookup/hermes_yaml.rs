#![forbid(unsafe_code)]

//! Low-level zero-YAML-library text block parser and line-level patch helpers
//! for Hermes Agent (`config.yaml`).

use std::collections::{BTreeMap, HashSet};

use serde_json::{Map, Value};

use crate::error::{CoreError, CoreResult};

pub type ProviderSubList = Vec<(Option<String>, Vec<String>)>;

pub fn is_yaml_key_char(b: u8) -> bool {
    b.is_ascii_alphanumeric() || matches!(b, b'_' | b'.' | b'-')
}

pub fn is_valid_slug(s: &str) -> bool {
    !s.is_empty() && s.len() <= 64 && s.bytes().all(is_yaml_key_char)
}

pub fn match_top_key(line: &str) -> Option<(&str, &str)> {
    let bytes = line.as_bytes();
    let mut key_len = 0;
    while key_len < bytes.len() && is_yaml_key_char(bytes[key_len]) {
        key_len += 1;
    }
    if key_len == 0 {
        return None;
    }
    let mut pos = key_len;
    while pos < bytes.len() && bytes[pos].is_ascii_whitespace() {
        pos += 1;
    }
    if pos < bytes.len() && bytes[pos] == b':' {
        Some((&line[..key_len], &line[pos + 1..]))
    } else {
        None
    }
}

pub fn match_child_key(line: &str) -> Option<(&str, &str, &str)> {
    let bytes = line.as_bytes();
    let mut indent_len = 0;
    while indent_len < bytes.len() && matches!(bytes[indent_len], b' ' | b'\t') {
        indent_len += 1;
    }
    if indent_len == 0 {
        return None;
    }
    let rest = &line[indent_len..];
    let (key, after_colon) = match_top_key(rest)?;
    Some((&line[..indent_len], key, after_colon))
}

pub fn yaml_str(value: &str) -> CoreResult<String> {
    if value.chars().any(|ch| {
        let cp = ch as u32;
        cp < 32 || cp == 127 || matches!(ch, '\u{0085}' | '\u{2028}' | '\u{2029}')
    }) {
        return Err(CoreError::Validation(
            "配置值包含非法控制字符或换行符".to_string(),
        ));
    }
    serde_json::to_string(value).map_err(CoreError::Json)
}

pub fn strip_inline_comment(raw: &str) -> String {
    let t = raw.trim();
    if t.is_empty() {
        return String::new();
    }
    let chars: Vec<char> = t.chars().collect();
    if matches!(chars[0], '"' | '\'') {
        let q = chars[0];
        let mut esc = false;
        let mut byte_idx = q.len_utf8();
        for i in 1..chars.len() {
            let ch = chars[i];
            if q == '"' && ch == '\\' && !esc {
                esc = true;
            } else if ch == q && !esc {
                if !(q == '\'' && i + 1 < chars.len() && chars[i + 1] == '\'') {
                    return t[..byte_idx + ch.len_utf8()].to_string();
                }
            } else {
                esc = false;
            }
            byte_idx += ch.len_utf8();
        }
        return t.to_string();
    }
    let mut byte_pos = 0;
    let mut prev_ws = true;
    for ch in t.chars() {
        if ch == '#' && prev_ws {
            return t[..byte_pos].trim_end().to_string();
        }
        prev_ws = ch.is_whitespace();
        byte_pos += ch.len_utf8();
    }
    t.to_string()
}

pub fn parse_yaml_scalar(raw: &str) -> String {
    let s = strip_inline_comment(raw);
    if s.is_empty() || matches!(s.as_str(), "{}" | "null" | "~" | "None") {
        return String::new();
    }
    if s.len() >= 2 && s.starts_with('"') && s.ends_with('"') {
        if let Ok(val) = serde_json::from_str::<Value>(&s) {
            return match val {
                Value::Null => String::new(),
                Value::String(inner) => inner,
                other => other.to_string(),
            };
        }
        return s[1..s.len() - 1].to_string();
    }
    if s.len() >= 2 && s.starts_with('\'') && s.ends_with('\'') {
        return s[1..s.len() - 1].replace("''", "'");
    }
    s
}

pub fn split_top_blocks(text: &str) -> (Vec<String>, Vec<(String, Vec<String>)>) {
    let mut pre = Vec::new();
    let mut blks: Vec<(String, Vec<String>)> = Vec::new();
    for ln in text.lines() {
        if let Some((key, _)) = match_top_key(ln) {
            blks.push((key.to_string(), vec![ln.to_string()]));
        } else if let Some((_, lines)) = blks.last_mut() {
            lines.push(ln.to_string());
        } else {
            pre.push(ln.to_string());
        }
    }
    (pre, blks)
}

pub fn split_trivia(lines: &[String]) -> (&[String], &[String]) {
    let mut i = lines.len();
    while i > 1 && (lines[i - 1].trim().is_empty() || lines[i - 1].starts_with('#')) {
        i -= 1;
    }
    (&lines[..i], &lines[i..])
}

pub fn split_sub_trivia(lines: &[String]) -> (&[String], &[String]) {
    let mut i = lines.len();
    while i > 1 && (lines[i - 1].trim().is_empty() || lines[i - 1].trim_start().starts_with('#')) {
        i -= 1;
    }
    (&lines[..i], &lines[i..])
}

pub fn split_provider_subs(body: &[String]) -> CoreResult<(String, ProviderSubList)> {
    let inline = body
        .first()
        .and_then(|l| match_top_key(l))
        .map(|(_, rest)| strip_inline_comment(rest))
        .unwrap_or_default();
    if !inline.is_empty() && !matches!(inline.as_str(), "{}" | "null" | "~" | "None") {
        return Err(CoreError::Validation(
            "不支持单行流式 providers 映射，请先展开为多行 YAML 块后再写入".to_string(),
        ));
    }
    let mut subs: ProviderSubList = Vec::new();
    let mut indent = "  ".to_string();
    let mut s_ind: Option<usize> = None;
    for ln in body.iter().skip(1) {
        if !ln.trim().is_empty() && !ln.trim_start().starts_with('#') {
            if let Some((ind, slug, _)) = match_child_key(ln) {
                if s_ind.is_none_or(|si| ind.len() <= si) {
                    s_ind = Some(ind.len());
                    indent = ind.to_string();
                    subs.push((Some(slug.to_string()), vec![ln.clone()]));
                    continue;
                }
            }
        }
        if let Some((_, last_lines)) = subs.last_mut() {
            last_lines.push(ln.clone());
        } else {
            subs.push((None, vec![ln.clone()]));
        }
    }
    Ok((indent, subs))
}

/// Built-in read-only YAML block parser for Hermes `config.yaml`.
pub fn read_hermes_config(text: &str) -> Map<String, Value> {
    let mut out = Map::new();
    let (_, blocks) = split_top_blocks(text);
    for (key, lines) in blocks {
        let inline = lines
            .first()
            .and_then(|l| match_top_key(l))
            .map(|(_, rest)| strip_inline_comment(rest))
            .unwrap_or_default();
        let (body, _) = split_trivia(&lines);
        if key == "providers" {
            let mut provs: BTreeMap<String, Map<String, Value>> = BTreeMap::new();
            let mut cur: Option<String> = None;
            let mut s_ind: Option<usize> = None;
            for ln in body.iter().skip(1) {
                if !ln.trim().is_empty() && !ln.trim_start().starts_with('#') {
                    if let Some((ind, ck, rest)) = match_child_key(ln) {
                        if s_ind.is_none_or(|si| ind.len() <= si) {
                            s_ind = Some(ind.len());
                            cur = Some(ck.to_string());
                            provs.entry(ck.to_string()).or_default();
                        } else if let Some(ref slug) = cur {
                            provs
                                .entry(slug.clone())
                                .or_default()
                                .insert(ck.to_string(), Value::String(parse_yaml_scalar(rest)));
                        }
                    }
                }
            }
            let obj: Map<String, Value> = provs
                .into_iter()
                .map(|(k, v)| (k, Value::Object(v)))
                .collect();
            out.insert("providers".to_string(), Value::Object(obj));
        } else if matches!(key.as_str(), "model" | "agent") {
            if key == "model"
                && !inline.is_empty()
                && !matches!(inline.as_str(), "{}" | "null" | "~")
            {
                let mut m = Map::new();
                m.insert(
                    "default".to_string(),
                    Value::String(parse_yaml_scalar(&inline)),
                );
                out.insert(key, Value::Object(m));
            } else {
                let mut mapping = Map::new();
                let mut child_indent: Option<usize> = None;
                for ln in body.iter().skip(1) {
                    if !ln.trim().is_empty() && !ln.trim_start().starts_with('#') {
                        if let Some((ind, ck, rest)) = match_child_key(ln) {
                            let ci = *child_indent.get_or_insert(ind.len());
                            if ind.len() == ci {
                                mapping
                                    .insert(ck.to_string(), Value::String(parse_yaml_scalar(rest)));
                            }
                        }
                    }
                }
                out.insert(key, Value::Object(mapping));
            }
        } else {
            out.insert(key, Value::String(parse_yaml_scalar(&inline)));
        }
    }
    out
}

pub fn patch_mapping_block(
    key: &str,
    lines: Option<&[String]>,
    updates: &[(&str, &str)],
    remove_keys: &[&str],
) -> CoreResult<Vec<String>> {
    let Some(lines) = lines else {
        let mut out = vec![format!("{key}:")];
        for &(k, v) in updates {
            out.push(format!("  {k}: {}", yaml_str(v)?));
        }
        return Ok(out);
    };
    let (body, trivia) = split_trivia(lines);
    let inline = body
        .first()
        .and_then(|l| match_top_key(l))
        .map(|(_, rest)| strip_inline_comment(rest))
        .unwrap_or_default();
    let mut indent = "  ".to_string();
    let mut child_indent: Option<usize> = None;
    let mut out = vec![format!("{key}:")];
    let mut seen: HashSet<&str> = HashSet::new();

    if inline.is_empty() || matches!(inline.as_str(), "{}" | "null" | "~") {
        for ln in body.iter().skip(1) {
            if !ln.trim().is_empty() && !ln.trim_start().starts_with('#') {
                if let Some((ind, sk, _)) = match_child_key(ln) {
                    if child_indent.is_none() {
                        child_indent = Some(ind.len());
                        indent = ind.to_string();
                    }
                    if Some(ind.len()) == child_indent {
                        if remove_keys.contains(&sk) {
                            continue;
                        }
                        if let Some(&(uk, uv)) = updates.iter().find(|&&(k, _)| k == sk) {
                            if seen.insert(uk) {
                                out.push(format!("{indent}{uk}: {}", yaml_str(uv)?));
                            }
                            continue;
                        }
                    }
                }
            }
            out.push(ln.clone());
        }
    }
    for &(k, v) in updates {
        if !seen.contains(k) {
            out.push(format!("{indent}{k}: {}", yaml_str(v)?));
        }
    }
    out.extend(trivia.iter().cloned());
    Ok(out)
}

pub fn upsert_top_block(
    blocks: &mut Vec<(String, Vec<String>)>,
    key: &str,
    new_lines: Vec<String>,
) {
    for (k, existing) in blocks.iter_mut() {
        if k == key {
            *existing = new_lines;
            return;
        }
    }
    if let Some((_, last_lines)) = blocks.last_mut() {
        if last_lines.last().is_some_and(|l| !l.trim().is_empty()) {
            last_lines.push(String::new());
        }
    }
    blocks.push((key.to_string(), new_lines));
}
