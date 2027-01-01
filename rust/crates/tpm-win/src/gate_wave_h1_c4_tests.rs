#![forbid(unsafe_code)]

//! Wave H1 Commit #4 regression tests (`P1-WIN-01/02`, `P2-01` / `LOW-3`, `P3-01/02`).

use crate::main_window::controls::{HitAction, HitRegion};
use crate::main_window::input::{
    active_content_focus_hit_idx, handle_key_down, handle_tab_key, FocusZone, VK_DOWN, VK_UP,
};
use crate::main_window::settings::{EDIT_HOOK_KEY, EDIT_HOOK_MODEL};
use crate::main_window::MainWindowSurface;
use crate::state_m3::MainTab;
use crate::win32_sys::edit_host::EditFieldSpec;

#[test]
fn h1_c4_tab_cycle_reaches_edits_suppresses_double_ring_and_clips_gap() -> Result<(), String> {
    let _g = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let mut mw = MainWindowSurface::new(40, 40, None, true)?;
    mw.active_tab = MainTab::Hookup;
    let mk_hit = |x, action| HitRegion {
        x,
        y: 60.0,
        w: 90.0,
        h: 28.0,
        action,
        tooltip: None,
    };
    let mk_edit = |id| EditFieldSpec {
        id,
        x_px: 220,
        y_px: 120,
        w_px: 200,
        h_px: 28,
        frame_w_px: 200,
        value: String::new(),
        placeholder: String::new(),
        password: false,
        revealed: false,
        visible: true,
    };
    mw.hits = vec![
        mk_hit(0.0, HitAction::SwitchTab(MainTab::Hookup)),
        mk_hit(220.0, HitAction::RefreshNow),
        mk_hit(330.0, HitAction::ToggleOverviewSort),
    ];
    mw.edits_buf = vec![mk_edit(EDIT_HOOK_MODEL), mk_edit(EDIT_HOOK_KEY)];
    mw.focus_zone = FocusZone::Sidebar;
    mw.sidebar.focus_slot = 8;

    // Forward Tab: Sidebar(8) -> Content(0) -> Content(1) -> Edit(0) -> Edit(1) -> Sidebar(0)
    assert!(handle_tab_key(&mut mw, false) && mw.focus_zone == FocusZone::Content(0));
    assert!(handle_tab_key(&mut mw, false) && mw.focus_zone == FocusZone::Content(1));
    assert!(handle_tab_key(&mut mw, false) && mw.focus_zone == FocusZone::Edit(0));
    assert_eq!(mw.settings.pending_focus_field, Some(EDIT_HOOK_MODEL));
    assert!(!handle_key_down(&mut mw, VK_UP) && !handle_key_down(&mut mw, VK_DOWN));
    assert_eq!(
        active_content_focus_hit_idx(mw.focus_zone, None, &mw.hits),
        None
    );
    assert_eq!(
        active_content_focus_hit_idx(FocusZone::Content(0), Some(EDIT_HOOK_KEY), &mw.hits),
        None
    );
    assert_eq!(
        active_content_focus_hit_idx(FocusZone::Content(1), None, &mw.hits),
        Some(2)
    );
    assert!(handle_tab_key(&mut mw, false) && mw.focus_zone == FocusZone::Edit(1));
    assert_eq!(mw.settings.pending_focus_field, Some(EDIT_HOOK_KEY));
    assert!(
        handle_tab_key(&mut mw, false)
            && mw.focus_zone == FocusZone::Sidebar
            && mw.sidebar.focus_slot == 0
    );

    // Reverse Shift+Tab: Sidebar(0) -> Edit(1) -> Edit(0) -> Content(1) -> Content(0) -> Sidebar(8)
    assert!(handle_tab_key(&mut mw, true) && mw.focus_zone == FocusZone::Edit(1));
    assert!(handle_tab_key(&mut mw, true) && mw.focus_zone == FocusZone::Edit(0));
    assert!(handle_tab_key(&mut mw, true) && mw.focus_zone == FocusZone::Content(1));
    assert!(handle_tab_key(&mut mw, true) && mw.focus_zone == FocusZone::Content(0));
    assert!(
        handle_tab_key(&mut mw, true)
            && mw.focus_zone == FocusZone::Sidebar
            && mw.sidebar.focus_slot == 8
    );

    // P2-01 + P3-01: 2.0dp breathing gap at x=19, ring at x=17 (#60A5FA), 0 bleed above clip_top=20
    let mut pm = tiny_skia::Pixmap::new(120, 80).ok_or("pixmap")?;
    crate::main_window::render_sync::draw_content_focus_ring(
        &mut pm.as_mut(),
        [20.0, 20.0, 60.0, 24.0],
        20.0,
        80.0,
        1.0,
        true,
        false,
    );
    assert!(pm
        .pixels()
        .as_chunks::<120>()
        .0
        .iter()
        .take(20)
        .all(|row| row.iter().all(|p| p.alpha() == 0)));
    assert_eq!(pm.pixel(19, 32).map(|p| p.alpha()), Some(0));
    let ring = pm.pixel(17, 32).ok_or("ring px")?;
    assert_eq!(
        (ring.red(), ring.green(), ring.blue(), ring.alpha()),
        (0x60, 0xA5, 0xFA, 255)
    );
    Ok(())
}
