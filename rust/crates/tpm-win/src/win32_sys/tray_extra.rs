//! Supplementary Win32 tray anchor, cursor, icon metric, and CPU time helpers.

use std::ffi::c_void;
use std::ptr;

#[cfg(feature = "bench-harness")]
use super::dynload::GetCurrentProcess;
#[cfg(test)]
use super::dynload::Hicon;
use super::dynload::{gdi32, BitmapInfo, BitmapInfoHeader, Hbitmap, Hwnd};
use super::dynload_ui::user32_ui;
#[cfg(test)]
use super::dynload_ui::{gdi32_ui, IconInfo};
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

/// Resolve small icon dimension for the monitor hosting tray icon `(hwnd, uid)` (zero static shcore).
pub fn small_icon_size_px_for_tray(hwnd: Hwnd, uid: u32) -> u32 {
    const SM_CXSMICON: i32 = 49;
    let (l, t, r, b) = tray_anchor_rect(hwnd, uid);
    let mut dpi = super::dwm::monitor_dpi_for_point((l + r) / 2, (t + b) / 2);
    if dpi < 48 {
        dpi = super::dwm::dpi_for_window(hwnd);
    }
    if dpi >= 48 {
        if let Some(get_metric) = user32_ui().and_then(|u| u.get_system_metrics_for_dpi) {
            // SAFETY: Valid `SM_CXSMICON` metric query for resolved effective DPI.
            let raw = unsafe { get_metric(SM_CXSMICON, dpi) };
            if raw > 0 {
                return raw.clamp(16, 64) as u32;
            }
        }
    }
    super::tray_sys::small_icon_size_px()
}

/// Create an exact `(width, height)` top-down 32bpp premultiplied BGRA `HBITMAP`
/// (NO `align_up_64` padding, so `hbmColor` matches `hbmMask` strictly for `CreateIconIndirect`).
pub(super) fn create_exact_icon_dib(
    rgba: &[u8],
    width: u32,
    height: u32,
) -> Result<Hbitmap, String> {
    if width == 0 || height == 0 || width > 256 || height > 256 {
        return Err(format!("invalid tray icon size {width}x{height}"));
    }
    let px_count = (width as usize)
        .checked_mul(height as usize)
        .ok_or_else(|| "icon size overflow".to_string())?;
    let byte_len = px_count
        .checked_mul(4)
        .ok_or_else(|| "icon byte len overflow".to_string())?;
    if rgba.len() < byte_len {
        return Err("icon RGBA buffer too short".to_string());
    }
    let gdi = gdi32().ok_or_else(|| "failed to load gdi32.dll".to_string())?;
    // SAFETY: Screen-compatible memory DC used briefly for `CreateDIBSection`.
    let mem_dc = unsafe { (gdi.create_compatible_dc)(ptr::null_mut()) };
    if mem_dc.is_null() {
        return Err("CreateCompatibleDC(icon) failed".to_string());
    }
    let info = BitmapInfo {
        bmi_header: BitmapInfoHeader {
            bi_size: std::mem::size_of::<BitmapInfoHeader>() as u32,
            bi_width: width as i32,
            bi_height: -(height as i32), // top-down exact height
            bi_planes: 1,
            bi_bit_count: 32,
            bi_compression: 0, // BI_RGB
            ..BitmapInfoHeader::default()
        },
        bmi_colors: [Default::default()],
    };
    let mut bits: *mut c_void = ptr::null_mut();
    // SAFETY: `mem_dc` is valid, `info` describes exact 32bpp top-down DIB.
    let hbm = unsafe { (gdi.create_dib_section)(mem_dc, &info, 0, &mut bits, ptr::null_mut(), 0) };
    // SAFETY: Release temporary memory DC unconditionally.
    unsafe {
        (gdi.delete_dc)(mem_dc);
    }
    if hbm.is_null() || bits.is_null() {
        if !hbm.is_null() {
            // SAFETY: Clean up partial bitmap handle.
            unsafe {
                (gdi.delete_object)(hbm);
            }
        }
        return Err("CreateDIBSection(exact icon) failed".to_string());
    }
    // SAFETY: `bits` holds `byte_len` writable bytes owned by `hbm`.
    let dst = unsafe { std::slice::from_raw_parts_mut(bits.cast::<u8>(), byte_len) };
    for (d, s) in dst
        .as_chunks_mut::<4>()
        .0
        .iter_mut()
        .zip(rgba[..byte_len].as_chunks::<4>().0.iter())
    {
        *d = [s[2], s[1], s[0], s[3]];
    }
    Ok(hbm)
}

/// Query `(color_wh, mask_wh)` via `GetIconInfo` + `GetObjectW`, deleting both returned bitmaps.
#[cfg(test)]
pub(crate) fn get_icon_info_sizes(hicon: Hicon) -> Option<((i32, i32), (i32, i32))> {
    #[repr(C)]
    #[derive(Default)]
    struct WinBitmap {
        bm_type: i32,
        bm_width: i32,
        bm_height: i32,
        bm_width_bytes: i32,
        bm_planes: u16,
        bm_bits_pixel: u16,
        bm_bits: *mut c_void,
    }
    let u = user32_ui()?;
    let gdi_ui = gdi32_ui()?;
    let gdi = gdi32()?;
    let mut info = IconInfo {
        f_icon: 0,
        x_hotspot: 0,
        y_hotspot: 0,
        hbm_mask: ptr::null_mut(),
        hbm_color: ptr::null_mut(),
    };
    // SAFETY: Valid `hicon` and initialized output `IconInfo`.
    if unsafe { (u.get_icon_info)(hicon, &mut info) } == 0 {
        return None;
    }
    let mut cbm = WinBitmap::default();
    let mut mbm = WinBitmap::default();
    let sz = std::mem::size_of::<WinBitmap>() as i32;
    // SAFETY: Queries dimensions of returned bitmaps and deletes both unconditionally.
    unsafe {
        let c_ok = !info.hbm_color.is_null()
            && (gdi_ui.get_object_w)(info.hbm_color, sz, (&mut cbm as *mut WinBitmap).cast()) != 0;
        let m_ok = !info.hbm_mask.is_null()
            && (gdi_ui.get_object_w)(info.hbm_mask, sz, (&mut mbm as *mut WinBitmap).cast()) != 0;
        if !info.hbm_color.is_null() {
            let _ = (gdi.delete_object)(info.hbm_color);
        }
        if !info.hbm_mask.is_null() {
            let _ = (gdi.delete_object)(info.hbm_mask);
        }
        (c_ok && m_ok).then_some(((cbm.bm_width, cbm.bm_height), (mbm.bm_width, mbm.bm_height)))
    }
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

/// Set the current thread's cursor to a standard Win32 `IDC_*` system cursor.
#[allow(dead_code)]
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
