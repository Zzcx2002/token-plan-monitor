#![forbid(unsafe_code)]

//! Live resident runtime coordinator (`SingleInstance`, zero-polling wakeups, tray/card/island/menu).

use std::path::Path;
use std::sync::Arc;
use std::time::Instant;

use tpm_core::instance::SingleInstance;

use crate::app_dispatch::{
    dispatch_menu_action, handle_card_click, handle_island_click, sync_island_visibility,
};
use crate::app_drag::{begin_drag, finish_drag, handle_drag_move, DragTarget, WindowDrag};
use crate::collector::BackgroundCollector;
use crate::main_window::settings::async_ops::{spawn_agent_probe_async, SettingsAsyncMailbox};
use crate::main_window::{MAIN_COPY_TIMER_ID, MAIN_SHAKE_TIMER_ID, MAIN_TOAST_TIMER_ID};
use crate::state::{AppPersistence, SharedStateHandle, ViewState};
use crate::state_load::load_live_view_state;
use crate::state_m3::MainTab;
use crate::surfaces::card::{CardHitAction, CARD_SPINNER_TIMER_ID};
use crate::surfaces::hover_preview::{
    HoverPreviewSurface, HOVER_POLL_TIMER_ID, HOVER_SHOW_TIMER_ID,
};
use crate::surfaces::island::{
    ISLAND_COLLAPSE_TIMER_ID, ISLAND_EXPAND_TIMER_ID, ISLAND_PULSE_TIMER_ID,
};
use crate::surfaces::island_menu::{handle_island_menu_event, IslandMenuSurface};
use crate::surfaces::menu::{FluentMenuSurface, MenuAlign};
use crate::surfaces::tray::{format_tray_tooltip, TraySurface};
use crate::surfaces::SharedRenderer;
use crate::win32_sys::dwm::client_area_animations_enabled;
use crate::win32_sys::events::{drain_window_events, WindowEvent};
use crate::win32_sys::tray_sys::{
    cursor_pos, read_system_apps_use_light_theme, set_system_cursor, track_mouse_leave,
    tray_anchor_rect, wait_for_messages_or_events, WaitEventsOutcome,
};
use crate::win32_sys::window::{post_quit_message, pump_messages};

const WM_MOUSEMOVE_MSG: u32 = 0x0200;
const WM_LBUTTONUP_MSG: u32 = 0x0202;
const WM_LBUTTONDBLCLK_MSG: u32 = 0x0203;
const WM_RBUTTONUP_MSG: u32 = 0x0205;
const TRAY_UID: u32 = 1;
const TRAY_CLICK_TIMER_ID: usize = 0x603;
const TRAY_CLICK_DELAY_MS: u32 = 280;
const PERSIST_WAIT_INFINITE: u32 = u32::MAX;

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
    let (mut menu, mut island_menu, mut hover, mut tray) = (
        FluentMenuSurface::new(state.effective_is_dark())?,
        IslandMenuSurface::new(),
        HoverPreviewSurface::new(state.effective_is_dark())?,
        TraySurface::new(card.window(), TRAY_UID),
    );
    let mut hover_anchor: Option<(i32, i32, i32, i32)> = None;
    let (mut tray_click_armed, mut suppress_next_tray_lbuttonup) = (false, false);
    let mut drag: Option<WindowDrag> = None;

    if persistence.widget.widget.visible {
        card.show(&state, &renderer)?;
    }
    sync_island_visibility(&mut island, &state, &renderer);
    let _ = tray.sync(&state, &format_tray_tooltip(&state), true);

    let (mut events, mut pending_save, start) = (Vec::with_capacity(64), false, Instant::now());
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
        let wait_ms = if pending_save {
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
        let now = Instant::now();
        let now_ms = now.saturating_duration_since(start).as_millis() as u64;

        for (hwnd_key, ev) in events.drain(..) {
            if handle_island_menu_event(
                &mut island_menu,
                hwnd_key,
                &ev,
                &mut island,
                &mut state,
                &mut main_win,
                &data_dir_buf,
                &renderer,
            ) {
                continue;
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
                        &collector.alerts,
                        &settings_mailbox,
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
                WindowEvent::PowerResume => {
                    collector.trigger_refresh();
                }
                WindowEvent::TaskbarCreated => {
                    let _ = tray.on_taskbar_created(&state, &format_tray_tooltip(&state));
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
                }
                WindowEvent::MotionSettingChanged => {
                    crate::app_drag::handle_motion_setting_changed(
                        &mut card,
                        &mut island,
                        &mut main_win,
                        &state,
                    );
                }
                WindowEvent::Timer { id } if id == CARD_SPINNER_TIMER_ID => {
                    card.on_spinner_tick(&state, &renderer)
                }
                WindowEvent::Timer { id } if id == ISLAND_PULSE_TIMER_ID => {
                    let _ = island.on_timer_tick(now_ms, &state, &renderer);
                }
                WindowEvent::Timer { id } if id == ISLAND_EXPAND_TIMER_ID => {
                    island.on_expand_timer(&state, &renderer);
                }
                WindowEvent::Timer { id } if id == ISLAND_COLLAPSE_TIMER_ID => {
                    island.on_collapse_timer(&state, &renderer);
                }
                WindowEvent::Timer { id } if id == HOVER_SHOW_TIMER_ID => {
                    crate::app_dispatch::handle_hover_show_timer(
                        &mut hover,
                        &mut hover_anchor,
                        menu.is_visible(),
                        &state,
                        &renderer,
                    );
                }
                WindowEvent::Timer { id } if id == TRAY_CLICK_TIMER_ID => {
                    card.window().kill_timer(TRAY_CLICK_TIMER_ID);
                    tray_click_armed = false;
                    crate::app_dispatch::handle_tray_click_timer(
                        &mut card,
                        &mut hover,
                        &mut hover_anchor,
                        &mut persistence,
                        &state,
                        &renderer,
                        now,
                    );
                    pending_save = true;
                }
                WindowEvent::Timer { id } if id == HOVER_POLL_TIMER_ID => {
                    if let Some(anc) = hover_anchor {
                        if hover.should_auto_dismiss(cursor_pos(), anc) {
                            hover.hide();
                            hover_anchor = None;
                        }
                    } else {
                        hover.hide();
                    }
                }
                WindowEvent::Timer { id } if id == MAIN_COPY_TIMER_ID => {
                    main_win.on_copy_timer(&state, &renderer);
                }
                WindowEvent::Timer { id } if id == MAIN_TOAST_TIMER_ID => {
                    main_win.on_toast_timer(&state, &renderer);
                }
                WindowEvent::Timer { id } if id == MAIN_SHAKE_TIMER_ID => {
                    main_win.on_shake_timer(&state, &renderer);
                }
                WindowEvent::EnterSizeMove if hwnd_key == card.hwnd_key() => {
                    hover.hide();
                    hover_anchor = None;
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
                WindowEvent::MouseWheel { delta } if hwnd_key == card.hwnd_key() => {
                    crate::app_drag::cycle_card_plan(delta, &mut state, &mut card, &renderer);
                }
                WindowEvent::Size { width, height } if hwnd_key == main_win.hwnd_key() => {
                    main_win.on_size(width, height, &state, &renderer);
                }
                WindowEvent::Size { width, height } if hwnd_key == card.hwnd_key() => {
                    card.on_size(width, height, &state, &renderer);
                }
                WindowEvent::ExitSizeMove if hwnd_key == card.hwnd_key() => {
                    crate::app_drag::handle_card_exit_size_move(
                        &mut card,
                        &mut island,
                        &mut persistence,
                        &state,
                        &renderer,
                        now,
                    );
                    pending_save = true;
                }
                WindowEvent::TrayCallback { msg } => match msg {
                    WM_RBUTTONUP_MSG | 0x007B => {
                        hover.cancel_show_delay();
                        hover.hide();
                        hover_anchor = None;
                        let rc = tray_anchor_rect(card.window().hwnd(), TRAY_UID);
                        crate::app_drag::show_context_menu_at_rect(
                            &mut menu,
                            rc,
                            MenuAlign::RightAbove,
                            &state,
                            card.is_visible(),
                            island.is_visible(),
                            &renderer,
                        );
                    }
                    WM_LBUTTONDBLCLK_MSG => {
                        crate::app_drag::handle_tray_dblclk(
                            &mut tray_click_armed,
                            &mut suppress_next_tray_lbuttonup,
                            TRAY_CLICK_TIMER_ID,
                            &card,
                            &mut hover,
                            &mut hover_anchor,
                            &mut main_win,
                            &state,
                            &renderer,
                        );
                    }
                    WM_LBUTTONUP_MSG => {
                        crate::app_drag::handle_tray_lbuttonup(
                            &mut tray_click_armed,
                            &mut suppress_next_tray_lbuttonup,
                            TRAY_CLICK_TIMER_ID,
                            TRAY_CLICK_DELAY_MS,
                            &card,
                            &mut hover,
                            &mut hover_anchor,
                        );
                    }
                    WM_MOUSEMOVE_MSG if !menu.is_visible() => {
                        let pt = cursor_pos();
                        hover_anchor = Some((pt.0 - 16, pt.1 - 16, pt.0 + 16, pt.1 + 16));
                        if !hover.is_visible() {
                            hover.arm_show_delay();
                        }
                    }
                    _ => {}
                },
                WindowEvent::KeyDown { vk } if hwnd_key == card.hwnd_key() && vk == 0x1B => {
                    crate::app_drag::hide_card_and_hover(
                        &mut card,
                        &mut hover,
                        &mut hover_anchor,
                        &mut persistence,
                        now,
                    );
                    pending_save = true;
                }
                WindowEvent::KeyDown { vk } if hwnd_key == main_win.hwnd_key() => {
                    if main_win.on_key_down(vk) {
                        if main_win.take_hotkey_refresh() {
                            collector.trigger_refresh();
                        }
                        if let Some(tab) = main_win.take_hotkey_tab() {
                            let _ = main_win.switch_tab(tab, &state, &renderer);
                        } else {
                            let _ = main_win.render(&state, &renderer);
                        }
                    }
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
                            &mut hover,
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
                WindowEvent::LButtonDown { x, y } => {
                    if hwnd_key == card.hwnd_key() {
                        if card.hit_test(x, y) == CardHitAction::None {
                            let (l, t, _, _) = card.rect();
                            drag = Some(begin_drag(DragTarget::Card, card.window().hwnd(), (l, t)));
                        }
                    } else if hwnd_key == island.hwnd_key() {
                        drag = Some(begin_drag(
                            DragTarget::Island,
                            island.window().hwnd(),
                            island.pos(),
                        ));
                    } else if hwnd_key == main_win.hwnd_key() {
                        if main_win.is_titlebar_drag_zone(x, y) {
                            let (l, t, _, _) = main_win.rect();
                            drag = Some(begin_drag(
                                DragTarget::Main,
                                main_win.window().hwnd(),
                                (l, t),
                            ));
                        } else {
                            main_win.on_mouse_down(x, y, &state, &renderer);
                        }
                    }
                }
                WindowEvent::MouseMove { x, y } => {
                    if let Some(d) = drag.as_mut() {
                        if handle_drag_move(d, &card, &main_win, &mut island) {
                            continue;
                        }
                    }
                    if hwnd_key == menu.hwnd_key() {
                        menu.on_mouse_move(x, y, &state, &renderer);
                    } else if hwnd_key == main_win.hwnd_key() {
                        track_mouse_leave(main_win.window().hwnd());
                        main_win.on_mouse_move(x, y, &state, &renderer);
                    } else if hwnd_key == card.hwnd_key() {
                        track_mouse_leave(card.window().hwnd());
                        if let Some(idc) = card.resize_cursor_at(x, y) {
                            set_system_cursor(idc);
                        }
                        if card.set_hover(x, y) {
                            let _ = card.render(&state, &renderer);
                        }
                    } else if hwnd_key == island.hwnd_key() {
                        track_mouse_leave(island.window().hwnd());
                        island.on_hover_enter();
                    }
                }
                WindowEvent::MouseLeave if hwnd_key == main_win.hwnd_key() => {
                    main_win.on_mouse_leave(&state, &renderer);
                }
                WindowEvent::MouseLeave if hwnd_key == card.hwnd_key() => {
                    hover.cancel_show_delay();
                    if card.clear_hover() {
                        let _ = card.render(&state, &renderer);
                    }
                }
                WindowEvent::MouseLeave if hwnd_key == island.hwnd_key() => {
                    island.on_hover_leave();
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
                    if let Some(d) = drag.take() {
                        let (consumed, dirty) =
                            finish_drag(d, &card, &island, &mut persistence, &data_dir_buf, now);
                        if dirty {
                            pending_save = true;
                        }
                        if consumed {
                            continue;
                        }
                    }
                    if hwnd_key == menu.hwnd_key() {
                        if let Some(action) = menu.on_click(x, y) {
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
                                now,
                            ) {
                                post_quit_message(0);
                            }
                            pending_save = true;
                        }
                    } else if hwnd_key == main_win.hwnd_key() {
                        let act = main_win.on_click(x, y, &state, &renderer);
                        let dirty = crate::app_dispatch::handle_main_window_action(
                            act,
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
                        if dirty {
                            pending_save = true;
                        }
                        if main_win.is_visible()
                            && main_win.active_tab == MainTab::Settings
                            && main_win.settings.active_subtab == 3
                        {
                            if let Some(gen) = main_win.ensure_agent_probe_fresh() {
                                spawn_agent_probe_async(
                                    gen,
                                    wake_hwnd_key,
                                    Arc::clone(&settings_mailbox),
                                );
                            }
                        }
                    } else if hwnd_key == island.hwnd_key() {
                        handle_island_click(
                            island.hit_test_click(x, y),
                            &mut island,
                            &mut main_win,
                            &state,
                            &renderer,
                        );
                    } else if hwnd_key == card.hwnd_key() {
                        let hit = card.hit_test(x, y);
                        if handle_card_click(
                            hit,
                            &mut state,
                            &mut main_win,
                            &mut card,
                            &mut island,
                            &mut hover,
                            &mut persistence,
                            &renderer,
                            &collector,
                            now,
                        ) {
                            pending_save = true;
                        }
                    }
                }
                WindowEvent::RButtonUp { .. } if hwnd_key == island.hwnd_key() => {
                    let _ = island_menu.show_at(cursor_pos(), &island, &state, &renderer);
                }
                WindowEvent::RButtonUp { .. } if hwnd_key == card.hwnd_key() => {
                    crate::app_dispatch::show_context_menu_at(
                        &mut menu,
                        cursor_pos(),
                        MenuAlign::LeftBelow,
                        &state,
                        card.is_visible(),
                        island.is_visible(),
                        &renderer,
                    );
                }
                WindowEvent::CaptureChanged => {
                    if drag.as_ref().is_some_and(|d| d.hwnd_key == hwnd_key) {
                        drag = None;
                    }
                }
                WindowEvent::Close if hwnd_key == main_win.hwnd_key() => main_win.hide(),
                WindowEvent::Close if hwnd_key == menu.hwnd_key() => menu.hide(),
                WindowEvent::Close if hwnd_key == hover.hwnd_key() => hover.hide(),
                WindowEvent::Close if hwnd_key == card.hwnd_key() => {
                    crate::app_drag::hide_card_and_hover(
                        &mut card,
                        &mut hover,
                        &mut hover_anchor,
                        &mut persistence,
                        now,
                    );
                    pending_save = true;
                }
                WindowEvent::Close if hwnd_key == island.hwnd_key() => {
                    island.set_manually_hidden(true);
                    island.hide();
                }
                _ => {}
            }
        }
        if pending_save && persistence.flush_if_due(now).unwrap_or(false) {
            pending_save = false;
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
        &mut persistence,
        &mut single,
    );
    Ok(())
}
