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

fn get_user32_hwnd(sym: &std::ffi::CStr) -> Hwnd {
    let wide = crate::win32_sys::to_wide_nul("user32.dll");
    // SAFETY: Zero-arg Win32 HWND getters (`GetFocus`, `GetForegroundWindow`).
    unsafe {
        let m = LoadLibraryW(wide.as_ptr());
        if m.is_null() {
            return ptr::null_mut();
        }
        let p = GetProcAddress(m, sym.as_ptr());
        if p.is_null() {
            return ptr::null_mut();
        }
        let f: unsafe extern "system" fn() -> Hwnd = std::mem::transmute(p);
        f()
    }
}

pub(crate) fn get_foreground_hwnd() -> Hwnd {
    get_user32_hwnd(c"GetForegroundWindow")
}

#[test]
fn single_edit_scroll_hide_returns_focus_to_parent() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    // SAFETY: passing null returns the current process module handle with no side effects.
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
    let fg_before = get_foreground_hwnd();
    win.show_no_activate();
    assert_eq!(get_foreground_hwnd(), fg_before);
    assert_ne!(get_foreground_hwnd(), win.hwnd());
    let mock_focus = crate::win32_sys::edit_host::MockFocusGuard::new();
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
    let ui = user32_ui().ok_or("user32_ui missing")?;
    assert_eq!(mock_focus.focused_hwnd(), edit_hwnd);
    assert_eq!(mock_focus.take_calls(), vec![edit_hwnd as usize]);
    // SAFETY: Queries visibility of owned child EDIT HWND.
    assert_ne!(unsafe { (ui.is_window_visible)(edit_hwnd) }, 0);

    // Hide ONLY this single EDIT (simulating scroll out of viewport) — focus MUST return to parent.
    spec.visible = false;
    host.sync_fields(win.hwnd(), std::slice::from_ref(&spec), 1.0);
    // SAFETY: Queries visibility of owned child EDIT HWND.
    assert_eq!(unsafe { (ui.is_window_visible)(edit_hwnd) }, 0);
    assert_eq!(mock_focus.focused_hwnd(), win.hwnd());
    assert_eq!(mock_focus.take_calls(), vec![win.hwnd() as usize]);

    // Re-show and focus child EDIT, then call hide_all() — focus MUST return to parent BEFORE hide.
    spec.visible = true;
    host.sync_fields(win.hwnd(), &[spec], 1.0);
    assert!(host.focus_field(101));
    assert_eq!(mock_focus.focused_hwnd(), edit_hwnd);
    assert_eq!(mock_focus.take_calls(), vec![edit_hwnd as usize]);
    host.hide_all();
    // SAFETY: Queries visibility of owned child EDIT HWND.
    assert_eq!(unsafe { (ui.is_window_visible)(edit_hwnd) }, 0);
    assert_eq!(
        mock_focus.focused_hwnd(),
        win.hwnd(),
        "hide_all must restore focus to parent"
    );
    assert_eq!(mock_focus.take_calls(), vec![win.hwnd() as usize]);
    host.destroy_all();
    assert!(host.child_hwnd(101).is_none());
    assert_eq!(get_foreground_hwnd(), fg_before);
    assert_ne!(get_foreground_hwnd(), win.hwnd());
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
    let mut island_menu = crate::surfaces::island_menu::IslandMenuSurface::new();
    let mut hover = HoverPreviewSurface::new(true)?;
    let mut hover_anchor = None;
    let mut armed = false;
    let mut suppress: Option<std::time::Instant> = None;
    let mut last_rclick: Option<std::time::Instant> = None;

    // 1. Hover (`WM_MOUSEMOVE = 0x0200`) sets anchor and arms delay.
    handle_tray_callback(
        0x0200,
        &tray_owner,
        &mut armed,
        &mut suppress,
        &mut last_rclick,
        0x603,
        280,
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
    assert!(hover_anchor.is_some());
    // 2. Left click (`NIN_SELECT = 0x0400`) arms single-click timer.
    handle_tray_callback(
        0x0400,
        &tray_owner,
        &mut armed,
        &mut suppress,
        &mut last_rclick,
        0x603,
        280,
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
    assert!(armed);
    // 3. Double click (`0x0203`) clears timer, suppresses trailing LBUTTONUP & NIN_SELECT, opens MainWindow.
    handle_tray_callback(
        0x0203,
        &tray_owner,
        &mut armed,
        &mut suppress,
        &mut last_rclick,
        0x603,
        280,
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
    assert!(!armed && suppress.is_some() && main_win.is_visible());
    // 4. Right click (`WM_CONTEXTMENU = 0x007B`) opens FluentMenu.
    handle_tray_callback(
        0x007B,
        &tray_owner,
        &mut armed,
        &mut suppress,
        &mut last_rclick,
        0x603,
        280,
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
    assert!(menu.is_visible());
    menu.hide();
    hover.hide();
    main_win.hide();
    Ok(())
}

#[test]
fn gate7_nc_top_zero_caption_color_ncactivate_and_zoom_inset() -> Result<(), String> {
    use crate::win32_sys::dwm::{is_windows_11, set_caption_color};
    use crate::win32_sys::dynload::{Point, Rect};
    use crate::win32_sys::rgb_to_colorref;
    use crate::win32_sys::tray_sys::monitor_work_area_for_window;
    use crate::win32_sys::window_proc_nc::{inset_maximized_rect, WM_NCACTIVATE, WM_NCPAINT};

    // Assert exact Win32 BGR COLORREF byte order (never read back write-only attr 35).
    assert_eq!(rgb_to_colorref((0xF3, 0xF4, 0xF6)), 0x00F6_F4F3);
    assert_eq!(rgb_to_colorref((0x1C, 0x1E, 0x24)), 0x0024_1E1C);

    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let ui = user32_ui().ok_or("user32_ui missing")?;
    let mw = MainWindowSurface::new(60, 60, None, true)?;
    let card = DesktopCardSurface::new(100, 100, 384, 168, true, false)?;

    for (label, win) in [("main", mw.window()), ("card", card.window())] {
        // Non-maximized: ClientToScreen(0, 0) == (WinRect.left, WinRect.top) (NC == 0).
        let mut origin = Point { x: 0, y: 0 };
        // SAFETY: Valid owned HWND and mutable `Point` output buffer.
        assert_ne!(unsafe { (ui.client_to_screen)(win.hwnd(), &mut origin) }, 0);
        let (l, t, _r, _b) = win.get_rect();
        assert_eq!((origin.x, origin.y), (l, t), "{label} NC must be 0");

        // Non-minimized WM_NCACTIVATE returns 1 for both blur (0) and focus (1); WM_NCPAINT returns 0.
        // SAFETY: Synchronous NC message dispatch to valid owned HWND.
        unsafe {
            assert_eq!(
                (ui.send_message_w)(win.hwnd(), WM_NCACTIVATE, 0, 0),
                1,
                "{label} blur"
            );
            assert_eq!(
                (ui.send_message_w)(win.hwnd(), WM_NCACTIVATE, 1, 0),
                1,
                "{label} focus"
            );
            assert_eq!(
                (ui.send_message_w)(win.hwnd(), WM_NCPAINT, 1, 0),
                0,
                "{label} WM_NCPAINT"
            );
        }

        // Write-only DWMWA_CAPTION_COLOR (35): assert S_OK for light & dark themes on Win11.
        if is_windows_11() {
            for rgb in [(0xF3, 0xF4, 0xF6), (0x1C, 0x1E, 0x24)] {
                let hr = set_caption_color(win.hwnd(), rgb);
                assert_eq!(
                    hr, 0,
                    "{label} DWMWA_CAPTION_COLOR S_OK failed: hr=0x{hr:X}"
                );
            }
        }
    }

    // Maximized (IsZoomed) MainWindow: ClientToScreen(0,0) == rcWork top-left & bottom == rcWork.bottom.
    let fg_before = get_foreground_hwnd();
    mw.window().maximize();
    let _ = pump_messages();
    assert!(
        mw.window().is_maximized(),
        "non-activating maximize() must keep IsZoomed == true"
    );
    assert_eq!(get_foreground_hwnd(), fg_before);
    assert_ne!(get_foreground_hwnd(), mw.window().hwnd());
    let work = monitor_work_area_for_window(mw.window().hwnd());
    let mut z_origin = Point { x: 0, y: 0 };
    // SAFETY: Valid owned maximized HWND.
    assert_ne!(
        unsafe { (ui.client_to_screen)(mw.window().hwnd(), &mut z_origin) },
        0
    );
    let (_zcw, zch) = mw.window().get_client_size();
    let zr = mw.window().get_rect();
    assert_eq!(
        (z_origin.x, z_origin.y, z_origin.y + zch),
        (work.0, work.1, work.3),
        "maximized MainWindow mismatch: got=({},{},{}) work=({},{},{}) win_rect={zr:?} zoomed={}",
        z_origin.x,
        z_origin.y,
        z_origin.y + zch,
        work.0,
        work.1,
        work.3,
        mw.window().is_maximized()
    );
    mw.window().restore();
    let _ = pump_messages();
    assert!(
        !mw.window().is_maximized(),
        "non-activating restore() must clear IsZoomed"
    );
    assert_eq!(get_foreground_hwnd(), fg_before);
    assert_ne!(get_foreground_hwnd(), mw.window().hwnd());

    // Maximized WM_NCCALCSIZE inset keeps rgrc[0] strictly inside rcWork (no topbar clip).
    let work = (0, 0, 2560, 1380);
    let expanded = Rect {
        left: -8,
        top: -8,
        right: 2568,
        bottom: 1388,
    };
    let inset = inset_maximized_rect(expanded, work, 8, 8);
    assert_eq!((inset.left, inset.top, inset.right, inset.bottom), work);
    let over = inset_maximized_rect(
        Rect {
            left: -12,
            top: -12,
            right: 2572,
            bottom: 1392,
        },
        work,
        8,
        8,
    );
    assert_eq!((over.left, over.top, over.right, over.bottom), work);
    Ok(())
}

#[test]
fn gate8_g4_top_and_bottom_rows_opaque_alpha_light_and_dark() -> Result<(), String> {
    use crate::render::palette_presets::resolve_palette_preset;
    use crate::state_dashboard::PaletteId;
    use crate::surfaces::hex_rgb;

    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let renderer = SharedRenderer::new();
    for is_dark in [false, true] {
        let state = crate::state::fixture_m3_view_state(is_dark);
        let expected_top = hex_rgb(resolve_palette_preset(is_dark, PaletteId::Blue).surface);
        let expected_bot = if is_dark {
            (22, 22, 24)
        } else {
            (236, 238, 242)
        };
        let mut mw = MainWindowSurface::new(60, 60, None, is_dark)?;
        mw.open_tab(crate::state_m3::MainTab::Overview, None, &state, &renderer)?;
        let ms = mw
            .top_bottom_row_alpha_stats()
            .ok_or("missing main backing")?;
        assert_eq!(
            ms.top_opaque, ms.width as usize,
            "main top row alpha != 0xFF (dark={is_dark})"
        );
        assert_eq!(
            ms.bottom_opaque, ms.width as usize,
            "main bottom row alpha != 0xFF (dark={is_dark})"
        );
        assert_eq!(
            ms.top_center_rgb, expected_top,
            "main y=0 center pixel mismatch (dark={is_dark})"
        );
        assert_eq!(
            ms.bottom_center_rgb, expected_bot,
            "main y=h-1 center pixel mismatch (dark={is_dark})"
        );
        mw.hide();

        let mut card = DesktopCardSurface::new(100, 100, 384, 168, is_dark, false)?;
        card.show(&state, &renderer)?;
        let cs = card
            .top_bottom_row_alpha_stats()
            .ok_or("missing card backing")?;
        assert_eq!(
            cs.top_opaque, cs.width as usize,
            "card top row alpha != 0xFF (dark={is_dark})"
        );
        assert_eq!(
            cs.bottom_opaque, cs.width as usize,
            "card bottom row alpha != 0xFF (dark={is_dark})"
        );
        assert_eq!(
            cs.top_center_rgb, expected_top,
            "card y=0 center pixel mismatch (dark={is_dark})"
        );
        assert_eq!(
            cs.bottom_center_rgb, expected_bot,
            "card y=h-1 center pixel mismatch (dark={is_dark})"
        );
        card.hide();
    }
    Ok(())
}

#[test]
fn live_hwnd_no_activate_never_steals_foreground() -> Result<(), String> {
    let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    assert!(crate::win32_sys::window::no_activate_test_mode());
    let fg_before = get_foreground_hwnd();
    let renderer = SharedRenderer::new();
    let state = fixture_m3_view_state(true);

    let mw = MainWindowSurface::new(60, 60, None, true)?;
    let mut card = DesktopCardSurface::new(100, 100, 384, 168, true, false)?;
    let mut island = IslandSurface::new(200, 20, true, false)?;
    let (mw_h, card_h, island_h) = (
        mw.window().hwnd(),
        card.window().hwnd(),
        island.window().hwnd(),
    );
    let check_fg = |step: &str| {
        let fg_now = get_foreground_hwnd();
        assert_eq!(fg_now, fg_before, "{step}: foreground changed");
        assert_ne!(fg_now, mw_h, "{step}: main stole foreground");
        assert_ne!(fg_now, card_h, "{step}: card stole foreground");
        assert_ne!(fg_now, island_h, "{step}: island stole foreground");
    };

    mw.window().show_activate();
    mw.window().focus();
    let _ = pump_messages();
    check_fg("show_activate+focus");

    mw.window().maximize();
    let _ = pump_messages();
    assert!(mw.window().is_maximized());
    check_fg("maximize");

    mw.window().restore();
    let _ = pump_messages();
    assert!(!mw.window().is_maximized());
    check_fg("restore");

    card.show(&state, &renderer)?;
    island.show(&state, &renderer)?;
    let _ = pump_messages();
    check_fg("card+island show");

    card.hide();
    island.hide();
    Ok(())
}
