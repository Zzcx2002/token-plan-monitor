//! Reusable Win32 HWND host supporting:
//! - `WM_ERASEBKGND` solid `surface` fill (eliminates resize white flash),
//! - `WM_DPICHANGED` PerMonitorV2 rect update,
//! - `WM_NCHITTEST` 8-way resize borders + 2px top-right lip,
//! - `WM_APP_WAKE` zero-polling wakeups.

use std::cell::Cell;
use std::ptr;
use std::rc::{Rc, Weak};
use std::time::Duration;

use super::dwm::{apply_window_chrome, dpi_scale_for_window, enable_per_monitor_v2_dpi};
use super::dynload::{gdi32, user32, GetModuleHandleW, Hbrush, Hdc, Hgdiobj, Hwnd, Rect};
use super::dynload_ui::user32_ui;
use super::window_class::ensure_class_registered;
use super::window_proc_paint::PaintBacking;
use super::{rgb_to_colorref, to_wide_nul};

pub use super::window_class::{post_quit_message, pump_messages};
pub const WM_APP_WAKE: u32 = 0x8000 + 0x41;
pub(crate) const GWLP_USERDATA: i32 = -21;
const GWL_EXSTYLE: i32 = -20;

const SW_HIDE: i32 = 0;
const SW_SHOWNORMAL: i32 = 1;
const SW_SHOWMAXIMIZED: i32 = 3;
const SW_SHOWNOACTIVATE: i32 = 4;
const SW_MINIMIZE: i32 = 6;
const SW_RESTORE: i32 = 9;
const SWP_NOZORDER: u32 = 0x0004;
const SWP_NOACTIVATE: u32 = 0x0010;
const SWP_FRAMECHANGED: u32 = 0x0020;

const RDW_INVALIDATE: u32 = 0x0001;
const RDW_ERASE: u32 = 0x0004;
const RDW_ALLCHILDREN: u32 = 0x0080;
const RDW_UPDATENOW: u32 = 0x0100;

const WS_POPUP: u32 = 0x8000_0000;
const WS_THICKFRAME: u32 = 0x0004_0000;
const WS_CLIPCHILDREN: u32 = 0x0200_0000;
const WS_EX_TOPMOST: u32 = 0x0000_0008;
const WS_EX_TOOLWINDOW: u32 = 0x0000_0080;
const WS_EX_LAYERED: u32 = 0x0008_0000;

const CLASS_NAME: &str = "TokenPlanMonitorNativeWindow";
const CLASS_NAME_MAIN: &str = "TokenPlanMonitorMainWindow";

pub(crate) struct WindowState {
    pub(crate) surface_colorref: u32,
    pub(crate) edit_bg_colorref: u32,
    pub(crate) edit_fg_colorref: u32,
    pub(crate) edit_bg_brush: Hbrush,
    pub(crate) paint_slot: Rc<Cell<PaintBacking>>,
    pub(crate) resizable: bool,
    pub(crate) dpi_scale: f64,
    pub(crate) min_w_px: i32,
    pub(crate) min_h_px: i32,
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
        Self::create_with_topmost(spec, false)
    }

    pub fn create_with_topmost(spec: &WindowSpec<'_>, topmost: bool) -> Result<Self, String> {
        enable_per_monitor_v2_dpi();
        let u = user32().ok_or_else(|| "failed to load user32.dll".to_string())?;
        let class_name = if !spec.tool_window {
            CLASS_NAME_MAIN
        } else {
            CLASS_NAME
        };
        ensure_class_registered(class_name, !spec.tool_window)?;

        let class_w = to_wide_nul(class_name);
        let title_w = to_wide_nul(spec.title);
        // SAFETY: `GetModuleHandleW(NULL)` retrieves the current executable HINSTANCE.
        let hinst = unsafe { GetModuleHandleW(ptr::null()) };

        let mut style = WS_POPUP | WS_CLIPCHILDREN;
        if spec.resizable && !spec.layered {
            style |= WS_THICKFRAME;
        }
        let mut ex_style = 0u32;
        if topmost {
            ex_style |= WS_EX_TOPMOST;
        }
        if spec.tool_window {
            ex_style |= WS_EX_TOOLWINDOW;
        }
        if spec.layered {
            ex_style |= WS_EX_LAYERED;
        }

        let hwnd = super::window_class::create_raw_hwnd(
            ex_style,
            &class_w,
            &title_w,
            style,
            spec.x,
            spec.y,
            spec.width,
            spec.height,
            hinst,
        );
        if hwnd.is_null() {
            return Err(format!(
                "CreateWindowExW failed: {}",
                std::io::Error::last_os_error()
            ));
        }

        let (edit_bg_rgb, edit_fg_rgb) = if spec.is_dark {
            ((0x1F, 0x22, 0x29), (0xF5, 0xF7, 0xFA))
        } else {
            ((0xF8, 0xFA, 0xFC), (0x14, 0x17, 0x1F))
        };
        let edit_bg_colorref = rgb_to_colorref(edit_bg_rgb);
        let edit_fg_colorref = rgb_to_colorref(edit_fg_rgb);
        // Allocate `edit_bg_brush` lazily only on windows that host child `EDIT` controls (`set_edit_colors`).
        let edit_bg_brush = ptr::null_mut();

        let state = Box::new(WindowState {
            surface_colorref: rgb_to_colorref(spec.surface_rgb),
            edit_bg_colorref,
            edit_fg_colorref,
            edit_bg_brush,
            paint_slot: Rc::new(Cell::new(PaintBacking::default())),
            resizable: spec.resizable && !spec.layered,
            dpi_scale: dpi_scale_for_window(hwnd),
            min_w_px: 0,
            min_h_px: 0,
        });
        let state_ptr = Box::into_raw(state);
        // SAFETY: Stores owned `WindowState` pointer in `GWLP_USERDATA` (freed in `Drop`).
        unsafe {
            (u.set_window_long_ptr_w)(hwnd, GWLP_USERDATA, state_ptr as isize);
        }

        // Layered overlays strictly omit DWMWCP_ROUND / SetWindowRgn.
        if !spec.layered {
            apply_window_chrome(
                hwnd,
                spec.is_dark,
                spec.surface_rgb,
                spec.border_rgb,
                spec.small_round,
            );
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

    /// Create a dedicated hidden top-level `0x0` `WS_POPUP` owner HWND for tray registration
    /// (NEVER `HWND_MESSAGE`, so broadcast `TaskbarCreated` messages arrive reliably).
    pub fn create_tray_owner() -> Result<Self, String> {
        enable_per_monitor_v2_dpi();
        let u = user32().ok_or_else(|| "failed to load user32.dll".to_string())?;
        let hwnd =
            super::window_class::create_tray_owner_raw(CLASS_NAME, WS_EX_TOOLWINDOW, WS_POPUP)?;
        let state = Box::new(WindowState {
            surface_colorref: 0,
            edit_bg_colorref: 0,
            edit_fg_colorref: 0,
            edit_bg_brush: ptr::null_mut(),
            paint_slot: Rc::new(Cell::new(PaintBacking::default())),
            resizable: false,
            dpi_scale: dpi_scale_for_window(hwnd),
            min_w_px: 0,
            min_h_px: 0,
        });
        let state_ptr = Box::into_raw(state);
        // SAFETY: Stores owned `WindowState` pointer cleared in `Drop`.
        unsafe {
            (u.set_window_long_ptr_w)(hwnd, GWLP_USERDATA, state_ptr as isize);
        }
        Ok(Self {
            hwnd,
            state_ptr,
            layered: false,
        })
    }

    pub(crate) fn paint_slot_weak(&self) -> Option<Weak<Cell<PaintBacking>>> {
        if self.state_ptr.is_null() {
            return None;
        }
        // SAFETY: `self.state_ptr` is owned by `self` on the UI thread.
        unsafe { Some(Rc::downgrade(&(*self.state_ptr).paint_slot)) }
    }

    pub(crate) fn set_paint_backing(&self, hdc: Hdc, width: i32, height: i32) {
        if !self.state_ptr.is_null() {
            // SAFETY: `self.state_ptr` is owned by `self` on the UI thread.
            unsafe {
                (*self.state_ptr)
                    .paint_slot
                    .set(PaintBacking { hdc, width, height });
            }
        }
    }

    pub fn validate_full(&self) {
        if let Some(ui) = user32_ui() {
            // SAFETY: Marks client area valid after a full-surface `BitBlt` so OS does not queue
            // a redundant duplicate `WM_PAINT` + second `BitBlt` on resize.
            unsafe {
                let _ = (ui.validate_rect)(self.hwnd, ptr::null());
            }
        }
    }

    pub fn ex_style(&self) -> isize {
        user32()
            // SAFETY: Queries `GWL_EXSTYLE` for valid `hwnd`.
            .map(|u| unsafe { (u.get_window_long_ptr_w)(self.hwnd, GWL_EXSTYLE) })
            .unwrap_or(0)
    }

    pub fn redraw_all_children(&self) {
        if let Some(ui) = user32_ui() {
            // SAFETY: Forces atomic repaint of parent + child `EDIT` controls after theme flip.
            unsafe {
                let _ = (ui.redraw_window)(
                    self.hwnd,
                    ptr::null(),
                    ptr::null_mut(),
                    RDW_INVALIDATE | RDW_UPDATENOW | RDW_ERASE | RDW_ALLCHILDREN,
                );
            }
        }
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

    pub fn show_activate(&self) {
        if let Some(u) = user32() {
            // SAFETY: Valid `hwnd` owned by `self`.
            unsafe {
                (u.show_window)(self.hwnd, SW_SHOWNORMAL);
            }
        }
    }

    pub fn minimize(&self) {
        if let Some(u) = user32() {
            // SAFETY: Valid `hwnd` owned by `self`.
            unsafe {
                (u.show_window)(self.hwnd, SW_MINIMIZE);
            }
        }
    }

    pub fn maximize(&self) {
        if let Some(u) = user32() {
            // SAFETY: Valid `hwnd` owned by `self`.
            unsafe {
                (u.show_window)(self.hwnd, SW_SHOWMAXIMIZED);
            }
        }
    }

    pub fn restore(&self) {
        if let Some(u) = user32() {
            // SAFETY: Valid `hwnd` owned by `self`.
            unsafe {
                (u.show_window)(self.hwnd, SW_RESTORE);
            }
        }
    }

    pub fn is_maximized(&self) -> bool {
        if let Some(u) = user32_ui() {
            // SAFETY: Valid `hwnd` owned by `self`.
            return unsafe { (u.is_zoomed)(self.hwnd) != 0 };
        }
        false
    }

    pub fn is_minimized(&self) -> bool {
        if let Some(u) = user32_ui() {
            // SAFETY: Valid `hwnd` owned by `self`.
            return unsafe { (u.is_iconic)(self.hwnd) != 0 };
        }
        false
    }

    pub fn set_min_track_size(&self, min_w_px: i32, min_h_px: i32) {
        if !self.state_ptr.is_null() {
            // SAFETY: `self.state_ptr` is uniquely owned by `self` on the UI thread.
            unsafe {
                (*self.state_ptr).min_w_px = min_w_px.max(0);
                (*self.state_ptr).min_h_px = min_h_px.max(0);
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
                    SWP_NOZORDER | SWP_NOACTIVATE | 0x0002 | 0x0008 | 0x0100 | 0x2000,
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
        super::window_class::set_window_topmost(self.hwnd, topmost);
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

    pub fn get_client_size(&self) -> (i32, i32) {
        let mut rc = Rect::default();
        if let Some(u) = user32() {
            // SAFETY: Queries client rect for valid `hwnd`.
            unsafe {
                let _ = (u.get_client_rect)(self.hwnd, &mut rc);
            }
        }
        ((rc.right - rc.left).max(0), (rc.bottom - rc.top).max(0))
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
            let surface_rgb = if !self.state_ptr.is_null() {
                // SAFETY: `self.state_ptr` is uniquely owned on the UI thread.
                let cr = unsafe { (*self.state_ptr).surface_colorref };
                (
                    (cr & 0xFF) as u8,
                    ((cr >> 8) & 0xFF) as u8,
                    ((cr >> 16) & 0xFF) as u8,
                )
            } else {
                (0, 0, 0)
            };
            apply_window_chrome(self.hwnd, is_dark, surface_rgb, border_rgb, small_round);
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
            let next_cr = rgb_to_colorref(rgb);
            // SAFETY: `self.state_ptr` is uniquely owned by `self` on the UI thread.
            unsafe {
                let state = &mut *self.state_ptr;
                if state.surface_colorref != next_cr {
                    state.surface_colorref = next_cr;
                    if !self.layered {
                        let _ = super::dwm::set_caption_color(self.hwnd, rgb);
                    }
                }
            }
        }
    }

    pub fn set_edit_colors(&self, bg_rgb: (u8, u8, u8), fg_rgb: (u8, u8, u8)) {
        if self.state_ptr.is_null() {
            return;
        }
        let bg_cr = rgb_to_colorref(bg_rgb);
        let fg_cr = rgb_to_colorref(fg_rgb);
        // SAFETY: `self.state_ptr` is uniquely owned by `self` on the UI thread.
        unsafe {
            let state = &mut *self.state_ptr;
            if state.edit_bg_colorref != bg_cr || state.edit_bg_brush.is_null() {
                if let Some(g) = gdi32() {
                    if !state.edit_bg_brush.is_null() {
                        let _ = (g.delete_object)(state.edit_bg_brush as Hgdiobj);
                    }
                    state.edit_bg_brush = (g.create_solid_brush)(bg_cr);
                    if state.edit_bg_brush.is_null() {
                        crate::logging::log_warn_rate_limited(
                            "win32",
                            "create_edit_brush",
                            Duration::from_secs(30),
                            &format!(
                                "CreateSolidBrush(edit=0x{bg_cr:06X}) failed: {}",
                                std::io::Error::last_os_error()
                            ),
                        );
                    }
                }
            }
            state.edit_bg_colorref = bg_cr;
            state.edit_fg_colorref = fg_cr;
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
            // SAFETY: Reclaims owned `edit_bg_brush` and `Box<WindowState>` created in `create`.
            unsafe {
                let mut state = Box::from_raw(self.state_ptr);
                super::window_proc::clear_cached_brush(&mut state.edit_bg_brush);
                drop(state);
            }
            self.state_ptr = ptr::null_mut();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn post_quit_message_propagates_through_pump_messages() {
        let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        // Drain any stale queued messages first.
        let _ = pump_messages();
        post_quit_message(0);
        assert!(pump_messages(), "pump_messages must report WM_QUIT");
        assert!(!pump_messages(), "WM_QUIT must not repeat once consumed");
    }
}
