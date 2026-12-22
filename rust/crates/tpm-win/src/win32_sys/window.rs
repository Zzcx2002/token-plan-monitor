//! Reusable Win32 HWND host supporting:
//! - `WM_ERASEBKGND` solid `surface` fill (eliminates resize white flash),
//! - `WM_DPICHANGED` PerMonitorV2 rect update,
//! - `WM_NCHITTEST` 8-way resize borders + 2px top-right lip,
//! - `WM_APP_WAKE` zero-polling wakeups.

use std::ptr;
use std::sync::OnceLock;

use super::dwm::{apply_window_chrome, dpi_scale_for_window, enable_per_monitor_v2_dpi};
use super::dynload::{user32, GetModuleHandleW, Hdc, Hwnd, Msg, Rect, WndClassExW};
use super::dynload_ui::user32_ui;
use super::window_proc::wnd_proc;
use super::{rgb_to_colorref, to_wide_nul};

pub const WM_APP_WAKE: u32 = 0x8000 + 0x41;
pub(crate) const GWLP_USERDATA: i32 = -21;

const PM_REMOVE: u32 = 0x0001;
const SW_HIDE: i32 = 0;
const SW_SHOWNOACTIVATE: i32 = 4;
const SWP_NOZORDER: u32 = 0x0004;
const SWP_NOACTIVATE: u32 = 0x0010;
const SWP_FRAMECHANGED: u32 = 0x0020;

const WS_POPUP: u32 = 0x8000_0000;
const WS_THICKFRAME: u32 = 0x0004_0000;
const WS_CLIPCHILDREN: u32 = 0x0200_0000;
const WS_EX_TOOLWINDOW: u32 = 0x0000_0080;
const WS_EX_LAYERED: u32 = 0x0008_0000;

const HWND_TOPMOST: Hwnd = -1isize as Hwnd;
const HWND_NOTOPMOST: Hwnd = -2isize as Hwnd;

const CLASS_NAME: &str = "TokenPlanMonitorNativeWindow";
static CLASS_REGISTERED: OnceLock<bool> = OnceLock::new();

#[derive(Clone, Copy)]
pub(crate) struct WindowState {
    pub(crate) surface_colorref: u32,
    pub(crate) resizable: bool,
    pub(crate) dpi_scale: f64,
}

/// Configuration for creating a Win32 host window.
pub struct WindowSpec<'a> {
    pub title: &'a str,
    pub x: i32,
    pub y: i32,
    pub width: i32,
    pub height: i32,
    pub layered: bool,
    pub tool_window: bool,
    pub resizable: bool,
    pub is_dark: bool,
    pub surface_rgb: (u8, u8, u8),
    pub border_rgb: (u8, u8, u8),
    pub small_round: bool,
}

/// RAII Win32 window handle owning its per-window state allocation.
pub struct Win32Window {
    hwnd: Hwnd,
    state_ptr: *mut WindowState,
    layered: bool,
}

impl Win32Window {
    pub fn create(spec: &WindowSpec<'_>) -> Result<Self, String> {
        enable_per_monitor_v2_dpi();
        let u = user32().ok_or_else(|| "failed to load user32.dll".to_string())?;
        ensure_class_registered()?;

        let class_w = to_wide_nul(CLASS_NAME);
        let title_w = to_wide_nul(spec.title);
        // SAFETY: `GetModuleHandleW(NULL)` retrieves the current executable HINSTANCE.
        let hinst = unsafe { GetModuleHandleW(ptr::null()) };

        let mut style = WS_POPUP | WS_CLIPCHILDREN;
        if spec.resizable && !spec.layered {
            style |= WS_THICKFRAME;
        }
        let mut ex_style = 0u32;
        if spec.tool_window {
            ex_style |= WS_EX_TOOLWINDOW;
        }
        if spec.layered {
            ex_style |= WS_EX_LAYERED;
        }

        let mut hwnd = create_raw_hwnd(ex_style, &class_w, &title_w, style, spec, hinst);
        if hwnd.is_null()
            && std::io::Error::last_os_error().raw_os_error() == Some(1407)
            && register_window_class()
        {
            hwnd = create_raw_hwnd(ex_style, &class_w, &title_w, style, spec, hinst);
        }
        if hwnd.is_null() {
            return Err(format!(
                "CreateWindowExW failed: {}",
                std::io::Error::last_os_error()
            ));
        }

        let state = Box::new(WindowState {
            surface_colorref: rgb_to_colorref(spec.surface_rgb),
            resizable: spec.resizable && !spec.layered,
            dpi_scale: dpi_scale_for_window(hwnd),
        });
        let state_ptr = Box::into_raw(state);
        // SAFETY: Stores owned `WindowState` pointer in `GWLP_USERDATA` (freed in `Drop`).
        unsafe {
            (u.set_window_long_ptr_w)(hwnd, GWLP_USERDATA, state_ptr as isize);
        }

        // Layered overlays strictly omit DWMWCP_ROUND / SetWindowRgn.
        if !spec.layered {
            apply_window_chrome(hwnd, spec.is_dark, spec.border_rgb, spec.small_round);
            // SAFETY: Triggers non-client frame recalc after DWM attribute updates.
            unsafe {
                (u.set_window_pos)(
                    hwnd,
                    ptr::null_mut(),
                    0,
                    0,
                    0,
                    0,
                    SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED | 0x0001 | 0x0002,
                );
            }
        }

        Ok(Self {
            hwnd,
            state_ptr,
            layered: spec.layered,
        })
    }

    pub const fn hwnd(&self) -> Hwnd {
        self.hwnd
    }

    pub fn hwnd_key(&self) -> usize {
        self.hwnd as usize
    }

    #[allow(dead_code)]
    pub const fn is_layered(&self) -> bool {
        self.layered
    }

    pub fn show_no_activate(&self) {
        if let Some(u) = user32() {
            // SAFETY: Valid `hwnd` owned by `self`.
            unsafe {
                (u.show_window)(self.hwnd, SW_SHOWNOACTIVATE);
            }
        }
    }

    pub fn hide(&self) {
        if let Some(u) = user32() {
            // SAFETY: Valid `hwnd` owned by `self`.
            unsafe {
                (u.show_window)(self.hwnd, SW_HIDE);
            }
        }
    }

    pub fn resize(&self, width: i32, height: i32) {
        if let Some(u) = user32() {
            // SAFETY: Resizes window without changing z-order, focus, or redundant erase/copy.
            unsafe {
                (u.set_window_pos)(
                    self.hwnd,
                    ptr::null_mut(),
                    0,
                    0,
                    width.max(1),
                    height.max(1),
                    SWP_NOZORDER | SWP_NOACTIVATE | 0x0002 | 0x0008 | 0x0100,
                );
            }
        }
    }

    pub fn set_position(&self, x: i32, y: i32, width: i32, height: i32) {
        if let Some(u) = user32() {
            // SAFETY: Repositions and resizes valid `hwnd` without changing z-order or focus.
            unsafe {
                (u.set_window_pos)(
                    self.hwnd,
                    ptr::null_mut(),
                    x,
                    y,
                    width.max(1),
                    height.max(1),
                    SWP_NOZORDER | SWP_NOACTIVATE,
                );
            }
        }
    }

    pub fn set_topmost(&self, topmost: bool) {
        if let Some(u) = user32() {
            let z = if topmost {
                HWND_TOPMOST
            } else {
                HWND_NOTOPMOST
            };
            // SAFETY: Updates window z-order band without moving, resizing, or activating.
            unsafe {
                (u.set_window_pos)(self.hwnd, z, 0, 0, 0, 0, 0x0001 | 0x0002 | SWP_NOACTIVATE);
            }
        }
    }

    pub fn get_rect(&self) -> (i32, i32, i32, i32) {
        let mut rc = Rect::default();
        if let Some(u) = user32() {
            // SAFETY: Queries window rect for valid `hwnd`.
            unsafe {
                let _ = (u.get_window_rect)(self.hwnd, &mut rc);
            }
        }
        (rc.left, rc.top, rc.right, rc.bottom)
    }

    #[allow(dead_code)]
    pub fn is_visible(&self) -> bool {
        if let Some(u) = user32_ui() {
            // SAFETY: Valid `hwnd` owned by `self`.
            return unsafe { (u.is_window_visible)(self.hwnd) != 0 };
        }
        false
    }

    pub fn set_timer(&self, id: usize, interval_ms: u32) {
        if let Some(u) = user32_ui() {
            // SAFETY: Installs a WM_TIMER tied to `self.hwnd`.
            unsafe {
                let _ = (u.set_timer)(self.hwnd, id, interval_ms.max(16), None);
            }
        }
    }

    pub fn kill_timer(&self, id: usize) {
        if let Some(u) = user32_ui() {
            // SAFETY: Removes timer `id` from `self.hwnd`.
            unsafe {
                let _ = (u.kill_timer)(self.hwnd, id);
            }
        }
    }

    pub fn update_chrome(&self, is_dark: bool, border_rgb: (u8, u8, u8), small_round: bool) {
        if !self.layered {
            apply_window_chrome(self.hwnd, is_dark, border_rgb, small_round);
        }
    }

    pub fn focus(&self) {
        if let Some(u) = user32_ui() {
            // SAFETY: Requests foreground activation for valid `hwnd`.
            unsafe {
                let _ = (u.set_foreground_window)(self.hwnd);
            }
        }
    }

    pub fn dpi_scale(&self) -> f64 {
        dpi_scale_for_window(self.hwnd)
    }

    pub fn get_dc(&self) -> Option<Hdc> {
        let u = user32()?;
        // SAFETY: Valid `hwnd`; caller must pair with `release_dc`.
        let dc = unsafe { (u.get_dc)(self.hwnd) };
        if dc.is_null() {
            None
        } else {
            Some(dc)
        }
    }

    pub fn release_dc(&self, dc: Hdc) {
        if let Some(u) = user32() {
            // SAFETY: Releases DC obtained from `get_dc`.
            unsafe {
                (u.release_dc)(self.hwnd, dc);
            }
        }
    }

    pub fn set_surface_rgb(&self, rgb: (u8, u8, u8)) {
        if !self.state_ptr.is_null() {
            // SAFETY: `self.state_ptr` is uniquely owned by `self` on the UI thread.
            unsafe {
                (*self.state_ptr).surface_colorref = rgb_to_colorref(rgb);
            }
        }
    }
}

impl Drop for Win32Window {
    fn drop(&mut self) {
        if let Some(u) = user32() {
            if !self.hwnd.is_null() {
                // SAFETY: Clears userdata pointer before destroying the window.
                unsafe {
                    (u.set_window_long_ptr_w)(self.hwnd, GWLP_USERDATA, 0);
                    (u.destroy_window)(self.hwnd);
                }
                self.hwnd = ptr::null_mut();
            }
        }
        if !self.state_ptr.is_null() {
            // SAFETY: Reclaims the `Box<WindowState>` allocated in `create`.
            unsafe {
                drop(Box::from_raw(self.state_ptr));
            }
            self.state_ptr = ptr::null_mut();
        }
    }
}

/// Drain pending Win32 messages without blocking.
pub fn pump_messages() {
    let Some(u) = user32() else {
        return;
    };
    let mut msg = Msg {
        hwnd: ptr::null_mut(),
        message: 0,
        wparam: 0,
        lparam: 0,
        time: 0,
        pt: Default::default(),
    };
    // SAFETY: Standard non-blocking Win32 message pump.
    unsafe {
        while (u.peek_message_w)(&mut msg, ptr::null_mut(), 0, 0, PM_REMOVE) != 0 {
            (u.translate_message)(&msg);
            (u.dispatch_message_w)(&msg);
        }
    }
}

fn create_raw_hwnd(
    ex_style: u32,
    class_w: &[u16],
    title_w: &[u16],
    style: u32,
    spec: &WindowSpec<'_>,
    hinst: *mut std::ffi::c_void,
) -> Hwnd {
    let Some(u) = user32() else {
        return ptr::null_mut();
    };
    // SAFETY: Caller ensures window class is registered and UTF-16 slices are NUL-terminated.
    unsafe {
        (u.create_window_ex_w)(
            ex_style,
            class_w.as_ptr(),
            title_w.as_ptr(),
            style,
            spec.x,
            spec.y,
            spec.width.max(1),
            spec.height.max(1),
            ptr::null_mut(),
            ptr::null_mut(),
            hinst,
            ptr::null_mut(),
        )
    }
}

fn ensure_class_registered() -> Result<(), String> {
    let ok = *CLASS_REGISTERED.get_or_init(register_window_class);
    if ok {
        Ok(())
    } else {
        Err("RegisterClassExW failed".to_string())
    }
}

fn register_window_class() -> bool {
    let Some(u) = user32() else {
        return false;
    };
    let class_w = to_wide_nul(CLASS_NAME);
    // SAFETY: Retrieves current executable module handle.
    let hinst = unsafe { GetModuleHandleW(ptr::null()) };
    let wc = WndClassExW {
        cb_size: std::mem::size_of::<WndClassExW>() as u32,
        style: 0,
        lpfn_wnd_proc: Some(wnd_proc),
        cb_cls_extra: 0,
        cb_wnd_extra: 0,
        h_instance: hinst,
        h_icon: ptr::null_mut(),
        h_cursor: ptr::null_mut(),
        hbr_background: ptr::null_mut(),
        lpsz_menu_name: ptr::null(),
        lpsz_class_name: class_w.as_ptr(),
        h_icon_sm: ptr::null_mut(),
    };
    // SAFETY: `wc` and `class_w` remain valid across `RegisterClassExW`.
    unsafe { (u.register_class_ex_w)(&wc) != 0 }
}
