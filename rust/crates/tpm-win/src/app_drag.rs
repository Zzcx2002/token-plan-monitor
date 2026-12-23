#![forbid(unsafe_code)]

//! Window drag state and island position persistence extracted from `app.rs`.

use std::path::Path;

use crate::win32_sys::tray_sys::{
    capture_mouse, cursor_pos, monitor_work_area_for_point, monitor_work_area_for_window,
    release_mouse_capture,
};

pub(crate) const DRAG_THRESHOLD_PX: i32 = 5;

#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) enum DragTarget {
    Main,
    Card,
    Island,
}

pub(crate) struct WindowDrag {
    pub(crate) target: DragTarget,
    pub(crate) hwnd_key: usize,
    pub(crate) start_cursor: (i32, i32),
    pub(crate) start_pos: (i32, i32),
    pub(crate) dragging: bool,
}

pub(crate) fn load_island_pos(data_dir: &Path) -> (i32, i32) {
    let saved = tpm_core::schema::read_json_value(&data_dir.join("agents.json"))
        .ok()
        .flatten()
        .map(|v| tpm_core::schema::agents::AgentsFile::from_json_with_migration(&v).0)
        .map(|af| (af.agents.island_x, af.agents.island_y));
    let work = monitor_work_area_for_point(0, 0);
    let (wl, wt, wr, wb) = work;
    let default_x = wl + ((wr - wl - 248).max(0) / 2);
    let default_y = wt + 10;
    let raw_x = saved.and_then(|s| s.0).unwrap_or(default_x);
    let raw_y = saved.and_then(|s| s.1).unwrap_or(default_y);
    let max_x = (wr - 8 - 248).max(wl + 8);
    let max_y = (wb - 8 - 36).max(wt + 8);
    (raw_x.clamp(wl + 8, max_x), raw_y.clamp(wt + 8, max_y))
}

/// Edge-glide snap within `16px` of nearest monitor work-area edge.
pub(crate) fn snap_card_to_edge(
    card: &crate::surfaces::card::DesktopCardSurface,
    work: (i32, i32, i32, i32),
) {
    const SNAP_PX: i32 = 16;
    let (l, t, r, b) = card.rect();
    let w = (r - l).max(1);
    let h = (b - t).max(1);
    let (wl, wt, wr, wb) = work;
    let mut nx = l;
    let mut ny = t;
    if (l - (wl + 8)).abs() <= SNAP_PX {
        nx = wl + 8;
    } else if ((wr - 8) - r).abs() <= SNAP_PX {
        nx = wr - 8 - w;
    }
    if (t - (wt + 8)).abs() <= SNAP_PX {
        ny = wt + 8;
    } else if ((wb - 8) - b).abs() <= SNAP_PX {
        ny = wb - 8 - h;
    }
    if nx != l || ny != t {
        card.move_to(nx, ny);
    }
}

pub(crate) fn persist_island_pos(data_dir: &Path, x: i32, y: i32) {
    let path = data_dir.join("agents.json");
    let mut af = tpm_core::schema::read_json_value(&path)
        .ok()
        .flatten()
        .map(|v| tpm_core::schema::agents::AgentsFile::from_json_with_migration(&v).0)
        .unwrap_or_default();
    af.agents.island_x = Some(x);
    af.agents.island_y = Some(y);
    let _ = tpm_core::schema::write_schema_json(&path, &af, true);
}

pub(crate) fn begin_drag(
    target: DragTarget,
    hwnd: crate::win32_sys::dynload::Hwnd,
    start_pos: (i32, i32),
) -> WindowDrag {
    capture_mouse(hwnd);
    WindowDrag {
        target,
        hwnd_key: hwnd as usize,
        start_cursor: cursor_pos(),
        start_pos,
        dragging: false,
    }
}

pub(crate) fn handle_drag_move(
    drag: &mut WindowDrag,
    card: &crate::surfaces::card::DesktopCardSurface,
    main_win: &crate::main_window::MainWindowSurface,
    island: &mut crate::surfaces::island::IslandSurface,
) -> bool {
    let cur = cursor_pos();
    let dx = cur.0 - drag.start_cursor.0;
    let dy = cur.1 - drag.start_cursor.1;
    if !drag.dragging && dx.abs() < DRAG_THRESHOLD_PX && dy.abs() < DRAG_THRESHOLD_PX {
        return false;
    }
    drag.dragging = true;
    let nx = drag.start_pos.0 + dx;
    let ny = drag.start_pos.1 + dy;
    match drag.target {
        DragTarget::Card => card.move_to(nx, ny),
        DragTarget::Main => main_win.move_to(nx, ny),
        DragTarget::Island => {
            let work = monitor_work_area_for_point(cur.0, cur.1);
            island.move_with_snap(nx, ny, work, true);
        }
    }
    true
}

pub(crate) fn finish_drag(
    drag: WindowDrag,
    card: &crate::surfaces::card::DesktopCardSurface,
    island: &crate::surfaces::island::IslandSurface,
    persistence: &mut crate::state::AppPersistence,
    data_dir: &Path,
    now: std::time::Instant,
) -> (bool, bool) {
    release_mouse_capture();
    if !drag.dragging {
        return (false, false);
    }
    let mut dirty = false;
    match drag.target {
        DragTarget::Card => {
            let work = monitor_work_area_for_window(card.window().hwnd());
            snap_card_to_edge(card, work);
            card.clamp_to_work_area(work);
            let (l, t, _, _) = card.rect();
            persistence.widget.widget.x = Some(l);
            persistence.widget.widget.y = Some(t);
            persistence.mark_dirty(now);
            dirty = true;
        }
        DragTarget::Island => {
            let (ix, iy) = island.pos();
            persist_island_pos(data_dir, ix, iy);
        }
        DragTarget::Main => {}
    }
    (true, dirty)
}

#[cfg(test)]
mod tests {
    use tpm_core::instance::SingleInstance;

    use crate::win32_sys::events::{drain_window_events, WindowEvent};
    use crate::win32_sys::tray_sys::{post_wake, wait_for_messages_or_event, WaitOutcome};
    use crate::win32_sys::window::{pump_messages, Win32Window, WindowSpec};

    #[test]
    fn msg_wait_wakes_on_single_instance_raise_event_and_wm_app_wake() -> Result<(), String> {
        let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let dir =
            std::env::temp_dir().join(format!("tpm-m2b-wake-{}", uuid::Uuid::new_v4().simple()));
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
}
