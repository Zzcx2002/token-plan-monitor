#![forbid(unsafe_code)]

//! Wave R12A diff-only snapshot registry, Gate #7 opaque alpha, Pass-2 Tooltip, and Gate #9 text checks.

use std::collections::HashSet;

use crate::gate9_display_text_tests::check_display_text;
use crate::main_window::chrome::layout_hover_tooltip;
use crate::main_window::settings::SettingsState;
use crate::main_window::snapshot_hooks::{
    render_main_window_snapshot_with_opts, MainSnapshotParams,
};
use crate::main_window::tab_history::HistoryTabState;
use crate::main_window::tab_overview::{render_overview_tab, OverviewTabState};
use crate::main_window::tab_tokens::TokensTabState;
use crate::surfaces::snapshot_hooks::RawSurfaceFrame;
use crate::surfaces::SharedRenderer;
use crate::ui_snapshot_scenes::build_snapshot_scenes;
use crate::ui_snapshot_scenes_r12a::{
    r12a_hover_tooltip_opts, r12a_overview_state_for_test, R12A_HOVER_SCROLL_Y, R12A_TOOLTIP_LINES,
};
use crate::win32_sys::dwrite::{begin_test_text_capture, take_test_text_capture};

const EXPECTED_R12A_IDS: &[&str] = &[
    "main/overview_r12a_bento/light/100pct",
    "main/overview_r12a_bento/dark/100pct",
    "main/overview_r12a_ultrawide_1440/dark/100pct",
    "main/tokens_r12a_bento_wide_1280/light/100pct",
    "main/tokens_r12a_bento_wide_1280/dark/100pct",
    "main/tokens_r12a_narrow_700/dark/100pct",
    "main/palette_r12a_indigo/light/100pct",
    "main/palette_r12a_teal/light/100pct",
    "main/palette_r12a_hc/light/100pct",
    "main/palette_r12a_hc/dark/100pct",
    "island/island_r12a_collapsed_bare/dark/100pct",
    "island/island_r12a_expanded_stripped/dark/100pct",
    "card/card_r12a_tier_and_wc/dark/100pct",
    "main/overview_r12a_hover_tooltip/dark/100pct",
];

fn px_rgba(f: &RawSurfaceFrame, x: u32, y: u32) -> (u8, u8, u8, u8) {
    let i = ((y * f.width + x) * 4) as usize;
    (f.bgra[i + 2], f.bgra[i + 1], f.bgra[i], f.bgra[i + 3])
}

#[test]
fn r12a_14_scenes_167_total_gate7_alpha_tooltip_and_gate9_text() -> Result<(), String> {
    let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let scenes = build_snapshot_scenes();
    assert_eq!(scenes.len(), 178, "expected 178 total snapshot scenes");

    let all_ids: HashSet<&str> = scenes.iter().map(|s| s.id.as_str()).collect();
    assert_eq!(all_ids.len(), 178, "duplicate scene IDs");
    for &id in EXPECTED_R12A_IDS {
        assert!(all_ids.contains(id), "missing R12A scene {id}");
    }

    let renderer = SharedRenderer::new();
    let mut violations = Vec::new();
    for scene in scenes {
        if !EXPECTED_R12A_IDS.contains(&scene.id.as_str()) {
            continue;
        }
        let is_tip = scene.variant == "overview_r12a_hover_tooltip";
        begin_test_text_capture();
        let (_, _, frame) = (scene.render)(&renderer)?;
        let texts = take_test_text_capture();
        if scene.surface == "main" || scene.surface == "card" {
            assert!(frame.opaque);
            assert!(frame.bgra.as_chunks::<4>().0.iter().all(|p| p[3] == 255));
        } else {
            assert!(!frame.opaque);
            for x in 0..frame.width {
                assert_eq!(px_rgba(&frame, x, 0).3, 0);
                assert_eq!(px_rgba(&frame, x, frame.height - 1).3, 0);
            }
        }
        if is_tip {
            let st = r12a_overview_state_for_test(true);
            let ov = OverviewTabState {
                overview_mode: 1,
                ..OverviewTabState::default()
            };
            let pal = crate::render::palette_presets::resolve_palette_preset(
                true,
                crate::state_dashboard::PaletteId::Blue,
            );
            let mut pm = tiny_skia::Pixmap::new(920, 640).ok_or("pixmap")?;
            let (mut t_tmp, mut hits) = (Vec::new(), Vec::new());
            render_overview_tab(
                &mut pm.as_mut(),
                &mut t_tmp,
                &mut hits,
                &st,
                &ov,
                renderer.icons,
                72.0,
                40.0,
                832.0,
                640.0,
                R12A_HOVER_SCROLL_Y,
                1.0,
                pal,
            );
            let target_hit = hits
                .iter()
                .rev()
                .find(|h| {
                    h.tooltip
                        .as_ref()
                        .is_some_and(|ls| ls.iter().any(|l| l == R12A_TOOLTIP_LINES[0]))
                })
                .ok_or("missing waiting approval tooltip hit region")?;
            let lines: Vec<String> = target_hit.tooltip.clone().unwrap_or_default();
            let ax = target_hit.x + target_hit.w * 0.5;
            let ay = target_hit.y + target_hit.h * 0.5;
            let spec = layout_hover_tooltip(&lines, ax, ay, 920.0, 640.0)
                .ok_or("R12A tooltip layout missing")?;
            let [tx, ty, tw, th] = spec.rect;
            assert!(tx >= 0.0 && ty >= 0.0 && tx + tw <= 920.0 && ty + th <= 640.0);
            assert!(
                (target_hit.y - (ty + th)).abs() <= 24.0,
                "tooltip must anchor next to Col 5 pill: hit_y={} tip_bot={}",
                target_hit.y,
                ty + th
            );
            let (r, g, b, a) = px_rgba(&frame, (tx + tw * 0.5) as u32, (ty + 3.0) as u32);
            assert_eq!(a, 255);
            assert_eq!((r, g, b), (42, 46, 56), "expected BLUE_DARK card_elevated");
            let mut no_hov = r12a_hover_tooltip_opts();
            no_hov.hover_action = None;
            let mut ht = HistoryTabState::default();
            let base_frame = render_main_window_snapshot_with_opts(
                MainSnapshotParams {
                    state: &st,
                    tab: crate::state_m3::MainTab::Overview,
                    w_dp: 920.0,
                    h_dp: 640.0,
                    dpi_pct: 100,
                    scroll_y: R12A_HOVER_SCROLL_Y,
                    overview: &ov,
                    tokens: &TokensTabState::default(),
                    history: &mut ht,
                    settings: &SettingsState {
                        prefers_reduced_motion: true,
                        ..SettingsState::default()
                    },
                },
                no_hov,
                &renderer,
            )?;
            let diff_px = frame
                .bgra
                .as_chunks::<4>()
                .0
                .iter()
                .zip(base_frame.bgra.as_chunks::<4>().0.iter())
                .filter(|(a, b)| {
                    a[0].abs_diff(b[0]) > 2 || a[1].abs_diff(b[1]) > 2 || a[2].abs_diff(b[2]) > 2
                })
                .count();
            assert!(
                diff_px > 500,
                "expected active Bento card hover wash/rim pixel diff > 500, got {diff_px}"
            );
        }
        if scene.variant == "card_r12a_tier_and_wc" {
            for must in ["Max", "Pro", "Lite", "火山方舟 Coding Plan", "grampus"] {
                assert!(
                    texts.iter().any(|t| t.contains(must)),
                    "card_r12a_tier_and_wc missing {must}; texts={texts:?}"
                );
            }
            assert!(
                !texts.iter().any(|t| t.contains("+1 个套餐账号")),
                "4th account must be visible, not collapsed"
            );
        }
        if scene.variant == "tokens_r12a_narrow_700" {
            for must in [
                "Bento",
                "经典",
                "模型归因明细",
                "模型",
                "来源",
                "输入",
                "输出",
                "缓存读",
                "合计",
            ] {
                assert!(
                    texts.iter().any(|t| t.starts_with(must)),
                    "tokens_r12a_narrow_700 missing {must}; texts={texts:?}"
                );
            }
            assert!(!texts.iter().any(|t| t.starts_with("请求数")));
            assert!(!texts.iter().any(|t| t.starts_with("命中率")));
        }
        for txt in texts {
            if let Some(reason) = check_display_text(&txt, false) {
                violations.push(format!("[{}] {}", scene.id, reason));
            }
        }
    }
    assert!(violations.is_empty(), "Gate #9 violations: {violations:?}");
    Ok(())
}

#[test]
fn r12a_tokens_kpi_reconciles_with_table_and_recomputes_on_cross_filter() -> Result<(), String> {
    use crate::main_window::bento_tokens::build_kpi_tiles;
    use crate::main_window::bento_tokens_trend::build_trend_buckets;
    use crate::state_dashboard::{DashboardDensity, PaletteId};

    let base = crate::state_fixtures::fixture_view_state(true, false);
    let st = crate::ui_snapshot_scenes_r11::r11_rich_state(
        &base,
        true,
        PaletteId::Blue,
        DashboardDensity::Bento,
    );
    let m3 = st.m3.as_ref().ok_or("m3 missing")?;
    let ts_all = TokensTabState::default();
    let trend_all = build_trend_buckets(&m3.dashboard, &ts_all, &m3.token_stats);
    let k_all = build_kpi_tiles(&st, &ts_all, &m3.dashboard, &trend_all);
    assert_eq!(k_all[0].value, "1.31M");
    assert!(k_all[0].sub.contains("119 次"), "sub={}", k_all[0].sub);
    assert!(k_all[1].value.contains("18.64"), "val={}", k_all[1].value);
    assert_eq!(k_all[2].value, "72.8%");

    let ts_cf = TokensTabState {
        model_filter: Some("deepseek-v4-pro".to_string()),
        ..TokensTabState::default()
    };
    let trend_cf = build_trend_buckets(&m3.dashboard, &ts_cf, &m3.token_stats);
    let k_cf = build_kpi_tiles(&st, &ts_cf, &m3.dashboard, &trend_cf);
    assert_eq!(k_cf[0].value, "237.0K");
    assert!(k_cf[0].sub.contains("27 次"), "sub={}", k_cf[0].sub);
    assert!(k_cf[1].value.contains("3.37"), "val={}", k_cf[1].value);
    assert!(k_cf[1].sub.contains("6.7%"), "sub={}", k_cf[1].sub);
    assert!(!k_cf[1].sub.contains("37.3%"));
    assert_eq!(k_cf[2].value, "70.0%");
    assert!(k_cf[2].sub.contains("0.81"), "sub={}", k_cf[2].sub);
    assert!(!k_cf[2].sub.contains("4.20"));
    let expected_peak = trend_cf
        .iter()
        .max_by_key(|b| b.total())
        .map(|b| b.label.clone())
        .ok_or("peak")?;
    assert!(
        k_cf[3].sub.contains(&expected_peak),
        "expected filtered peak {expected_peak} in {}",
        k_cf[3].sub
    );
    Ok(())
}

#[test]
fn visible_card_agent_rows_propagates_collapsed_phase() {
    let st = r12a_overview_state_for_test(true);
    let rows = crate::state_m3::visible_card_agent_rows(&st);
    assert!(!rows.is_empty());
    assert_eq!(rows[0].0.brand_id, "antigravity");
    assert_eq!(rows[0].0.title, "Antigravity · grampus");
    assert_eq!(rows[0].1, crate::state::AgentPhase::WaitingApproval);
}
