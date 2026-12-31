#![forbid(unsafe_code)]

//! Lightweight dependency-free version parser, comparator, CLI stdout extractor,
//! and static metadata readers (`package.json`, `pyproject.toml`, macOS `Info.plist`).
//!
//! Handles SemVer (`0.180.0`), 4-part WinGet/PE (`2.1.356.0`), CalVer (`2026.4.22`),
//! and SemVer 2.0 prereleases (`0.3.0-rc.1`). Zero new crates.

use std::cmp::Ordering;

use serde_json::Value;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum PrereleaseId {
    Numeric(u64),
    Alpha(String),
}

impl Ord for PrereleaseId {
    fn cmp(&self, other: &Self) -> Ordering {
        match (self, other) {
            (Self::Numeric(a), Self::Numeric(b)) => a.cmp(b),
            (Self::Numeric(_), Self::Alpha(_)) => Ordering::Less,
            (Self::Alpha(_), Self::Numeric(_)) => Ordering::Greater,
            (Self::Alpha(a), Self::Alpha(b)) => a.cmp(b),
        }
    }
}

impl PartialOrd for PrereleaseId {
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ParsedVersion {
    pub numeric: Vec<u64>,
    pub prerelease: Vec<PrereleaseId>,
}

/// Parse SemVer / 4-part PE / CalVer / prerelease strings into comparable form.
pub fn parse_version(raw: &str) -> Option<ParsedVersion> {
    let trimmed = raw
        .trim()
        .trim_start_matches(['v', 'V'])
        .trim_matches(|c: char| matches!(c, '"' | '\'' | ',' | ';' | '(' | ')' | '[' | ']'));
    if trimmed.is_empty() {
        return None;
    }
    let without_build = trimmed.split('+').next().unwrap_or(trimmed);
    let (core, pre_raw) = match without_build.split_once('-') {
        Some((c, p)) => (c, Some(p)),
        None => (without_build, None),
    };
    let mut numeric = Vec::with_capacity(4);
    for seg in core.split('.') {
        if seg.is_empty() || !seg.bytes().all(|b| b.is_ascii_digit()) {
            return None;
        }
        numeric.push(seg.parse::<u64>().ok()?);
    }
    if !(2..=4).contains(&numeric.len()) {
        return None;
    }
    let mut prerelease = Vec::new();
    if let Some(pre) = pre_raw {
        if pre.is_empty() {
            return None;
        }
        for part in pre.split('.') {
            if part.is_empty() || !part.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-') {
                return None;
            }
            if part.bytes().all(|b| b.is_ascii_digit()) {
                prerelease.push(PrereleaseId::Numeric(part.parse::<u64>().ok()?));
            } else {
                prerelease.push(PrereleaseId::Alpha(part.to_ascii_lowercase()));
            }
        }
    }
    Some(ParsedVersion {
        numeric,
        prerelease,
    })
}

/// Compare two version strings (pads shorter numeric tuples with trailing zeros so
/// `2.1.356.0 == 2.1.356`; SemVer 2.0 prerelease ranks below release).
pub fn compare_versions(a: &str, b: &str) -> Option<Ordering> {
    let pa = parse_version(a)?;
    let pb = parse_version(b)?;
    let max_len = pa.numeric.len().max(pb.numeric.len());
    for i in 0..max_len {
        let va = pa.numeric.get(i).copied().unwrap_or(0);
        let vb = pb.numeric.get(i).copied().unwrap_or(0);
        match va.cmp(&vb) {
            Ordering::Equal => continue,
            ord => return Some(ord),
        }
    }
    match (pa.prerelease.is_empty(), pb.prerelease.is_empty()) {
        (true, true) => Some(Ordering::Equal),
        (true, false) => Some(Ordering::Greater),
        (false, true) => Some(Ordering::Less),
        (false, false) => {
            let min_len = pa.prerelease.len().min(pb.prerelease.len());
            for i in 0..min_len {
                match pa.prerelease[i].cmp(&pb.prerelease[i]) {
                    Ordering::Equal => continue,
                    ord => return Some(ord),
                }
            }
            Some(pa.prerelease.len().cmp(&pb.prerelease.len()))
        }
    }
}

/// Return `true` iff `latest` is strictly newer than `installed`.
pub fn is_newer_version(installed: &str, latest: &str) -> bool {
    compare_versions(installed, latest) == Some(Ordering::Less)
}

/// Strip leading `v`/`V` and collapse trailing `.0` on 4-part PE versions without prerelease.
pub fn normalize_version_display(raw: &str) -> String {
    let trimmed = raw.trim();
    let stripped = trimmed
        .strip_prefix('v')
        .or_else(|| trimmed.strip_prefix('V'))
        .unwrap_or(trimmed);
    let Some(parsed) = parse_version(stripped) else {
        return stripped.to_string();
    };
    if parsed.prerelease.is_empty() && parsed.numeric.len() == 4 && parsed.numeric[3] == 0 {
        format!(
            "{}.{}.{}",
            parsed.numeric[0], parsed.numeric[1], parsed.numeric[2]
        )
    } else {
        stripped.split('+').next().unwrap_or(stripped).to_string()
    }
}

/// Extract the first valid version token from CLI `--version` stdout.
pub fn extract_version_from_cli_output(output: &str) -> Option<String> {
    for line in output.lines() {
        for raw_tok in line.split_whitespace() {
            let cleaned = raw_tok.trim_matches(|c: char| {
                matches!(c, '"' | '\'' | ',' | ';' | '(' | ')' | '[' | ']')
            });
            if parse_version(cleaned).is_some() {
                return Some(normalize_version_display(cleaned));
            }
        }
    }
    None
}

/// Parse `"version"` field from an npm `package.json`.
pub fn parse_package_json_version(text: &str) -> Option<String> {
    let clean = text.strip_prefix('\u{feff}').unwrap_or(text);
    let val: Value = serde_json::from_str(clean).ok()?;
    let ver = val.get("version")?.as_str()?.trim();
    if parse_version(ver).is_some() {
        Some(normalize_version_display(ver))
    } else {
        None
    }
}

/// Parse `[project].version` or `[tool.poetry].version` from `pyproject.toml` (Trap #2).
pub fn parse_pyproject_version(text: &str) -> Option<String> {
    let clean = text.strip_prefix('\u{feff}').unwrap_or(text);
    let doc: toml::Value = toml::from_str(clean).ok()?;
    let ver = doc
        .get("project")
        .and_then(|p| p.get("version"))
        .and_then(toml::Value::as_str)
        .or_else(|| {
            doc.get("tool")
                .and_then(|t| t.get("poetry"))
                .and_then(|p| p.get("version"))
                .and_then(toml::Value::as_str)
        })?
        .trim();
    if parse_version(ver).is_some() {
        Some(normalize_version_display(ver))
    } else {
        None
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct BundlePlistVersion {
    pub short_version: Option<String>,
    pub bundle_version: Option<String>,
    pub bundle_id: Option<String>,
}

fn extract_plist_string_value(xml: &str, key_name: &str) -> Option<String> {
    let needle = format!("<key>{key_name}</key>");
    let idx = xml.find(&needle)?;
    let after = &xml[idx + needle.len()..];
    let s_start = after.find("<string>")?;
    let trimmed_before = after[..s_start].trim();
    if !trimmed_before.is_empty() {
        return None;
    }
    let val_start = s_start + "<string>".len();
    let val_end = after[val_start..].find("</string>")?;
    let raw = after[val_start..val_start + val_end].trim();
    (!raw.is_empty()).then(|| raw.to_string())
}

/// Pure XML parser for macOS `Info.plist` version metadata (tested on Windows & reused on macOS).
pub fn parse_info_plist_xml(xml: &str) -> BundlePlistVersion {
    let short_version = extract_plist_string_value(xml, "CFBundleShortVersionString")
        .map(|s| normalize_version_display(&s));
    let bundle_version =
        extract_plist_string_value(xml, "CFBundleVersion").map(|s| normalize_version_display(&s));
    let bundle_id = extract_plist_string_value(xml, "CFBundleIdentifier");
    BundlePlistVersion {
        short_version,
        bundle_version,
        bundle_id,
    }
}

/// Trap #1: return `true` when PE `FileDescription` identifies an embedded JS/Python/Bun/Deno
/// runtime host whose `FileVersion` masks the actual CLI version (e.g. `mimo.exe` reporting Bun `1.3.14`).
pub fn is_runtime_wrapper_description(desc: &str) -> bool {
    let lower = desc.trim().to_ascii_lowercase();
    if lower.is_empty() {
        return false;
    }
    matches!(
        lower.as_str(),
        "bun" | "node" | "node.js" | "nodejs" | "python" | "deno"
    ) || lower.starts_with("bun ")
        || lower.starts_with("node.js ")
        || lower.starts_with("nodejs ")
        || lower.starts_with("python ")
        || lower.starts_with("deno ")
        || lower.contains("node.js javascript runtime")
        || lower.contains("bun runtime")
        || lower.contains("deno runtime")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn compares_four_part_pe_calver_and_prerelease() {
        assert_eq!(
            compare_versions("2.1.356.0", "2.1.356"),
            Some(Ordering::Equal)
        );
        assert_eq!(
            compare_versions("2.1.356.1", "2.1.356"),
            Some(Ordering::Greater)
        );
        assert_eq!(normalize_version_display("2.1.356.0"), "2.1.356");
        assert_eq!(normalize_version_display("v4.2.1.11467"), "4.2.1.11467");

        assert!(is_newer_version("2026.4.22", "2026.10.1"));
        assert!(!is_newer_version("2026.10.1", "2026.4.22"));

        assert!(is_newer_version("0.3.0-rc.1", "0.3.0-rc.2"));
        assert!(is_newer_version("0.3.0-rc.2", "0.3.0-rc.10"));
        assert!(is_newer_version("0.3.0-rc.10", "0.3.0"));
        assert!(is_newer_version("0.3.0-alpha.1", "0.3.0-beta.1"));
        assert!(!is_newer_version("0.3.0", "0.3.0-rc.1"));
        assert_eq!(
            compare_versions("0.3.0+build.9", "0.3.0"),
            Some(Ordering::Equal)
        );
        assert_eq!(compare_versions("invalid", "1.0.0"), None);
    }

    #[test]
    fn extracts_cli_outputs_and_static_metadata() {
        assert_eq!(
            extract_version_from_cli_output("2.1.356 (Claude Code)"),
            Some("2.1.356".to_string())
        );
        assert_eq!(
            extract_version_from_cli_output("OpenClaw 2026.4.22 (00bd2cf)"),
            Some("2026.4.22".to_string())
        );
        assert_eq!(
            extract_version_from_cli_output("codex-cli 0.180.0\n"),
            Some("0.180.0".to_string())
        );
        assert_eq!(
            extract_version_from_cli_output("0.3.0-rc.1"),
            Some("0.3.0-rc.1".to_string())
        );
        assert_eq!(
            parse_package_json_version(
                "\u{feff}{\"name\":\"@openai/codex\",\"version\":\"0.180.0\"}"
            ),
            Some("0.180.0".to_string())
        );
        assert_eq!(
            parse_pyproject_version("[project]\nname = \"hermes-agent\"\nversion = \"1.0.6\"\n"),
            Some("1.0.6".to_string())
        );
        let plist = r#"
            <plist><dict>
                <key>CFBundleIdentifier</key><string>com.example.App</string>
                <key>CFBundleShortVersionString</key><string>4.2.1</string>
                <key>CFBundleVersion</key><string>4.2.1.11467</string>
            </dict></plist>
        "#;
        let parsed = parse_info_plist_xml(plist);
        assert_eq!(parsed.short_version.as_deref(), Some("4.2.1"));
        assert_eq!(parsed.bundle_version.as_deref(), Some("4.2.1.11467"));
        assert_eq!(parsed.bundle_id.as_deref(), Some("com.example.App"));
    }

    #[test]
    fn runtime_wrapper_description_matches_trap1_hosts() {
        for desc in [
            "Bun",
            "bun runtime",
            "Node.js",
            "Node.js JavaScript Runtime",
            "Python",
            "Python 3.12",
            "Deno",
        ] {
            assert!(
                is_runtime_wrapper_description(desc),
                "expected match: {desc}"
            );
        }
        for ok in ["Claude Code", "Qoder CLI", "Trae CN", ""] {
            assert!(
                !is_runtime_wrapper_description(ok),
                "unexpected match: {ok}"
            );
        }
    }
}
