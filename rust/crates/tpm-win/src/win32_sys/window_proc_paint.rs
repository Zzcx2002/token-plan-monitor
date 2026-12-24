//! `WM_PAINT`, `WM_ERASEBKGND`, and `WM_CTLCOLOR*` handlers extracted from `window_proc.rs`.
//! Retains a non-owning `PaintBacking` slot pointing into the surface's active `DibSurface`
//! (cleared on hide, resize reallocation, and `Drop` via `Weak<Cell<PaintBacking>>`).

use std::ptr;
use std::time::Duration;

use super::dynload::{gdi32, Hbrush, Hdc, Hwnd, Lresult, PaintStruct, Rect, User32, Wparam};
use super::edit_host::edit_gdi32_set_bk_color;
use super::window::WindowState;

pub const WM_PAINT: u32 = 0x000F;
pub const WM_ERASEBKGND: u32 = 0x0014;
const SRCCOPY: u32 = 0x00CC_0020;
const BKMODE_OPAQUE: i32 = 2;
const DC_BRUSH: i32 = 18;

/// Cached DIB backing reference used by `WM_PAINT` to blit `ps.rc_paint` with zero re-render.
#[derive(Clone, Copy)]
pub(crate) struct PaintBacking {
    pub(crate) hdc: Hdc,
    pub(crate) width: i32,
    pub(crate) height: i32,
}

impl Default for PaintBacking {
    fn default() -> Self {
        Self {
            hdc: ptr::null_mut(),
            width: 0,
            height: 0,
        }
    }
}

/// Delete a cached Win32 `HBRUSH` if non-null and clear the slot.
pub(crate) fn clear_cached_brush(brush: &mut Hbrush) {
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

/// Fill `rc` on `hdc` using the zero-allocation stock `DC_BRUSH` (0 GDI handles allocated).
///
/// # Safety
/// `hdc` must be a valid GDI device context handle and `rc` a valid initialized `Rect`.
unsafe fn fill_surface_rect(u: &User32, hdc: Hdc, rc: &Rect, colorref: u32) {
    let Some(gdi) = gdi32() else {
        return;
    };
    // SAFETY: `GetStockObject(DC_BRUSH)` returns a permanent stock brush (never deleted).
    unsafe {
        let brush = (gdi.get_stock_object)(DC_BRUSH);
        if !brush.is_null() {
            let _ = (gdi.set_dc_brush_color)(hdc, colorref);
            let _ = (u.fill_rect)(hdc, rc, brush);
        }
    }
}

/// Handle `WM_PAINT`: `BeginPaint` -> `BitBlt` `ps.rc_paint` from cached DIB -> `EndPaint`.
///
/// # Safety
/// `hwnd` must be valid and `state_ptr`, if non-null, must point to a live mutable `WindowState`.
pub(crate) unsafe fn handle_wm_paint(
    hwnd: Hwnd,
    u: &User32,
    state_ptr: *mut WindowState,
) -> Lresult {
    let mut ps = PaintStruct::default();
    // SAFETY: Paired strictly with `EndPaint(hwnd, &ps)` before returning.
    let paint_dc = unsafe { (u.begin_paint)(hwnd, &mut ps) };
    if !paint_dc.is_null() && !state_ptr.is_null() {
        // SAFETY: `state_ptr` is owned by `Win32Window` and cleared before `DestroyWindow`.
        let state = unsafe { &mut *state_ptr };
        let backing = state.paint_slot.get();
        let has_backing = !backing.hdc.is_null() && backing.width > 0 && backing.height > 0;
        let rc = ps.rc_paint;
        if has_backing {
            let covers_all = rc.left >= 0
                && rc.top >= 0
                && rc.right <= backing.width
                && rc.bottom <= backing.height;
            if !covers_all {
                // SAFETY: Fills any exposed border beyond cached DIB dimensions before blitting.
                unsafe { fill_surface_rect(u, paint_dc, &rc, state.surface_colorref) };
            }
            let x0 = rc.left.max(0);
            let y0 = rc.top.max(0);
            let x1 = rc.right.min(backing.width);
            let y1 = rc.bottom.min(backing.height);
            let bw = x1 - x0;
            let bh = y1 - y0;
            if bw > 0 && bh > 0 {
                if let Some(gdi) = gdi32() {
                    // SAFETY: `backing.hdc` is cleared before DIB reallocation/release/drop.
                    let ok = unsafe {
                        (gdi.bit_blt)(paint_dc, x0, y0, bw, bh, backing.hdc, x0, y0, SRCCOPY)
                    };
                    if ok == 0 {
                        crate::logging::log_warn_rate_limited(
                            "win32",
                            "wm_paint_bitblt",
                            Duration::from_secs(30),
                            &format!(
                                "WM_PAINT BitBlt failed: {}",
                                std::io::Error::last_os_error()
                            ),
                        );
                    }
                }
            }
        } else {
            // SAFETY: No cached DIB yet; fill damaged rect with zero-GDI stock `DC_BRUSH`.
            unsafe { fill_surface_rect(u, paint_dc, &rc, state.surface_colorref) };
        }
    }
    // SAFETY: Matches `BeginPaint` above unconditionally.
    unsafe {
        let _ = (u.end_paint)(hwnd, &ps);
    }
    0
}

/// Handle `WM_ERASEBKGND` using zero-allocation stock `DC_BRUSH` to suppress white resize flash.
///
/// # Safety
/// `hwnd` must be valid, `wparam` must be a valid `HDC`, and `state_ptr` must be a live non-null
/// pointer to `WindowState`.
pub(crate) unsafe fn handle_wm_erasebkgnd(
    hwnd: Hwnd,
    wparam: Wparam,
    u: &User32,
    state_ptr: *mut WindowState,
) -> Lresult {
    // SAFETY: `state_ptr` is valid when non-null.
    let state = unsafe { &mut *state_ptr };
    let backing = state.paint_slot.get();
    let mut rc = Rect::default();
    // SAFETY: Queries client rect for valid `hwnd`.
    if unsafe { (u.get_client_rect)(hwnd, &mut rc) } != 0 {
        let covered = !backing.hdc.is_null()
            && backing.width >= (rc.right - rc.left)
            && backing.height >= (rc.bottom - rc.top);
        if !covered {
            let hdc = wparam as Hdc;
            // SAFETY: Valid `hdc` from `WM_ERASEBKGND` filled via stock `DC_BRUSH`.
            unsafe { fill_surface_rect(u, hdc, &rc, state.surface_colorref) };
        }
    }
    1
}

/// Handle `WM_CTLCOLOREDIT` / `WM_CTLCOLORSTATIC` with explicit `OPAQUE` background mode.
///
/// # Safety
/// `wparam` must be a valid `HDC` and `state_ptr` must be a live non-null pointer to `WindowState`.
pub(crate) unsafe fn handle_wm_ctlcolor(
    wparam: Wparam,
    state_ptr: *mut WindowState,
) -> Option<Lresult> {
    let gdi = gdi32()?;
    // SAFETY: `state_ptr` is valid when non-null; returns RAII-owned `edit_bg_brush`.
    unsafe {
        let state = &*state_ptr;
        if state.edit_bg_brush.is_null() {
            return None;
        }
        let hdc = wparam as Hdc;
        let _ = (gdi.set_bk_mode)(hdc, BKMODE_OPAQUE);
        edit_gdi32_set_bk_color(hdc, state.edit_bg_colorref);
        let _ = (gdi.set_text_color)(hdc, state.edit_fg_colorref);
        Some(state.edit_bg_brush as Lresult)
    }
}
