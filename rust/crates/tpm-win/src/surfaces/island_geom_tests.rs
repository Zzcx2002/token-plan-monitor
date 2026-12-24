use super::*;
use crate::surfaces::layered_shadow::{draw_layered_shadow, island_shadow_spec};
use crate::win32_sys::window_proc_nc::{hit_test_layered_pad, HTCLIENT, HTTRANSPARENT};
use tiny_skia::Pixmap;
use tpm_core::presentation::{parse_hex_rgb, DARK_PALETTE};

fn sample_agent(phase: AgentPhase, title: &str, status_text: &str) -> AgentRowView {
    AgentRowView {
        title: title.to_string(),
        brand_id: "claude".to_string(),
        phase,
        status_text: status_text.to_string(),
        is_subagent: false,
        is_last_child: false,
        elapsed_label: "01:23".to_string(),
        subagent_count: 0,
        subagent_kind: String::new(),
        elapsed_base_secs: Some(83),
        is_orca: false,
        source: "hook".to_string(),
    }
}

#[test]
fn island_dark_theme_matches_frozen_obsidian_tokens() {
    let hex = |s: &str| {
        let (r, g, b) = parse_hex_rgb(s).unwrap_or((0, 0, 0));
        [r, g, b]
    };
    assert_eq!(ISLAND_DARK.shell, hex("#14161B"));
    assert_eq!(ISLAND_DARK.shell, hex(DARK_PALETTE.island_surface));
    assert_eq!(ISLAND_DARK.border, hex("#2B303C"));
    assert_eq!(ISLAND_DARK.border, hex(DARK_PALETTE.island_border));
    assert!((ISLAND_DARK.shadow_max_alpha - 0.34).abs() < f32::EPSILON);
    assert_eq!(ISLAND_DARK.parent_row, hex("#21252F"));
    assert_eq!(ISLAND_DARK.parent_border, hex("#343A48"));
    assert_eq!(ISLAND_DARK.subagent_row, hex("#1E192B"));
    assert_eq!(ISLAND_DARK.subagent_border, [197, 176, 232, 66]);
    assert_eq!(ISLAND_DARK.subagent_tag, hex("#312748"));
    assert_eq!(ISLAND_DARK.subagent_tag_text, hex("#CFB3FF"));
    assert_eq!(ISLAND_DARK.subagent_title, hex("#BCC4D2"));
    assert_eq!(ISLAND_DARK.approval_row, hex("#2A2015"));
    assert_eq!(ISLAND_DARK.approval_border, [245, 158, 11, 102]);
    assert_eq!(ISLAND_DARK.approval_bar, hex("#F59E0B"));
    assert_eq!(ISLAND_DARK.approval_pill, hex("#463118"));
    assert_eq!(ISLAND_DARK.approval_pill_text, hex("#FFC878"));
    assert_eq!(ISLAND_DARK.model_well, hex("#0E1015"));
    assert_eq!(ISLAND_DARK.model_well_border, hex("#242936"));
    assert_eq!(ISLAND_DARK.model_well_muted, hex("#939BA9"));
    assert_eq!(ISLAND_DARK.delta_bg, hex("#182B44"));
    assert_eq!(ISLAND_DARK.delta_text, hex("#85C2FF"));
    assert_eq!(ISLAND_DARK.overflow_link, hex("#409CFF"));
    assert_eq!(ISLAND_DARK.openclaw_backing_alpha, 89);
    assert_eq!(ISLAND_DARK.openclaw_border_alpha, 72);
}

#[test]
fn capsule_radius_and_adaptive_widths_match_v2_spec() {
    assert!((island_corner_radius_dp(false, 34.0) - 17.0).abs() < f32::EPSILON);
    assert!((island_corner_radius_dp(false, 28.0) - 14.0).abs() < f32::EPSILON);
    assert!((island_corner_radius_dp(true, 120.0) - 20.0).abs() < f32::EPSILON);

    let empty = BTreeSet::new();
    let mut st = (*crate::state::fixture_view_state(false, false)).clone();
    st.agents.clear();
    assert_eq!(
        island_target_size_dp(false, &empty, 0, &st, 900.0),
        (132.0, 28.0)
    );
    st.agents
        .push(sample_agent(AgentPhase::Idle, "Claude", "等待中"));
    assert_eq!(
        island_target_size_dp(false, &empty, 0, &st, 900.0),
        (132.0, 28.0)
    );

    let long_title = "这是一个非常非常非常非常非常非常非常非常长的会话标题测试";
    for (phase, status, expected_pill) in [
        (AgentPhase::WaitingApproval, "等待审批", "待审批"),
        (AgentPhase::Running, "执行中", "执行中"),
        (AgentPhase::Completed, "已完成", "已完成"),
        (AgentPhase::Waiting, "等待输入", "等待输入"),
        (AgentPhase::Idle, "idle", "等待中"),
    ] {
        let row = sample_agent(phase, long_title, status);
        assert_eq!(status_pill_label(&row), expected_pill);
        st.agents = vec![row];
        let (w, h) = island_target_size_dp(false, &empty, 0, &st, 900.0);
        if phase != AgentPhase::Idle {
            assert!((176.0..=328.0).contains(&w));
            assert!((h - 34.0).abs() < f64::EPSILON);
        }
        let (wd, hd) = island_target_size_dp(false, &empty, 12_300, &st, 900.0);
        assert!((176.0..=372.0).contains(&wd));
        assert!((hd - 34.0).abs() < f64::EPSILON);
    }
}

#[test]
fn summary_pill_uses_only_state_agents_and_zero_brackets() {
    assert_eq!(island_summary_pill(&[]), ("空闲".to_string(), "muted"));
    let mut sub_run = sample_agent(AgentPhase::Running, "S", "执行中");
    sub_run.is_subagent = true;
    let rows = vec![sample_agent(AgentPhase::WaitingApproval, "A", "待审批")];
    assert_eq!(
        island_summary_pill(&rows),
        ("1 个待审批".to_string(), "warning")
    );
    assert_eq!(
        island_summary_pill(&[
            sample_agent(AgentPhase::WaitingApproval, "A", "待审批"),
            sub_run.clone(),
        ]),
        ("1 个待审批".to_string(), "warning")
    );
    assert_eq!(
        island_summary_pill(&[sample_agent(AgentPhase::Running, "A", "执行中"), sub_run]),
        ("1 主 · 1 子活跃".to_string(), "info")
    );
    assert_eq!(
        island_summary_pill(&[sample_agent(AgentPhase::Completed, "A", "已完成")]),
        ("刚刚完成".to_string(), "ok")
    );
    assert_eq!(
        island_summary_pill(&[sample_agent(AgentPhase::Waiting, "A", "等待输入")]),
        ("1 个等待中".to_string(), "waiting")
    );
    assert_eq!(
        island_summary_pill(&[sample_agent(AgentPhase::Idle, "A", "idle")]),
        ("空闲".to_string(), "muted")
    );
    assert_eq!(localized_subagent_role("Worker"), "执行");
    assert_eq!(localized_subagent_role("Explore"), "探索");
}

#[test]
fn island_brand_icons_stay_inside_shadow_pad_and_centered() {
    let icons = BrandIconPool::global();
    for dpi_scale in [1.0_f64, 2.0_f64] {
        let s = dpi_scale as f32;
        let pad = shadow_pad_px(ISLAND_SHADOW_PAD_DP, dpi_scale);
        let pad_dp = pad as f32 / s;
        let cw = (240.0 * dpi_scale).round() as u32;
        let ch = (34.0 * dpi_scale).round() as u32;
        let tw = cw + (pad as u32) * 2;
        let th = ch + (pad as u32) * 2;
        for (brand_id, x_dp, size_dp, is_dark) in [
            ("claude", 30.0_f32, 16.0_f32, true),
            ("openclaw", 30.0_f32, 16.0_f32, true),
            ("claude", 33.0_f32, 14.0_f32, true),
            ("codex", 12.0_f32, 12.0_f32, false),
        ] {
            let Some(mut pm) = Pixmap::new(tw, th) else {
                return;
            };
            let y_dp = 17.0 - size_dp * 0.5;
            let mut view = pm.as_mut();
            draw_island_brand_icon(
                &mut view, icons, brand_id, pad_dp, x_dp, y_dp, size_dp, s, is_dark,
            );
            let data = pm.data();
            let (mut min_x, mut max_x, mut min_y, mut max_y) = (tw, 0u32, th, 0u32);
            let mut found = false;
            for y in 0..th {
                for x in 0..tw {
                    if data[((y * tw + x) * 4 + 3) as usize] > 8 {
                        found = true;
                        min_x = min_x.min(x);
                        max_x = max_x.max(x);
                        min_y = min_y.min(y);
                        max_y = max_y.max(y);
                    }
                }
            }
            assert!(found, "expected non-empty pixels for {brand_id}");
            let p = pad as u32;
            assert!(
                min_x >= p && max_x < p + cw && min_y >= p && max_y < p + ch,
                "{brand_id}@{dpi_scale}x escaped capsule: ({min_x},{min_y})..({max_x},{max_y}) vs pad={p} ({cw}x{ch})"
            );
            let cy = (min_y + max_y) as f32 * 0.5;
            let expected_cy = pad as f32 + 17.0 * s;
            assert!(
                (cy - expected_cy).abs() <= 2.0 * s,
                "{brand_id}@{dpi_scale}x off-center vertically: {cy} vs {expected_cy}"
            );
        }
    }
}

#[test]
fn shadow_eight_layers_preserve_outer_ring_alpha_zero_and_dpi_hit_pad() {
    for dpi_scale in [1.0_f64, 2.0_f64] {
        for is_dark in [false, true] {
            let pad = shadow_pad_px(ISLAND_SHADOW_PAD_DP, dpi_scale);
            let cw = (220.0 * dpi_scale).round() as u32;
            let ch = (34.0 * dpi_scale).round() as u32;
            let tw = cw + (pad as u32) * 2;
            let th = ch + (pad as u32) * 2;
            let r_px = island_corner_radius_dp(false, 34.0) * dpi_scale as f32;
            let Some(mut pm) = Pixmap::new(tw, th) else {
                return;
            };
            let mut view = pm.as_mut();
            draw_layered_shadow(
                &mut view,
                cw,
                ch,
                pad,
                r_px,
                dpi_scale as f32,
                island_shadow_spec(is_dark),
            );
            let data = pm.data();
            for x in 0..tw {
                assert_eq!(data[((x) * 4 + 3) as usize], 0);
                assert_eq!(data[(((th - 1) * tw + x) * 4 + 3) as usize], 0);
            }
            for y in 0..th {
                assert_eq!(data[((y * tw) * 4 + 3) as usize], 0);
                assert_eq!(data[((y * tw + tw - 1) * 4 + 3) as usize], 0);
            }
            let cfg = island_hit_pad(false, 34.0, dpi_scale);
            let rc = (0, 0, tw as i32, th as i32);
            assert_eq!(hit_test_layered_pad(pad, pad, rc, cfg), HTTRANSPARENT);
            assert_eq!(
                hit_test_layered_pad(pad + (cw / 2) as i32, pad + (ch / 2) as i32, rc, cfg),
                HTCLIENT
            );
        }
    }
}
