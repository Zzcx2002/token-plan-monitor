#![forbid(unsafe_code)]

//! Live resident runtime coordinator (`SingleInstance`, zero-polling `MsgWaitForMultipleObjectsEx`,
//! dynamic tray tooltip & click/dblclk disambiguation, 350ms hover preview + 150ms auto-dismiss poll,
//! desktop card hover/leave/wheel/Esc/resize cursors, dynamic Agent Island visibility & morph timers).

use std::path::Path;
use std::sync::Arc;
use std::time::Instant;

use tpm_core::instance::SingleInstance;

use crate::app_dispatch::{
    dispatch_menu_action, handle_card_click, handle_island_click, sync_island_visibility,
};
use crate::app_drag::{
    begin_drag, finish_drag, handle_drag_move, load_island_pos, DragTarget, WindowDrag,
};
use crate::collector::BackgroundCollector;
use crate::main_window::settings::async_ops::{spawn_agent_probe_async, SettingsAsyncMailbox};
use crate::main_window::{MainWindowSurface, MAIN_COPY_TIMER_ID, MAIN_SHAKE_TIMER_ID};
use crate::state::{AppPersistence, SharedStateHandle, ViewState};
use crate::state_load::load_live_view_state;
use crate::state_m3::MainTab;
use crate::surfaces::card::{CardHitAction, DesktopCardSurface};
use crate::surfaces::hover_preview::{
    HoverPreviewSurface, HOVER_POLL_TIMER_ID, HOVER_SHOW_TIMER_ID,
};
use crate::surfaces::island::{
    IslandSurface, ISLAND_COLLAPSE_TIMER_ID, ISLAND_EXPAND_TIMER_ID, ISLAND_PULSE_TIMER_ID,
};
use crate::surfaces::menu::{FluentMenuSurface, MenuAlign};
use crate::surfaces::tray::{format_tray_tooltip, TraySurface};
use crate::surfaces::SharedRenderer;
use crate::win32_sys::dwm::client_area_animations_enabled;
use crate::win32_sys::events::{drain_window_events, WindowEvent};
use crate::win32_sys::tray_sys::{
    cursor_pos, monitor_work_area_for_point, monitor_work_area_for_window,
    read_system_apps_use_light_theme, set_system_cursor, track_mouse_leave, tray_anchor_point,
    wait_for_messages_or_event, WaitOutcome,
};
use crate::win32_sys::window::{post_quit_message, pump_messages};

const WM_MOUSEMOVE_MSG: u32 = 0x0200;
const WM_LBUTTONUP_MSG: u32 = 0x0202;
const WM_LBUTTONDBLCLK_MSG: u32 = 0x0203;
const WM_RBUTTONUP_MSG: u32 = 0x0205;
const TRAY_UID: u32 = 1;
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

    let system_is_dark = !read_system_apps_use_light_theme().unwrap_or(true);
    let reduce_motion = !client_area_animations_enabled();
    let mut persistence = AppPersistence::load(data_dir);
    let renderer = SharedRenderer::new();
    let mailbox = Arc::new(SharedStateHandle::new());
    let settings_mailbox = Arc::new(SettingsAsyncMailbox::default());
    let mut state: Arc<ViewState> = load_live_view_state(data_dir, system_is_dark);

    let mut card = DesktopCardSurface::new(
        persistence.widget.widget.x.unwrap_or(120),
        persistence.widget.widget.y.unwrap_or(120),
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
    let island_xy = load_island_pos(data_dir);
    let mut island = IslandSurface::new(
        island_xy.0,
        island_xy.1,
        state.effective_is_dark(),
        reduce_motion,
    )?;
    let mut menu = FluentMenuSurface::new(state.effective_is_dark())?;
    let mut hover = HoverPreviewSurface::new(state.effective_is_dark())?;
    let mut tray = TraySurface::new(card.window(), TRAY_UID);
    let mut hover_anchor: Option<(i32, i32, i32, i32)> = None;
    let mut suppress_next_tray_lbuttonup = false;
    let mut drag: Option<WindowDrag> = None;

    if persistence.widget.widget.visible {
        card.show(&state, &renderer)?;
    }
    sync_island_visibility(&mut island, &state, &renderer);
    let _ = tray.sync(&state, &format_tray_tooltip(&state), true);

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
                        sync_island_visibility(&mut island, &state, &renderer);
                        if hover.is_visible() {
                            let _ = hover.render(&state, &renderer);
                        }
                        if main_win.is_visible() {
                            let _ = main_win.render(&state, &renderer);
                        }
                        for alert in collector.alerts.drain_all() {
                            if let Err(err) = tray.push_alert(
                                &alert.dedup_key,
                                &alert.title,
                                &alert.body,
                                alert.warning,
                            ) {
                                crate::logging::log_warn(
                                    "tray",
                                    &format!("push_alert failed: {err}"),
                                );
                            }
                        }
                        let _ = tray.sync(&state, &format_tray_tooltip(&state), false);
                    }
                    if main_win.is_visible() {
                        crate::app_dispatch::drain_settings_async(
                            &settings_mailbox,
                            &mut main_win,
                            &state,
                            &renderer,
                        );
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
                    let _ = tray.on_taskbar_created(&state, &format_tray_tooltip(&state));
                }
                WindowEvent::DpiChanged { dpi, .. } => {
                    if hwnd_key == card.hwnd_key() {
                        card.on_dpi_changed(dpi, &state, &renderer);
                    } else if hwnd_key == main_win.hwnd_key() {
                        main_win.on_dpi_changed(dpi, &state, &renderer);
                    } else if hwnd_key == island.hwnd_key() {
                        island.on_dpi_changed(dpi, &state, &renderer);
                    } else if hwnd_key == hover.hwnd_key() {
                        hover.on_dpi_changed(dpi, &state, &renderer);
                    } else if hwnd_key == menu.hwnd_key() {
                        menu.on_dpi_changed(dpi, &state, &renderer);
                    }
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
                    hover.cancel_show_delay();
                    if !menu.is_visible() {
                        if let Some(anc) = hover_anchor {
                            let pt = cursor_pos();
                            let work = monitor_work_area_for_point(pt.0, pt.1);
                            let _ = hover.show_for_anchor(anc, work, &state, &renderer);
                        }
                    }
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
                    if state.accounts.len() > 1 {
                        let mut next = (*state).clone();
                        let len = next.accounts.len() as isize;
                        let step = if delta < 0 { 1 } else { -1 };
                        next.active_plan_index =
                            (next.active_plan_index as isize + step).rem_euclid(len) as usize;
                        state = Arc::new(next);
                        let _ = card.render(&state, &renderer);
                    }
                }
                WindowEvent::Size { width, height } if hwnd_key == main_win.hwnd_key() => {
                    main_win.on_size(width, height, &state, &renderer);
                }
                WindowEvent::Size { width, height } if hwnd_key == card.hwnd_key() => {
                    card.on_size(width, height, &state, &renderer);
                }
                WindowEvent::ExitSizeMove if hwnd_key == card.hwnd_key() => {
                    island.set_resizing(false, &state);
                    let work = monitor_work_area_for_window(card.window().hwnd());
                    crate::app_drag::snap_card_to_edge(&card, work);
                    card.clamp_to_work_area(work);
                    let (w_dp, h_dp) = card.sync_size_from_window();
                    let _ = card.render(&state, &renderer);
                    let (l, t, _, _) = card.rect();
                    persistence.widget.widget.x = Some(l);
                    persistence.widget.widget.y = Some(t);
                    persistence.widget.widget.width = w_dp.max(320);
                    persistence.widget.widget.height = h_dp.max(133);
                    persistence.mark_dirty(now);
                    pending_save = true;
                }
                WindowEvent::TrayCallback { msg } => match msg {
                    WM_RBUTTONUP_MSG | 0x007B => {
                        let pt = tray_anchor_point(card.window().hwnd(), TRAY_UID);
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
                            MenuAlign::RightAbove,
                        );
                    }
                    WM_LBUTTONDBLCLK_MSG => {
                        hover.hide();
                        hover_anchor = None;
                        suppress_next_tray_lbuttonup = true;
                        let _ = main_win.open_tab(MainTab::Overview, None, &state, &renderer);
                    }
                    WM_LBUTTONUP_MSG => {
                        if suppress_next_tray_lbuttonup {
                            suppress_next_tray_lbuttonup = false;
                            continue;
                        }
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
                        hover_anchor = Some((pt.0 - 16, pt.1 - 16, pt.0 + 16, pt.1 + 16));
                        if !hover.is_visible() {
                            hover.arm_show_delay();
                        }
                    }
                    _ => {}
                },
                WindowEvent::KeyDown { vk } if hwnd_key == card.hwnd_key() && vk == 0x1B => {
                    card.hide();
                    persistence.widget.widget.visible = false;
                    persistence.mark_dirty(now);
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
                    } else if hwnd_key == main_win.hwnd_key()
                        && main_win.is_titlebar_drag_zone(x, y)
                    {
                        let (l, t, _, _) = main_win.rect();
                        drag = Some(begin_drag(
                            DragTarget::Main,
                            main_win.window().hwnd(),
                            (l, t),
                        ));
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
                        if !menu.is_visible() && !hover.is_visible() {
                            hover_anchor = Some(card.rect());
                            hover.arm_show_delay();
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
                WindowEvent::RButtonUp { .. }
                    if hwnd_key == card.hwnd_key() || hwnd_key == island.hwnd_key() =>
                {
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
                        MenuAlign::LeftBelow,
                    );
                }
                WindowEvent::CaptureChanged => {
                    if drag.as_ref().is_some_and(|d| d.hwnd_key == hwnd_key) {
                        drag = None;
                    }
                }
                WindowEvent::Close if hwnd_key == main_win.hwnd_key() => main_win.hide(),
                WindowEvent::Close if hwnd_key == card.hwnd_key() => {
                    card.hide();
                    persistence.widget.widget.visible = false;
                    persistence.mark_dirty(now);
                    pending_save = true;
                }
                WindowEvent::Close if hwnd_key == island.hwnd_key() => island.hide(),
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
