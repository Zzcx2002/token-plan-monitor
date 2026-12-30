#![forbid(unsafe_code)]

//! Wave R12A Stage 2A targeted unit tests (`FR-R12A-01..03`):
//! - 6x2 monochromatic 3-step tones + pulse-card min-window color bugfix (`54%` vs `72%`)
//! - Ultrawide 3-column plan grid (`content_w=1200dp`, `card_w <= 460dp`)
//! - Attribution table 9-vs-6 columns + column sorting
//! - 4 KPI sparkline colors, zero-spark skip, scrubbing hover, trend bar-center snap, share toggle
//! - Heatmap collapsed 0 / expanded 84 outlines + 4-metric summary
//! - `D-60c` tier badges (Entry/Standard/Top, HC border, hidden when `None`, Settings override)
//! - `Reduce Motion` 0ms transitions, `IDC_HAND` cached cursor, Pass-2 Tooltip `alpha == 255`.

use std::sync::Arc;
use std::time::Instant;

use tiny_skia::Pixmap;
use tpm_core::presentation::parse_hex_rgb;
use tpm_core::schema::config::PlanAccountConfig;

use crate::main_window::bento_heatmap::{compute_heatmap_stats, render_bento_heatmap};
use crate::main_window::bento_overview::{bento_plan_grid_cols, bento_plan_grid_geom};
use crate::main_window::bento_overview_hero::{lowest_window_for_account, pulse_account_tone_hex};
use crate::main_window::bento_tokens::render_bento_tokens;
use crate::main_window::bento_tokens_kpi::sparkline_has_variation;
use crate::main_window::bento_tokens_share::{render_bento_share_card, top_source_shares};
use crate::main_window::bento_tokens_table::{
    attribution_table_col_count, render_attribution_card,
};
use crate::main_window::controls::HitAction;
use crate::main_window::overlay::OverlayLayout;
use crate::main_window::settings::apply::save_plan_account_with;
use crate::main_window::settings::{SettingsState, EDIT_ACC_TIER_OVERRIDE};
use crate::main_window::tab_overview::{render_overview_tab_with_pulse, OverviewTabState};
use crate::main_window::tab_tokens::TokensTabState;
use crate::main_window::MainWindowSurface;
use crate::render::brand_icons::BrandIconPool;
use crate::render::palette_presets::{resolve_chart_colors, resolve_palette_preset};
use crate::render::tier_badge::{draw_tier_badge_card, draw_tier_badge_main, tier_pill_colors};
use crate::state::{PlanAccountView, WindowQuotaView};
use crate::state_dashboard::{
    DashboardDensity, DashboardViewData, HeatmapDayCell, HeatmapTier, MiniSparkline, PaletteId,
};
use crate::surfaces::SharedRenderer;

fn win(label: &str, used: f64, reset: &str) -> WindowQuotaView {
    WindowQuotaView {
        label: label.to_string(),
        used_percent: used,
        tone: "normal".to_string(),
        risk: String::new(),
        threshold_percent: 20.0,
        reset_label: reset.to_string(),
        quota: Some(200.0),
        used: Some(used * 2.0),
        burn_rate_pct_per_hour: Some(8.5),
        eta_seconds: Some(14_400),
        time_progress: Some(0.45),
    }
}

fn acc(id: &str, name: &str, tier: Option<&str>, windows: Vec<WindowQuotaView>) -> PlanAccountView {
    PlanAccountView {
        id: id.to_string(),
        name: name.to_string(),
        brand_id: "volcengine".to_string(),
        tone: "normal".to_string(),
        windows,
        plan_tier: tier.map(str::to_string),
        plan_tier_source: tier.map(|_| "parsed".to_string()),
        updated_hint: Some("上次更新 12-30 16:00".to_string()),
        ..Default::default()
    }
}

#[test]
fn pulse_card_reads_min_window_tone_not_first_window() -> Result<(), String> {
    let a = acc(
        "volc-1",
        "火山方舟 Coding",
        None,
        vec![win("5h", 28.0, "2h"), win("周", 46.0, "2d")],
    );
    // 5h remaining = 72%, weekly remaining = 54% -> min window MUST be index 1 ("周", 54%).
    let (idx, w, rem) = lowest_window_for_account(&a).ok_or("min window")?;
    assert_eq!(idx, 1);
    assert_eq!(w.label, "周");
    assert!((rem - 54.0).abs() < 1e-6);

    for is_dark in [false, true] {
        for pid in PaletteId::ALL {
            let pal = resolve_palette_preset(is_dark, pid);
            let c = resolve_chart_colors(is_dark, pid);
            let got = pulse_account_tone_hex(is_dark, pid, &a, pal);
            assert_eq!(
                got, c[1],
                "{is_dark}/{pid:?} must pick Tone-2 for 54% weekly, not Tone-1"
            );
            assert_ne!(
                got, c[0],
                "{is_dark}/{pid:?} must not use 72% first-window Tone-1"
            );
        }
    }
    Ok(())
}

#[test]
fn ultrawide_three_column_plan_grid_and_card_width_cap() {
    assert_eq!(bento_plan_grid_cols(1200.0, 4), 3);
    assert_eq!(bento_plan_grid_cols(1200.0, 3), 3);
    assert_eq!(bento_plan_grid_cols(1200.0, 2), 2);
    assert_eq!(bento_plan_grid_cols(1119.9, 4), 2);
    assert_eq!(bento_plan_grid_cols(700.0, 4), 2);
    assert_eq!(bento_plan_grid_cols(699.9, 4), 1);

    let (cols, cw, gx) = bento_plan_grid_geom(200.0, 1200.0, 4);
    assert_eq!(cols, 3);
    assert!(cw <= 460.0 && cw > 380.0);
    assert!((gx - 200.0).abs() < 0.01);

    let (cols_u, cw_u, gx_u) = bento_plan_grid_geom(0.0, 1440.0, 4);
    assert_eq!(cols_u, 3);
    assert!(
        (cw_u - 460.0).abs() < 0.01,
        "1440dp must cap card_w at 460dp"
    );
    assert!(gx_u > 0.0, "centered grid leaves even outer margins");
}

#[test]
fn attribution_table_9_vs_6_columns_and_sorting() -> Result<(), String> {
    assert_eq!(attribution_table_col_count(780.0), 9);
    assert_eq!(attribution_table_col_count(1280.0), 9);
    assert_eq!(attribution_table_col_count(779.9), 6);
    assert_eq!(attribution_table_col_count(700.0), 6);

    let st = crate::state::fixture_m3_view_state(true);
    let pal = resolve_palette_preset(true, PaletteId::Blue);
    let ts = TokensTabState {
        table_sort_col: 2,
        table_sort_asc: false,
        ..TokensTabState::default()
    };
    let mut pm = Pixmap::new(1400, 600).ok_or("pixmap")?;
    let mut run = |w: f32, t: &TokensTabState| {
        let (mut texts, mut hits) = (Vec::new(), Vec::new());
        render_attribution_card(
            &mut pm.as_mut(),
            &mut texts,
            &mut hits,
            &st,
            t,
            16.0,
            16.0,
            w,
            1.0,
            true,
            PaletteId::Blue,
            pal,
        );
        (texts, hits)
    };
    let (tw, hw) = run(960.0, &ts);
    let cols9 = [
        "模型",
        "来源",
        "请求数",
        "输入",
        "输出",
        "缓存读",
        "命中率",
        "估算花费",
        "占比与合计",
    ];
    for col in cols9 {
        assert!(
            tw.iter().any(|t| t.text.starts_with(col)),
            "9-col missing {col}"
        );
    }
    let accent_rgb = parse_hex_rgb(pal.accent_link);
    assert!(tw
        .iter()
        .any(|t| t.text == "请求数" && Some(t.rgb) == accent_rgb));
    let ts_asc = TokensTabState {
        table_sort_col: 2,
        table_sort_asc: true,
        ..TokensTabState::default()
    };
    let (tw_a, _) = run(960.0, &ts_asc);
    assert!(tw_a
        .iter()
        .any(|t| t.text == "请求数" && Some(t.rgb) == accent_rgb));
    assert_eq!(
        hw.iter()
            .filter(|h| matches!(h.action, HitAction::SortTokenTableCol(_)))
            .count(),
        9
    );
    let (tn, hn) = run(680.0, &ts);
    for col in ["模型", "来源", "输入", "输出", "缓存读", "合计"] {
        assert!(
            tn.iter().any(|t| t.text.starts_with(col)),
            "6-col missing {col}"
        );
    }
    assert!(!tn.iter().any(|t| t.text.starts_with("请求数")));
    assert!(!tn.iter().any(|t| t.text.starts_with("命中率")));
    assert_eq!(
        hn.iter()
            .filter(|h| matches!(h.action, HitAction::SortTokenTableCol(_)))
            .count(),
        6
    );
    Ok(())
}

#[test]
fn tokens_kpi_zero_skip_scrub_share_toggle_and_heatmap_stats() -> Result<(), String> {
    assert!(!sparkline_has_variation(&MiniSparkline::default()));
    assert!(!sparkline_has_variation(&MiniSparkline::from_raw(&[
        0.0, 0.0, 0.0
    ])));
    assert!(sparkline_has_variation(&MiniSparkline::from_raw(&[
        0.0, 5.0, 2.0
    ])));

    let st = crate::state::fixture_m3_view_state(true);
    let dash = st.m3.as_ref().ok_or("m3")?.dashboard.clone();
    let pal = resolve_palette_preset(true, PaletteId::Indigo);
    let ts = TokensTabState {
        kpi_hover: Some((0, 0.5)),
        share_by_source: true,
        ..TokensTabState::default()
    };
    assert!(!top_source_shares(&st, &ts, 5).is_empty());

    let mut pm = Pixmap::new(1200, 1200).ok_or("pixmap")?;
    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    render_bento_tokens(
        &mut pm.as_mut(),
        &mut texts,
        &mut hits,
        &st,
        &ts,
        BrandIconPool::global(),
        true,
        16.0,
        16.0,
        920.0,
        16.0,
        1180.0,
        1.0,
        pal,
    );
    assert!(texts.iter().any(|t| t.text == "来源占比 Top 5"));
    assert!(hits
        .iter()
        .any(|h| h.action == HitAction::ToggleTokenShareMode(false)));
    assert!(hits
        .iter()
        .any(|h| h.action == HitAction::ToggleTokenShareMode(true)));
    assert!(hits.iter().any(|h| h
        .tooltip
        .as_ref()
        .is_some_and(|ls| ls.iter().any(|l| l.contains("总 Token")))));

    // Share card model/source toggle produces distinct hit targets.
    let (mut ts_texts, mut ts_hits) = (Vec::new(), Vec::new());
    render_bento_share_card(
        &mut pm.as_mut(),
        &mut ts_texts,
        &mut ts_hits,
        &st,
        &dash,
        &ts,
        16.0,
        16.0,
        360.0,
        1.0,
        true,
        PaletteId::Indigo,
        pal,
    );
    assert!(ts_hits
        .iter()
        .any(|h| matches!(h.action, HitAction::SelectTokenSource(_))));

    // Heatmap 4-metric summary & BeforeCollection outlines.
    let mut hd = DashboardViewData::default();
    for (i, cell) in hd.heatmap.iter_mut().enumerate() {
        *cell = HeatmapDayCell {
            ymd: (2026, 12, 1),
            total_tokens: if (70..=74).contains(&i) {
                10_000
            } else if i == 76 {
                50_000
            } else {
                0
            },
            cost_f64: 1.0,
            requests: 4,
            tier: if i < 60 {
                HeatmapTier::BeforeCollection
            } else if (70..=76).contains(&i) && i != 75 {
                HeatmapTier::Level2
            } else {
                HeatmapTier::Zero
            },
        };
    }
    let hs = compute_heatmap_stats(&hd.heatmap);
    assert_eq!(hs.active_days, 6);
    assert_eq!(hs.longest_streak, 5);
    assert_eq!(hs.peak_tokens, 50_000);
    let (mut ht, mut hh) = (Vec::new(), Vec::new());
    render_bento_heatmap(
        &mut pm.as_mut(),
        &mut ht,
        &mut hh,
        &hd,
        true,
        Some(72),
        None,
        16.0,
        16.0,
        860.0,
        true,
        1.0,
        pal,
    );
    for lbl in ["活跃天数", "最长连续", "单日峰值", "日均 Token"] {
        assert!(
            ht.iter().any(|t| t.text == lbl),
            "missing heatmap metric {lbl}"
        );
    }
    assert!(hh.iter().any(|h| h
        .tooltip
        .as_ref()
        .is_some_and(|ls| ls.iter().any(|l| l == "请求数 4 次"))));
    Ok(())
}

#[test]
fn d60c_tier_badges_hidden_when_absent_and_settings_override_roundtrip() -> Result<(), String> {
    let pal = resolve_palette_preset(false, PaletteId::Blue);
    let pal_hc = resolve_palette_preset(false, PaletteId::Hc);
    let (ebg, efg, ebdr) = tier_pill_colors("Free", false, PaletteId::Blue, pal);
    assert_eq!((ebg, efg, ebdr), (pal.well_inset, pal.text_secondary, None));
    let (tbg, tfg, _) = tier_pill_colors("Ultra", false, PaletteId::Blue, pal);
    assert_eq!((tbg, tfg), (pal.button_top, pal.button_text));
    assert!(tier_pill_colors("Pro", false, PaletteId::Hc, pal_hc)
        .2
        .is_some());

    let mut pm = Pixmap::new(300, 100).ok_or("pixmap")?;
    let mut texts = Vec::new();
    assert_eq!(
        draw_tier_badge_main(
            &mut pm.as_mut(),
            &mut texts,
            None,
            10.0,
            10.0,
            80.0,
            1.0,
            false,
            PaletteId::Blue,
            pal
        ),
        0.0
    );
    assert_eq!(
        draw_tier_badge_main(
            &mut pm.as_mut(),
            &mut texts,
            Some("   "),
            10.0,
            10.0,
            80.0,
            1.0,
            false,
            PaletteId::Blue,
            pal
        ),
        0.0
    );
    assert!(
        draw_tier_badge_main(
            &mut pm.as_mut(),
            &mut texts,
            Some("Pro"),
            10.0,
            10.0,
            80.0,
            1.0,
            false,
            PaletteId::Blue,
            pal
        ) > 0.0
    );
    assert_eq!(texts.len(), 1);
    assert_eq!(texts[0].text, "Pro");

    let mut card_rows = Vec::new();
    let mut mask = 0u64;
    assert_eq!(
        draw_tier_badge_card(
            &mut pm.as_mut(),
            &mut card_rows,
            &mut mask,
            None,
            10.0,
            10.0,
            80.0,
            1.0,
            false,
            PaletteId::Blue,
            pal
        ),
        0.0
    );
    assert!(
        draw_tier_badge_card(
            &mut pm.as_mut(),
            &mut card_rows,
            &mut mask,
            Some("Max"),
            10.0,
            10.0,
            80.0,
            1.0,
            false,
            PaletteId::Blue,
            pal
        ) > 0.0
    );
    assert_eq!(card_rows.len(), 1);

    // Overview hides badge for Volcengine Coding Plan / headless agy (`None`), shows for Pro.
    let mut st = (*crate::state_fixtures::fixture_m3_view_state(true)).clone();
    st.accounts = vec![
        acc(
            "volc-c",
            "火山方舟 Coding",
            None,
            vec![win("5h", 20.0, "2h")],
        ),
        acc(
            "agy-h",
            "Antigravity CLI",
            None,
            vec![win("周", 30.0, "3d")],
        ),
        acc(
            "bailian",
            "阿里云百炼",
            Some("Pro"),
            vec![win("5h", 40.0, "1h")],
        ),
    ];
    if let Some(m3) = st.m3.as_mut() {
        Arc::make_mut(m3).dashboard.ui_prefs.density = DashboardDensity::Bento;
    }
    let (mut ot, mut oh) = (Vec::new(), Vec::new());
    let mut pm2 = Pixmap::new(1400, 1000).ok_or("pixmap")?;
    render_overview_tab_with_pulse(
        &mut pm2.as_mut(),
        &mut ot,
        &mut oh,
        &st,
        &OverviewTabState::default(),
        BrandIconPool::global(),
        16.0,
        16.0,
        1200.0,
        980.0,
        0.0,
        1.0,
        pal,
        0.0,
    );
    assert_eq!(ot.iter().filter(|t| t.text == "Pro").count(), 1);
    assert!(ot.iter().all(|t| t.text != "未知" && t.text != "N/A"));

    // Settings manual `plan_tier_override` save & clear roundtrip (`schema/config.rs` 0 diff).
    let dir = std::env::temp_dir().join(format!("tpm-r12a-tier-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let mut ss = SettingsState {
        plan_accounts: vec![PlanAccountConfig {
            account_id: "volc-c".into(),
            provider: "volcengine".into(),
            region: "cn-beijing".into(),
            label: "火山方舟 Coding".into(),
            enabled: true,
            plan_scope: "coding_plan".into(),
            extra: Default::default(),
        }],
        selected_plan_idx: 0,
        acc_provider: "volcengine".into(),
        acc_region: "cn-beijing".into(),
        acc_plan_scope: "coding_plan".into(),
        acc_poll_interval: "60".into(),
        acc_alert_threshold: "20".into(),
        ..SettingsState::default()
    };
    ss.update_edit_value(EDIT_ACC_TIER_OVERRIDE, "ultra".into());
    assert!(save_plan_account_with(&mut ss, &dir, |_, _, _, _| Ok(())));
    assert_eq!(
        ss.plan_accounts[0]
            .extra
            .get("plan_tier_override")
            .and_then(serde_json::Value::as_str),
        Some("Ultra")
    );
    // Clearing override removes key from `extra`.
    ss.update_edit_value(EDIT_ACC_TIER_OVERRIDE, "   ".into());
    assert!(save_plan_account_with(&mut ss, &dir, |_, _, _, _| Ok(())));
    assert!(!ss.plan_accounts[0].extra.contains_key("plan_tier_override"));
    let _ = std::fs::remove_dir_all(&dir);
    Ok(())
}

#[test]
fn reduce_motion_0ms_and_pass2_tooltip_opaque_zero_gdi() -> Result<(), String> {
    let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    assert!(crate::main_window::anim::should_snap_instant(true));
    let mut anim = crate::main_window::anim::MainAnimState::new(true);
    assert!(anim.reduce_motion());
    let key = crate::main_window::anim::hit_action_key(&HitAction::ToggleHeatmapExpanded);
    assert_ne!(key, 0);
    anim.set_hover(key, true);
    assert!(
        !anim.is_active(),
        "reduce motion must settle in 0ms with zero active timer"
    );

    // Verify cached IDC_HAND cursor returns non-null handle without allocating per call.
    let h1 = crate::win32_sys::window_proc_nc::cached_system_cursor(true);
    let h2 = crate::win32_sys::window_proc_nc::cached_system_cursor(true);
    assert!(!h1.is_null() && h1 == h2);

    // Pass-2 tooltip renders strictly opaque (`alpha == 255`) with `+0 GDI` delta.
    let mut dib = crate::win32_sys::dib::DibSurface::new(320, 160)?;
    let mut layout = OverlayLayout::default();
    let lines = vec!["配额详情".to_string(), "剩余 54% · 2d 后重置".to_string()];
    let rect = layout
        .push_hover_tooltip(&lines, 40.0, 60.0, 320.0, 160.0, 1.0)
        .ok_or("tip rect")?;
    let mut ov_texts = Vec::new();
    let mut hits = Vec::new();
    let pal = resolve_palette_preset(true, PaletteId::Blue);
    let gdi_before = crate::win32_sys::metrics::collect_process_metrics().gdi_objects;
    crate::main_window::overlay::render_overlays_pass2(
        &mut dib,
        &layout,
        &mut ov_texts,
        &mut hits,
        BrandIconPool::global(),
        None,
        None,
        160.0,
        1.0,
        pal,
    )?;
    let gdi_after = crate::win32_sys::metrics::collect_process_metrics().gdi_objects;
    assert_eq!(gdi_before, gdi_after, "Pass-2 tooltip must add +0 GDI");
    let cx = (rect[0] + rect[2] / 2).clamp(0, 319) as usize;
    let cy = (rect[1] + rect[3] / 2).clamp(0, 159) as usize;
    let px = dib.pixels();
    let off = (cy * 320 + cx) * 4;
    assert_eq!(
        px[off + 3],
        255,
        "Pass-2 tooltip center pixel must be opaque"
    );
    let _ = parse_hex_rgb(pal.card_elevated).ok_or("card_elevated")?;
    let _ = (MainWindowSurface::new, SharedRenderer::new, Instant::now);
    Ok(())
}
