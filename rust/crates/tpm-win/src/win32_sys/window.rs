//! Reusable Win32 HWND host supporting:
//! - `WM_ERASEBKGND` solid `surface` fill (eliminates resize white flash),
//! - `WM_DPICHANGED` PerMonitorV2 rect update,
//! - `WM_NCHITTEST` 8-way resize borders + 2px top-right lip,
//! - `WM_APP_WAKE` zero-polling wakeups.

use std::ptr;
use std::sync::OnceLock;

use tpm_core::presentation::resize_hit_metrics;

use super::dwm::{apply_window_chrome, dpi_scale_for_window, enable_per_monitor_v2_dpi};
use super::dynload::{
    gdi32, user32, GetModuleHandleW, Hdc, Hwnd, Lparam, Lresult, Msg, Rect, WndClassExW, Wparam,
};
use super::{rgb_to_colorref, to_wide_nul};

pub const WM_ERASEBKGND: u32 = 0x0014;
pub const WM_NCHITTEST: u32 = 0x0084;
pub const WM_DPICHANGED: u32 = 0x02E0;
pub const WM_APP_WAKE: u32 = 0x8000 + 0x41;

const GWLP_USERDATA: i32 = -21;
const PM_REMOVE: u32 = 0x0001;
#[allow(dead_code)]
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

const HTCLIENT: Lresult = 1;
const HTLEFT: Lresult = 10;
const HTRIGHT: Lresult = 11;
const HTTOP: Lresult = 12;
const HTTOPLEFT: Lresult = 13;
const HTTOPRIGHT: Lresult = 14;
const HTBOTTOM: Lresult = 15;
const HTBOTTOMLEFT: Lresult = 16;
const HTBOTTOMRIGHT: Lresult = 17;

const CLASS_NAME: &str = "TokenPlanMonitorNativeWindow";
static CLASS_REGISTERED: OnceLock<bool> = OnceLock::new();

#[derive(Clone, Copy)]
struct WindowState {
    surface_colorref: u32,
    resizable: bool,
    dpi_scale: f64,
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
    #[allow(dead_code)]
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

        // SAFETY: Window class is registered; strings are NUL-terminated UTF-16.
        let hwnd = unsafe {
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
        };
        if hwnd.is_null() {
            return Err("CreateWindowExW failed".to_string());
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

    #[allow(dead_code)]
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

    #[allow(dead_code)]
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

fn ensure_class_registered() -> Result<(), String> {
    let ok = *CLASS_REGISTERED.get_or_init(|| {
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
        let atom = unsafe { (u.register_class_ex_w)(&wc) };
        atom != 0
    });
    if ok {
        Ok(())
    } else {
        Err("RegisterClassExW failed".to_string())
    }
}

unsafe extern "system" fn wnd_proc(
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

    match msg {
        WM_ERASEBKGND if !state_ptr.is_null() => {
            if let Some(gdi) = gdi32() {
                // SAFETY: Fills client rect with theme `surface` color to prevent white flash.
                unsafe {
                    let hdc = wparam as Hdc;
                    let mut rc = Rect::default();
                    if (u.get_client_rect)(hwnd, &mut rc) != 0 {
                        let brush = (gdi.create_solid_brush)((*state_ptr).surface_colorref);
                        if !brush.is_null() {
                            (u.fill_rect)(hdc, &rc, brush);
                            (gdi.delete_object)(brush);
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
                if !state_ptr.is_null() {
                    let dpi = ((wparam >> 16) & 0xFFFF) as f64;
                    if dpi >= 48.0 {
                        (*state_ptr).dpi_scale = (dpi / 96.0).max(0.75);
                    }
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
                return 0;
            }
        }
        WM_NCHITTEST if !state_ptr.is_null() => {
            // SAFETY: Performs 8-way border hit-test using current DPI metrics.
            unsafe {
                let state = &*state_ptr;
                if state.resizable {
                    let mut rc = Rect::default();
                    if (u.get_window_rect)(hwnd, &mut rc) != 0 {
                        let px = (lparam & 0xFFFF) as i16 as i32;
                        let py = ((lparam >> 16) & 0xFFFF) as i16 as i32;
                        let m = resize_hit_metrics(state.dpi_scale);
                        let near_left = px < rc.left + m.edge_px;
                        let near_right = px >= rc.right - m.edge_px;
                        let near_top = py < rc.top + m.edge_px;
                        let near_bottom = py >= rc.bottom - m.edge_px;
                        let c_left = px < rc.left + m.corner_px;
                        let c_right = px >= rc.right - m.corner_px;
                        let c_top = py < rc.top + m.corner_px;
                        let c_bottom = py >= rc.bottom - m.corner_px;

                        if (near_top && c_left) || (near_left && c_top) {
                            return HTTOPLEFT;
                        }
                        if (near_top && c_right) || (near_right && c_top) {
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
        WM_APP_WAKE => return 0,
        _ => {}
    }

    // SAFETY: Delegates unhandled messages to `DefWindowProcW`.
    unsafe { (u.def_window_proc_w)(hwnd, msg, wparam, lparam) }
}
