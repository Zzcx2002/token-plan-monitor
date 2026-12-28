#![forbid(unsafe_code)]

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
        (360_000, "100h00"),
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
        ("explore_call_1234", false, "探索", None),
        (
            "Explore 550e8400-e29b-41d4-a716-446655440000",
            false,
            "探索",
            None,
        ),
        ("working_code_reviewer", true, "审查", None),
        ("pm→audit", false, "审查", Some("PM Audit")),
        ("UI/UX", false, "设计", None),
        ("explore-agent", false, "探索", None),
        ("worker-agent", false, "执行", None),
        ("coder-agent", false, "执行", None),
        ("design-agent", false, "设计", None),
        (
            "Wave2 Track1Worker",
            false,
            "执行",
            Some("Wave2 Track1Worker"),
        ),
        ("前端 审查", false, "审查", Some("前端 审查")),
        ("前端UI", false, "设计", Some("前端UI")),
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
    assert_eq!(
        super::super::labels::format_subagent_role_zh("sub-agent"),
        "子代理"
    );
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
        "sub-agent",
        "sub_agent",
        "sub agent",
        "agent",
        "call_1234",
        "grp-1",
        "ctx_abc",
        "task_a1b2c3d4",
        "agent-42",
        "a1b2c3d4",
        "550e8400-e29b-41d4-a716-446655440000",
        "working call_1234",
        "working_task_a1b2c3d4",
        "subagent grp-1",
        "subagent-grp-1",
        "(working)",
        "working/running",
        "(task_a1b2c3d4)",
        "...",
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
        format_subagent_title("Codex", Some("Codex"), "saithe", "saithe", false),
        "Codex"
    );
    assert_eq!(
        format_subagent_title("Codex", Some("codex"), "elkhorn", "saithe", false),
        "Codex · elkhorn"
    );
    assert_eq!(
        format_subagent_title("Claude", None, "claude", "saithe", false),
        "Claude"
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
        format_subagent_title("Claude", Some("working Track1"), "saithe", "saithe", false),
        "Claude · Track1"
    );
    assert_eq!(
        format_subagent_title(
            "Claude",
            Some("working call_1234"),
            "saithe",
            "saithe",
            false
        ),
        "Claude"
    );
    assert_eq!(
        format_subagent_title(
            "Claude",
            Some("Track1 task_a1b2c3d4"),
            "saithe",
            "saithe",
            false
        ),
        "Claude · Track1"
    );
    assert_eq!(
        format_subagent_title("Claude", Some("..."), "saithe", "saithe", false),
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
    assert_eq!(
        disambiguate_sibling_titles(&[("claude", "探索", "   "), ("claude", "探索", "   ")]),
        vec!["#1", "#2"]
    );
}
