//! Targeted unit tests for `tpm-ffi` ABI v2 optional DTO serialization.

use std::ffi::CString;
use std::sync::Arc;

use serde_json::{json, Value};
use tpm_core::runtime::state::{AgentPhase, AgentRowView, PlanAccountView, WindowQuotaView};
use tpm_core::runtime::state_load::load_live_view_state_with_default_idle;
use tpm_core::runtime::state_m3::{AgentGroupView, M3ViewData};

use crate::tests_v2::{read_and_free, TempDir, FFI_ALLOC_TEST_LOCK};
use crate::*;

#[test]
fn snapshot_dto_v2_optional_fields_skip_none_and_serialize_some(
) -> Result<(), Box<dyn std::error::Error>> {
    let _guard = FFI_ALLOC_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    assert_eq!(TPM_FFI_ABI_VERSION, 2);
    assert_eq!(tpm_ffi_abi_version(), 2);

    let dir = TempDir::new("dto-opt")?;
    let c_dir = CString::new(dir.0.to_string_lossy().as_ref())?;
    // SAFETY: valid C string.
    let rt = unsafe { tpm_runtime_new(c_dir.as_ptr()) };
    assert!(!rt.is_null());

    let mut st = (*load_live_view_state_with_default_idle(&dir.0, false, false)).clone();
    st.accounts = vec![
        PlanAccountView {
            id: "a-none".into(),
            name: "Volc Coding".into(),
            brand_id: "volcengine".into(),
            tone: "ok".into(),
            windows: vec![WindowQuotaView {
                label: "5h".into(),
                used_percent: 12.0,
                tone: "ok".into(),
                burn_rate_pct_per_hour: Some(f64::NAN),
                ..Default::default()
            }],
            ..Default::default()
        },
        PlanAccountView {
            id: "a-some".into(),
            name: "Volc Agent".into(),
            brand_id: "volcengine".into(),
            tone: "ok".into(),
            plan_name: Some("Agent Plan Pro".into()),
            plan_tier: Some("Pro".into()),
            plan_tier_source: Some("user".into()),
            windows: vec![WindowQuotaView {
                label: "5h".into(),
                used_percent: 25.0,
                tone: "ok".into(),
                quota: Some(200.0),
                used: Some(50.0),
                burn_rate_pct_per_hour: Some(12.5),
                eta_seconds: Some(14_400),
                time_progress: Some(0.4),
                ..Default::default()
            }],
            ..Default::default()
        },
    ];
    let bare_row = AgentRowView {
        brand_id: "codex".into(),
        phase: AgentPhase::Waiting,
        ..Default::default()
    };
    let named_row = AgentRowView {
        title: "Codex \u{00b7} demo".into(),
        workspace: Some("demo".into()),
        brand_id: "codex".into(),
        phase: AgentPhase::Running,
        remote_host: Some("MacBook-Air".into()),
        ..Default::default()
    };
    st.agents = vec![bare_row, named_row.clone()];
    st.m3 = Some(Arc::new(M3ViewData {
        agent_groups: vec![AgentGroupView {
            id: "g1".into(),
            parent: named_row,
            collapsed_phase: AgentPhase::Running,
            raw_status: "running".into(),
            waiting_for_subagents: false,
            subagents: Vec::new(),
            is_orphan: false,
        }],
        ..Default::default()
    }));
    // SAFETY: `rt` is live.
    if let Ok(mut guard) = unsafe { &*rt }.current_state.lock() {
        *guard = Some(Arc::new(st));
    }
    // SAFETY: `rt` is live.
    let parsed: Value =
        serde_json::from_str(&read_and_free(unsafe { tpm_runtime_snapshot_json(rt) })?)?;
    assert_eq!(parsed["abi_version"], 2);

    let acc0 = parsed["accounts"][0].as_object().ok_or("missing acc0")?;
    for k in ["plan_name", "plan_tier", "plan_tier_source"] {
        assert!(!acc0.contains_key(k), "acc0 unexpectedly had {k}");
    }
    let w0 = acc0["windows"][0].as_object().ok_or("missing w0")?;
    for k in [
        "quota",
        "used",
        "burn_rate_pct_per_hour",
        "eta_seconds",
        "time_progress",
    ] {
        assert!(!w0.contains_key(k), "w0 unexpectedly had {k}");
    }
    let acc1 = &parsed["accounts"][1];
    assert_eq!(acc1["plan_name"], "Agent Plan Pro");
    assert_eq!(acc1["plan_tier"], "Pro");
    assert_eq!(acc1["plan_tier_source"], "user");
    let w1 = &acc1["windows"][0];
    assert_eq!(w1["quota"], json!(200.0));
    assert_eq!(w1["used"], json!(50.0));
    assert_eq!(w1["burn_rate_pct_per_hour"], json!(12.5));
    assert_eq!(w1["eta_seconds"], json!(14_400));
    assert_eq!(w1["time_progress"], json!(0.4));

    let ag0 = parsed["agents"][0].as_object().ok_or("missing ag0")?;
    assert!(
        !ag0.contains_key("title")
            && !ag0.contains_key("workspace")
            && !ag0.contains_key("remote_host")
    );
    assert_eq!(parsed["agents"][1]["title"], "Codex \u{00b7} demo");
    assert_eq!(parsed["agents"][1]["workspace"], "demo");
    assert_eq!(parsed["agents"][1]["remote_host"], "MacBook-Air");
    assert_eq!(
        parsed["m3"]["agent_groups"][0]["title"],
        "Codex \u{00b7} demo"
    );
    assert_eq!(parsed["m3"]["agent_groups"][0]["workspace"], "demo");
    assert_eq!(
        parsed["m3"]["agent_groups"][0]["parent"]["remote_host"],
        "MacBook-Air"
    );

    // SAFETY: free once.
    unsafe { tpm_runtime_free(rt) };
    assert_eq!(tpm_ffi_active_allocations(), 0);
    Ok(())
}
