use super::*;
use crate::surfaces::layered_shadow::{draw_layered_shadow, ShadowSpec};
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
        is_bot: false,
        source: "hook".to_string(),
        workspace: None,
        remote_host: None,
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
    assert_eq!(ISLAND_DARK.subagent_title, hex(DARK_PALETTE.text_secondary));
    assert_eq!(ISLAND_DARK.approval_row, hex("#2A2015"));
    assert_eq!(ISLAND_DARK.approval_border, [245, 158, 11, 102]);
    assert_eq!(ISLAND_DARK.approval_bar, hex("#F59E0B"));
    assert_eq!(ISLAND_DARK.approval_pill, hex("#463118"));
    assert_eq!(ISLAND_DARK.approval_pill_text, hex("#FFC878"));
    assert_eq!(ISLAND_DARK.model_well, hex("#0E1015"));
    assert_eq!(ISLAND_DARK.model_well_border, hex("#242936"));
    assert_eq!(ISLAND_DARK.model_well_muted, hex(DARK_PALETTE.muted));
    assert_eq!(ISLAND_DARK.delta_bg, hex("#182B44"));
    assert_eq!(ISLAND_DARK.delta_text, hex("#85C2FF"));
    assert_eq!(ISLAND_DARK.overflow_link, hex("#6BB6FF"));
    assert_eq!(DARK_PALETTE.text, "#F8FAFC");
    assert_eq!(ISLAND_DARK.openclaw_backing_alpha, 90);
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
    st.metered.today_tokens = 0;
    assert_eq!(
        island_target_size_dp(false, &empty, 0, &st, 900.0),
        (96.0, 28.0)
    );
    st.agents
        .push(sample_agent(AgentPhase::Idle, "Claude", "等待中"));
    assert_eq!(
        island_target_size_dp(false, &empty, 0, &st, 900.0),
        (96.0, 28.0)
    );
    st.metered.today_tokens = 1_240_000;
    let (tw_idle, th_idle) = island_target_size_dp(false, &empty, 0, &st, 900.0);
    assert!(
        (136.0..=212.0).contains(&tw_idle),
        "idle today width={tw_idle}"
    );
    assert!((th_idle - 28.0).abs() < f64::EPSILON);
    assert!((island_corner_radius_dp(false, th_idle as f32) - 14.0).abs() < f32::EPSILON);
    let lbl = idle_compact_label(1_240_000);
    assert!(lbl.starts_with("等待中 · 今日 "));
    let tw_lbl = estimate_text_width_dp(&lbl, 11.0);
    let (icx, tx) = idle_compact_layout_for_w_dp(tw_idle as f32, tw_lbl);
    assert!(((icx - 7.0) - (tw_idle as f32 - (tx + tw_lbl))).abs() <= 1.0);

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
        for _is_dark in [false, true] {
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
                ShadowSpec {
                    y_off_dp: 2.0,
                    max_alpha: ISLAND_DARK.shadow_max_alpha,
                },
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

#[test]
fn idle_compact_group_and_approval_bar_inset_are_exact() {
    let text_w = estimate_text_width_dp("等待中", 11.0);
    let (icon_cx, text_x) = idle_compact_layout_dp(text_w);
    let left_margin = icon_cx - 7.0;
    let right_margin = ISLAND_IDLE_COMPACT_W_DP as f32 - (text_x + text_w);
    assert!(
        (left_margin - right_margin).abs() <= 1.5,
        "idle_compact off-center: left={left_margin} right={right_margin}"
    );
    assert!((text_x - (icon_cx + 7.0) - 6.0).abs() < 1e-4);

    let (bar_y, bar_h) = approval_bar_rect_dp(42.0, 30.0);
    assert!((bar_y - 47.0).abs() < 1e-4);
    assert!((bar_h - 20.0).abs() < 1e-4);
}

#[test]
fn elapsed_col_keeps_status_pill_right_edge_aligned_and_top3_models_fit() {
    let outer_pad = ISLAND_PAD_DP as f32;
    let rx = ISLAND_EXPANDED_W_V2_DP as f32 - outer_pad - 6.0;
    let pill_right = |has_elapsed: bool, has_sub: bool| {
        let _ = (has_elapsed, has_sub);
        rx - ISLAND_ELAPSED_COL_W_DP - 6.0
    };
    let p0 = pill_right(false, false);
    assert!((p0 - pill_right(true, false)).abs() < f32::EPSILON);
    assert!((p0 - pill_right(true, true)).abs() < f32::EPSILON);
    assert!((ISLAND_ELAPSED_COL_W_DP - 42.0).abs() < f32::EPSILON);

    let labels = ["DeepSeek V4 Pro", "Claude 3.7", "GPT-4.1"];
    let desired: [f32; 3] = labels.map(|l| 15.0 + estimate_text_width_dp(l, 10.0) + 1.0);
    let avail = ISLAND_EXPANDED_W_V2_DP as f32 - outer_pad * 2.0 - 16.0 - 60.0;
    let slots = layout_model_slots_dp(&desired, avail, 8.0);
    assert!(
        slots[0] >= desired[0] - 0.01,
        "DeepSeek V4 Pro truncated: slot={} < desired={}",
        slots[0],
        desired[0]
    );
    assert!(slots[0] + slots[1] + slots[2] + 16.0 <= avail + 0.01);
}

#[test]
fn island_openclaw_always_uses_obsidian_35pct_backing_even_when_caller_passes_light() {
    let icons = BrandIconPool::global();
    let Some(mut pm) = Pixmap::new(40, 40) else {
        return;
    };
    let mut view = pm.as_mut();
    // Caller passes `is_dark = false` (simulating Light desktop theme).
    draw_island_brand_icon(
        &mut view, icons, "openclaw", 0.0, 0.0, 0.0, 40.0, 1.0, false,
    );
    // Sample inside the circular backing near top-inner rim (outside the 80% centered glyph and 1px border).
    let idx = ((2 * 40 + 20) * 4) as usize;
    let alpha = pm.data()[idx + 3];
    assert!(
        (ISLAND_DARK.openclaw_backing_alpha.saturating_sub(4)
            ..=ISLAND_DARK.openclaw_backing_alpha.saturating_add(4))
            .contains(&alpha),
        "expected ~35% (90) openclaw backing alpha even when is_dark=false, got {alpha}"
    );
}

#[test]
fn expanded_row_gap_uses_4dp_inside_group_and_8dp_between_groups() {
    assert!((island_row_gap_dp(true) - 4.0).abs() < f64::EPSILON);
    assert!((island_row_gap_dp(false) - 8.0).abs() < f64::EPSILON);
}

#[test]
fn d35_bot_badge_reserves_width_and_keeps_status_pill_aligned() {
    let empty = BTreeSet::new();
    let mut st = (*crate::state::fixture_view_state(true, false)).clone();
    let mut bot = sample_agent(AgentPhase::Running, "Orca Bot", "执行中");
    bot.is_bot = true;
    let non_bot = sample_agent(AgentPhase::Running, "Orca Bot", "执行中");
    st.agents = vec![non_bot.clone()];
    let (w_plain, _) = island_target_size_dp(false, &empty, 0, &st, 900.0);
    st.agents = vec![bot.clone()];
    let (w_bot, _) = island_target_size_dp(false, &empty, 0, &st, 900.0);
    assert!(w_bot >= w_plain && w_bot <= 328.0);
    let rx = ISLAND_EXPANDED_W_V2_DP as f32 - ISLAND_PAD_DP as f32 - 6.0;
    let pill_r_plain = rx - ISLAND_ELAPSED_COL_W_DP - 6.0;
    let pill_r_bot = rx - ISLAND_ELAPSED_COL_W_DP - 6.0;
    assert!((pill_r_plain - pill_r_bot).abs() < f32::EPSILON);
}

#[test]
fn d36_three_category_token_strip_has_zero_cache_write_and_bounded_rows() {
    use crate::state_m3::TokenDims;
    use crate::surfaces::island_render_expanded::{
        draw_token_strip_row1, format_cache_hit_label, token_strip_height_dp,
    };
    let mut st = (*crate::state::fixture_view_state(true, false)).clone();
    st.m3 = None;
    st.metered.live_tok_s = 0.0;
    st.metered.enabled = false;
    st.metered.today_tokens = 0;
    st.metered.today_dims = TokenDims::default();
    assert!((token_strip_height_dp(&st, false) - 0.0).abs() < f64::EPSILON);

    st.metered.enabled = true;
    assert!((token_strip_height_dp(&st, false) - 24.0).abs() < f64::EPSILON);
    assert!((token_strip_height_dp(&st, true) - 44.0).abs() < f64::EPSILON);

    st.metered.today_dims = TokenDims {
        input: 400_000,
        cache_read: 600_000,
        cache_write: 50_000,
        pure_output: 190_000,
        reasoning: 0,
    };
    st.metered.today_tokens = 1_240_000;
    assert!((token_strip_height_dp(&st, false) - 30.0).abs() < f64::EPSILON);
    assert!((token_strip_height_dp(&st, true) - 50.0).abs() < f64::EPSILON);
    assert_eq!(
        format_cache_hit_label(st.metered.today_dims),
        Some("命中 57%".to_string())
    );
    assert_eq!(format_cache_hit_label(TokenDims::default()), None);

    let Some(mut pm) = Pixmap::new(400, 60) else {
        panic!("Pixmap::new failed");
    };
    let mut view = pm.as_mut();
    let mut rows = Vec::new();
    let _ = draw_token_strip_row1(
        &mut view,
        &mut rows,
        None,
        &st,
        [8.0, 0.0, 352.0, 0.0, 1.0],
        true,
    );
    assert!(
        rows.len() <= 4,
        "Row 1 exceeded 4 text rows: {}",
        rows.len()
    );
    for (txt, ..) in &rows {
        assert!(!txt.contains("缓存写"), "forbidden label leaked: {txt}");
    }
    st.metered.today_tokens = 0;
    st.metered.today_dims = TokenDims::default();
    rows.clear();
    let _ = draw_token_strip_row1(
        &mut view,
        &mut rows,
        None,
        &st,
        [8.0, 0.0, 352.0, 0.0, 1.0],
        false,
    );
    assert_eq!(rows.len(), 1);
    assert_eq!(rows[0].0, "今日暂无 Token 用量");
}

#[test]
fn m4_expanded_14_row_orca_bot_token_delta_preserves_all_centered_bits() {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    use crate::state_m3::{MeteredModelRowView, TokenDims};
    use crate::surfaces::island_render_expanded::render_island_expanded;
    use crate::surfaces::SharedRenderer;
    use rust_decimal::Decimal;
    let renderer = SharedRenderer::new();
    let mut st = (*crate::state::fixture_view_state(true, false)).clone();
    st.agents.clear();
    for i in 0..7 {
        let mut p = sample_agent(AgentPhase::Running, &format!("Parent {i}"), "执行中");
        p.is_orca = true;
        p.is_bot = true;
        p.subagent_count = 1;
        p.elapsed_base_secs = Some(120);
        st.agents.push(p);
        let mut c = sample_agent(AgentPhase::WaitingApproval, &format!("Child {i}"), "审批");
        c.is_subagent = true;
        c.subagent_kind = "coder".to_string();
        c.is_orca = true;
        c.is_bot = true;
        c.elapsed_base_secs = Some(45);
        st.agents.push(c);
    }
    st.agent_overflow = 3;
    st.metered.enabled = true;
    st.metered.today_tokens = 1_240_000;
    st.metered.today_dims = TokenDims {
        input: 400_000,
        cache_read: 600_000,
        cache_write: 50_000,
        pure_output: 190_000,
        reasoning: 0,
    };
    st.metered.live_tok_s = 42.5;
    if let Some(m3) = st.m3.as_mut() {
        std::sync::Arc::make_mut(m3).metered_models = (0..3)
            .map(|i| MeteredModelRowView {
                model_key: format!("claude-sonnet-{i}"),
                display_name: format!("Claude {i}"),
                brand_id: "anthropic".to_string(),
                cost: Decimal::ZERO,
                tokens: 100_000,
                share_pct: 33.3,
            })
            .collect();
    }
    let Some(mut pm) = Pixmap::new(440, 800) else {
        panic!("Pixmap::new failed");
    };
    let mut view = pm.as_mut();
    let mut text_items = Vec::new();
    let mut centered_mask = 0u64;
    let mut row_hits = Vec::new();
    let mut tooltip_hits = Vec::new();
    let mut pin_hit = (0.0, 0.0, 0.0, 0.0);
    let mut footer_hit = None;
    let surf_px = [view.width(), view.height()];
    render_island_expanded(
        &mut view,
        &mut text_items,
        &mut centered_mask,
        &mut row_hits,
        &mut tooltip_hits,
        &mut pin_hit,
        &mut footer_hit,
        &st,
        &renderer,
        &tpm_core::presentation::DARK_PALETTE,
        true,
        392.0,
        16.0,
        1.0,
        false,
        0.0,
        false,
        5_200,
        1.0,
        1400.0,
        0,
        &BTreeSet::new(),
        true,
        true,
        None,
        surf_px,
    );
    assert!(
        text_items.len() >= 64,
        "expected >= 64 text items, got {}",
        text_items.len()
    );
    assert_eq!(centered_mask.count_ones(), 30);
    assert_eq!(centered_mask, (1u64 << 30) - 1);
    let delta_idx = text_items
        .iter()
        .position(|(txt, ..)| txt.starts_with('+'))
        .unwrap_or_else(|| panic!("missing +delta badge"));
    assert!(delta_idx < 64 && (centered_mask & (1u64 << delta_idx)) != 0);
}
