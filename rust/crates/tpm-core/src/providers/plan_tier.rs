#![forbid(unsafe_code)]

//! Pure plan-tier extraction and classification helpers (D-60c).
//! Never fabricates tiers for source-absent providers or stale cache labels.

use super::models::sanitize_bounded;

/// Visual tier bucket for borderless tonal plan-tier badges (D-60c).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PlanTierBucket {
    Entry,
    Standard,
    Top,
}

const CANONICAL_TIERS: &[(&str, &str)] = &[
    ("free", "Free"),
    ("lite", "Lite"),
    ("small", "Small"),
    ("go", "Go"),
    ("basic", "Basic"),
    ("plus", "Plus"),
    ("essential", "Essential"),
    ("standard", "Standard"),
    ("medium", "Medium"),
    ("pro", "Pro"),
    ("edu", "Edu"),
    ("ultra", "Ultra"),
    ("max", "Max"),
    ("large", "Large"),
    ("team", "Team"),
    ("teams", "Team"),
    ("business", "Business"),
    ("enterprise", "Enterprise"),
];

/// Map a normalized tier token to its canonical display casing.
pub fn canonical_plan_tier_token(token: &str) -> Option<&'static str> {
    let low = token.trim().to_ascii_lowercase();
    CANONICAL_TIERS
        .iter()
        .find_map(|&(k, v)| (k == low).then_some(v))
}

/// Classify a plan tier label into `Entry`, `Standard`, or `Top`.
pub fn classify_plan_tier_bucket(tier: &str) -> PlanTierBucket {
    match tier.trim().to_ascii_lowercase().as_str() {
        "free" | "lite" | "small" | "go" | "basic" => PlanTierBucket::Entry,
        "ultra" | "max" | "large" | "team" | "teams" | "business" | "enterprise" => {
            PlanTierBucket::Top
        }
        _ => PlanTierBucket::Standard,
    }
}

fn is_generic_plan_word(lower: &str, plan_type: &str) -> bool {
    const GENERIC: &[&str] = &[
        "plan",
        "tier",
        "default",
        "unknown",
        "none",
        "null",
        "n/a",
        "na",
        "all",
        "personal",
        "individual",
        "agent",
        "coding",
        "token",
        "subscription",
        "\u{4e2a}\u{4eba}\u{7248}",
    ];
    lower == plan_type.trim().to_ascii_lowercase() || GENERIC.contains(&lower)
}

fn strip_plan_prefixes(mut text: &str) -> &str {
    const SEPS: &[char] = &[' ', '-', '_', ':', '/', '\u{00b7}', '\u{2014}', '\u{2013}'];
    const PREFIXES: &[&str] = &[
        "token plan \u{4e2a}\u{4eba}\u{7248}",
        "token plan",
        "coding plan",
        "agent plan",
        "google one ai",
        "google one",
        "google ai",
        "antigravity",
        "chatgpt",
        "codex",
        "volcengine",
        "bailian",
        "xiaomi mimo",
        "mimo",
        "\u{4e2a}\u{4eba}\u{7248}",
    ];
    loop {
        text = text.trim_start_matches(SEPS);
        let lower = text.to_ascii_lowercase();
        let next = PREFIXES.iter().find_map(|p| {
            let tail = lower.starts_with(p).then(|| &text[p.len()..])?;
            (tail.is_empty() || tail.starts_with(SEPS)).then_some(tail)
        });
        match next {
            Some(tail) => text = tail,
            None => return text.trim_matches(SEPS),
        }
    }
}

/// Extract a real normalized plan tier from provider `plan_name` (never fabricates absent tiers).
pub fn extract_plan_tier(plan_name: Option<&str>, plan_type: &str) -> Option<String> {
    let collapsed = sanitize_bounded(plan_name?, 64, true)
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ");
    let lower_all = collapsed.to_ascii_lowercase();
    if collapsed.is_empty()
        || lower_all.contains("cached")
        || lower_all.contains("stale")
        || (collapsed.contains('\u{7f13}') && collapsed.contains('\u{5b58}'))
    {
        return None;
    }
    let rem = strip_plan_prefixes(&collapsed);
    if rem.is_empty() || is_generic_plan_word(&rem.to_ascii_lowercase(), plan_type) {
        return None;
    }
    if let Some(c) = canonical_plan_tier_token(rem) {
        return Some(c.to_string());
    }
    if let Some(c) = rem
        .split(|ch: char| !ch.is_ascii_alphanumeric())
        .filter_map(canonical_plan_tier_token)
        .next_back()
    {
        return Some(c.to_string());
    }
    if (2..=16).contains(&rem.len()) && rem.bytes().all(|b| b.is_ascii_alphabetic()) {
        let mut chs = rem.chars();
        let mut out = chs.next()?.to_uppercase().to_string();
        out.push_str(&chs.as_str().to_ascii_lowercase());
        return Some(out);
    }
    None
}

/// Sanitize a user-supplied `plan_tier_override` from `PlanAccountConfig.extra`.
/// Collapses whitespace first before truncating to 16 chars (matching macOS `PlanTierBadge`).
pub fn sanitize_plan_tier_override(raw: &str) -> Option<String> {
    let collapsed = sanitize_bounded(raw, 128, true)
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ");
    let truncated: String = collapsed.chars().take(16).collect();
    let final_str = truncated.trim_end().to_string();
    if final_str.is_empty() || final_str == "_" || final_str.contains('\u{2192}') {
        return None;
    }
    Some(canonical_plan_tier_token(&final_str).map_or(final_str, str::to_string))
}

#[cfg(test)]
mod h3_plan_tier_tests {
    use super::*;

    #[test]
    fn sanitize_plan_tier_override_collapses_whitespace_before_truncating() {
        assert_eq!(
            sanitize_plan_tier_override("   Team    Pro    EnterprisePlan"),
            Some("Team Pro Enterpr".to_string())
        );
        assert_eq!(
            sanitize_plan_tier_override("  max  "),
            Some("Max".to_string())
        );
    }
}
