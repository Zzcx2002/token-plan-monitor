//! Non-client, cursor, DPI, and display-change handlers extracted from `window_proc.rs`.

use std::ptr;
use std::sync::Mutex;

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
pub const HTTRANSPARENT: Lresult = -1;

#[derive(Debug, Clone, Copy)]
pub(crate) struct LayeredHitPad {
    pub(crate) pad_px: i32,
    pub(crate) radius_px: f32,
}

static LAYERED_HIT_PADS: Mutex<[(usize, i32, f32); 8]> = Mutex::new([(0, 0, 0.0); 8]);

pub(crate) fn set_layered_hit_pad(hwnd_key: usize, cfg: Option<LayeredHitPad>) {
    if hwnd_key == 0 {
        return;
    }
    if let Ok(mut slots) = LAYERED_HIT_PADS.lock() {
        let existing = slots.iter().position(|s| s.0 == hwnd_key);
        match (cfg, existing) {
            (Some(c), Some(i)) => slots[i] = (hwnd_key, c.pad_px, c.radius_px),
            (Some(c), None) => {
                if let Some(i) = slots.iter().position(|s| s.0 == 0) {
                    slots[i] = (hwnd_key, c.pad_px, c.radius_px);
                }
            }
            (None, Some(i)) => slots[i] = (0, 0, 0.0),
            (None, None) => {}
        }
    }
}

pub(crate) fn get_layered_hit_pad(hwnd_key: usize) -> Option<LayeredHitPad> {
    if hwnd_key == 0 {
        return None;
    }
    let slots = LAYERED_HIT_PADS.lock().ok()?;
    slots
        .iter()
        .find(|s| s.0 == hwnd_key)
        .map(|s| LayeredHitPad {
            pad_px: s.1,
            radius_px: s.2,
        })
}

/// Pure hit-test returning `HTTRANSPARENT` inside the outer `pad_px` shadow halo.
pub(crate) fn hit_test_layered_pad(
    px: i32,
    py: i32,
    rc: (i32, i32, i32, i32),
    cfg: LayeredHitPad,
) -> Lresult {
    let cw = (rc.2 - rc.0 - cfg.pad_px * 2).max(0);
    let ch = (rc.3 - rc.1 - cfg.pad_px * 2).max(0);
    if crate::surfaces::layered_shadow::inside_content_rrect(
        px - rc.0,
        py - rc.1,
        cw,
        ch,
        cfg.pad_px,
        cfg.radius_px,
    ) {
        HTCLIENT
    } else {
        HTTRANSPARENT
    }
}
pub const WM_NCPAINT: u32 = 0x0085;
pub const WM_NCACTIVATE: u32 = 0x0086;
pub const WM_DPICHANGED: u32 = 0x02E0;

const SM_CXSIZEFRAME: i32 = 32;
const SM_CYSIZEFRAME: i32 = 33;
const SM_CXPADDEDBORDER: i32 = 92;

pub const IDC_ARROW: u16 = 32512;
pub const IDC_HAND: u16 = 32649;
const SWP_NOZORDER: u32 = 0x0004;
const SWP_NOACTIVATE: u32 = 0x0010;

static CACHED_ARROW_CURSOR: std::sync::OnceLock<usize> = std::sync::OnceLock::new();
static CACHED_HAND_CURSOR: std::sync::OnceLock<usize> = std::sync::OnceLock::new();

pub(crate) fn cached_system_cursor(clickable: bool) -> *mut std::ffi::c_void {
    let ui = match user32_ui() {
        Some(u) => u,
        None => return ptr::null_mut(),
    };
    let slot = if clickable {
        &CACHED_HAND_CURSOR
    } else {
        &CACHED_ARROW_CURSOR
    };
    let id = if clickable { IDC_HAND } else { IDC_ARROW };
    // SAFETY: Standard system shared cursor (`LoadCursorW(NULL, MAKEINTRESOURCEW(id))`)
    // is never destroyed and cached once (`+0 GDI` per frame).
    let raw = *slot.get_or_init(|| unsafe {
        (ui.load_cursor_w)(ptr::null_mut(), id as usize as *const u16) as usize
    });
    raw as *mut std::ffi::c_void
}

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

/// Pure maximized `NCCALCSIZE` inset helper: shrinks `rc` by `frame` and clamps strictly to `work`.
pub(crate) const fn inset_maximized_rect(
    rc: Rect,
    work: (i32, i32, i32, i32),
    frame_x: i32,
    frame_y: i32,
) -> Rect {
    let ov_l = work.0.saturating_sub(rc.left);
    let ov_t = work.1.saturating_sub(rc.top);
    let ov_r = rc.right.saturating_sub(work.2);
    let ov_b = rc.bottom.saturating_sub(work.3);
    let ix = if ov_l > 0 && ov_l < frame_x {
        ov_l
    } else {
        frame_x
    };
    let iy = if ov_t > 0 && ov_t < frame_y {
        ov_t
    } else {
        frame_y
    };
    let ir = if ov_r > 0 && ov_r < frame_x {
        ov_r
    } else {
        frame_x
    };
    let ib = if ov_b > 0 && ov_b < frame_y {
        ov_b
    } else {
        frame_y
    };
    let l = rc.left.saturating_add(ix);
    let t = rc.top.saturating_add(iy);
    let r = rc.right.saturating_sub(ir);
    let b = rc.bottom.saturating_sub(ib);
    Rect {
        left: if l < work.0 { work.0 } else { l },
        top: if t < work.1 { work.1 } else { t },
        right: if r > work.2 { work.2 } else { r },
        bottom: if b > work.3 { work.3 } else { b },
    }
}

/// Handle `WM_NCCALCSIZE`: keep `client_rect == window_rect` (`NC.top == 0`) on normal frameless
/// windows, and inset maximized windows by `SM_CXSIZEFRAME + SM_CXPADDEDBORDER` clamped to `rcWork`.
///
/// # Safety
/// `hwnd` must be a valid window handle; when `wparam != 0`, `lparam` must point to a valid
/// mutable `NCCALCSIZE_PARAMS` struct provided by Win32.
pub(crate) unsafe fn handle_wm_nccalcsize(hwnd: Hwnd, wparam: Wparam, lparam: Lparam) -> Lresult {
    if wparam != 0 && lparam != 0 {
        let zoomed = user32_ui()
            // SAFETY: Queries zoom state for valid `hwnd`.
            .is_some_and(|ui| unsafe { (ui.is_zoomed)(hwnd) != 0 });
        if zoomed {
            let work = monitor_work_area_for_window(hwnd);
            let dpi = super::dwm::dpi_for_window(hwnd);
            let (fx, fy) = if let Some(ui) = user32_ui() {
                let metric = |id: i32| -> i32 {
                    // SAFETY: Standard Win32 DPI-aware system metric query.
                    unsafe {
                        match ui.get_system_metrics_for_dpi {
                            Some(f) => f(id, dpi),
                            None => (ui.get_system_metrics)(id),
                        }
                    }
                };
                let pad = metric(SM_CXPADDEDBORDER).max(0);
                (
                    metric(SM_CXSIZEFRAME).max(0) + pad,
                    metric(SM_CYSIZEFRAME).max(0) + pad,
                )
            } else {
                (0, 0)
            };
            // SAFETY: `wparam != 0` guarantees `lparam` points to mutable `NCCALCSIZE_PARAMS`.
            unsafe {
                let params = &mut *(lparam as *mut NcCalcSizeParams);
                params.rgrc[0] = inset_maximized_rect(params.rgrc[0], work, fx, fy);
            }
        }
    }
    0
}

/// Handle `WM_NCACTIVATE`: suppress classic NC bar repaint when non-minimized (`return 1`),
/// while delegating minimized windows (`IsIconic != 0`) back to `DefWindowProcW`.
///
/// # Safety
/// `hwnd` must be a valid Win32 window handle for the duration of the call.
pub(crate) unsafe fn handle_wm_ncactivate(hwnd: Hwnd) -> Option<Lresult> {
    let iconic = user32_ui()
        // SAFETY: Queries iconic state for valid `hwnd`.
        .is_some_and(|ui| unsafe { (ui.is_iconic)(hwnd) != 0 });
    if iconic {
        None
    } else {
        Some(1)
    }
}

/// Handle `WM_SETCURSOR`: select cached `IDC_ARROW` / `IDC_HAND` when pointer enters `HTCLIENT`.
///
/// # Safety
/// `hwnd` must be a valid Win32 window handle and `wparam`/`lparam` must come from `WM_SETCURSOR`.
#[cfg(test)]
pub(crate) unsafe fn handle_wm_setcursor(
    hwnd: Hwnd,
    wparam: Wparam,
    lparam: Lparam,
) -> Option<Lresult> {
    // SAFETY: Delegates with null `state_ptr` (defaults to `IDC_ARROW`).
    unsafe { handle_wm_setcursor_with_state(hwnd, wparam, lparam, ptr::null_mut()) }
}

/// Handle `WM_SETCURSOR` using `state_ptr.hover_is_clickable` (`+0 GDI` cached system cursor).
///
/// # Safety
/// `hwnd` must be valid, `wparam`/`lparam` from `WM_SETCURSOR`, and `state_ptr` either null or
/// pointing to a live `WindowState`.
pub(crate) unsafe fn handle_wm_setcursor_with_state(
    hwnd: Hwnd,
    wparam: Wparam,
    lparam: Lparam,
    state_ptr: *mut WindowState,
) -> Option<Lresult> {
    if (lparam & 0xFFFF) as u32 == HTCLIENT as u32 && wparam == hwnd as usize {
        // SAFETY: Caller guarantees `state_ptr`, when non-null, is live for this call.
        let clickable = !state_ptr.is_null() && unsafe { (*state_ptr).hover_is_clickable.get() };
        if let Some(ui) = user32_ui() {
            let cur = cached_system_cursor(clickable);
            if !cur.is_null() {
                // SAFETY: `cur` is a valid cached shared system cursor handle.
                unsafe {
                    let _ = (ui.set_cursor)(cur);
                }
            }
        }
        return Some(1);
    }
    None
}

/// Handle `WM_GETMINMAXINFO` using per-window DPI-scaled min track sizes.
///
/// # Safety
/// `state_ptr` must be a valid non-null `WindowState` pointer and `lparam` must point to a valid
/// mutable `MINMAXINFO` struct provided by Win32.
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
///
/// # Safety
/// `hwnd` must be valid, `lparam` must point to a valid `RECT`, and `state_ptr`, if non-null,
/// must point to a live mutable `WindowState`.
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

/// Pure 8-way resize hit-test keeping a 2px lip along the top/header edges so caption &
/// card header buttons never lose clicks to `HTTOP`/`HTLEFT`/`HTRIGHT`.
pub(crate) fn hit_test_resize_border(
    px: i32,
    py: i32,
    rc: (i32, i32, i32, i32),
    scale: f64,
) -> Lresult {
    let m = resize_hit_metrics(scale);
    let header_band_px = (34.0 * scale.max(0.5)).round() as i32;
    let in_header = py < rc.1 + header_band_px;
    let side_lip = if in_header { 2 } else { m.edge_px };
    let near_left = px < rc.0 + side_lip;
    let near_right = px >= rc.2 - side_lip;
    let near_top = py < rc.1 + 2;
    let near_bottom = py >= rc.3 - m.edge_px;
    let c_left = px < rc.0 + m.corner_px;
    let c_right = px >= rc.2 - m.corner_px;
    let c_top = py < rc.1 + m.corner_px;
    let c_bottom = py >= rc.3 - m.corner_px;

    if (near_top && c_left) || (near_left && c_top) {
        HTTOPLEFT
    } else if (near_top && c_right) || (near_right && c_top) {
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
    }
}

/// Handle `WM_NCHITTEST` with 8-way DPI-scaled resize borders and 2px top/header lip.
///
/// # Safety
/// `hwnd` must be valid and `state_ptr` must be a valid non-null pointer to `WindowState`.
pub(crate) unsafe fn handle_wm_nchittest(
    hwnd: Hwnd,
    lparam: Lparam,
    u: &User32,
    state_ptr: *mut WindowState,
) -> Option<Lresult> {
    // SAFETY: Caller verified `state_ptr` is non-null.
    unsafe {
        if let Some(cfg) = get_layered_hit_pad(hwnd as usize) {
            let mut rc = Rect::default();
            if (u.get_window_rect)(hwnd, &mut rc) != 0 {
                let px = (lparam & 0xFFFF) as i16 as i32;
                let py = ((lparam >> 16) & 0xFFFF) as i16 as i32;
                return Some(hit_test_layered_pad(
                    px,
                    py,
                    (rc.left, rc.top, rc.right, rc.bottom),
                    cfg,
                ));
            }
            return None;
        }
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
        Some(hit_test_resize_border(
            px,
            py,
            (rc.left, rc.top, rc.right, rc.bottom),
            state.dpi_scale,
        ))
    }
}
