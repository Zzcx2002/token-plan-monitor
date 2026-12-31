#![cfg_attr(not(feature = "bench-harness"), allow(dead_code))]
//! Lazy runtime DLL loaders for M2-B UI, Shell tray, Registry theme, and event-loop APIs.
//! Keeps zero static PE imports of `shell32.dll`, `advapi32.dll`, `user32.dll`, `gdi32.dll`.

use std::ffi::c_void;
use std::sync::OnceLock;

use super::dynload::{
    load_lib, load_sym, Bool, Guid, Handle, Hbitmap, Hicon, Hwnd, Lparam, Lresult, Point, Rect,
    Wparam,
};

#[repr(C)]
#[derive(Clone, Copy)]
pub struct IconInfo {
    pub f_icon: Bool,
    pub x_hotspot: u32,
    pub y_hotspot: u32,
    pub hbm_mask: Hbitmap,
    pub hbm_color: Hbitmap,
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct MonitorInfo {
    pub cb_size: u32,
    pub rc_monitor: Rect,
    pub rc_work: Rect,
    pub dw_flags: u32,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct TrackMouseEventInfo {
    pub cb_size: u32,
    pub dw_flags: u32,
    pub hwnd_track: Hwnd,
    pub dw_hover_time: u32,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct NotifyIconDataW {
    pub cb_size: u32,
    pub hwnd: Hwnd,
    pub u_id: u32,
    pub u_flags: u32,
    pub u_callback_message: u32,
    pub h_icon: Hicon,
    pub sz_tip: [u16; 128],
    pub dw_state: u32,
    pub dw_state_mask: u32,
    pub sz_info: [u16; 256],
    pub u_timeout_or_version: u32,
    pub sz_info_title: [u16; 64],
    pub dw_info_flags: u32,
    pub guid_item: Guid,
    pub h_balloon_icon: Hicon,
}

impl Default for NotifyIconDataW {
    fn default() -> Self {
        Self {
            cb_size: std::mem::size_of::<Self>() as u32,
            hwnd: std::ptr::null_mut(),
            u_id: 0,
            u_flags: 0,
            u_callback_message: 0,
            h_icon: std::ptr::null_mut(),
            sz_tip: [0; 128],
            dw_state: 0,
            dw_state_mask: 0,
            sz_info: [0; 256],
            u_timeout_or_version: 0,
            sz_info_title: [0; 64],
            dw_info_flags: 0,
            guid_item: Guid {
                data1: 0,
                data2: 0,
                data3: 0,
                data4: [0; 8],
            },
            h_balloon_icon: std::ptr::null_mut(),
        }
    }
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct FileTime {
    pub dw_low_date_time: u32,
    pub dw_high_date_time: u32,
}

#[link(name = "kernel32")]
extern "system" {
    pub fn GetProcessTimes(
        h_process: Handle,
        lp_creation_time: *mut FileTime,
        lp_exit_time: *mut FileTime,
        lp_kernel_time: *mut FileTime,
        lp_user_time: *mut FileTime,
    ) -> Bool;
}

pub struct Shell32 {
    pub shell_notify_icon_w: unsafe extern "system" fn(u32, *const NotifyIconDataW) -> Bool,
    pub shell_execute_w: unsafe extern "system" fn(
        Hwnd,
        *const u16,
        *const u16,
        *const u16,
        *const u16,
        i32,
    ) -> isize,
}

static SHELL32: OnceLock<Option<Shell32>> = OnceLock::new();

pub fn shell32() -> Option<&'static Shell32> {
    SHELL32
        .get_or_init(|| {
            let m = load_lib("shell32.dll")?;
            // SAFETY: Exact Win32 `shell32.dll` export signatures.
            unsafe {
                Some(Shell32 {
                    shell_notify_icon_w: load_sym(m, b"Shell_NotifyIconW\0")?,
                    shell_execute_w: load_sym(m, b"ShellExecuteW\0")?,
                })
            }
        })
        .as_ref()
}

/// Lazily open an `https://` URL via `ShellExecuteW` (strictly no-op in tests / non-https).
pub fn open_https_url(hwnd: Hwnd, url: &str) -> bool {
    if !url.starts_with("https://") || cfg!(test) || super::window::no_activate_test_mode() {
        return false;
    }
    let Some(sh) = shell32() else {
        return false;
    };
    let verb = super::to_wide_nul("open");
    let target = super::to_wide_nul(url);
    // SAFETY: `verb` and `target` are NUL-terminated UTF-16 strings; SW_SHOWNORMAL = 1.
    let rc = unsafe {
        (sh.shell_execute_w)(
            hwnd,
            verb.as_ptr(),
            target.as_ptr(),
            std::ptr::null(),
            std::ptr::null(),
            1,
        )
    };
    rc > 32
}

pub struct Advapi32 {
    pub reg_open_key_ex_w:
        unsafe extern "system" fn(isize, *const u16, u32, u32, *mut isize) -> i32,
    pub reg_query_value_ex_w:
        unsafe extern "system" fn(isize, *const u16, *mut u32, *mut u32, *mut u8, *mut u32) -> i32,
    pub reg_close_key: unsafe extern "system" fn(isize) -> i32,
}

static ADVAPI32: OnceLock<Option<Advapi32>> = OnceLock::new();

pub fn advapi32() -> Option<&'static Advapi32> {
    ADVAPI32
        .get_or_init(|| {
            let m = load_lib("advapi32.dll")?;
            // SAFETY: Exact Win32 `advapi32.dll` export signatures.
            unsafe {
                Some(Advapi32 {
                    reg_open_key_ex_w: load_sym(m, b"RegOpenKeyExW\0")?,
                    reg_query_value_ex_w: load_sym(m, b"RegQueryValueExW\0")?,
                    reg_close_key: load_sym(m, b"RegCloseKey\0")?,
                })
            }
        })
        .as_ref()
}

#[allow(dead_code)]
pub struct Gdi32Ui {
    pub create_bitmap: unsafe extern "system" fn(i32, i32, u32, u32, *const c_void) -> Hbitmap,
    pub get_object_w: unsafe extern "system" fn(Handle, i32, *mut c_void) -> i32,
}

static GDI32_UI: OnceLock<Option<Gdi32Ui>> = OnceLock::new();

pub fn gdi32_ui() -> Option<&'static Gdi32Ui> {
    GDI32_UI
        .get_or_init(|| {
            let m = load_lib("gdi32.dll")?;
            // SAFETY: Exact Win32 `gdi32.dll` export signature.
            unsafe {
                Some(Gdi32Ui {
                    create_bitmap: load_sym(m, b"CreateBitmap\0")?,
                    get_object_w: load_sym(m, b"GetObjectW\0")?,
                })
            }
        })
        .as_ref()
}

#[allow(dead_code)]
pub struct User32Ui {
    pub post_message_w: unsafe extern "system" fn(Hwnd, u32, Wparam, Lparam) -> Bool,
    pub msg_wait_for_multiple_objects_ex:
        unsafe extern "system" fn(u32, *const Handle, u32, u32, u32) -> u32,
    pub register_window_message_w: unsafe extern "system" fn(*const u16) -> u32,
    pub set_timer:
        unsafe extern "system" fn(Hwnd, usize, u32, Option<unsafe extern "system" fn()>) -> usize,
    pub kill_timer: unsafe extern "system" fn(Hwnd, usize) -> Bool,
    pub get_cursor_pos: unsafe extern "system" fn(*mut Point) -> Bool,
    pub monitor_from_point: unsafe extern "system" fn(Point, u32) -> Handle,
    pub monitor_from_window: unsafe extern "system" fn(Hwnd, u32) -> Handle,
    pub get_monitor_info_w: unsafe extern "system" fn(Handle, *mut MonitorInfo) -> Bool,
    pub set_foreground_window: unsafe extern "system" fn(Hwnd) -> Bool,
    pub set_focus: unsafe extern "system" fn(Hwnd) -> Hwnd,
    pub track_mouse_event: unsafe extern "system" fn(*mut TrackMouseEventInfo) -> Bool,
    pub create_icon_indirect: unsafe extern "system" fn(*const IconInfo) -> Hicon,
    pub get_icon_info: unsafe extern "system" fn(Hicon, *mut IconInfo) -> Bool,
    pub destroy_icon: unsafe extern "system" fn(Hicon) -> Bool,
    pub get_async_key_state: unsafe extern "system" fn(i32) -> i16,
    pub set_capture: unsafe extern "system" fn(Hwnd) -> Hwnd,
    pub release_capture: unsafe extern "system" fn() -> Bool,
    pub is_window_visible: unsafe extern "system" fn(Hwnd) -> Bool,
    pub is_zoomed: unsafe extern "system" fn(Hwnd) -> Bool,
    pub is_iconic: unsafe extern "system" fn(Hwnd) -> Bool,
    pub get_parent: unsafe extern "system" fn(Hwnd) -> Hwnd,
    pub post_quit_message: unsafe extern "system" fn(i32),
    pub get_system_metrics: unsafe extern "system" fn(i32) -> i32,
    pub get_system_metrics_for_dpi: Option<unsafe extern "system" fn(i32, u32) -> i32>,
    pub client_to_screen: unsafe extern "system" fn(Hwnd, *mut Point) -> Bool,
    pub load_cursor_w: unsafe extern "system" fn(*mut c_void, *const u16) -> *mut c_void,
    pub set_cursor: unsafe extern "system" fn(*mut c_void) -> *mut c_void,
    pub get_cursor: unsafe extern "system" fn() -> *mut c_void,
    pub redraw_window: unsafe extern "system" fn(Hwnd, *const Rect, Handle, u32) -> Bool,
    pub get_update_rect: unsafe extern "system" fn(Hwnd, *mut Rect, Bool) -> Bool,
    pub invalidate_rect: unsafe extern "system" fn(Hwnd, *const Rect, Bool) -> Bool,
    pub validate_rect: unsafe extern "system" fn(Hwnd, *const Rect) -> Bool,
    pub load_image_w: unsafe extern "system" fn(Handle, *const u16, u32, i32, i32, u32) -> Handle,
    pub load_icon_w: unsafe extern "system" fn(Handle, *const u16) -> Hicon,
    pub send_message_w: unsafe extern "system" fn(Hwnd, u32, Wparam, Lparam) -> Lresult,
}

static USER32_UI: OnceLock<Option<User32Ui>> = OnceLock::new();

pub fn user32_ui() -> Option<&'static User32Ui> {
    USER32_UI
        .get_or_init(|| {
            let m = load_lib("user32.dll")?;
            // SAFETY: Exact Win32 `user32.dll` export signatures.
            unsafe {
                Some(User32Ui {
                    post_message_w: load_sym(m, b"PostMessageW\0")?,
                    msg_wait_for_multiple_objects_ex: load_sym(
                        m,
                        b"MsgWaitForMultipleObjectsEx\0",
                    )?,
                    register_window_message_w: load_sym(m, b"RegisterWindowMessageW\0")?,
                    set_timer: load_sym(m, b"SetTimer\0")?,
                    kill_timer: load_sym(m, b"KillTimer\0")?,
                    get_cursor_pos: load_sym(m, b"GetCursorPos\0")?,
                    monitor_from_point: load_sym(m, b"MonitorFromPoint\0")?,
                    monitor_from_window: load_sym(m, b"MonitorFromWindow\0")?,
                    get_monitor_info_w: load_sym(m, b"GetMonitorInfoW\0")?,
                    set_foreground_window: load_sym(m, b"SetForegroundWindow\0")?,
                    set_focus: load_sym(m, b"SetFocus\0")?,
                    track_mouse_event: load_sym(m, b"TrackMouseEvent\0")?,
                    create_icon_indirect: load_sym(m, b"CreateIconIndirect\0")?,
                    get_icon_info: load_sym(m, b"GetIconInfo\0")?,
                    destroy_icon: load_sym(m, b"DestroyIcon\0")?,
                    get_async_key_state: load_sym(m, b"GetAsyncKeyState\0")?,
                    set_capture: load_sym(m, b"SetCapture\0")?,
                    release_capture: load_sym(m, b"ReleaseCapture\0")?,
                    is_window_visible: load_sym(m, b"IsWindowVisible\0")?,
                    is_zoomed: load_sym(m, b"IsZoomed\0")?,
                    is_iconic: load_sym(m, b"IsIconic\0")?,
                    get_parent: load_sym(m, b"GetParent\0")?,
                    post_quit_message: load_sym(m, b"PostQuitMessage\0")?,
                    get_system_metrics: load_sym(m, b"GetSystemMetrics\0")?,
                    get_system_metrics_for_dpi: load_sym(m, b"GetSystemMetricsForDpi\0"),
                    client_to_screen: load_sym(m, b"ClientToScreen\0")?,
                    load_cursor_w: load_sym(m, b"LoadCursorW\0")?,
                    set_cursor: load_sym(m, b"SetCursor\0")?,
                    get_cursor: load_sym(m, b"GetCursor\0")?,
                    redraw_window: load_sym(m, b"RedrawWindow\0")?,
                    get_update_rect: load_sym(m, b"GetUpdateRect\0")?,
                    invalidate_rect: load_sym(m, b"InvalidateRect\0")?,
                    validate_rect: load_sym(m, b"ValidateRect\0")?,
                    load_image_w: load_sym(m, b"LoadImageW\0")?,
                    load_icon_w: load_sym(m, b"LoadIconW\0")?,
                    send_message_w: load_sym(m, b"SendMessageW\0")?,
                })
            }
        })
        .as_ref()
}

const NOTIFY_FOR_THIS_SESSION: u32 = 0;

struct WtsApi32 {
    register: unsafe extern "system" fn(Hwnd, u32) -> Bool,
    unregister: unsafe extern "system" fn(Hwnd) -> Bool,
}

static WTSAPI32: OnceLock<Option<WtsApi32>> = OnceLock::new();

fn wtsapi32() -> Option<&'static WtsApi32> {
    WTSAPI32
        .get_or_init(|| {
            let m = load_lib("wtsapi32.dll")?;
            // SAFETY: Exact Win32 `wtsapi32.dll` export signatures (dynamic load, zero static PE import).
            unsafe {
                Some(WtsApi32 {
                    register: load_sym(m, b"WTSRegisterSessionNotification\0")?,
                    unregister: load_sym(m, b"WTSUnRegisterSessionNotification\0")?,
                })
            }
        })
        .as_ref()
}

pub fn register_session_notification(hwnd: Hwnd) -> bool {
    if hwnd.is_null() {
        return false;
    }
    let Some(wts) = wtsapi32() else {
        return false;
    };
    // SAFETY: `hwnd` is a valid top-level window owned by the caller.
    unsafe { (wts.register)(hwnd, NOTIFY_FOR_THIS_SESSION) != 0 }
}

pub fn unregister_session_notification(hwnd: Hwnd) {
    if hwnd.is_null() {
        return;
    }
    if let Some(wts) = wtsapi32() {
        // SAFETY: Unregisters a previously registered `hwnd`.
        unsafe {
            let _ = (wts.unregister)(hwnd);
        }
    }
}

/// RAII guard unregistering `WM_WTSSESSION_CHANGE` notifications on drop.
pub struct SessionNotificationGuard(Option<Hwnd>);

impl SessionNotificationGuard {
    pub fn register(hwnd: Hwnd) -> Self {
        if register_session_notification(hwnd) {
            Self(Some(hwnd))
        } else {
            Self(None)
        }
    }
}

impl Drop for SessionNotificationGuard {
    fn drop(&mut self) {
        if let Some(hwnd) = self.0.take() {
            unregister_session_notification(hwnd);
        }
    }
}
