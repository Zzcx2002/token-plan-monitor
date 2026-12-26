#![forbid(unsafe_code)]

use super::card_anim::{CardAnimPose, CardAnimState, CardControlId, HoverTracker, PressTracker};
use super::*;
use crate::state::{
    fixture_view_state, AgentPhase, AgentRowView, CardMeteredMode, CardPlanMode, CardStyle,
    CardTabMode, WindowQuotaView,
};
use crate::surfaces::card_chips::{
    card_has_agents, card_shows_style_toggle, is_visible_card_agent,
    resolve_mode_transition_height, window_has_real_risk,
};
use crate::surfaces::card_chrome::{card_chrome_layout, ring_max_count};
use crate::surfaces::card_render::{
    bar_slot_vertical_geom, display_window_label, draw_card_body_animated, lowest_headroom_index,
};
use crate::surfaces::hex_rgb;
use tpm_core::presentation::layout::{card_min_track_px, compute_card_layout_spec, CardLayoutMode};
use tpm_core::presentation::resolve_palette;

#[test]
fn card_chrome_alignment_no_ghost_footer_and_hover_reset() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let renderer = SharedRenderer::new();
    let mut card = DesktopCardSurface::new(80, 80, 384, 168, true, true)?;
    let mut state = (*fixture_view_state(true, false)).clone();
    card.show(&state, &renderer)?;
    assert!(card.backing_allocated() && card.has_live_pager() == (state.accounts.len() > 1));
    state.card_style = CardStyle::Ring;
    card.render(&state, &renderer)?;
    state.card_plan_mode = CardPlanMode::Stacked;
    card.render(&state, &renderer)?;
    assert!(!card.has_live_pager());
    state.card_tab_mode = CardTabMode::Metered;
    card.render(&state, &renderer)?;
    let (s, sc) = (card.scale, card.scale);
    let px = move |v: f64| (v * sc).round() as i32;
    let g = card_chrome_layout(card.width_dp, card.height_dp, s);
    let h = |x, y| card.hit_test(px(x), px(y));
    assert_eq!(h(g.theme_left + 4.0, 14.0), CardHitAction::ThemeToggle);
    assert_eq!(h(14.0, 14.0), CardHitAction::None);
    assert_eq!(h(g.dot_cx, 14.0), CardHitAction::Refresh);
    assert_eq!(h(card.width_dp - 2.0, 12.0), CardHitAction::None);
    assert_eq!(h(card.width_dp - 8.0, 12.0), CardHitAction::ThemeToggle);
    assert!(card.set_hover(px(g.dot_cx), px(14.0)) && card.clear_hover());
    assert_eq!(card_chrome_layout(280.0, 148.0, 1.0).pager_w, 36.0);
    let g320 = card_chrome_layout(320.0, 148.0, 1.0);
    assert_eq!(g320.theme_left - (g320.pager_x + g320.pager_w), 76.0);
    card.on_size(px(280.0), px(140.0), &state, &renderer);
    assert!((card.width_dp - 280.0).abs() < 2.0);
    card.on_size(px(620.0), px(260.0), &state, &renderer);
    assert!(card.width_dp > 400.0 && card.height_dp > 180.0);
    state.agents.clear();
    card.render(&state, &renderer)?;
    assert_ne!(
        card.hit_test(px(60.0), px(g.footer_top + 6.0)),
        CardHitAction::AgentFooter
    );
    card.hide();
    assert!(!card.is_visible() && !card.backing_allocated());
    assert!(card.min_track_cache.get().is_none());
    let _ = card.sync_min_track_for_state(&state);
    let old = card.min_track_cache.get().map(|c| c.2);
    if let Some((m, a, _, mw, mh, w)) = card.min_track_cache.get() {
        let stale = 2.0_f64.to_bits();
        card.min_track_cache.set(Some((m, a, stale, mw, mh, w)));
    }
    let _ = card.sync_min_track_for_state(&state);
    assert_eq!(card.min_track_cache.get().map(|c| c.2), old);
    card.invalidate_min_track_cache();
    assert!(card.min_track_cache.get().is_none());
    Ok(())
}

#[test]
fn card_anim_copy_size_springs_hover_press_and_retarget() {
    assert!(std::mem::size_of::<CardAnimState>() <= 120);
    assert!(std::mem::size_of::<HoverTracker>() <= 16);
    assert!(std::mem::size_of::<PressTracker>() <= 12);

    let mut hv = HoverTracker::new();
    assert!(hv.set_target(CardControlId::Refresh, false));
    assert!(hv.step(0.030));
    let r_mid = hv.level(CardControlId::Refresh);
    assert!(r_mid > 0.5 && r_mid < 1.0);
    assert!(hv.set_target(CardControlId::ThemeToggle, false));
    assert!(hv.step(0.025));
    assert!(hv.level(CardControlId::ThemeToggle) > 0.0);
    assert!(hv.level(CardControlId::Refresh) > 0.0);
    let prev_r = hv.level(CardControlId::Refresh);
    assert!(hv.set_target(CardControlId::Refresh, false));
    assert!(hv.level(CardControlId::Refresh) >= prev_r - 0.15);
    for _ in 0..20 {
        hv.step(0.016);
    }
    assert!(!hv.is_active());
    assert_eq!(hv.level(CardControlId::Refresh), 1.0);
    assert_eq!(hv.level(CardControlId::ThemeToggle), 0.0);

    let mut pr = PressTracker::new();
    assert!(pr.press_down(CardControlId::ModePlans));
    assert_eq!(pr.level(CardControlId::ModePlans), 1.0);
    assert_eq!(pr.inset_px(CardControlId::ModePlans, 1.0), 1.0);
    assert_eq!(pr.inset_px(CardControlId::ModePlans, 1.25), 1.0);
    assert_eq!(pr.inset_px(CardControlId::ModePlans, 2.0), 2.0);
    assert!(pr.press_up(false));
    assert!(pr.step(0.060));
    let mid_p = pr.level(CardControlId::ModePlans);
    assert!(mid_p > 0.0 && mid_p < 1.0);
    assert!(pr.press_down(CardControlId::ModePlans));
    assert_eq!(pr.level(CardControlId::ModePlans), 1.0);
    assert!(pr.press_up(false));
    for _ in 0..20 {
        pr.step(0.016);
    }
    assert!(!pr.is_active() && pr.level(CardControlId::ModePlans) == 0.0);

    let mut st = (*fixture_view_state(true, false)).clone();
    let mut anim = CardAnimState::new(168.0);
    anim.snap_from_state(&st, 168.0);
    assert!(!anim.needs_tick());
    st.card_tab_mode = CardTabMode::Metered;
    assert!(anim.sync_from_state(&st, 192.0, false));
    let (mut max_h, mut steps) = (0.0_f32, 0usize);
    while anim.step(0.016) && steps < 100 {
        max_h = max_h.max(anim.current_height_dp());
        steps += 1;
    }
    assert!(!anim.needs_tick() && (anim.current_height_dp() - 192.0).abs() < 1e-2);
    assert!(max_h <= 192.5, "unexpected height overshoot: {max_h}");

    anim.set_resizing(true, 210.0);
    anim.sync_from_state(&st, 148.0, false);
    assert_eq!(anim.current_height_dp(), 148.0);
    assert!(!anim.height_active());
    anim.set_resizing(false, 148.0);

    st.card_tab_mode = CardTabMode::Plans;
    st.card_plan_mode = CardPlanMode::Single;
    st.accounts[0].windows[0].used_percent = 80.0;
    st.is_refreshing = true;
    anim.snap_from_state(&st, 168.0);
    st.accounts[0].windows[0].used_percent = 20.0;
    st.is_refreshing = false;
    anim.sync_from_state(&st, 168.0, false);
    let mut max_q = 0.0_f32;
    for _ in 0..80 {
        anim.step(0.016);
        max_q = max_q.max(anim.pose(&st).quota_pcts[0]);
    }
    assert!(!anim.needs_tick() && (anim.pose(&st).quota_pcts[0] - 80.0).abs() < 0.1);
    assert!(max_q <= 80.3, "unexpected quota overshoot: {max_q}");
}

#[test]
fn card_p1_14_p2_2_p2_4_bindings_and_hidden_dpi_guard() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let renderer = SharedRenderer::new();
    let mut card = DesktopCardSurface::new(90, 90, 384, 168, true, false)?;
    let mut state = (*fixture_view_state(true, false)).clone();

    assert!(!card.is_visible() && !card.backing_allocated());
    card.on_dpi_changed(144, &state, &renderer);
    assert!(!card.backing_allocated());

    card.show(&state, &renderer)?;
    assert!(!card.anim_timer_armed);
    let sc = card.scale;
    let px = move |v: f64| (v * sc).round() as i32;
    let g = card_chrome_layout(card.width_dp, card.height_dp, sc);
    assert!(card_shows_style_toggle(&state));
    assert_eq!(
        card.hit_test(px(g.style_x + 4.0), px(g.pill_y + 8.0)),
        CardHitAction::ToggleStyle
    );
    assert!(card.can_cycle_plan() && card.can_start_body_drag(px(120.0), px(80.0)));
    assert!(!card.can_start_body_drag(px(g.theme_left + 4.0), px(14.0)));
    assert!(!card.can_start_body_drag(px(g.dot_cx), px(14.0)));

    state.card_plan_mode = CardPlanMode::Stacked;
    card.render(&state, &renderer)?;
    assert!(!card_shows_style_toggle(&state) && !card.can_cycle_plan());
    assert_ne!(
        card.hit_test(px(g.style_x + 4.0), px(g.pill_y + 8.0)),
        CardHitAction::ToggleStyle
    );

    state.card_tab_mode = CardTabMode::Metered;
    state.card_metered_mode = CardMeteredMode::Summary;
    card.render(&state, &renderer)?;
    assert!(!card_shows_style_toggle(&state));
    assert_ne!(
        card.hit_test(px(g.style_x + 4.0), px(g.pill_y + 8.0)),
        CardHitAction::ToggleStyle
    );
    assert_eq!(
        card.hit_test(px(100.0), px(48.0)),
        CardHitAction::MeteredRow(0)
    );
    state.card_metered_mode = CardMeteredMode::Stacked;
    state.metered.enabled = true;
    while state.metered.accounts.len() < 5 {
        let mut clone = state.metered.accounts[0].clone();
        clone.name = format!("账号 {}", state.metered.accounts.len() + 1);
        state.metered.accounts.push(clone);
    }
    card.on_size(px(320.0), px(192.0), &state, &renderer);
    card.render(&state, &renderer)?;
    assert!(matches!(
        card.row_hits.last().copied(),
        Some((
            _,
            _,
            CardHitAction::MeteredRow(0),
            CardControlId::MeteredOverflow
        ))
    ));
    assert!(card.on_mouse_down(px(g.theme_left + 4.0), px(14.0)));
    assert!(card.cancel_press());
    assert!(card.on_mouse_down(px(g.theme_left + 4.0), px(14.0)));
    assert!(card.on_mouse_up());
    card.sync_theme(false);
    assert!(!card.anim_timer_armed);
    card.hide();
    Ok(())
}

#[test]
fn card_l0_gradient_gate7_top_lock_and_bottom_stops_light_and_dark() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    assert!(crate::win32_sys::window::no_activate_test_mode());
    let renderer = SharedRenderer::new();
    for (is_dark, expected_bot) in [(false, (0xEC, 0xEE, 0xF2)), (true, (0x16, 0x16, 0x18))] {
        let state = fixture_view_state(is_dark, false);
        let expected_top = hex_rgb(resolve_palette(is_dark).surface);
        let mut card = DesktopCardSurface::new(100, 100, 384, 168, is_dark, false)?;
        assert_ne!(card.window().ex_style() & 0x0800_0000, 0);
        card.show(&state, &renderer)?;
        let cs = card
            .top_bottom_row_alpha_stats()
            .ok_or("missing card backing")?;
        assert_eq!(cs.top_opaque, cs.width as usize);
        assert_eq!(cs.bottom_opaque, cs.width as usize);
        assert_eq!(cs.top_center_rgb, expected_top);
        assert_eq!(cs.bottom_center_rgb, expected_bot);
        card.hide();
    }
    Ok(())
}

#[test]
fn card_agent_overflow_bot_glyph_d35_d27_and_preserved_geom_invariants() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let mk = |tone: &str, risk: &str| WindowQuotaView {
        label: "5h".to_string(),
        used_percent: 30.0,
        tone: tone.to_string(),
        risk: risk.to_string(),
        threshold_percent: 10.0,
        reset_label: String::new(),
    };
    assert!(!window_has_real_risk(&mk("ok", "")));
    assert!(!window_has_real_risk(&mk("ok", "ok")));
    assert!(!window_has_real_risk(&mk("ok", "info")));
    assert!(window_has_real_risk(&mk("ok", "warn")));
    assert!(window_has_real_risk(&mk("ok", "crit")));
    assert!(window_has_real_risk(&mk("warning", "")));
    assert!(window_has_real_risk(&mk("error", "ok")));

    let mut state = (*fixture_view_state(true, false)).clone();
    state.agents = vec![AgentRowView {
        title: "休眠机器人".to_string(),
        brand_id: "orca".to_string(),
        phase: AgentPhase::Idle,
        status_text: "待机".to_string(),
        is_subagent: false,
        is_last_child: false,
        elapsed_label: String::new(),
        subagent_count: 0,
        subagent_kind: String::new(),
        elapsed_base_secs: None,
        is_orca: true,
        is_bot: true,
        source: "orca_session".to_string(),
    }];
    assert!(!is_visible_card_agent(&state.agents[0]) && !card_has_agents(&state));

    state.agents[0].phase = AgentPhase::Running;
    state.agents[0].title = "巡检".to_string();
    state.agent_overflow = 3;
    assert!(card_has_agents(&state));

    let renderer = SharedRenderer::new();
    let mut backing = crate::surfaces::SurfaceBacking::new();
    let dib = backing.ensure_dib(384, 168)?;
    let mut view = crate::surfaces::dib_pixmap_mut(dib)?;
    let (mut text_items, mut mask, mut hits) = (Vec::new(), 0u64, Vec::new());
    let pose = CardAnimPose::settled(&state);
    let cx = crate::surfaces::card_chips::CardCx {
        pal: resolve_palette(true),
        is_dark: true,
        s: 1.0,
        pose: &pose,
    };
    draw_card_body_animated(
        &mut view,
        &mut text_items,
        &mut mask,
        &mut hits,
        &state,
        &renderer,
        cx,
        [384, 168],
        [384.0, 168.0],
    );
    let plus_row = text_items.iter().find(|r| r.0 == "+3");
    assert!(
        plus_row.is_some(),
        "expected +3 overflow chip from agent_overflow"
    );
    assert_eq!(
        plus_row.map(|r| r.6),
        Some(hex_rgb(resolve_palette(true).accent_link))
    );
    for r in &text_items {
        assert!(!r.0.contains("缓存写") && !r.0.contains('_'));
    }

    let mut saved = None;
    assert_eq!(
        resolve_mode_transition_height(148.0, 214.0, true, false, &mut saved),
        214.0
    );
    assert_eq!(
        resolve_mode_transition_height(214.0, 148.0, false, true, &mut saved),
        148.0
    );
    assert_eq!(
        (
            ring_max_count(320.0),
            ring_max_count(360.0),
            ring_max_count(460.0)
        ),
        (2, 3, 4)
    );
    assert_eq!(lowest_headroom_index(&[mk("ok", ""), mk("warning", "")]), 1);
    assert_eq!(display_window_label("5h 窗口", true), "5h");
    assert_eq!(display_window_label("7d", false), "本周窗口");
    assert!(!bar_slot_vertical_geom(52.0, 66.0).3);
    assert!(bar_slot_vertical_geom(52.0, 68.0).3);
    let po = compute_card_layout_spec(
        CardLayoutMode::StackedPlans { count: 3 },
        false,
        320.0,
        124.0,
    );
    assert_eq!((po.visible_rows, po.overflow_count), (1, 2));
    Ok(())
}

#[test]
fn card_height_spring_wm_size_echo_midflight_render_and_expand() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    assert!(crate::win32_sys::window::no_activate_test_mode());
    let renderer = SharedRenderer::new();
    let mut state = (*fixture_view_state(true, false)).clone();
    assert!(
        state.accounts.len() >= 2,
        "fixture must contain >=2 plan accounts"
    );
    while state.accounts.len() < 4 {
        let mut extra = state.accounts[0].clone();
        extra.name = format!("套餐 {}", state.accounts.len() + 1);
        state.accounts.push(extra);
    }
    state.card_tab_mode = CardTabMode::Plans;
    state.card_plan_mode = CardPlanMode::Single;

    let mut card = DesktopCardSurface::new(100, 100, 384, 168, true, false)?;
    assert_ne!(card.window().ex_style() & 0x0800_0000, 0);
    card.force_motion_in_test = true;
    card.show(&state, &renderer)?;
    let sc = card.scale;
    let px = move |v: f64| (v * sc).round() as i32;
    let base_h_px = card.window().get_client_size().1;
    let base_h_dp = base_h_px as f64 / sc;

    // (c) Single -> Stacked expand: relax min_track, no 0ms teleport, settle to exact pixel height.
    state.card_plan_mode = CardPlanMode::Stacked;
    let spec_stacked = card_min_size_dp(card_layout_mode_for(&state), card_has_agents(&state));
    let stacked_min_px = card_min_track_px(spec_stacked.min_h_dp, sc);
    assert!(spec_stacked.min_h_dp > base_h_dp + 12.0);
    card.render(&state, &renderer)?;
    assert!(card.anim.height_active());
    assert!((f64::from(card.anim.target_height_dp()) - spec_stacked.min_h_dp).abs() < 0.01);
    assert!(card.window().get_client_size().1 < stacked_min_px - 2);
    assert!(card.min_track_cache.get().is_none());
    assert!(card.anim_timer_armed);

    let (mut last_w, mut last_h) = card.window().get_client_size();
    card.step_anim_dt(0.016, &state, &renderer);
    let (cw1, ch1) = card.window().get_client_size();
    assert!(
        ch1 > base_h_px && ch1 < stacked_min_px,
        "expand step1={ch1} base={base_h_px} tgt={stacked_min_px}"
    );
    if (cw1, ch1) != (last_w, last_h) {
        card.on_size(cw1, ch1, &state, &renderer);
        (last_w, last_h) = (cw1, ch1);
    }
    assert!(card.anim.height_active());
    for _ in 0..120 {
        if !card.anim.height_active() {
            break;
        }
        card.step_anim_dt(0.016, &state, &renderer);
        let (cw, ch) = card.window().get_client_size();
        if (cw, ch) != (last_w, last_h) {
            card.on_size(cw, ch, &state, &renderer);
            (last_w, last_h) = (cw, ch);
        }
    }
    assert!(!card.anim.height_active());
    assert_eq!(card.window().get_client_size().1, stacked_min_px);
    assert_eq!(
        card.min_track_cache.get().map(|c| c.4),
        Some(stacked_min_px)
    );
    for _ in 0..80 {
        if !card.anim.needs_tick() {
            break;
        }
        card.step_anim_dt(0.016, &state, &renderer);
    }
    assert!(!card.anim.needs_tick() && !card.anim_timer_armed);
    assert_eq!(card.window().get_client_size().1, stacked_min_px);

    // (a) + (b) Stacked -> Single shrink with frame-1 WM_SIZE echo and mid-flight hover render().
    state.card_plan_mode = CardPlanMode::Single;
    card.render(&state, &renderer)?;
    assert!(card.anim.height_active());
    let single_tgt_dp = f64::from(card.anim.target_height_dp());
    assert!((single_tgt_dp - base_h_dp).abs() < 1.0);
    card.step_anim_dt(0.016, &state, &renderer);
    let (sw1, sh1) = card.window().get_client_size();
    assert!(
        sh1 < stacked_min_px && sh1 > base_h_px,
        "shrink step1={sh1} base={base_h_px} top={stacked_min_px}"
    );
    card.on_size(sw1, sh1, &state, &renderer);
    (last_w, last_h) = (sw1, sh1);
    assert!(
        card.anim.height_active(),
        "programmatic WM_SIZE echo must not kill shrink spring"
    );
    assert!((f64::from(card.anim.target_height_dp()) - single_tgt_dp).abs() < 0.01);

    for _ in 0..2 {
        card.step_anim_dt(0.016, &state, &renderer);
        let (cw, ch) = card.window().get_client_size();
        if (cw, ch) != (last_w, last_h) {
            card.on_size(cw, ch, &state, &renderer);
            (last_w, last_h) = (cw, ch);
        }
    }
    assert!(card.anim.height_active() && card.window().get_client_size().1 > base_h_px + 2);
    let _ = card.set_hover(px(38.0), px(14.0));
    card.render(&state, &renderer)?;
    assert!(
        card.anim.height_active(),
        "mid-flight render must not hijack target height"
    );
    assert!((f64::from(card.anim.target_height_dp()) - single_tgt_dp).abs() < 0.01);

    for _ in 0..120 {
        if !card.anim.height_active() {
            break;
        }
        card.step_anim_dt(0.016, &state, &renderer);
        let (cw, ch) = card.window().get_client_size();
        if (cw, ch) != (last_w, last_h) {
            card.on_size(cw, ch, &state, &renderer);
            (last_w, last_h) = (cw, ch);
        }
    }
    let single_tgt_px = (single_tgt_dp * sc).round() as i32;
    assert!(!card.anim.height_active());
    assert_eq!(card.window().get_client_size().1, single_tgt_px);
    for _ in 0..80 {
        if !card.anim.needs_tick() {
            break;
        }
        card.step_anim_dt(0.016, &state, &renderer);
    }
    assert!(!card.anim.needs_tick() && !card.anim_timer_armed);
    assert_eq!(card.window().get_client_size().1, single_tgt_px);

    // Non-echo external WM_SIZE still snaps immediately.
    state.card_plan_mode = CardPlanMode::Stacked;
    card.render(&state, &renderer)?;
    assert!(card.anim.height_active());
    card.on_size(px(360.0), px(250.0), &state, &renderer);
    assert!(!card.anim.height_active());
    assert!((card.anim.current_height_dp() - 250.0).abs() < 1.5);
    card.hide();

    // (L-2) Plans -> Metered clears hidden quota_active_mask immediately.
    state.card_tab_mode = CardTabMode::Plans;
    state.card_plan_mode = CardPlanMode::Single;
    state.accounts[0].windows[0].used_percent = 80.0;
    let mut anim = CardAnimState::new(168.0);
    anim.snap_from_state(&state, 168.0);
    state.accounts[0].windows[0].used_percent = 20.0;
    assert!(anim.sync_from_state(&state, 168.0, false));
    assert!(anim.quota_active());
    state.card_tab_mode = CardTabMode::Metered;
    anim.sync_from_state(&state, 168.0, false);
    assert!(
        !anim.quota_active(),
        "hidden quota animation must stop on Metered tab"
    );
    Ok(())
}
