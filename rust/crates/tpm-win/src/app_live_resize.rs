#![forbid(unsafe_code)]

//! Window geometry, resize, DPI, display, power, and taskbar event dispatch
//! (extracted from `app.rs` in Wave R11 pre-split to keep `app.rs <= 550 LOC`).

use std::time::Instant;

use crate::main_window::MainWindowSurface;
use crate::state::{AppPersistence, ViewState};
use crate::surfaces::card::DesktopCardSurface;
use crate::surfaces::hover_preview::HoverPreviewSurface;
use crate::surfaces::island::IslandSurface;
use crate::surfaces::menu::FluentMenuSurface;
use crate::surfaces::SharedRenderer;
use crate::tray_ctrl::TrayController;
use crate::win32_sys::events::WindowEvent;
use crate::win32_sys::window::Win32Window;

#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_window_geometry_event(
    hwnd_key: usize,
    ev: &WindowEvent,
    state: &ViewState,
    card: &mut DesktopCardSurface,
    main_win: &mut MainWindowSurface,
    island: &mut IslandSurface,
    hover: &mut HoverPreviewSurface,
    menu: &mut FluentMenuSurface,
    hover_anchor: &mut Option<(i32, i32, i32, i32)>,
    persistence: &mut AppPersistence,
    collector: &crate::collector::BackgroundCollector,
    tray: &mut TrayController,
    tray_owner: &Win32Window,
    renderer: &SharedRenderer,
    now: Instant,
) -> bool {
    match *ev {
        WindowEvent::PowerResume | WindowEvent::SessionUnlock => {
            crate::tray_ctrl::handle_display_change(card, main_win, island, state, renderer);
            collector.trigger_refresh();
            true
        }
        WindowEvent::TaskbarCreated => {
            tray.on_taskbar_created(tray_owner, state);
            island.ensure_topmost_if_visible();
            if card.is_visible() && state.top_most {
                card.set_topmost(true);
            }
            true
        }
        WindowEvent::DisplayChanged => {
            crate::tray_ctrl::handle_display_change(card, main_win, island, state, renderer);
            tray.sync_or_retry(tray_owner, state, false);
            true
        }
        WindowEvent::DpiChanged { dpi, .. } => {
            crate::app_drag::handle_dpi_changed(
                hwnd_key, dpi, state, card, main_win, island, hover, menu, renderer,
            );
            tray.sync_or_retry(tray_owner, state, false);
            true
        }
        WindowEvent::EnterSizeMove if hwnd_key == main_win.hwnd_key() => {
            main_win.on_enter_size_move();
            true
        }
        WindowEvent::EnterSizeMove if hwnd_key == card.hwnd_key() => {
            card.on_enter_size_move();
            hover.hide_and_restore_island(island);
            *hover_anchor = None;
            island.set_resizing(true, state);
            true
        }
        WindowEvent::ExitSizeMove if hwnd_key == main_win.hwnd_key() => {
            main_win.on_user_resize_exit(state);
            let (mw, mh) = main_win.size_dp();
            persistence.geometry.insert("main".to_string(), [mw, mh]);
            persistence.mark_dirty(now);
            true
        }
        WindowEvent::Size { width, height } if hwnd_key == main_win.hwnd_key() => {
            main_win.on_size(width, height, state, renderer);
            true
        }
        WindowEvent::Size { width, height } if hwnd_key == card.hwnd_key() => {
            card.on_size(width, height, state, renderer);
            true
        }
        WindowEvent::ExitSizeMove if hwnd_key == card.hwnd_key() => {
            card.on_exit_size_move();
            crate::app_drag::handle_card_exit_size_move(
                card,
                island,
                persistence,
                state,
                renderer,
                now,
            );
            true
        }
        _ => false,
    }
}
