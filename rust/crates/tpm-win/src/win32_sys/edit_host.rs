//! Native borderless Win32 `EDIT` child HWND host for the 5-tab hybrid Settings Center.
//!
//! - Disables `WS_BORDER` / `WS_EX_CLIENTEDGE` so `tiny-skia` owns the `7dp` `1px` border.
//! - Uses `BeginDeferWindowPos` / `DeferWindowPos` / `EndDeferWindowPos` for flicker-free batch layout.
//! - Immediately hides off-viewport / collapsed / inactive-tab controls via `SWP_HIDEWINDOW`.
//! - Destroys ALL child `EDIT` HWNDs and RAII `HFONT` when the Main Window hides (`0` handle leak).
//! - Lazily loads all extra `user32.dll` / `gdi32.dll` APIs (zero static PE imports).

use std::collections::{HashMap, VecDeque};
use std::ffi::{c_char, c_void};
use std::ptr;
use std::sync::OnceLock;

use super::dynload::{
    gdi32, user32, Bool, GetModuleHandleW, GetProcAddress, Hfont, Hgdiobj, Hmodule, Hwnd,
    LoadLibraryW, Lparam, Lresult, Wparam,
};
use super::to_wide_nul;

pub const WM_SETFONT: u32 = 0x0030;
pub const WM_COMMAND: u32 = 0x0111;
pub const WM_CTLCOLOREDIT: u32 = 0x0133;
pub const WM_CTLCOLORSTATIC: u32 = 0x0138;
pub const EN_CHANGE: u16 = 0x0300;
pub const EM_SETCUEBANNER: u32 = 0x1501;
pub const EM_SETPASSWORDCHAR: u32 = 0x00CC;

use super::edit_host_util::consume_programmatic_echo;
pub use super::edit_host_util::{EditFieldSpec, EditHostStats};

const WS_CHILD: u32 = 0x4000_0000;
const WS_CLIPSIBLINGS: u32 = 0x0400_0000;
const WS_TABSTOP: u32 = 0x0001_0000;
const ES_AUTOHSCROLL: u32 = 0x0080;
const ES_PASSWORD: u32 = 0x0020;

const SWP_NOZORDER: u32 = 0x0004;
const SWP_NOACTIVATE: u32 = 0x0010;
const SWP_SHOWWINDOW: u32 = 0x0040;
const SWP_HIDEWINDOW: u32 = 0x0080;

unsafe fn load_sym<T: Copy>(module: Hmodule, name: &[u8]) -> Option<T> {
    // SAFETY: Caller guarantees `module` is valid and `name` is NUL-terminated ASCII.
    let ptr = unsafe { GetProcAddress(module, name.as_ptr().cast::<c_char>()) };
    if ptr.is_null() {
        return None;
    }
    // SAFETY: Caller guarantees `T` matches exported Win32 function pointer signature.
    Some(unsafe { std::mem::transmute_copy::<*mut c_void, T>(&ptr) })
}

struct EditUser32 {
    begin_defer_window_pos: unsafe extern "system" fn(i32) -> *mut c_void,
    defer_window_pos:
        unsafe extern "system" fn(*mut c_void, Hwnd, Hwnd, i32, i32, i32, i32, u32) -> *mut c_void,
    end_defer_window_pos: unsafe extern "system" fn(*mut c_void) -> Bool,
    get_window_text_length_w: unsafe extern "system" fn(Hwnd) -> i32,
    get_window_text_w: unsafe extern "system" fn(Hwnd, *mut u16, i32) -> i32,
    set_window_text_w: unsafe extern "system" fn(Hwnd, *const u16) -> Bool,
    set_focus: unsafe extern "system" fn(Hwnd) -> Hwnd,
    get_focus: unsafe extern "system" fn() -> Hwnd,
    send_message_w: unsafe extern "system" fn(Hwnd, u32, Wparam, Lparam) -> Lresult,
    invalidate_rect: unsafe extern "system" fn(Hwnd, *const c_void, Bool) -> Bool,
}

static EDIT_USER32: OnceLock<Option<EditUser32>> = OnceLock::new();

fn edit_user32() -> Option<&'static EditUser32> {
    EDIT_USER32
        .get_or_init(|| {
            let wide = to_wide_nul("user32.dll");
            // SAFETY: Valid NUL-terminated UTF-16 DLL name.
            let m = unsafe { LoadLibraryW(wide.as_ptr()) };
            if m.is_null() {
                return None;
            }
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
                    send_message_w: load_sym(m, b"SendMessageW\0")?,
                    invalidate_rect: load_sym(m, b"InvalidateRect\0")?,
                })
            }
        })
        .as_ref()
}

pub(crate) use super::edit_host_util::edit_gdi32_set_bk_color;

struct ManagedEdit {
    hwnd: Hwnd,
    password_masked: bool,
    last_visible: bool,
    last_rect: (i32, i32, i32, i32),
    last_value: String,
    last_placeholder: String,
    pending_sync_echoes: VecDeque<String>,
}

const MAX_PENDING_ECHOES: usize = 8;

/// RAII manager for child Win32 `EDIT` controls attached to the Main Window.
pub struct EditHost {
    controls: HashMap<u16, ManagedEdit>,
    tab_order: Vec<u16>,
    font: Hfont,
    font_px: i32,
    stats: EditHostStats,
}

impl EditHost {
    pub fn new() -> Self {
        Self {
            controls: HashMap::new(),
            tab_order: Vec::new(),
            font: ptr::null_mut(),
            font_px: 0,
            stats: EditHostStats::default(),
        }
    }

    #[cfg(feature = "bench-harness")]
    pub fn stats(&self) -> EditHostStats {
        let mut s = self.stats;
        s.active_hwnds = self.controls.len();
        s.visible_hwnds = self.controls.values().filter(|c| c.last_visible).count();
        s
    }

    #[cfg(test)]
    pub(crate) fn child_hwnd(&self, id: u16) -> Option<Hwnd> {
        self.controls.get(&id).map(|c| c.hwnd)
    }

    #[cfg(test)]
    pub(crate) fn visible_edit_rects(&self) -> Vec<(u16, (i32, i32, i32, i32))> {
        self.controls
            .iter()
            .filter(|(_, c)| c.last_visible)
            .map(|(&id, c)| (id, c.last_rect))
            .collect()
    }

    /// Synchronize child `EDIT` HWNDs with `specs` using a single `DeferWindowPos` batch.
    pub fn sync_fields(&mut self, parent: Hwnd, specs: &[EditFieldSpec], scale: f32) {
        if specs.is_empty() && self.controls.is_empty() {
            self.tab_order.clear();
            return;
        }
        let (Some(u), Some(eu)) = (user32(), edit_user32()) else {
            return;
        };
        if parent.is_null() {
            return;
        }
        let target_font_px = (12.5 * scale.max(0.75)).round().max(11.0) as i32;
        self.ensure_font(target_font_px);

        self.tab_order.clear();

        for spec in specs {
            if spec.visible {
                self.tab_order.push(spec.id);
            }
            if !self.controls.contains_key(&spec.id) {
                if !spec.visible {
                    continue;
                }
                if let Some(hwnd) = self.create_edit_child(parent, spec) {
                    self.stats.created_total += 1;
                    super::edit_host_util::register_edit_hwnd(hwnd as usize);
                    self.controls.insert(
                        spec.id,
                        ManagedEdit {
                            hwnd,
                            password_masked: spec.password && !spec.revealed,
                            last_visible: false,
                            last_rect: (-1, -1, -1, -1),
                            last_value: spec.value.clone(),
                            last_placeholder: spec.placeholder.clone(),
                            pending_sync_echoes: VecDeque::new(),
                        },
                    );
                }
            }
            if let Some(ctrl) = self.controls.get_mut(&spec.id) {
                let want_mask = spec.password && !spec.revealed;
                if ctrl.password_masked != want_mask {
                    let ch = if want_mask { 0x25CFusize } else { 0usize };
                    // SAFETY: Valid child `EDIT` HWND receiving standard `EM_SETPASSWORDCHAR`.
                    unsafe {
                        let _ = (eu.send_message_w)(ctrl.hwnd, EM_SETPASSWORDCHAR, ch, 0);
                        let _ = (eu.invalidate_rect)(ctrl.hwnd, ptr::null(), 1);
                    }
                    ctrl.password_masked = want_mask;
                }
                // Sync programmatic value changes without fighting active IME composition.
                // SAFETY: Valid child `EDIT` HWND queried on UI thread.
                let focused = unsafe { (eu.get_focus)() } == ctrl.hwnd;
                if ctrl.last_value != spec.value && !focused {
                    if ctrl.pending_sync_echoes.len() >= MAX_PENDING_ECHOES {
                        ctrl.pending_sync_echoes.pop_front();
                    }
                    ctrl.pending_sync_echoes.push_back(spec.value.clone());
                    let w = to_wide_nul(&spec.value);
                    // SAFETY: `w` is NUL-terminated UTF-16.
                    unsafe {
                        let _ = (eu.set_window_text_w)(ctrl.hwnd, w.as_ptr());
                    }
                    ctrl.last_value = spec.value.clone();
                }
                if ctrl.last_placeholder != spec.placeholder {
                    let ph_w = to_wide_nul(&spec.placeholder);
                    // SAFETY: `ph_w` stays alive across synchronous `EM_SETCUEBANNER`.
                    unsafe {
                        let _ = (eu.send_message_w)(
                            ctrl.hwnd,
                            EM_SETCUEBANNER,
                            1,
                            ph_w.as_ptr() as isize,
                        );
                    }
                    ctrl.last_placeholder = spec.placeholder.clone();
                }
            }
        }

        let spec_map: HashMap<u16, &EditFieldSpec> = specs.iter().map(|s| (s.id, s)).collect();
        // SAFETY: `GetFocus` takes no parameters on the UI thread.
        let focused_hwnd = unsafe { (eu.get_focus)() };
        // Destroy EDIT HWNDs that are no longer part of the active subtab to keep GDI/USER handles minimal.
        let stale_ids: Vec<u16> = self
            .controls
            .keys()
            .copied()
            .filter(|id| !spec_map.contains_key(id))
            .collect();
        for sid in stale_ids {
            if let Some(removed) = self.controls.remove(&sid) {
                if !removed.hwnd.is_null() {
                    if !focused_hwnd.is_null() && removed.hwnd == focused_hwnd {
                        // SAFETY: Return focus to parent HWND before destroying focused child EDIT.
                        unsafe {
                            let _ = (eu.set_focus)(parent);
                        }
                    }
                    super::edit_host_util::unregister_edit_hwnd(removed.hwnd as usize);
                    // SAFETY: Child HWND created by `self` and destroyed once here.
                    unsafe {
                        let _ = (u.destroy_window)(removed.hwnd);
                    }
                    self.stats.destroy_ops_total += 1;
                }
            }
        }
        // Batch reposition / show / hide remaining child HWNDs in one DeferWindowPos pass.
        let total = self.controls.len() as i32;
        if total == 0 {
            return;
        }
        let mut moves = Vec::new();
        for (&id, ctrl) in &mut self.controls {
            let (x, y, w, h, flags, now_vis) = match spec_map.get(&id) {
                Some(s) if s.visible && s.w_px > 4 && s.h_px > 4 => (
                    s.x_px,
                    s.y_px,
                    s.w_px,
                    s.h_px,
                    SWP_NOZORDER | SWP_NOACTIVATE | SWP_SHOWWINDOW,
                    true,
                ),
                _ => (
                    0,
                    0,
                    1,
                    1,
                    SWP_NOZORDER | SWP_NOACTIVATE | SWP_HIDEWINDOW,
                    false,
                ),
            };
            if ctrl.last_visible == now_vis && ctrl.last_rect == (x, y, w, h) {
                continue;
            }
            if !now_vis && ctrl.last_visible {
                if !focused_hwnd.is_null() && ctrl.hwnd == focused_hwnd {
                    // SAFETY: Return focus to parent HWND before hiding focused child EDIT.
                    unsafe {
                        let _ = (eu.set_focus)(parent);
                    }
                }
                self.stats.hide_ops_total += 1;
            }
            ctrl.last_visible = now_vis;
            ctrl.last_rect = (x, y, w, h);
            moves.push((ctrl.hwnd, x, y, w, h, flags));
        }
        if moves.is_empty() {
            return;
        }
        // SAFETY: Valid window count on UI thread.
        let mut hdwp = unsafe { (eu.begin_defer_window_pos)(moves.len() as i32) };
        let use_defer = !hdwp.is_null();
        self.stats.defer_batches_total += 1;
        for (hwnd, x, y, w, h, flags) in moves {
            if use_defer && !hdwp.is_null() {
                // SAFETY: Valid `hdwp` and child `hwnd`.
                hdwp = unsafe {
                    (eu.defer_window_pos)(hdwp, hwnd, ptr::null_mut(), x, y, w, h, flags)
                };
            } else {
                // SAFETY: Fallback when `BeginDeferWindowPos` returns null.
                unsafe {
                    let _ = (u.set_window_pos)(hwnd, ptr::null_mut(), x, y, w, h, flags);
                }
            }
        }
        if use_defer && !hdwp.is_null() {
            // SAFETY: Commits batched `DeferWindowPos` updates atomically.
            unsafe {
                let _ = (eu.end_defer_window_pos)(hdwp);
            }
        }
    }

    /// Hide all existing child `EDIT` controls immediately (used on tab/subtab switch).
    /// Restores keyboard focus to the parent HWND when hiding the focused child `EDIT`.
    pub fn hide_all(&mut self) {
        let Some(u) = user32() else {
            return;
        };
        let focused = edit_user32()
            // SAFETY: `GetFocus` takes no parameters on the UI thread.
            .map(|eu| unsafe { (eu.get_focus)() })
            .unwrap_or(ptr::null_mut());
        let mut restore_parent: Hwnd = ptr::null_mut();
        for ctrl in self.controls.values_mut() {
            if !focused.is_null() && ctrl.hwnd == focused && restore_parent.is_null() {
                if let Some(ui) = super::dynload_ui::user32_ui() {
                    // SAFETY: Queries parent HWND of focused child `EDIT`.
                    restore_parent = unsafe { (ui.get_parent)(ctrl.hwnd) };
                }
            }
            if ctrl.last_visible {
                ctrl.last_visible = false;
                self.stats.hide_ops_total += 1;
            }
            ctrl.last_rect = (-1, -1, -1, -1);
            // SAFETY: Valid child `EDIT` HWND owned by `self`.
            unsafe {
                let _ = (u.set_window_pos)(
                    ctrl.hwnd,
                    ptr::null_mut(),
                    0,
                    0,
                    1,
                    1,
                    SWP_NOZORDER | SWP_NOACTIVATE | SWP_HIDEWINDOW,
                );
            }
        }
        if !restore_parent.is_null() {
            if let Some(eu) = edit_user32() {
                // SAFETY: Returns keyboard focus to parent HWND after hiding focused child.
                unsafe {
                    let _ = (eu.set_focus)(restore_parent);
                }
            }
        }
        self.tab_order.clear();
    }

    /// Read current text of child `EDIT` `id` (UTF-16 -> UTF-8, safe for Chinese IME).
    /// Returns `None` if this `EN_CHANGE` was an async or sync echo of `SetWindowTextW`.
    pub fn read_text(&mut self, id: u16) -> Option<String> {
        let eu = edit_user32()?;
        let ctrl = self.controls.get_mut(&id)?;
        // SAFETY: Valid child `EDIT` HWND queried on UI thread.
        let len = unsafe { (eu.get_window_text_length_w)(ctrl.hwnd) };
        let s = if len <= 0 {
            String::new()
        } else {
            let mut buf = vec![0u16; (len as usize) + 1];
            // SAFETY: `buf` holds `len + 1` UTF-16 code units.
            let written =
                unsafe { (eu.get_window_text_w)(ctrl.hwnd, buf.as_mut_ptr(), buf.len() as i32) };
            if written > 0 {
                String::from_utf16_lossy(&buf[..written as usize])
            } else {
                String::new()
            }
        };
        if consume_programmatic_echo(&mut ctrl.pending_sync_echoes, &s) {
            return None;
        }
        ctrl.last_value = s.clone();
        Some(s)
    }

    /// Focus a specific child `EDIT` control (e.g., on validation breakthrough).
    pub fn focus_field(&self, id: u16) -> bool {
        let Some(eu) = edit_user32() else {
            return false;
        };
        let Some(ctrl) = self.controls.get(&id) else {
            return false;
        };
        // SAFETY: Valid visible child `EDIT` HWND.
        unsafe {
            let _ = (eu.set_focus)(ctrl.hwnd);
        }
        true
    }

    /// Cycle keyboard focus forward (`Tab`) or backward (`Shift+Tab`) through visible fields.
    pub fn cycle_focus(&self, backwards: bool) -> bool {
        if self.tab_order.is_empty() {
            return false;
        }
        let Some(eu) = edit_user32() else {
            return false;
        };
        // SAFETY: `GetFocus` takes no parameters on the UI thread.
        let cur = unsafe { (eu.get_focus)() };
        let cur_idx = self
            .tab_order
            .iter()
            .position(|id| self.controls.get(id).is_some_and(|c| c.hwnd == cur));
        let len = self.tab_order.len();
        let next_idx = match (cur_idx, backwards) {
            (Some(i), false) => (i + 1) % len,
            (Some(i), true) => (i + len - 1) % len,
            (None, false) => 0,
            (None, true) => len - 1,
        };
        self.focus_field(self.tab_order[next_idx])
    }

    /// Return the currently focused `EDIT` field ID, if any.
    pub fn focused_field_id(&self) -> Option<u16> {
        let eu = edit_user32()?;
        // SAFETY: `GetFocus` takes no parameters on the UI thread.
        let cur = unsafe { (eu.get_focus)() };
        if cur.is_null() {
            return None;
        }
        self.controls
            .iter()
            .find(|(_, c)| c.hwnd == cur)
            .map(|(&id, _)| id)
    }

    /// Destroy ALL child `EDIT` HWNDs and RAII `HFONT` (called whenever Main Window hides).
    pub fn destroy_all(&mut self) {
        if let Some(u) = user32() {
            for (_, ctrl) in self.controls.drain() {
                if !ctrl.hwnd.is_null() {
                    super::edit_host_util::unregister_edit_hwnd(ctrl.hwnd as usize);
                    // SAFETY: Child HWND created by `self` and destroyed once here.
                    unsafe {
                        let _ = (u.destroy_window)(ctrl.hwnd);
                    }
                    self.stats.destroy_ops_total += 1;
                }
            }
        } else {
            self.controls.clear();
        }
        self.tab_order.clear();
        self.release_font();
    }

    fn create_edit_child(&self, parent: Hwnd, spec: &EditFieldSpec) -> Option<Hwnd> {
        let (u, eu) = (user32()?, edit_user32()?);
        let class_w = to_wide_nul("EDIT");
        let text_w = to_wide_nul(&spec.value);
        // SAFETY: Current exe module handle.
        let hinst = unsafe { GetModuleHandleW(ptr::null()) };
        let mut style = WS_CHILD | WS_TABSTOP | WS_CLIPSIBLINGS | ES_AUTOHSCROLL;
        if spec.password && !spec.revealed {
            style |= ES_PASSWORD;
        }
        // Zero WS_BORDER / Zero WS_EX_CLIENTEDGE — tiny-skia paints the 7dp rounded 1px frame.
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
        if !self.font.is_null() {
            // SAFETY: Valid `EDIT` HWND and live RAII `self.font`.
            unsafe {
                let _ = (eu.send_message_w)(hwnd, WM_SETFONT, self.font as usize, 1);
            }
        }
        if !spec.placeholder.is_empty() {
            let ph_w = to_wide_nul(&spec.placeholder);
            // SAFETY: `ph_w` stays alive across synchronous `EM_SETCUEBANNER`.
            unsafe {
                let _ = (eu.send_message_w)(hwnd, EM_SETCUEBANNER, 1, ph_w.as_ptr() as isize);
            }
        }
        Some(hwnd)
    }

    fn ensure_font(&mut self, px: i32) {
        if !self.font.is_null() && self.font_px == px {
            return;
        }
        self.release_font();
        let hfont = super::edit_host_util::create_edit_font(px);
        if !hfont.is_null() {
            self.font = hfont;
            self.font_px = px;
            if let Some(eu) = edit_user32() {
                for ctrl in self.controls.values() {
                    // SAFETY: Valid child HWND and live `hfont`.
                    unsafe {
                        let _ = (eu.send_message_w)(ctrl.hwnd, WM_SETFONT, hfont as usize, 1);
                    }
                }
            }
        }
    }

    fn release_font(&mut self) {
        if !self.font.is_null() {
            if let Some(gdi) = gdi32() {
                // SAFETY: Reclaims owned `HFONT` created in `ensure_font`.
                unsafe {
                    let _ = (gdi.delete_object)(self.font as Hgdiobj);
                }
            }
            self.font = ptr::null_mut();
            self.font_px = 0;
        }
    }
}

impl Default for EditHost {
    fn default() -> Self {
        Self::new()
    }
}

impl Drop for EditHost {
    fn drop(&mut self) {
        self.destroy_all();
    }
}

pub(crate) use super::edit_host_util::is_edit_host_hwnd;
pub use super::edit_host_util::{is_ctrl_down, is_shift_down};
