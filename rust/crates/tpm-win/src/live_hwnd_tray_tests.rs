//! Layer 1 live-Win32 tests for single-`EDIT` scroll-hide focus return,
//! `NOTIFYICON_VERSION_4` 4-path tray callbacks, and isolated `TaskbarCreated` delivery.

use std::ptr;

use crate::main_window::MainWindowSurface;
use crate::state::fixture_m3_view_state;
use crate::surfaces::card::DesktopCardSurface;
use crate::surfaces::hover_preview::HoverPreviewSurface;
use crate::surfaces::island::IslandSurface;
use crate::surfaces::menu::FluentMenuSurface;
use crate::surfaces::SharedRenderer;
use crate::tray_ctrl::handle_tray_callback;
use crate::win32_sys::dynload::{GetModuleHandleW, GetProcAddress, Hwnd, LoadLibraryW};
use crate::win32_sys::dynload_ui::user32_ui;
use crate::win32_sys::edit_host::{EditFieldSpec, EditHost};
use crate::win32_sys::events::{drain_window_events, WindowEvent};
use crate::win32_sys::tray_sys::register_taskbar_created_msg;
use crate::win32_sys::window::{pump_messages, Win32Window, WindowSpec};

fn get_focus_hwnd() -> Hwnd {
    let wide = crate::win32_sys::to_wide_nul("user32.dll");
    // SAFETY: Standard Win32 `GetFocus()` signature.
    unsafe {
        let m = LoadLibraryW(wide.as_ptr());
        if m.is_null() {
            return ptr::null_mut();
        }
        let p = GetProcAddress(m, c"GetFocus".as_ptr());
        if p.is_null() {
            return ptr::null_mut();
        }
        let f: unsafe extern "system" fn() -> Hwnd = std::mem::transmute(p);
        f()
    }
}

#[test]
fn single_edit_scroll_hide_returns_focus_to_parent() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let _ = unsafe { GetModuleHandleW(ptr::null()) };
    let win = Win32Window::create(&WindowSpec {
        title: "Edit Focus Test",
        x: 60,
        y: 60,
        width: 320,
        height: 200,
        layered: false,
        tool_window: true,
        resizable: false,
        is_dark: true,
        surface_rgb: (28, 30, 36),
        border_rgb: (49, 53, 64),
        small_round: false,
    })?;
    win.show_activate();
    let mut host = EditHost::new();
    let mut spec = EditFieldSpec {
        id: 101,
        x_px: 16,
        y_px: 24,
        w_px: 180,
        h_px: 24,
        frame_w_px: 196,
        value: "hello".to_string(),
        placeholder: String::new(),
        password: false,
        revealed: false,
        visible: true,
    };
    host.sync_fields(win.hwnd(), std::slice::from_ref(&spec), 1.0);
    assert!(host.focus_field(101));
    let edit_hwnd = host.child_hwnd(101).ok_or("missing child EDIT")?;
    assert_eq!(get_focus_hwnd(), edit_hwnd);

    // Hide ONLY this single EDIT (simulating scroll out of viewport) — focus must return to parent.
    spec.visible = false;
    host.sync_fields(win.hwnd(), &[spec], 1.0);
    assert_eq!(get_focus_hwnd(), win.hwnd());
    host.destroy_all();
    Ok(())
}

#[test]
fn tray_v4_callbacks_all_4_paths_and_taskbar_created_delivery() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let tray_owner = Win32Window::create_tray_owner()?;
    let ui = user32_ui().ok_or("user32_ui missing")?;
    let tb_msg = register_taskbar_created_msg();
    assert_ne!(tb_msg, 0);
    // Post TaskbarCreated ONLY to our own test tray_owner HWND (never touches explorer.exe).
    // SAFETY: Valid owned top-level `WS_POPUP` HWND.
    unsafe {
        assert_ne!((ui.post_message_w)(tray_owner.hwnd(), tb_msg, 0, 0), 0);
    }
    let _ = pump_messages();
    let mut evs = Vec::new();
    drain_window_events(&mut evs);
    assert!(evs
        .iter()
        .any(|(k, e)| *k == tray_owner.hwnd_key() && *e == WindowEvent::TaskbarCreated));

    let renderer = SharedRenderer::new();
    let state = fixture_m3_view_state(true);
    let mut main_win = MainWindowSurface::new(40, 40, None, true)?;
    let card = DesktopCardSurface::new(60, 60, 384, 168, true, false)?;
    let island = IslandSurface::new(80, 12, true, false)?;
    let mut menu = FluentMenuSurface::new(true)?;
    let mut hover = HoverPreviewSurface::new(true)?;
    let mut hover_anchor = None;
    let mut armed = false;
    let mut suppress = false;

    // 1. Hover (`WM_MOUSEMOVE = 0x0200`) sets anchor and arms delay.
    handle_tray_callback(
        0x0200,
        &tray_owner,
        &mut armed,
        &mut suppress,
        0x603,
        280,
        &mut menu,
        &mut hover,
        &mut hover_anchor,
        &mut main_win,
        &card,
        &island,
        &state,
        &renderer,
    );
    assert!(hover_anchor.is_some());
    // 2. Left click (`NIN_SELECT = 0x0400`) arms single-click timer.
    handle_tray_callback(
        0x0400,
        &tray_owner,
        &mut armed,
        &mut suppress,
        0x603,
        280,
        &mut menu,
        &mut hover,
        &mut hover_anchor,
        &mut main_win,
        &card,
        &island,
        &state,
        &renderer,
    );
    assert!(armed);
    // 3. Double click (`0x0203`) clears timer, suppresses trailing LBUTTONUP, opens MainWindow.
    handle_tray_callback(
        0x0203,
        &tray_owner,
        &mut armed,
        &mut suppress,
        0x603,
        280,
        &mut menu,
        &mut hover,
        &mut hover_anchor,
        &mut main_win,
        &card,
        &island,
        &state,
        &renderer,
    );
    assert!(!armed && suppress && main_win.is_visible());
    // 4. Right click (`WM_CONTEXTMENU = 0x007B`) opens FluentMenu.
    handle_tray_callback(
        0x007B,
        &tray_owner,
        &mut armed,
        &mut suppress,
        0x603,
        280,
        &mut menu,
        &mut hover,
        &mut hover_anchor,
        &mut main_win,
        &card,
        &island,
        &state,
        &renderer,
    );
    assert!(menu.is_visible());
    menu.hide();
    hover.hide();
    main_win.hide();
    Ok(())
}
