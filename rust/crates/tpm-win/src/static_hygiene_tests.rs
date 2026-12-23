#![forbid(unsafe_code)]

//! Gate #3: Static zero-tofu-symbol hygiene test for `rust/crates/tpm-win/src/**/*.rs`.
//! Scans non-test production code (skipping line/block/doc comments, `#[cfg(test)]` blocks,
//! and `*_tests.rs` files) for raw tofu-prone Unicode symbol literals.

use std::fs;
use std::path::{Path, PathBuf};

const TOFU_SYMBOLS: &[char] = &[
    '▸', '▾', '▴', '◂', '✓', '✕', '×', '→', '←', '‹', '›', '↻', '⟳', '⚠', '●', '○', '★', '⚙', '🔒',
    '▼', '▲', '◀', '▶',
];

#[derive(Debug, PartialEq, Eq)]
struct SymbolHit {
    file: String,
    line: usize,
    symbol: char,
    snippet: String,
}

fn collect_rs_files(dir: &Path, out: &mut Vec<PathBuf>) {
    let entries = fs::read_dir(dir)
        .unwrap_or_else(|e| panic!("Gate #3 failed to read dir {}: {e}", dir.display()));
    let mut paths: Vec<PathBuf> = entries
        .map(|e| {
            e.unwrap_or_else(|err| {
                panic!("Gate #3 failed to read entry in {}: {err}", dir.display())
            })
            .path()
        })
        .collect();
    paths.sort();
    for path in paths {
        if path.is_dir() {
            collect_rs_files(&path, out);
        } else if path.extension().and_then(|s| s.to_str()) == Some("rs") {
            let name = path
                .file_name()
                .and_then(|s| s.to_str())
                .unwrap_or_default();
            if name.ends_with("_tests.rs") || name == "static_hygiene_tests.rs" {
                continue;
            }
            out.push(path);
        }
    }
}

/// Strip comments and `#[cfg(test)] { ... }` blocks while preserving 1-based line numbers.
fn scan_source(rel_path: &str, src: &str) -> Vec<SymbolHit> {
    let chars: Vec<char> = src.chars().collect();
    let lines: Vec<&str> = src.lines().collect();
    let n = chars.len();
    let mut i = 0usize;
    let mut line = 1usize;
    let mut brace_depth = 0usize;
    let mut cfg_test_pending = false;
    let mut cfg_test_depth: Option<usize> = None;
    let mut hits = Vec::new();

    while i < n {
        let c = chars[i];
        if c == '\n' {
            line += 1;
            i += 1;
            continue;
        }

        // Line comments (`//`, `///`, `//!`).
        if c == '/' && i + 1 < n && chars[i + 1] == '/' {
            while i < n && chars[i] != '\n' {
                i += 1;
            }
            continue;
        }

        // Nested block comments (`/* ... */`).
        if c == '/' && i + 1 < n && chars[i + 1] == '*' {
            let mut depth = 1usize;
            i += 2;
            while i < n && depth > 0 {
                if chars[i] == '\n' {
                    line += 1;
                    i += 1;
                } else if chars[i] == '/' && i + 1 < n && chars[i + 1] == '*' {
                    depth += 1;
                    i += 2;
                } else if chars[i] == '*' && i + 1 < n && chars[i + 1] == '/' {
                    depth -= 1;
                    i += 2;
                } else {
                    i += 1;
                }
            }
            continue;
        }

        // Detect `#[cfg(test)]` attribute before a `{ ... }` module/item block.
        if c == '#' && cfg_test_depth.is_none() && starts_with_cfg_test(&chars[i..]) {
            cfg_test_pending = true;
            // Advance to end of attribute `]`.
            while i < n && chars[i] != ']' {
                if chars[i] == '\n' {
                    line += 1;
                }
                i += 1;
            }
            i = (i + 1).min(n);
            continue;
        }

        // Skip raw string literal bodies cleanly while still checking their contents if outside tests.
        if c == 'r' && i + 1 < n && (chars[i + 1] == '"' || chars[i + 1] == '#') {
            if let Some((content_start, content_end, after_end)) = parse_raw_string(&chars, i) {
                if cfg_test_depth.is_none() {
                    let mut ln = line;
                    for &sc in &chars[content_start..content_end] {
                        if sc == '\n' {
                            ln += 1;
                        } else if TOFU_SYMBOLS.contains(&sc) {
                            let snip = lines
                                .get(ln.saturating_sub(1))
                                .copied()
                                .unwrap_or("")
                                .trim()
                                .to_string();
                            hits.push(SymbolHit {
                                file: rel_path.to_string(),
                                line: ln,
                                symbol: sc,
                                snippet: snip,
                            });
                        }
                    }
                }
                for &sc in &chars[i..after_end] {
                    if sc == '\n' {
                        line += 1;
                    }
                }
                i = after_end;
                continue;
            }
        }

        // Regular string literal.
        if c == '"' {
            i += 1;
            while i < n {
                let sc = chars[i];
                if sc == '\\' {
                    if let Some((decoded, next_i)) = parse_unicode_escape(&chars, i) {
                        if cfg_test_depth.is_none() && TOFU_SYMBOLS.contains(&decoded) {
                            let snip = lines
                                .get(line.saturating_sub(1))
                                .copied()
                                .unwrap_or("")
                                .trim()
                                .to_string();
                            hits.push(SymbolHit {
                                file: rel_path.to_string(),
                                line,
                                symbol: decoded,
                                snippet: snip,
                            });
                        }
                        i = next_i;
                        continue;
                    }
                    i += 1;
                    if i < n && chars[i] == '\n' {
                        line += 1;
                    }
                    i = (i + 1).min(n);
                    continue;
                }
                if sc == '"' {
                    i += 1;
                    break;
                }
                if sc == '\n' {
                    line += 1;
                } else if cfg_test_depth.is_none() && TOFU_SYMBOLS.contains(&sc) {
                    let snip = lines
                        .get(line.saturating_sub(1))
                        .copied()
                        .unwrap_or("")
                        .trim()
                        .to_string();
                    hits.push(SymbolHit {
                        file: rel_path.to_string(),
                        line,
                        symbol: sc,
                        snippet: snip,
                    });
                }
                i += 1;
            }
            continue;
        }

        // Char literal (distinguish from lifetime `'a`).
        if c == '\'' {
            if let Some((ch, next_i)) = parse_char_literal(&chars, i) {
                if cfg_test_depth.is_none() && TOFU_SYMBOLS.contains(&ch) {
                    let snip = lines
                        .get(line.saturating_sub(1))
                        .copied()
                        .unwrap_or("")
                        .trim()
                        .to_string();
                    hits.push(SymbolHit {
                        file: rel_path.to_string(),
                        line,
                        symbol: ch,
                        snippet: snip,
                    });
                }
                i = next_i;
                continue;
            }
        }

        if c == ';' && cfg_test_pending && cfg_test_depth.is_none() {
            cfg_test_pending = false;
        } else if c == '{' {
            if cfg_test_pending && cfg_test_depth.is_none() {
                cfg_test_depth = Some(brace_depth);
                cfg_test_pending = false;
            }
            brace_depth += 1;
        } else if c == '}' {
            brace_depth = brace_depth.saturating_sub(1);
            if cfg_test_depth == Some(brace_depth) {
                cfg_test_depth = None;
            }
        } else if cfg_test_depth.is_none() && TOFU_SYMBOLS.contains(&c) {
            let snip = lines
                .get(line.saturating_sub(1))
                .copied()
                .unwrap_or("")
                .trim()
                .to_string();
            hits.push(SymbolHit {
                file: rel_path.to_string(),
                line,
                symbol: c,
                snippet: snip,
            });
        }

        i += 1;
    }

    hits
}

fn starts_with_cfg_test(slice: &[char]) -> bool {
    let prefix: String = slice.iter().take(24).collect();
    let compact: String = prefix.chars().filter(|c| !c.is_whitespace()).collect();
    compact.starts_with("#[cfg(test)]")
}

fn parse_raw_string(chars: &[char], start: usize) -> Option<(usize, usize, usize)> {
    let mut i = start + 1;
    let mut hashes = 0usize;
    while i < chars.len() && chars[i] == '#' {
        hashes += 1;
        i += 1;
    }
    if i >= chars.len() || chars[i] != '"' {
        return None;
    }
    let content_start = i + 1;
    let mut j = content_start;
    while j < chars.len() {
        if chars[j] == '"' {
            let mut ok = true;
            for h in 0..hashes {
                if chars.get(j + 1 + h) != Some(&'#') {
                    ok = false;
                    break;
                }
            }
            if ok {
                return Some((content_start, j, j + 1 + hashes));
            }
        }
        j += 1;
    }
    None
}

fn parse_unicode_escape(chars: &[char], slash_idx: usize) -> Option<(char, usize)> {
    if chars.get(slash_idx) != Some(&'\\')
        || chars.get(slash_idx + 1) != Some(&'u')
        || chars.get(slash_idx + 2) != Some(&'{')
    {
        return None;
    }
    let mut j = slash_idx + 3;
    let mut hex = String::new();
    while j < chars.len() {
        let ch = chars[j];
        if ch == '}' {
            if hex.is_empty() {
                return None;
            }
            let code = u32::from_str_radix(&hex, 16).ok()?;
            return char::from_u32(code).map(|decoded| (decoded, j + 1));
        }
        if ch == '_' {
            j += 1;
            continue;
        }
        if ch.is_ascii_hexdigit() && hex.len() < 6 {
            hex.push(ch);
            j += 1;
            continue;
        }
        return None;
    }
    None
}

fn parse_char_literal(chars: &[char], start: usize) -> Option<(char, usize)> {
    if start + 2 >= chars.len() {
        return None;
    }
    let next = chars[start + 1];
    if next == '\\' {
        if let Some((decoded, next_i)) = parse_unicode_escape(chars, start + 1) {
            if chars.get(next_i) == Some(&'\'') {
                return Some((decoded, next_i + 1));
            }
            return None;
        }
        let mut end = start + 2;
        while end < chars.len() && end <= start + 12 {
            if chars[end] == '\'' {
                return Some(('\0', end + 1));
            }
            end += 1;
        }
        return None;
    }
    if chars[start + 2] == '\'' {
        Some((next, start + 3))
    } else {
        None
    }
}

#[test]
fn gate3_no_raw_tofu_symbols_in_production_sources() {
    let src_root = Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
    let mut files = Vec::new();
    collect_rs_files(&src_root, &mut files);
    assert!(!files.is_empty(), "expected tpm-win/src/*.rs files");

    let mut all_hits = Vec::new();
    for file in files {
        let content = fs::read_to_string(&file)
            .unwrap_or_else(|e| panic!("Gate #3 failed to read {}: {e}", file.display()));
        let rel = file
            .strip_prefix(&src_root)
            .unwrap_or(&file)
            .to_string_lossy()
            .replace('\\', "/");
        all_hits.extend(scan_source(&rel, &content));
    }

    if !all_hits.is_empty() {
        let report: Vec<String> = all_hits
            .iter()
            .map(|h| {
                format!(
                    "  src/{}:{} '{}' :: {}",
                    h.file, h.line, h.symbol, h.snippet
                )
            })
            .collect();
        panic!(
            "Gate #3 failed: found {} raw tofu-prone symbol literal(s):\n{}",
            all_hits.len(),
            report.join("\n")
        );
    }
}

#[test]
fn scanner_ignores_comments_and_cfg_test_but_catches_literals() {
    let sample = r##"
// ▸ comment ok
/// ✓ doc comment ok
/* ▾ block /* nested ✕ */ ok */
const OK: &str = "clean text // not a comment";
const BAD_STR: &str = "open ▾";
const BAD_RAW: &str = r#"arrow →"#;
const BAD_CH: char = '●';
const BAD_ESC_STR: &str = "\u{25B8}";
const BAD_ESC_CH: char = '\u{2713}';
#[cfg(test)]
mod tests {
    const ALLOWED: &str = "✓ test only";
}
"##;
    let hits = scan_source("sample.rs", sample);
    let symbols: Vec<char> = hits.iter().map(|h| h.symbol).collect();
    assert_eq!(symbols, vec!['▾', '→', '●', '▸', '✓']);
}
