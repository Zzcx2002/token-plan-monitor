#![forbid(unsafe_code)]

use std::collections::HashMap;

use crate::main_window::settings::page_hookup::cli_capabilities;
use crate::main_window::settings::{AgentProbeEntry, SettingsState, EDIT_ACC_INTERVAL};

#[test]
fn validation_breakthrough_expands_collapsed_section_and_sets_focus() {
    let mut st = SettingsState::default();
    assert!(!st.is_expanded("account:advanced"));
    st.acc_poll_interval = "5".to_string();
    assert!(!st.validate_account());
    assert!(st.is_expanded("account:advanced"));
    assert_eq!(st.pending_focus_field, Some(EDIT_ACC_INTERVAL));
    assert!(st.field_error(EDIT_ACC_INTERVAL).is_some());

    st.prefers_reduced_motion = true;
    assert_eq!(st.shake_for(EDIT_ACC_INTERVAL), 0.0);
}

#[test]
fn probe_generation_guard_ignores_stale_results() {
    let mut st = SettingsState {
        probe_gen: 3,
        probe_in_flight: true,
        ..SettingsState::default()
    };
    let mut stale = HashMap::new();
    stale.insert(
        "codex".to_string(),
        AgentProbeEntry {
            detected: true,
            channel: "JSONL".to_string(),
        },
    );
    st.apply_probe_results(2, stale);
    assert!(st.probe_in_flight && !st.agent_probe_cache.contains_key("codex"));

    let mut fresh = HashMap::new();
    fresh.insert(
        "codex".to_string(),
        AgentProbeEntry {
            detected: true,
            channel: "JSONL".to_string(),
        },
    );
    st.apply_probe_results(3, fresh);
    assert!(!st.probe_in_flight && st.agent_probe_cache.contains_key("codex"));
}

#[test]
fn mimo_guard_rejects_sk_key_in_plan_mode_and_tp_in_proxy_mode() {
    let mut st = SettingsState {
        hookup_provider: "xiaomi_mimo".to_string(),
        hookup_source_kind: "plan".to_string(),
        hookup_api_key: "sk-metered-123".to_string(),
        ..SettingsState::default()
    };
    assert!(!st.validate_hookup_key());

    st.hookup_source_kind = "proxy".to_string();
    st.hookup_api_key = "tp-plan-123".to_string();
    assert!(!st.validate_hookup_key());
}

#[test]
fn capability_matrix_matches_frozen_spec() {
    let claude = cli_capabilities("claude");
    assert!(claude.has_restore, "Claude supports 3-way managed restore");
    assert_eq!(claude.restore_btn, "恢复 Claude 默认");
    assert!(!claude.has_reasoning_effort);

    let codex = cli_capabilities("codex");
    assert!(codex.has_restore && codex.has_reasoning_effort);
    assert_eq!(codex.api_modes, &["responses", "chat"]);
    assert_eq!(codex.restore_btn, "恢复 OpenAI 默认");

    let hermes = cli_capabilities("hermes");
    assert!(hermes.has_restore && hermes.has_reasoning_effort);
    assert_eq!(hermes.api_modes.len(), 3);
    assert_eq!(hermes.auth_styles, &["api_key", "env_key"]);

    let openclaw = cli_capabilities("openclaw");
    assert!(openclaw.has_restore && !openclaw.has_reasoning_effort);
    assert_eq!(openclaw.api_modes.len(), 3);
}
