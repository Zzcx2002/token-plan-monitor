//! `wnd_proc` dispatch for `Win32Window` (isolated to keep `window.rs` compact).

use std::ptr;
use std::sync::OnceLock;

use tpm_core::presentation::resize_hit_metrics;

use super::dynload::{gdi32, user32, Hdc, Hwnd, Lparam, Lresult, Rect, Wparam};
use super::edit_host::{
    edit_gdi32_set_bk_color, EN_CHANGE, WM_COMMAND, WM_CTLCOLOREDIT, WM_CTLCOLORSTATIC,
};
use super::events::{push_window_event, WindowEvent};
use super::tray_sys::{register_taskbar_created_msg, WM_APP_TRAY};
use super::window::{WindowState, GWLP_USERDATA, WM_APP_WAKE};

const SWP_NOZORDER: u32 = 0x0004;
const SWP_NOACTIVATE: u32 = 0x0010;

pub const WM_ERASEBKGND: u32 = 0x0014;
pub const WM_GETMINMAXINFO: u32 = 0x0024;
pub const WM_ACTIVATE: u32 = 0x0006;

#[repr(C)]
struct MinMaxInfo {
    pt_reserved: (i32, i32),
    pt_max_size: (i32, i32),
    pt_max_position: (i32, i32),
    pt_min_track_size: (i32, i32),
    pt_max_track_size: (i32, i32),
}
pub const WM_SIZE: u32 = 0x0005;
pub const WM_CLOSE: u32 = 0x0010;
pub const WM_SETTINGCHANGE: u32 = 0x001A;
pub const WM_NCHITTEST: u32 = 0x0084;
pub const WM_KEYDOWN: u32 = 0x0100;
pub const WM_TIMER: u32 = 0x0113;
pub const WM_MOUSEMOVE: u32 = 0x0200;
pub const WM_LBUTTONDOWN: u32 = 0x0201;
pub const WM_LBUTTONUP: u32 = 0x0202;
pub const WM_RBUTTONUP: u32 = 0x0205;
pub const WM_MOUSEWHEEL: u32 = 0x020A;
pub const WM_ENTERSIZEMOVE: u32 = 0x0231;
pub const WM_EXITSIZEMOVE: u32 = 0x0232;
pub const WM_CAPTURECHANGED: u32 = 0x0215;
pub const WM_POWERBROADCAST: u32 = 0x0218;
pub const PBT_APMRESUMESUSPEND: usize = 0x0007;
pub const PBT_APMRESUMEAUTOMATIC: usize = 0x0012;
pub const WM_MOUSELEAVE: u32 = 0x02A3;
pub const WM_DPICHANGED: u32 = 0x02E0;

const HTCLIENT: Lresult = 1;
const HTLEFT: Lresult = 10;
const HTRIGHT: Lresult = 11;
const HTTOP: Lresult = 12;
const HTTOPLEFT: Lresult = 13;
const HTTOPRIGHT: Lresult = 14;
const HTBOTTOM: Lresult = 15;
const HTBOTTOMLEFT: Lresult = 16;
const HTBOTTOMRIGHT: Lresult = 17;

static TASKBAR_CREATED_MSG: OnceLock<u32> = OnceLock::new();

/// Delete a cached Win32 `HBRUSH` if non-null and clear the slot.
pub(crate) fn clear_cached_brush(brush: &mut super::dynload::Hbrush) {
    if !brush.is_null() {
        if let Some(g) = gdi32() {
            // SAFETY: Caller owns the non-null `HBRUSH` allocated by `CreateSolidBrush`.
            unsafe {
                let _ = (g.delete_object)(*brush);
            }
        }
        *brush = ptr::null_mut();
    }
}

pub(crate) unsafe extern "system" fn wnd_proc(
    hwnd: Hwnd,
    msg: u32,
    wparam: Wparam,
    lparam: Lparam,
) -> Lresult {
    let Some(u) = user32() else {
        return 0;
    };
    // SAFETY: Queries per-window `WindowState` pointer stored in `GWLP_USERDATA`.
    let state_ptr = unsafe { (u.get_window_long_ptr_w)(hwnd, GWLP_USERDATA) as *mut WindowState };

    let taskbar_msg = *TASKBAR_CREATED_MSG.get_or_init(register_taskbar_created_msg);
    if taskbar_msg != 0 && msg == taskbar_msg {
        push_window_event(hwnd as usize, WindowEvent::TaskbarCreated);
        return 0;
    }

    match msg {
        WM_GETMINMAXINFO if !state_ptr.is_null() && lparam != 0 => {
            // SAFETY: `lparam` points to a mutable Win32 `MINMAXINFO` struct for this message.
            unsafe {
                let state = &*state_ptr;
                if state.min_w_px > 0 || state.min_h_px > 0 {
                    let mmi = &mut *(lparam as *mut MinMaxInfo);
                    if state.min_w_px > 0 {
                        mmi.pt_min_track_size.0 = state.min_w_px;
                    }
                    if state.min_h_px > 0 {
                        mmi.pt_min_track_size.1 = state.min_h_px;
                    }
                    return 0;
                }
            }
        }
        WM_ERASEBKGND if !state_ptr.is_null() => {
            if let Some(gdi) = gdi32() {
                // SAFETY: Reuses cached `surface_bg_brush` (freed on theme change and `Drop`).
                unsafe {
                    let hdc = wparam as Hdc;
                    let mut rc = Rect::default();
                    if (u.get_client_rect)(hwnd, &mut rc) != 0 {
                        let state = &mut *state_ptr;
                        if state.surface_bg_brush.is_null() {
                            state.surface_bg_brush =
                                (gdi.create_solid_brush)(state.surface_colorref);
                        }
                        if !state.surface_bg_brush.is_null() {
                            (u.fill_rect)(hdc, &rc, state.surface_bg_brush);
                        }
                    }
                    return 1;
                }
            }
        }
        WM_DPICHANGED if lparam != 0 => {
            // SAFETY: `lparam` points to Windows' suggested `RECT` for the new monitor DPI.
            unsafe {
                let suggested = &*(lparam as *const Rect);
                let dpi = ((wparam >> 16) & 0xFFFF) as u32;
                if !state_ptr.is_null() && dpi >= 48 {
                    (*state_ptr).dpi_scale = (dpi as f64 / 96.0).max(0.75);
                }
                (u.set_window_pos)(
                    hwnd,
                    ptr::null_mut(),
                    suggested.left,
                    suggested.top,
                    suggested.right - suggested.left,
                    suggested.bottom - suggested.top,
                    SWP_NOZORDER | SWP_NOACTIVATE,
                );
                push_window_event(
                    hwnd as usize,
                    WindowEvent::DpiChanged {
                        dpi,
                        rect: (
                            suggested.left,
                            suggested.top,
                            suggested.right,
                            suggested.bottom,
                        ),
                    },
                );
                return 0;
            }
        }
        WM_SETTINGCHANGE => {
            // `SPI_SETCLIENTAREAANIMATION` = 0x1043 (may send `lparam == 0`).
            if wparam == 0x1043 {
                push_window_event(hwnd as usize, WindowEvent::MotionSettingChanged);
            } else if lparam != 0 {
                // SAFETY: `lparam` points to a NUL-terminated UTF-16 setting name when non-null.
                let name = unsafe {
                    let ptr = lparam as *const u16;
                    let mut len = 0usize;
                    while len < 64 && *ptr.add(len) != 0 {
                        len += 1;
                    }
                    String::from_utf16_lossy(std::slice::from_raw_parts(ptr, len))
                };
                if name == "ImmersiveColorSet" {
                    push_window_event(hwnd as usize, WindowEvent::ThemeChanged);
                } else if name == "WindowsEffects" || name == "ClientAreaAnimation" {
                    push_window_event(hwnd as usize, WindowEvent::MotionSettingChanged);
                }
            }
        }
        WM_NCHITTEST if !state_ptr.is_null() => {
            // SAFETY: Performs 8-way border hit-test using current DPI metrics.
            unsafe {
                let state = &*state_ptr;
                if state.resizable {
                    if let Some(ui) = super::dynload_ui::user32_ui() {
                        if (ui.is_zoomed)(hwnd) != 0 {
                            return HTCLIENT;
                        }
                    }
                    let mut rc = Rect::default();
                    if (u.get_window_rect)(hwnd, &mut rc) != 0 {
                        let px = (lparam & 0xFFFF) as i16 as i32;
                        let py = ((lparam >> 16) & 0xFFFF) as i16 as i32;
                        let m = resize_hit_metrics(state.dpi_scale);
                        let near_left = px < rc.left + m.edge_px;
                        let near_right = px >= rc.right - m.edge_px;
                        let near_top = py < rc.top + m.edge_px;
                        let near_bottom = py >= rc.bottom - m.edge_px;
                        // Keep top-right resize lip at 2px so it never steals clicks from Close (X).
                        let near_right_top = px >= rc.right - 2;
                        let near_top_right = py < rc.top + 2;
                        let c_left = px < rc.left + m.corner_px;
                        let c_right = px >= rc.right - m.corner_px;
                        let c_top = py < rc.top + m.corner_px;
                        let c_bottom = py >= rc.bottom - m.corner_px;

                        if (near_top && c_left) || (near_left && c_top) {
                            return HTTOPLEFT;
                        }
                        if near_top_right && near_right_top {
                            return HTTOPRIGHT;
                        }
                        if (near_bottom && c_left) || (near_left && c_bottom) {
                            return HTBOTTOMLEFT;
                        }
                        if (near_bottom && c_right) || (near_right && c_bottom) {
                            return HTBOTTOMRIGHT;
                        }
                        if near_left {
                            return HTLEFT;
                        }
                        if near_right {
                            return HTRIGHT;
                        }
                        if near_top {
                            return HTTOP;
                        }
                        if near_bottom {
                            return HTBOTTOM;
                        }
                        return HTCLIENT;
                    }
                }
            }
        }
        WM_APP_WAKE => {
            push_window_event(hwnd as usize, WindowEvent::Wake);
            return 0;
        }
        WM_APP_TRAY => {
            push_window_event(
                hwnd as usize,
                WindowEvent::TrayCallback {
                    msg: (lparam & 0xFFFF) as u32,
                },
            );
            return 0;
        }
        WM_TIMER => {
            push_window_event(hwnd as usize, WindowEvent::Timer { id: wparam });
            return 0;
        }
        WM_ENTERSIZEMOVE => {
            push_window_event(hwnd as usize, WindowEvent::EnterSizeMove);
            return 0;
        }
        WM_EXITSIZEMOVE => {
            push_window_event(hwnd as usize, WindowEvent::ExitSizeMove);
            return 0;
        }
        WM_SIZE => {
            push_window_event(
                hwnd as usize,
                WindowEvent::Size {
                    width: (lparam & 0xFFFF) as i16 as i32,
                    height: ((lparam >> 16) & 0xFFFF) as i16 as i32,
                },
            );
            return 0;
        }
        WM_MOUSEMOVE => {
            push_window_event(
                hwnd as usize,
                WindowEvent::MouseMove {
                    x: (lparam & 0xFFFF) as i16 as i32,
                    y: ((lparam >> 16) & 0xFFFF) as i16 as i32,
                },
            );
            return 0;
        }
        WM_MOUSELEAVE => {
            push_window_event(hwnd as usize, WindowEvent::MouseLeave);
            return 0;
        }
        WM_LBUTTONDOWN => {
            push_window_event(
                hwnd as usize,
                WindowEvent::LButtonDown {
                    x: (lparam & 0xFFFF) as i16 as i32,
                    y: ((lparam >> 16) & 0xFFFF) as i16 as i32,
                },
            );
            return 0;
        }
        WM_LBUTTONUP => {
            push_window_event(
                hwnd as usize,
                WindowEvent::LButtonUp {
                    x: (lparam & 0xFFFF) as i16 as i32,
                    y: ((lparam >> 16) & 0xFFFF) as i16 as i32,
                },
            );
            return 0;
        }
        WM_RBUTTONUP => {
            push_window_event(
                hwnd as usize,
                WindowEvent::RButtonUp {
                    x: (lparam & 0xFFFF) as i16 as i32,
                    y: ((lparam >> 16) & 0xFFFF) as i16 as i32,
                },
            );
            return 0;
        }
        WM_MOUSEWHEEL => {
            push_window_event(
                hwnd as usize,
                WindowEvent::MouseWheel {
                    delta: ((wparam >> 16) & 0xFFFF) as i16,
                },
            );
            return 0;
        }
        WM_KEYDOWN => {
            push_window_event(
                hwnd as usize,
                WindowEvent::KeyDown {
                    vk: (wparam & 0xFFFF) as u16,
                },
            );
            return 0;
        }
        WM_ACTIVATE => {
            push_window_event(
                hwnd as usize,
                WindowEvent::Activate {
                    active: (wparam & 0xFFFF) != 0,
                },
            );
            return 0;
        }
        WM_CTLCOLOREDIT | WM_CTLCOLORSTATIC if !state_ptr.is_null() => {
            if let Some(gdi) = gdi32() {
                // SAFETY: Sets `field` bg/text colors and returns the RAII-owned `edit_bg_brush`.
                unsafe {
                    let state = &*state_ptr;
                    if !state.edit_bg_brush.is_null() {
                        let hdc = wparam as Hdc;
                        edit_gdi32_set_bk_color(hdc, state.edit_bg_colorref);
                        let _ = (gdi.set_text_color)(hdc, state.edit_fg_colorref);
                        return state.edit_bg_brush as Lresult;
                    }
                }
            }
        }
        WM_COMMAND => {
            let code = ((wparam >> 16) & 0xFFFF) as u16;
            if code == EN_CHANGE {
                let id = (wparam & 0xFFFF) as u16;
                push_window_event(hwnd as usize, WindowEvent::EditChanged { id });
                return 0;
            }
        }
        WM_POWERBROADCAST => {
            if wparam == PBT_APMRESUMEAUTOMATIC || wparam == PBT_APMRESUMESUSPEND {
                push_window_event(hwnd as usize, WindowEvent::PowerResume);
                return 1;
            }
        }
        WM_CAPTURECHANGED => {
            push_window_event(hwnd as usize, WindowEvent::CaptureChanged);
            return 0;
        }
        WM_CLOSE => {
            push_window_event(hwnd as usize, WindowEvent::Close);
            return 0;
        }
        _ => {}
    }

    // SAFETY: Delegates unhandled messages to `DefWindowProcW`.
    unsafe { (u.def_window_proc_w)(hwnd, msg, wparam, lparam) }
}
