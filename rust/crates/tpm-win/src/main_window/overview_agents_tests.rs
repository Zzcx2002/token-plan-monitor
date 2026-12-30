use super::*;
use crate::main_window::overview_agents_rows::parent_badge_metrics;
use crate::state::AgentRowView;
use crate::state_m3::AgentGroupView;

fn mk_row(title: &str, is_orca: bool, source: &str) -> AgentRowView {
    AgentRowView {
        title: title.into(),
        brand_id: "claude_code".into(),
        phase: AgentPhase::Running,
        status_text: "执行中".into(),
        is_subagent: false,
        is_last_child: false,
        elapsed_label: "1m".into(),
        subagent_count: 0,
        subagent_kind: String::new(),
        elapsed_base_secs: None,
        is_orca,
        is_bot: false,
        source: source.into(),
        workspace: None,
        remote_host: None,
    }
}

fn mk_group(title: &str, is_orca: bool, source: &str, subs: usize) -> AgentGroupView {
    AgentGroupView {
        id: title.into(),
        parent: mk_row(title, is_orca, source),
        subagents: vec![mk_row("sub", is_orca, source); subs],
        collapsed_phase: AgentPhase::Running,
        raw_status: String::new(),
        waiting_for_subagents: false,
        is_orphan: false,
    }
}

#[test]
fn parent_badge_col_x_shared_and_clamped_across_widths() {
    let groups = vec![
        mk_group("Claude Code · elkhorn", true, "orca_session", 2),
        mk_group("OpenCode", false, "local", 0),
        mk_group("Gemini CLI", false, "local", 0),
    ];
    let bx_wide = compute_parent_badge_col_x(&groups, 16.0, 560.0, false);
    let right_edge = 16.0 + 560.0 - 152.0;
    let max_res = groups
        .iter()
        .map(|g| parent_badge_metrics(g, false, g.subagents.len()).reserve_w)
        .fold(0.0_f32, f32::max);
    assert!(bx_wide >= 16.0 + 60.0 + 58.0);
    assert!(bx_wide + max_res <= right_edge + 0.01);

    let long_groups = vec![
        mk_group(
            "Claude Code · very-long-workspace-session-name-exceeding-budget",
            true,
            "orca_session",
            3,
        ),
        mk_group("OpenCode", false, "local", 0),
    ];
    let bx_long = compute_parent_badge_col_x(&long_groups, 16.0, 480.0, false);
    let long_res = parent_badge_metrics(&long_groups[0], false, 3).reserve_w;
    assert!(bx_long + long_res <= 16.0 + 480.0 - 152.0 + 0.01);
    let bx_wrap = compute_parent_badge_col_x(&groups, 16.0, 380.0, true);
    let wrap_res = parent_badge_metrics(&groups[0], true, 2).reserve_w;
    // AR-R6-3: Narrow parent_wrap keeps 42dp reserved on line 1 for `elapsed_txt`.
    assert!(bx_wrap + wrap_res <= 16.0 + 380.0 - 14.0 - 42.0 + 0.01);

    // D-35: Active Orca Bot row reserves `Bot` badge width so sibling `"主"` columns stay aligned.
    let mut bot_row = mk_row("Orca Bot", true, "orca_session");
    bot_row.is_bot = true;
    let bot_group = AgentGroupView {
        id: "bot".into(),
        parent: bot_row,
        subagents: Vec::new(),
        collapsed_phase: AgentPhase::Running,
        raw_status: String::new(),
        waiting_for_subagents: false,
        is_orphan: false,
    };
    let plain_res = parent_badge_metrics(&groups[1], false, 0).reserve_w;
    let bot_bm = parent_badge_metrics(&bot_group, false, 0);
    let (bot_w, bot_res) = (bot_bm.bot_w, bot_bm.reserve_w);
    assert!(bot_w > 0.0);
    assert!(bot_res > plain_res);
    let mixed = vec![bot_group, mk_group("OpenCode", false, "local", 0)];
    let bx_mixed = compute_parent_badge_col_x(&mixed, 16.0, 560.0, false);
    assert!(bx_mixed + bot_res <= 16.0 + 560.0 - 152.0 + 0.01);
}
