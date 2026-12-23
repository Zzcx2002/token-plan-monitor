//! Helper utilities extracted from `edit_host.rs` to keep it under 600 LOC.

use std::cell::RefCell;
use std::collections::{HashSet, VecDeque};
use std::ffi::{c_char, c_void};
use std::sync::OnceLock;

use super::dynload::{gdi32, GetProcAddress, Hdc, Hfont, Hmodule, LoadLibraryW};
use super::dynload_ui::user32_ui;
use super::to_wide_nul;

unsafe fn load_gdi_sym<T: Copy>(module: Hmodule, name: &[u8]) -> Option<T> {
    // SAFETY: Caller guarantees `module` is valid and `name` is NUL-terminated ASCII.
    let ptr = unsafe { GetProcAddress(module, name.as_ptr().cast::<c_char>()) };
    if ptr.is_null() {
        return None;
    }
    // SAFETY: Caller guarantees `T` matches exported Win32 function pointer signature.
    Some(unsafe { std::mem::transmute_copy::<*mut c_void, T>(&ptr) })
}

struct EditGdi32 {
    set_bk_color: unsafe extern "system" fn(Hdc, u32) -> u32,
}

static EDIT_GDI32: OnceLock<Option<EditGdi32>> = OnceLock::new();

pub(crate) fn edit_gdi32_set_bk_color(hdc: Hdc, colorref: u32) {
    let api = EDIT_GDI32.get_or_init(|| {
        let wide = to_wide_nul("gdi32.dll");
        // SAFETY: Valid NUL-terminated UTF-16 DLL name.
        let m = unsafe { LoadLibraryW(wide.as_ptr()) };
        if m.is_null() {
            return None;
        }
        // SAFETY: Exact Win32 `gdi32.dll` `SetBkColor` signature.
        unsafe {
            Some(EditGdi32 {
                set_bk_color: load_gdi_sym(m, b"SetBkColor\0")?,
            })
        }
    });
    if let Some(a) = api.as_ref() {
        // SAFETY: Valid `hdc` provided during `WM_CTLCOLOREDIT`.
        unsafe {
            let _ = (a.set_bk_color)(hdc, colorref);
        }
    }
}

/// Desired placement and state for one native borderless Win32 `EDIT` control.
#[derive(Debug, Clone)]
pub struct EditFieldSpec {
    pub id: u16,
    pub x_px: i32,
    pub y_px: i32,
    pub w_px: i32,
    pub h_px: i32,
    /// Full rounded frame width in physical pixels (includes eye-toggle reserve on password fields).
    pub frame_w_px: i32,
    pub value: String,
    pub placeholder: String,
    pub password: bool,
    pub revealed: bool,
    pub visible: bool,
}

/// Pure per-field echo matcher handling both sync and async queued `EN_CHANGE` notifications.
pub(super) fn consume_programmatic_echo(queue: &mut VecDeque<String>, observed: &str) -> bool {
    if let Some(pos) = queue.iter().position(|expected| expected == observed) {
        queue.drain(..=pos);
        return true;
    }
    false
}

/// Telemetry snapshot for `--m3-telemetry` verification.
#[cfg_attr(not(feature = "bench-harness"), allow(dead_code))]
#[derive(Debug, Clone, Copy, Default)]
pub struct EditHostStats {
    pub active_hwnds: usize,
    pub visible_hwnds: usize,
    pub created_total: u64,
    pub defer_batches_total: u64,
    pub hide_ops_total: u64,
    pub destroy_ops_total: u64,
}

thread_local! {
    static EDIT_HOST_HWNDS: RefCell<HashSet<usize>> = RefCell::new(HashSet::new());
}

pub(super) fn register_edit_hwnd(hwnd_key: usize) {
    if hwnd_key != 0 {
        EDIT_HOST_HWNDS.with(|s| {
            s.borrow_mut().insert(hwnd_key);
        });
    }
}

pub(super) fn unregister_edit_hwnd(hwnd_key: usize) {
    if hwnd_key != 0 {
        EDIT_HOST_HWNDS.with(|s| {
            s.borrow_mut().remove(&hwnd_key);
        });
    }
}

/// Return `true` strictly when `hwnd_key` belongs to a live `EditHost`-managed child `EDIT`.
pub(crate) fn is_edit_host_hwnd(hwnd_key: usize) -> bool {
    hwnd_key != 0 && EDIT_HOST_HWNDS.with(|s| s.borrow().contains(&hwnd_key))
}

const FW_NORMAL: i32 = 400;
const DEFAULT_CHARSET: u32 = 1;
const OUT_DEFAULT_PRECIS: u32 = 0;
const CLIP_DEFAULT_PRECIS: u32 = 0;
const CLEARTYPE_QUALITY: u32 = 5;
const DEFAULT_PITCH: u32 = 0;

/// Create an owned UI `HFONT` for native borderless `EDIT` child controls.
pub(super) fn create_edit_font(px: i32) -> Hfont {
    let Some(gdi) = gdi32() else {
        return std::ptr::null_mut();
    };
    let face = to_wide_nul("Microsoft YaHei UI");
    // SAFETY: Standard Win32 `CreateFontW` call producing an owned `HFONT`.
    unsafe {
        (gdi.create_font_w)(
            -px,
            0,
            0,
            0,
            FW_NORMAL,
            0,
            0,
            0,
            DEFAULT_CHARSET,
            OUT_DEFAULT_PRECIS,
            CLIP_DEFAULT_PRECIS,
            CLEARTYPE_QUALITY,
            DEFAULT_PITCH,
            face.as_ptr(),
        )
    }
}

/// Check if either Shift key is currently held down (for `Shift+Tab` reverse focus loop).
pub fn is_shift_down() -> bool {
    if let Some(u) = user32_ui() {
        // SAFETY: `GetAsyncKeyState(VK_SHIFT)` is read-only and safe on any thread.
        return unsafe { ((u.get_async_key_state)(0x10) as u16) & 0x8000 != 0 };
    }
    false
}

/// Check if either Control key is currently held down (for `Ctrl+1..4` / `Ctrl+R`).
pub fn is_ctrl_down() -> bool {
    if let Some(u) = user32_ui() {
        // SAFETY: `GetAsyncKeyState(VK_CONTROL)` is read-only and safe on any thread.
        return unsafe { ((u.get_async_key_state)(0x11) as u16) & 0x8000 != 0 };
    }
    false
}

#[cfg(test)]
mod tests {
    use std::collections::VecDeque;

    use super::consume_programmatic_echo;

    #[test]
    fn programmatic_en_change_echo_queue_suppresses_sync_and_async_without_dropping_user_input() {
        let mut q = VecDeque::new();
        q.push_back("alpha".to_string());
        q.push_back("beta".to_string());
        // Delayed async echo for the second programmatic write clears both queued echoes.
        assert!(consume_programmatic_echo(&mut q, "beta"));
        assert!(q.is_empty());
        // Real user IME edit arrives right afterward and must NOT be dropped.
        assert!(!consume_programmatic_echo(&mut q, "你好"));
    }
}
