#![forbid(unsafe_code)]

//! Wave R12A `D-62` Option B 4-mode HC color table, bounds, and static Waiting `0.00%` CPU checks.

use std::sync::Arc;

use tiny_skia::Pixmap;

use super::mk_agent;
use crate::main_window::MainWindowSurface;
use crate::render::agent_phase_anim::{
    draw_agent_phase_icon_mode, phase_anim_kind_for, phase_cutout_rgb, phase_icon_rgb,
    PhaseColorMode,
};
use crate::state::{fixture_view_state, AgentPhase};
use crate::state_m3::{AgentGroupView, M3ViewData, MainTab};
use crate::surfaces::island::IslandSurface;
use crate::surfaces::SharedRenderer;

#[test]
fn g_r12a_d62_option_b_4mode_hc_bounds_and_static_waiting_zero_cpu() -> Result<(), String> {
    type PhaseHexRow = (AgentPhase, [u8; 3], [u8; 3], [u8; 3], [u8; 3]);
    let expected_hex: &[PhaseHexRow] = &[
        (
            AgentPhase::Running,
            [0x00, 0x7A, 0xFF],
            [0x60, 0xA5, 0xFA],
            [0x08, 0x3E, 0xA0],
            [0x78, 0xC8, 0xFF],
        ),
        (
            AgentPhase::Waiting,
            [0x5E, 0x67, 0x76],
            [0xA3, 0xAC, 0xBC],
            [0x35, 0x38, 0x40],
            [0xCB, 0xD2, 0xDF],
        ),
        (
            AgentPhase::WaitingApproval,
            [0xC2, 0x60, 0x0A],
            [0xFB, 0xBF, 0x24],
            [0x96, 0x46, 0x00],
            [0xFC, 0xD3, 0x4D],
        ),
        (
            AgentPhase::Completed,
            [0x1E, 0x7A, 0x34],
            [0x34, 0xD3, 0x99],
            [0x11, 0x63, 0x29],
            [0x4A, 0xDE, 0x80],
        ),
        (
            AgentPhase::Error,
            [0xDC, 0x26, 0x26],
            [0xF8, 0x71, 0x71],
            [0xB9, 0x1C, 0x1C],
            [0xFF, 0x8A, 0x8A],
        ),
        (
            AgentPhase::Idle,
            [0x64, 0x69, 0x75],
            [0x8E, 0x96, 0xA6],
            [0x35, 0x38, 0x40],
            [0xCB, 0xD2, 0xDF],
        ),
    ];
    for &(ph, sl, sd, hl, hd) in expected_hex {
        assert_eq!(phase_icon_rgb(ph, PhaseColorMode::StdLight), sl);
        assert_eq!(phase_icon_rgb(ph, PhaseColorMode::StdDark), sd);
        assert_eq!(phase_icon_rgb(ph, PhaseColorMode::HcLight), hl);
        assert_eq!(phase_icon_rgb(ph, PhaseColorMode::HcDark), hd);
    }
    assert_eq!(
        phase_cutout_rgb(PhaseColorMode::StdLight),
        [0xFF, 0xFF, 0xFF]
    );
    assert_eq!(
        phase_cutout_rgb(PhaseColorMode::StdDark),
        [0x14, 0x16, 0x1B]
    );
    assert_eq!(
        phase_cutout_rgb(PhaseColorMode::HcLight),
        [0xFF, 0xFF, 0xFF]
    );
    assert_eq!(phase_cutout_rgb(PhaseColorMode::HcDark), [0x0E, 0x10, 0x15]);

    assert!(!AgentPhase::Waiting.is_pulsing() && !AgentPhase::Idle.is_pulsing());
    assert_eq!(phase_anim_kind_for(AgentPhase::Waiting, false), None);
    assert_eq!(phase_anim_kind_for(AgentPhase::Idle, false), None);

    // 0px out-of-bounds outside icon square for non-sonar glyphs; <= 0.62s+stroke for W-A_B.
    for scale in [1.0_f32, 2.0] {
        let side = (10.0 * scale).ceil() as u32 + 12;
        let cx = side as f32 * 0.5;
        let cy = side as f32 * 0.5;
        for (phase, wc, max_r) in [
            (AgentPhase::Running, false, 5.0 * scale + 1.0),
            (AgentPhase::Waiting, false, 5.0 * scale + 1.0),
            (AgentPhase::WaitingApproval, true, 5.0 * scale + 1.0),
            (AgentPhase::Completed, false, 5.0 * scale + 1.0),
            (AgentPhase::Error, false, 5.0 * scale + 1.0),
            (
                AgentPhase::WaitingApproval,
                false,
                0.62 * 10.0 * scale + 1.6,
            ),
        ] {
            let mut pm = Pixmap::new(side, side).ok_or("pm bounds")?;
            draw_agent_phase_icon_mode(
                &mut pm.as_mut(),
                phase,
                cx,
                cy,
                10.0,
                scale,
                wc,
                false,
                true,
                PhaseColorMode::StdDark,
            );
            for y in 0..side {
                for x in 0..side {
                    if pm.data()[((y * side + x) * 4 + 3) as usize] > 0 {
                        let dx = (x as f32 + 0.5 - cx).abs();
                        let dy = (y as f32 + 0.5 - cy).abs();
                        assert!(
                            dx <= max_r && dy <= max_r,
                            "{phase:?} wc={wc}@{scale}x escaped bounds: dx={dx:.2} dy={dy:.2} max={max_r:.2}"
                        );
                    }
                }
            }
        }
    }

    // Static Waiting agents leave both MainWindow 0x3046 and Island 0x501 disarmed (0.00% CPU).
    let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let mut st_wait = (*fixture_view_state(true, false)).clone();
    let w_row = mk_agent(AgentPhase::Waiting, false, None, "Claude");
    st_wait.agents = vec![w_row.clone()];
    st_wait.agent_enabled = true;
    st_wait.agent_show_island = true;
    st_wait.m3 = Some(Arc::new(M3ViewData {
        agent_groups: vec![AgentGroupView {
            id: "g-wait".to_string(),
            parent: w_row,
            collapsed_phase: AgentPhase::Waiting,
            raw_status: "等待子任务".to_string(),
            waiting_for_subagents: true,
            subagents: Vec::new(),
            is_orphan: false,
        }],
        ..M3ViewData::default()
    }));
    let ren = SharedRenderer::new();
    let mut mw = MainWindowSurface::new(40, 40, None, true)?;
    mw.set_reduce_motion(false);
    mw.open_tab_no_activate(MainTab::Overview, &st_wait, &ren)?;
    assert!(!mw.agent_phase_armed());
    mw.hide();

    let mut isl = IslandSurface::new(200, 20, true, false)?;
    isl.show(&st_wait, &ren)?;
    assert_eq!(isl.pulse_interval_ms(), 0);
    isl.hide();
    Ok(())
}
