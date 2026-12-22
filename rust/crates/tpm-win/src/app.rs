#![forbid(unsafe_code)]

//! Live M2-B runtime coordinator:
//! - `SingleInstance` (secondary signals Raise Event & exits `0` without GUI init),
//! - zero-polling `MsgWaitForMultipleObjectsEx` event loop on the Raise Event handle,
//! - honest live `tpm-core` `data_dir` loading (ZERO fixture data in live mode),
//! - `Arc<ViewState>` wake delivery via `PostMessageW(wake_hwnd, WM_APP_WAKE, 0, 0)`,
//! - `WM_QUIT` propagation from `PostQuitMessage(0)`,
//! - `AppsUseLightTheme` + `WM_SETTINGCHANGE("ImmersiveColorSet")` & `WM_DPICHANGED`,
//! - debounced atomic `data_dir` persistence (`widget.json`, `appearance.json`, `window_geometry.json`).

use std::path::Path;
use std::sync::Arc;
use std::time::Instant;

use tpm_core::instance::SingleInstance;

use crate::app_dispatch::{apply_theme, dispatch_menu_action, next_theme};
use crate::collector::BackgroundCollector;
use crate::main_window::{MainWindowAction, MainWindowSurface, MAIN_COPY_TIMER_ID};
use crate::state::{AppPersistence, CardStyle, CardTabMode, SharedStateHandle, ViewState};
use crate::state_load::load_live_view_state;
use crate::state_m3::MainTab;
use crate::surfaces::card::{CardHitAction, DesktopCardSurface};
use crate::surfaces::hover_preview::HoverPreviewSurface;
use crate::surfaces::island::{IslandSurface, ISLAND_PULSE_TIMER_ID};
use crate::surfaces::menu::FluentMenuSurface;
use crate::surfaces::tray::TraySurface;
use crate::surfaces::SharedRenderer;
use crate::win32_sys::dwm::client_area_animations_enabled;
use crate::win32_sys::events::{drain_window_events, WindowEvent};
use crate::win32_sys::tray_sys::{
    cursor_pos, monitor_work_area_for_point, monitor_work_area_for_window,
    read_system_apps_use_light_theme, track_mouse_leave, wait_for_messages_or_event, WaitOutcome,
};
use crate::win32_sys::window::{post_quit_message, pump_messages};

const WM_MOUSEMOVE_MSG: u32 = 0x0200;
const WM_LBUTTONUP_MSG: u32 = 0x0202;
const WM_LBUTTONDBLCLK_MSG: u32 = 0x0203;
const WM_RBUTTONUP_MSG: u32 = 0x0205;
const TRAY_UID: u32 = 1;
const PERSIST_WAIT_INFINITE: u32 = u32::MAX;

/// Run the live M2-B resident application bound to `data_dir`.
/// Returns immediately with `Ok(())` on secondary launch after signaling the primary Raise Event.
pub fn run_resident_app(data_dir: &Path) -> Result<(), String> {
    let mut single = SingleInstance::for_data_dir(data_dir)
        .map_err(|e| format!("single-instance init failed: {e}"))?;
    let acquired = single
        .acquire()
        .map_err(|e| format!("single-instance acquire failed: {e}"))?;
    if !acquired {
        let _ = single.signal_existing();
        return Ok(());
    }

    let system_is_dark = !read_system_apps_use_light_theme().unwrap_or(true);
    let reduce_motion = !client_area_animations_enabled();
    let mut persistence = AppPersistence::load(data_dir);
    let renderer = SharedRenderer::new();
    let mailbox = Arc::new(SharedStateHandle::new());

    // Live mode strictly loads from `tpm-core` `data_dir` — never `fixture_view_state`.
    let mut state: Arc<ViewState> = load_live_view_state(data_dir, system_is_dark);

    let card_x = persistence.widget.widget.x.unwrap_or(120);
    let card_y = persistence.widget.widget.y.unwrap_or(120);
    let mut card = DesktopCardSurface::new(
        card_x,
        card_y,
        persistence.widget.widget.width,
        persistence.widget.widget.height,
        state.effective_is_dark(),
        state.top_most,
    )?;
    let mut main_win = MainWindowSurface::new(
        100,
        80,
        persistence.geometry.get("main").copied(),
        state.effective_is_dark(),
    )?;
    main_win.set_data_dir(data_dir.to_path_buf());
    let mut island = IslandSurface::new(400, 10, state.effective_is_dark(), reduce_motion)?;
    let mut menu = FluentMenuSurface::new(state.effective_is_dark())?;
    let mut hover = HoverPreviewSurface::new(state.effective_is_dark())?;
    let mut tray = TraySurface::new(card.window(), TRAY_UID);
    let mut hover_anchor: Option<(i32, i32, i32, i32)> = None;

    if persistence.widget.widget.visible {
        card.show(&state, &renderer)?;
    }
    if !state.agents.is_empty() {
        island.show(&state, &renderer)?;
    }
    let _ = tray.sync(&state, "Token Plan Monitor", true);

    let start = Instant::now();
    let mut events = Vec::with_capacity(64);
    let mut pending_save = false;
    let raise_handle = single.raise_event_raw_handle();
    let wake_hwnd_key = card.window().hwnd_key();
    let data_dir_buf = data_dir.to_path_buf();
    let mut collector = BackgroundCollector::start(
        data_dir_buf.clone(),
        wake_hwnd_key,
        Arc::clone(&mailbox),
        system_is_dark,
    );

    loop {
        let wait_ms = if pending_save {
            260
        } else {
            PERSIST_WAIT_INFINITE
        };
        match wait_for_messages_or_event(raise_handle, wait_ms) {
            WaitOutcome::EventSignaled => {
                let _ = main_win.open_tab(MainTab::Overview, None, &state, &renderer);
            }
            WaitOutcome::MessagesReady | WaitOutcome::Timeout => {}
            WaitOutcome::Failed => break,
        }

        if pump_messages() {
            break;
        }
        events.clear();
        drain_window_events(&mut events);

        let now = Instant::now();
        let now_ms = now.saturating_duration_since(start).as_millis() as u64;

        for (hwnd_key, ev) in events.drain(..) {
            match ev {
                WindowEvent::Wake => {
                    if let Some(next) = mailbox.take_latest() {
                        state = next;
                        if card.is_visible() {
                            let _ = card.render(&state, &renderer);
                        }
                        if island.is_visible() {
                            let _ = island.render(&state, &renderer);
                        }
                        if hover.is_visible() {
                            let _ = hover.render(&state, &renderer);
                        }
                        if main_win.is_visible() {
                            let _ = main_win.render(&state, &renderer);
                        }
                        for alert in collector.alerts.drain_all() {
                            let _ = tray.push_alert(
                                &alert.dedup_key,
                                &alert.title,
                                &alert.body,
                                alert.warning,
                            );
                        }
                        let _ = tray.sync(&state, "Token Plan Monitor", false);
                    }
                }
                WindowEvent::ThemeChanged => {
                    let next_dark = !read_system_apps_use_light_theme().unwrap_or(true);
                    if next_dark != state.system_is_dark {
                        let mut updated = (*state).clone();
                        updated.system_is_dark = next_dark;
                        state = Arc::new(updated);
                        let _ = card.render(&state, &renderer);
                        let _ = island.render(&state, &renderer);
                        if hover.is_visible() {
                            let _ = hover.render(&state, &renderer);
                        }
                        if menu.is_visible() {
                            let _ = menu.render(&state, &renderer);
                        }
                        if main_win.is_visible() {
                            let _ = main_win.render(&state, &renderer);
                        }
                    }
                }
                WindowEvent::TaskbarCreated => {
                    let _ = tray.on_taskbar_created(&state, "Token Plan Monitor");
                }
                WindowEvent::DpiChanged { dpi, .. } => {
                    if hwnd_key == card.hwnd_key() {
                        card.on_dpi_changed(dpi, &state, &renderer);
                    } else if hwnd_key == main_win.hwnd_key() {
                        main_win.on_dpi_changed(dpi, &state, &renderer);
                    } else if hwnd_key == island.hwnd_key() {
                        let _ = island.render(&state, &renderer);
                    }
                }
                WindowEvent::Timer { id } if id == ISLAND_PULSE_TIMER_ID => {
                    let _ = island.on_timer_tick(now_ms, &state, &renderer);
                }
                WindowEvent::Timer { id } if id == MAIN_COPY_TIMER_ID => {
                    main_win.on_copy_timer(&state, &renderer);
                }
                WindowEvent::EnterSizeMove if hwnd_key == card.hwnd_key() => {
                    island.set_resizing(true, &state);
                }
                WindowEvent::ExitSizeMove if hwnd_key == main_win.hwnd_key() => {
                    main_win.on_user_resize_exit();
                    let (mw, mh) = main_win.size_dp();
                    persistence.geometry.insert("main".to_string(), [mw, mh]);
                    persistence.mark_dirty(now);
                    pending_save = true;
                }
                WindowEvent::MouseWheel { delta } if hwnd_key == main_win.hwnd_key() => {
                    main_win.on_mouse_wheel(delta, &state, &renderer);
                }
                WindowEvent::ExitSizeMove if hwnd_key == card.hwnd_key() => {
                    island.set_resizing(false, &state);
                    let work = monitor_work_area_for_window(card.window().hwnd());
                    card.clamp_to_work_area(work);
                    let (l, t, r, b) = card.rect();
                    persistence.widget.widget.x = Some(l);
                    persistence.widget.widget.y = Some(t);
                    persistence.widget.widget.width = (r - l).max(320) as u32;
                    persistence.widget.widget.height = (b - t).max(133) as u32;
                    persistence.mark_dirty(now);
                    pending_save = true;
                }
                WindowEvent::TrayCallback { msg } => match msg {
                    WM_RBUTTONUP_MSG => {
                        let pt = cursor_pos();
                        let work = monitor_work_area_for_point(pt.0, pt.1);
                        hover.hide();
                        hover_anchor = None;
                        let _ = menu.show_at(
                            pt,
                            work,
                            &state,
                            card.is_visible(),
                            island.is_visible(),
                            &renderer,
                            true,
                        );
                    }
                    WM_LBUTTONDBLCLK_MSG => {
                        hover.hide();
                        hover_anchor = None;
                        let _ = card.show(&state, &renderer);
                        card.window().focus();
                        persistence.widget.widget.visible = true;
                        persistence.mark_dirty(now);
                        pending_save = true;
                    }
                    WM_LBUTTONUP_MSG => {
                        hover.hide();
                        hover_anchor = None;
                        if card.is_visible() {
                            card.hide();
                            persistence.widget.widget.visible = false;
                        } else {
                            let _ = card.show(&state, &renderer);
                            card.window().focus();
                            persistence.widget.widget.visible = true;
                        }
                        persistence.mark_dirty(now);
                        pending_save = true;
                    }
                    WM_MOUSEMOVE_MSG if !menu.is_visible() => {
                        let pt = cursor_pos();
                        if hover.is_visible() {
                            if let Some(anc) = hover_anchor {
                                if hover.should_auto_dismiss(pt, anc) {
                                    hover.hide();
                                    hover_anchor = None;
                                }
                            }
                        } else {
                            let anc = (pt.0 - 16, pt.1 - 16, pt.0 + 16, pt.1 + 16);
                            let work = monitor_work_area_for_point(pt.0, pt.1);
                            hover_anchor = Some(anc);
                            let _ = hover.show_for_anchor(anc, work, &state, &renderer);
                        }
                    }
                    _ => {}
                },
                WindowEvent::KeyDown { vk } if hwnd_key == main_win.hwnd_key() => {
                    let _ = main_win.on_key_down(vk);
                }
                WindowEvent::EditChanged { id } if hwnd_key == main_win.hwnd_key() => {
                    main_win.on_edit_changed(id);
                }
                WindowEvent::KeyDown { vk } if hwnd_key == menu.hwnd_key() => {
                    if let Some(action) = menu.on_key(vk, &state, &renderer) {
                        if !dispatch_menu_action(
                            action,
                            &mut state,
                            &mut main_win,
                            &mut card,
                            &mut island,
                            &mut persistence,
                            &renderer,
                            &collector,
                            now,
                        ) {
                            post_quit_message(0);
                        }
                        pending_save = true;
                    }
                }
                WindowEvent::MouseMove { x, y } => {
                    if hwnd_key == menu.hwnd_key() {
                        menu.on_mouse_move(x, y, &state, &renderer);
                    } else if hwnd_key == main_win.hwnd_key() {
                        track_mouse_leave(main_win.window().hwnd());
                        main_win.on_mouse_move(x, y, &state, &renderer);
                    } else if hwnd_key == card.hwnd_key() && card.set_hover(x, y) {
                        let _ = card.render(&state, &renderer);
                    } else if hwnd_key == hover.hwnd_key() {
                        if let Some(anc) = hover_anchor {
                            if hover.should_auto_dismiss(cursor_pos(), anc) {
                                hover.hide();
                                hover_anchor = None;
                            }
                        }
                    }
                }
                WindowEvent::MouseLeave if hwnd_key == main_win.hwnd_key() => {
                    main_win.on_mouse_leave(&state, &renderer);
                }
                WindowEvent::MouseLeave if hwnd_key == hover.hwnd_key() => {
                    hover.hide();
                    hover_anchor = None;
                }
                WindowEvent::Activate { active: false } => {
                    if hwnd_key == menu.hwnd_key() {
                        menu.on_deactivate();
                    } else if hwnd_key == hover.hwnd_key() {
                        hover.hide();
                        hover_anchor = None;
                    }
                }
                WindowEvent::LButtonUp { x, y } => {
                    if hwnd_key == menu.hwnd_key() {
                        if let Some(action) = menu.on_click(x, y) {
                            if !dispatch_menu_action(
                                action,
                                &mut state,
                                &mut main_win,
                                &mut card,
                                &mut island,
                                &mut persistence,
                                &renderer,
                                &collector,
                                now,
                            ) {
                                post_quit_message(0);
                            }
                            pending_save = true;
                        }
                    } else if hwnd_key == main_win.hwnd_key() {
                        match main_win.on_click(x, y, &state, &renderer) {
                            MainWindowAction::Hide => main_win.hide(),
                            MainWindowAction::ToggleTheme => {
                                apply_theme(
                                    next_theme(&state.theme_pref),
                                    &mut state,
                                    &mut persistence,
                                    &mut main_win,
                                    &mut card,
                                    &mut island,
                                    &renderer,
                                    now,
                                );
                                pending_save = true;
                            }
                            MainWindowAction::SetTheme(pref) => {
                                apply_theme(
                                    &pref,
                                    &mut state,
                                    &mut persistence,
                                    &mut main_win,
                                    &mut card,
                                    &mut island,
                                    &renderer,
                                    now,
                                );
                                pending_save = true;
                            }
                            MainWindowAction::RefreshNow => {
                                collector.trigger_refresh();
                            }
                            MainWindowAction::ToggleCardStyle => {
                                let mut next = (*state).clone();
                                next.card_style = if next.card_style == CardStyle::Bar {
                                    CardStyle::Ring
                                } else {
                                    CardStyle::Bar
                                };
                                state = Arc::new(next);
                                persistence.appearance.quota_style =
                                    if state.card_style == CardStyle::Ring {
                                        "ring"
                                    } else {
                                        "default"
                                    }
                                    .to_string();
                                persistence.mark_dirty(now);
                                pending_save = true;
                                let _ = card.render(&state, &renderer);
                                let _ = main_win.render(&state, &renderer);
                            }
                            MainWindowAction::ToggleTopmost => {
                                let mut next = (*state).clone();
                                next.top_most = !next.top_most;
                                state = Arc::new(next);
                                card.set_topmost(state.top_most);
                                persistence.widget.widget.topmost = state.top_most;
                                persistence.mark_dirty(now);
                                pending_save = true;
                                let _ = main_win.render(&state, &renderer);
                            }
                            MainWindowAction::HookupMenu(_) => {
                                let _ =
                                    main_win.open_tab(MainTab::Settings, None, &state, &renderer);
                            }
                            MainWindowAction::ExportReady { kind, contents } => {
                                let exp_dir = data_dir_buf.join("exports");
                                let _ = std::fs::create_dir_all(&exp_dir);
                                let _ = std::fs::write(exp_dir.join(kind), contents.as_bytes());
                            }
                            MainWindowAction::None => {}
                        }
                    } else if hwnd_key == island.hwnd_key() {
                        let _ = island.set_expanded(!island.is_expanded(), &state, &renderer);
                    } else if hwnd_key == card.hwnd_key() {
                        match card.hit_test(x, y) {
                            CardHitAction::Close => {
                                card.hide();
                                persistence.widget.widget.visible = false;
                                persistence.mark_dirty(now);
                                pending_save = true;
                            }
                            CardHitAction::ThemeToggle => {
                                apply_theme(
                                    next_theme(&state.theme_pref),
                                    &mut state,
                                    &mut persistence,
                                    &mut main_win,
                                    &mut card,
                                    &mut island,
                                    &renderer,
                                    now,
                                );
                                pending_save = true;
                            }
                            CardHitAction::ModePlans => {
                                let mut next = (*state).clone();
                                next.card_tab_mode = CardTabMode::Plans;
                                state = Arc::new(next);
                                let _ = card.render(&state, &renderer);
                            }
                            CardHitAction::ModeMetered => {
                                let mut next = (*state).clone();
                                next.card_tab_mode = CardTabMode::Metered;
                                state = Arc::new(next);
                                let _ = card.render(&state, &renderer);
                            }
                            CardHitAction::ToggleStyle => {
                                let mut next = (*state).clone();
                                next.card_style = match next.card_style {
                                    CardStyle::Bar => CardStyle::Ring,
                                    CardStyle::Ring => CardStyle::Bar,
                                };
                                state = Arc::new(next);
                                persistence.appearance.quota_style =
                                    if state.card_style == CardStyle::Ring {
                                        "ring"
                                    } else {
                                        "default"
                                    }
                                    .to_string();
                                persistence.mark_dirty(now);
                                pending_save = true;
                                let _ = card.render(&state, &renderer);
                            }
                            CardHitAction::AgentFooter => {
                                if island.is_visible() {
                                    island.hide();
                                } else {
                                    let _ = island.show(&state, &renderer);
                                }
                            }
                            CardHitAction::None => {}
                        }
                    }
                }
                WindowEvent::RButtonUp { .. } if hwnd_key == card.hwnd_key() => {
                    let pt = cursor_pos();
                    let work = monitor_work_area_for_point(pt.0, pt.1);
                    let _ = menu.show_at(
                        pt,
                        work,
                        &state,
                        card.is_visible(),
                        island.is_visible(),
                        &renderer,
                        true,
                    );
                }
                WindowEvent::Close if hwnd_key == main_win.hwnd_key() => {
                    main_win.hide();
                }
                WindowEvent::Close => post_quit_message(0),
                _ => {}
            }
        }

        if pending_save && persistence.flush_if_due(now).unwrap_or(false) {
            pending_save = false;
        }
    }

    collector.stop_and_join();
    let (mw, mh) = main_win.size_dp();
    persistence.geometry.insert("main".to_string(), [mw, mh]);
    let _ = persistence.save_all();
    main_win.hide();
    menu.hide();
    hover.hide();
    island.hide();
    card.hide();
    tray.remove();
    single.release();
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::win32_sys::events::drain_window_events;
    use crate::win32_sys::tray_sys::post_wake;
    use crate::win32_sys::window::{Win32Window, WindowSpec};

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
