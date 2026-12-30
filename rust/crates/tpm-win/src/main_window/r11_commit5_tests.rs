#![forbid(unsafe_code)]

//! Wave R11 Commit #5 regression tests: P1-1..P1-3, P1-5 trend, and live-resize seam.

use std::sync::Arc;
use std::time::Instant;

use tiny_skia::Pixmap;
use tpm_core::presentation::parse_hex_rgb;

use crate::main_window::bento_tokens_trend::{
    build_trend_buckets, render_bento_trend, trend_hover_bucket_index, trend_plot_geom, TrendBucket,
};
use crate::main_window::controls::{estimate_text_width_dp, HitAction};
use crate::main_window::sidebar_anim::SidebarState;
use crate::main_window::sidebar_layout::ShellLayout;
use crate::main_window::tab_overview::{render_overview_tab_with_pulse, OverviewTabState};
use crate::main_window::tab_tokens::{render_tokens_tab_with_pulse, TokensTabState};
use crate::main_window::tokens_toolbar::{render_tokens_toolbar, token_range_bar_labels};
use crate::main_window::MainWindowSurface;
use crate::render::brand_icons::BrandIconPool;
use crate::render::palette_presets::{resolve_palette_preset, PaletteFrameGuard};
use crate::render::surface_tokens::SoftMainTokens;
use crate::state::{PlanAccountView, ViewState, WindowQuotaView};
use crate::state_dashboard::{DashboardDensity, DashboardViewData, PaletteId};
use crate::state_m3::{MainTab, SparklineBucket, TokenDims, TokenRange, TokenStatsViewData};
use crate::surfaces::SharedRenderer;
use crate::win32_sys::dwrite::TextRole;

pub(super) fn win_view(label: &str, used: f64, reset: &str) -> WindowQuotaView {
    WindowQuotaView {
        label: label.to_string(),
        used_percent: used,
        tone: "normal".to_string(),
        risk: String::new(),
        threshold_percent: 20.0,
        reset_label: reset.to_string(),
        ..Default::default()
    }
}

pub(super) fn acc_view(name: &str, windows: Vec<WindowQuotaView>) -> PlanAccountView {
    PlanAccountView {
        id: format!("id-{name}"),
        name: name.to_string(),
        brand_id: "volcengine".to_string(),
        tone: "normal".to_string(),
        windows,
        last_error: None,
        is_stale: false,
        stale_hint: None,
        updated_hint: Some("上次更新 12-30 14:30".to_string()),
        ..Default::default()
    }
}

fn state_with_density(density: DashboardDensity) -> ViewState {
    let mut st = (*crate::state::fixture_m3_view_state(true)).clone();
    if let Some(m3) = st.m3.as_mut() {
        Arc::make_mut(m3).dashboard.ui_prefs.density = density;
    }
    st
}

fn count_density_hits(hits: &[crate::main_window::controls::HitRegion]) -> usize {
    hits.iter()
        .filter(|h| matches!(h.action, HitAction::SelectDashboardDensity(_)))
        .count()
}

#[test]
fn p1_2_soft_main_tokens_palette_aware_and_blue_preserves_baseline() -> Result<(), String> {
    use crate::render::palette_presets::{active_frame_palette, resolve_soft_main_tokens};
    use crate::render::surface_tokens::{SOFT_MAIN_DARK, SOFT_MAIN_LIGHT};
    {
        let _g = PaletteFrameGuard::enter(PaletteId::Blue);
        assert_eq!(active_frame_palette(), PaletteId::Blue);
        assert_eq!(*SoftMainTokens::resolve(false), SOFT_MAIN_LIGHT);
        assert_eq!(*SoftMainTokens::resolve(true), SOFT_MAIN_DARK);
        let l = SoftMainTokens::resolve(false);
        assert_eq!(l.selected_acc_bg, [0xEF, 0xF5, 0xFF, 255]);
        assert_eq!(l.selected_acc_border, [0, 122, 255, 115]);
        let d = SoftMainTokens::resolve(true);
        assert_eq!(d.selected_acc_bg, [0x1E, 0x2C, 0x3F, 255]);
        assert_eq!(d.selected_acc_border, [64, 156, 255, 115]);
    }
    for pid in [
        PaletteId::Graphite,
        PaletteId::Indigo,
        PaletteId::Teal,
        PaletteId::Warm,
        PaletteId::Hc,
    ] {
        {
            let _g = PaletteFrameGuard::enter(pid);
            assert_eq!(active_frame_palette(), pid);
            for is_dark in [false, true] {
                let got = SoftMainTokens::resolve(is_dark);
                let want = resolve_soft_main_tokens(is_dark, pid);
                assert!(std::ptr::eq(got, want), "pid={pid:?} dark={is_dark}");
                assert_eq!(*got, *want);
            }
        }
        assert_eq!(active_frame_palette(), PaletteId::Blue);
    }
    let hc_l = resolve_soft_main_tokens(false, PaletteId::Hc);
    assert_ne!(hc_l.border, SOFT_MAIN_LIGHT.border);
    Ok(())
}

#[test]
fn p1_3_density_switcher_breakpoints_and_short_session_label() -> Result<(), String> {
    let short = token_range_bar_labels(279.9);
    let full = token_range_bar_labels(280.0);
    assert_eq!(short.len(), 5);
    assert_eq!(short[0].0, "本次");
    assert_eq!(full[0].0, "本次会话");
    assert_eq!(token_range_bar_labels(232.0)[0].0, "本次");
    for (i, (lbl, act)) in short.iter().enumerate() {
        if i > 0 {
            assert_eq!(*lbl, crate::state_m3::TokenRange::ALL[i].label());
        }
        assert!(matches!(act, HitAction::SelectTokenRange(_)));
    }

    let pal = resolve_palette_preset(true, PaletteId::Blue);
    let icons = BrandIconPool::global();
    for (cw, expect_ov) in [(552.0_f32, 0_usize), (579.0, 0), (580.0, 2), (832.0, 2)] {
        let st = state_with_density(DashboardDensity::Bento);
        let mut pm = Pixmap::new(1000, 1800).ok_or("expected Some")?;
        let (mut texts, mut hits) = (Vec::new(), Vec::new());
        render_overview_tab_with_pulse(
            &mut pm.as_mut(),
            &mut texts,
            &mut hits,
            &st,
            &OverviewTabState::default(),
            icons,
            72.0,
            48.0,
            cw,
            1700.0,
            0.0,
            1.0,
            pal,
            0.0,
        );
        assert_eq!(count_density_hits(&hits), expect_ov, "overview cw={cw}");
        assert_eq!(
            st.m3
                .as_ref()
                .ok_or("expected Some")?
                .dashboard
                .ui_prefs
                .density,
            DashboardDensity::Bento
        );
    }

    for (cw, expect_tk) in [
        (452.0_f32, 0_usize),
        (579.0, 0),
        (580.0, 2),
        (612.0, 2),
        (780.0, 2),
        (832.0, 2),
    ] {
        let st = state_with_density(DashboardDensity::Bento);
        let mut pm = Pixmap::new(1200, 1800).ok_or("expected Some")?;
        let (mut texts, mut hits) = (Vec::new(), Vec::new());
        render_tokens_tab_with_pulse(
            &mut pm.as_mut(),
            &mut texts,
            &mut hits,
            &st,
            &TokensTabState::default(),
            icons,
            72.0,
            48.0,
            cw,
            1700.0,
            0.0,
            1.0,
            pal,
            Instant::now(),
            0.0,
        );
        assert_eq!(count_density_hits(&hits), expect_tk, "tokens cw={cw}");
        assert!(!texts
            .iter()
            .any(|t| t.text.contains("本...") || (t.text.contains('本') && t.text.contains('…'))));
        assert!(texts.iter().any(|t| t.text == "本次会话") || cw == 452.0);
        if cw == 452.0 {
            assert!(texts.iter().any(|t| t.text == "本次"));
            assert!(!texts.iter().any(|t| t.text == "本次会话"));
        }
    }

    let mut pm = Pixmap::new(1200, 200).ok_or("expected Some")?;
    let mut t = Vec::new();
    let mut h = Vec::new();
    let tb = render_tokens_toolbar(
        &mut pm.as_mut(),
        &mut t,
        &mut h,
        &TokensTabState::default(),
        &[],
        icons,
        true,
        72.0,
        40.0,
        700.0,
        1.0,
        pal,
        Instant::now(),
        DashboardDensity::Bento,
    );
    assert_eq!(tb.tb_h, 28.0);
    Ok(())
}

#[test]
fn p1_1_trend_mean_pill_backing_no_duplicate_hover_and_index_bounds() -> Result<(), String> {
    let pal = resolve_palette_preset(true, PaletteId::Blue);
    let (ox, w, oy) = (72.0_f32, 500.0_f32, 40.0_f32);
    let (plot_x, plot_w) = trend_plot_geom(ox, w);

    assert_eq!(trend_hover_bucket_index(100.0, plot_x, plot_w, 0), None);
    assert_eq!(trend_hover_bucket_index(f32::NAN, plot_x, plot_w, 10), None);
    assert_eq!(
        trend_hover_bucket_index(f32::INFINITY, plot_x, plot_w, 10),
        None
    );
    assert_eq!(
        trend_hover_bucket_index(plot_x - 0.1, plot_x, plot_w, 10),
        None
    );
    assert_eq!(
        trend_hover_bucket_index(plot_x + plot_w + 0.1, plot_x, plot_w, 10),
        None
    );
    assert_eq!(
        trend_hover_bucket_index(plot_x, plot_x, plot_w, 10),
        Some(0)
    );
    assert_eq!(
        trend_hover_bucket_index(plot_x + plot_w, plot_x, plot_w, 10),
        Some(9)
    );

    let buckets: Vec<TrendBucket> = (0..24)
        .map(|i| TrendBucket {
            label: format!("{i:02}:00"),
            input: if i % 2 == 0 { 900_000 } else { 40_000 },
            output: 20_000,
            cache_read: 30_000,
        })
        .collect();
    let hx = plot_x + plot_w * 0.4;
    let mut pm = Pixmap::new(700, 400).ok_or("expected Some")?;
    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    render_bento_trend(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &buckets,
        ox,
        oy,
        w,
        1.0,
        true,
        PaletteId::Blue,
        pal,
        Some(hx),
        TokenRange::Today,
    );
    let mean_t = texts
        .iter()
        .find(|t| t.text.starts_with("均值 "))
        .ok_or("mean rule label")?;
    assert_eq!(mean_t.role, TextRole::Numeric);
    let pill_w = (estimate_text_width_dp(&mean_t.text, 10.0) + 10.0).clamp(58.0, 140.0);
    let (px0, py0) = ((plot_x + 6.0) as u32, (mean_t.y + 4.0) as u32);
    let (px1, py1) = (
        (plot_x + 4.0 + pill_w - 6.0) as u32,
        (mean_t.y + 10.0) as u32,
    );
    let card_rgb = parse_hex_rgb(pal.card).ok_or("expected Some")?;
    assert!(px1 > px0 && py1 > py0);
    let raw = pm.data();
    for y in py0..py1 {
        for x in px0..px1 {
            let off = (y * pm.width() + x) as usize * 4;
            assert_eq!(
                (raw[off], raw[off + 1], raw[off + 2]),
                card_rgb,
                "opaque pill backing pixel ({x},{y})"
            );
            assert_eq!(raw[off + 3], 255);
        }
    }
    assert!(!texts.iter().any(|t| t.text.contains(" · 合计 ")));

    let mut pm0 = Pixmap::new(700, 400).ok_or("expected Some")?;
    let (mut t0, mut h0) = (Vec::new(), Vec::new());
    render_bento_trend(
        &mut pm0.as_mut(),
        &mut t0,
        &mut h0,
        &[],
        ox,
        oy,
        w,
        1.0,
        true,
        PaletteId::Blue,
        pal,
        Some(hx),
        TokenRange::Session,
    );
    assert!(t0
        .iter()
        .any(|t| t.text == "会话范围无分时趋势，累计用量见下方明细"));
    assert!(!t0.iter().any(|t| t.text.starts_with("均值 ")));

    let zeros = vec![
        TrendBucket {
            label: "00:00".to_string(),
            input: 0,
            output: 0,
            cache_read: 0,
        };
        24
    ];
    let mut pmz = Pixmap::new(700, 400).ok_or("expected Some")?;
    let (mut tz, mut hz) = (Vec::new(), Vec::new());
    render_bento_trend(
        &mut pmz.as_mut(),
        &mut tz,
        &mut hz,
        &zeros,
        ox,
        oy,
        w,
        1.0,
        true,
        PaletteId::Blue,
        pal,
        Some(hx),
        TokenRange::Today,
    );
    assert!(tz
        .iter()
        .any(|t| t.text == "当前范围暂无 Token 用量趋势数据"));
    Ok(())
}

#[test]
fn p1_5_trend_today_falls_back_to_stats_buckets() -> Result<(), String> {
    let dash = DashboardViewData::default();
    let stats = TokenStatsViewData {
        buckets: (0..18)
            .map(|i| SparklineBucket {
                label: format!("2026-12-30T{:02}:00", i),
                dims: TokenDims {
                    input: 100 * (i as u64 + 1),
                    cache_read: 50,
                    cache_write: 0,
                    pure_output: 20,
                    reasoning: 0,
                },
                by_model: Vec::new(),
            })
            .collect(),
        ..Default::default()
    };
    let ts = TokensTabState {
        range: TokenRange::Today,
        ..TokensTabState::default()
    };
    let out = build_trend_buckets(&dash, &ts, &stats);
    assert_eq!(out.len(), 18);
    assert_eq!(out[0].label, "00:00");
    assert_eq!(out[0].total(), 170);
    assert_eq!(out[17].label, "17:00");

    let filtered = TokensTabState {
        range: TokenRange::Today,
        model_filter: Some("no-such-model".to_string()),
        ..TokensTabState::default()
    };
    let out_f = build_trend_buckets(&dash, &filtered, &stats);
    assert_eq!(out_f.len(), 24);
    assert_eq!(out_f.iter().map(TrendBucket::total).sum::<u64>(), 0);

    let empty_stats = TokenStatsViewData::default();
    let out_e = build_trend_buckets(&dash, &ts, &empty_stats);
    assert_eq!(out_e.len(), 24);
    assert_eq!(out_e.iter().map(TrendBucket::total).sum::<u64>(), 0);
    Ok(())
}

#[test]
fn part_a_render_inner_matches_shell_layout_during_live_resize() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let renderer = SharedRenderer::new();
    let st = crate::state::fixture_m3_view_state(true);
    let mut mw = MainWindowSurface::new(40, 40, Some([1040.0, 700.0]), true)?;
    mw.active_tab = MainTab::Overview;
    mw.sidebar = SidebarState::new(false, 1040.0);
    mw.sidebar
        .toggle_user_collapsed(1040.0, 1040.0, false, false);
    assert!((mw.sidebar.width_dp() - 184.0).abs() < 0.5);
    assert!((mw.sidebar.target_width_dp() - 56.0).abs() < 0.5);

    mw.on_enter_size_move();
    assert!(mw.is_resizing);
    let expected_mw_shell = ShellLayout::compute_with_resize(
        mw.width_dp as f32,
        mw.height_dp as f32,
        mw.sidebar.width_dp(),
        mw.sidebar.target_width_dp(),
        mw.active_tab,
        true,
    );
    assert_eq!(mw.shell_layout(), expected_mw_shell);

    mw.render_inner(&st, &renderer, false)?;
    let (cw_px, ch_px) = mw.win.get_client_size();
    let scale = mw.win.dpi_scale().max(0.5) as f32;
    let (w_dp, h_dp) = (cw_px as f32 / scale, ch_px as f32 / scale);
    let resize_shell = ShellLayout::compute_with_resize(
        w_dp,
        h_dp,
        mw.sidebar.width_dp(),
        mw.sidebar.target_width_dp(),
        mw.active_tab,
        true,
    );
    let non_resize_shell = ShellLayout::compute_with_resize(
        w_dp,
        h_dp,
        mw.sidebar.width_dp(),
        mw.sidebar.target_width_dp(),
        mw.active_tab,
        false,
    );
    assert!(non_resize_shell.content_x - resize_shell.content_x > 100.0);
    let mode_hit = mw
        .hits
        .iter()
        .find(|h| matches!(h.action, HitAction::SelectOverviewMode(0)))
        .ok_or_else(|| "SelectOverviewMode(0) hit missing".to_string())?;
    assert!(
        (mode_hit.x - resize_shell.content_x).abs() < 12.0,
        "render_inner origin_x={} resize_content_x={} non_resize_content_x={}",
        mode_hit.x,
        resize_shell.content_x,
        non_resize_shell.content_x
    );
    assert!((mode_hit.x - non_resize_shell.content_x).abs() > 100.0);
    mw.hide();
    Ok(())
}
