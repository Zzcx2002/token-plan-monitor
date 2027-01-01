#![forbid(unsafe_code)]

//! Wave R11 Lane 2 render unit tests: KPI sparklines/deltas/D-28 legend, heatmap budgets,
//! button fill/text polarity, and Bento Overview composition with R10C / R10D / R10E reuse.

use std::sync::Arc;
use std::time::Instant;

use tiny_skia::Pixmap;
use tpm_core::presentation::parse_hex_rgb;

use crate::collector_plan_view::RESET_PENDING_LABEL;
use crate::main_window::bento_heatmap::{
    heatmap_drawn_cells, render_bento_heatmap, tier_color_hex, HEATMAP_BEFORE_NOTE,
};
use crate::main_window::bento_tokens::{build_kpi_tiles, format_delta_label, spark_total_segments};
use crate::main_window::bento_tokens_trend::{build_trend_buckets, RULE_DASH_DP};
use crate::main_window::controls::{draw_action_button, HitAction};
use crate::main_window::tab_overview::{render_overview_tab_with_pulse, OverviewTabState};
use crate::main_window::tab_tokens::TokensTabState;
use crate::render::brand_icons::BrandIconPool;
use crate::render::palette_presets::resolve_palette_preset;
use crate::state_dashboard::{
    compute_window_delta_pct, DashboardDensity, DashboardViewData, HeatmapDayCell, HeatmapTier,
    PaletteId,
};
use crate::state_m3::{MainTab, TokenRange};

use super::r11_bento_tests::fixture_kpi_dashboard;

#[test]
fn kpi_sparklines_delta_dash_and_three_categories() -> Result<(), String> {
    let mut st = (*crate::state_fixtures::fixture_view_state(true, false)).clone();
    let dash = fixture_kpi_dashboard();
    st.m3 = Some(Arc::new(crate::state_m3::M3ViewData {
        dashboard: dash.clone(),
        ..crate::state_m3::M3ViewData::default()
    }));

    let ts = TokensTabState::default();
    let m3 = st.m3.as_ref().ok_or("m3 missing")?;
    let trend = build_trend_buckets(&dash, &ts, &m3.token_stats);
    let tiles = build_kpi_tiles(&st, &ts, &dash, &trend);
    assert_eq!(
        tiles.iter().map(|t| t.title).collect::<Vec<_>>(),
        vec!["总 Token", "估算花费", "缓存命中率", "活跃模型 / 来源"]
    );
    let sparks: Vec<_> = tiles.iter().map(|t| t.spark).collect();
    for s in &sparks {
        assert!(usize::from(s.len) <= 24);
    }
    assert!(spark_total_segments(&sparks) <= 96);
    for t in &tiles {
        assert!(!t.value.contains("NaN") && !t.value.contains("inf"));
        assert!(!t.sub.contains("NaN") && !t.sub.contains("inf"));
    }

    assert_eq!(
        compute_window_delta_pct(TokenRange::Session, 10.0, 5.0, true),
        None
    );
    assert_eq!(
        compute_window_delta_pct(TokenRange::Today, 10.0, 0.0, true),
        None
    );
    assert_eq!(
        compute_window_delta_pct(TokenRange::Today, 10.0, 5.0, false),
        None
    );
    assert_eq!(
        compute_window_delta_pct(TokenRange::Today, f64::NAN, 5.0, true),
        None
    );
    assert_eq!(
        compute_window_delta_pct(TokenRange::Today, 10.0, f64::INFINITY, true),
        None
    );
    assert_eq!(format_delta_label(None), "\u{2014}");
    assert_eq!(format_delta_label(Some(f32::NAN)), "\u{2014}");
    assert_eq!(format_delta_label(Some(12.34)), "+12.3%");

    let ts_session = TokensTabState {
        range: TokenRange::Session,
        ..TokensTabState::default()
    };
    let tiles_session = build_kpi_tiles(&st, &ts_session, &dash, &[]);
    for t in &tiles_session {
        assert!(
            !t.has_delta && t.delta == "\u{2014}",
            "Session delta must be em-dash"
        );
    }
    let tiles_none = build_kpi_tiles(&st, &ts_session, &dash, &trend);
    assert_eq!(tiles_none.len(), 4);

    // D-28 strict three categories in Bento Tokens legend: 输入 / 输出 / 缓存读.
    let mut pm = Pixmap::new(1000, 1400).ok_or("pixmap alloc")?;
    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    let ts_bento = TokensTabState::default();
    let pal = resolve_palette_preset(true, PaletteId::Blue);
    crate::main_window::bento_tokens::render_bento_tokens(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &st,
        &ts_bento,
        BrandIconPool::global(),
        true,
        72.0,
        40.0,
        832.0,
        40.0,
        1300.0,
        1.0,
        pal,
    );
    for label in ["输入", "输出", "缓存读"] {
        assert!(
            texts.iter().any(|t| t.text == label),
            "missing legend {label}"
        );
    }
    Ok(())
}

#[test]
#[ignore = "bench-harness: D1-P2-04 wall-clock timing gate"]
fn heatmap_collapsed_default_and_expanded_84_cells() -> Result<(), String> {
    assert!(!TokensTabState::default().heatmap_expanded);
    assert_eq!(heatmap_drawn_cells(false), 0);
    assert_eq!(heatmap_drawn_cells(true), 84);
    let hm = crate::render::palette_presets::resolve_heatmap_colors(true, PaletteId::Teal);
    assert_eq!(tier_color_hex(HeatmapTier::BeforeCollection, &hm), None);
    assert_eq!(tier_color_hex(HeatmapTier::Zero, &hm), Some(hm[0]));
    assert_eq!(tier_color_hex(HeatmapTier::Level1, &hm), Some(hm[1]));
    assert_eq!(tier_color_hex(HeatmapTier::Level2, &hm), Some(hm[2]));
    assert_eq!(tier_color_hex(HeatmapTier::Level3, &hm), Some(hm[3]));
    assert_eq!(tier_color_hex(HeatmapTier::Level4, &hm), Some(hm[4]));
    assert_eq!(RULE_DASH_DP, [4.0, 3.0]);

    let mut dash = DashboardViewData::default();
    assert_eq!(dash.heatmap.len(), 84);
    for (idx, cell) in dash.heatmap.iter_mut().enumerate() {
        *cell = HeatmapDayCell {
            ymd: (2026, 12, 1),
            total_tokens: 1_000_000,
            cost_f64: 1.5,
            requests: 10,
            tier: if idx < 64 {
                HeatmapTier::BeforeCollection
            } else {
                match idx % 5 {
                    0 => HeatmapTier::Zero,
                    1 => HeatmapTier::Level1,
                    2 => HeatmapTier::Level2,
                    3 => HeatmapTier::Level3,
                    _ => HeatmapTier::Level4,
                }
            },
        };
    }
    let pal = resolve_palette_preset(true, PaletteId::Teal);
    let mut pm = Pixmap::new(1000, 400).ok_or("pixmap alloc")?;
    let mut texts = Vec::new();
    let mut hits = Vec::new();
    let h0 = render_bento_heatmap(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &dash,
        false,
        None,
        None,
        72.0,
        100.0,
        832.0,
        true,
        1.0,
        pal,
    );
    assert!(
        (h0 - 134.0).abs() < 1e-4,
        "collapsed height is just header 34dp"
    );
    assert_eq!(hits.len(), 1, "collapsed heatmap draws zero cell hits");
    assert!(texts.iter().any(|t| t.text.contains("展开热力图")));

    let h1 = render_bento_heatmap(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &dash,
        true,
        None,
        None,
        72.0,
        100.0,
        832.0,
        true,
        1.0,
        pal,
    );
    assert!(h1 > h0 + 150.0);
    assert_eq!(
        hits.len(),
        1 + 1 + 84,
        "one expand button plus 84 cell hit regions"
    );
    assert!(texts.iter().any(|t| t.text == HEATMAP_BEFORE_NOTE));

    let mut timings = [0.0_f64; 7];
    for t in &mut timings {
        let t0 = Instant::now();
        for _ in 0..100 {
            let mut tx = Vec::new();
            let mut h = Vec::new();
            render_bento_heatmap(
                &mut pm.as_mut(),
                &mut tx,
                &mut h,
                &dash,
                true,
                None,
                None,
                72.0,
                100.0,
                832.0,
                true,
                1.0,
                pal,
            );
        }
        *t = t0.elapsed().as_secs_f64() * 1000.0 / 100.0;
    }
    timings.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let mut col_timings = [0.0_f64; 7];
    for t in &mut col_timings {
        let t0 = Instant::now();
        for _ in 0..100 {
            let mut tx = Vec::new();
            let mut h = Vec::new();
            render_bento_heatmap(
                &mut pm.as_mut(),
                &mut tx,
                &mut h,
                &dash,
                false,
                None,
                None,
                72.0,
                100.0,
                832.0,
                true,
                1.0,
                pal,
            );
        }
        *t = t0.elapsed().as_secs_f64() * 1000.0 / 100.0;
    }
    col_timings.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    println!("R11_HEATMAP_COLLAPSED_MEDIAN_MS={:.6}", col_timings[3]);
    println!("R11_HEATMAP_EXPANDED_MEDIAN_MS={:.6}", timings[3]);
    let budget_ms = if cfg!(debug_assertions) { 10.0 } else { 0.25 };
    assert!(
        timings[3] < budget_ms,
        "expanded heatmap median {:.3}ms >= {budget_ms}ms",
        timings[3]
    );
    Ok(())
}

#[test]
fn button_fill_is_background_and_text_is_foreground_6x2() -> Result<(), String> {
    for is_dark in [false, true] {
        let blue = resolve_palette_preset(is_dark, PaletteId::Blue);
        for pid in PaletteId::ALL {
            let pal = resolve_palette_preset(is_dark, pid);
            assert_eq!(pal.name, if is_dark { "dark" } else { "light" });
            if !matches!(pid, PaletteId::Warm | PaletteId::Hc) {
                assert_eq!(pal.warning, blue.warning, "{pid:?} warning changed");
                assert_eq!(pal.error, blue.error, "{pid:?} error changed");
            }

            let mut pm = Pixmap::new(160, 60).ok_or("pixmap alloc")?;
            let (mut texts, mut hits) = (Vec::new(), Vec::new());
            draw_action_button(
                &mut pm.as_mut(),
                &mut texts,
                &mut hits,
                10.0,
                10.0,
                120.0,
                32.0,
                1.0,
                "保存",
                true,
                HitAction::CopyDiagnostics,
                pal,
            );
            let data = pm.data();
            let px = |x: u32, y: u32| {
                let i = ((y * 160 + x) * 4) as usize;
                (data[i], data[i + 1], data[i + 2])
            };
            let exp_bg = parse_hex_rgb(pal.button_top).ok_or("button_top hex")?;
            assert_eq!(
                px(16, 26),
                exp_bg,
                "{pid:?} {is_dark} solid fill must be btn_fill"
            );
            assert_eq!(px(122, 26), exp_bg);
            let item = texts
                .iter()
                .find(|t| t.text == "保存")
                .ok_or("button label")?;
            let exp_fg = parse_hex_rgb(pal.button_text).ok_or("button_text hex")?;
            assert_eq!(item.rgb, exp_fg, "{pid:?} {is_dark} text must be btn_tx");
        }
    }
    Ok(())
}

#[test]
fn bento_overview_composition_and_narrow_fallback() -> Result<(), String> {
    let mut st = (*crate::state_fixtures::fixture_m3_view_state(true)).clone();
    st.accounts[0].is_stale = true;
    st.accounts[0].updated_hint = None;
    st.accounts[0].stale_hint = Some("客户端未运行，展示缓存".to_string());
    st.accounts[0].windows[1].reset_label = RESET_PENDING_LABEL.to_string();
    st.accounts[0].windows[1].risk = RESET_PENDING_LABEL.to_string();
    st.updated_label = "12-30 14:32".to_string();
    if let Some(m3) = st.m3.as_mut() {
        let mut m = (**m3).clone();
        m.dashboard.ui_prefs.density = DashboardDensity::Bento;
        m.dashboard.ui_prefs.palette = PaletteId::Blue;
        st.m3 = Some(Arc::new(m));
    }
    let pal = resolve_palette_preset(true, PaletteId::Blue);
    let icons = BrandIconPool::global();
    let ov = OverviewTabState {
        overview_mode: 1,
        ..OverviewTabState::default()
    };
    let mut pm = Pixmap::new(1100, 1200).ok_or("pixmap alloc")?;
    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    render_overview_tab_with_pulse(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &st,
        &ov,
        icons,
        72.0,
        40.0,
        832.0,
        1120.0,
        0.0,
        1.0,
        pal,
        0.0,
    );
    for needle in [
        "配额健康脉冲",
        "今日消费与 Agent 态势",
        "缓存",
        RESET_PENDING_LABEL,
        "Agent 会话 (",
    ] {
        assert!(
            texts.iter().any(|t| t.text.contains(needle)),
            "Bento Overview missing text: {needle}"
        );
    }
    assert!(texts.iter().any(|t| t.text.contains("上次更新")));
    assert!(texts
        .iter()
        .all(|t| !t.text.contains("NaN") && !t.text.contains('\u{2192}')));
    assert!(hits
        .iter()
        .any(|h| h.action == HitAction::SwitchTab(MainTab::Tokens)));
    assert!(hits
        .iter()
        .any(|h| h.action == HitAction::OpenAgentsSettings));
    assert!(hits
        .iter()
        .any(|h| h.action == HitAction::SelectDashboardDensity(DashboardDensity::Bento)));
    assert!(hits
        .iter()
        .any(|h| h.action == HitAction::SelectDashboardDensity(DashboardDensity::Classic)));

    // Narrow `cw = 552 < 580` falls back to Classic without mutating persisted Bento.
    let mut texts_n = Vec::new();
    let mut hits_n = Vec::new();
    render_overview_tab_with_pulse(
        &mut pm.as_mut(),
        &mut texts_n,
        &mut hits_n,
        &st,
        &ov,
        icons,
        72.0,
        40.0,
        552.0,
        1120.0,
        0.0,
        1.0,
        pal,
        0.0,
    );
    assert!(!texts_n.iter().any(|t| t.text.contains("配额健康脉冲")));
    assert_eq!(
        st.m3.as_ref().map(|m| m.dashboard.ui_prefs.density),
        Some(DashboardDensity::Bento)
    );
    Ok(())
}

#[test]
#[ignore = "bench-harness: D1-P2-04 wall-clock timing gate"]
fn sparkline_fixed_stack_segments_and_sub_015ms_budget() -> Result<(), String> {
    use crate::main_window::bento_tokens_kpi::draw_sparkline;
    use crate::state_dashboard::MiniSparkline;

    let raw: Vec<f64> = (0..24).map(|i| (i % 7) as f64 / 6.0).collect();
    let spark = MiniSparkline::from_raw(&raw);
    assert_eq!(usize::from(spark.len), 24);
    let sparks = [spark; 4];
    let segs = spark_total_segments(&sparks);
    assert!(segs <= 96, "4-tile spark segments {segs} > 96");

    let mut pm = Pixmap::new(900, 120).ok_or("pixmap alloc")?;
    let color = tiny_skia::Color::from_rgba8(59, 130, 246, 255);
    let draw_tile = |pm: &mut Pixmap, s: &MiniSparkline, x: f32| {
        let mut m = pm.as_mut();
        draw_sparkline(&mut m, s, x, 8.0, 186.0, 24.0, 1.0, color);
    };
    let mut per_tile = [0.0_f64; 4];
    for (ti, s) in sparks.iter().enumerate() {
        for _ in 0..100 {
            draw_tile(&mut pm, s, 12.0 + ti as f32 * 210.0);
        }
        let mut batches = [0.0_f64; 7];
        for b in &mut batches {
            let t0 = Instant::now();
            for _ in 0..1000 {
                draw_tile(&mut pm, s, 12.0 + ti as f32 * 210.0);
            }
            *b = t0.elapsed().as_secs_f64() * 1000.0 / 1000.0;
        }
        batches.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
        per_tile[ti] = batches[3];
    }
    per_tile.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let median_per_tile = per_tile[1];
    let mut all_batches = [0.0_f64; 7];
    for b in &mut all_batches {
        let t0 = Instant::now();
        for (ti, s) in sparks.iter().enumerate() {
            draw_tile(&mut pm, s, 12.0 + ti as f32 * 210.0);
        }
        *b = t0.elapsed().as_secs_f64() * 1000.0;
    }
    all_batches.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let median_all4 = all_batches[3];
    println!(
        "R11_SPARKLINE_PER_TILE_MEDIAN_MS={median_per_tile:.6} R11_SPARKLINE_4TILE_MEDIAN_MS={median_all4:.6} SEGMENTS={segs}"
    );
    let budget_ms = if cfg!(debug_assertions) { 5.0 } else { 0.15 };
    assert!(
        median_per_tile < budget_ms,
        "per-tile sparkline median {median_per_tile:.4}ms >= {budget_ms}ms"
    );
    Ok(())
}
