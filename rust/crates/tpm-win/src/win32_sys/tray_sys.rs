//! Win32 system tray (`Shell_NotifyIconW`), RAII `HICON` lifecycle (`DestroyIcon`),
//! `AppsUseLightTheme` registry detection, monitor work-area helpers, `GetProcessTimes`,
//! and zero-polling `MsgWaitForMultipleObjectsEx` wait helper.

use std::ptr;

use super::dib::DibSurface;
#[cfg(feature = "bench-harness")]
use super::dynload::GetCurrentProcess;
use super::dynload::{Hicon, Hwnd, Point};
use super::dynload_ui::{
    advapi32, gdi32_ui, shell32, user32_ui, IconInfo, MonitorInfo, NotifyIconDataW,
    TrackMouseEventInfo,
};
#[cfg(feature = "bench-harness")]
use super::dynload_ui::{FileTime, GetProcessTimes};
use super::to_wide_nul;
use super::window::WM_APP_WAKE;

const NIM_ADD: u32 = 0x0000_0000;
const NIM_MODIFY: u32 = 0x0000_0001;
const NIM_DELETE: u32 = 0x0000_0002;
const NIF_MESSAGE: u32 = 0x0000_0001;
const NIF_ICON: u32 = 0x0000_0002;
const NIF_TIP: u32 = 0x0000_0004;
#[allow(dead_code)]
const NIF_INFO: u32 = 0x0000_0010;
#[allow(dead_code)]
const NIIF_INFO: u32 = 0x0000_0001;
#[allow(dead_code)]
const NIIF_WARNING: u32 = 0x0000_0002;

const HKEY_CURRENT_USER: isize = -2147483647; // 0x80000001
const KEY_READ: u32 = 0x20019;
const REG_DWORD: u32 = 4;

const MONITOR_DEFAULTTONEAREST: u32 = 2;
const TME_LEAVE: u32 = 0x0000_0002;
const QS_ALLINPUT: u32 = 0x04FF;
const MWMO_INPUTAVAILABLE: u32 = 0x0004;
const WAIT_OBJECT_0: u32 = 0;
const WAIT_TIMEOUT: u32 = 0x0000_0102;

pub const WM_APP_TRAY: u32 = 0x8000 + 0x42;

/// Owned Win32 `HICON` strictly released via `DestroyIcon` on drop.
pub struct OwnedIcon(Hicon);

impl OwnedIcon {
    pub const fn raw(&self) -> Hicon {
        self.0
    }
}

impl Drop for OwnedIcon {
    fn drop(&mut self) {
        if !self.0.is_null() {
            if let Some(u) = user32_ui() {
                // SAFETY: `self.0` was created by `CreateIconIndirect` and destroyed once here.
                unsafe {
                    (u.destroy_icon)(self.0);
                }
            }
            self.0 = ptr::null_mut();
        }
    }
}

/// Convert premultiplied RGBA pixels into an owned 32bpp Win32 `HICON`.
/// Immediately deletes temporary color and mask bitmaps after `CreateIconIndirect` copies them.
pub fn create_hicon_from_rgba(rgba: &[u8], width: u32, height: u32) -> Result<OwnedIcon, String> {
    let gdi_ui = gdi32_ui().ok_or_else(|| "failed to load gdi32 CreateBitmap".to_string())?;
    let u = user32_ui().ok_or_else(|| "failed to load user32 icon APIs".to_string())?;
    let mut dib = DibSurface::new(width, height)?;
    dib.copy_from_rgba_premul_strided(rgba, width, width, height);

    let mask_stride = (width as usize).div_ceil(8).div_ceil(2) * 2;
    let mask_bytes = vec![0u8; mask_stride * height as usize];
    // SAFETY: Creates a temporary 1bpp monochrome mask bitmap with zeroed bits (alpha controls transparency).
    let mask_bmp = unsafe {
        (gdi_ui.create_bitmap)(
            width as i32,
            height as i32,
            1,
            1,
            mask_bytes.as_ptr().cast(),
        )
    };
    if mask_bmp.is_null() {
        return Err("CreateBitmap(mask) failed".to_string());
    }

    let color_bmp = dib.hbitmap();
    let info = IconInfo {
        f_icon: 1,
        x_hotspot: 0,
        y_hotspot: 0,
        hbm_mask: mask_bmp,
        hbm_color: color_bmp,
    };
    // SAFETY: `info` points to valid mask and 32bpp color bitmaps; `CreateIconIndirect` copies both.
    let hicon = unsafe { (u.create_icon_indirect)(&info) };
    if let Some(gdi) = super::dynload::gdi32() {
        // SAFETY: Always delete temporary mask bitmap regardless of `CreateIconIndirect` outcome.
        unsafe {
            (gdi.delete_object)(mask_bmp);
        }
    }
    if hicon.is_null() {
        return Err("CreateIconIndirect failed".to_string());
    }
    Ok(OwnedIcon(hicon))
}

/// Copy UTF-16 code units safely into a fixed NUL-terminated buffer (never splits surrogate pairs).
pub fn copy_utf16_truncated(dst: &mut [u16], text: &str) {
    dst.fill(0);
    if dst.is_empty() {
        return;
    }
    let max_units = dst.len() - 1;
    let mut written = 0usize;
    let mut buf = [0u16; 2];
    for ch in text.chars() {
        let encoded = ch.encode_utf16(&mut buf);
        if written + encoded.len() > max_units {
            break;
        }
        dst[written..written + encoded.len()].copy_from_slice(encoded);
        written += encoded.len();
    }
}

/// Low-level Win32 `Shell_NotifyIconW` handle.
pub struct Win32TrayHandle {
    hwnd: Hwnd,
    uid: u32,
    added: bool,
    current_icon: Option<OwnedIcon>,
}

impl Win32TrayHandle {
    pub const fn new(hwnd: Hwnd, uid: u32) -> Self {
        Self {
            hwnd,
            uid,
            added: false,
            current_icon: None,
        }
    }

    pub fn add_or_update(&mut self, icon: OwnedIcon, tip: &str) -> Result<(), String> {
        let sh = shell32().ok_or_else(|| "failed to load shell32.dll".to_string())?;
        let mut data = NotifyIconDataW {
            hwnd: self.hwnd,
            u_id: self.uid,
            u_flags: NIF_MESSAGE | NIF_ICON | NIF_TIP,
            u_callback_message: WM_APP_TRAY,
            h_icon: icon.raw(),
            ..NotifyIconDataW::default()
        };
        copy_utf16_truncated(&mut data.sz_tip, tip);
        let msg = if self.added { NIM_MODIFY } else { NIM_ADD };
        // SAFETY: `data` has exact `cb_size`, valid `hwnd`, and valid `h_icon` alive across call.
        let mut ok = unsafe { (sh.shell_notify_icon_w)(msg, &data) };
        if ok == 0 && self.added {
            // Taskbar may have been recreated without delivering TaskbarCreated yet: retry NIM_ADD once.
            // SAFETY: Same valid `NotifyIconDataW` payload retried with `NIM_ADD`.
            ok = unsafe { (sh.shell_notify_icon_w)(NIM_ADD, &data) };
            if ok == 0 {
                self.added = false;
                return Err(format!(
                    "Shell_NotifyIconW(NIM_MODIFY + NIM_ADD recovery) failed: {}",
                    std::io::Error::last_os_error()
                ));
            }
        } else if ok == 0 {
            return Err(format!(
                "Shell_NotifyIconW(NIM_ADD) failed: {}",
                std::io::Error::last_os_error()
            ));
        }
        // Replacing `self.current_icon` automatically calls `DestroyIcon` on the previous HICON.
        self.current_icon = Some(icon);
        self.added = true;
        Ok(())
    }

    #[allow(dead_code)]
    pub fn show_balloon(&mut self, title: &str, body: &str, warning: bool) -> Result<(), String> {
        if !self.added {
            return Ok(());
        }
        let sh = shell32().ok_or_else(|| "failed to load shell32.dll".to_string())?;
        let mut data = NotifyIconDataW {
            hwnd: self.hwnd,
            u_id: self.uid,
            u_flags: NIF_INFO,
            dw_info_flags: if warning { NIIF_WARNING } else { NIIF_INFO },
            ..NotifyIconDataW::default()
        };
        copy_utf16_truncated(&mut data.sz_info_title, title);
        copy_utf16_truncated(&mut data.sz_info, body);
        // SAFETY: `data` is initialized with valid `hwnd` and NUL-terminated UTF-16 buffers.
        let ok = unsafe { (sh.shell_notify_icon_w)(NIM_MODIFY, &data) };
        if ok == 0 {
            if let Some(icon) = self.current_icon.as_ref() {
                let mut readd = NotifyIconDataW {
                    hwnd: self.hwnd,
                    u_id: self.uid,
                    u_flags: NIF_MESSAGE | NIF_ICON | NIF_INFO,
                    u_callback_message: WM_APP_TRAY,
                    h_icon: icon.raw(),
                    dw_info_flags: if warning { NIIF_WARNING } else { NIIF_INFO },
                    ..NotifyIconDataW::default()
                };
                copy_utf16_truncated(&mut readd.sz_info_title, title);
                copy_utf16_truncated(&mut readd.sz_info, body);
                // SAFETY: Re-registers icon with balloon after taskbar loss.
                let ok2 = unsafe { (sh.shell_notify_icon_w)(NIM_ADD, &readd) };
                if ok2 == 0 {
                    self.added = false;
                    return Err(format!(
                        "Shell_NotifyIconW(NIM_INFO modify + NIM_ADD recovery) failed: {}",
                        std::io::Error::last_os_error()
                    ));
                }
                return Ok(());
            }
            return Err(format!(
                "Shell_NotifyIconW(NIM_INFO modify) failed: {}",
                std::io::Error::last_os_error()
            ));
        }
        Ok(())
    }

    pub fn update_tip(&mut self, tip: &str) -> Result<(), String> {
        if !self.added {
            return Ok(());
        }
        let sh = shell32().ok_or_else(|| "failed to load shell32.dll".to_string())?;
        let mut data = NotifyIconDataW {
            hwnd: self.hwnd,
            u_id: self.uid,
            u_flags: NIF_TIP,
            ..NotifyIconDataW::default()
        };
        copy_utf16_truncated(&mut data.sz_tip, tip);
        // SAFETY: `data` has valid `hwnd`, `uid`, and NUL-terminated UTF-16 `sz_tip`.
        let ok = unsafe { (sh.shell_notify_icon_w)(NIM_MODIFY, &data) };
        if ok == 0 {
            return Err(format!(
                "Shell_NotifyIconW(NIM_MODIFY NIF_TIP) failed: {}",
                std::io::Error::last_os_error()
            ));
        }
        Ok(())
    }

    pub fn mark_taskbar_recreated(&mut self) {
        self.added = false;
    }

    pub fn remove(&mut self) {
        if self.added {
            if let Some(sh) = shell32() {
                let data = NotifyIconDataW {
                    hwnd: self.hwnd,
                    u_id: self.uid,
                    ..NotifyIconDataW::default()
                };
                // SAFETY: Deletes registered tray icon matching `(hwnd, uid)`.
                unsafe {
                    let _ = (sh.shell_notify_icon_w)(NIM_DELETE, &data);
                }
            }
            self.added = false;
        }
        self.current_icon = None;
    }
}

impl Drop for Win32TrayHandle {
    fn drop(&mut self) {
        self.remove();
    }
}

/// Detect Windows app light/dark theme via lazy `advapi32.dll` (`AppsUseLightTheme`).
/// Returns `Some(true)` for Light mode, `Some(false)` for Dark mode.
pub fn read_system_apps_use_light_theme() -> Option<bool> {
    let adv = advapi32()?;
    let subkey = to_wide_nul(r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize");
    let value_name = to_wide_nul("AppsUseLightTheme");
    let mut hkey: isize = 0;
    // SAFETY: Valid NUL-terminated UTF-16 registry key name and read-only access mask.
    let status = unsafe {
        (adv.reg_open_key_ex_w)(HKEY_CURRENT_USER, subkey.as_ptr(), 0, KEY_READ, &mut hkey)
    };
    if status != 0 || hkey == 0 {
        return None;
    }
    let mut val_type: u32 = 0;
    let mut data: u32 = 1;
    let mut data_len: u32 = std::mem::size_of::<u32>() as u32;
    // SAFETY: Reads a 4-byte DWORD value from open read-only `hkey`, then closes it unconditionally.
    let q_status = unsafe {
        let s = (adv.reg_query_value_ex_w)(
            hkey,
            value_name.as_ptr(),
            ptr::null_mut(),
            &mut val_type,
            (&mut data as *mut u32).cast::<u8>(),
            &mut data_len,
        );
        (adv.reg_close_key)(hkey);
        s
    };
    if q_status == 0 && val_type == REG_DWORD {
        Some(data != 0)
    } else {
        None
    }
}

/// Outcome of a zero-polling `MsgWaitForMultipleObjectsEx` wait.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum WaitOutcome {
    EventSignaled,
    MessagesReady,
    Timeout,
    Failed,
}

/// Zero-polling wait for either Win32 window messages or the SingleInstance Raise Event.
pub fn wait_for_messages_or_event(event_handle: Option<usize>, timeout_ms: u32) -> WaitOutcome {
    let Some(u) = user32_ui() else {
        return WaitOutcome::Failed;
    };
    let mut handles = [ptr::null_mut(); 1];
    let count = if let Some(raw) = event_handle {
        handles[0] = raw as *mut std::ffi::c_void;
        1u32
    } else {
        0u32
    };
    // SAFETY: `handles` slice matches `count` and remains valid during wait.
    let status = unsafe {
        (u.msg_wait_for_multiple_objects_ex)(
            count,
            if count > 0 {
                handles.as_ptr()
            } else {
                ptr::null()
            },
            timeout_ms,
            QS_ALLINPUT,
            MWMO_INPUTAVAILABLE,
        )
    };
    if count > 0 && status == WAIT_OBJECT_0 {
        WaitOutcome::EventSignaled
    } else if status == WAIT_OBJECT_0 + count {
        WaitOutcome::MessagesReady
    } else if status == WAIT_TIMEOUT {
        WaitOutcome::Timeout
    } else {
        WaitOutcome::Failed
    }
}

#[allow(dead_code)]
pub fn post_wake(hwnd: Hwnd) -> bool {
    let Some(u) = user32_ui() else {
        return false;
    };
    // SAFETY: Posts custom `WM_APP_WAKE` message to target window handle.
    unsafe { (u.post_message_w)(hwnd, WM_APP_WAKE, 0, 0) != 0 }
}

/// Thread-safe `usize` HWND key wrapper for `#![forbid(unsafe_code)]` background workers.
pub fn post_wake_key(hwnd_key: usize) -> bool {
    if hwnd_key == 0 {
        return false;
    }
    post_wake(hwnd_key as Hwnd)
}

pub fn register_taskbar_created_msg() -> u32 {
    let Some(u) = user32_ui() else {
        return 0;
    };
    let name = to_wide_nul("TaskbarCreated");
    // SAFETY: Valid NUL-terminated UTF-16 message name.
    unsafe { (u.register_window_message_w)(name.as_ptr()) }
}

pub fn cursor_pos_checked() -> Option<(i32, i32)> {
    let u = user32_ui()?;
    let mut pt = Point::default();
    // SAFETY: `pt` is valid stack storage.
    let ok = unsafe { (u.get_cursor_pos)(&mut pt) };
    (ok != 0).then_some((pt.x, pt.y))
}

pub fn cursor_pos() -> (i32, i32) {
    cursor_pos_checked().unwrap_or((0, 0))
}

/// Resolve tray right-click menu anchor via `Shell_NotifyIconGetRect` falling back to `GetCursorPos`.
pub fn tray_anchor_point(hwnd: Hwnd, uid: u32) -> (i32, i32) {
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
                return (rc.right, rc.top);
            }
        }
    }
    cursor_pos()
}

pub fn capture_mouse(hwnd: Hwnd) {
    if let Some(u) = user32_ui() {
        // SAFETY: Valid `hwnd` owned by UI thread.
        unsafe {
            let _ = (u.set_capture)(hwnd);
        }
    }
}

pub fn release_mouse_capture() {
    if let Some(u) = user32_ui() {
        // SAFETY: Releases mouse capture owned by UI thread.
        unsafe {
            let _ = (u.release_capture)();
        }
    }
}

pub fn monitor_work_area_for_point(x: i32, y: i32) -> (i32, i32, i32, i32) {
    let Some(u) = user32_ui() else {
        return (0, 0, 1920, 1040);
    };
    // SAFETY: Standard nearest-monitor work area query.
    unsafe {
        let hmon = (u.monitor_from_point)(Point { x, y }, MONITOR_DEFAULTTONEAREST);
        let mut mi = MonitorInfo {
            cb_size: std::mem::size_of::<MonitorInfo>() as u32,
            ..MonitorInfo::default()
        };
        if !hmon.is_null() && (u.get_monitor_info_w)(hmon, &mut mi) != 0 {
            (
                mi.rc_work.left,
                mi.rc_work.top,
                mi.rc_work.right,
                mi.rc_work.bottom,
            )
        } else {
            (0, 0, 1920, 1040)
        }
    }
}

/// Query effective DPI (`MDT_EFFECTIVE_DPI = 0`) of the monitor containing `(x, y)`.
pub fn monitor_dpi_for_point(x: i32, y: i32) -> u32 {
    super::dwm::monitor_dpi_for_point(x, y)
}

pub fn monitor_work_area_for_window(hwnd: Hwnd) -> (i32, i32, i32, i32) {
    let Some(u) = user32_ui() else {
        return (0, 0, 1920, 1040);
    };
    // SAFETY: Queries monitor nearest to `hwnd`.
    unsafe {
        let hmon = (u.monitor_from_window)(hwnd, MONITOR_DEFAULTTONEAREST);
        let mut mi = MonitorInfo {
            cb_size: std::mem::size_of::<MonitorInfo>() as u32,
            ..MonitorInfo::default()
        };
        if !hmon.is_null() && (u.get_monitor_info_w)(hmon, &mut mi) != 0 {
            (
                mi.rc_work.left,
                mi.rc_work.top,
                mi.rc_work.right,
                mi.rc_work.bottom,
            )
        } else {
            (0, 0, 1920, 1040)
        }
    }
}

pub fn track_mouse_leave(hwnd: Hwnd) {
    if let Some(u) = user32_ui() {
        let mut tme = TrackMouseEventInfo {
            cb_size: std::mem::size_of::<TrackMouseEventInfo>() as u32,
            dw_flags: TME_LEAVE,
            hwnd_track: hwnd,
            dw_hover_time: 0,
        };
        // SAFETY: `tme` is valid initialized stack struct.
        unsafe {
            let _ = (u.track_mouse_event)(&mut tme);
        }
    }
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
