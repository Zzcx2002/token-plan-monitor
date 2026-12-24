//! Pointer and button-release event handlers extracted from `app.rs`
//! (prepares clean seam for Wave R5-1 Lane A wheel/drag/wake event coalescing).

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
use crate::win32_sys::tray_sys::{cursor_pos, track_mouse_leave};
use crate::win32_sys::window::post_quit_message;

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
