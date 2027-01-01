#![forbid(unsafe_code)]

//! Wave R10E-1 (`D-54` P0 Core) automated gate suite covering `G-R10E-1..6`,
//! `AC-R10E-01..05`, `AC-R10E-08`, and Truth Table rows 1–8.

use std::mem::{align_of, size_of};
use std::sync::Arc;

use tiny_skia::{Color, Pixmap};
use tpm_core::presentation::motion::{
    SharedPulseClock, PRESET_ISLAND_CLOSE, PRESET_ISLAND_OPEN, PULSE_INTERVAL_MS,
};

use crate::main_window::anim::{anim_timer_period_ms, MainAnimState};
use crate::main_window::overlay::OVERLAY_SHADOW_PAD_DP;
use crate::main_window::sidebar_anim::SidebarState;
use crate::main_window::{
    MainWindowSurface, MAIN_AGENT_CLOCK_TIMER_ID, MAIN_AGENT_PHASE_TIMER_ID, MAIN_ANIM_TIMER_ID,
};
use crate::render::agent_phase_anim::{
    build_phase_slot, draw_agent_phase_icon, draw_error_cross, draw_ra, draw_wa, draw_wc,
    monotonic_phase, render_slot_into_dib, slot_half_extent_px, slot_intersects_overlay,
    PhaseAnimKind, PhaseIconSlot, PhaseSlotList, SlotBgSpec, MAX_CARD_PHASE_SLOTS,
    MAX_ISLAND_PHASE_SLOTS, MAX_MAIN_PHASE_SLOTS, MICRO_BUF_BYTES, MICRO_BUF_SIDE, PERIOD_RA_MS,
    PERIOD_WA_MS, PERIOD_WC_MS, PHASE_ANIM_TICK_MS, SNAP_U_RA, SNAP_U_WA, SNAP_U_WC,
};
use crate::render::agent_row_grid::{
    OverviewRowCols, OVERVIEW_RAIL_END_OFF_DP, OVERVIEW_SUB_PHASE_CX_OFF_DP,
};
use crate::state::{fixture_view_state, AgentPhase, AgentRowView};
use crate::state_m3::{AgentGroupView, M3ViewData, MainTab};
use crate::surfaces::card::card_anim::{CardAnimState, CARD_ANIM_TICK_MS};
use crate::surfaces::card::DesktopCardSurface;
use crate::surfaces::island::{IslandMorphTracker, IslandSurface, ISLAND_MOTION_TIMER_ID};
use crate::surfaces::island_pulse_dirty::{elapsed_bucket_for_secs, island_elapsed_bucket};
use crate::surfaces::SharedRenderer;
use crate::win32_sys::dib::DibSurface;

#[cfg(test)]
#[path = "gate_r10e_d62_tests.rs"]
mod d62_tests;

fn mk_agent(phase: AgentPhase, is_sub: bool, base: Option<u64>, title: &str) -> AgentRowView {
    AgentRowView {
        title: title.to_string(),
        brand_id: "codex".to_string(),
        phase,
        status_text: phase.status_label().to_string(),
        is_subagent: is_sub,
        is_last_child: true,
        elapsed_label: if base.is_some() { "00:42" } else { "" }.to_string(),
        subagent_count: 0,
        subagent_kind: if is_sub { "审查" } else { "" }.to_string(),
        elapsed_base_secs: base,
        is_orca: false,
        is_bot: false,
        source: "hook".to_string(),
        workspace: None,
        remote_host: None,
    }
}

fn active_state_with(phase: AgentPhase) -> crate::state::ViewState {
    let mut st = (*fixture_view_state(true, false)).clone();
    let parent = mk_agent(phase, false, Some(42), "Claude Code");
    let sub = mk_agent(AgentPhase::WaitingApproval, true, Some(15), "Codex");
    st.agents = vec![parent.clone(), sub.clone()];
    st.agent_enabled = true;
    st.agent_show_island = true;
    st.agent_show_on_card = true;
    st.m3 = Some(Arc::new(M3ViewData {
        agent_groups: vec![AgentGroupView {
            id: "g-r10e".to_string(),
            parent,
            collapsed_phase: phase,
            raw_status: phase.status_label().to_string(),
            waiting_for_subagents: true,
            subagents: vec![sub],
            is_orphan: false,
        }],
        ..M3ViewData::default()
    }));
    st
}

#[test]
fn g_r10e_1_clock_calibration_and_backoff_invariants() -> Result<(), String> {
    assert_eq!(PULSE_INTERVAL_MS, 30);
    assert_eq!(PHASE_ANIM_TICK_MS, 30);
    assert_eq!(CARD_ANIM_TICK_MS, 15);
    assert_eq!(
        (anim_timer_period_ms(1.0), anim_timer_period_ms(1.75)),
        (15, 15)
    );
    assert_eq!(anim_timer_period_ms(2.5), 15);
    // window_ops.rs & sidebar_anim.rs both enforce .max(10), never .max(16).
    let win_ops = include_str!("win32_sys/window_ops.rs");
    assert!(win_ops.contains("interval_ms.max(10)") && !win_ops.contains("interval_ms.max(16)"));
    let sb = include_str!("main_window/sidebar_anim.rs");
    assert!(sb.contains("Some(base_ms.max(10))") && !sb.contains("Some(base_ms.max(16))"));
    assert!(sb.contains("tooltip_delay_ms.clamp(16, TOOLTIP_DELAY_MS)"));

    // Zero banned timer APIs in tpm-win src.
    let src_root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
    fn scan(dir: &std::path::Path, bad: &mut Vec<String>) {
        if let Ok(rd) = std::fs::read_dir(dir) {
            for ent in rd.flatten() {
                let p = ent.path();
                if p.is_dir() {
                    scan(&p, bad);
                } else if p.extension().is_some_and(|e| e == "rs")
                    && !p
                        .file_name()
                        .is_some_and(|n| n.to_string_lossy().ends_with("_tests.rs"))
                {
                    if let Ok(txt) = std::fs::read_to_string(&p) {
                        for line in txt.lines() {
                            let trim = line.trim_start();
                            if trim.starts_with("//") {
                                continue;
                            }
                            for tok in [
                                "timeBeginPeriod",
                                "NtSetTimerResolution",
                                "DwmFlush",
                                "RadialGradient",
                            ] {
                                if trim.contains(tok) {
                                    bad.push(format!("{}: {tok}", p.display()));
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    let mut bad = Vec::new();
    scan(&src_root, &mut bad);
    assert!(bad.is_empty(), "banned tokens found: {bad:?}");

    // Monotonic phase clock (no triangle bounce).
    let mut clk = SharedPulseClock::new();
    clk.subscribe();
    let p0 = clk.advance_to(30).unwrap_or(-1.0);
    let p1 = clk.advance_to(330).unwrap_or(-1.0);
    let p2 = clk.advance_to(930).unwrap_or(-1.0);
    assert!(p0 < p1 && p1 < p2 && p2 < 1.0);
    assert_eq!(monotonic_phase(0, PERIOD_RA_MS), 0.0);
    assert!((monotonic_phase(300, PERIOD_RA_MS) - SNAP_U_RA).abs() < 1e-4);
    assert!((monotonic_phase(396, PERIOD_WA_MS) - SNAP_U_WA).abs() < 1e-4);
    assert!((monotonic_phase(675, PERIOD_WC_MS) - SNAP_U_WC).abs() < 1e-4);

    // 0x3044 2-frame >13.0ms backoff -> 30ms, reset on hide/kill.
    let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let mut mw = MainWindowSurface::new(40, 40, None, true)?;
    mw.note_anim_render_ms(14.5);
    assert!(!mw.anim_backed_off());
    mw.note_anim_render_ms(12.0);
    assert!(!mw.anim_backed_off());
    mw.note_anim_render_ms(13.5);
    assert!(!mw.anim_backed_off());
    mw.note_anim_render_ms(14.0);
    assert!(mw.anim_backed_off());
    mw.hide();
    assert!(!mw.anim_backed_off());
    Ok(())
}

#[test]
fn g_r10e_2_vector_geometry_silent_sonar_clamps_and_grayscale_distinction() -> Result<(), String> {
    // 1. W-A silent pause for u >= 0.65 (zero inhale).
    let mut pm_a = Pixmap::new(32, 32).ok_or("pm_a")?;
    let mut pm_b = Pixmap::new(32, 32).ok_or("pm_b")?;
    draw_wa(&mut pm_a.as_mut(), 16.0, 16.0, 8.5, 1.0, 0.70, true, false);
    draw_wa(&mut pm_b.as_mut(), 16.0, 16.0, 8.5, 1.0, 0.95, true, false);
    assert_eq!(pm_a.data(), pm_b.data(), "W-A must be silent for u >= 0.65");

    // 2. W-A max outer radius <= 0.68s -> 200%/250% DPI fit cleanly inside 48x48 micro-buffer.
    for scale in [1.0_f32, 1.5, 2.0, 2.5] {
        let half = slot_half_extent_px(PhaseAnimKind::WaitingWa, 10.0, scale);
        assert!(
            half * 2.0 <= MICRO_BUF_SIDE as f32,
            "scale={scale} side={} > 48",
            half * 2.0
        );
    }
    // 300%+ DPI overflow triggers full-frame fallback flag.
    let big = build_phase_slot(
        PhaseAnimKind::WaitingWa,
        40.0,
        40.0,
        10.0,
        3.5,
        true,
        SlotBgSpec::Solid { rgb: [20, 22, 27] },
        [0, 0, 200, 200],
        [200, 200],
    );
    assert!(big.overflow_full_frame);
    let mut list: PhaseSlotList<MAX_ISLAND_PHASE_SLOTS> = PhaseSlotList::new();
    list.push_slot(big);
    assert!(list.needs_full_frame());

    // 3. Overview rail clearance: child center 57.5dp clears 50.25dp rail end by >= 2.0dp.
    let os = OverviewRowCols::compute(16.0, 380.0, true);
    assert!((os.phase_cx - (16.0 + OVERVIEW_SUB_PHASE_CX_OFF_DP)).abs() < 0.01);
    assert!((os.phase_cx - 4.375) - (16.0 + OVERVIEW_RAIL_END_OFF_DP) >= 2.0);

    // 4. Grayscale 4-state shape distinction (R-A, W-A, W-C, ErrorCross, Completed).
    let pal = &tpm_core::presentation::palette::DARK_PALETTE;
    let render_gray = |draw: &dyn Fn(&mut tiny_skia::PixmapMut<'_>)| -> Result<Vec<u8>, String> {
        let mut pm = Pixmap::new(32, 32).ok_or("pm")?;
        draw(&mut pm.as_mut());
        Ok(pm
            .data()
            .as_chunks::<4>()
            .0
            .iter()
            .map(|p| {
                ((u16::from(p[0]) * 77 + u16::from(p[1]) * 150 + u16::from(p[2]) * 29) >> 8) as u8
            })
            .collect())
    };
    let g_ra = render_gray(&|p| draw_ra(p, 16.0, 16.0, 10.0, 2.0, SNAP_U_RA, true, false))?;
    let g_wait = render_gray(&|p| {
        draw_agent_phase_icon(
            p,
            AgentPhase::Waiting,
            16.0,
            16.0,
            10.0,
            2.0,
            false,
            false,
            true,
            Color::from_rgba8(0x14, 0x16, 0x1B, 255),
            pal,
        );
    })?;
    let g_wa = render_gray(&|p| draw_wa(p, 16.0, 16.0, 10.0, 2.0, SNAP_U_WA, true, false))?;
    let g_wc = render_gray(&|p| draw_wc(p, 16.0, 16.0, 8.5, 2.0, SNAP_U_WC, true, false))?;
    let g_err = render_gray(&|p| draw_error_cross(p, 16.0, 16.0, 10.0, 2.0, true))?;
    let g_done = render_gray(&|p| {
        draw_agent_phase_icon(
            p,
            AgentPhase::Completed,
            16.0,
            16.0,
            10.0,
            2.0,
            false,
            false,
            true,
            Color::from_rgba8(0x14, 0x16, 0x1B, 255),
            pal,
        );
    })?;
    let l1 = |a: &[u8], b: &[u8]| -> usize {
        a.iter()
            .zip(b)
            .map(|(x, y)| (*x as i32 - *y as i32).unsigned_abs() as usize)
            .sum()
    };
    for (name, a, b) in [
        ("ra_vs_wa", &g_ra, &g_wa),
        ("ra_vs_err", &g_ra, &g_err),
        ("wa_vs_err", &g_wa, &g_err),
        ("wc_vs_err", &g_wc, &g_err),
        ("done_vs_err", &g_done, &g_err),
        ("ra_vs_done", &g_ra, &g_done),
        ("ra_vs_wait", &g_ra, &g_wait),
        ("wait_vs_wa", &g_wait, &g_wa),
        ("wait_vs_done", &g_wait, &g_done),
        ("wait_vs_err", &g_wait, &g_err),
    ] {
        assert!(l1(a, b) > 1500, "{name} grayscale L1 too close");
    }
    Ok(())
}

#[test]
fn g_r10e_3_shared_micro_buffer_budget_clamps_and_overlay_skip() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::lock_gui_metrics_test();
    assert_eq!(MICRO_BUF_BYTES, 9216);
    assert!(size_of::<PhaseIconSlot>() <= 48);
    let total_extra = MICRO_BUF_BYTES
        + (MAX_MAIN_PHASE_SLOTS + MAX_ISLAND_PHASE_SLOTS + MAX_CARD_PHASE_SLOTS)
            * size_of::<PhaseIconSlot>();
    assert!(
        total_extra <= 16 * 1024,
        "total_extra={total_extra} > 16 KB"
    );

    // Edge-clamp: Island expanded WaitingApproval protects 3.0dp amber bar.
    let slot = build_phase_slot(
        PhaseAnimKind::WaitingWa,
        15.0,
        20.0,
        8.5,
        2.0,
        true,
        SlotBgSpec::SolidWithHGradWash {
            row_rgb: [0x1D, 0x20, 0x28],
            wash_left: [0xFF, 0x9F, 0x0A, 34],
            wash_right: [0xFF, 0x9F, 0x0A, 6],
            rx0_px: 12,
            rw_px: 200,
        },
        [18, 0, 50, 60], // 12 + 3*2 = 18
        [120, 80],
    );
    assert!(slot.rect_x >= 18 && slot.rect_x + slot.rect_w <= 50);
    assert!(slot_intersects_overlay(&slot, &[[10, 10, 25, 30]]));
    assert!(!slot_intersects_overlay(&slot, &[[60, 10, 90, 30]]));

    // Pill-clipped DesktopCard VerticalGrad preserves outside-pill sentinel pixels.
    let mut dib = DibSurface::new(80, 40)?;
    for px in dib.pixels_mut().as_chunks_mut::<4>().0 {
        *px = [0xAA, 0xBB, 0xCC, 0xFF];
    }
    let card_slot = build_phase_slot(
        PhaseAnimKind::WaitingWc,
        18.0,
        20.0,
        8.0,
        1.0,
        true,
        SlotBgSpec::VerticalGrad {
            top_rgb: [0x20, 0x22, 0x2A],
            bot_rgb: [0x1C, 0x1E, 0x25],
            y0_px: 10,
            y1_px: 30,
            clip_x0: 9,
            clip_w: 60,
            clip_rad_q4: 10 * 16,
        },
        [9, 10, 25, 30],
        [80, 40],
    );
    let mut micro = [0u8; MICRO_BUF_BYTES];
    assert!(render_slot_into_dib(
        &mut dib, &mut micro, &card_slot, 300, false
    ));
    // Top-left corner outside rounded pill (x=9, y=10) must stay untouched.
    let off = (10 * dib.stride_bytes()) + 9 * 4;
    assert_eq!(&dib.pixels()[off..off + 4], &[0xAA, 0xBB, 0xCC, 0xFF]);

    // Check OVERLAY_SHADOW_PAD_DP == 8.0 and MainWindow mutex + 0x3045/0x3046 lifecycle.
    assert_eq!(OVERLAY_SHADOW_PAD_DP, 8.0);
    assert_eq!(
        (
            MAIN_ANIM_TIMER_ID,
            MAIN_AGENT_CLOCK_TIMER_ID,
            MAIN_AGENT_PHASE_TIMER_ID,
            ISLAND_MOTION_TIMER_ID
        ),
        (0x3044, 0x3045, 0x3046, 0x506)
    );
    Ok(())
}

#[test]
fn g_r10e_4_5_6_mutex_buckets_card_atomic_and_size_of_invariants() -> Result<(), String> {
    // D-53 bucket math: per-second < 3600, per-minute >= 3600.
    assert_eq!(elapsed_bucket_for_secs(59), 59);
    assert_eq!(elapsed_bucket_for_secs(3599), 3599);
    assert_eq!(elapsed_bucket_for_secs(3600), 3660);
    assert_eq!(elapsed_bucket_for_secs(3659), 3660);
    assert_eq!(elapsed_bucket_for_secs(3660), 3661);

    let st_run = active_state_with(AgentPhase::Running);
    assert_eq!(
        island_elapsed_bucket(&st_run, 0),
        island_elapsed_bucket(&st_run, 0)
    );
    assert_ne!(
        island_elapsed_bucket(&st_run, 0),
        island_elapsed_bucket(&st_run, 1)
    );

    // Preserved size_of invariants.
    assert!(size_of::<MainAnimState>() <= 120);
    assert!(size_of::<SidebarState>() <= 48 && align_of::<SidebarState>() == 4);
    assert!(size_of::<CardAnimState>() <= 120);
    assert!(size_of::<IslandMorphTracker>() <= 120);
    assert_eq!(PRESET_ISLAND_OPEN.stiffness, 340.0);
    assert_eq!(PRESET_ISLAND_CLOSE.stiffness, 560.0);

    // MainWindow 0x3046 & Island 0x501 runtime mutex / idle stop.
    let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let ren = SharedRenderer::new();
    let mut mw = MainWindowSurface::new(40, 40, None, true)?;
    mw.set_reduce_motion(false);
    mw.open_tab_no_activate(MainTab::Overview, &st_run, &ren)?;
    assert!(mw.agent_clock_armed() && mw.agent_phase_armed());
    assert!(mw.phase_slots_len() >= 1);
    assert!(mw.last_overlay_rects_slice().is_empty());
    mw.on_enter_size_move();
    assert!(!mw.agent_phase_armed());
    mw.on_user_resize_exit(&st_run, &ren);
    assert!(mw.agent_phase_armed());
    // Pass-2 overlay records 8dp-padded rects and skips covered dirty-rect slots.
    if !st_run.accounts.is_empty() {
        let scale = mw.win_dpi_scale_for_test();
        mw.overview.hookup_menu_for = Some(0);
        mw.render(&st_run, &ren)?;
        let rects = mw.last_overlay_rects_slice();
        if let Some(r) = rects.first() {
            let min_w = ((176.0 + 2.0 * OVERLAY_SHADOW_PAD_DP) * scale).floor() as i32;
            assert!(
                r[2] - r[0] >= min_w,
                "overlay width {} < {min_w}",
                r[2] - r[0]
            );
        } else {
            return Err("expected Pass-2 overlay rect when hookup_menu_for=Some(0)".to_string());
        }
        mw.set_test_overlay_covering_phase_slots();
        let before_dib = mw.dib_bytes_snapshot();
        assert_eq!(mw.tick_agent_phase_dirty(&st_run, &ren), 0);
        assert_eq!(mw.dib_bytes_snapshot(), before_dib);
        mw.overview.hookup_menu_for = None;
        mw.render(&st_run, &ren)?;
        assert!(mw.last_overlay_rects_slice().is_empty());
        assert!(mw.tick_agent_phase_dirty(&st_run, &ren) >= 1);
    }
    mw.switch_tab(MainTab::Tokens, &st_run, &ren)?;
    assert!(!mw.agent_clock_armed() && !mw.agent_phase_armed());
    mw.switch_tab(MainTab::Overview, &st_run, &ren)?;
    mw.set_reduce_motion(true);
    assert!(!mw.agent_clock_armed() && !mw.agent_phase_armed());
    mw.hide();

    // Island 30ms normal cadence, dirty-slot vs bucket/delta fallback, and reduce_motion 1000ms/0.
    use crate::surfaces::island_pulse_dirty::IslandTickPath;
    let mut isl_rm = IslandSurface::new(200, 20, true, true)?;
    isl_rm.show(&st_run, &ren)?;
    assert_eq!(isl_rm.pulse_interval_ms(), 0);
    isl_rm.set_expanded(true, &st_run, &ren)?;
    assert_eq!(isl_rm.pulse_interval_ms(), 1000);
    isl_rm.on_timer_tick(1000, &st_run, &ren)?;
    assert_eq!(isl_rm.last_tick_path(), IslandTickPath::None);
    let mut st_bucket = st_run.clone();
    st_bucket.agents[0].elapsed_base_secs = Some(999);
    isl_rm.on_timer_tick(2000, &st_bucket, &ren)?;
    assert_eq!(isl_rm.last_tick_path(), IslandTickPath::FullRender);
    isl_rm.set_expanded(false, &st_run, &ren)?;
    assert_eq!(isl_rm.pulse_interval_ms(), 0);
    isl_rm.hide();

    let mut isl = IslandSurface::new(200, 20, true, false)?;
    isl.show(&st_run, &ren)?;
    assert_eq!(isl.pulse_interval_ms(), 30);
    isl.on_timer_tick(30, &st_run, &ren)?;
    assert!(matches!(isl.last_tick_path(), IslandTickPath::DirtySlots(n) if n >= 1));
    isl.set_expanded(true, &st_run, &ren)?;
    let mut st_exp_bucket = st_run.clone();
    st_exp_bucket.agents[0].elapsed_base_secs = Some(777);
    isl.on_timer_tick(60, &st_exp_bucket, &ren)?;
    assert_eq!(isl.last_tick_path(), IslandTickPath::FullRender);
    isl.note_tokens(100, 1000, &st_exp_bucket);
    isl.note_tokens(250, 1000, &st_exp_bucket);
    isl.on_timer_tick(1500, &st_exp_bucket, &ren)?;
    assert_eq!(isl.last_tick_path(), IslandTickPath::FullRender);
    isl.on_drag_start();
    assert!(isl.is_dragging());
    isl.on_drag_cancel();
    assert!(!isl.is_dragging());
    isl.hide();
    assert_eq!(isl.pulse_interval_ms(), 0);

    // DesktopCard atomic height (no height spring) and 30ms chip-only pulse timer.
    let mut card = DesktopCardSurface::new(100, 100, 384, 168, true, false)?;
    card.set_force_motion_in_test(true);
    card.show(&st_run, &ren)?;
    assert_eq!(card.anim_timer_period_ms(), PHASE_ANIM_TICK_MS);
    let updated = card.tick_phase_chips_dirty(&st_run, &ren);
    assert!(
        (1..=MAX_CARD_PHASE_SLOTS).contains(&updated),
        "expected 1..={MAX_CARD_PHASE_SLOTS} updated chips, got {updated}"
    );
    card.hide();
    Ok(())
}
