#![forbid(unsafe_code)]

//! Single source of truth for canonical brand icon IDs, model-family icons,
//! authoritative display names, dark-mode micro-backing, and model name formatting.

/// Returns `true` only for color icons requiring a dark-mode translucent micro-backing.
/// `opencode` uses its dedicated `opencode_dark.png` asset and returns `false`.
pub fn brand_needs_dark_backing(id: &str) -> bool {
    id.trim().eq_ignore_ascii_case("openclaw")
}

/// Resolve canonical icon ID for a provider, agent, local-log source, or brand alias.
/// Unknown IDs and `openai_compatible` / `openai_compat` strictly return `None`
/// (never defaults to `"openai"`).
pub fn canonical_brand_icon_id(id: &str) -> Option<&'static str> {
    let raw = id.trim();
    if raw.is_empty() {
        return None;
    }
    let k = raw.to_ascii_lowercase();
    match k.as_str() {
        "auto" | "openai_compatible" | "openai_compat" | "all" | "proxy" | "official" | "local"
        | "local_log" | "custom" => None,
        "volcengine" | "volcengine_metered" | "ark" => Some("volcengine"),
        "bailian" | "bailian_metered" | "dashscope" => Some("bailian"),
        "antigravity" | "local_antigravity_log" => Some("antigravity"),
        "xiaomi_mimo" | "mimo" | "mimo_code" | "local_mimocode_log" | "xiaomi" => {
            Some("xiaomi_mimo")
        }
        "codex" | "local_codex_log" => Some("codex"),
        "deepseek" | "dsh" | "deepseek_harness" | "deepseek-harness" | "local_dsh_log" => {
            Some("deepseek")
        }
        "claude_code" | "local_claude_log" => Some("claude_code"),
        "claude" | "anthropic" => Some("claude"),
        "cursor" => Some("cursor"),
        "opencode" | "local_opencode_log" => Some("opencode"),
        "gemini_cli" | "local_gemini_log" => Some("gemini_cli"),
        "gemini" | "google" => Some("gemini"),
        "hermes" | "local_hermes_log" => Some("hermes"),
        "trae" => Some("trae"),
        "qoder" => Some("qoder"),
        "openclaw" | "local_openclaw_log" => Some("openclaw"),
        "windsurf" => Some("windsurf"),
        "kiro" => Some("kiro"),
        "qwen_code" | "qwen" | "local_qwen_log" | "alibaba" | "alibabacloud" => Some("qwen"),
        "doubao" | "bytedance" => Some("doubao"),
        "kimi" | "kimi_code" | "local_kimi_log" | "moonshot" | "moonshotai" => Some("kimi"),
        "glm" | "zhipu" | "zhipuai" | "z-ai" => Some("glm"),
        "zcode" | "local_zcode_log" => Some("zcode"),
        "minimax" | "minimax_code" | "local_minimax_log" => Some("minimax"),
        "copilot_cli" | "github_copilot" | "copilot" | "local_copilot_log" => {
            Some("github_copilot")
        }
        "cline" | "local_cline_log" => Some("cline"),
        "roo_code" | "roo" | "local_roo_log" => Some("roo_code"),
        "openai" => Some("openai"),
        "orca" => Some("orca"),
        _ => {
            if k.contains("volc") {
                Some("volcengine")
            } else if k.contains("bailian") || k.contains("dashscope") {
                Some("bailian")
            } else {
                None
            }
        }
    }
}

/// Resolve brand icon ID for a metered account, prioritizing `local_*_log` synthetic IDs.
pub fn metered_account_brand_icon(
    provider_id: &str,
    account_id: Option<&str>,
) -> Option<&'static str> {
    if let Some(aid) = account_id {
        let a = aid.trim().to_ascii_lowercase();
        if a.starts_with("local_") && a.ends_with("_log") {
            if let Some(icon) = canonical_brand_icon_id(&a) {
                return Some(icon);
            }
        }
    }
    canonical_brand_icon_id(provider_id)
}

fn starts_with_token(candidate: &str, prefix: &str, allow_digit: bool) -> bool {
    let Some(rest) = candidate.strip_prefix(prefix) else {
        return false;
    };
    match rest.as_bytes().first() {
        None => true,
        Some(&b) => {
            matches!(b, b'-' | b'.' | b'_' | b'/' | b':') || (allow_digit && b.is_ascii_digit())
        }
    }
}

const MODEL_PREFIX_BRANDS: &[(&str, &str)] = &[
    ("claude", "claude"),
    ("sonnet", "claude"),
    ("opus", "claude"),
    ("haiku", "claude"),
    ("deepseek", "deepseek"),
    ("qwen", "qwen"),
    ("qwq", "qwen"),
    ("qvq", "qwen"),
    ("doubao", "doubao"),
    ("seed", "doubao"),
    ("ark-code", "volcengine"),
    ("xiaomi-mimo", "xiaomi_mimo"),
    ("mimo", "xiaomi_mimo"),
    ("kimi", "kimi"),
    ("moonshot", "kimi"),
    ("glm", "glm"),
    ("chatglm", "glm"),
    ("minimax", "minimax"),
    ("abab", "minimax"),
    ("gemini", "gemini"),
    ("gpt", "openai"),
    ("chatgpt", "openai"),
];

const VENDOR_PREFIX_BRANDS: &[(&str, &str)] = &[
    ("anthropic", "claude"),
    ("openai", "openai"),
    ("google", "gemini"),
    ("deepseek", "deepseek"),
    ("qwen", "qwen"),
    ("alibaba", "qwen"),
    ("alibabacloud", "qwen"),
    ("bailian", "qwen"),
    ("volcengine", "doubao"),
    ("bytedance", "doubao"),
    ("xiaomi", "xiaomi_mimo"),
    ("moonshot", "kimi"),
    ("moonshotai", "kimi"),
    ("zhipu", "glm"),
    ("zhipuai", "glm"),
    ("z-ai", "glm"),
    ("minimax", "minimax"),
];

/// Resolve canonical icon ID for a model identifier across the 11 supported model families.
/// `codex` substring takes priority (preventing `gpt-5-codex` from mapping to `openai`);
/// `o1`/`o3`/`o4` reject immediately following digits.
pub fn model_brand_icon_id(model: &str) -> Option<&'static str> {
    let raw = model.trim().to_ascii_lowercase();
    if raw.is_empty() || raw == "auto" {
        return None;
    }
    let (vendor, leaf) = match raw.rsplit_once('/') {
        Some((v, l)) => (Some(v), l),
        None => (None, raw.as_str()),
    };
    let candidates: [&str; 2] = [leaf, raw.as_str()];
    let count = if vendor.is_some() { 2 } else { 1 };
    for text in &candidates[..count] {
        if text.contains("codex") {
            return Some("codex");
        }
        for &(prefix, brand) in MODEL_PREFIX_BRANDS {
            if starts_with_token(text, prefix, true) {
                return Some(brand);
            }
        }
        for o_series in ["o1", "o3", "o4"] {
            if starts_with_token(text, o_series, false) {
                return Some("openai");
            }
        }
    }
    if let Some(v) = vendor {
        let top = v.split('/').next().unwrap_or("").trim();
        for &(vk, brand) in VENDOR_PREFIX_BRANDS {
            if top == vk {
                return Some(brand);
            }
        }
    }
    None
}

/// Authoritative display name for 14 agents, `Orca`, 5 plan + 5 metered providers,
/// 7 local-log accounts, and `"local"` -> `"本机"`. Returns `""` for unknown IDs.
pub fn brand_display_name(id: &str) -> &'static str {
    match id.trim().to_ascii_lowercase().as_str() {
        // 14 Agents + Orca (no "OC" abbreviation)
        "claude_code" | "local_claude_log" => "Claude Code",
        "codex" | "local_codex_log" => "Codex",
        "antigravity" | "local_antigravity_log" => "Antigravity",
        "mimo_code" | "local_mimocode_log" => "MiMo Code",
        "cursor" => "Cursor",
        "opencode" | "local_opencode_log" => "OpenCode",
        "gemini_cli" | "local_gemini_log" => "Gemini CLI",
        "hermes" | "local_hermes_log" => "Hermes",
        "trae" => "Trae",
        "qoder" => "Qoder",
        "openclaw" | "local_openclaw_log" => "OpenClaw",
        "windsurf" => "Windsurf",
        "kiro" => "Kiro",
        "qwen_code" | "local_qwen_log" => "Qwen Code",
        "kimi_code" | "local_kimi_log" => "Kimi Code",
        "zcode" | "local_zcode_log" => "ZCode",
        "minimax_code" | "local_minimax_log" => "MiniMax Code",
        "dsh" | "deepseek_harness" | "deepseek-harness" | "local_dsh_log" => "DeepSeek Harness",
        "copilot_cli" | "github_copilot" | "copilot" | "local_copilot_log" => "GitHub Copilot CLI",
        "cline" | "local_cline_log" => "Cline",
        "roo_code" | "roo" | "local_roo_log" => "Roo Code",
        "orca" => "Orca",
        // 5 plan + 5 metered providers
        "volcengine" => "火山方舟",
        "volcengine_metered" => "火山方舟按量",
        "bailian" => "阿里云百炼",
        "bailian_metered" => "阿里云百炼按量",
        "xiaomi_mimo" | "mimo" => "小米 MiMo",
        "deepseek" => "DeepSeek",
        "openai_compatible" | "openai_compat" => "OpenAI 兼容",
        // Regions / generic labels
        "local" => "本机",
        _ => "",
    }
}

/// Authoritative display name for token-stats source IDs.
pub fn token_source_display_name(source_id: &str) -> &'static str {
    let k = source_id.trim().to_ascii_lowercase();
    match k.as_str() {
        "all" => "全部来源",
        "proxy" | "local_proxy" => "本地代理",
        "official" | "bss" | "bill" | "official_billing" => "官方账单",
        "local_log" => "本地日志",
        _ => {
            let n = brand_display_name(&k);
            if !n.is_empty() {
                n
            } else if k.contains("proxy") {
                "本地代理"
            } else if k.contains("official") || k.contains("bss") || k.contains("bill") {
                "官方账单"
            } else {
                ""
            }
        }
    }
}

pub use crate::metered::model_display::{format_model_display_name, format_short_model_label};

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn brand_icons_names_and_backing_full_matrix() {
        // 14 agents + orca
        let agents = [
            ("claude_code", "claude_code", "Claude Code"),
            ("codex", "codex", "Codex"),
            ("antigravity", "antigravity", "Antigravity"),
            ("mimo_code", "xiaomi_mimo", "MiMo Code"),
            ("cursor", "cursor", "Cursor"),
            ("opencode", "opencode", "OpenCode"),
            ("gemini_cli", "gemini_cli", "Gemini CLI"),
            ("hermes", "hermes", "Hermes"),
            ("trae", "trae", "Trae"),
            ("qoder", "qoder", "Qoder"),
            ("openclaw", "openclaw", "OpenClaw"),
            ("windsurf", "windsurf", "Windsurf"),
            ("kiro", "kiro", "Kiro"),
            ("qwen_code", "qwen", "Qwen Code"),
            ("kimi_code", "kimi", "Kimi Code"),
            ("zcode", "zcode", "ZCode"),
            ("minimax_code", "minimax", "MiniMax Code"),
            ("orca", "orca", "Orca"),
        ];
        for (id, icon, name) in agents {
            assert_eq!(canonical_brand_icon_id(&format!(" {id} ")), Some(icon));
            assert_eq!(brand_display_name(id), name);
        }
        assert_eq!(brand_display_name("OPENCODE"), "OpenCode");
        assert!(!brand_display_name("opencode").contains("OC"));

        // 5 plan + 5 metered providers
        let providers = [
            ("volcengine", Some("volcengine"), "火山方舟"),
            ("bailian", Some("bailian"), "阿里云百炼"),
            ("xiaomi_mimo", Some("xiaomi_mimo"), "小米 MiMo"),
            ("antigravity", Some("antigravity"), "Antigravity"),
            ("codex", Some("codex"), "Codex"),
            ("volcengine_metered", Some("volcengine"), "火山方舟按量"),
            ("bailian_metered", Some("bailian"), "阿里云百炼按量"),
            ("deepseek", Some("deepseek"), "DeepSeek"),
            ("openai_compatible", None, "OpenAI 兼容"),
            ("openai_compat", None, "OpenAI 兼容"),
        ];
        for (id, icon, name) in providers {
            assert_eq!(canonical_brand_icon_id(id), icon, "provider {id}");
            assert_eq!(brand_display_name(id), name, "name {id}");
        }
        assert_eq!(brand_display_name("local"), "本机");
        assert_eq!(canonical_brand_icon_id("unknown_xyz"), None);
        assert_eq!(canonical_brand_icon_id(""), None);

        // 7 local_*_log accounts
        let locals = [
            ("local_claude_log", "claude_code", "Claude Code"),
            ("local_codex_log", "codex", "Codex"),
            ("local_antigravity_log", "antigravity", "Antigravity"),
            ("local_mimocode_log", "xiaomi_mimo", "MiMo Code"),
            ("local_opencode_log", "opencode", "OpenCode"),
            ("local_hermes_log", "hermes", "Hermes"),
            ("local_openclaw_log", "openclaw", "OpenClaw"),
        ];
        for (aid, icon, name) in locals {
            assert_eq!(
                metered_account_brand_icon("openai_compatible", Some(aid)),
                Some(icon)
            );
            assert_eq!(token_source_display_name(aid), name);
        }

        // Dark backing: ONLY openclaw -> true, opencode -> false
        assert!(brand_needs_dark_backing("openclaw"));
        assert!(brand_needs_dark_backing(" OpenClaw "));
        assert!(!brand_needs_dark_backing("opencode"));
        assert!(!brand_needs_dark_backing("claude_code"));
    }

    #[test]
    fn model_brand_icons_cover_11_families_and_codex_priority() {
        let cases = [
            ("gpt-5-codex", Some("codex")),
            ("openai/gpt-5.2-codex", Some("codex")),
            ("claude-opus-4-6", Some("claude")),
            ("sonnet-4", Some("claude")),
            ("deepseek-r1", Some("deepseek")),
            ("qwen3-235b-a22b", Some("qwen")),
            ("qwq-32b", Some("qwen")),
            ("doubao-seed-1-6", Some("doubao")),
            ("ark-code-latest", Some("volcengine")),
            ("mimo-v2-flash", Some("xiaomi_mimo")),
            ("kimi-k2-0711", Some("kimi")),
            ("glm-4.5", Some("glm")),
            ("MiniMax-M2", Some("minimax")),
            ("gemini-2.5-pro", Some("gemini")),
            ("gpt-4o", Some("openai")),
            ("o3-mini", Some("openai")),
            ("o4-mini", Some("openai")),
            ("o100-custom", None),
            ("anthropic/custom-x", Some("claude")),
            ("auto", None),
        ];
        for (m, exp) in cases {
            assert_eq!(model_brand_icon_id(m), exp, "model {m}");
        }
        assert_eq!(
            format_model_display_name("anthropic/claude-opus-4-6-20260101"),
            "Claude Opus 4.6"
        );
        assert_eq!(format_model_display_name("deepseek-v3-2"), "DeepSeek V3.2");
        assert_eq!(format_model_display_name("openai/gpt-4o:free"), "GPT 4o");
        assert_eq!(format_model_display_name("qwen3-32b"), "Qwen 3 32B");
    }
}
