#![forbid(unsafe_code)]

//! Pointer and button-release event handlers extracted from `app.rs`
//! with wheel/drag/wake event coalescing for instant scroll responsiveness.

use std::path::Path;
use std::sync::Arc;
use std::time::Instant;

use crate::app_dispatch::{
    dispatch_menu_action, handle_card_click, handle_island_click, handle_main_window_action,
    show_context_menu_at,
};
use crate::app_drag::{begin_drag, finish_drag, handle_drag_move, DragTarget, WindowDrag};
use crate::collector::BackgroundCollector;
use crate::main_window::settings::async_ops::{spawn_agent_probe_async, SettingsAsyncMailbox};
use crate::main_window::MainWindowSurface;
use crate::state::{AppPersistence, ViewState};
use crate::state_m3::MainTab;
use crate::surfaces::card::{CardHitAction, DesktopCardSurface};
use crate::surfaces::hover_preview::HoverPreviewSurface;
use crate::surfaces::island::IslandSurface;
use crate::surfaces::island_menu::IslandMenuSurface;
use crate::surfaces::menu::{FluentMenuSurface, MenuAlign};
use crate::surfaces::SharedRenderer;
use crate::win32_sys::events::WindowEvent;
use crate::win32_sys::tray_sys::{cursor_pos, track_mouse_leave};
use crate::win32_sys::window::post_quit_message;

/// Coalesce bursty events inside one drain batch while preserving click/key barriers:
/// - consecutive same-HWND `MouseWheel` deltas are summed;
/// - consecutive same-HWND `MouseMove` events keep only the latest coordinates;
/// - duplicate `Wake` events collapse to a single wakeup.
pub(crate) fn coalesce_events(events: &mut Vec<(usize, WindowEvent)>) {
    if events.len() <= 1 {
        return;
    }
    let mut out: Vec<(usize, WindowEvent)> = Vec::with_capacity(events.len());
    let mut saw_wake = false;
    for (hwnd_key, ev) in events.drain(..) {
        match ev {
            WindowEvent::Wake => {
                if !saw_wake {
                    saw_wake = true;
                    out.push((hwnd_key, WindowEvent::Wake));
                }
            }
            WindowEvent::MouseWheel { delta } => {
                if let Some((prev_hwnd, WindowEvent::MouseWheel { delta: prev_delta })) =
                    out.last_mut()
                {
                    if *prev_hwnd == hwnd_key {
                        *prev_delta = prev_delta.saturating_add(delta);
                        continue;
                    }
                }
                out.push((hwnd_key, WindowEvent::MouseWheel { delta }));
            }
            WindowEvent::MouseMove { x, y } => {
                if let Some((prev_hwnd, WindowEvent::MouseMove { x: px, y: py })) = out.last_mut() {
                    if *prev_hwnd == hwnd_key {
                        *px = x;
                        *py = y;
                        continue;
                    }
                }
                out.push((hwnd_key, WindowEvent::MouseMove { x, y }));
            }
            other => {
                out.push((hwnd_key, other));
            }
        }
    }
    *events = out;
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_lbutton_down(
    hwnd_key: usize,
    x: i32,
    y: i32,
    drag: &mut Option<WindowDrag>,
    main_win: &mut MainWindowSurface,
    card: &DesktopCardSurface,
    island: &mut IslandSurface,
    state: &ViewState,
    renderer: &SharedRenderer,
) {
    if hwnd_key == card.hwnd_key() {
        if card.hit_test(x, y) == CardHitAction::None {
            let (l, t, _, _) = card.rect();
            *drag = Some(begin_drag(DragTarget::Card, card.window().hwnd(), (l, t)));
        }
    } else if hwnd_key == island.hwnd_key() {
        island.cancel_snap_anim();
        *drag = Some(begin_drag(
            DragTarget::Island,
            island.window().hwnd(),
            island.pos(),
        ));
    } else if hwnd_key == main_win.hwnd_key() {
        if main_win.is_titlebar_drag_zone(x, y) {
            let (l, t, _, _) = main_win.rect();
            *drag = Some(begin_drag(
                DragTarget::Main,
                main_win.window().hwnd(),
                (l, t),
            ));
        } else {
            main_win.on_mouse_down(x, y, state, renderer);
        }
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_mouse_move(
    hwnd_key: usize,
    x: i32,
    y: i32,
    drag: &mut Option<WindowDrag>,
    menu: &mut FluentMenuSurface,
    main_win: &mut MainWindowSurface,
    card: &mut DesktopCardSurface,
    island: &mut IslandSurface,
    state: &ViewState,
    renderer: &SharedRenderer,
) {
    if let Some(d) = drag.as_mut() {
        if handle_drag_move(d, card, main_win, island) {
            return;
        }
    }
    if hwnd_key == menu.hwnd_key() {
        menu.on_mouse_move(x, y, state, renderer);
    } else if hwnd_key == main_win.hwnd_key() {
        track_mouse_leave(main_win.window().hwnd());
        main_win.on_mouse_move(x, y, state, renderer);
    } else if hwnd_key == card.hwnd_key() {
        track_mouse_leave(card.window().hwnd());
        if card.set_hover(x, y) {
            let _ = card.render(state, renderer);
        }
    } else if hwnd_key == island.hwnd_key() {
        track_mouse_leave(island.window().hwnd());
        island.on_hover_enter();
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_lbutton_up(
    hwnd_key: usize,
    x: i32,
    y: i32,
    drag: &mut Option<WindowDrag>,
    pending_save: &mut bool,
    state: &mut Arc<ViewState>,
    main_win: &mut MainWindowSurface,
    card: &mut DesktopCardSurface,
    island: &mut IslandSurface,
    menu: &mut FluentMenuSurface,
    hover: &mut HoverPreviewSurface,
    persistence: &mut AppPersistence,
    renderer: &SharedRenderer,
    collector: &BackgroundCollector,
    settings_mailbox: &Arc<SettingsAsyncMailbox>,
    wake_hwnd_key: usize,
    data_dir_buf: &Path,
    now: Instant,
) {
    if let Some(d) = drag.take() {
        let (consumed, dirty) = finish_drag(
            d,
            card,
            island,
            persistence,
            data_dir_buf,
            state,
            renderer,
            now,
        );
        if dirty {
            *pending_save = true;
        }
        if consumed {
            return;
        }
    }
    if hwnd_key == menu.hwnd_key() {
        if let Some(action) = menu.on_click(x, y) {
            if !dispatch_menu_action(
                action,
                state,
                main_win,
                card,
                island,
                hover,
                persistence,
                renderer,
                collector,
                now,
            ) {
                post_quit_message(0);
            }
            *pending_save = true;
        }
    } else if hwnd_key == main_win.hwnd_key() {
        let act = main_win.on_click(x, y, state, renderer);
        let dirty = handle_main_window_action(
            act,
            state,
            main_win,
            card,
            island,
            hover,
            persistence,
            renderer,
            collector,
            settings_mailbox,
            wake_hwnd_key,
            data_dir_buf,
            now,
        );
        if dirty {
            *pending_save = true;
        }
        if main_win.is_visible()
            && main_win.active_tab == MainTab::Settings
            && main_win.settings.active_subtab == 3
        {
            if let Some(gen) = main_win.ensure_agent_probe_fresh() {
                spawn_agent_probe_async(gen, wake_hwnd_key, Arc::clone(settings_mailbox));
            }
        }
    } else if hwnd_key == island.hwnd_key() {
        handle_island_click(
            island.hit_test_click(x, y),
            island,
            main_win,
            state,
            renderer,
        );
    } else if hwnd_key == card.hwnd_key() {
        let hit = card.hit_test(x, y);
        if handle_card_click(
            hit,
            state,
            main_win,
            card,
            island,
            hover,
            persistence,
            renderer,
            collector,
            now,
        ) {
            *pending_save = true;
        }
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_rbutton_up(
    hwnd_key: usize,
    island_menu: &mut IslandMenuSurface,
    menu: &mut FluentMenuSurface,
    island: &IslandSurface,
    card: &DesktopCardSurface,
    state: &ViewState,
    renderer: &SharedRenderer,
) {
    if hwnd_key == island.hwnd_key() {
        let _ = island_menu.show_at(cursor_pos(), island, state, renderer);
    } else if hwnd_key == card.hwnd_key() {
        show_context_menu_at(
            menu,
            cursor_pos(),
            MenuAlign::LeftBelow,
            state,
            card.is_visible(),
            island.is_visible(),
            renderer,
        );
    }
}

#[cfg(test)]
mod tests {
    use super::coalesce_events;
    use crate::win32_sys::events::WindowEvent;

    #[test]
    fn coalesce_merges_wheel_burst_moves_and_duplicate_wake_with_barriers() {
        let mut evs: Vec<(usize, WindowEvent)> = Vec::new();
        for _ in 0..20 {
            evs.push((10, WindowEvent::MouseWheel { delta: -120 }));
        }
        evs.push((10, WindowEvent::Wake));
        evs.push((10, WindowEvent::Wake));
        evs.push((20, WindowEvent::MouseMove { x: 1, y: 2 }));
        evs.push((20, WindowEvent::MouseMove { x: 5, y: 6 }));
        evs.push((20, WindowEvent::LButtonDown { x: 5, y: 6 }));
        evs.push((20, WindowEvent::MouseMove { x: 9, y: 10 }));
        evs.push((20, WindowEvent::MouseMove { x: 12, y: 15 }));
        evs.push((20, WindowEvent::KeyDown { vk: 0x0D }));
        evs.push((10, WindowEvent::MouseWheel { delta: 120 }));

        coalesce_events(&mut evs);
        assert_eq!(evs.len(), 7);
        assert!(matches!(
            evs[0],
            (10, WindowEvent::MouseWheel { delta: -2400 })
        ));
        assert!(matches!(evs[1], (10, WindowEvent::Wake)));
        assert!(matches!(
            evs[2],
            (20, WindowEvent::MouseMove { x: 5, y: 6 })
        ));
        assert!(matches!(
            evs[3],
            (20, WindowEvent::LButtonDown { x: 5, y: 6 })
        ));
        assert!(matches!(
            evs[4],
            (20, WindowEvent::MouseMove { x: 12, y: 15 })
        ));
        assert!(matches!(evs[5], (20, WindowEvent::KeyDown { vk: 0x0D })));
        assert!(matches!(
            evs[6],
            (10, WindowEvent::MouseWheel { delta: 120 })
        ));
    }
}
