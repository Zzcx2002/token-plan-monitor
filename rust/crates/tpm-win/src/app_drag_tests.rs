use super::clamp_island_pos;
use tpm_core::instance::SingleInstance;

use crate::win32_sys::events::{drain_window_events, WindowEvent};
use crate::win32_sys::tray_sys::{post_wake, wait_for_messages_or_event, WaitOutcome};
use crate::win32_sys::window::{pump_messages, Win32Window, WindowSpec};

#[test]
fn island_pos_clamps_within_secondary_and_negative_monitors() {
    // Negative left secondary monitor (-1920..0) at 150% DPI.
    let sec = (-1920, 0, 0, 1040);
    assert_eq!(
        clamp_island_pos((Some(-1000), Some(20)), sec, 1.5),
        (-1000, 20)
    );
    // Off-edge inside secondary clamps inside secondary bounds (margin=0), NOT primary.
    let clamped = clamp_island_pos((Some(-50), Some(2000)), sec, 1.5);
    assert!(clamped.0 <= -372 && clamped.0 >= -1920);
    assert!(clamped.1 <= 1040 - 54);
    // Right secondary monitor (1920..3840) at 100% DPI.
    let right = (1920, 0, 3840, 1040);
    assert_eq!(
        clamp_island_pos((Some(2200), Some(12)), right, 1.0),
        (2200, 12)
    );
}

#[test]
fn msg_wait_wakes_on_single_instance_raise_event_and_wm_app_wake() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let dir = std::env::temp_dir().join(format!("tpm-m2b-wake-{}", uuid::Uuid::new_v4().simple()));
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let mut primary = SingleInstance::for_data_dir(&dir).map_err(|e| e.to_string())?;
    let secondary = SingleInstance::for_data_dir(&dir).map_err(|e| e.to_string())?;
    assert!(primary.acquire().map_err(|e| e.to_string())?);
    assert!(secondary.signal_existing().map_err(|e| e.to_string())?);
    let outcome = wait_for_messages_or_event(primary.raise_event_raw_handle(), 200);
    assert_eq!(outcome, WaitOutcome::EventSignaled);
    primary.release();
    let _ = std::fs::remove_dir_all(&dir);

    let win = Win32Window::create(&WindowSpec {
        title: "Wake Test",
        x: 0,
        y: 0,
        width: 32,
        height: 32,
        layered: false,
        tool_window: true,
        resizable: false,
        is_dark: true,
        surface_rgb: (28, 30, 36),
        border_rgb: (49, 53, 64),
        small_round: false,
    })?;
    assert!(post_wake(win.hwnd()));
    assert!(!pump_messages());
    let mut evs = Vec::new();
    drain_window_events(&mut evs);
    assert!(evs
        .iter()
        .any(|(h, e)| *h == win.hwnd_key() && *e == WindowEvent::Wake));
    Ok(())
}

#[test]
fn f01_island_non_drag_finish_clears_is_dragging() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let dir = std::env::temp_dir().join(format!("tpm-f01-drag-{}", uuid::Uuid::new_v4().simple()));
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let mut persistence = crate::state::AppPersistence::load(&dir);
    let state = (*crate::state::fixture_view_state(true, false)).clone();
    let renderer = crate::surfaces::SharedRenderer::new();
    let card = crate::surfaces::card::DesktopCardSurface::new(100, 100, 384, 168, true, false)?;
    let mut island = crate::surfaces::island::IslandSurface::new(200, 20, true, false)?;
    island.on_drag_start();
    assert!(island.is_dragging());
    let res = super::finish_drag(
        super::WindowDrag {
            target: super::DragTarget::Island,
            hwnd_key: island.hwnd_key(),
            start_cursor: (210, 30),
            start_pos: (200, 20),
            prev_cursor: (210, 30),
            prev_time: std::time::Instant::now(),
            vel_px_s: (0.0, 0.0),
            dragging: false,
        },
        &card,
        &mut island,
        &mut persistence,
        &dir,
        &state,
        &renderer,
        std::time::Instant::now(),
    );
    let _ = std::fs::remove_dir_all(&dir);
    assert_eq!(res, (false, false));
    assert!(!island.is_dragging());
    Ok(())
}
