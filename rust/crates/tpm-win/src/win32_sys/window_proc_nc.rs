//! Non-client, cursor, DPI, and display-change handlers extracted from `window_proc.rs`.

use std::ptr;

use tpm_core::presentation::resize_hit_metrics;

use super::dynload::{Hwnd, Lparam, Lresult, Rect, User32, Wparam};
use super::dynload_ui::user32_ui;
use super::events::{push_window_event, WindowEvent};
use super::tray_sys::monitor_work_area_for_window;
use super::window::WindowState;

pub const WM_SETCURSOR: u32 = 0x0020;
pub const WM_GETMINMAXINFO: u32 = 0x0024;
pub const WM_DISPLAYCHANGE: u32 = 0x007E;
pub const WM_NCCALCSIZE: u32 = 0x0083;
pub const WM_NCHITTEST: u32 = 0x0084;
pub const WM_DPICHANGED: u32 = 0x02E0;

pub const IDC_ARROW: u16 = 32512;
const SWP_NOZORDER: u32 = 0x0004;
const SWP_NOACTIVATE: u32 = 0x0010;

pub(crate) const HTCLIENT: Lresult = 1;
const HTLEFT: Lresult = 10;
const HTRIGHT: Lresult = 11;
const HTTOP: Lresult = 12;
const HTTOPLEFT: Lresult = 13;
const HTTOPRIGHT: Lresult = 14;
const HTBOTTOM: Lresult = 15;
const HTBOTTOMLEFT: Lresult = 16;
const HTBOTTOMRIGHT: Lresult = 17;

#[repr(C)]
struct MinMaxInfo {
    pt_reserved: (i32, i32),
    pt_max_size: (i32, i32),
    pt_max_position: (i32, i32),
    pt_min_track_size: (i32, i32),
    pt_max_track_size: (i32, i32),
}

#[repr(C)]
struct NcCalcSizeParams {
    rgrc: [Rect; 3],
    lppos: *mut std::ffi::c_void,
}

/// Handle `WM_NCCALCSIZE`: keep `client_rect == window_rect` on normal frameless windows,
/// and clamp maximized windows strictly to the monitor `rcWork` area.
pub(crate) unsafe fn handle_wm_nccalcsize(hwnd: Hwnd, wparam: Wparam, lparam: Lparam) -> Lresult {
    if wparam != 0 && lparam != 0 {
        let zoomed = user32_ui()
            // SAFETY: Queries zoom state for valid `hwnd`.
            .is_some_and(|ui| unsafe { (ui.is_zoomed)(hwnd) != 0 });
        if zoomed {
            let (wl, wt, wr, wb) = monitor_work_area_for_window(hwnd);
            // SAFETY: `wparam != 0` guarantees `lparam` points to mutable `NCCALCSIZE_PARAMS`.
            unsafe {
                let params = &mut *(lparam as *mut NcCalcSizeParams);
                params.rgrc[0] = Rect {
                    left: wl,
                    top: wt,
                    right: wr,
                    bottom: wb,
                };
            }
        }
    }
    0
}

/// Handle `WM_SETCURSOR`: reset cursor to `IDC_ARROW` when pointer enters `HTCLIENT`.
pub(crate) unsafe fn handle_wm_setcursor(
    hwnd: Hwnd,
    wparam: Wparam,
    lparam: Lparam,
) -> Option<Lresult> {
    if (lparam & 0xFFFF) as u32 == HTCLIENT as u32 && wparam == hwnd as usize {
        if let Some(ui) = user32_ui() {
            // SAFETY: `MAKEINTRESOURCEW(IDC_ARROW)` loads the standard system arrow cursor.
            unsafe {
                let cur = (ui.load_cursor_w)(ptr::null_mut(), IDC_ARROW as usize as *const u16);
                if !cur.is_null() {
                    let _ = (ui.set_cursor)(cur);
                }
            }
        }
        return Some(1);
    }
    None
}

/// Handle `WM_GETMINMAXINFO` using per-window DPI-scaled min track sizes.
pub(crate) unsafe fn handle_wm_getminmaxinfo(
    state_ptr: *mut WindowState,
    lparam: Lparam,
) -> Option<Lresult> {
    // SAFETY: Caller verified `state_ptr` and `lparam` are non-null.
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
            return Some(0);
        }
    }
    None
}

/// Handle `WM_DPICHANGED`: update cached DPI scale, resize to Windows' suggested rect, emit event.
pub(crate) unsafe fn handle_wm_dpichanged(
    hwnd: Hwnd,
    wparam: Wparam,
    lparam: Lparam,
    u: &User32,
    state_ptr: *mut WindowState,
) -> Lresult {
    // SAFETY: Caller verified `lparam` points to Windows' suggested `RECT`.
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
    }
    0
}

/// Handle `WM_NCHITTEST` with 8-way DPI-scaled resize borders and 2px top-right lip.
pub(crate) unsafe fn handle_wm_nchittest(
    hwnd: Hwnd,
    lparam: Lparam,
    u: &User32,
    state_ptr: *mut WindowState,
) -> Option<Lresult> {
    // SAFETY: Caller verified `state_ptr` is non-null.
    unsafe {
        let state = &*state_ptr;
        if !state.resizable {
            return None;
        }
        if let Some(ui) = user32_ui() {
            if (ui.is_zoomed)(hwnd) != 0 {
                return Some(HTCLIENT);
            }
        }
        let mut rc = Rect::default();
        if (u.get_window_rect)(hwnd, &mut rc) == 0 {
            return None;
        }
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

        let hit = if (near_top && c_left) || (near_left && c_top) {
            HTTOPLEFT
        } else if near_top_right && near_right_top {
            HTTOPRIGHT
        } else if (near_bottom && c_left) || (near_left && c_bottom) {
            HTBOTTOMLEFT
        } else if (near_bottom && c_right) || (near_right && c_bottom) {
            HTBOTTOMRIGHT
        } else if near_left {
            HTLEFT
        } else if near_right {
            HTRIGHT
        } else if near_top {
            HTTOP
        } else if near_bottom {
            HTBOTTOM
        } else {
            HTCLIENT
        };
        Some(hit)
    }
}
