//! `wnd_proc` dispatch for `Win32Window` (paint & non-client logic live in sibling modules).

use std::sync::OnceLock;

use super::dynload::{user32, Hwnd, Lparam, Lresult, Wparam};
use super::edit_host::{EN_CHANGE, WM_COMMAND, WM_CTLCOLOREDIT, WM_CTLCOLORSTATIC};
use super::events::{push_window_event, WindowEvent};
use super::tray_sys::{register_taskbar_created_msg, WM_APP_TRAY};
use super::window::{WindowState, GWLP_USERDATA, WM_APP_WAKE};
use super::window_proc_nc::{
    handle_wm_dpichanged, handle_wm_getminmaxinfo, handle_wm_ncactivate, handle_wm_nccalcsize,
    handle_wm_nchittest, handle_wm_setcursor, WM_DISPLAYCHANGE, WM_DPICHANGED, WM_GETMINMAXINFO,
    WM_NCACTIVATE, WM_NCCALCSIZE, WM_NCHITTEST, WM_NCPAINT, WM_SETCURSOR,
};
use super::window_proc_paint::{
    handle_wm_ctlcolor, handle_wm_erasebkgnd, handle_wm_paint, WM_ERASEBKGND, WM_PAINT,
};

pub(crate) use super::window_proc_paint::clear_cached_brush;

pub const WM_ACTIVATE: u32 = 0x0006;
pub const WM_KILLFOCUS: u32 = 0x0008;
pub const WM_SIZE: u32 = 0x0005;
pub const WM_CLOSE: u32 = 0x0010;
pub const WM_CONTEXTMENU: u32 = 0x007B;
pub const WM_NCDESTROY: u32 = 0x0082;
pub const WM_SETTINGCHANGE: u32 = 0x001A;
pub const WM_KEYDOWN: u32 = 0x0100;
pub const WM_TIMER: u32 = 0x0113;
pub const WM_MOUSEMOVE: u32 = 0x0200;
pub const WM_LBUTTONDOWN: u32 = 0x0201;
pub const WM_LBUTTONUP: u32 = 0x0202;
pub const WM_LBUTTONDBLCLK: u32 = 0x0203;
pub const WM_RBUTTONUP: u32 = 0x0205;
pub const WM_MOUSEWHEEL: u32 = 0x020A;
pub const WM_ENTERSIZEMOVE: u32 = 0x0231;
pub const WM_EXITSIZEMOVE: u32 = 0x0232;
pub const WM_CAPTURECHANGED: u32 = 0x0215;
pub const WM_POWERBROADCAST: u32 = 0x0218;
pub const PBT_APMRESUMESUSPEND: usize = 0x0007;
pub const PBT_APMRESUMEAUTOMATIC: usize = 0x0012;
pub const WM_MOUSELEAVE: u32 = 0x02A3;
pub const WM_WTSSESSION_CHANGE: u32 = 0x02B1;
pub const WTS_SESSION_UNLOCK: usize = 0x8;

const WM_MOUSEACTIVATE: u32 = 0x0021;
const MA_NOACTIVATE: Lresult = 3;

static TASKBAR_CREATED_MSG: OnceLock<u32> = OnceLock::new();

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
        WM_MOUSEACTIVATE
            if super::window::no_activate_test_mode()
                || (!state_ptr.is_null()
                    // SAFETY: `state_ptr` is verified non-null and owned by `Win32Window` until cleared before `DestroyWindow`.
                    && unsafe { (*state_ptr).no_activate }) =>
        {
            return MA_NOACTIVATE;
        }
        WM_NCCALCSIZE => {
            // SAFETY: Valid `hwnd`, `wparam`, `lparam` from Win32 `WM_NCCALCSIZE`.
            return unsafe { handle_wm_nccalcsize(hwnd, wparam, lparam) };
        }
        WM_NCPAINT => {
            return 0;
        }
        WM_NCACTIVATE => {
            // SAFETY: Returns `1` for non-minimized windows; delegates minimized to `DefWindowProcW`.
            if let Some(res) = unsafe { handle_wm_ncactivate(hwnd) } {
                return res;
            }
        }
        WM_SETCURSOR => {
            // SAFETY: Valid `hwnd`, `wparam`, `lparam` from Win32 `WM_SETCURSOR`.
            if let Some(res) = unsafe { handle_wm_setcursor(hwnd, wparam, lparam) } {
                return res;
            }
        }
        WM_DISPLAYCHANGE => {
            push_window_event(hwnd as usize, WindowEvent::DisplayChanged);
            return 0;
        }
        WM_GETMINMAXINFO if !state_ptr.is_null() && lparam != 0 => {
            // SAFETY: `state_ptr` and `lparam` verified non-null.
            if let Some(res) = unsafe { handle_wm_getminmaxinfo(state_ptr, lparam) } {
                return res;
            }
        }
        WM_PAINT => {
            // SAFETY: Handles `BeginPaint` / `BitBlt` / `EndPaint` cleanly.
            return unsafe { handle_wm_paint(hwnd, u, state_ptr) };
        }
        WM_ERASEBKGND if !state_ptr.is_null() => {
            // SAFETY: `state_ptr` verified non-null.
            return unsafe { handle_wm_erasebkgnd(hwnd, wparam, u, state_ptr) };
        }
        WM_DPICHANGED if lparam != 0 => {
            // SAFETY: `lparam` verified non-null.
            return unsafe { handle_wm_dpichanged(hwnd, wparam, lparam, u, state_ptr) };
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
            // SAFETY: `state_ptr` verified non-null.
            if let Some(hit) = unsafe { handle_wm_nchittest(hwnd, lparam, u, state_ptr) } {
                return hit;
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
        WM_LBUTTONDBLCLK => {
            push_window_event(
                hwnd as usize,
                WindowEvent::LButtonDblClk {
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
        WM_CONTEXTMENU => {
            push_window_event(
                hwnd as usize,
                WindowEvent::ContextMenu {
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
        }
        WM_KILLFOCUS => {
            push_window_event(hwnd as usize, WindowEvent::KillFocus);
        }
        WM_CTLCOLOREDIT | WM_CTLCOLORSTATIC if !state_ptr.is_null() => {
            // SAFETY: `state_ptr` verified non-null.
            if let Some(brush) = unsafe { handle_wm_ctlcolor(wparam, state_ptr) } {
                return brush;
            }
        }
        WM_COMMAND => {
            let code = ((wparam >> 16) & 0xFFFF) as u16;
            let id = (wparam & 0xFFFF) as u16;
            if code == EN_CHANGE {
                push_window_event(hwnd as usize, WindowEvent::EditChanged { id });
                return 0;
            } else if code == 0x0200 {
                // EN_KILLFOCUS: discrete blur event for custom-URL Vault presence refresh.
                push_window_event(hwnd as usize, WindowEvent::EditBlur { id });
                return 0;
            }
        }
        WM_POWERBROADCAST => {
            if wparam == PBT_APMRESUMEAUTOMATIC || wparam == PBT_APMRESUMESUSPEND {
                push_window_event(hwnd as usize, WindowEvent::PowerResume);
                return 1;
            }
        }
        WM_WTSSESSION_CHANGE => {
            if wparam == WTS_SESSION_UNLOCK {
                push_window_event(hwnd as usize, WindowEvent::SessionUnlock);
            }
            return 0;
        }
        WM_CAPTURECHANGED => {
            push_window_event(hwnd as usize, WindowEvent::CaptureChanged);
            return 0;
        }
        WM_CLOSE => {
            push_window_event(hwnd as usize, WindowEvent::Close);
            return 0;
        }
        WM_NCDESTROY => {
            super::window_proc_nc::set_layered_hit_pad(hwnd as usize, None);
        }
        _ => {}
    }

    // SAFETY: Delegates unhandled messages to `DefWindowProcW`.
    unsafe { (u.def_window_proc_w)(hwnd, msg, wparam, lparam) }
}
