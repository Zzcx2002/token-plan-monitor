#![forbid(unsafe_code)]

//! Space-style display formatting for model identifiers.
//!
//! Exact parity with frozen Python `src/token_plan_monitor/core/model_display.py`.

const VENDOR_PREFIXES: &[&str] = &[
    "anthropic/",
    "openai/",
    "google/",
    "models/",
    "z-ai/",
    "moonshotai/",
    "moonshot/",
    "deepseek/",
    "qwen/",
    "minimax/",
    "volcengine/",
    "bytedance/",
    "xiaomi/",
    "zhipu/",
    "zhipuai/",
    "alibaba/",
    "alibabacloud/",
    "bailian/",
    "x-ai/",
];

const SERIES_WORDS: &[&str] = &[
    "opus", "sonnet", "haiku", "claude", "gpt", "gemini", "glm", "qwen", "llama", "seed", "mimo",
    "kimi",
];

const FUSED_BRANDS: &[&str] = &[
    "qwen", "llama", "glm", "gpt", "claude", "gemini", "deepseek", "kimi", "minimax", "mimo",
    "doubao", "grok",
];

fn exact_token_casing(lower: &str) -> Option<&'static str> {
    match lower {
        "gpt" => Some("GPT"),
        "glm" => Some("GLM"),
        "chatglm" => Some("ChatGLM"),
        "api" => Some("API"),
        "cli" => Some("CLI"),
        "vl" => Some("VL"),
        "vlm" => Some("VLM"),
        "asr" => Some("ASR"),
        "tts" => Some("TTS"),
        "ocr" => Some("OCR"),
        "llm" => Some("LLM"),
        "fp8" => Some("FP8"),
        "bf16" => Some("BF16"),
        "oss" => Some("OSS"),
        "sql" => Some("SQL"),
        "it" => Some("IT"),
        "deepseek" => Some("DeepSeek"),
        "minimax" => Some("MiniMax"),
        "mimo" => Some("MiMo"),
        "openai" => Some("OpenAI"),
        "xai" => Some("xAI"),
        "chatgpt" => Some("ChatGPT"),
        "qwq" => Some("QwQ"),
        "qvq" => Some("QVQ"),
        "opencode" => Some("OpenCode"),
        "moonshotai" => Some("MoonshotAI"),
        "doubao" => Some("Doubao"),
        "qwen" => Some("Qwen"),
        "claude" => Some("Claude"),
        "gemini" => Some("Gemini"),
        "kimi" => Some("Kimi"),
        "llama" => Some("Llama"),
        "mistral" => Some("Mistral"),
        "codestral" => Some("Codestral"),
        "grok" => Some("Grok"),
        "seed" => Some("Seed"),
        "ark" => Some("Ark"),
        "opus" => Some("Opus"),
        "sonnet" => Some("Sonnet"),
        "haiku" => Some("Haiku"),
        "codex" => Some("Codex"),
        "flash" => Some("Flash"),
        "pro" => Some("Pro"),
        "max" => Some("Max"),
        "plus" => Some("Plus"),
        "mini" => Some("Mini"),
        "nano" => Some("Nano"),
        "lite" => Some("Lite"),
        "turbo" => Some("Turbo"),
        "ultra" => Some("Ultra"),
        "preview" => Some("Preview"),
        "thinking" => Some("Thinking"),
        "coder" => Some("Coder"),
        "instruct" => Some("Instruct"),
        "chat" => Some("Chat"),
        "reasoner" => Some("Reasoner"),
        "vision" => Some("Vision"),
        "audio" => Some("Audio"),
        "realtime" => Some("Realtime"),
        "latest" => Some("Latest"),
        "auto" => Some("Auto"),
        "high" => Some("High"),
        "medium" => Some("Medium"),
        "low" => Some("Low"),
        "xhigh" => Some("XHigh"),
        "tiered" => Some("Tiered"),
        "carbon" => Some("Carbon"),
        "hydrogen" => Some("Hydrogen"),
        "neon" => Some("Neon"),
        "sol" => Some("Sol"),
        "astra" => Some("Astra"),
        "free" => Some("Free"),
        "code" => Some("Code"),
        "unknown" => Some("Unknown"),
        "all" => Some("All"),
        "antigravity" => Some("Antigravity"),
        "o1" => Some("o1"),
        "o3" => Some("o3"),
        "o4" => Some("o4"),
        "4o" => Some("4o"),
        _ => None,
    }
}

fn strip_vendor_prefixes(mut text: &str) -> &str {
    loop {
        let lower = text.to_ascii_lowercase();
        let mut matched_len = None;
        for prefix in VENDOR_PREFIXES {
            if lower.starts_with(prefix) {
                matched_len = Some(prefix.len());
                break;
            }
        }
        match matched_len {
            Some(n) if text.is_char_boundary(n) => text = &text[n..],
            _ => return text,
        }
    }
}

fn strip_tag_suffix(text: &str) -> &str {
    if let Some((head, tail)) = text.rsplit_once(':') {
        if !tail.is_empty() && !tail.chars().any(char::is_whitespace) && !head.is_empty() {
            return head;
        }
    }
    text
}

fn is_ascii_digits(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit())
}

fn strip_date_suffix_long(text: &str) -> &str {
    // Matches -(?:20\d{6}|20\d{2}-\d{2}-\d{2})$
    let bytes = text.as_bytes();
    if bytes.len() > 11 && bytes[bytes.len() - 11] == b'-' {
        let tail = &text[bytes.len() - 10..];
        let tb = tail.as_bytes();
        if tb[0] == b'2'
            && tb[1] == b'0'
            && tb[2].is_ascii_digit()
            && tb[3].is_ascii_digit()
            && tb[4] == b'-'
            && tb[5].is_ascii_digit()
            && tb[6].is_ascii_digit()
            && tb[7] == b'-'
            && tb[8].is_ascii_digit()
            && tb[9].is_ascii_digit()
        {
            return &text[..bytes.len() - 11];
        }
    }
    if bytes.len() > 9 && bytes[bytes.len() - 9] == b'-' {
        let tail = &text[bytes.len() - 8..];
        if tail.starts_with("20") && is_ascii_digits(tail) {
            return &text[..bytes.len() - 9];
        }
    }
    text
}

fn is_valid_yymmdd_24_29(s: &str) -> bool {
    let b = s.as_bytes();
    if b.len() != 6 || !b.iter().all(|c| c.is_ascii_digit()) {
        return false;
    }
    if b[0] != b'2' || !(b'4'..=b'9').contains(&b[1]) {
        return false;
    }
    let mm = (b[2] - b'0') * 10 + (b[3] - b'0');
    let dd = (b[4] - b'0') * 10 + (b[5] - b'0');
    (1..=12).contains(&mm) && (1..=31).contains(&dd)
}

fn strip_date_suffix_short(text: &str) -> &str {
    // Matches -(?:(?:\d{4}-)?2[4-9](?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))$
    let bytes = text.as_bytes();
    if bytes.len() > 12 && bytes[bytes.len() - 12] == b'-' && bytes[bytes.len() - 7] == b'-' {
        let four = &text[bytes.len() - 11..bytes.len() - 7];
        let ymd = &text[bytes.len() - 6..];
        if is_ascii_digits(four) && is_valid_yymmdd_24_29(ymd) {
            return &text[..bytes.len() - 12];
        }
    }
    if bytes.len() > 7 && bytes[bytes.len() - 7] == b'-' {
        let ymd = &text[bytes.len() - 6..];
        if is_valid_yymmdd_24_29(ymd) {
            return &text[..bytes.len() - 7];
        }
    }
    text
}

fn split_fused_brand_version(tok: &str) -> Option<(&str, &str)> {
    let lower = tok.to_ascii_lowercase();
    for &brand in FUSED_BRANDS {
        if lower.starts_with(brand) && tok.len() > brand.len() {
            let rest = &tok[brand.len()..];
            if is_version_tail(rest) {
                return Some((&tok[..brand.len()], rest));
            }
        }
    }
    None
}

fn is_version_tail(s: &str) -> bool {
    // Matches ^\d+(?:\.\d+)?[a-zA-Z]?$
    let b = s.as_bytes();
    if b.is_empty() || !b[0].is_ascii_digit() {
        return false;
    }
    let mut i = 0;
    while i < b.len() && b[i].is_ascii_digit() {
        i += 1;
    }
    if i < b.len() && b[i] == b'.' {
        i += 1;
        let start = i;
        while i < b.len() && b[i].is_ascii_digit() {
            i += 1;
        }
        if i == start {
            return false;
        }
    }
    if i < b.len() && b[i].is_ascii_alphabetic() {
        i += 1;
    }
    i == b.len()
}

fn is_prefix_int(s: &str) -> bool {
    let b = s.as_bytes();
    b.len() >= 2
        && matches!(b[0], b'v' | b'V' | b'k' | b'K' | b'm' | b'M' | b'r' | b'R')
        && b[1..].iter().all(|c| c.is_ascii_digit())
}

fn is_int_1_2(s: &str) -> bool {
    (1..=2).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit())
}

fn is_single_digit(s: &str) -> bool {
    s.len() == 1 && s.as_bytes()[0].is_ascii_digit()
}

fn format_scale_suffix(tok: &str) -> Option<String> {
    // Matches ^(\d+(?:\.\d+)?)([bmktBMKT])$
    let b = tok.as_bytes();
    if b.len() < 2 {
        return None;
    }
    let last = *b.last()?;
    if !matches!(last, b'b' | b'B' | b'm' | b'M' | b'k' | b'K' | b't' | b'T') {
        return None;
    }
    let num = &tok[..tok.len() - 1];
    let nb = num.as_bytes();
    let mut i = 0;
    while i < nb.len() && nb[i].is_ascii_digit() {
        i += 1;
    }
    if i == 0 {
        return None;
    }
    if i < nb.len() {
        if nb[i] != b'.' {
            return None;
        }
        i += 1;
        let start = i;
        while i < nb.len() && nb[i].is_ascii_digit() {
            i += 1;
        }
        if i == start || i != nb.len() {
            return None;
        }
    }
    Some(format!("{num}{}", (last as char).to_ascii_uppercase()))
}

fn format_letter_version(tok: &str) -> Option<String> {
    // Matches ^([vkrmVKRM])(\d+(?:\.\d+)?)$
    let b = tok.as_bytes();
    if b.len() < 2 {
        return None;
    }
    if !matches!(b[0], b'v' | b'V' | b'k' | b'K' | b'r' | b'R' | b'm' | b'M') {
        return None;
    }
    let num = &tok[1..];
    let nb = num.as_bytes();
    let mut i = 0;
    while i < nb.len() && nb[i].is_ascii_digit() {
        i += 1;
    }
    if i == 0 {
        return None;
    }
    if i < nb.len() {
        if nb[i] != b'.' {
            return None;
        }
        i += 1;
        let start = i;
        while i < nb.len() && nb[i].is_ascii_digit() {
            i += 1;
        }
        if i == start || i != nb.len() {
            return None;
        }
    }
    Some(format!("{}{num}", (b[0] as char).to_ascii_uppercase()))
}

fn format_token(tok: &str) -> String {
    let lower = tok.to_ascii_lowercase();
    if let Some(exact) = exact_token_casing(&lower) {
        return exact.to_string();
    }
    if let Some(scaled) = format_scale_suffix(tok) {
        return scaled;
    }
    if let Some(ver) = format_letter_version(tok) {
        return ver;
    }
    let has_cased = tok.chars().any(|c| c.is_ascii_alphabetic());
    let all_lower = has_cased && tok.chars().all(|c| !c.is_ascii_uppercase());
    if all_lower {
        let mut chars = tok.chars();
        if let Some(first) = chars.next() {
            let mut out = String::with_capacity(tok.len());
            out.push(first.to_ascii_uppercase());
            out.push_str(chars.as_str());
            return out;
        }
    }
    tok.to_string()
}

/// Format a raw model identifier into a clean space-style display name.
pub fn format_model_display_name(model: &str) -> String {
    let raw = model.trim();
    if raw.is_empty() {
        return String::new();
    }
    if !raw.is_ascii() {
        return raw.to_string();
    }

    let mut text = strip_vendor_prefixes(raw);
    if text.is_empty() {
        return raw.to_string();
    }

    let no_tag = strip_tag_suffix(text);
    if !no_tag.is_empty() {
        text = no_tag;
    }

    let no_long = strip_date_suffix_long(text);
    if !no_long.is_empty() {
        text = no_long;
    }
    let no_short = strip_date_suffix_short(text);
    if !no_short.is_empty() {
        text = no_short;
    }

    let raw_tokens: Vec<&str> = text
        .split(|c: char| c == '-' || c == '_' || c.is_ascii_whitespace())
        .filter(|t| !t.is_empty())
        .collect();
    if raw_tokens.is_empty() {
        return raw.to_string();
    }

    let mut split_tokens: Vec<&str> = Vec::with_capacity(raw_tokens.len());
    for tok in raw_tokens {
        if let Some((brand, ver)) = split_fused_brand_version(tok) {
            split_tokens.push(brand);
            split_tokens.push(ver);
        } else {
            split_tokens.push(tok);
        }
    }

    let mut merged: Vec<String> = Vec::with_capacity(split_tokens.len());
    let mut i = 0;
    while i < split_tokens.len() {
        let cur = split_tokens[i];
        let mut can_merge = false;
        if i + 1 < split_tokens.len() && is_single_digit(split_tokens[i + 1]) {
            if is_prefix_int(cur) {
                can_merge = true;
            } else if is_int_1_2(cur) && i > 0 {
                let prev_lower = split_tokens[i - 1].to_ascii_lowercase();
                if SERIES_WORDS.contains(&prev_lower.as_str()) {
                    can_merge = true;
                }
            }
        }
        if can_merge {
            merged.push(format!("{cur}.{}", split_tokens[i + 1]));
            i += 2;
        } else {
            merged.push(cur.to_string());
            i += 1;
        }
    }

    merged
        .iter()
        .map(|tok| format_token(tok))
        .collect::<Vec<_>>()
        .join(" ")
}

/// Format a model ID for compact capsules and legend chips.
pub fn format_short_model_label(model: &str, max_len: usize) -> String {
    let raw = model.trim();
    if raw.is_empty() {
        return "未知模型".to_string();
    }
    let mut formatted = format_model_display_name(raw);
    if formatted.is_empty() {
        formatted = "未知模型".to_string();
    }
    while let Some(remainder) = formatted.strip_prefix("Claude ") {
        if remainder.is_empty() {
            break;
        }
        formatted = remainder.to_string();
    }
    let char_count = formatted.chars().count();
    if char_count <= max_len {
        return formatted;
    }
    let keep = max_len.saturating_sub(1).max(1);
    let prefix: String = formatted.chars().take(keep).collect();
    format!("{prefix}…")
}
