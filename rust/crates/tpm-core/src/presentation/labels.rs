#![forbid(unsafe_code)]

//! Unified Simplified Chinese display-label helpers for presentation boundaries.
//! Guarantees raw snake_case slugs and underscores do not leak into rendered UI labels.

use super::brand::brand_display_name;

/// Convert a raw identifier or slug into a human-readable label with zero underscores.
pub fn humanize_display_label(raw: &str) -> String {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return String::new();
    }
    let mut parts = Vec::new();
    for seg in trimmed.split(|c: char| c == '_' || c.is_whitespace()) {
        if seg.is_empty() {
            continue;
        }
        let lower = seg.to_ascii_lowercase();
        let word = match lower.as_str() {
            "api" => "API",
            "cli" => "CLI",
            "url" => "URL",
            "http" => "HTTP",
            "https" => "HTTPS",
            "id" => "ID",
            "json" => "JSON",
            "csv" => "CSV",
            "fx" => "FX",
            "env" => "环境变量",
            "oauth" => "OAuth",
            "openai" => "OpenAI",
            "codex" => "Codex",
            "claude" => "Claude",
            "orca" => "Orca",
            "local" => "本机",
            _ if seg.is_ascii()
                && seg
                    .bytes()
                    .all(|b| b.is_ascii_uppercase() || b.is_ascii_digit())
                && seg.len() > 2 =>
            {
                parts.push(capitalize_ascii(&lower));
                continue;
            }
            _ if seg.is_ascii() && seg.bytes().all(|b| !b.is_ascii_uppercase()) => {
                parts.push(capitalize_ascii(seg));
                continue;
            }
            _ => seg,
        };
        parts.push(word.to_string());
    }
    parts.join(" ")
}

fn capitalize_ascii(s: &str) -> String {
    let mut chars = s.chars();
    match chars.next() {
        Some(c) => format!("{}{}", c.to_ascii_uppercase(), chars.as_str()),
        None => String::new(),
    }
}

/// Sanitize arbitrary display text by stripping underscores and mapping known empty/slug cases.
pub fn sanitize_display_label(raw: &str) -> String {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return "未知".to_string();
    }
    if !trimmed.contains('_') {
        return trimmed.to_string();
    }
    let known = brand_display_name(trimmed);
    if !known.is_empty() && !known.contains('_') {
        return known.to_string();
    }
    let humanized = humanize_display_label(trimmed);
    if humanized.is_empty() {
        "未知".to_string()
    } else {
        humanized
    }
}

/// Map region slugs to Simplified Chinese labels without leaking raw underscores or codes.
pub fn region_display_name(region: &str) -> String {
    let key = region.trim().to_ascii_lowercase();
    let label = match key.as_str() {
        "" => "默认",
        "local" => "本机",
        "cn" | "china" => "中国",
        "cn-beijing" | "beijing" => "北京",
        "cn-shanghai" | "shanghai" => "上海",
        "cn-guangzhou" | "guangzhou" => "广州",
        "cn-shenzhen" | "shenzhen" => "深圳",
        "cn-hongkong" | "hk" => "香港",
        "sgp" | "sg" | "ap-southeast-1" | "singapore" => "新加坡",
        "ams" | "eu-west-1" | "amsterdam" => "阿姆斯特丹",
        "us" | "us-east-1" | "us-west-2" => "美国",
        "jp" | "ap-northeast-1" | "tokyo" => "东京",
        "global" | "intl" | "international" => "国际",
        _ => return sanitize_display_label(&key),
    };
    label.to_string()
}

/// Localize subagent roles for Overview and Dynamic Island badges.
pub fn format_subagent_role_zh(role: &str) -> String {
    let (badge, custom) = super::agent_labels::normalize_subagent_role_zh(role, false);
    if badge == "子代理" {
        if let Some(name) = custom {
            return name;
        }
    }
    badge
}

/// Localize subscription plan scope filter/display labels.
pub fn plan_scope_display_name(scope: &str) -> String {
    match scope.trim().to_ascii_lowercase().as_str() {
        "all" | "" | "全部" => "全部".to_string(),
        "coding" | "code" | "coding_plan" => "Coding 套餐".to_string(),
        "coding_plan_team" => "Coding 团队套餐".to_string(),
        "agent" | "agent_plan" => "Agent 套餐".to_string(),
        "agent_plan_team" => "Agent 团队套餐".to_string(),
        "token" | "tokens" | "plan" | "token_plan" => "Token 套餐".to_string(),
        "antigravity_plan" => "Antigravity 套餐".to_string(),
        "codex_plan" => "Codex 套餐".to_string(),
        "metered" | "payg" => "按量计费".to_string(),
        other => sanitize_display_label(other),
    }
}

/// Localize hookup / API auth-style labels.
pub fn auth_style_display_name(style: &str) -> String {
    match style.trim().to_ascii_lowercase().as_str() {
        "bearer" | "bearer_token" => "Bearer 令牌".to_string(),
        "env_key" | "env" => "环境变量密钥".to_string(),
        "api_key" | "x_api_key" | "x-api-key" => "API Key 请求头".to_string(),
        "oauth" => "OAuth 登录".to_string(),
        "none" | "" => "无鉴权".to_string(),
        other => sanitize_display_label(other),
    }
}

/// Localize reasoning effort labels.
pub fn reasoning_effort_display_name(effort: &str) -> String {
    match effort.trim().to_ascii_lowercase().as_str() {
        "low" => "低".to_string(),
        "medium" | "med" => "中".to_string(),
        "high" => "高".to_string(),
        "xhigh" | "max" => "极高".to_string(),
        "auto" | "" => "自动".to_string(),
        "off" | "none" => "关闭".to_string(),
        other => sanitize_display_label(other),
    }
}

/// Localize provider error category identifiers.
pub fn provider_error_category_label(category: &str) -> String {
    match category.trim().to_ascii_lowercase().as_str() {
        "auth" | "auth_error" | "unauthorized" => "鉴权失败".to_string(),
        "rate_limit" | "rate_limited" | "429" => "触发限流，等待重试".to_string(),
        "timeout" | "timed_out" => "请求超时".to_string(),
        "network" | "connection" | "connect_error" => "网络异常".to_string(),
        "parse" | "schema" | "invalid_response" => "响应解析失败".to_string(),
        "server" | "upstream" | "5xx" => "服务端异常".to_string(),
        "quota" | "quota_exceeded" => "额度已耗尽".to_string(),
        "" => "未知错误".to_string(),
        other => sanitize_display_label(other),
    }
}

/// Localize OpenClaw agent slot names without exposing raw underscores.
pub fn openclaw_agent_slot_label(slot: &str) -> String {
    match slot.trim().to_ascii_lowercase().as_str() {
        "default" | "" => "默认代理".to_string(),
        "main" => "主代理".to_string(),
        "subagent" | "sub" => "子代理".to_string(),
        "worker" => "执行槽".to_string(),
        "planner" | "plan" => "规划槽".to_string(),
        other => sanitize_display_label(other),
    }
}

/// Localize API wire-mode names.
pub fn api_mode_display_name(mode: &str) -> String {
    match mode.trim().to_ascii_lowercase().as_str() {
        "openai" | "openai_chat" | "chat_completions" | "chat" => "Chat 兼容".to_string(),
        "openai_responses" | "codex_responses" | "responses" => "Responses 协议".to_string(),
        "anthropic" | "anthropic_messages" | "messages" => "Messages 协议".to_string(),
        "gemini" | "google_gemini" => "Gemini 协议".to_string(),
        "" => "默认协议".to_string(),
        other => sanitize_display_label(other),
    }
}

/// Format a model identifier for UI display, mapping empty input to `"未知模型"`.
pub fn format_model_label_ui(model: &str) -> String {
    let trimmed = model.trim();
    if trimmed.is_empty() {
        return "未知模型".to_string();
    }
    let formatted = crate::metered::model_display::format_model_display_name(trimmed);
    if formatted.is_empty() {
        "未知模型".to_string()
    } else {
        sanitize_display_label(&formatted)
    }
}

#[cfg(test)]
#[path = "labels_tests.rs"]
mod tests;
