//! Supplementary Win32 tray anchor, cursor, icon metric, and CPU time helpers.

use std::ptr;

#[cfg(feature = "bench-harness")]
use super::dynload::GetCurrentProcess;
use super::dynload::Hwnd;
use super::dynload_ui::user32_ui;
#[cfg(feature = "bench-harness")]
use super::dynload_ui::{FileTime, GetProcessTimes};
use super::tray_sys::cursor_pos;

/// Resolve full tray icon rect `(left, top, right, bottom)` via `Shell_NotifyIconGetRect`,
/// falling back to a 32x32 rect centered on `GetCursorPos`.
pub fn tray_anchor_rect(hwnd: Hwnd, uid: u32) -> (i32, i32, i32, i32) {
    #[repr(C)]
    struct NotifyIconIdentifier {
        cb_size: u32,
        hwnd: Hwnd,
        u_id: u32,
        guid: [u8; 16],
    }
    #[repr(C)]
    struct WinRect {
        left: i32,
        top: i32,
        right: i32,
        bottom: i32,
    }
    type GetRectFn = unsafe extern "system" fn(*const NotifyIconIdentifier, *mut WinRect) -> i32;

    if let Some(m) = super::dynload::load_lib("shell32.dll") {
        // SAFETY: Exact Win32 `Shell_NotifyIconGetRect` signature; falls back to cursor pos if absent/failed.
        let func: Option<GetRectFn> =
            unsafe { super::dynload::load_sym(m, b"Shell_NotifyIconGetRect\0") };
        if let Some(f) = func {
            let id = NotifyIconIdentifier {
                cb_size: std::mem::size_of::<NotifyIconIdentifier>() as u32,
                hwnd,
                u_id: uid,
                guid: [0u8; 16],
            };
            let mut rc = WinRect {
                left: 0,
                top: 0,
                right: 0,
                bottom: 0,
            };
            // SAFETY: Valid initialized identifier and output rect.
            let hr = unsafe { f(&id, &mut rc) };
            if hr == 0 && rc.right > rc.left && rc.bottom > rc.top {
                return (rc.left, rc.top, rc.right, rc.bottom);
            }
        }
    }
    let (cx, cy) = cursor_pos();
    (cx - 16, cy - 16, cx + 16, cy + 16)
}

/// Resolve tray right-click menu anchor via `Shell_NotifyIconGetRect` falling back to `GetCursorPos`.
#[allow(dead_code)]
pub fn tray_anchor_point(hwnd: Hwnd, uid: u32) -> (i32, i32) {
    let (_l, t, r, _b) = tray_anchor_rect(hwnd, uid);
    (r, t)
}

/// DPI-aware small icon dimension (`GetSystemMetrics(SM_CXSMICON)`), clamped to `16..=64`.
pub fn small_icon_size_px() -> u32 {
    const SM_CXSMICON: i32 = 49;
    let Some(u) = user32_ui() else {
        return 32;
    };
    // SAFETY: Standard Win32 system metric query.
    let raw = unsafe { (u.get_system_metrics)(SM_CXSMICON) };
    if raw <= 0 {
        32
    } else {
        raw.clamp(16, 64) as u32
    }
}

/// Set the current thread's cursor to a standard Win32 `IDC_*` system cursor.
pub fn set_system_cursor(idc: u16) {
    let Some(u) = user32_ui() else {
        return;
    };
    // SAFETY: Standard `MAKEINTRESOURCEW(idc)` passed to `LoadCursorW(NULL, ...)`, then `SetCursor`.
    unsafe {
        let cur = (u.load_cursor_w)(ptr::null_mut(), idc as usize as *const u16);
        if !cur.is_null() {
            let _ = (u.set_cursor)(cur);
        }
    }
}

/// Return cumulative process CPU time (`kernel + user`) in 100ns units via `GetProcessTimes`.
#[cfg(feature = "bench-harness")]
pub fn process_cpu_time_100ns() -> Option<u64> {
    let mut c = FileTime::default();
    let mut e = FileTime::default();
    let mut k = FileTime::default();
    let mut u = FileTime::default();
    // SAFETY: Queries CPU times for current process pseudo-handle into stack structs.
    let ok = unsafe { GetProcessTimes(GetCurrentProcess(), &mut c, &mut e, &mut k, &mut u) };
    if ok == 0 {
        return None;
    }
    let ft_to_u64 =
        |ft: FileTime| ((ft.dw_high_date_time as u64) << 32) | ft.dw_low_date_time as u64;
    Some(ft_to_u64(k).saturating_add(ft_to_u64(u)))
}
