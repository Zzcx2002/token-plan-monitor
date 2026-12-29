#![forbid(unsafe_code)]

//! Window geometry, resize, DPI, display, power, and taskbar event dispatch
//! (extracted from `app.rs` in Wave R11 pre-split to keep `app.rs <= 550 LOC`).

use std::cell::{Cell, RefCell};
use std::time::{Duration, Instant};

use crate::main_window::MainWindowSurface;
use crate::state::{AppPersistence, ViewState};
use crate::surfaces::card::DesktopCardSurface;
use crate::surfaces::hover_preview::HoverPreviewSurface;
use crate::surfaces::island::IslandSurface;
use crate::surfaces::menu::FluentMenuSurface;
use crate::surfaces::SharedRenderer;
use crate::tray_ctrl::TrayController;
use crate::win32_sys::events::{ModalResizeEvent, WindowEvent};
use crate::win32_sys::window::{pump_messages_with_modal_resize, Win32Window};

pub(crate) const LIVE_RESIZE_THROTTLE_MS: u64 = 16;

struct LiveResizeCtx<'a> {
    state: &'a ViewState,
    main_win: &'a mut MainWindowSurface,
    card: &'a mut DesktopCardSurface,
    island: &'a mut IslandSurface,
    hover: &'a mut HoverPreviewSurface,
    hover_anchor: &'a mut Option<(i32, i32, i32, i32)>,
    renderer: &'a SharedRenderer,
}

struct ReentryReset<'a>(&'a Cell<bool>);

impl Drop for ReentryReset<'_> {
    fn drop(&mut self) {
        self.0.set(false);
    }
}

/// Pump Win32 messages with a re-entrancy-safe, 16ms-throttled synchronous modal resize hook.
#[allow(clippy::too_many_arguments)]
pub(crate) fn pump_messages_with_live_resize(
    state: &ViewState,
    main_win: &mut MainWindowSurface,
    card: &mut DesktopCardSurface,
    island: &mut IslandSurface,
    hover: &mut HoverPreviewSurface,
    hover_anchor: &mut Option<(i32, i32, i32, i32)>,
    renderer: &SharedRenderer,
) -> bool {
    let main_hwnd = main_win.hwnd_key();
    let card_hwnd = card.hwnd_key();
    let ctx_cell = RefCell::new(LiveResizeCtx {
        state,
        main_win,
        card,
        island,
        hover,
        hover_anchor,
        renderer,
    });
    let in_callback = Cell::new(false);
    let last_main_paint: Cell<Option<Instant>> = Cell::new(None);
    let last_card_paint: Cell<Option<Instant>> = Cell::new(None);
    let min_gap = Duration::from_millis(LIVE_RESIZE_THROTTLE_MS);

    pump_messages_with_modal_resize(|ev| {
        if in_callback.get() {
            return;
        }
        let Ok(mut ctx) = ctx_cell.try_borrow_mut() else {
            return;
        };
        in_callback.set(true);
        let _reset = ReentryReset(&in_callback);
        let LiveResizeCtx {
            state,
            main_win,
            card,
            island,
            hover,
            hover_anchor,
            renderer,
        } = &mut *ctx;
        match ev {
            ModalResizeEvent::EnterSizeMove { hwnd_key } if hwnd_key == main_hwnd => {
                main_win.on_enter_size_move();
                last_main_paint.set(None);
            }
            ModalResizeEvent::EnterSizeMove { hwnd_key } if hwnd_key == card_hwnd => {
                card.on_enter_size_move();
                hover.hide_and_restore_island(island);
                **hover_anchor = None;
                island.set_resizing(true, state);
                last_card_paint.set(None);
            }
            ModalResizeEvent::Size {
                hwnd_key,
                width,
                height,
            } if width > 0 && height > 0 => {
                let now = Instant::now();
                if hwnd_key == main_hwnd {
                    let allow = last_main_paint
                        .get()
                        .is_none_or(|prev| now.saturating_duration_since(prev) >= min_gap);
                    if allow {
                        last_main_paint.set(Some(now));
                        main_win.on_size(width, height, state, renderer);
                    }
                } else if hwnd_key == card_hwnd {
                    let allow = last_card_paint
                        .get()
                        .is_none_or(|prev| now.saturating_duration_since(prev) >= min_gap);
                    if allow {
                        last_card_paint.set(Some(now));
                        card.on_size(width, height, state, renderer);
                    }
                }
            }
            _ => {}
        }
    })
}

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
            main_win.on_user_resize_exit(state, renderer);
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
