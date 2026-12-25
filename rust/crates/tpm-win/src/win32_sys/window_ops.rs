//! Secondary `Win32Window` chrome, DC, timer, and color helpers
//! (extracted from `window.rs` to keep both files well under 520 LOC).

use std::time::Duration;

use super::dwm::{apply_window_chrome, dpi_scale_for_window};
use super::dynload::{gdi32, user32, Hdc, Hgdiobj, Rect};
use super::dynload_ui::user32_ui;
use super::rgb_to_colorref;
use super::window::Win32Window;

impl Win32Window {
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
        if super::window::no_activate_test_mode() || self.no_activate {
            return;
        }
        if let Some(u) = user32_ui() {
            // SAFETY: Requests foreground activation and keyboard focus for valid `hwnd`.
            unsafe {
                let _ = (u.set_foreground_window)(self.hwnd);
                let _ = (u.set_focus)(self.hwnd);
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
            state.edit_is_dark = bg_rgb.0 < 128;
        }
    }

    pub(crate) fn is_dark_edit_host(hwnd: super::dynload::Hwnd) -> bool {
        let Some(u) = super::dynload::user32() else {
            return false;
        };
        // SAFETY: Queries `GWLP_USERDATA` for valid owned `hwnd`.
        let ptr = unsafe {
            (u.get_window_long_ptr_w)(hwnd, super::window::GWLP_USERDATA)
                as *const super::window::WindowState
        };
        if ptr.is_null() {
            false
        } else {
            // SAFETY: `ptr` points to live `WindowState` while `hwnd` is alive.
            unsafe { (*ptr).edit_is_dark }
        }
    }
}
