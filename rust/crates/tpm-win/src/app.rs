#![forbid(unsafe_code)]

//! Live resident runtime coordinator (`SingleInstance`, zero-polling wakeups, tray/card/island/menu).

use std::path::Path;
use std::sync::Arc;
use std::time::Instant;

use tpm_core::instance::SingleInstance;

use crate::app_dispatch::{dispatch_menu_action, sync_island_visibility};
use crate::app_drag::WindowDrag;
use crate::app_runtime_ops::{
    cycle_card_plan, handle_main_key_down, handle_motion_setting_changed, handle_timer_event,
};
use crate::collector::BackgroundCollector;
use crate::main_window::settings::async_ops::SettingsAsyncMailbox;
use crate::state::{AppPersistence, SharedStateHandle, ViewState};
use crate::state_load::load_live_view_state;
use crate::state_m3::MainTab;
use crate::surfaces::hover_preview::HoverPreviewSurface;
use crate::surfaces::island_menu::{
    handle_island_menu_event, sync_island_ui_state_to_persistence, IslandMenuSurface,
};
use crate::surfaces::SharedRenderer;
use crate::tray_ctrl::{is_tray_disabled, TrayController};
use crate::win32_sys::dwm::client_area_animations_enabled;
use crate::win32_sys::dynload_ui::SessionNotificationGuard;
use crate::win32_sys::events::{drain_window_events, WindowEvent};
use crate::win32_sys::tray_sys::{
    read_system_apps_use_light_theme, wait_for_messages_or_events, WaitEventsOutcome,
};
use crate::win32_sys::window::{post_quit_message, pump_messages, Win32Window};

const TRAY_CLICK_TIMER_ID: usize = 0x603;
const TRAY_CLICK_DELAY_MS: u32 = 280;
const PERSIST_WAIT_INFINITE: u32 = u32::MAX;

pub fn run_resident_app(data_dir: &Path, cli_no_tray: bool) -> Result<(), String> {
    let mut single = SingleInstance::for_data_dir(data_dir)
        .map_err(|e| format!("single-instance init failed: {e}"))?;
    let acquired = single
        .acquire()
        .map_err(|e| format!("single-instance acquire failed: {e}"))?;
    if !acquired {
        let _ = single.signal_existing();
        return Ok(());
    }
    crate::logging::log_info(
        "startup",
        &format!(
            "startup version={} pid={}",
            env!("CARGO_PKG_VERSION"),
            std::process::id()
        ),
    );

    let system_is_dark = !read_system_apps_use_light_theme().unwrap_or(true);
    let reduce_motion = !client_area_animations_enabled();
    let mut persistence = AppPersistence::load(data_dir);
    let (renderer, mailbox, settings_mailbox) = (
        SharedRenderer::new(),
        Arc::new(SharedStateHandle::new()),
        Arc::new(SettingsAsyncMailbox::default()),
    );
    let mut state: Arc<ViewState> = load_live_view_state(data_dir, system_is_dark);

    let (mut card, mut main_win, mut island) =
        crate::app_drag::init_resident_surfaces(data_dir, &persistence, &state, reduce_motion)?;
    let tray_owner = Win32Window::create_tray_owner()?;
    let _wts_guard = SessionNotificationGuard::register(tray_owner.hwnd());
    let (mut menu, mut island_menu, mut hover, mut tray) = (
        crate::surfaces::menu::FluentMenuSurface::new(state.effective_is_dark())?,
        IslandMenuSurface::new(),
        HoverPreviewSurface::new(state.effective_is_dark())?,
        TrayController::new(&tray_owner, is_tray_disabled(cli_no_tray)),
    );
    menu.set_reduce_motion(reduce_motion);
    island_menu.set_reduce_motion(reduce_motion);
    hover.set_reduce_motion(reduce_motion);
    let mut hover_anchor: Option<(i32, i32, i32, i32)> = None;
    let (mut tray_click_armed, mut suppress_tray_click_until, mut last_tray_rclick) =
        (false, None::<Instant>, None::<Instant>);
    let mut drag: Option<WindowDrag> = None;

    if persistence.widget.widget.visible {
        if let Err(err) = card.show(&state, &renderer) {
            crate::logging::log_warn("card", &format!("startup card.show failed: {err}"));
        }
    }
    main_win.settings.default_show_card = card.is_visible();
    crate::tray_ctrl::log_card_startup(&card, &state);
    sync_island_visibility(&mut island, &state, &renderer);
    tray.sync_or_retry(&tray_owner, &state, true);

    let (mut events, start) = (Vec::with_capacity(64), Instant::now());
    let (raise_handle, quit_handle, wake_hwnd_key) = (
        single.raise_event_raw_handle(),
        single.quit_event_raw_handle(),
        card.window().hwnd_key(),
    );
    let data_dir_buf = data_dir.to_path_buf();
    let mut collector = BackgroundCollector::start(
        data_dir_buf.clone(),
        wake_hwnd_key,
        Arc::clone(&mailbox),
        system_is_dark,
    );

    loop {
        let wait_ms = if persistence.is_dirty() {
            260
        } else {
            PERSIST_WAIT_INFINITE
        };
        match wait_for_messages_or_events(raise_handle, quit_handle, wait_ms) {
            WaitEventsOutcome::RaiseSignaled => {
                let _ = main_win.open_tab(MainTab::Overview, None, &state, &renderer);
            }
            WaitEventsOutcome::QuitSignaled => {
                post_quit_message(0);
                break;
            }
            WaitEventsOutcome::MessagesReady | WaitEventsOutcome::Timeout => {}
            WaitEventsOutcome::Failed => break,
        }
        if pump_messages() {
            break;
        }
        events.clear();
        drain_window_events(&mut events);
        crate::app_events::coalesce_events(&mut events);
        let now = Instant::now();
        let now_ms = now.saturating_duration_since(start).as_millis() as u64;
        let main_hwnd_key = main_win.hwnd_key();
        let card_hwnd_key = card.hwnd_key();

        crate::app_events::dispatch_with_wheel_barriers(
            events.drain(..),
            main_hwnd_key,
            card_hwnd_key,
            |hwnd_key, ev| {
                if handle_island_menu_event(
                    &mut island_menu,
                    hwnd_key,
                    &ev,
                    &mut island,
                    &mut state,
                    &mut main_win,
                    &mut persistence,
                    &collector,
                    &data_dir_buf,
                    &renderer,
                    now,
                ) {
                    return;
                }
                match ev {
                    WindowEvent::Wake => {
                        crate::app_drag::handle_wake_event(
                            &mailbox,
                            &mut state,
                            &mut card,
                            &mut island,
                            &mut hover,
                            &mut main_win,
                            &mut tray,
                            &tray_owner,
                            &collector.alerts,
                            &settings_mailbox,
                            persistence.is_dirty(),
                            now_ms,
                            &renderer,
                        );
                    }
                    WindowEvent::ThemeChanged => {
                        crate::app_drag::handle_theme_changed(
                            &mut state,
                            &mut card,
                            &mut island,
                            &mut hover,
                            &mut menu,
                            &mut main_win,
                            &renderer,
                        );
                    }
                    WindowEvent::PowerResume | WindowEvent::SessionUnlock => {
                        crate::tray_ctrl::handle_display_change(
                            &mut card,
                            &mut main_win,
                            &mut island,
                            &state,
                            &renderer,
                        );
                        collector.trigger_refresh();
                    }
                    WindowEvent::TaskbarCreated => {
                        tray.on_taskbar_created(&tray_owner, &state);
                        island.ensure_topmost_if_visible();
                        if card.is_visible() && state.top_most {
                            card.set_topmost(true);
                        }
                    }
                    WindowEvent::DisplayChanged => {
                        crate::tray_ctrl::handle_display_change(
                            &mut card,
                            &mut main_win,
                            &mut island,
                            &state,
                            &renderer,
                        );
                        tray.sync_or_retry(&tray_owner, &state, false);
                    }
                    WindowEvent::Timer { id } => {
                        handle_timer_event(
                            id,
                            hwnd_key,
                            now_ms,
                            now,
                            &tray_owner,
                            &mut tray_click_armed,
                            TRAY_CLICK_TIMER_ID,
                            &mut hover_anchor,
                            &state,
                            &mut card,
                            &mut island,
                            &mut hover,
                            &mut menu,
                            &mut main_win,
                            &mut persistence,
                            &mut tray,
                            &renderer,
                        );
                    }
                    WindowEvent::MotionSettingChanged => {
                        handle_motion_setting_changed(
                            &mut card,
                            &mut island,
                            &mut hover,
                            &mut menu,
                            &mut island_menu,
                            &mut main_win,
                            &state,
                        );
                    }
                    WindowEvent::DpiChanged { dpi, .. } => {
                        crate::app_drag::handle_dpi_changed(
                            hwnd_key,
                            dpi,
                            &state,
                            &mut card,
                            &mut main_win,
                            &mut island,
                            &mut hover,
                            &mut menu,
                            &renderer,
                        );
                        tray.sync_or_retry(&tray_owner, &state, false);
                    }
                    WindowEvent::EnterSizeMove if hwnd_key == main_win.hwnd_key() => {
                        main_win.on_enter_size_move();
                    }
                    WindowEvent::EnterSizeMove if hwnd_key == card.hwnd_key() => {
                        card.on_enter_size_move();
                        hover.hide_and_restore_island(&island);
                        hover_anchor = None;
                        island.set_resizing(true, &state);
                    }
                    WindowEvent::ExitSizeMove if hwnd_key == main_win.hwnd_key() => {
                        main_win.on_user_resize_exit(&state);
                        let (mw, mh) = main_win.size_dp();
                        persistence.geometry.insert("main".to_string(), [mw, mh]);
                        persistence.mark_dirty(now);
                    }
                    WindowEvent::MouseWheel { delta } if hwnd_key == main_win.hwnd_key() => {
                        main_win.on_mouse_wheel(delta, &state, &renderer);
                    }
                    WindowEvent::MouseWheel { delta }
                        if hwnd_key == card.hwnd_key() && card.can_cycle_plan() =>
                    {
                        cycle_card_plan(delta, &mut state, &mut card, &renderer);
                    }
                    WindowEvent::Size { width, height } if hwnd_key == main_win.hwnd_key() => {
                        main_win.on_size(width, height, &state, &renderer);
                    }
                    WindowEvent::Size { width, height } if hwnd_key == card.hwnd_key() => {
                        card.on_size(width, height, &state, &renderer);
                    }
                    WindowEvent::ExitSizeMove if hwnd_key == card.hwnd_key() => {
                        card.on_exit_size_move();
                        crate::app_drag::handle_card_exit_size_move(
                            &mut card,
                            &mut island,
                            &mut persistence,
                            &state,
                            &renderer,
                            now,
                        );
                    }
                    WindowEvent::TrayCallback { msg } => {
                        crate::tray_ctrl::handle_tray_callback(
                            msg,
                            &tray_owner,
                            &mut tray_click_armed,
                            &mut suppress_tray_click_until,
                            &mut last_tray_rclick,
                            TRAY_CLICK_TIMER_ID,
                            TRAY_CLICK_DELAY_MS,
                            &mut menu,
                            &mut island_menu,
                            &mut hover,
                            &mut hover_anchor,
                            &mut main_win,
                            &card,
                            &island,
                            &state,
                            &renderer,
                        );
                    }
                    WindowEvent::KeyDown { vk } if hwnd_key == card.hwnd_key() && vk == 0x1B => {
                        crate::app_drag::hide_card_and_hover(
                            &mut card,
                            &mut main_win,
                            &mut hover,
                            &mut hover_anchor,
                            &mut persistence,
                            &state,
                            &renderer,
                            now,
                        );
                    }
                    WindowEvent::KeyDown { vk } if hwnd_key == main_win.hwnd_key() => {
                        if handle_main_key_down(
                            vk,
                            &mut state,
                            &mut card,
                            &mut main_win,
                            &collector,
                            &settings_mailbox,
                            wake_hwnd_key,
                            &renderer,
                        ) {
                            let _ = crate::app_dispatch::handle_main_window_action(
                                crate::main_window::MainWindowAction::ToggleTheme,
                                &mut state,
                                &mut main_win,
                                &mut card,
                                &mut island,
                                &mut hover,
                                &mut persistence,
                                &renderer,
                                &collector,
                                &settings_mailbox,
                                wake_hwnd_key,
                                &data_dir_buf,
                                now,
                            );
                        }
                    }
                    WindowEvent::EditChanged { id } if hwnd_key == main_win.hwnd_key() => {
                        main_win.on_edit_changed(id);
                    }
                    WindowEvent::EditBlur { id } if hwnd_key == main_win.hwnd_key() => {
                        if main_win.settings.on_edit_blur(id) {
                            let _ = main_win.render(&state, &renderer);
                        }
                    }
                    WindowEvent::KeyDown { vk } if hwnd_key == menu.hwnd_key() => {
                        if let Some(action) = menu.on_key(vk, &state, &renderer) {
                            if !dispatch_menu_action(
                                action,
                                &mut state,
                                &mut main_win,
                                &mut card,
                                &mut island,
                                &mut hover,
                                &mut persistence,
                                &renderer,
                                &collector,
                                &settings_mailbox,
                                wake_hwnd_key,
                                now,
                            ) {
                                post_quit_message(0);
                            }
                        }
                        if !menu.is_visible() {
                            island.ensure_topmost_if_visible();
                        }
                    }
                    WindowEvent::LButtonDown { x, y } => {
                        crate::app_events::handle_lbutton_down(
                            hwnd_key,
                            x,
                            y,
                            &mut drag,
                            &mut menu,
                            &mut main_win,
                            &mut card,
                            &mut island,
                            &state,
                            &renderer,
                        );
                    }
                    WindowEvent::LButtonDblClk { x, y } if hwnd_key == main_win.hwnd_key() => {
                        let _ = main_win.on_titlebar_dblclk(x, y, &state, &renderer);
                    }
                    WindowEvent::LButtonDblClk { .. } if hwnd_key == card.hwnd_key() => {
                        drag = None;
                        if card.cancel_press() {
                            let _ = card.render(&state, &renderer);
                        }
                        main_win.overview.overview_mode = 0;
                        let _ = main_win.open_tab(MainTab::Overview, None, &state, &renderer);
                    }
                    WindowEvent::ContextMenu { x, y } if hwnd_key == card.hwnd_key() => {
                        let pt = if x == -1 && y == -1 {
                            let (l, t, r, b) = card.rect();
                            ((l + r) / 2, (t + b) / 2)
                        } else {
                            (x, y)
                        };
                        crate::app_events::open_card_context_menu(
                            pt,
                            &mut island_menu,
                            &mut menu,
                            &mut hover,
                            &mut hover_anchor,
                            &island,
                            &card,
                            &state,
                            &renderer,
                        );
                    }
                    WindowEvent::MouseMove { x, y } => {
                        crate::app_events::handle_mouse_move(
                            hwnd_key,
                            x,
                            y,
                            &mut drag,
                            &mut menu,
                            &mut hover,
                            &mut main_win,
                            &mut card,
                            &mut island,
                            &state,
                            &renderer,
                        );
                    }
                    WindowEvent::MouseLeave if hwnd_key == main_win.hwnd_key() => {
                        main_win.on_mouse_leave(&state, &renderer);
                    }
                    WindowEvent::MouseLeave if hwnd_key == card.hwnd_key() => {
                        hover.cancel_show_delay();
                        if card.clear_hover() | card.cancel_press() {
                            let _ = card.render(&state, &renderer);
                        }
                    }
                    WindowEvent::MouseLeave if hwnd_key == island.hwnd_key() => {
                        island.on_hover_leave();
                        if !island.is_dragging() {
                            island.clear_press(&state, &renderer);
                        }
                    }
                    WindowEvent::MouseLeave if hwnd_key == menu.hwnd_key() => {
                        menu.on_mouse_leave(&state, &renderer);
                    }
                    WindowEvent::MouseLeave if hwnd_key == hover.hwnd_key() => {
                        hover.fade_out();
                    }
                    WindowEvent::Activate { active: false } => {
                        if hwnd_key == menu.hwnd_key() {
                            menu.on_deactivate();
                            island.ensure_topmost_if_visible();
                        } else if hwnd_key == hover.hwnd_key() {
                            hover.hide_and_restore_island(&island);
                            hover_anchor = None;
                        }
                    }
                    WindowEvent::KillFocus => {
                        if hwnd_key == menu.hwnd_key() {
                            menu.on_kill_focus();
                            island.ensure_topmost_if_visible();
                        } else if hwnd_key == hover.hwnd_key() {
                            hover.hide_and_restore_island(&island);
                            hover_anchor = None;
                        }
                    }
                    WindowEvent::LButtonUp { x, y } => {
                        crate::app_events::handle_lbutton_up(
                            hwnd_key,
                            x,
                            y,
                            &mut drag,
                            &mut hover_anchor,
                            &mut state,
                            &mut main_win,
                            &mut card,
                            &mut island,
                            &mut menu,
                            &mut hover,
                            &mut persistence,
                            &renderer,
                            &collector,
                            &settings_mailbox,
                            wake_hwnd_key,
                            &data_dir_buf,
                            now,
                        );
                    }
                    WindowEvent::RButtonUp { .. } => {
                        crate::app_events::handle_rbutton_up(
                            hwnd_key,
                            &mut island_menu,
                            &mut menu,
                            &mut hover,
                            &mut hover_anchor,
                            &island,
                            &card,
                            &state,
                            &renderer,
                        );
                    }
                    WindowEvent::CaptureChanged => {
                        if drag.as_ref().is_some_and(|d| d.hwnd_key == hwnd_key) {
                            drag = None;
                        }
                        if hwnd_key == island.hwnd_key() && island.on_drag_cancel() {
                            let _ = island.render(&state, &renderer);
                        }
                        if hwnd_key == card.hwnd_key() && card.cancel_press() {
                            let _ = card.render(&state, &renderer);
                        }
                    }
                    WindowEvent::Close if hwnd_key == main_win.hwnd_key() => main_win.hide(),
                    WindowEvent::Close if hwnd_key == menu.hwnd_key() => {
                        menu.hide();
                        island.ensure_topmost_if_visible();
                    }
                    WindowEvent::Close if hwnd_key == hover.hwnd_key() => {
                        hover.hide_and_restore_island(&island);
                        hover_anchor = None;
                    }
                    WindowEvent::Close if hwnd_key == card.hwnd_key() => {
                        crate::app_drag::hide_card_and_hover(
                            &mut card,
                            &mut main_win,
                            &mut hover,
                            &mut hover_anchor,
                            &mut persistence,
                            &state,
                            &renderer,
                            now,
                        );
                    }
                    WindowEvent::Close if hwnd_key == island.hwnd_key() => {}
                    _ => {}
                }
            },
        );
        if let Some((pinned, expanded)) = island.take_ui_state_dirty() {
            sync_island_ui_state_to_persistence(&mut persistence, pinned, expanded, now);
        }
        if let Some(collapsed) = main_win.take_sidebar_collapsed_dirty() {
            crate::app_drag::sync_main_sidebar_to_persistence(&mut persistence, collapsed, now);
        }
        if persistence.is_dirty() {
            let _ = persistence.flush_if_due(now);
        }
    }
    crate::app_drag::shutdown_resident(
        &mut collector,
        &mut main_win,
        &mut menu,
        &mut hover,
        &mut island,
        &mut card,
        &mut tray,
        &tray_owner,
        &mut persistence,
        &mut single,
    );
    Ok(())
}
