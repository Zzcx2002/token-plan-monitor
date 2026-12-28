//! Helper utilities extracted from `edit_host.rs` to keep it under 600 LOC.

use std::cell::RefCell;
use std::collections::VecDeque;
use std::ffi::c_void;
use std::ptr;
use std::sync::OnceLock;

use super::dynload::{
    gdi32, load_lib, load_sym, user32, Bool, GetModuleHandleW, Hdc, Hfont, Hwnd, Lparam, Lresult,
    Rect, Wparam,
};
use super::dynload_ui::user32_ui;
use super::to_wide_nul;

#[path = "edit_host_cue.rs"]
pub(super) mod edit_host_cue;

const WS_CHILD: u32 = 0x4000_0000;
const WS_CLIPSIBLINGS: u32 = 0x0400_0000;
const WS_TABSTOP: u32 = 0x0001_0000;
const ES_AUTOHSCROLL: u32 = 0x0080;
const ES_PASSWORD: u32 = 0x0020;
const WM_SETFONT: u32 = 0x0030;

pub(super) struct EditUser32 {
    pub(super) begin_defer_window_pos: unsafe extern "system" fn(i32) -> *mut c_void,
    pub(super) defer_window_pos:
        unsafe extern "system" fn(*mut c_void, Hwnd, Hwnd, i32, i32, i32, i32, u32) -> *mut c_void,
    pub(super) end_defer_window_pos: unsafe extern "system" fn(*mut c_void) -> Bool,
    pub(super) get_window_text_length_w: unsafe extern "system" fn(Hwnd) -> i32,
    pub(super) get_window_text_w: unsafe extern "system" fn(Hwnd, *mut u16, i32) -> i32,
    pub(super) set_window_text_w: unsafe extern "system" fn(Hwnd, *const u16) -> Bool,
    pub(super) set_focus: unsafe extern "system" fn(Hwnd) -> Hwnd,
    pub(super) get_focus: unsafe extern "system" fn() -> Hwnd,
    pub(super) get_foreground_window: unsafe extern "system" fn() -> Hwnd,
    pub(super) get_window_thread_pid: unsafe extern "system" fn(Hwnd, *mut u32) -> u32,
    pub(super) send_message_w: unsafe extern "system" fn(Hwnd, u32, Wparam, Lparam) -> Lresult,
    pub(super) invalidate_rect: unsafe extern "system" fn(Hwnd, *const c_void, Bool) -> Bool,
    pub(super) call_window_proc_w:
        unsafe extern "system" fn(isize, Hwnd, u32, Wparam, Lparam) -> Lresult,
    pub(super) draw_text_w: unsafe extern "system" fn(Hdc, *const u16, i32, *mut Rect, u32) -> i32,
}

/// Decide whether `SetFocus(target)` is permitted under `no_activate_test_mode`.
pub(super) fn allow_set_focus(
    no_activate: bool,
    fg: Hwnd,
    target: Hwnd,
    fg_pid: u32,
    my_pid: u32,
) -> bool {
    if !no_activate {
        return true;
    }
    !fg.is_null() && (fg == target || fg_pid == my_pid)
}

#[cfg(test)]
thread_local! {
    static MOCK_FOCUS_ENABLED: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    static MOCK_FOCUS_HWND: std::cell::Cell<usize> = const { std::cell::Cell::new(0) };
    static MOCK_SET_FOCUS_CALLS: RefCell<Vec<usize>> = const { RefCell::new(Vec::new()) };
}

#[cfg(test)]
pub(crate) struct MockFocusGuard;

#[cfg(test)]
impl MockFocusGuard {
    pub(crate) fn new() -> Self {
        MOCK_FOCUS_ENABLED.with(|f| f.set(true));
        MOCK_FOCUS_HWND.with(|h| h.set(0));
        MOCK_SET_FOCUS_CALLS.with(|c| c.borrow_mut().clear());
        Self
    }

    pub(crate) fn focused_hwnd(&self) -> Hwnd {
        MOCK_FOCUS_HWND.with(|h| h.get() as Hwnd)
    }

    pub(crate) fn take_calls(&self) -> Vec<usize> {
        MOCK_SET_FOCUS_CALLS.with(|c| std::mem::take(&mut *c.borrow_mut()))
    }
}

#[cfg(test)]
impl Drop for MockFocusGuard {
    fn drop(&mut self) {
        MOCK_FOCUS_ENABLED.with(|f| f.set(false));
        MOCK_FOCUS_HWND.with(|h| h.set(0));
        MOCK_SET_FOCUS_CALLS.with(|c| c.borrow_mut().clear());
    }
}

impl EditUser32 {
    /// Query current keyboard focus (uses thread-local mock when `MockFocusGuard` is active).
    pub(super) fn query_focus(&self) -> Hwnd {
        #[cfg(test)]
        if MOCK_FOCUS_ENABLED.with(std::cell::Cell::get) {
            return MOCK_FOCUS_HWND.with(|h| h.get() as Hwnd);
        }
        // SAFETY: `GetFocus` takes no parameters on the UI thread.
        unsafe { (self.get_focus)() }
    }

    /// Apply keyboard focus (recorded in mock without calling Win32 `SetFocus` during tests).
    pub(super) fn apply_focus(&self, target: Hwnd) {
        #[cfg(test)]
        if MOCK_FOCUS_ENABLED.with(std::cell::Cell::get) {
            MOCK_FOCUS_HWND.with(|h| h.set(target as usize));
            MOCK_SET_FOCUS_CALLS.with(|c| c.borrow_mut().push(target as usize));
            return;
        }
        if self.can_set_focus(target) {
            // SAFETY: Caller guarantees `target` is a valid owned HWND on the UI thread.
            unsafe {
                let _ = (self.set_focus)(target);
            }
        }
    }

    /// Return whether `SetFocus(target)` is permitted under `no_activate_test_mode()`.
    pub(super) fn can_set_focus(&self, target: Hwnd) -> bool {
        let no_act = super::window::no_activate_test_mode();
        let (fg, fg_pid) = if no_act {
            // SAFETY: Read-only foreground query for current process check.
            let fg = unsafe { (self.get_foreground_window)() };
            let mut pid = 0u32;
            if !fg.is_null() {
                // SAFETY: Queries owning PID of `fg`.
                unsafe {
                    let _ = (self.get_window_thread_pid)(fg, &mut pid);
                }
            }
            (fg, pid)
        } else {
            (ptr::null_mut(), 0)
        };
        allow_set_focus(no_act, fg, target, fg_pid, std::process::id())
    }
}

#[cfg(test)]
mod focus_guard_tests {
    use super::*;

    #[test]
    fn allow_set_focus_preserves_prod_and_blocks_foreign_fg_in_test_mode() {
        let a = 0x10usize as Hwnd;
        let b = 0x20usize as Hwnd;
        let null = ptr::null_mut();
        // Production (`no_activate == false`): 100% unchanged, always allows `SetFocus`.
        assert!(allow_set_focus(false, null, a, 0, 100));
        assert!(allow_set_focus(false, b, a, 999, 100));
        // Test/bench (`no_activate == true`): never steals null or foreign-PID foreground.
        assert!(!allow_set_focus(true, null, a, 0, 100));
        assert!(!allow_set_focus(true, b, a, 999, 100));
        // Allows same-target or same-process foreground.
        assert!(allow_set_focus(true, a, a, 999, 100));
        assert!(allow_set_focus(true, b, a, 100, 100));
    }
}

static EDIT_USER32: OnceLock<Option<EditUser32>> = OnceLock::new();

pub(super) fn edit_user32() -> Option<&'static EditUser32> {
    EDIT_USER32
        .get_or_init(|| {
            let m = load_lib("user32.dll")?;
            // SAFETY: Exact Win32 `user32.dll` export signatures.
            unsafe {
                Some(EditUser32 {
                    begin_defer_window_pos: load_sym(m, b"BeginDeferWindowPos\0")?,
                    defer_window_pos: load_sym(m, b"DeferWindowPos\0")?,
                    end_defer_window_pos: load_sym(m, b"EndDeferWindowPos\0")?,
                    get_window_text_length_w: load_sym(m, b"GetWindowTextLengthW\0")?,
                    get_window_text_w: load_sym(m, b"GetWindowTextW\0")?,
                    set_window_text_w: load_sym(m, b"SetWindowTextW\0")?,
                    set_focus: load_sym(m, b"SetFocus\0")?,
                    get_focus: load_sym(m, b"GetFocus\0")?,
                    get_foreground_window: load_sym(m, b"GetForegroundWindow\0")?,
                    get_window_thread_pid: load_sym(m, b"GetWindowThreadProcessId\0")?,
                    send_message_w: load_sym(m, b"SendMessageW\0")?,
                    invalidate_rect: load_sym(m, b"InvalidateRect\0")?,
                    call_window_proc_w: load_sym(m, b"CallWindowProcW\0")?,
                    draw_text_w: load_sym(m, b"DrawTextW\0")?,
                })
            }
        })
        .as_ref()
}

pub(super) fn create_edit_child_hwnd(
    parent: Hwnd,
    spec: &EditFieldSpec,
    font: Hfont,
    is_dark: bool,
) -> Option<Hwnd> {
    let (u, eu) = (user32()?, edit_user32()?);
    let class_w = to_wide_nul("EDIT");
    let text_w = to_wide_nul(&spec.value);
    // SAFETY: Current exe module handle.
    let hinst = unsafe { GetModuleHandleW(ptr::null()) };
    let mut style = WS_CHILD | WS_TABSTOP | WS_CLIPSIBLINGS | ES_AUTOHSCROLL;
    if spec.password && !spec.revealed {
        style |= ES_PASSWORD;
    }
    // SAFETY: Valid parent HWND, NUL-terminated UTF-16 class/text, numeric control ID as hMenu.
    let hwnd = unsafe {
        (u.create_window_ex_w)(
            0,
            class_w.as_ptr(),
            text_w.as_ptr(),
            style,
            spec.x_px,
            spec.y_px,
            spec.w_px.max(4),
            spec.h_px.max(4),
            parent,
            spec.id as usize as *mut c_void,
            hinst,
            ptr::null_mut(),
        )
    };
    if hwnd.is_null() {
        return None;
    }
    if !font.is_null() {
        // SAFETY: Valid `EDIT` HWND and live RAII `font`.
        unsafe {
            let _ = (eu.send_message_w)(hwnd, WM_SETFONT, font as usize, 1);
        }
    }
    edit_host_cue::install_edit_cue_subclass(hwnd, is_dark, &spec.placeholder);
    Some(hwnd)
}

struct EditGdi32 {
    set_bk_color: unsafe extern "system" fn(Hdc, u32) -> u32,
}

static EDIT_GDI32: OnceLock<Option<EditGdi32>> = OnceLock::new();

struct UxTheme {
    set_window_theme: unsafe extern "system" fn(Hwnd, *const u16, *const u16) -> i32,
}

static UXTHEME: OnceLock<Option<UxTheme>> = OnceLock::new();

/// Apply `DarkMode_CFD` on Dark child `EDIT` controls so `EM_SETCUEBANNER` stays high contrast;
/// pass NULL (not `""`) in Light mode so visual styles and cue banners remain intact (`G-R7-8c`).
pub(super) fn apply_edit_dark_theme(hwnd: Hwnd, is_dark: bool) {
    if hwnd.is_null() {
        return;
    }
    let api = UXTHEME.get_or_init(|| {
        let m = load_lib("uxtheme.dll")?;
        // SAFETY: Exact Win32 `uxtheme.dll` `SetWindowTheme` signature (zero static PE import).
        unsafe {
            Some(UxTheme {
                set_window_theme: load_sym(m, b"SetWindowTheme\0")?,
            })
        }
    });
    if let Some(a) = api.as_ref() {
        if is_dark {
            let sub = to_wide_nul("DarkMode_CFD");
            // SAFETY: Valid child `EDIT` HWND and NUL-terminated UTF-16 theme name.
            unsafe {
                let _ = (a.set_window_theme)(hwnd, sub.as_ptr(), ptr::null());
            }
        } else {
            // SAFETY: Passing NULL restores default Light visual style with cue banner enabled.
            unsafe {
                let _ = (a.set_window_theme)(hwnd, ptr::null(), ptr::null());
            }
        }
    }
}

pub(crate) fn edit_gdi32_set_bk_color(hdc: Hdc, colorref: u32) {
    let api = EDIT_GDI32.get_or_init(|| {
        let m = load_lib("gdi32.dll")?;
        // SAFETY: Exact Win32 `gdi32.dll` `SetBkColor` signature.
        unsafe {
            Some(EditGdi32 {
                set_bk_color: load_sym(m, b"SetBkColor\0")?,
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
#[derive(Clone)]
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

impl std::fmt::Debug for EditFieldSpec {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("EditFieldSpec")
            .field("id", &self.id)
            .field("x_px", &self.x_px)
            .field("y_px", &self.y_px)
            .field("w_px", &self.w_px)
            .field("h_px", &self.h_px)
            .field("frame_w_px", &self.frame_w_px)
            .field("value", &"<redacted>")
            .field("placeholder", &self.placeholder)
            .field("password", &self.password)
            .field("revealed", &self.revealed)
            .field("visible", &self.visible)
            .finish()
    }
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
    static EDIT_HOST_HWNDS: RefCell<Vec<usize>> = const { RefCell::new(Vec::new()) };
}

pub(super) fn register_edit_hwnd(hwnd_key: usize) {
    if hwnd_key != 0 {
        EDIT_HOST_HWNDS.with(|s| {
            let mut v = s.borrow_mut();
            if !v.contains(&hwnd_key) {
                v.push(hwnd_key);
            }
        });
    }
}

pub(super) fn unregister_edit_hwnd(hwnd_key: usize) {
    if hwnd_key != 0 {
        edit_host_cue::remove_edit_cue_subclass(hwnd_key as Hwnd);
        EDIT_HOST_HWNDS.with(|s| {
            s.borrow_mut().retain(|&x| x != hwnd_key);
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

    #[test]
    fn edit_field_spec_debug_redacts_value() {
        for password in [true, false] {
            let spec = super::EditFieldSpec {
                id: 5002,
                x_px: 10,
                y_px: 20,
                w_px: 200,
                h_px: 28,
                frame_w_px: 230,
                value: "sk-SENTINEL-VALUE-9999".to_string(),
                placeholder: "请输入密钥".to_string(),
                password,
                revealed: password,
                visible: true,
            };
            for out in [format!("{spec:?}"), format!("{spec:#?}")] {
                assert!(out.contains("<redacted>"));
                assert!(!out.contains("sk-SENTINEL-VALUE-9999"));
            }
        }
    }
}
