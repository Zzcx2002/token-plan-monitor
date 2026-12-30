//! Reusable Win32 HWND host supporting:
//! - `WM_ERASEBKGND` solid `surface` fill (eliminates resize white flash),
//! - `WM_DPICHANGED` PerMonitorV2 rect update,
//! - `WM_NCHITTEST` 8-way resize borders + 2px top-right lip,
//! - `WM_APP_WAKE` zero-polling wakeups.

use std::cell::Cell;
use std::ptr;
use std::rc::{Rc, Weak};

use super::dwm::{apply_window_chrome, dpi_scale_for_window, enable_per_monitor_v2_dpi};
use super::dynload::{user32, GetModuleHandleW, Hbrush, Hdc, Hwnd};
use super::dynload_ui::user32_ui;
use super::window_class::ensure_class_registered;
use super::window_proc_paint::PaintBacking;
use super::{rgb_to_colorref, to_wide_nul};

#[cfg(any(test, feature = "bench-harness"))]
pub use super::window_class::pump_messages;
pub use super::window_class::{post_quit_message, pump_messages_with_modal_resize};
pub const WM_APP_WAKE: u32 = 0x8000 + 0x41;
pub(crate) const GWLP_USERDATA: i32 = -21;
const GWL_STYLE: i32 = -16;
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
const WS_MAXIMIZE: u32 = 0x0100_0000;
const WS_CLIPCHILDREN: u32 = 0x0200_0000;
const WS_EX_TOPMOST: u32 = 0x0000_0008;
const WS_EX_TOOLWINDOW: u32 = 0x0000_0080;
const WS_EX_LAYERED: u32 = 0x0008_0000;
const WS_EX_NOACTIVATE: u32 = 0x0800_0000;

/// Single source of truth for non-activating, non-focus-stealing test/bench/snapshot windows.
pub(crate) fn no_activate_test_mode() -> bool {
    #[cfg(test)]
    {
        true
    }
    #[cfg(not(test))]
    {
        static ENABLED: std::sync::OnceLock<bool> = std::sync::OnceLock::new();
        *ENABLED.get_or_init(|| {
            std::env::var_os("TPM_TEST_NO_ACTIVATE").is_some_and(|v| v == "1")
                || std::env::args().skip(1).any(|a| {
                    let s = a.as_str();
                    #[cfg(feature = "bench-harness")]
                    if matches!(
                        s,
                        "--m2-telemetry" | "--m3-telemetry" | "--scroll-bench" | "--render-bench"
                    ) {
                        return true;
                    }
                    #[cfg(feature = "ui-snapshot")]
                    if matches!(s, "--ui-snapshot" | "--export-ui-snapshots") {
                        return true;
                    }
                    s == "--no-activate"
                })
        })
    }
}

const CLASS_NAME: &str = "TokenPlanMonitorNativeWindow";
const CLASS_NAME_MAIN: &str = "TokenPlanMonitorMainWindow";

pub(crate) struct WindowState {
    pub(crate) surface_colorref: u32,
    pub(crate) edit_bg_colorref: u32,
    pub(crate) edit_fg_colorref: u32,
    pub(crate) edit_bg_brush: Hbrush,
    pub(crate) edit_is_dark: bool,
    pub(crate) no_activate: bool,
    pub(crate) paint_slot: Rc<Cell<PaintBacking>>,
    pub(crate) resizable: bool,
    pub(crate) dpi_scale: f64,
    pub(crate) min_w_px: i32,
    pub(crate) min_h_px: i32,
    pub(crate) normal_rect: Cell<Option<(i32, i32, i32, i32)>>,
    pub(crate) hover_is_clickable: Cell<bool>,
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
    pub(super) hwnd: Hwnd,
    pub(super) state_ptr: *mut WindowState,
    pub(super) layered: bool,
    pub(super) no_activate: bool,
}

impl Win32Window {
    pub fn create(spec: &WindowSpec<'_>) -> Result<Self, String> {
        Self::create_with_options(spec, false, false)
    }

    pub fn create_with_topmost(spec: &WindowSpec<'_>, topmost: bool) -> Result<Self, String> {
        Self::create_with_options(spec, topmost, false)
    }

    pub fn create_with_options(
        spec: &WindowSpec<'_>,
        topmost: bool,
        no_activate: bool,
    ) -> Result<Self, String> {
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
        if no_activate || no_activate_test_mode() {
            ex_style |= WS_EX_NOACTIVATE;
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
            ((0x1F, 0x22, 0x29), (0xF8, 0xFA, 0xFC))
        } else {
            ((0xF8, 0xFA, 0xFC), (0x11, 0x14, 0x1B))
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
            edit_is_dark: spec.is_dark,
            no_activate,
            paint_slot: Rc::new(Cell::new(PaintBacking::default())),
            resizable: spec.resizable && !spec.layered,
            dpi_scale: dpi_scale_for_window(hwnd),
            min_w_px: 0,
            min_h_px: 0,
            normal_rect: Cell::new(None),
            hover_is_clickable: Cell::new(false),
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
            no_activate,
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
            edit_is_dark: false,
            no_activate: true,
            paint_slot: Rc::new(Cell::new(PaintBacking::default())),
            resizable: false,
            dpi_scale: dpi_scale_for_window(hwnd),
            min_w_px: 0,
            min_h_px: 0,
            normal_rect: Cell::new(None),
            hover_is_clickable: Cell::new(false),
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
            no_activate: true,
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

    pub fn set_hover_clickable(&self, clickable: bool) {
        if !self.state_ptr.is_null() {
            // SAFETY: `self.state_ptr` is owned by `self` on the UI thread.
            unsafe {
                (*self.state_ptr).hover_is_clickable.set(clickable);
            }
        }
    }

    pub fn apply_client_cursor(&self, clickable: bool) {
        self.set_hover_clickable(clickable);
        if let Some(ui) = user32_ui() {
            let cur = super::window_proc_nc::cached_system_cursor(clickable);
            if !cur.is_null() {
                // SAFETY: `cur` is a cached shared system cursor (`+0 GDI`, never destroyed).
                unsafe {
                    let _ = (ui.set_cursor)(cur);
                }
            }
        }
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
            let cmd = if no_activate_test_mode() || self.no_activate {
                SW_SHOWNOACTIVATE
            } else {
                SW_SHOWNORMAL
            };
            // SAFETY: Valid `hwnd` owned by `self`.
            unsafe {
                (u.show_window)(self.hwnd, cmd);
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
            if no_activate_test_mode() {
                // SAFETY: Valid owned `hwnd`; set `WS_MAXIMIZE` and size with OS resize-frame bleed
                // so `IsZoomed` is `true` and `WM_NCCALCSIZE` insets client strictly to `rcWork`
                // without calling `SW_SHOWMAXIMIZED` (which can activate on some Windows builds).
                unsafe {
                    let style = (u.get_window_long_ptr_w)(self.hwnd, GWL_STYLE);
                    if (style & WS_MAXIMIZE as isize) == 0 && !self.state_ptr.is_null() {
                        (*self.state_ptr).normal_rect.set(Some(self.get_rect()));
                    }
                    let (l, t, r, b) = super::tray_sys::monitor_work_area_for_window(self.hwnd);
                    let dpi = super::dwm::dpi_for_window(self.hwnd);
                    let (fx, fy) = user32_ui().map_or((0, 0), |ui| {
                        let m = |id: i32| match ui.get_system_metrics_for_dpi {
                            Some(f) => f(id, dpi),
                            None => (ui.get_system_metrics)(id),
                        };
                        let pad = m(92).max(0);
                        (m(32).max(0) + pad, m(33).max(0) + pad)
                    });
                    let _ = (u.set_window_long_ptr_w)(
                        self.hwnd,
                        GWL_STYLE,
                        style | WS_MAXIMIZE as isize,
                    );
                    let _ = (u.set_window_pos)(
                        self.hwnd,
                        ptr::null_mut(),
                        l - fx,
                        t - fy,
                        (r - l + fx * 2).max(1),
                        (b - t + fy * 2).max(1),
                        SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
                    );
                }
                return;
            }
            // SAFETY: Valid `hwnd` owned by `self`.
            unsafe {
                (u.show_window)(self.hwnd, SW_SHOWMAXIMIZED);
            }
        }
    }

    pub fn restore(&self) {
        if let Some(u) = user32() {
            if no_activate_test_mode() {
                // SAFETY: Valid owned `hwnd`; clear `WS_MAXIMIZE` and restore saved rect without activating.
                unsafe {
                    let style = (u.get_window_long_ptr_w)(self.hwnd, GWL_STYLE);
                    let _ = (u.set_window_long_ptr_w)(
                        self.hwnd,
                        GWL_STYLE,
                        style & !(WS_MAXIMIZE as isize),
                    );
                    if !self.state_ptr.is_null() {
                        if let Some((l, t, r, b)) = (*self.state_ptr).normal_rect.take() {
                            let _ = (u.set_window_pos)(
                                self.hwnd,
                                ptr::null_mut(),
                                l,
                                t,
                                (r - l).max(1),
                                (b - t).max(1),
                                SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
                            );
                        }
                    }
                }
                return;
            }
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
