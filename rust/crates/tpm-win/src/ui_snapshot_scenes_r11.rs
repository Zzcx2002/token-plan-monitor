#![forbid(unsafe_code)]

//! Wave R11 Lane 2 snapshot scenes (19 of 30): Bento Overview / Classic / narrow 640,
//! cross-filter Tokens with Pass-2 tooltip, expanded heatmap with Pass-2 tooltip,
//! 5 non-default palettes L/D, and Dynamic Island palette isolation (`#14161B`).

use std::sync::Arc;

use chrono::Datelike;
use rust_decimal::Decimal;

use crate::main_window::controls::format_tokens_compact;
use crate::main_window::settings::SettingsState;
use crate::main_window::snapshot_hooks::{
    render_main_window_snapshot_with_opts, MainSnapshotParams, SidebarSnapshotOpts,
};
use crate::main_window::tab_history::HistoryTabState;
use crate::main_window::tab_overview::OverviewTabState;
use crate::main_window::tab_tokens::TokensTabState;
use crate::state::{PlanAccountView, ViewState};
use crate::state_dashboard::{
    DailyModelSourceCell, DashboardDensity, DashboardUiPrefs, DashboardViewData, HeatmapDayCell,
    HourlyModelSourceCell, HourlyPointView, MiniSparkline, ModelDictEntry, PaletteId,
    SourceDictEntry,
};
use crate::state_m3::{MainTab, TokenDims};
use crate::surfaces::snapshot_hooks::render_island_snapshot;
use crate::ui_snapshot_scenes::SnapshotScene;
use crate::ui_snapshot_scenes_r11_hresize::{heatmap_entry_at, r11_accounts, r11_heatmap_anchor};

pub(crate) fn heatmap_hover_tooltip(shown: usize, idx: usize) -> (f32, Vec<String>, f32, f32) {
    let (date, _, total, cost) = heatmap_entry_at(idx);
    let date_lbl = format!("{:04}-{:02}-{:02}", date.year(), date.month(), date.day());
    let lines = vec![
        date_lbl,
        format!("Token {} · 花费 ¥{:.2}", format_tokens_compact(total), cost),
    ];
    let scroll_y = 90.0 + 27.0 * shown as f32;
    let header_bottom = 662.0 + 27.0 * shown as f32 - scroll_y;
    (scroll_y, lines, 93.0, header_bottom + 158.0)
}

fn dims_of(input: u64, cache_read: u64, out_part: u64) -> TokenDims {
    TokenDims {
        input,
        cache_read,
        cache_write: 0,
        pure_output: out_part * 3 / 4,
        reasoning: out_part / 4,
    }
}

#[allow(clippy::needless_range_loop)]
fn build_r11_dashboard(
    m3_models: &[crate::state_m3::TokenModelRow],
    accounts: &[PlanAccountView],
    agent_groups: &[crate::state_m3::AgentGroupView],
    agents: &[crate::state::AgentRowView],
    density: DashboardDensity,
    palette: PaletteId,
) -> DashboardViewData {
    let mut dash = DashboardViewData {
        ui_prefs: DashboardUiPrefs { density, palette },
        ..Default::default()
    };

    for m in m3_models.iter().take(16) {
        dash.model_dict.push(ModelDictEntry {
            model_key: m.model_key.clone(),
            display_name: m.display_name.clone(),
            brand_id: m.brand_id.clone(),
        });
        if !dash.source_dict.iter().any(|s| s.source_id == m.source_id)
            && dash.source_dict.len() < 16
        {
            dash.source_dict.push(SourceDictEntry {
                source_id: m.source_id.clone(),
                label: m.source_label.clone(),
            });
        }
    }
    let src_idx_of = |src: &str| -> u8 {
        dash.source_dict
            .iter()
            .position(|s| s.source_id == src)
            .unwrap_or(0) as u8
    };
    let n_models = dash.model_dict.len().clamp(1, 4);

    let tok_totals = [4_820_000u64, 31_500_000, 128_400_000, 342_900_000];
    let costs = [(1864, 2), (12130, 2), (49280, 2), (131050, 2)];
    let saved = [(420, 2), (2810, 2), (11540, 2), (30260, 2)];
    let hit_rates = [64.2, 61.8, 59.4, 57.1];
    let deltas = [
        (12.4, 8.6, 2.3, 1.8),
        (9.1, 6.2, -0.8, 1.2),
        (18.5, 14.0, 3.4, 3.0),
        (11.2, 9.4, 1.5, 0.8),
    ];
    for (i, w) in dash.windows.iter_mut().enumerate() {
        let in_part = tok_totals[i] * 28 / 100;
        let cr_part = tok_totals[i] * 56 / 100;
        let out_part = tok_totals[i].saturating_sub(in_part + cr_part);
        w.dims = dims_of(in_part, cr_part, out_part);
        w.total_tokens = tok_totals[i];
        w.requests = 118 + i as u64 * 610;
        w.cost = Decimal::from_i128_with_scale(costs[i].0, costs[i].1);
        w.cache_saved_cost = Decimal::from_i128_with_scale(saved[i].0, saved[i].1);
        w.cache_hit_rate_pct = hit_rates[i];
        w.active_models = 4 + i as u16 * 2;
        w.active_sources = dash.source_dict.len().clamp(1, 4) as u16;
        w.tokens_delta_pct = Some(deltas[i].0);
        w.cost_delta_pct = Some(deltas[i].1);
        w.cache_hit_delta_pct = Some(deltas[i].2);
        w.active_models_delta_pct = Some(deltas[i].3);
        w.daily_avg_cost = Decimal::from_i128_with_scale(1640 - i as i128 * 80, 2);
        let series: Vec<f64> = (0..24)
            .map(|h| ((h * 7 + i * 5) % 13) as f64 * 0.08 + 0.25 + (h as f64 / 40.0))
            .collect();
        let sc: Vec<f64> = series.iter().map(|v| v * 0.73 + 0.2).collect();
        let sh: Vec<f64> = series.iter().map(|v| 1.3 - v * 0.45).collect();
        w.spark_tokens = MiniSparkline::from_raw(&series);
        w.spark_cost = MiniSparkline::from_raw(&sc);
        w.spark_cache_hit = MiniSparkline::from_raw(&sh);
        w.spark_activity = MiniSparkline::from_raw(&series);
    }

    for h in 0..24usize {
        let s = 0.35 + ((h * 5) % 11) as f64 * 0.11 + (h as f64 / 30.0);
        let base_in = (18_000.0 * s) as u64;
        let base_cr = (62_000.0 * s) as u64;
        let base_out = (9_000.0 * s) as u64;
        let dims = dims_of(base_in, base_cr, base_out);
        dash.today_hourly[h] = HourlyPointView {
            dims,
            cost: Decimal::from_i128_with_scale((45 + h as i128 * 6) * 10, 3),
            cache_saved: Decimal::from_i128_with_scale((12 + h as i128 * 2) * 10, 3),
            requests: 3 + (h % 5) as u64,
        };
    }

    for h in 0..24usize {
        for mi in 0..n_models {
            let m = &m3_models[mi];
            let w = 0.55 + ((h * 7 + mi * 3) % 9) as f64 * 0.14;
            let f = |v: u64| (v as f64 / 22.0 * w) as u64;
            let dims = dims_of(f(m.dims.input), f(m.dims.cache_read), f(m.dims.pure_output));
            let cost = m.dims.total() as f64 * 3.4e-6 * w;
            dash.hourly_cells.push(HourlyModelSourceCell {
                hour: h as u8,
                source_idx: src_idx_of(&m.source_id),
                model_idx: mi as u16,
                requests: 2 + ((h + mi) % 4) as u32,
                dims,
                cost_f64: cost,
                cache_saved_f64: cost * 0.24,
            });
        }
    }
    for off in 0..30usize {
        for mi in 0..n_models {
            let m = &m3_models[mi];
            let w = 0.6 + ((off * 5 + mi * 2) % 7) as f64 * 0.12;
            let f = |v: u64| (v as f64 * 0.8 * w) as u64;
            let dims = dims_of(f(m.dims.input), f(m.dims.cache_read), f(m.dims.pure_output));
            let cost = m.dims.total() as f64 * 9.0e-6 * w;
            dash.daily_cells.push(DailyModelSourceCell {
                day_offset: off as u8,
                source_idx: src_idx_of(&m.source_id),
                model_idx: mi as u16,
                requests: 20 + ((off + mi) % 12) as u32,
                dims,
                cost_f64: cost,
                cache_saved_f64: cost * 0.24,
            });
        }
    }

    dash.hero.effective_daily_budget = Some(Decimal::from_i128_with_scale(50, 0));
    dash.hero.today_cost = Decimal::from_i128_with_scale(1864, 2);
    dash.hero.today_cache_saved = Decimal::from_i128_with_scale(420, 2);
    dash.populate_hero_runtime(accounts, agent_groups, agents);

    for idx in 0..84usize {
        let (date, tier, total_tokens, cost_f64) = heatmap_entry_at(idx);
        dash.heatmap[idx] = HeatmapDayCell {
            ymd: (date.year(), date.month(), date.day()),
            total_tokens,
            cost_f64,
            requests: total_tokens / 95_000,
            tier,
        };
    }
    let ed = r11_heatmap_anchor() - chrono::Duration::days(19);
    dash.earliest_day = Some((ed.year(), ed.month(), ed.day()));
    dash
}

pub(crate) fn r11_rich_state(
    base: &ViewState,
    is_dark: bool,
    palette: PaletteId,
    density: DashboardDensity,
) -> ViewState {
    let mut st = base.clone();
    st.theme_pref = if is_dark { "dark" } else { "light" }.to_string();
    st.accounts = r11_accounts();
    st.updated_label = "12-30 14:32".to_string();
    let mut m3 = st
        .m3
        .as_ref()
        .map(|a| (**a).clone())
        .unwrap_or_else(|| (*crate::state_m3_fixture::fixture_m3_view_data()).clone());
    let dash = build_r11_dashboard(
        &m3.token_stats.models,
        &st.accounts,
        &m3.agent_groups,
        &st.agents,
        density,
        palette,
    );
    m3.dashboard = dash;
    st.m3 = Some(Arc::new(m3));
    st
}

pub(crate) const CROSSFILTER_MODEL_KEY: &str = "deepseek-v4-pro";

pub(crate) fn r11_island_isolation_state(base: &ViewState, pid: PaletteId) -> ViewState {
    let mut st = crate::ui_snapshot_scenes_r10e::build_r10e_state(base, true, false);
    if let Some(m3) = st.m3.as_mut() {
        Arc::make_mut(m3).dashboard.ui_prefs.palette = pid;
    }
    st
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn push_r11_main(
    out: &mut Vec<SnapshotScene>,
    variant: &'static str,
    is_dark: bool,
    base: ViewState,
    tab: MainTab,
    w_dp: f64,
    h_dp: f64,
    scroll_y: f32,
    opts: SidebarSnapshotOpts,
    ov: OverviewTabState,
    ts: TokensTabState,
    mut ht: HistoryTabState,
    se: SettingsState,
) {
    let theme = if is_dark { "dark" } else { "light" };
    let id = format!("main/{variant}/{theme}/100pct");
    out.push(SnapshotScene {
        id,
        surface: "main",
        variant,
        theme,
        dpi_pct: 100,
        render: Box::new(move |renderer| {
            let frame = render_main_window_snapshot_with_opts(
                MainSnapshotParams {
                    state: &base,
                    tab,
                    w_dp,
                    h_dp,
                    dpi_pct: 100,
                    scroll_y,
                    overview: &ov,
                    tokens: &ts,
                    history: &mut ht,
                    settings: &se,
                },
                opts,
                renderer,
            )?;
            Ok((w_dp, h_dp, frame))
        }),
    });
}

fn rail_opts() -> SidebarSnapshotOpts {
    SidebarSnapshotOpts {
        user_collapsed: true,
        ..SidebarSnapshotOpts::default()
    }
}

fn plan_overview() -> OverviewTabState {
    OverviewTabState {
        overview_mode: 1,
        ..OverviewTabState::default()
    }
}

fn pref_settings(subtab: usize) -> SettingsState {
    SettingsState {
        active_subtab: subtab,
        prefers_reduced_motion: true,
        ..SettingsState::default()
    }
}

pub(crate) fn crossfilter_tab_state(hx: f32) -> TokensTabState {
    TokensTabState {
        model_filter: Some(CROSSFILTER_MODEL_KEY.to_string()),
        hover_x_dp: Some(hx),
        ..TokensTabState::default()
    }
}

pub(crate) fn crossfilter_tooltip_spec(
    base: &crate::state::ViewState,
    is_dark: bool,
) -> (Vec<String>, f32, f32) {
    use crate::main_window::bento_tokens_trend::{
        build_trend_buckets, trend_hover_bucket_index, trend_plot_geom,
    };
    let st = r11_rich_state(base, is_dark, PaletteId::Blue, DashboardDensity::Bento);
    let (lw, _) = crate::main_window::bento_tokens::split_62_38(832.0);
    let origin_x = 72.0_f32;
    let (plot_x, plot_w) = trend_plot_geom(origin_x, lw);
    let hx = plot_x + plot_w * 0.45;
    let ts = crossfilter_tab_state(hx);
    let default_dash = DashboardViewData::default();
    let dash = st
        .m3
        .as_ref()
        .map(|m| &m.dashboard)
        .unwrap_or(&default_dash);
    let default_stats = crate::state_m3::TokenStatsViewData::default();
    let stats = st
        .m3
        .as_ref()
        .map(|m| &m.token_stats)
        .unwrap_or(&default_stats);
    let buckets = build_trend_buckets(dash, &ts, stats);
    let lines =
        match trend_hover_bucket_index(hx, plot_x, plot_w, buckets.len()).map(|bi| &buckets[bi]) {
            Some(b) => vec![
                format!("{} 用量明细", b.label),
                format!("Token 合计 {}", format_tokens_compact(b.total())),
                format!(
                    "输入 {} · 输出 {} · 缓存读 {}",
                    format_tokens_compact(b.input),
                    format_tokens_compact(b.output),
                    format_tokens_compact(b.cache_read)
                ),
            ],
            None => vec!["用量明细".to_string(), "Token 合计 —".to_string()],
        };
    (lines, hx, 468.0)
}

pub(crate) fn push_r11_scenes(
    out: &mut Vec<SnapshotScene>,
    dark_base: ViewState,
    light_base: ViewState,
) {
    // 1-2: Overview Bento (`920x640` L/D, rail `cw=832dp`: Hero dual cards + 2-col plan cards + both R10C pills + Agent tree).
    for (is_dark, base) in [(false, light_base.clone()), (true, dark_base.clone())] {
        let mut st = r11_rich_state(&base, is_dark, PaletteId::Blue, DashboardDensity::Bento);
        let all_acc = r11_accounts();
        st.accounts = vec![all_acc[1].clone(), all_acc[2].clone()];
        if let Some(m3) = st.m3.as_mut() {
            let m3_mut = Arc::make_mut(m3);
            m3_mut
                .dashboard
                .populate_hero_runtime(&st.accounts, &m3_mut.agent_groups, &st.agents);
        }
        push_r11_main(
            out,
            "overview_r11_bento",
            is_dark,
            st,
            MainTab::Overview,
            920.0,
            640.0,
            0.0,
            rail_opts(),
            plan_overview(),
            TokensTabState::default(),
            HistoryTabState::default(),
            pref_settings(0),
        );
    }

    // 3: Narrow 640 (`640x640` D, auto rail `cw=552dp < 700` -> effective Classic, persisted Bento intact).
    let st_narrow = r11_rich_state(&dark_base, true, PaletteId::Blue, DashboardDensity::Bento);
    push_r11_main(
        out,
        "overview_r11_bento_narrow_640",
        true,
        st_narrow,
        MainTab::Overview,
        640.0,
        640.0,
        0.0,
        SidebarSnapshotOpts::default(),
        OverviewTabState::default(),
        TokensTabState::default(),
        HistoryTabState::default(),
        pref_settings(0),
    );

    // 4: Classic Overview (`920x640` L, explicit Classic density on rail `cw=832dp`).
    let st_classic = r11_rich_state(
        &light_base,
        false,
        PaletteId::Blue,
        DashboardDensity::Classic,
    );
    push_r11_main(
        out,
        "overview_r11_classic",
        false,
        st_classic,
        MainTab::Overview,
        920.0,
        640.0,
        0.0,
        rail_opts(),
        OverviewTabState::default(),
        TokensTabState::default(),
        HistoryTabState::default(),
        pref_settings(0),
    );

    // 5-6: Tokens Bento cross-filter (`920x640` L/D) with crosshair + Pass-2 opaque tooltip + clear pill.
    for (is_dark, base) in [(false, light_base.clone()), (true, dark_base.clone())] {
        let mut st = r11_rich_state(&base, is_dark, PaletteId::Blue, DashboardDensity::Bento);
        if let Some(m3) = st.m3.as_mut() {
            for w in &mut Arc::make_mut(m3).dashboard.windows {
                w.tokens_delta_pct = None;
                w.cost_delta_pct = None;
                w.cache_hit_delta_pct = None;
                w.active_models_delta_pct = None;
            }
        }
        let (tip_lines, hx, hy) = crossfilter_tooltip_spec(&base, is_dark);
        let ts = crossfilter_tab_state(hx);
        push_r11_main(
            out,
            "tokens_r11_bento_crossfilter",
            is_dark,
            st,
            MainTab::Tokens,
            920.0,
            640.0,
            0.0,
            SidebarSnapshotOpts {
                user_collapsed: true,
                hover_tooltip: Some((tip_lines, hx, hy)),
                ..SidebarSnapshotOpts::default()
            },
            OverviewTabState::default(),
            ts,
            HistoryTabState::default(),
            pref_settings(0),
        );
    }

    // 7: Expanded heatmap (`920x760` D) with `BeforeCollection` empty cells + Pass-2 opaque tooltip.
    let st_hm = r11_rich_state(&dark_base, true, PaletteId::Teal, DashboardDensity::Bento);
    let ts_hm = TokensTabState {
        heatmap_expanded: true,
        ..TokensTabState::default()
    };
    let shown = st_hm
        .m3
        .as_ref()
        .map(|m| {
            ts_hm
                .filtered_models_for_stats(&m.token_stats)
                .len()
                .min(12)
        })
        .unwrap_or(0);
    let (hm_scroll, hm_tip, hmx, hmy) = heatmap_hover_tooltip(shown, 73);
    push_r11_main(
        out,
        "tokens_r11_heatmap_expanded",
        true,
        st_hm,
        MainTab::Tokens,
        920.0,
        760.0,
        hm_scroll,
        SidebarSnapshotOpts {
            user_collapsed: true,
            hover_tooltip: Some((hm_tip, hmx, hmy)),
            ..SidebarSnapshotOpts::default()
        },
        OverviewTabState::default(),
        ts_hm,
        HistoryTabState::default(),
        pref_settings(0),
    );

    // 8-17: Five non-default palettes L/D (`920x640`, Overview Bento).
    for (slug, pid) in [
        ("graphite", PaletteId::Graphite),
        ("indigo", PaletteId::Indigo),
        ("teal", PaletteId::Teal),
        ("warm", PaletteId::Warm),
        ("hc", PaletteId::Hc),
    ] {
        let variant: &'static str = match slug {
            "graphite" => "palette_r11_graphite",
            "indigo" => "palette_r11_indigo",
            "teal" => "palette_r11_teal",
            "warm" => "palette_r11_warm",
            _ => "palette_r11_hc",
        };
        for (is_dark, base) in [(false, light_base.clone()), (true, dark_base.clone())] {
            let st = r11_rich_state(&base, is_dark, pid, DashboardDensity::Bento);
            push_r11_main(
                out,
                variant,
                is_dark,
                st,
                MainTab::Overview,
                920.0,
                640.0,
                0.0,
                rail_opts(),
                plan_overview(),
                TokensTabState::default(),
                HistoryTabState::default(),
                pref_settings(0),
            );
        }
    }

    // 18-19: Dynamic Island palette isolation (`#14161B`) under `warm` and `hc` (`416x364` D).
    for (variant, pid) in [
        ("island_r11_palette_isolation_warm", PaletteId::Warm),
        ("island_r11_palette_isolation_hc", PaletteId::Hc),
    ] {
        let base_st = dark_base.clone();
        out.push(SnapshotScene {
            id: format!("island/{variant}/dark/100pct"),
            surface: "island",
            variant,
            theme: "dark",
            dpi_pct: 100,
            render: Box::new(move |renderer| {
                let st = r11_island_isolation_state(&base_st, pid);
                render_island_snapshot(&st, renderer, true, true, false, 100)
            }),
        });
    }
}
