#![forbid(unsafe_code)]

//! Wave R12A Diff-Only snapshot scene groups (§2.4, 14 scenes across 5 groups).
//! Compiled strictly behind `#[cfg(feature = "ui-snapshot")]`. Zero real secrets.

use std::sync::Arc;

use crate::main_window::controls::HitAction;
use crate::main_window::settings::SettingsState;
use crate::main_window::snapshot_hooks::SidebarSnapshotOpts;
use crate::main_window::tab_history::HistoryTabState;
use crate::main_window::tab_overview::OverviewTabState;
use crate::main_window::tab_tokens::TokensTabState;
use crate::state::{
    AgentPhase, AgentRowView, CardPlanMode, CardStyle, PlanAccountView, ViewState, WindowQuotaView,
};
use crate::state_dashboard::{DashboardDensity, PaletteId};
use crate::state_m3::{AgentGroupView, MainTab};
use crate::surfaces::snapshot_hooks::{render_card_snapshot, render_island_snapshot};
use crate::ui_snapshot_scenes::SnapshotScene;
use crate::ui_snapshot_scenes_r11::{push_r11_main, r11_rich_state};

pub(crate) const R12A_TOOLTIP_LINES: &[&str] = &["等待审批 · Bash"];
pub(crate) const R12A_HOVER_SCROLL_Y: f32 = 304.0;
pub(crate) const R12A_HOVER_CARD_ID: &str = "r12a-volc-coding";

pub(crate) fn r12a_hover_tooltip_opts() -> SidebarSnapshotOpts {
    SidebarSnapshotOpts {
        user_collapsed: true,
        hover_action: Some(HitAction::DrillDownPlanHistory(
            R12A_HOVER_CARD_ID.to_string(),
        )),
        hover_tooltip_match: Some(R12A_TOOLTIP_LINES[0].to_string()),
        ..SidebarSnapshotOpts::default()
    }
}

#[cfg(test)]
pub(crate) fn r12a_overview_state_for_test(is_dark: bool) -> ViewState {
    let base = crate::state_fixtures::fixture_view_state(is_dark, false);
    r12a_state(&base, is_dark, PaletteId::Blue)
}

/// Distribute `m3_models` evenly across 24 hourly buckets so Today KPIs equal table totals exactly.
pub(crate) fn populate_reconciled_today_hourly(
    dash: &mut crate::state_dashboard::DashboardViewData,
    m3_models: &[crate::state_m3::TokenModelRow],
    n_models: usize,
) {
    use crate::state_dashboard::{HourlyModelSourceCell, HourlyPointView};
    use crate::state_m3::TokenDims;
    use rust_decimal::Decimal;
    let src_idx_of = |src: &str| -> u8 {
        dash.source_dict
            .iter()
            .position(|s| s.source_id == src)
            .unwrap_or(0) as u8
    };
    let costs_c: [i128; 4] = [842, 491, 337, 194];
    let (mut t_dims, mut t_req, mut t_cost_c, mut t_sav_f) =
        (TokenDims::default(), 0u64, 0i128, 0.0_f64);
    for slot in &mut dash.today_hourly {
        *slot = HourlyPointView::default();
    }
    for (mi, m) in m3_models.iter().take(n_models).enumerate() {
        let mc = costs_c.get(mi).copied().unwrap_or(100) as f64 / 100.0;
        let ms = mc * 0.24;
        let ws: [f64; 24] = std::array::from_fn(|h| 0.55 + ((h * 7 + mi * 3) % 9) as f64 * 0.14);
        let wsum: f64 = ws.iter().sum();
        let (mut ai, mut acr, mut ao, mut ar, mut arq, mut ac, mut asv) =
            (0u64, 0u64, 0u64, 0u64, 0u64, 0.0, 0.0);
        for h in 0..24usize {
            let last = h == 23;
            let frac = ws[h] / wsum;
            let part = |tot: u64, acc: &mut u64| {
                let v = if last {
                    tot.saturating_sub(*acc)
                } else {
                    (tot as f64 * frac) as u64
                };
                *acc = acc.saturating_add(v);
                v
            };
            let dims = TokenDims {
                input: part(m.dims.input, &mut ai),
                cache_read: part(m.dims.cache_read, &mut acr),
                cache_write: 0,
                pure_output: part(m.dims.pure_output, &mut ao),
                reasoning: part(m.dims.reasoning, &mut ar),
            };
            let req = part(m.requests, &mut arq);
            let ch = if last { (mc - ac).max(0.0) } else { mc * frac };
            let sh = if last { (ms - asv).max(0.0) } else { ms * frac };
            ac += ch;
            asv += sh;
            let th = &mut dash.today_hourly[h];
            th.dims.input += dims.input;
            th.dims.cache_read += dims.cache_read;
            th.dims.pure_output += dims.pure_output;
            th.dims.reasoning += dims.reasoning;
            th.requests += req;
            th.cost += format!("{ch:.4}").parse::<Decimal>().unwrap_or_default();
            th.cache_saved += format!("{sh:.4}").parse::<Decimal>().unwrap_or_default();
            dash.hourly_cells.push(HourlyModelSourceCell {
                hour: h as u8,
                source_idx: src_idx_of(&m.source_id),
                model_idx: mi as u16,
                requests: req as u32,
                dims,
                cost_f64: ch,
                cache_saved_f64: sh,
            });
        }
        t_dims.input += m.dims.input;
        t_dims.cache_read += m.dims.cache_read;
        t_dims.pure_output += m.dims.pure_output;
        t_dims.reasoning += m.dims.reasoning;
        t_req += m.requests;
        t_cost_c += costs_c.get(mi).copied().unwrap_or(100);
        t_sav_f += ms;
    }
    dash.windows[0].dims = t_dims;
    dash.windows[0].total_tokens = t_dims.total();
    dash.windows[0].requests = t_req;
    dash.windows[0].cost = Decimal::from_i128_with_scale(t_cost_c, 2);
    dash.windows[0].cache_saved_cost = format!("{t_sav_f:.2}")
        .parse::<Decimal>()
        .unwrap_or_default();
    dash.windows[0].cache_hit_rate_pct = t_dims.cache_hit_rate() as f32;
    dash.windows[0].active_models = n_models as u16;
    dash.windows[0].active_sources = dash.source_dict.len().clamp(1, 16) as u16;
}

fn r12a_win(
    label: &str,
    used_percent: f64,
    reset: &str,
    quota: f64,
    rate: f64,
    eta_s: u64,
    tp: f64,
) -> WindowQuotaView {
    let tone = if used_percent >= 85.0 {
        "error"
    } else if used_percent >= 70.0 {
        "warning"
    } else {
        "normal"
    };
    WindowQuotaView {
        label: label.to_string(),
        used_percent,
        tone: tone.to_string(),
        risk: String::new(),
        threshold_percent: 20.0,
        reset_label: reset.to_string(),
        quota: Some(quota),
        used: Some(quota * used_percent / 100.0),
        burn_rate_pct_per_hour: Some(rate),
        eta_seconds: Some(eta_s),
        time_progress: Some(tp),
    }
}

fn r12a_accounts() -> Vec<PlanAccountView> {
    vec![
        PlanAccountView {
            id: "r12a-agy".to_string(),
            name: "Antigravity".to_string(),
            brand_id: "antigravity".to_string(),
            tone: "normal".to_string(),
            plan_tier: Some("Max".to_string()),
            plan_tier_source: Some("parsed".to_string()),
            windows: vec![
                r12a_win("5h", 28.0, "2h 15m", 1000.0, 6.2, 41_400, 0.55),
                r12a_win("周", 46.0, "3d 4h", 5000.0, 1.4, 138_000, 0.54),
            ],
            updated_hint: Some("上次更新 12-30 16:40".to_string()),
            ..Default::default()
        },
        PlanAccountView {
            id: "r12a-bailian".to_string(),
            name: "阿里云百炼".to_string(),
            brand_id: "bailian".to_string(),
            tone: "normal".to_string(),
            plan_tier: Some("Pro".to_string()),
            plan_tier_source: Some("parsed".to_string()),
            windows: vec![
                r12a_win("5h", 42.0, "1h 50m", 600.0, 9.4, 22_000, 0.63),
                r12a_win("月", 35.0, "11d 6h", 12000.0, 0.4, 480_000, 0.62),
            ],
            updated_hint: Some("上次更新 12-30 16:40".to_string()),
            ..Default::default()
        },
        PlanAccountView {
            id: "r12a-mimo".to_string(),
            name: "小米 MiMo".to_string(),
            brand_id: "xiaomi_mimo".to_string(),
            tone: "error".to_string(),
            plan_tier: Some("Lite".to_string()),
            plan_tier_source: Some("parsed".to_string()),
            windows: vec![r12a_win("5h", 88.0, "38m", 300.0, 18.5, 2_300, 0.87)],
            updated_hint: Some("上次更新 12-30 16:39".to_string()),
            ..Default::default()
        },
        PlanAccountView {
            id: "r12a-volc-coding".to_string(),
            name: "火山方舟 Coding Plan".to_string(),
            brand_id: "volcengine".to_string(),
            tone: "normal".to_string(),
            plan_tier: None,
            plan_tier_source: None,
            windows: vec![
                r12a_win("5h", 54.0, "2h 40m", 800.0, 8.1, 20_400, 0.47),
                r12a_win("周", 38.0, "4d 1h", 4000.0, 0.9, 240_000, 0.42),
            ],
            updated_hint: Some("上次更新 12-30 16:38".to_string()),
            ..Default::default()
        },
    ]
}

#[allow(clippy::too_many_arguments)]
fn ag_row(
    brand_id: &str,
    title: &str,
    phase: AgentPhase,
    status_text: &str,
    is_sub: bool,
    kind: &str,
    base_secs: Option<u64>,
    is_last: bool,
) -> AgentRowView {
    let elapsed_label = match base_secs {
        Some(s) if phase.is_pulsing() => {
            tpm_core::presentation::agent_labels::format_agent_elapsed_display(s)
        }
        _ => String::new(),
    };
    AgentRowView {
        title: title.to_string(),
        brand_id: brand_id.to_string(),
        phase,
        status_text: status_text.to_string(),
        is_subagent: is_sub,
        is_last_child: is_last,
        elapsed_label,
        subagent_count: 0,
        subagent_kind: kind.to_string(),
        elapsed_base_secs: base_secs,
        is_orca: false,
        is_bot: false,
        source: "hook".to_string(),
        workspace: None,
        remote_host: None,
    }
}

fn r12a_agent_groups() -> (Vec<AgentGroupView>, Vec<AgentRowView>) {
    let mut p1 = ag_row(
        "antigravity",
        "Antigravity · grampus",
        AgentPhase::Running,
        "思考中",
        false,
        "",
        Some(128),
        false,
    );
    p1.subagent_count = 2;
    let c1 = ag_row(
        "codex",
        "Codex",
        AgentPhase::WaitingApproval,
        "等待审批 · Bash",
        true,
        "命令",
        Some(42),
        false,
    );
    let c2 = ag_row(
        "claude_code",
        "Claude Code",
        AgentPhase::Completed,
        "已完成",
        true,
        "审查",
        None,
        true,
    );
    let p2 = ag_row(
        "claude_code",
        "Claude Code",
        AgentPhase::Waiting,
        "等待子任务",
        false,
        "",
        None,
        false,
    );
    let p3 = ag_row(
        "custom:mybot",
        "MyCustomBot · staging",
        AgentPhase::Error,
        "异常",
        false,
        "",
        None,
        true,
    );
    let groups = vec![
        AgentGroupView {
            id: "r12a-g1".to_string(),
            parent: p1.clone(),
            subagents: vec![c1.clone(), c2.clone()],
            collapsed_phase: AgentPhase::WaitingApproval,
            raw_status: "等待审批 · Bash".to_string(),
            waiting_for_subagents: false,
            is_orphan: false,
        },
        AgentGroupView {
            id: "r12a-g2".to_string(),
            parent: p2.clone(),
            subagents: Vec::new(),
            collapsed_phase: AgentPhase::Waiting,
            raw_status: "等待子任务".to_string(),
            waiting_for_subagents: true,
            is_orphan: false,
        },
        AgentGroupView {
            id: "r12a-g3".to_string(),
            parent: p3.clone(),
            subagents: Vec::new(),
            collapsed_phase: AgentPhase::Error,
            raw_status: "异常".to_string(),
            waiting_for_subagents: false,
            is_orphan: false,
        },
    ];
    let island_rows = vec![p1, c1, c2, p2, p3];
    (groups, island_rows)
}

fn r12a_state(base: &ViewState, is_dark: bool, palette: PaletteId) -> ViewState {
    let mut st = r11_rich_state(base, is_dark, palette, DashboardDensity::Bento);
    st.accounts = r12a_accounts();
    let (groups, rows) = r12a_agent_groups();
    st.agents = rows;
    st.agent_enabled = true;
    st.agent_show_island = true;
    st.agent_show_on_card = true;
    st.agent_overflow = 0;
    if let Some(m3) = st.m3.as_mut() {
        let m = Arc::make_mut(m3);
        m.agent_groups = groups;
        m.island_group_keys = vec![
            "r12a-g1".to_string(),
            "r12a-g1".to_string(),
            "r12a-g1".to_string(),
            "r12a-g2".to_string(),
            "r12a-g3".to_string(),
        ];
        m.dashboard
            .populate_hero_runtime(&st.accounts, &m.agent_groups, &st.agents);
    }
    st
}

fn r12a_rail() -> SidebarSnapshotOpts {
    SidebarSnapshotOpts {
        user_collapsed: true,
        ..SidebarSnapshotOpts::default()
    }
}

fn r12a_ov() -> OverviewTabState {
    OverviewTabState {
        overview_mode: 1,
        ..OverviewTabState::default()
    }
}

fn r12a_prefs() -> SettingsState {
    SettingsState {
        prefers_reduced_motion: true,
        ..SettingsState::default()
    }
}

pub(crate) fn push_r12a_scenes(
    out: &mut Vec<SnapshotScene>,
    dark_base: ViewState,
    light_base: ViewState,
) {
    // Group 1: Overview Bento (920x640 L/D) & Ultrawide 3-col (1440x800 D).
    for (is_dark, base) in [(false, light_base.clone()), (true, dark_base.clone())] {
        push_r11_main(
            out,
            "overview_r12a_bento",
            is_dark,
            r12a_state(&base, is_dark, PaletteId::Blue),
            MainTab::Overview,
            920.0,
            640.0,
            0.0,
            r12a_rail(),
            r12a_ov(),
            TokensTabState::default(),
            HistoryTabState::default(),
            r12a_prefs(),
        );
    }
    push_r11_main(
        out,
        "overview_r12a_ultrawide_1440",
        true,
        r12a_state(&dark_base, true, PaletteId::Blue),
        MainTab::Overview,
        1440.0,
        800.0,
        0.0,
        SidebarSnapshotOpts::default(),
        r12a_ov(),
        TokensTabState::default(),
        HistoryTabState::default(),
        r12a_prefs(),
    );

    // Group 2: Tokens Bento wide 1280 L/D (9-col table + expanded heatmap) & narrow 700 D (6-col).
    for (is_dark, base) in [(false, light_base.clone()), (true, dark_base.clone())] {
        let ts_wide = TokensTabState {
            heatmap_expanded: true,
            ..TokensTabState::default()
        };
        push_r11_main(
            out,
            "tokens_r12a_bento_wide_1280",
            is_dark,
            r12a_state(&base, is_dark, PaletteId::Blue),
            MainTab::Tokens,
            1280.0,
            860.0,
            0.0,
            SidebarSnapshotOpts::default(),
            OverviewTabState::default(),
            ts_wide,
            HistoryTabState::default(),
            r12a_prefs(),
        );
    }
    push_r11_main(
        out,
        "tokens_r12a_narrow_700",
        true,
        r12a_state(&dark_base, true, PaletteId::Blue),
        MainTab::Tokens,
        700.0,
        1140.0,
        0.0,
        r12a_rail(),
        OverviewTabState::default(),
        TokensTabState::default(),
        HistoryTabState::default(),
        r12a_prefs(),
    );

    // Group 3: Palettes Indigo/Teal Light & HC AAA Light/Dark.
    for (variant, is_dark, base, pid, scroll_y) in [
        (
            "palette_r12a_indigo",
            false,
            light_base.clone(),
            PaletteId::Indigo,
            0.0,
        ),
        (
            "palette_r12a_teal",
            false,
            light_base.clone(),
            PaletteId::Teal,
            0.0,
        ),
        ("palette_r12a_hc", false, light_base, PaletteId::Hc, 240.0),
        (
            "palette_r12a_hc",
            true,
            dark_base.clone(),
            PaletteId::Hc,
            240.0,
        ),
    ] {
        push_r11_main(
            out,
            variant,
            is_dark,
            r12a_state(&base, is_dark, pid),
            MainTab::Overview,
            920.0,
            640.0,
            scroll_y,
            r12a_rail(),
            r12a_ov(),
            TokensTabState::default(),
            HistoryTabState::default(),
            r12a_prefs(),
        );
    }

    // Group 4: Dynamic Island bare collapsed L1 & stripped expanded L2.
    let isl_bare_base = dark_base.clone();
    out.push(SnapshotScene {
        id: "island/island_r12a_collapsed_bare/dark/100pct".to_string(),
        surface: "island",
        variant: "island_r12a_collapsed_bare",
        theme: "dark",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let mut st = r12a_state(&isl_bare_base, true, PaletteId::Blue);
            st.agents = vec![ag_row(
                "claude_code",
                "Claude",
                AgentPhase::Running,
                "执行中",
                false,
                "",
                Some(65),
                true,
            )];
            render_island_snapshot(&st, renderer, false, false, false, 100)
        }),
    });
    let isl_exp_base = dark_base.clone();
    out.push(SnapshotScene {
        id: "island/island_r12a_expanded_stripped/dark/100pct".to_string(),
        surface: "island",
        variant: "island_r12a_expanded_stripped",
        theme: "dark",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let st = r12a_state(&isl_exp_base, true, PaletteId::Blue);
            render_island_snapshot(&st, renderer, true, true, false, 100)
        }),
    });

    // Group 5: Desktop Card tier + W-C_B chips & MainWindow Col 5 Pass-2 Hover Tooltip.
    let card_base = dark_base.clone();
    out.push(SnapshotScene {
        id: "card/card_r12a_tier_and_wc/dark/100pct".to_string(),
        surface: "card",
        variant: "card_r12a_tier_and_wc",
        theme: "dark",
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let mut st = r12a_state(&card_base, true, PaletteId::Blue);
            st.card_style = CardStyle::Bar;
            st.card_plan_mode = CardPlanMode::Stacked;
            let frame = render_card_snapshot(&st, renderer, 384.0, 228.0, 100)?;
            Ok((384.0, 228.0, frame))
        }),
    });
    push_r11_main(
        out,
        "overview_r12a_hover_tooltip",
        true,
        r12a_state(&dark_base, true, PaletteId::Blue),
        MainTab::Overview,
        920.0,
        640.0,
        R12A_HOVER_SCROLL_Y,
        r12a_hover_tooltip_opts(),
        r12a_ov(),
        TokensTabState::default(),
        HistoryTabState::default(),
        r12a_prefs(),
    );
}
