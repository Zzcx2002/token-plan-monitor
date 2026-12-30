#![forbid(unsafe_code)]

//! Wave R10D automated QA gate suite covering `AC-R10D-01..09`, all 14 truth-table rows,
//! `0x3045` & `0x501` timer lifecycle, `snapshot_received_at` reset, `agent_row_grid` invariants,
//! orphan visibility in `card_chips`/`hover_render`, `worktree_id` backfill, and `group_key` collapse.

use std::collections::{BTreeMap, BTreeSet};
use std::sync::Arc;
use std::time::{Duration, Instant};

use chrono::{TimeZone, Utc};
use tpm_core::agent::orca_discovery::{OrcaLiveActivity, OrcaSessionIndex};
use tpm_core::agent::orca_fusion::merge_orca_sessions;
use tpm_core::agent::{AgentActivitySnapshot, AgentSession, OrcaSessionInfo};
use tpm_core::presentation::agent_labels::{
    disambiguate_sibling_titles, format_agent_elapsed_display, format_subagent_title,
    normalize_subagent_role_zh, resolve_agent_elapsed,
};

use crate::collector_agent_signals::build_agent_bundle;
use crate::collector_orca_agents::resolve_orca_ws_label;
use crate::render::agent_row_grid::{
    IslandRowCols, OverviewRowCols, ELAPSED_COL_W_DP, ELAPSED_MIN_GAP_DP, ISLAND_STATUS_W_DP,
    OVERVIEW_RAIL_END_OFF_DP, OVERVIEW_STATUS_W_DP, OVERVIEW_SUB_PHASE_CX_OFF_DP,
};
use crate::render::layout_kit::{
    calibrated_numeric_width_dp, display_role_badge_zh, island_subagent_action_suffix,
    phase_short_pill_label, resolve_row_elapsed, role_badge_width_dp, ELAPSED_PLACEHOLDER,
};
use crate::state::{fixture_view_state, AgentPhase, AgentRowView};
use crate::state_m3::{
    has_active_overview_agent, has_visible_hover_agents, visible_card_agent_rows,
    visible_hover_agent_rows, AgentGroupView, M3ViewData,
};
use crate::surfaces::card_chips::card_has_agents;
use crate::surfaces::hover_render::hover_content_height_dp;
use crate::surfaces::island::IslandSurface;
use crate::surfaces::{island_summary_pill, visible_rows_with_groups_keyed, SharedRenderer};

#[allow(clippy::too_many_arguments)]
fn mk_sess(
    agent_id: &str,
    phase: &str,
    source: &str,
    key: &str,
    started_at: Option<chrono::DateTime<Utc>>,
    updated_at: chrono::DateTime<Utc>,
    is_sub: bool,
    parent_sid: Option<&str>,
    sub_id: Option<&str>,
    sub_type: &str,
    ws_label: &str,
) -> AgentSession {
    AgentSession::try_new(
        agent_id,
        agent_id,
        phase,
        source,
        key,
        "执行 cargo test",
        started_at,
        updated_at,
        Some(1234),
        is_sub,
        parent_sid,
        sub_id,
        sub_type,
        if source == "orca_session" { "orca" } else { "" },
        ws_label,
        None,
        None,
    )
    .unwrap_or_else(|e| panic!("mk_sess failed: {e}"))
}

fn mk_row(phase: AgentPhase, is_sub: bool, base: Option<u64>, label: &str) -> AgentRowView {
    AgentRowView {
        title: "Codex · ws".to_string(),
        brand_id: "codex".to_string(),
        phase,
        status_text: phase.status_label().to_string(),
        is_subagent: is_sub,
        is_last_child: true,
        elapsed_label: label.to_string(),
        subagent_count: 0,
        subagent_kind: "执行".to_string(),
        elapsed_base_secs: base,
        is_orca: true,
        source: "orca_session".to_string(),
        ..Default::default()
    }
}

#[test]
fn truth_table_01_02_03_04_elapsed_format_phase_gate_and_placeholder() -> Result<(), String> {
    // Format parity (`MM:SS` / `HhMM`).
    assert_eq!(format_agent_elapsed_display(5), "00:05");
    assert_eq!(format_agent_elapsed_display(83), "01:23");
    assert_eq!(format_agent_elapsed_display(3900), "1h05");
    assert_eq!(
        crate::render::layout_kit::format_elapsed_compact(83),
        "01:23"
    );
    assert_eq!(
        crate::render::layout_kit::format_elapsed_compact(3900),
        "1h05"
    );

    // Row #3: active phases tick by 1x delta.
    let run = mk_row(AgentPhase::Running, true, Some(83), "01:23");
    let wait_app = mk_row(AgentPhase::WaitingApproval, true, Some(5), "00:05");
    assert_eq!(resolve_row_elapsed(&run, 0), "01:23");
    assert_eq!(resolve_row_elapsed(&run, 4), "01:27");
    assert_eq!(resolve_row_elapsed(&wait_app, 2), "00:07");

    // Row #4: non-active phases MUST return "" from core and row resolver (never `—` in tpm-core).
    for inactive in [AgentPhase::Completed, AgentPhase::Waiting, AgentPhase::Idle] {
        let r = mk_row(inactive, true, Some(83), "01:23");
        assert_eq!(resolve_row_elapsed(&r, 10), "");
        assert_eq!(resolve_agent_elapsed(false, Some(83), 10), "");
    }
    assert_eq!(ELAPSED_PLACEHOLDER, "—");
    assert!(calibrated_numeric_width_dp(ELAPSED_PLACEHOLDER, 11.0) > 9.0);
    assert!(calibrated_numeric_width_dp("01:23", 11.0) > 20.0);

    // Collector `elapsed_pair` phase gate.
    let now = Utc
        .with_ymd_and_hms(2026, 12, 29, 4, 0, 0)
        .single()
        .ok_or("bad date")?;
    let start = now - chrono::Duration::seconds(83);
    let snap = AgentActivitySnapshot {
        sessions: [
            ("running", "w1"),
            ("completed", "w2"),
            ("waiting", "w3"),
            ("idle", "w4"),
        ]
        .into_iter()
        .enumerate()
        .map(|(i, (ph, ws))| {
            let k = format!("k{}", i + 1);
            mk_sess(
                "codex",
                ph,
                "hook",
                &k,
                Some(start),
                now,
                false,
                None,
                None,
                "",
                ws,
            )
        })
        .collect(),
        observed_at: Some(now),
    };
    let b = build_agent_bundle(&snap, None, true, now);
    let find_el = |ws: &str| {
        b.overview_groups
            .iter()
            .find(|g| g.parent.title.contains(ws))
            .map(|g| (g.parent.elapsed_label.clone(), g.parent.elapsed_base_secs))
    };
    assert_eq!(find_el("w1"), Some(("01:23".into(), Some(83))));
    assert_eq!(find_el("w2"), Some((String::new(), None)));
    assert_eq!(find_el("w3"), Some((String::new(), None)));
    assert_eq!(find_el("w4"), Some((String::new(), None)));
    let zero_info = OrcaSessionInfo {
        orca_session_id: "o-fresh".into(),
        agent_id: "codex".into(),
        native_session_ids: vec!["nat-o-fresh".into()],
        lease_live: true,
        last_turn_state: "open".into(),
        ..OrcaSessionInfo::default()
    };
    let mut idx = OrcaSessionIndex::new(
        vec![zero_info],
        None,
        vec![],
        BTreeMap::new(),
        BTreeMap::new(),
    );
    let conn = rusqlite::Connection::open_in_memory().map_err(|e| e.to_string())?;
    conn.execute_batch("CREATE TABLE sessions(id TEXT, record_json TEXT); CREATE TABLE journal_items (session_id TEXT, kind TEXT, lifecycle_state TEXT, ordinal INTEGER, turn_completed_at INTEGER, payload_json TEXT, hidden INTEGER DEFAULT 0); INSERT INTO journal_items VALUES ('o-fresh', 'tool-call', 'running', 1, NULL, '{\"body\":{\"name\":\"rg\"}}', 0);").map_err(|e| e.to_string())?;
    let acts: Vec<OrcaLiveActivity> =
        tpm_core::agent::orca_discovery::try_poll_live_activities_on_conn(
            &conn, &mut idx, now, 180.0, 15.0,
        )
        .map_err(|e| e.to_string())?;
    assert!(
        !acts.is_empty()
            && acts[0]
                .started_at
                .is_some_and(|dt| dt > chrono::DateTime::UNIX_EPOCH)
    );
    Ok(())
}

#[test]
fn truth_table_06_07_08_09_10_naming_fusion_orphan_and_worktree_backfill() -> Result<(), String> {
    // Row #6 & #7: snake_case preserved, lifecycle noise and internal IDs stripped.
    let n = normalize_subagent_role_zh;
    assert_eq!(n("code_reviewer", false).0, "审查");
    assert_eq!(n("working", false).1, None);
    assert_eq!(n("task_a1b2c3d4", false), ("子代理".into(), None));
    assert_eq!(
        (n("verifier", true).0, n("CLI", false).0),
        ("验证".into(), "命令".into())
    );
    assert_eq!(display_role_badge_zh("code_reviewer", false), "审查");
    assert_eq!(
        (role_badge_width_dp("审查"), role_badge_width_dp("子代理")),
        (36.0, 48.0)
    );
    assert_eq!(
        island_subagent_action_suffix("等待审批 · Bash"),
        Some("Bash")
    );
    assert_eq!(island_subagent_action_suffix("执行中"), None);

    // Row #8: Hook specific role `"Explore"` must NOT be overwritten by generic Orca `"Worker"`.
    let now = Utc
        .with_ymd_and_hms(2026, 12, 29, 4, 0, 0)
        .single()
        .ok_or("bad date")?;
    let ms =
        |a, s, k, sub, p, id, t, ws| mk_sess(a, "running", s, k, Some(now), now, sub, p, id, t, ws);
    let hook = ms(
        "claude_code",
        "hook",
        "hook:claude_code:s1:sub:a1",
        true,
        Some("s1"),
        Some("a1"),
        "Explore",
        "",
    );
    let orca = ms(
        "claude_code",
        "orca_session",
        "orca:claude_code:a1",
        true,
        Some("s1"),
        Some("a1"),
        "Worker",
        "elkhorn",
    );
    let mut merged = BTreeMap::from([(hook.session_key.clone(), hook)]);
    merge_orca_sessions(&[orca], &BTreeMap::new(), &mut merged);
    assert_eq!(
        merged.values().next().map(|s| s.subagent_type.as_str()),
        Some("Explore")
    );
    let f = format_subagent_title;
    assert_eq!(f("Claude", None, "elkhorn", "elkhorn", false), "Claude");
    let d = disambiguate_sibling_titles(&[("claude_code", "探索", "Claude"); 2]);
    assert_eq!(d, vec!["Claude · #1", "Claude · #2"]);
    assert_eq!(
        f("Codex", Some("Track1Worker"), "e", "e", false),
        "Codex · Track1Worker"
    );
    assert_eq!(
        f("Antigravity", None, "elephantfish", "bonnethead", false),
        "Antigravity · elephantfish"
    );
    let mut orph_s = ms(
        "codex",
        "orca_session",
        "orca:codex:orph1",
        true,
        Some("missing-parent"),
        Some("orph1"),
        "Verifier",
        "walrus",
    );
    orph_s.started_at = Some(now - chrono::Duration::seconds(35));
    let bundle = build_agent_bundle(
        &AgentActivitySnapshot {
            sessions: vec![orph_s],
            observed_at: Some(now),
        },
        None,
        true,
        now,
    );
    let r0 = &bundle.island_rows[0];
    assert!(
        bundle.overview_groups.len() == 1
            && bundle.overview_groups[0].is_orphan
            && bundle.island_rows.len() == 1
            && r0.is_subagent
    );
    assert_eq!(
        (r0.subagent_kind.as_str(), r0.title.as_str()),
        ("验证", "Codex · walrus")
    );
    assert_eq!(
        (
            bundle.summary_pill_text.as_str(),
            island_summary_pill(&bundle.island_rows).0.as_str()
        ),
        ("1 个子代理活跃", "1 个子代理活跃")
    );
    let wt_map = BTreeMap::from([("wt-42".to_string(), "walrus".to_string())]);
    assert_eq!(
        resolve_orca_ws_label("", "", "wt-42", None, Some(&wt_map)),
        "walrus"
    );
    assert_eq!(
        resolve_orca_ws_label("primary", "", "wt-42", None, Some(&wt_map)),
        "primary"
    );
    Ok(())
}

#[test]
fn truth_table_11_12_13_14_card_hover_collapse_and_dual_grid_invariants() {
    // Row #11: card & hover project 1 row per group (parent OR orphan) and idle yields zero hover height bloat.
    let mut st = (*fixture_view_state(true, false)).clone();
    let orph = mk_row(AgentPhase::Running, true, Some(42), "00:42");
    let m3 = M3ViewData {
        agent_groups: vec![AgentGroupView {
            id: "orphan-g".to_string(),
            parent: orph.clone(),
            collapsed_phase: AgentPhase::Running,
            raw_status: "执行中".to_string(),
            waiting_for_subagents: false,
            subagents: vec![orph.clone()],
            is_orphan: true,
        }],
        ..M3ViewData::default()
    };
    st.agent_enabled = true;
    st.agent_show_on_card = true;
    st.agents = vec![orph];
    st.m3 = Some(Arc::new(m3));
    assert_eq!(visible_card_agent_rows(&st).len(), 1);
    assert!(card_has_agents(&st));
    assert_eq!(visible_hover_agent_rows(&st).len(), 1);
    assert!(has_visible_hover_agents(&st));

    let mut st_idle = st.clone();
    st_idle.agents[0].phase = AgentPhase::Idle;
    if let Some(m3) = st_idle.m3.as_ref() {
        let mut next = (**m3).clone();
        next.agent_groups[0].parent.phase = AgentPhase::Idle;
        next.agent_groups[0].subagents[0].phase = AgentPhase::Idle;
        next.agent_groups[0].collapsed_phase = AgentPhase::Idle;
        st_idle.m3 = Some(Arc::new(next));
    }
    assert!(!has_visible_hover_agents(&st_idle));
    let mut st_empty = st_idle.clone();
    st_empty.agents.clear();
    assert!(
        (hover_content_height_dp(&st_idle, 328.0) - hover_content_height_dp(&st_empty, 328.0))
            .abs()
            < 0.01
    );

    // Row #12: collapse keyed by stable `group_key` keeps identical titles isolated & orphan never collapses.
    let p1 = mk_row(AgentPhase::Running, false, Some(10), "00:10");
    let s1 = mk_row(AgentPhase::Running, true, Some(12), "00:12");
    let p2 = p1.clone();
    let s2 = s1.clone();
    let orph2 = mk_row(AgentPhase::Running, true, Some(20), "00:20");
    let rows = [p1, s1, p2, s2, orph2];
    let keys = vec![
        "k-a".into(),
        "k-a".into(),
        "k-b".into(),
        "k-b".into(),
        "orphan:k-o:0".into(),
    ];
    let mut collapsed = BTreeSet::new();
    collapsed.insert("k-a".to_string());
    let vis = visible_rows_with_groups_keyed(&rows, &keys, &collapsed);
    assert_eq!(
        vis.len(),
        4,
        "collapsing k-a hides only k-a's child, never k-b or orphan"
    );
    assert!(vis.last().is_some_and(|(_, _, is_orph)| *is_orph));

    // Row #13: Island 392dp 5-column fixed grid invariants.
    let ip = IslandRowCols::compute(392.0, 12.0, false);
    let is = IslandRowCols::compute(392.0, 12.0, true);
    assert_eq!(ip.status_x, is.status_x);
    assert_eq!(ip.time_x, is.time_x);
    assert_eq!(
        ip.brand_x, is.brand_x,
        "island brand icon must stay aligned across parent & sub rows"
    );
    assert!(ip.time_x - (ip.status_x + ISLAND_STATUS_W_DP) >= ELAPSED_MIN_GAP_DP);
    assert_eq!(ip.time_right_x - ip.time_x, ELAPSED_COL_W_DP);
    assert!(is.col3_x > ip.col3_x && is.rail_x.is_some());
    assert!(ip.brand_x - (ip.phase_cx + 4.25) >= 4.22);

    // Row #14: Overview 704dp regular & 380dp sub_wrap 6-column fixed grid invariants.
    for cw in [704.0_f32, 380.0_f32] {
        let op = OverviewRowCols::compute(16.0, cw, false);
        let os = OverviewRowCols::compute(16.0, cw, true);
        assert_eq!(op.status_x, os.status_x);
        assert_eq!(op.time_x, os.time_x);
        assert_eq!(op.time_right_x - op.time_x, ELAPSED_COL_W_DP);
        assert!(op.time_x - (op.status_x + OVERVIEW_STATUS_W_DP) >= ELAPSED_MIN_GAP_DP);
        assert!((os.phase_cx - (16.0 + OVERVIEW_SUB_PHASE_CX_OFF_DP)).abs() < 0.01);
        assert!(os.phase_cx - (16.0 + OVERVIEW_RAIL_END_OFF_DP) >= 4.5);
        assert!(op.phase_cx + 5.0 <= 16.0 + 41.0);
        assert!(os.title_x + 32.0 <= os.col4_right_x);
    }
    assert_eq!(
        phase_short_pill_label(AgentPhase::WaitingApproval),
        "待审批"
    );
}

#[test]
fn truth_table_01_05_timers_0x3045_0x501_and_snapshot_received_at_reset() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let renderer = SharedRenderer::new();
    let mut st = (*fixture_view_state(true, false)).clone();
    let active = mk_row(AgentPhase::Running, false, Some(5), "00:05");
    let m3 = M3ViewData {
        agent_groups: vec![AgentGroupView {
            id: "t-g".into(),
            parent: active.clone(),
            collapsed_phase: AgentPhase::Running,
            raw_status: "执行中".into(),
            waiting_for_subagents: false,
            subagents: Vec::new(),
            is_orphan: false,
        }],
        ..M3ViewData::default()
    };
    st.agents = vec![active];
    st.m3 = Some(Arc::new(m3));
    assert!(has_active_overview_agent(&st));

    // Island `reduce_motion`: 1000ms when expanded + pulsing, 0 when collapsed or inactive.
    let mut island = IslandSurface::new(200, 20, true, true)?;
    island.show(&st, &renderer)?;
    assert_eq!(island.pulse_interval_ms(), 0);
    island.set_expanded(true, &st, &renderer)?;
    assert_eq!(island.pulse_interval_ms(), 1000);
    island.set_snapshot_received_at_for_test(Instant::now() - Duration::from_secs(2400));
    island.mark_snapshot_received();
    assert!(island.snapshot_received_at_elapsed() < Duration::from_secs(2));
    island.set_expanded(false, &st, &renderer)?;
    assert_eq!(island.pulse_interval_ms(), 0);
    island.hide();

    // Island normal mode (`!reduce_motion`): 30ms pulse (R10E-1).
    let mut island_anim = IslandSurface::new(200, 20, true, false)?;
    island_anim.show(&st, &renderer)?;
    assert_eq!(island_anim.pulse_interval_ms(), 30);
    island_anim.hide();
    assert_eq!(island_anim.pulse_interval_ms(), 0);

    // MainWindow `0x3045`: armed only when visible && Overview && has_active_overview_agent.
    let mut mw = crate::main_window::MainWindowSurface::new(40, 40, None, true)?;
    mw.set_reduce_motion(false);
    assert!(!mw.agent_clock_armed());
    mw.sync_agent_clock_timer(&st);
    assert!(
        !mw.agent_clock_armed(),
        "hidden window must never arm 0x3045"
    );
    mw.open_tab_no_activate(crate::state_m3::MainTab::Overview, &st, &renderer)?;
    assert!(mw.agent_clock_armed());
    mw.switch_tab(crate::state_m3::MainTab::Tokens, &st, &renderer)?;
    assert!(!mw.agent_clock_armed(), "leaving Overview must kill 0x3045");
    mw.switch_tab(crate::state_m3::MainTab::Overview, &st, &renderer)?;
    assert!(mw.agent_clock_armed());
    let mut st_done = st.clone();
    if let Some(m3) = st_done.m3.as_ref() {
        let mut next = (**m3).clone();
        next.agent_groups[0].parent.phase = AgentPhase::Completed;
        st_done.m3 = Some(Arc::new(next));
    }
    mw.sync_agent_clock_timer(&st_done);
    assert!(!mw.agent_clock_armed(), "0 active rows must kill 0x3045");
    mw.sync_agent_clock_timer(&st);
    assert!(mw.agent_clock_armed());
    mw.hide();
    assert!(!mw.agent_clock_armed(), "hide() must kill 0x3045");
    Ok(())
}

#[test]
fn wide_overview_emits_non_generic_status_text_keeping_grid_invariant() -> Result<(), String> {
    use crate::main_window::tab_overview::{render_overview_tab_with_pulse, OverviewTabState};
    use crate::render::brand_icons::BrandIconPool;
    use crate::state::AgentPhase as P;
    let mut st = (*fixture_view_state(true, false)).clone();
    st.accounts.clear();
    (st.metered.enabled, st.agent_enabled) = (false, true);
    let r = |t: &str, p, s: &str, sub, el: &str, bs| {
        let mut x = mk_row(p, sub, bs, el);
        (x.title, x.status_text) = (t.into(), s.into());
        x
    };
    let g = |id: &str, p: AgentRowView, cp, w, o, s| AgentGroupView {
        id: id.into(),
        raw_status: p.status_text.clone(),
        parent: p,
        collapsed_phase: cp,
        waiting_for_subagents: w,
        is_orphan: o,
        subagents: s,
    };
    let mut parent = r("Claude · elk", P::Waiting, "等待子任务", false, "", None);
    parent.subagent_count = 2;
    let mut c0 = r(
        "Codex",
        P::WaitingApproval,
        "等待审批 · 命令",
        true,
        "00:48",
        Some(48),
    );
    c0.is_last_child = false;
    let c1 = r("Ag", P::Running, "执行中", true, "01:05", Some(65));
    let orph = r(
        "Codex · walrus",
        P::Running,
        "核验快照",
        true,
        "02:14",
        Some(134),
    );
    let m3 = M3ViewData {
        agent_groups: vec![
            g("g0", parent, P::WaitingApproval, true, false, vec![c0, c1]),
            g("g1", orph.clone(), P::Running, false, true, vec![orph]),
        ],
        ..M3ViewData::default()
    };
    st.m3 = Some(Arc::new(m3));
    let mut pm = tiny_skia::Pixmap::new(700, 900).ok_or("pixmap")?;
    let (mut texts, mut hits, icons) = (Vec::new(), Vec::new(), BrandIconPool::global());
    let (ox, cw, ov) = (16.0_f32, 640.0_f32, OverviewTabState::default());
    let pal = tpm_core::presentation::palette::DARK_PALETTE;
    render_overview_tab_with_pulse(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &st,
        &ov,
        icons,
        ox,
        0.0,
        cw,
        900.0,
        0.0,
        1.0,
        &pal,
        0.0,
    );
    let op = OverviewRowCols::compute(ox, cw, false);
    // D-60d: Col 4 emits zero status prose; Col 5 waiting-approval pill carries non-generic tooltip.
    for s in ["等待子任务", "等待审批 · 命令", "核验快照"] {
        assert!(
            !texts.iter().any(|t| t.text == s),
            "D-60d must omit Col 4 prose: {s}"
        );
    }
    assert!(hits.iter().any(|h| (h.x - op.status_x).abs() < 0.5
        && h.tooltip.as_deref() == Some(&["等待审批 · 命令".to_string()])));
    assert!(!texts
        .iter()
        .any(|t| t.text == "执行中" && t.x < op.status_x - 1.0));
    for p in ["等待中", "待审批", "执行中"] {
        assert!(
            texts
                .iter()
                .any(|t| t.text == p && (t.x - op.status_x).abs() < 0.5),
            "{p}"
        );
    }
    for e in [ELAPSED_PLACEHOLDER, "00:48", "01:05", "02:14"] {
        assert!(
            texts
                .iter()
                .any(|t| t.text == e && t.x >= op.time_x - 0.5 && t.x <= op.time_right_x + 0.5),
            "{e}"
        );
    }
    Ok(())
}
