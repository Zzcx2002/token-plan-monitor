#![forbid(unsafe_code)]

use super::*;

#[test]
fn region_role_and_adversarial_slugs_zero_underscore() {
    for (k, exp) in [
        ("local", "本机"),
        ("cn", "中国"),
        ("cn-beijing", "北京"),
        ("cn-shanghai", "上海"),
        ("sgp", "新加坡"),
        ("ap-southeast-1", "新加坡"),
        ("ams", "阿姆斯特丹"),
    ] {
        assert_eq!(region_display_name(k), exp);
    }
    for (k, exp) in [
        ("explore", "探索"),
        ("Worker", "执行"),
        ("researcher", "调研"),
        ("plan", "规划"),
        ("", "子代理"),
        ("mystery_kind", "Mystery Kind"),
    ] {
        assert_eq!(format_subagent_role_zh(k), exp);
    }
    for s in [
        "allow_unauthenticated_passthrough",
        "local_claude_log",
        "WAITING_APPROVAL",
        "codex_responses",
        "custom_unknown_region",
        "provider_timeout_err",
    ] {
        for out in [
            humanize_display_label(s),
            sanitize_display_label(s),
            region_display_name(s),
            plan_scope_display_name(s),
            auth_style_display_name(s),
            reasoning_effort_display_name(s),
            provider_error_category_label(s),
            openclaw_agent_slot_label(s),
            api_mode_display_name(s),
        ] {
            assert!(!out.contains('_'), "{s} -> {out}");
        }
    }
    assert_eq!(sanitize_display_label("local_claude_log"), "Claude Code");
    assert_eq!(sanitize_display_label("___"), "未知");
    assert_eq!(openclaw_agent_slot_label("default"), "默认代理");
    assert_eq!(openclaw_agent_slot_label(""), "默认代理");
    assert_eq!(openclaw_agent_slot_label("main"), "主代理");
    assert_ne!(
        openclaw_agent_slot_label("default"),
        openclaw_agent_slot_label("main")
    );
    assert_eq!(api_mode_display_name("codex_responses"), "Responses 协议");
    assert_eq!(api_mode_display_name("openai"), "Chat 兼容");
    assert_eq!(api_mode_display_name("anthropic"), "Messages 协议");
    assert_eq!(plan_scope_display_name("coding_plan"), "Coding 套餐");
    assert_eq!(
        plan_scope_display_name("coding_plan_team"),
        "Coding 团队套餐"
    );
    assert_eq!(plan_scope_display_name("agent_plan"), "Agent 套餐");
    assert_eq!(plan_scope_display_name("agent_plan_team"), "Agent 团队套餐");
    assert_eq!(plan_scope_display_name("token_plan"), "Token 套餐");
    assert_eq!(format_model_label_ui(""), "未知模型");
    assert_eq!(
        crate::metered::model_display::format_short_model_label("", 12),
        "未知模型"
    );
}
