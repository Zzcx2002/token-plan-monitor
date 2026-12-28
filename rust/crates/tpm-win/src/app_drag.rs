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

pub(crate) fn clamp_island_pos(
    saved: (Option<i32>, Option<i32>),
    work: (i32, i32, i32, i32),
    scale: f64,
) -> (i32, i32) {
    let s = scale.max(0.5);
    let w = crate::surfaces::dp_to_px(248.0, s);
    let h = crate::surfaces::dp_to_px(36.0, s);
    let (wl, wt, wr, _) = work;
    let default_x = wl + ((wr - wl - w).max(0) / 2);
    let default_y = wt + (10.0 * s).round() as i32;
    let raw_x = saved.0.unwrap_or(default_x);
    let raw_y = saved.1.unwrap_or(default_y);
    tpm_core::presentation::clamp_island_position(raw_x, raw_y, w, h, work)
}

pub(crate) fn load_island_pos(data_dir: &Path) -> (i32, i32) {
    let saved = tpm_core::schema::read_json_value(&data_dir.join("agents.json"))
        .ok()
        .flatten()
        .map(|v| tpm_core::schema::agents::AgentsFile::from_json_with_migration(&v).0)
        .map(|af| (af.agents.island_x, af.agents.island_y))
        .unwrap_or((None, None));
    let (ref_x, ref_y) = match saved {
        (Some(x), Some(y)) => (x, y),
        _ => (0, 0),
    };
    let work = monitor_work_area_for_point(ref_x, ref_y);
    let dpi = crate::win32_sys::tray_sys::monitor_dpi_for_point(ref_x, ref_y);
    clamp_island_pos(saved, work, dpi as f64 / 96.0)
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

pub(crate) fn persist_island_pos_opt(data_dir: &Path, x: Option<i32>, y: Option<i32>) {
    if let Err(err) = crate::state_load::update_agents_file_locked(data_dir, |af| {
        af.agents.island_x = x;
        af.agents.island_y = y;
    }) {
        crate::logging::log_warn_rate_limited(
            "island",
            "persist_pos",
            std::time::Duration::from_secs(60),
            &format!("persist island position failed: {err}"),
        );
    }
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
    card: &mut crate::surfaces::card::DesktopCardSurface,
    main_win: &crate::main_window::MainWindowSurface,
    island: &mut crate::surfaces::island::IslandSurface,
    state: &crate::state::ViewState,
    renderer: &crate::surfaces::SharedRenderer,
) -> bool {
    let cur = cursor_pos();
    let dx = cur.0 - drag.start_cursor.0;
    let dy = cur.1 - drag.start_cursor.1;
    if !drag.dragging && dx.abs() < DRAG_THRESHOLD_PX && dy.abs() < DRAG_THRESHOLD_PX {
        return false;
    }
    if !drag.dragging && drag.target == DragTarget::Card && card.cancel_press() {
        let _ = card.render(state, renderer);
    }
    drag.dragging = true;
    let nx = drag.start_pos.0 + dx;
    let ny = drag.start_pos.1 + dy;
    match drag.target {
        DragTarget::Card => card.move_to(nx, ny),
        DragTarget::Main => main_win.move_to(nx, ny),
        DragTarget::Island => {
            let work = monitor_work_area_for_point(cur.0, cur.1);
            island.move_with_snap_rendered(nx, ny, work, true, state, renderer);
        }
    }
    true
}

#[cfg(test)]
mod island_pos_tests {
    use super::clamp_island_pos;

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
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn finish_drag(
    drag: WindowDrag,
    card: &crate::surfaces::card::DesktopCardSurface,
    island: &mut crate::surfaces::island::IslandSurface,
    persistence: &mut crate::state::AppPersistence,
    data_dir: &Path,
    state: &crate::state::ViewState,
    renderer: &crate::surfaces::SharedRenderer,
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
            let (px, py) = island.finish_drag_snap(state, renderer);
            persist_island_pos_opt(data_dir, px, py);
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

#[allow(clippy::too_many_arguments)]
pub(crate) fn shutdown_resident(
    collector: &mut crate::collector::BackgroundCollector,
    main_win: &mut crate::main_window::MainWindowSurface,
    menu: &mut crate::surfaces::menu::FluentMenuSurface,
    hover: &mut crate::surfaces::hover_preview::HoverPreviewSurface,
    island: &mut crate::surfaces::island::IslandSurface,
    card: &mut crate::surfaces::card::DesktopCardSurface,
    tray: &mut crate::tray_ctrl::TrayController,
    tray_owner: &crate::win32_sys::window::Win32Window,
    persistence: &mut crate::state::AppPersistence,
    single: &mut tpm_core::instance::SingleInstance,
) {
    collector.stop_and_join();
    let (mw, mh) = main_win.size_dp();
    persistence.geometry.insert("main".to_string(), [mw, mh]);
    let _ = persistence.save_all();
    main_win.hide();
    menu.hide();
    hover.hide();
    island.hide();
    card.hide();
    tray.remove(tray_owner);
    single.release();
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_theme_changed(
    state: &mut std::sync::Arc<crate::state::ViewState>,
    card: &mut crate::surfaces::card::DesktopCardSurface,
    island: &mut crate::surfaces::island::IslandSurface,
    hover: &mut crate::surfaces::hover_preview::HoverPreviewSurface,
    menu: &mut crate::surfaces::menu::FluentMenuSurface,
    main_win: &mut crate::main_window::MainWindowSurface,
    renderer: &crate::surfaces::SharedRenderer,
) {
    let next_dark = !crate::win32_sys::tray_sys::read_system_apps_use_light_theme().unwrap_or(true);
    if next_dark != state.system_is_dark {
        let mut updated = (**state).clone();
        updated.system_is_dark = next_dark;
        *state = std::sync::Arc::new(updated);
        crate::app_dispatch::rerender_visible_surfaces(
            state,
            card,
            island,
            hover,
            Some(menu),
            main_win,
            renderer,
        );
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_tray_dblclk(
    tray_click_armed: &mut bool,
    suppress_until: &mut Option<std::time::Instant>,
    timer_id: usize,
    tray_owner: &crate::win32_sys::window::Win32Window,
    hover: &mut crate::surfaces::hover_preview::HoverPreviewSurface,
    island: &crate::surfaces::island::IslandSurface,
    hover_anchor: &mut Option<(i32, i32, i32, i32)>,
    main_win: &mut crate::main_window::MainWindowSurface,
    state: &crate::state::ViewState,
    renderer: &crate::surfaces::SharedRenderer,
) {
    if *tray_click_armed {
        tray_owner.kill_timer(timer_id);
        *tray_click_armed = false;
    }
    *suppress_until = Some(std::time::Instant::now() + std::time::Duration::from_millis(450));
    hover.cancel_show_delay();
    hover.hide_and_restore_island(island);
    *hover_anchor = None;
    let _ = main_win.open_tab(crate::state_m3::MainTab::Overview, None, state, renderer);
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_tray_lbuttonup(
    tray_click_armed: &mut bool,
    suppress_until: &mut Option<std::time::Instant>,
    timer_id: usize,
    delay_ms: u32,
    tray_owner: &crate::win32_sys::window::Win32Window,
    hover: &mut crate::surfaces::hover_preview::HoverPreviewSurface,
    island: &crate::surfaces::island::IslandSurface,
    hover_anchor: &mut Option<(i32, i32, i32, i32)>,
) {
    if suppress_until.is_some_and(|until| std::time::Instant::now() < until) {
        return;
    }
    *suppress_until = None;
    hover.cancel_show_delay();
    hover.hide_and_restore_island(island);
    *hover_anchor = None;
    if !*tray_click_armed {
        tray_owner.set_timer(timer_id, delay_ms);
        *tray_click_armed = true;
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_dpi_changed(
    hwnd_key: usize,
    dpi: u32,
    state: &crate::state::ViewState,
    card: &mut crate::surfaces::card::DesktopCardSurface,
    main_win: &mut crate::main_window::MainWindowSurface,
    island: &mut crate::surfaces::island::IslandSurface,
    hover: &mut crate::surfaces::hover_preview::HoverPreviewSurface,
    menu: &mut crate::surfaces::menu::FluentMenuSurface,
    renderer: &crate::surfaces::SharedRenderer,
) {
    if hwnd_key == card.hwnd_key() {
        card.on_dpi_changed(dpi, state, renderer);
    } else if hwnd_key == main_win.hwnd_key() {
        main_win.on_dpi_changed(dpi, state, renderer);
    } else if hwnd_key == island.hwnd_key() {
        island.on_dpi_changed(dpi, state, renderer);
    } else if hwnd_key == hover.hwnd_key() {
        hover.on_dpi_changed(dpi, state, renderer);
    } else if hwnd_key == menu.hwnd_key() {
        menu.on_dpi_changed(dpi, state, renderer);
    }
}

pub(crate) fn handle_card_exit_size_move(
    card: &mut crate::surfaces::card::DesktopCardSurface,
    island: &mut crate::surfaces::island::IslandSurface,
    persistence: &mut crate::state::AppPersistence,
    state: &crate::state::ViewState,
    renderer: &crate::surfaces::SharedRenderer,
    now: std::time::Instant,
) {
    island.set_resizing(false, state);
    let work = monitor_work_area_for_window(card.window().hwnd());
    snap_card_to_edge(card, work);
    card.clamp_to_work_area(work);
    let spec = crate::surfaces::card::card_min_size_for(state);
    card.invalidate_min_track_cache();
    let (min_w_px, min_h_px, _) = card.apply_min_track_for(spec);
    let (cw, ch) = card.window().get_client_size();
    let work_w = (work.2 - work.0).max(1);
    let work_h = (work.3 - work.1).max(1);
    if cw > 0 && ch > 0 && (cw < min_w_px || ch < min_h_px) {
        card.window()
            .resize(cw.max(min_w_px).min(work_w), ch.max(min_h_px).min(work_h));
        card.clamp_to_work_area(work);
    }
    let (w_dp, h_dp) = card.sync_size_from_window();
    let _ = card.render(state, renderer);
    let (l, t, _, _) = card.rect();
    let max_w_dp = (work_w as f64 / card.window().dpi_scale().max(0.5))
        .floor()
        .max(1.0) as u32;
    let max_h_dp = (work_h as f64 / card.window().dpi_scale().max(0.5))
        .floor()
        .max(1.0) as u32;
    persistence.widget.widget.x = Some(l);
    persistence.widget.widget.y = Some(t);
    persistence.widget.widget.width = w_dp
        .max(spec.min_w_dp.ceil() as u32)
        .min(max_w_dp.max(spec.min_w_dp.ceil() as u32));
    persistence.widget.widget.height = h_dp
        .max(spec.min_h_dp.ceil() as u32)
        .min(max_h_dp.max(spec.min_h_dp.ceil() as u32));
    persistence.mark_dirty(now);
}

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_wake_event(
    mailbox: &crate::state::SharedStateHandle,
    state: &mut std::sync::Arc<crate::state::ViewState>,
    card: &mut crate::surfaces::card::DesktopCardSurface,
    island: &mut crate::surfaces::island::IslandSurface,
    hover: &mut crate::surfaces::hover_preview::HoverPreviewSurface,
    main_win: &mut crate::main_window::MainWindowSurface,
    tray: &mut crate::tray_ctrl::TrayController,
    tray_owner: &crate::win32_sys::window::Win32Window,
    alerts: &crate::collector::AlertMailbox,
    settings_mailbox: &crate::main_window::settings::async_ops::SettingsAsyncMailbox,
    has_dirty_prefs: bool,
    now_ms: u64,
    renderer: &crate::surfaces::SharedRenderer,
) {
    if let Some(next) = mailbox.take_latest() {
        let merged = crate::state_load::merge_wake_view_state(
            state,
            (*next).clone(),
            state.system_is_dark,
            has_dirty_prefs,
        );
        *state = std::sync::Arc::new(merged);
        island.mark_snapshot_received();
        main_win.mark_snapshot_received();
        let delta_changed = island.note_tokens(state.metered.today_tokens, now_ms, state);
        if card.is_visible() {
            let _ = card.render(state, renderer);
        }
        crate::app_dispatch::sync_island_visibility(island, state, renderer);
        if delta_changed && island.is_visible() {
            if let Err(err) = island.render(state, renderer) {
                crate::logging::log_warn_rate_limited(
                    "island",
                    "wake_delta_render_err",
                    std::time::Duration::from_secs(30),
                    &err,
                );
            }
        }
        if hover.is_visible() {
            let _ = hover.render(state, renderer);
        }
        if main_win.is_visible() {
            let _ = main_win.render(state, renderer);
        }
        for alert in alerts.drain_all() {
            tray.push_alert(&alert.dedup_key, &alert.title, &alert.body, alert.warning);
        }
        tray.sync_or_retry(tray_owner, state, false);
    }
    if main_win.is_visible() {
        crate::app_dispatch::drain_settings_async(settings_mailbox, main_win, state, renderer);
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn hide_card_and_hover(
    card: &mut crate::surfaces::card::DesktopCardSurface,
    main_win: &mut crate::main_window::MainWindowSurface,
    hover: &mut crate::surfaces::hover_preview::HoverPreviewSurface,
    hover_anchor: &mut Option<(i32, i32, i32, i32)>,
    persistence: &mut crate::state::AppPersistence,
    state: &crate::state::ViewState,
    renderer: &crate::surfaces::SharedRenderer,
    now: std::time::Instant,
) {
    hover.cancel_show_delay();
    hover.hide();
    *hover_anchor = None;
    card.hide();
    main_win.settings.default_show_card = false;
    persistence.widget.widget.visible = false;
    persistence.mark_dirty(now);
    if main_win.is_visible() {
        let _ = main_win.render(state, renderer);
    }
}

pub(crate) fn show_context_menu_at_rect(
    menu: &mut crate::surfaces::menu::FluentMenuSurface,
    rc: (i32, i32, i32, i32),
    align: crate::surfaces::menu::MenuAlign,
    state: &crate::state::ViewState,
    card_vis: bool,
    island_vis: bool,
    renderer: &crate::surfaces::SharedRenderer,
) {
    let work = crate::win32_sys::tray_sys::monitor_work_area_for_point(rc.0, rc.1);
    let _ = menu.show_at_rect(rc, work, state, card_vis, island_vis, renderer, true, align);
}

pub(crate) fn init_resident_surfaces(
    data_dir: &std::path::Path,
    persistence: &crate::state::AppPersistence,
    state: &crate::state::ViewState,
    reduce_motion: bool,
) -> Result<
    (
        crate::surfaces::card::DesktopCardSurface,
        crate::main_window::MainWindowSurface,
        crate::surfaces::island::IslandSurface,
    ),
    String,
> {
    let mut card = crate::surfaces::card::DesktopCardSurface::new(
        persistence.widget.widget.x.unwrap_or(120),
        persistence.widget.widget.y.unwrap_or(120),
        persistence.widget.widget.width,
        persistence.widget.widget.height,
        state.effective_is_dark(),
        state.top_most,
    )?;
    card.set_reduce_motion(reduce_motion);
    let mut main_win = crate::main_window::MainWindowSurface::new(
        100,
        80,
        persistence.geometry.get("main").copied(),
        state.effective_is_dark(),
    )?;
    let sidebar_collapsed = persistence
        .appearance
        .extra
        .get("main_sidebar_collapsed")
        .and_then(serde_json::Value::as_bool)
        .unwrap_or(false);
    main_win.restore_sidebar_collapsed(sidebar_collapsed);
    main_win.set_reduce_motion(reduce_motion);
    main_win.settings.prefers_reduced_motion = reduce_motion;
    main_win.set_data_dir(data_dir.to_path_buf());
    let main_work = monitor_work_area_for_window(main_win.window().hwnd());
    main_win.clamp_to_work_area(main_work);
    let island_xy = load_island_pos(data_dir);
    let mut island = crate::surfaces::island::IslandSurface::new(
        island_xy.0,
        island_xy.1,
        state.effective_is_dark(),
        reduce_motion,
    )?;
    let pinned = persistence
        .appearance
        .extra
        .get("island_pinned")
        .and_then(serde_json::Value::as_bool)
        .unwrap_or(false);
    let expanded = persistence
        .appearance
        .extra
        .get("island_expanded")
        .and_then(serde_json::Value::as_bool)
        .unwrap_or(false);
    island.restore_ui_state(pinned, expanded);
    Ok((card, main_win, island))
}

pub(crate) fn sync_main_sidebar_to_persistence(
    persistence: &mut crate::state::AppPersistence,
    collapsed: bool,
    now: std::time::Instant,
) {
    persistence.appearance.extra.insert(
        "main_sidebar_collapsed".to_string(),
        serde_json::Value::Bool(collapsed),
    );
    persistence.mark_dirty(now);
}
