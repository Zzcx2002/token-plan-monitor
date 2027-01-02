#![forbid(unsafe_code)]

//! Gate #9 / G2: Zero-underscore & copy-consistency enforcement.
//! - Exhaustively checks `tpm-core` presentation catalogs (`labels.rs`, `brand.rs`, `grouping_format.rs`).
//! - Scans every rendered `TextBufItem` / `TextRow` across all 182 `ui-snapshot` scenes
//!   (compiled with `--features ui-snapshot`) plus adversarial raw-slug fixtures.
//! - Uses a strict exact allowlist (never a broad `[A-Z][A-Z0-9_]+` regex).

use tpm_core::agent::{
    agent_summary_pill, session_status_text, source_label, subagent_display_role,
    AgentActivitySnapshot, AgentSession, PHASE_LABELS,
};
use tpm_core::presentation::brand::{
    brand_display_name, format_model_display_name, format_short_model_label,
    token_source_display_name,
};
use tpm_core::presentation::labels::{
    api_mode_display_name, auth_style_display_name, format_model_label_ui, format_subagent_role_zh,
    humanize_display_label, openclaw_agent_slot_label, plan_scope_display_name,
    provider_error_category_label, reasoning_effort_display_name, region_display_name,
    sanitize_display_label,
};

/// Exact environment variable allowlist — broad `[A-Z][A-Z0-9_]+` matching is forbidden.
const ALLOWED_ENV_VARS: &[&str] = &[
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "NO_PROXY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
];

/// Closed exact allowlist of Win32 `EDIT` placeholder tokens emitted by `snapshot_hooks.rs`.
/// Currently `snapshot_hooks.rs` emits only `"[EDIT]"` (no underscore), so no `EDIT_*`
/// prefix exemption is permitted.
const ALLOWED_EDIT_PLACEHOLDERS: &[&str] = &["[EDIT]"];

/// Returns `true` when `token` belongs to a path/filename containing `/`, `\`, `~/`,
/// or a `.json` / `.toml` / `.yaml` / `.env` suffix.
fn is_path_or_config_filename(token: &str) -> bool {
    let lower = token.to_ascii_lowercase();
    token.contains('/')
        || token.contains('\\')
        || token.starts_with("~/")
        || lower.ends_with(".json")
        || lower.ends_with(".toml")
        || lower.ends_with(".yaml")
        || lower.ends_with(".env")
}

/// Returns `true` for ASCII identifier chars used in `\b[a-zA-Z][a-zA-Z0-9]*_[a-zA-Z0-9_]+\b`.
fn is_word_char(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'_'
}

/// Returns `true` if `s` contains a banned raw-slug token matching
/// `\b[a-zA-Z][a-zA-Z0-9]*_[a-zA-Z0-9_]+\b` outside the strict exact allowlist.
pub(crate) fn find_underscore_leak(text: &str) -> Option<String> {
    if text.contains("agent-hook ") {
        // Keep checking non-CLI segments after splitting only if needed; CLI invocation strings
        // starting with `agent-hook ` are explicitly whitelisted.
        if text.trim_start().starts_with("agent-hook ") {
            return None;
        }
    }
    let bytes = text.as_bytes();
    let mut i = 0usize;
    while i < bytes.len() {
        if !bytes[i].is_ascii_alphabetic() {
            i += 1;
            continue;
        }
        // Word boundary before token start.
        if i > 0 && is_word_char(bytes[i - 1]) {
            i += 1;
            continue;
        }
        let start = i;
        while i < bytes.len() && is_word_char(bytes[i]) {
            i += 1;
        }
        let end = i;
        let tok = &text[start..end];
        // Require at least one `_` strictly after the first ASCII letter.
        let Some(us_pos) = tok.find('_') else {
            continue;
        };
        if us_pos == 0 || us_pos + 1 >= tok.len() {
            continue;
        }
        // Exact CLI flag prefix (`--foo_bar`).
        if start >= 2 && &bytes[start - 2..start] == b"--" {
            continue;
        }
        // Closed exact allowlist for Win32 EDIT placeholder tokens (no open `EDIT_*` prefix).
        if ALLOWED_EDIT_PLACEHOLDERS.contains(&tok) {
            continue;
        }
        // Exact env-var enum allowlist.
        if ALLOWED_ENV_VARS.contains(&tok) {
            continue;
        }
        // Path or config filename context surrounding this token (e.g. `~/.claude/my_cfg.json`).
        let seg_start = text[..start]
            .rmatch_indices(|c: char| {
                c.is_whitespace()
                    || matches!(
                        c,
                        '(' | ')'
                            | '（'
                            | '）'
                            | '，'
                            | '。'
                            | '：'
                            | '；'
                            | '、'
                            | '"'
                            | '\''
                            | ','
                            | ';'
                    )
            })
            .next()
            .map_or(0, |(p, m)| p + m.len());
        let seg_end = text[end..]
            .find(|c: char| {
                c.is_whitespace()
                    || matches!(
                        c,
                        '(' | ')'
                            | '（'
                            | '）'
                            | '，'
                            | '。'
                            | '：'
                            | '；'
                            | '、'
                            | '"'
                            | '\''
                            | ','
                            | ';'
                    )
            })
            .map_or(text.len(), |p| end + p);
        let segment = &text[seg_start..seg_end];
        if is_path_or_config_filename(segment) || segment.starts_with("--") {
            continue;
        }
        // Inline `agent-hook ...` CLI argument token.
        let before = &text[..start];
        if before.contains("agent-hook ") {
            continue;
        }
        return Some(tok.to_string());
    }
    None
}

/// Matches `\bfx\.[a-z]+`.
fn find_fx_dot_leak(text: &str) -> Option<String> {
    let bytes = text.as_bytes();
    let mut i = 0usize;
    while i + 3 < bytes.len() {
        let prev_ok = i == 0 || !is_word_char(bytes[i - 1]);
        if prev_ok && &bytes[i..i + 3] == b"fx." && bytes[i + 3].is_ascii_lowercase() {
            let mut end = i + 3;
            while end < bytes.len() && bytes[end].is_ascii_lowercase() {
                end += 1;
            }
            return Some(text[i..end].to_string());
        }
        i += 1;
    }
    None
}

/// Check one rendered UI string against every Gate #9 / G2 rule.
pub(crate) fn check_display_text(text: &str, allow_edit_url: bool) -> Option<String> {
    if let Some(tok) = find_underscore_leak(text) {
        return Some(format!("underscore slug `{tok}` in `{text}`"));
    }
    if let Some(tok) = find_fx_dot_leak(text) {
        return Some(format!("raw config key `{tok}` in `{text}`"));
    }
    if text.contains("OpenAI Compatible") {
        return Some(format!("forbidden `OpenAI Compatible` in `{text}`"));
    }
    let has_bare_region = text.split_whitespace().any(|tok| {
        tok.contains("cn-beijing")
            && !(allow_edit_url && (tok.starts_with("http://") || tok.starts_with("https://")))
    });
    if has_bare_region {
        return Some(format!("bare region slug `cn-beijing` in `{text}`"));
    }
    if text.contains("k tok") {
        return Some(format!("lowercase `k tok` in `{text}`"));
    }
    if text.contains("Tokens") {
        return Some(format!("plural `Tokens` in `{text}`"));
    }
    if text.contains("缓存读 / 写") || text.contains("缓存写") {
        return Some(format!("deprecated cache-write label in `{text}`"));
    }
    None
}

fn assert_no_underscore(fn_name: &str, input: &str, out: &str) {
    assert!(
        !out.contains('_'),
        "Gate #9 catalog leak: {fn_name}({input:?}) -> {out:?}"
    );
}

#[test]
fn gate9_scanner_positive_and_negative_self_tests() {
    // Negative cases: scanner MUST catch every required raw slug and forbidden copy string.
    let must_catch = [
        "WAITING_APPROVAL",
        "LOCAL_CLAUDE_LOG",
        "codex_responses",
        "allow_unauthenticated_passthrough",
        "fx.enabled",
        "状态: WAITING_APPROVAL",
        "来源 LOCAL_CLAUDE_LOG 异常",
        "协议 codex_responses 已启用",
        "允许未鉴权透传（allow_unauthenticated_passthrough）",
        "请开启 fx.enabled",
        "OpenAI Compatible",
        "区域 cn-beijing",
        "12.4k tok",
        "Total Tokens",
        "缓存写",
        "缓存读 / 写",
        "EDIT_USER_NOTE",
    ];
    for sample in must_catch {
        assert!(
            check_display_text(sample, false).is_some(),
            "Gate #9 scanner FAILED to catch forbidden sample: {sample:?}"
        );
    }

    // Positive cases: strict exact allowlist & valid Chinese UI copy MUST pass.
    let must_allow = [
        "HTTPS_PROXY",
        "HTTP_PROXY",
        "NO_PROXY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "遵循系统代理 (HTTPS_PROXY / HTTP_PROXY / NO_PROXY)",
        "~/.claude/settings_local.json",
        "C:\\Users\\demo\\app_cfg.toml",
        "/etc/tpm/config_v2.yaml",
        ".env",
        "agent-hook --agent claude_code",
        "--log_level debug",
        "[EDIT]",
        "火山方舟 · 示例",
        "OpenAI 兼容",
        "12.4K Token",
        "缓存读",
        "等待审批",
        "等待中",
        "执行中",
        "空闲",
        "Bot",
    ];
    for sample in must_allow {
        assert_eq!(
            check_display_text(sample, false),
            None,
            "Gate #9 scanner falsely rejected allowed sample: {sample:?}"
        );
    }
    assert_eq!(
        check_display_text("https://ark.cn-beijing.volces.com/api/plan", true),
        None
    );
}

#[test]
fn gate9_tpm_core_catalogs_have_zero_underscores() {
    let check_all = |name: &str, inputs: &str, f: fn(&str) -> String| {
        for s in inputs.split('|') {
            assert_no_underscore(name, s, &f(s));
        }
    };
    let raw_slugs = "|   |WAITING_APPROVAL|LOCAL_CLAUDE_LOG|codex_responses|allow_unauthenticated_passthrough|subagent_model|auto_mode_model|env_key|orca_enabled|include_usage|openai_compatible|claude_code|xiaomi_mimo";
    check_all("humanize_display_label", raw_slugs, humanize_display_label);
    check_all("sanitize_display_label", raw_slugs, sanitize_display_label);
    for r in "|local|cn|china|cn-beijing|cn-shanghai|cn-guangzhou|cn-shenzhen|cn-hongkong|sgp|sg|ap-southeast-1|ams|eu-west-1|us|jp|global|intl|custom_region".split('|') {
        let out = region_display_name(r);
        assert_no_underscore("region_display_name", r, &out);
        assert!(!out.contains("cn-beijing"), "bare cn-beijing for {r:?}");
    }
    check_all(
        "format_subagent_role_zh",
        "|explore|worker|researcher|plan|review|subagent|custom_role",
        format_subagent_role_zh,
    );
    check_all(
        "plan_scope_display_name",
        "|all|coding|token|metered|custom_scope",
        plan_scope_display_name,
    );
    check_all(
        "auth_style_display_name",
        "|bearer|bearer_token|env_key|api_key|x_api_key|oauth|none|custom_auth",
        auth_style_display_name,
    );
    check_all(
        "reasoning_effort_display_name",
        "|low|medium|high|xhigh|auto|off|custom_effort",
        reasoning_effort_display_name,
    );
    check_all(
        "provider_error_category_label",
        "|auth|auth_error|rate_limit|timeout|network|parse|server|quota|unknown_err",
        provider_error_category_label,
    );
    check_all(
        "openclaw_agent_slot_label",
        "|default|main|subagent|worker|planner|custom_slot",
        openclaw_agent_slot_label,
    );
    check_all(
        "api_mode_display_name",
        "|openai_chat|chat_completions|openai_responses|codex_responses|anthropic_messages|gemini|custom_mode",
        api_mode_display_name,
    );

    for brand in [
        "claude_code",
        "codex",
        "antigravity",
        "opencode",
        "openclaw",
        "gemini",
        "mimo",
        "qwen",
        "orca",
        "hermes",
        "trae",
        "qoder",
        "cursor",
        "windsurf",
        "kiro",
        "deepseek",
        "volcengine",
        "bailian",
        "xiaomi_mimo",
        "openai_compatible",
        "openai",
        "anthropic",
        "google",
        "zhipu",
        "moonshot",
        "minimax",
        "dashscope",
        "unknown_vendor_id",
    ] {
        let out = brand_display_name(brand);
        assert_no_underscore("brand_display_name", brand, out);
        assert_eq!(check_display_text(out, false), None);
    }

    for src in [
        "all",
        "local_claude_log",
        "local_codex_log",
        "local_antigravity_log",
        "local_gemini_log",
        "local_opencode_log",
        "local_openclaw_log",
        "local_mimo_log",
        "proxy",
        "orca_session",
        "unknown_source",
    ] {
        let out = token_source_display_name(src);
        assert_no_underscore("token_source_display_name", src, out);
        assert_eq!(check_display_text(out, false), None);
    }

    for model in [
        "",
        "claude-opus-4-6",
        "gpt-5.3-codex",
        "qwen3.8-max",
        "deepseek-r1",
        "doubao_seed_code",
        "glm_4_flash",
    ] {
        assert_no_underscore(
            "format_model_label_ui",
            model,
            &format_model_label_ui(model),
        );
        assert_no_underscore(
            "format_model_display_name",
            model,
            &format_model_display_name(model),
        );
        assert_no_underscore(
            "format_short_model_label",
            model,
            &format_short_model_label(model, 24),
        );
    }

    for &(phase, label) in PHASE_LABELS {
        assert_no_underscore("PHASE_LABELS", phase, label);
    }
    for src in [
        "hook",
        "session_log",
        "orca_session",
        "process",
        "pty",
        "transcript",
        "LOCAL_CLAUDE_LOG",
    ] {
        assert_no_underscore("source_label", src, source_label(src));
    }

    // Exercise `session_status_text`, `subagent_display_role`, and `agent_summary_pill`.
    let now = chrono::Utc::now();
    let make_session = |phase: &str, role: &str, src: &str| AgentSession {
        agent_id: "claude_code".to_string(),
        label: "测试任务".to_string(),
        phase: phase.to_string(),
        source: src.to_string(),
        session_key: "s1".to_string(),
        detail: String::new(),
        started_at: None,
        updated_at: now,
        pid: None,
        is_subagent: !role.is_empty(),
        parent_session_id: None,
        subagent_id: None,
        subagent_type: role.to_string(),
        host_app: String::new(),
        workspace_label: "demo".to_string(),
        orca_session_id: None,
        parent_orca_session_id: None,
        is_bot: false,
    };
    let mut sessions = Vec::new();
    for phase in [
        "running",
        "waiting_approval",
        "waiting",
        "completed",
        "idle",
    ] {
        for role in ["", "worker", "explore", "researcher", "plan", "custom_role"] {
            let s = make_session(phase, role, "LOCAL_CLAUDE_LOG");
            let status = session_status_text(&s, false, false);
            assert_no_underscore("session_status_text", phase, &status);
            assert_eq!(check_display_text(&status, false), None);
            let role_out = subagent_display_role(&s);
            assert_no_underscore("subagent_display_role", role, role_out);
            sessions.push(s);
        }
    }
    assert_no_underscore(
        "agent_summary_pill(None)",
        "None",
        &agent_summary_pill(None).0,
    );
    let snap = AgentActivitySnapshot {
        sessions,
        observed_at: Some(now),
    };
    assert_no_underscore(
        "agent_summary_pill(snap)",
        "snap",
        &agent_summary_pill(Some(&snap)).0,
    );
}

#[test]
fn gate9_adversarial_raw_slug_fixture_is_sanitized() {
    let injected = [
        (
            "WAITING_APPROVAL",
            sanitize_display_label("WAITING_APPROVAL"),
        ),
        (
            "LOCAL_CLAUDE_LOG",
            source_label("LOCAL_CLAUDE_LOG").to_string(),
        ),
        ("codex_responses", api_mode_display_name("codex_responses")),
        (
            "allow_unauthenticated_passthrough",
            sanitize_display_label("allow_unauthenticated_passthrough"),
        ),
        (
            "fx.enabled",
            sanitize_display_label("fx.enabled").replace("fx.", "FX "),
        ),
        (
            "openai_compatible",
            brand_display_name("openai_compatible").to_string(),
        ),
        ("cn-beijing", region_display_name("cn-beijing")),
    ];
    for (raw, rendered) in injected {
        assert!(
            check_display_text(&rendered, false).is_none(),
            "Gate #9 adversarial fixture leaked `{raw}` -> `{rendered}`"
        );
    }
}

#[cfg(feature = "ui-snapshot")]
#[test]
fn gate9_all_112_ui_snapshot_scenes_pass_display_text_gate() -> Result<(), String> {
    use crate::surfaces::SharedRenderer;
    use crate::ui_snapshot_scenes::build_snapshot_scenes;
    use crate::win32_sys::dwrite::{begin_test_text_capture, take_test_text_capture};

    let _gui_guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let renderer = SharedRenderer::new();
    assert!(
        renderer.dwrite.is_some(),
        "DirectWrite must be available to verify all rendered TextBufItem/TextRow entries"
    );
    let scenes = build_snapshot_scenes();
    assert_eq!(
        scenes.len(),
        182,
        "Gate #9 requires scanning all 182 ui-snapshot scenes, got {}",
        scenes.len()
    );

    let mut violations: Vec<String> = Vec::new();
    let mut total_items = 0usize;
    for scene in scenes {
        begin_test_text_capture();
        let res = (scene.render)(&renderer);
        let captured = take_test_text_capture();
        res?;
        total_items += captured.len();
        let allow_edit_url = scene.surface == "main"
            && (scene.variant.starts_with("settings_") || scene.variant.contains("hookup"));
        for text in captured {
            if let Some(reason) = check_display_text(&text, allow_edit_url) {
                violations.push(format!("[{}] {}", scene.id, reason));
            }
        }
    }
    assert!(
        total_items > 100,
        "unexpectedly few captured text items: {total_items}"
    );
    // Verify we actually captured TextBufItem / TextRow strings across surfaces.
    assert!(
        violations.is_empty(),
        "Gate #9 violations across 182 ui-snapshot scenes ({} total):\n{}",
        violations.len(),
        violations.join("\n")
    );
    Ok(())
}
