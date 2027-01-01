//! Native borderless Win32 `EDIT` child HWND host for the 5-tab hybrid Settings Center.
//!
//! - Disables `WS_BORDER` / `WS_EX_CLIENTEDGE` so `tiny-skia` owns the `7dp` `1px` border.
//! - Uses `BeginDeferWindowPos` / `DeferWindowPos` / `EndDeferWindowPos` for flicker-free batch layout.
//! - Immediately hides off-viewport / collapsed / inactive-tab controls via `SWP_HIDEWINDOW`.
//! - Destroys ALL child `EDIT` HWNDs and RAII `HFONT` when the Main Window hides (`0` handle leak).
//! - Lazily loads all extra `user32.dll` / `gdi32.dll` APIs (zero static PE imports).

use std::collections::{HashMap, VecDeque};
use std::ptr;

use super::dynload::{gdi32, user32, Hfont, Hgdiobj, Hwnd};

pub const WM_SETFONT: u32 = 0x0030;
pub const WM_COMMAND: u32 = 0x0111;
pub const WM_CTLCOLOREDIT: u32 = 0x0133;
pub const WM_CTLCOLORSTATIC: u32 = 0x0138;
pub const EN_CHANGE: u16 = 0x0300;
pub const EM_SETPASSWORDCHAR: u32 = 0x00CC;

use super::edit_host_util::{
    apply_edit_dark_theme, consume_programmatic_echo, create_edit_child_hwnd, edit_host_cue,
    edit_user32,
};
pub use super::edit_host_util::{EditFieldSpec, EditHostStats};

const SWP_NOZORDER: u32 = 0x0004;
const SWP_NOACTIVATE: u32 = 0x0010;
const SWP_SHOWWINDOW: u32 = 0x0040;
const SWP_HIDEWINDOW: u32 = 0x0080;

pub(crate) use super::edit_host_util::edit_gdi32_set_bk_color;
#[cfg(test)]
pub(crate) use super::edit_host_util::edit_host_cue::test_capture_print_window;
#[cfg(test)]
pub(crate) use super::edit_host_util::MockFocusGuard;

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
    wide_buf: Vec<u16>,
    stale_ids_buf: Vec<u16>,
    moves_buf: Vec<(Hwnd, i32, i32, i32, i32, u32)>,
    font: Hfont,
    font_px: i32,
    clip_left_px: Option<i32>,
    overlay_rects_px: Vec<[i32; 4]>,
    occluded_focus_id: Option<u16>,
    last_dark: Option<bool>,
    stats: EditHostStats,
}

fn target_edit_font_px(scale: f32) -> i32 {
    (12.0 * scale.max(0.75)).round().max(11.0) as i32
}

impl EditHost {
    pub fn new() -> Self {
        Self {
            controls: HashMap::new(),
            tab_order: Vec::new(),
            wide_buf: Vec::with_capacity(128),
            stale_ids_buf: Vec::with_capacity(16),
            moves_buf: Vec::with_capacity(16),
            font: ptr::null_mut(),
            font_px: 0,
            clip_left_px: None,
            overlay_rects_px: Vec::new(),
            occluded_focus_id: None,
            last_dark: None,
            stats: EditHostStats::default(),
        }
    }

    pub fn set_clip_left_px(&mut self, clip_left_px: Option<i32>) {
        self.clip_left_px = clip_left_px;
    }

    pub fn set_overlay_rects_px(&mut self, rects: &[[i32; 4]]) {
        self.overlay_rects_px.clear();
        self.overlay_rects_px.extend_from_slice(rects);
    }

    pub fn remember_occluded_focus(&mut self, id: u16) {
        self.occluded_focus_id = Some(id);
    }

    pub const fn occluded_focus_id(&self) -> Option<u16> {
        self.occluded_focus_id
    }

    pub fn take_restored_overlay_focus(&mut self, specs: &[EditFieldSpec]) -> Option<u16> {
        let fid = self.occluded_focus_id?;
        let still_occluded = specs
            .iter()
            .find(|s| s.id == fid)
            .is_some_and(|s| Self::spec_intersects_overlays(s, &self.overlay_rects_px));
        if still_occluded {
            return None;
        }
        self.occluded_focus_id = None;
        self.controls
            .get(&fid)
            .is_some_and(|c| c.last_visible)
            .then_some(fid)
    }

    pub fn spec_intersects_overlays(spec: &EditFieldSpec, rects: &[[i32; 4]]) -> bool {
        spec.w_px > 0
            && spec.h_px > 0
            && rects.iter().any(|&[ox, oy, ow, oh]| {
                ow > 0
                    && oh > 0
                    && spec.x_px < ox.saturating_add(ow)
                    && spec.x_px.saturating_add(spec.w_px) > ox
                    && spec.y_px < oy.saturating_add(oh)
                    && spec.y_px.saturating_add(spec.h_px) > oy
            })
    }

    pub fn occlude_specs_for_overlays(specs: &mut [EditFieldSpec], rects: &[[i32; 4]]) -> usize {
        specs
            .iter_mut()
            .filter(|s| s.visible && Self::spec_intersects_overlays(s, rects))
            .fold(0, |acc, s| {
                s.visible = false;
                acc + 1
            })
    }

    pub(crate) const fn is_spec_visible_with_clip(
        spec: &EditFieldSpec,
        clip_left_px: Option<i32>,
    ) -> bool {
        if !spec.visible || spec.w_px <= 4 || spec.h_px <= 4 {
            return false;
        }
        match clip_left_px {
            Some(min_x) => spec.x_px >= min_x,
            None => true,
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
        let target_font_px = target_edit_font_px(scale);
        self.ensure_font(target_font_px);
        let is_dark = super::window::Win32Window::is_dark_edit_host(parent);
        let theme_changed = self.last_dark != Some(is_dark);
        if theme_changed {
            for ctrl in self.controls.values() {
                apply_edit_dark_theme(ctrl.hwnd, is_dark);
                edit_host_cue::sync_edit_cue(ctrl.hwnd, is_dark, &ctrl.last_placeholder);
                // SAFETY: Valid owned child `EDIT` HWND requiring repaint after theme switch.
                unsafe {
                    let _ = (eu.invalidate_rect)(ctrl.hwnd, ptr::null(), 1);
                }
            }
            self.last_dark = Some(is_dark);
        }

        self.tab_order.clear();
        // Query focus ONCE per sync pass (never inside per-field loop).
        let focused_hwnd = eu.query_focus();

        for spec in specs {
            let eff_vis = Self::is_spec_visible_with_clip(spec, self.clip_left_px)
                && !Self::spec_intersects_overlays(spec, &self.overlay_rects_px);
            if eff_vis {
                self.tab_order.push(spec.id);
            }
            if !self.controls.contains_key(&spec.id) {
                if !eff_vis {
                    continue;
                }
                if let Some(hwnd) = self.create_edit_child(parent, spec, is_dark) {
                    apply_edit_dark_theme(hwnd, is_dark);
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
                let focused = !focused_hwnd.is_null() && focused_hwnd == ctrl.hwnd;
                if ctrl.last_value != spec.value && !focused {
                    if ctrl.pending_sync_echoes.len() >= MAX_PENDING_ECHOES {
                        ctrl.pending_sync_echoes.pop_front();
                    }
                    ctrl.pending_sync_echoes.push_back(spec.value.clone());
                    self.wide_buf.clear();
                    self.wide_buf.extend(spec.value.encode_utf16());
                    self.wide_buf.push(0);
                    // SAFETY: `self.wide_buf` is NUL-terminated UTF-16.
                    unsafe {
                        let _ = (eu.set_window_text_w)(ctrl.hwnd, self.wide_buf.as_ptr());
                    }
                    ctrl.last_value = spec.value.clone();
                }
                if ctrl.last_placeholder != spec.placeholder {
                    edit_host_cue::sync_edit_cue(ctrl.hwnd, is_dark, &spec.placeholder);
                    ctrl.last_placeholder = spec.placeholder.clone();
                }
            }
        }

        // Destroy EDIT HWNDs that are no longer part of the active subtab to keep GDI/USER handles minimal.
        self.stale_ids_buf.clear();
        for &id in self.controls.keys() {
            if !specs.iter().any(|s| s.id == id) {
                self.stale_ids_buf.push(id);
            }
        }
        for i in 0..self.stale_ids_buf.len() {
            let sid = self.stale_ids_buf[i];
            if self.occluded_focus_id == Some(sid) {
                self.occluded_focus_id = None;
            }
            if let Some(removed) = self.controls.remove(&sid) {
                if !removed.hwnd.is_null() {
                    if !focused_hwnd.is_null() && removed.hwnd == focused_hwnd {
                        eu.apply_focus(parent);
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
        if self.controls.is_empty() {
            return;
        }
        self.moves_buf.clear();
        let mut focused_other_edit = false;
        for (&id, ctrl) in &mut self.controls {
            if !focused_hwnd.is_null()
                && ctrl.hwnd == focused_hwnd
                && self.occluded_focus_id != Some(id)
            {
                focused_other_edit = true;
            }
            let matched = specs.iter().find(|s| s.id == id);
            let occluded =
                matched.is_some_and(|s| Self::spec_intersects_overlays(s, &self.overlay_rects_px));
            let vis = matched
                .filter(|s| Self::is_spec_visible_with_clip(s, self.clip_left_px) && !occluded);
            let (x, y, w, h, flags, now_vis) = vis.map_or(
                (
                    0,
                    0,
                    1,
                    1,
                    SWP_NOZORDER | SWP_NOACTIVATE | SWP_HIDEWINDOW,
                    false,
                ),
                |s| {
                    (
                        s.x_px,
                        s.y_px,
                        s.w_px,
                        s.h_px,
                        SWP_NOZORDER | SWP_NOACTIVATE | SWP_SHOWWINDOW,
                        true,
                    )
                },
            );
            if ctrl.last_visible == now_vis && ctrl.last_rect == (x, y, w, h) {
                continue;
            }
            if !now_vis && ctrl.last_visible {
                if !focused_hwnd.is_null() && ctrl.hwnd == focused_hwnd {
                    if occluded && self.occluded_focus_id.is_none() {
                        self.occluded_focus_id = Some(id);
                    }
                    eu.apply_focus(parent);
                }
                self.stats.hide_ops_total += 1;
            }
            ctrl.last_visible = now_vis;
            ctrl.last_rect = (x, y, w, h);
            self.moves_buf.push((ctrl.hwnd, x, y, w, h, flags));
        }
        if focused_other_edit {
            self.occluded_focus_id = None;
        }
        if self.moves_buf.is_empty() {
            return;
        }
        // SAFETY: Valid window count on UI thread.
        let mut hdwp = unsafe { (eu.begin_defer_window_pos)(self.moves_buf.len() as i32) };
        let use_defer = !hdwp.is_null();
        self.stats.defer_batches_total += 1;
        for &(hwnd, x, y, w, h, flags) in &self.moves_buf {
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
    /// Returns keyboard focus to the parent HWND BEFORE hiding any focused child `EDIT`
    /// (matching `sync_fields` so focus never dangles).
    pub fn hide_all(&mut self) {
        let Some(u) = user32() else {
            return;
        };
        let focused = edit_user32()
            .map(|eu| eu.query_focus())
            .unwrap_or(ptr::null_mut());
        if !focused.is_null() && self.controls.values().any(|c| c.hwnd == focused) {
            if let (Some(ui), Some(eu)) = (super::dynload_ui::user32_ui(), edit_user32()) {
                // SAFETY: Queries parent of focused child `EDIT` and returns focus before hiding.
                let parent = unsafe { (ui.get_parent)(focused) };
                if !parent.is_null() {
                    eu.apply_focus(parent);
                }
            }
        }
        for ctrl in self.controls.values_mut() {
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
        self.tab_order.clear();
        self.overlay_rects_px.clear();
        self.occluded_focus_id = None;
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
            self.wide_buf.clear();
            self.wide_buf.resize((len as usize) + 1, 0);
            // SAFETY: `self.wide_buf` holds `len + 1` UTF-16 code units.
            let written = unsafe {
                (eu.get_window_text_w)(
                    ctrl.hwnd,
                    self.wide_buf.as_mut_ptr(),
                    self.wide_buf.len() as i32,
                )
            };
            if written > 0 {
                String::from_utf16_lossy(&self.wide_buf[..written as usize])
            } else {
                String::new()
            }
        };
        if self.last_dark == Some(true) {
            // SAFETY: Repaints Dark custom placeholder after text clears on `EN_CHANGE`.
            unsafe {
                let _ = (eu.invalidate_rect)(ctrl.hwnd, ptr::null(), 0);
            }
        }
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
        if !ctrl.last_visible {
            return false;
        }
        eu.apply_focus(ctrl.hwnd);
        true
    }

    /// Cycle keyboard focus forward (`Tab`) or backward (`Shift+Tab`) through visible fields.
    #[allow(dead_code)]
    pub fn cycle_focus(&self, backwards: bool) -> bool {
        if self.tab_order.is_empty() {
            return false;
        }
        let Some(eu) = edit_user32() else {
            return false;
        };
        let cur = eu.query_focus();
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
        let cur = eu.query_focus();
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
        self.overlay_rects_px.clear();
        self.occluded_focus_id = None;
        self.release_font();
    }

    fn create_edit_child(&self, parent: Hwnd, spec: &EditFieldSpec, is_dark: bool) -> Option<Hwnd> {
        create_edit_child_hwnd(parent, spec, self.font, is_dark)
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

#[cfg(test)]
#[path = "edit_host_tests.rs"]
mod tests;
