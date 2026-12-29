#![forbid(unsafe_code)]

//! Wave R11 Commit #5 regression tests: P1-4..P1-6 and safe P2 polish.

use std::sync::Arc;
use std::time::Instant;

use rust_decimal::Decimal;
use tiny_skia::Pixmap;
use tpm_core::presentation::parse_hex_rgb;

use super::r11_commit5_tests::{acc_view, win_view};
use crate::collector_plan_view::{RESET_PENDING_LABEL, RESET_SOON_LABEL};
use crate::main_window::bento_heatmap::render_bento_heatmap;
use crate::main_window::bento_overview::render_bento_overview;
use crate::main_window::bento_overview_hero::{
    alert_color, render_bento_hero, reset_countdown_secs, resolve_today_cost, shortest_reset_label,
};
use crate::main_window::bento_tokens::render_bento_tokens;
use crate::main_window::bento_tokens_share::top_model_shares;
use crate::main_window::controls::{estimate_text_width_dp, format_tokens_compact};
use crate::main_window::tab_overview::OverviewTabState;
use crate::main_window::tab_tokens::{render_tokens_tab_with_pulse, TokensTabState};
use crate::render::brand_icons::BrandIconPool;
use crate::render::palette_presets::resolve_palette_preset;
use crate::state_dashboard::{DashboardViewData, HeatmapDayCell, HeatmapTier, PaletteId};

#[test]
fn p1_5_p2_4_hero_countdown_cost_fallback_and_empty_state() -> Result<(), String> {
    assert_eq!(reset_countdown_secs("45m"), Some(2700));
    assert_eq!(reset_countdown_secs("2h 15m后重置"), Some(8100));
    assert_eq!(reset_countdown_secs("1d 2h 3m 4s"), Some(93_784));
    assert_eq!(reset_countdown_secs("1天2小时30分钟"), Some(95_400));
    assert_eq!(reset_countdown_secs("< 5m"), Some(300));
    assert_eq!(reset_countdown_secs(RESET_SOON_LABEL), Some(0));
    for bad in [
        "",
        "—",
        RESET_PENDING_LABEL,
        "重置时间已过，等待同步",
        "2026-12-30 15:00",
    ] {
        assert_eq!(reset_countdown_secs(bad), None, "input={bad}");
    }
    let pal = resolve_palette_preset(true, PaletteId::Blue);
    assert_eq!(alert_color(None, "", pal), pal.muted);
    assert_eq!(alert_color(Some(10.0), "", pal), pal.error);
    assert_eq!(alert_color(Some(25.0), "", pal), pal.warning);
    assert_eq!(alert_color(Some(80.0), "normal", pal), pal.success);

    let mut st = (*crate::state::fixture_m3_view_state(true)).clone();
    st.accounts = vec![acc_view(
        "测试账号",
        vec![
            win_view("5h", 20.0, "5h 0m"),
            win_view("weekly", 30.0, "45m"),
        ],
    )];
    if let Some(m3) = st.m3.as_mut() {
        let m = Arc::make_mut(m3);
        m.dashboard.hero.nearest_reset_label = "10m".to_string();
        m.dashboard.hero.today_cost = Decimal::ZERO;
        m.dashboard.windows[0].cost = Decimal::ZERO;
    }
    assert_eq!(shortest_reset_label(&st), "10m");
    if let Some(m3) = st.m3.as_mut() {
        Arc::make_mut(m3).dashboard.hero.nearest_reset_label = "3h".to_string();
    }
    assert_eq!(shortest_reset_label(&st), "45m");

    st.metered.today_cost = Decimal::new(1234, 2);
    assert_eq!(resolve_today_cost(&st), Decimal::new(1234, 2));
    if let Some(m3) = st.m3.as_mut() {
        Arc::make_mut(m3).dashboard.windows[0].cost = Decimal::new(550, 2);
    }
    assert_eq!(resolve_today_cost(&st), Decimal::new(550, 2));
    if let Some(m3) = st.m3.as_mut() {
        Arc::make_mut(m3).dashboard.hero.today_cost = Decimal::new(888, 2);
    }
    assert_eq!(resolve_today_cost(&st), Decimal::new(888, 2));

    let mut empty = (*crate::state_fixtures::fixture_view_state(true, false)).clone();
    empty.m3 = None;
    empty.accounts = Vec::new();
    empty.metered.today_cost = Decimal::new(4567, 2);
    empty.metered.currency_symbol = "¥".to_string();
    let mut pm = Pixmap::new(1000, 500).ok_or("expected Some")?;
    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    render_bento_hero(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &empty,
        true,
        PaletteId::Blue,
        72.0,
        40.0,
        832.0,
        1.0,
        pal,
    );
    assert!(texts.iter().any(|t| t.text == "暂无套餐配额"));
    assert!(!texts.iter().any(|t| t.text.contains("未配置套餐")));
    let expected_cost = crate::surfaces::format_cost("¥", Decimal::new(4567, 2), true);
    assert!(texts.iter().any(|t| t.text == expected_cost));
    assert!(texts.iter().any(|t| t.text == "最近重置 · —"));
    assert!(texts
        .iter()
        .all(|t| !t.text.contains("可在设置中添加套餐账号")));

    let mut has_acc = empty;
    has_acc.accounts = vec![acc_view("有套餐", vec![win_view("5h", 40.0, "1h")])];
    let mut pm2 = Pixmap::new(1000, 500).ok_or("expected Some")?;
    let (mut t2, mut h2) = (Vec::new(), Vec::new());
    render_bento_hero(
        &mut pm2.as_mut(),
        &mut t2,
        &mut h2,
        &has_acc,
        true,
        PaletteId::Blue,
        72.0,
        40.0,
        832.0,
        1.0,
        pal,
    );
    assert!(t2.iter().any(|t| t.text == "最近重置 · 1h"));
    Ok(())
}

#[test]
fn p1_6_p2_1_plan_card_row_h_meta_alignment_and_hero_label_width() -> Result<(), String> {
    let pal = resolve_palette_preset(true, PaletteId::Blue);
    let mut st = (*crate::state_fixtures::fixture_view_state(true, false)).clone();
    st.accounts = vec![
        acc_view(
            "A",
            vec![
                win_view("5h", 30.0, RESET_PENDING_LABEL),
                win_view("周", 20.0, "2h"),
            ],
        ),
        acc_view("B", vec![win_view("5h", 10.0, "3h")]),
    ];
    let cw = 832.0_f32;
    let (ox, oy) = (72.0_f32, 40.0_f32);
    let mut pm = Pixmap::new(1000, 1200).ok_or("expected Some")?;
    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    render_bento_overview(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &st,
        &OverviewTabState::default(),
        BrandIconPool::global(),
        true,
        true,
        None,
        ox,
        oy,
        cw,
        oy,
        1180.0,
        1.0,
        pal,
    );
    let btns: Vec<_> = hits
        .iter()
        .filter(|h| {
            matches!(
                h.action,
                crate::main_window::controls::HitAction::HookupMenu(_)
            )
        })
        .collect();
    assert_eq!(btns.len(), 2);
    assert!((btns[0].y - btns[1].y).abs() < 0.01, "equal row_h button y");

    let col_w = (cw - 12.0) * 0.5;
    let right_edge_a = ox + col_w - 12.0;
    let tp = texts
        .iter()
        .find(|t| t.text == "剩余 70%")
        .ok_or("pending meta")?;
    let tn = texts
        .iter()
        .find(|t| t.text.starts_with("剩余 80%"))
        .ok_or("normal meta")?;
    let mw_p = estimate_text_width_dp(&tp.text, 10.0) * 0.86;
    let mw_n = estimate_text_width_dp(&tn.text, 10.0) * 0.86;
    let pw = (estimate_text_width_dp(RESET_PENDING_LABEL, 11.0) + 14.0).max(66.0);
    assert!((tp.x + mw_p - (right_edge_a - pw - 6.0)).abs() < 0.05);
    assert!((tn.x + mw_n - right_edge_a).abs() < 0.05);
    assert_eq!(tp.font_dp, 10.0);
    assert_eq!(tn.font_dp, 10.0);

    let long_name = "超长企业团队专属配额套餐账号AlphaBetaGamma";
    let mut st2 = st.clone();
    st2.accounts = vec![acc_view(
        long_name,
        vec![win_view("5小时配额窗口", 20.0, "2h")],
    )];
    let mut pm2 = Pixmap::new(1100, 500).ok_or("expected Some")?;
    let (mut t2, mut h2) = (Vec::new(), Vec::new());
    render_bento_hero(
        &mut pm2.as_mut(),
        &mut t2,
        &mut h2,
        &st2,
        true,
        PaletteId::Blue,
        ox,
        oy,
        920.0,
        1.0,
        pal,
    );
    let col_w920 = (920.0 - 12.0) * 0.5;
    let side_w = col_w920 - 152.0;
    let title_t = t2
        .iter()
        .find(|t| t.text.contains("Alpha") && (t.max_w - side_w).abs() < 1.0)
        .ok_or("hero lowest title not truncated at 150dp")?;
    assert!(estimate_text_width_dp(&title_t.text, 11.0) > 155.0);

    let mut pm3 = Pixmap::new(1000, 500).ok_or("expected Some")?;
    let (mut t3, mut h3) = (Vec::new(), Vec::new());
    render_bento_hero(
        &mut pm3.as_mut(),
        &mut t3,
        &mut h3,
        &st2,
        true,
        PaletteId::Blue,
        ox,
        oy,
        720.0,
        1.0,
        pal,
    );
    let col_w720 = (720.0_f32 - 12.0) * 0.5;
    let expect_lw = (col_w720 * 0.36).clamp(108.0, 140.0);
    assert!(expect_lw > 84.0);
    let lbl_t = t3
        .iter()
        .find(|t| t.y == oy + 86.0 && t.font_dp == 10.0 && t.max_w > 100.0)
        .ok_or("hero bar label text")?;
    assert!((lbl_t.max_w - expect_lw).abs() < 0.01);
    Ok(())
}

#[test]
fn p2_2_p2_6_heatmap_copy_yen_buttons_and_share_consistency() -> Result<(), String> {
    let pal_d = resolve_palette_preset(true, PaletteId::Blue);
    let pal_l = resolve_palette_preset(false, PaletteId::Blue);
    let mut dash = DashboardViewData::default();
    dash.heatmap[0] = HeatmapDayCell {
        ymd: (2026, 12, 1),
        total_tokens: 500_000,
        cost_f64: 38.32,
        requests: 10,
        tier: HeatmapTier::Level2,
    };
    for (dark, want, other) in [
        (
            true,
            "颜色越亮表示当日 Token 用量越高",
            "颜色越深表示当日 Token 用量越高",
        ),
        (
            false,
            "颜色越深表示当日 Token 用量越高",
            "颜色越亮表示当日 Token 用量越高",
        ),
    ] {
        let mut pm = Pixmap::new(1000, 400).ok_or("expected Some")?;
        let (mut texts, mut hits) = (Vec::new(), Vec::new());
        render_bento_heatmap(
            &mut pm.as_mut(),
            &mut texts,
            &mut hits,
            &dash,
            true,
            72.0,
            40.0,
            832.0,
            dark,
            1.0,
            if dark { pal_d } else { pal_l },
        );
        assert!(texts.iter().any(|t| t.text == want));
        assert!(!texts.iter().any(|t| t.text == other));
        if dark {
            assert!(hits.iter().any(|h| h
                .tooltip
                .as_ref()
                .is_some_and(|ls| ls.iter().any(|l| l == "Token 500.0K · 花费 ¥38.32"))));
            assert!(hits.iter().any(|h| h
                .tooltip
                .as_ref()
                .is_some_and(|ls| ls.iter().any(|l| l == "采集开始前暂无记录"))));
        }
    }

    let st = crate::state::fixture_m3_view_state(true);
    let dash_ref = &st.m3.as_ref().ok_or("expected Some")?.dashboard;
    let ts = TokensTabState {
        model_filter: Some("deepseek-v4-pro".to_string()),
        ..TokensTabState::default()
    };
    let shares = top_model_shares(&st, dash_ref, &ts, 50);
    let ds = shares
        .iter()
        .find(|s| s.model_key == "deepseek-v4-pro")
        .ok_or("deepseek share present")?;
    assert_eq!(ds.tokens, 237_000);
    assert_eq!(format_tokens_compact(ds.tokens), "237.0K");

    let mut pm = Pixmap::new(1200, 1400).ok_or("expected Some")?;
    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    render_bento_tokens(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &st,
        &ts,
        BrandIconPool::global(),
        true,
        72.0,
        40.0,
        832.0,
        40.0,
        1350.0,
        1.0,
        pal_d,
    );
    assert!(texts.iter().any(|t| t.text == "237.0K"));
    assert!(!texts.iter().any(|t| t.text.contains("273.6K")));
    assert_eq!(
        texts.iter().filter(|t| t.text == "导出 CSV").count(),
        0,
        "no duplicate export button inside bento body"
    );
    assert_eq!(
        texts.iter().filter(|t| t.text.trim() == "复制摘要").count(),
        0,
        "no duplicate copy summary button inside bento body"
    );
    let sec_rgb = parse_hex_rgb(pal_d.text_secondary).ok_or("expected Some")?;
    let clear_t = texts
        .iter()
        .find(|t| t.text == "清除筛选")
        .ok_or("clear filter button")?;
    assert_eq!(clear_t.rgb, sec_rgb, "清除筛选 demoted to secondary");

    let mut pm2 = Pixmap::new(1200, 1400).ok_or("expected Some")?;
    let (mut t2, mut h2) = (Vec::new(), Vec::new());
    render_tokens_tab_with_pulse(
        &mut pm2.as_mut(),
        &mut t2,
        &mut h2,
        &st,
        &ts,
        BrandIconPool::global(),
        72.0,
        48.0,
        832.0,
        1350.0,
        0.0,
        1.0,
        pal_d,
        Instant::now(),
        0.0,
    );
    assert_eq!(t2.iter().filter(|t| t.text == "导出 CSV").count(), 1);
    assert_eq!(t2.iter().filter(|t| t.text.trim() == "复制摘要").count(), 1);
    let back_t = t2
        .iter()
        .find(|t| t.text == "返回全部")
        .ok_or("返回全部 button in toolbar reset row")?;
    assert_eq!(back_t.rgb, sec_rgb, "返回全部 demoted to secondary");
    Ok(())
}
