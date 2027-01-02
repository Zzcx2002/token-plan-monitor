#![forbid(unsafe_code)]

//! Semantic fixture invariants for `UI-H4B-P3-02` (`--features ui-snapshot`, zero PNG edits).

use crate::main_window::sidebar::APP_VERSION_LABEL;
use crate::main_window::snapshot_hooks::{
    render_main_window_snapshot_with_opts, MainSnapshotParams, SidebarSnapshotOpts,
};
use crate::main_window::tab_history::HistoryTabState;
use crate::main_window::tab_overview::OverviewTabState;
use crate::main_window::tab_tokens::TokensTabState;
use crate::main_window::tokens_legends::fold_three_dims;
use crate::state_fixtures::fixture_view_state;
use crate::state_m3::MainTab;
use crate::state_m3_fixture::fixture_m3_view_data;
use crate::surfaces::SharedRenderer;
use crate::ui_snapshot_scenes::{build_snapshot_scenes, synthetic_state};
use crate::ui_snapshot_scenes_r10b::{base_r10b_hookup_settings, showcase_r10b_hookup_settings};
use crate::ui_snapshot_scenes_r11::overview_r11_bento_state;
use crate::win32_sys::dwrite::{begin_test_text_capture, take_test_text_capture};

fn is_bare_hhmm(s: &str) -> bool {
    let b = s.trim().as_bytes();
    b.len() == 5
        && b[2] == b':'
        && b[0].is_ascii_digit()
        && b[1].is_ascii_digit()
        && b[3].is_ascii_digit()
        && b[4].is_ascii_digit()
}

fn capture_scene(
    renderer: &SharedRenderer,
    id: &str,
) -> Result<(u32, u32, Vec<u8>, Vec<String>), String> {
    let scene = build_snapshot_scenes()
        .into_iter()
        .find(|s| s.id == id)
        .ok_or_else(|| format!("missing scene {id}"))?;
    begin_test_text_capture();
    let res = (scene.render)(renderer);
    let captured = take_test_text_capture();
    let (_w_dp, _h_dp, frame) = res?;
    Ok((frame.width, frame.height, frame.bgra, captured))
}

#[test]
fn invariant_hookup_9cli_showcase_fits_920x640_without_dashed_placeholders() -> Result<(), String> {
    let _gui_guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    assert!(SidebarSnapshotOpts::default().show_edit_placeholders);
    assert!(showcase_r10b_hookup_settings().hookup_key_row_collapsed);
    assert!(!base_r10b_hookup_settings().hookup_key_row_collapsed);

    let renderer = SharedRenderer::new();
    let cli_labels = [
        "Claude Code",
        "Codex",
        "Hermes",
        "OpenClaw",
        "OpenCode",
        "Kimi Code",
        "ZCode",
        "MiniMax Code",
        "Qwen Code",
    ];
    let mut dark_showcase_bgra = Vec::new();
    for id in [
        "main/hookup_r10b_plan_first_9cli/dark/100pct",
        "main/hookup_r10b_plan_first_9cli/light/100pct",
    ] {
        let (w, h, bgra, captured) = capture_scene(&renderer, id)?;
        assert_eq!((w, h), (920, 640), "{id} dimensions");
        for lbl in cli_labels {
            assert!(
                captured.iter().any(|t| t.contains(lbl)),
                "{id} missing CLI card label `{lbl}`"
            );
        }
        assert!(
            captured.iter().any(|t| t.contains("预览并一键接入")),
            "{id} missing primary CTA"
        );
        assert!(
            captured.iter().any(|t| t.contains("ark-code-latest")),
            "{id} missing unified model text"
        );
        if id.contains("/dark/") {
            dark_showcase_bgra = bgra;
        }
    }

    let st = synthetic_state(true);
    let ov = OverviewTabState::default();
    let tk = TokensTabState::default();
    let se = showcase_r10b_hookup_settings();
    let mut hs_off = HistoryTabState::default();
    let frame_off = render_main_window_snapshot_with_opts(
        MainSnapshotParams {
            state: &st,
            tab: MainTab::Hookup,
            w_dp: 920.0,
            h_dp: 640.0,
            dpi_pct: 100,
            scroll_y: 92.0,
            overview: &ov,
            tokens: &tk,
            history: &mut hs_off,
            settings: &se,
        },
        SidebarSnapshotOpts {
            show_edit_placeholders: false,
            ..SidebarSnapshotOpts::default()
        },
        &renderer,
    )?;
    assert_eq!(frame_off.bgra, dark_showcase_bgra);

    let mut hs_on = HistoryTabState::default();
    let frame_on = render_main_window_snapshot_with_opts(
        MainSnapshotParams {
            state: &st,
            tab: MainTab::Hookup,
            w_dp: 920.0,
            h_dp: 640.0,
            dpi_pct: 100,
            scroll_y: 92.0,
            overview: &ov,
            tokens: &tk,
            history: &mut hs_on,
            settings: &se,
        },
        SidebarSnapshotOpts {
            show_edit_placeholders: true,
            ..SidebarSnapshotOpts::default()
        },
        &renderer,
    )?;
    assert_ne!(
        frame_on.bgra, dark_showcase_bgra,
        "showcase scene must omit dashed edit placeholder overlays"
    );
    Ok(())
}

#[test]
fn invariant_history_multiday_scenes_forbid_bare_hhmm_labels() -> Result<(), String> {
    let _gui_guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let m3 = fixture_m3_view_data();
    assert!(!m3.history.cycles.is_empty());
    let mut sample_count = 0usize;
    for cyc in &m3.history.cycles {
        for sample in &cyc.samples {
            sample_count += 1;
            assert!(
                !is_bare_hhmm(&sample.timestamp_label),
                "fixture cycle leaked bare HH:MM label `{}`",
                sample.timestamp_label
            );
        }
    }
    assert!(sample_count >= 2);

    let renderer = SharedRenderer::new();
    for id in [
        "main/history/dark/100pct",
        "main/history_r11_plans_wide_1440/light/100pct",
        "main/history_r11_metered_wide_1280/dark/100pct",
    ] {
        let (_w, _h, _bgra, captured) = capture_scene(&renderer, id)?;
        for txt in &captured {
            assert!(!is_bare_hhmm(txt), "{id} rendered bare HH:MM label `{txt}`");
        }
        assert!(
            captured
                .iter()
                .any(|t| t.contains("12-24") || t.contains("12-30") || t.contains("12/")),
            "{id} missing multi-day date label"
        );
    }
    Ok(())
}

#[test]
fn invariant_island_expanded_showcase_has_3cat_dims_and_bot_badge() -> Result<(), String> {
    let _gui_guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    for st in [
        synthetic_state(true),
        synthetic_state(false),
        (*fixture_view_state(true, false)).clone(),
        (*fixture_view_state(false, false)).clone(),
    ] {
        let (a, b, c) = fold_three_dims(st.metered.today_dims);
        assert!(a > 0 && b > 0 && c > 0, "expected non-zero 3-cat dims");
        assert_eq!(a + b + c, st.metered.today_tokens);
    }

    let renderer = SharedRenderer::new();
    for id in [
        "island/expanded_approval_models/dark/125pct",
        "island/expanded/dark/100pct",
        "island/expanded/light/100pct",
    ] {
        let (_w, _h, _bgra, captured) = capture_scene(&renderer, id)?;
        for prefix in ["输入 ", "输出 ", "缓存读 "] {
            assert!(
                captured.iter().any(|t| t.contains(prefix)),
                "{id} missing `{prefix}` token strip label"
            );
        }
        for banned in ["缓存写", "cache_write", "cacheWrite"] {
            assert!(
                !captured.iter().any(|t| t.contains(banned)),
                "{id} leaked 4th-category display label `{banned}`"
            );
        }
        if id == "island/expanded_approval_models/dark/125pct" {
            assert!(
                captured.iter().any(|t| t.trim() == "Bot"),
                "{id} missing Bot badge row"
            );
        }
    }
    Ok(())
}

#[test]
fn invariant_overview_bento_showcase_expanded_sidebar_healthy_account_and_hero_parity(
) -> Result<(), String> {
    let _gui_guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    for is_dark in [false, true] {
        let base = synthetic_state(is_dark);
        let st = overview_r11_bento_state(&base, is_dark);
        assert!(
            st.accounts
                .iter()
                .any(|a| !a.is_stale && a.last_error.is_none() && a.tone == "ok"),
            "overview showcase must include at least 1 healthy account"
        );
        assert!(
            st.accounts
                .iter()
                .any(|a| a.tone == "warning" || a.is_stale),
            "overview showcase must include at least 1 warning account"
        );
        assert_eq!(st.agent_overflow, 0);
        let m3 = st.m3.as_ref().ok_or("missing m3")?;
        let hero = &m3.dashboard.hero;
        let expected_total: usize = m3
            .agent_groups
            .iter()
            .map(|g| usize::from(!g.is_orphan) + g.subagents.len())
            .sum();
        let expected_active_p: usize = m3
            .agent_groups
            .iter()
            .filter(|g| !g.is_orphan && g.parent.phase.is_pulsing())
            .count();
        let expected_active_s: usize = m3
            .agent_groups
            .iter()
            .flat_map(|g| g.subagents.iter())
            .filter(|s| s.phase.is_pulsing())
            .count();
        assert_eq!(usize::from(hero.total_agent_count), st.agents.len());
        assert_eq!(usize::from(hero.total_agent_count), expected_total);
        assert_eq!(usize::from(hero.active_agent_count), expected_active_p);
        assert_eq!(usize::from(hero.active_subagent_count), expected_active_s);
    }

    let renderer = SharedRenderer::new();
    for id in [
        "main/overview_r11_bento/light/100pct",
        "main/overview_r11_bento/dark/100pct",
    ] {
        let (_w, _h, _bgra, captured) = capture_scene(&renderer, id)?;
        assert!(
            captured.iter().any(|t| t == APP_VERSION_LABEL),
            "{id} missing expanded sidebar footer version {APP_VERSION_LABEL}"
        );
        assert!(
            captured.iter().any(|t| t == "立即刷新"),
            "{id} missing expanded 184dp sidebar refresh label"
        );
        assert!(
            !captured
                .iter()
                .any(|t| t.trim() == "41" || t.contains("41 ") || t.contains("/41")),
            "{id} leaked synthetic 41-agent blowup"
        );
    }
    Ok(())
}
