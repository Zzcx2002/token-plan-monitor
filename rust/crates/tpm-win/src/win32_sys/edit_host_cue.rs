//! Pure Win32 `GWLP_WNDPROC` subclass painting Dark-mode `EDIT` placeholder text
//! with `DARK_PALETTE.muted` (`#B4BAC6`, CR `9.07:1` on `#1F2229`) and zero GDI leaks.

use std::cell::RefCell;
use std::ptr;

use super::super::dynload::{
    gdi32, user32, Hdc, Hfont, Hgdiobj, Hwnd, Lparam, Lresult, Rect, Wparam,
};
use super::super::to_wide_nul;
use super::edit_user32;

const GWLP_WNDPROC: i32 = -4;
const WM_SETFOCUS: u32 = 0x0007;
const WM_KILLFOCUS: u32 = 0x0008;
const WM_SETTEXT: u32 = 0x000C;
const WM_PAINT: u32 = 0x000F;
const WM_GETFONT: u32 = 0x0031;
const WM_NCDESTROY: u32 = 0x0082;
const WM_PRINTCLIENT: u32 = 0x0318;
const EM_GETRECT: u32 = 0x00B2;
const EM_SETCUEBANNER: u32 = 0x1501;

const TRANSPARENT: i32 = 1;
const DT_LEFT: u32 = 0x0000;
const DT_VCENTER: u32 = 0x0004;
const DT_SINGLELINE: u32 = 0x0020;
const DT_NOPREFIX: u32 = 0x0800;
const DT_END_ELLIPSIS: u32 = 0x8000;

struct EditCueState {
    orig_proc: isize,
    is_dark: bool,
    cue_w: Vec<u16>,
}

thread_local! {
    static EDIT_CUE_MAP: RefCell<Vec<(usize, EditCueState)>> = const { RefCell::new(Vec::new()) };
}

fn dark_cue_colorref() -> u32 {
    let (r, g, b) =
        tpm_core::presentation::parse_hex_rgb(tpm_core::presentation::DARK_PALETTE.muted)
            .unwrap_or((0xB4, 0xBA, 0xC6));
    u32::from(r) | (u32::from(g) << 8) | (u32::from(b) << 16)
}

fn apply_native_cue_banner(hwnd: Hwnd, is_dark: bool, placeholder: &str) {
    let Some(eu) = edit_user32() else {
        return;
    };
    if is_dark {
        let empty = [0u16];
        // SAFETY: Clears comctl32 cue banner in Dark mode so subclass owns cue painting.
        unsafe {
            let _ = (eu.send_message_w)(hwnd, EM_SETCUEBANNER, 1, empty.as_ptr() as isize);
        }
    } else {
        let ph_w = to_wide_nul(placeholder);
        // SAFETY: `ph_w` stays alive across synchronous `EM_SETCUEBANNER`.
        unsafe {
            let _ = (eu.send_message_w)(hwnd, EM_SETCUEBANNER, 1, ph_w.as_ptr() as isize);
        }
    }
}

/// Install per-control cue subclass and synchronize native cue banner state.
pub(in crate::win32_sys) fn install_edit_cue_subclass(
    hwnd: Hwnd,
    is_dark: bool,
    placeholder: &str,
) {
    if hwnd.is_null() {
        return;
    }
    let Some(u) = user32() else {
        return;
    };
    let self_proc = edit_cue_wnd_proc as *const () as usize as isize;
    let key = hwnd as usize;
    let already_has_orig = EDIT_CUE_MAP.with(|m| m.borrow().iter().any(|(k, _)| *k == key));
    if !already_has_orig {
        // SAFETY: Subclasses owned child `EDIT` HWND on the UI thread; previous proc saved once.
        let prev = unsafe { (u.set_window_long_ptr_w)(hwnd, GWLP_WNDPROC, self_proc) };
        if prev != 0 && prev != self_proc {
            EDIT_CUE_MAP.with(|m| {
                m.borrow_mut().push((
                    key,
                    EditCueState {
                        orig_proc: prev,
                        is_dark,
                        cue_w: placeholder.encode_utf16().collect(),
                    },
                ));
            });
        }
    } else {
        EDIT_CUE_MAP.with(|m| {
            if let Some((_, st)) = m.borrow_mut().iter_mut().find(|(k, _)| *k == key) {
                st.is_dark = is_dark;
                st.cue_w = placeholder.encode_utf16().collect();
            }
        });
    }
    apply_native_cue_banner(hwnd, is_dark, placeholder);
}

/// Update cue text/theme on an already-subclassed child `EDIT` and force repaint.
pub(in crate::win32_sys) fn sync_edit_cue(hwnd: Hwnd, is_dark: bool, placeholder: &str) {
    if hwnd.is_null() {
        return;
    }
    let key = hwnd as usize;
    EDIT_CUE_MAP.with(|m| {
        if let Some((_, st)) = m.borrow_mut().iter_mut().find(|(k, _)| *k == key) {
            st.is_dark = is_dark;
            st.cue_w = placeholder.encode_utf16().collect();
        }
    });
    apply_native_cue_banner(hwnd, is_dark, placeholder);
    if let Some(eu) = edit_user32() {
        // SAFETY: Valid owned child `EDIT` HWND requiring repaint after cue/theme update.
        unsafe {
            let _ = (eu.invalidate_rect)(hwnd, ptr::null(), 0);
        }
    }
}

/// Restore original `EDIT` window proc and drop subclass state before `DestroyWindow`.
pub(in crate::win32_sys) fn remove_edit_cue_subclass(hwnd: Hwnd) {
    if hwnd.is_null() {
        return;
    }
    let entry = EDIT_CUE_MAP.with(|m| {
        let mut v = m.borrow_mut();
        let pos = v.iter().position(|(k, _)| *k == hwnd as usize)?;
        Some(v.swap_remove(pos).1)
    });
    if let (Some(st), Some(u)) = (entry, user32()) {
        if st.orig_proc != 0 {
            // SAFETY: Restores original `EDIT` wndproc saved during `install_edit_cue_subclass`.
            unsafe {
                let _ = (u.set_window_long_ptr_w)(hwnd, GWLP_WNDPROC, st.orig_proc);
            }
        }
    }
}

fn dark_cue_to_paint(hwnd: Hwnd) -> Option<Vec<u16>> {
    let eu = edit_user32()?;
    let cue = EDIT_CUE_MAP.with(|m| {
        let v = m.borrow();
        let (_, st) = v.iter().find(|(k, _)| *k == hwnd as usize)?;
        if !st.is_dark || st.cue_w.is_empty() {
            return None;
        }
        Some(st.cue_w.clone())
    })?;
    // SAFETY: Queries text length of valid owned child `EDIT` HWND on the UI thread.
    let len = unsafe { (eu.get_window_text_length_w)(hwnd) };
    if len != 0 || eu.query_focus() == hwnd {
        return None;
    }
    Some(cue)
}

fn paint_dark_cue(hwnd: Hwnd, hdc: Hdc, cue_w: &[u16]) {
    let (Some(u), Some(eu), Some(gdi)) = (user32(), edit_user32(), gdi32()) else {
        return;
    };
    let mut rc = Rect::default();
    // SAFETY: Standard `EM_GETRECT` query into initialized `Rect`.
    unsafe {
        let _ = (eu.send_message_w)(hwnd, EM_GETRECT, 0, (&mut rc as *mut Rect) as isize);
    }
    if rc.right <= rc.left || rc.bottom <= rc.top {
        // SAFETY: Fallback to client rect of valid child `EDIT` HWND.
        if unsafe { (u.get_client_rect)(hwnd, &mut rc) } == 0 {
            return;
        }
        rc.left += 1;
    }
    // SAFETY: Queries current control font without taking ownership (`0` GDI leak).
    let hfont = unsafe { (eu.send_message_w)(hwnd, WM_GETFONT, 0, 0) as Hfont };
    // SAFETY: Saves/restores DC font, bk mode, and text color unconditionally before return.
    unsafe {
        let prev_font = if !hfont.is_null() {
            (gdi.select_object)(hdc, hfont as Hgdiobj)
        } else {
            ptr::null_mut()
        };
        let prev_bk = (gdi.set_bk_mode)(hdc, TRANSPARENT);
        let prev_color = (gdi.set_text_color)(hdc, dark_cue_colorref());
        let flags = DT_LEFT | DT_SINGLELINE | DT_VCENTER | DT_END_ELLIPSIS | DT_NOPREFIX;
        let _ = (eu.draw_text_w)(hdc, cue_w.as_ptr(), cue_w.len() as i32, &mut rc, flags);
        let _ = (gdi.set_text_color)(hdc, prev_color);
        let _ = (gdi.set_bk_mode)(hdc, prev_bk);
        if !prev_font.is_null() {
            let _ = (gdi.select_object)(hdc, prev_font);
        }
    }
}

unsafe extern "system" fn edit_cue_wnd_proc(
    hwnd: Hwnd,
    msg: u32,
    wparam: Wparam,
    lparam: Lparam,
) -> Lresult {
    let orig_proc = EDIT_CUE_MAP.with(|m| {
        m.borrow()
            .iter()
            .find(|(k, _)| *k == hwnd as usize)
            .map(|(_, s)| s.orig_proc)
    });
    let Some(orig) = orig_proc.filter(|&p| p != 0) else {
        return match user32() {
            // SAFETY: Fallback forwarding when subclass state is already gone.
            Some(u) => unsafe { (u.def_window_proc_w)(hwnd, msg, wparam, lparam) },
            None => 0,
        };
    };
    if msg == WM_NCDESTROY {
        remove_edit_cue_subclass(hwnd);
        return match edit_user32() {
            // SAFETY: Forwards `WM_NCDESTROY` to the original `EDIT` wndproc.
            Some(eu) => unsafe { (eu.call_window_proc_w)(orig, hwnd, msg, wparam, lparam) },
            None => 0,
        };
    }
    let Some(eu) = edit_user32() else {
        return 0;
    };
    let dark_cue = if msg == WM_PAINT && wparam == 0 {
        let cue = dark_cue_to_paint(hwnd);
        if cue.is_some() {
            // SAFETY: Valid owned child `EDIT` HWND; expanding any partial dirty rect to the full
            // client area with erase before `orig`'s `BeginPaint` consumes and validates it
            // prevents double-blending anti-aliased cue edges without queueing extra paints.
            unsafe {
                let _ = (eu.invalidate_rect)(hwnd, ptr::null(), 1);
            }
        }
        cue
    } else {
        None
    };
    // SAFETY: `orig` is the original `EDIT` wndproc; no `RefCell` borrow is held across this call.
    let res = unsafe { (eu.call_window_proc_w)(orig, hwnd, msg, wparam, lparam) };
    match msg {
        WM_SETFOCUS | WM_KILLFOCUS | WM_SETTEXT => {
            let is_dark = EDIT_CUE_MAP.with(|m| {
                m.borrow()
                    .iter()
                    .find(|(k, _)| *k == hwnd as usize)
                    .is_some_and(|(_, s)| s.is_dark)
            });
            if is_dark {
                // SAFETY: Valid owned child `EDIT` HWND requiring cue redraw after focus/text change.
                unsafe {
                    let _ = (eu.invalidate_rect)(hwnd, ptr::null(), 0);
                }
            }
        }
        WM_PAINT => {
            if wparam != 0 {
                if let Some(cue_w) = dark_cue_to_paint(hwnd) {
                    paint_dark_cue(hwnd, wparam as Hdc, &cue_w);
                }
            } else if let Some(cue_w) = dark_cue {
                if let Some(u) = user32() {
                    // SAFETY: Paired `GetDC`/`ReleaseDC` around Dark cue overlay draw.
                    let hdc = unsafe { (u.get_dc)(hwnd) };
                    if !hdc.is_null() {
                        paint_dark_cue(hwnd, hdc, &cue_w);
                        // SAFETY: Matches `GetDC` above unconditionally.
                        unsafe {
                            let _ = (u.release_dc)(hwnd, hdc);
                        }
                    }
                }
            }
        }
        WM_PRINTCLIENT if wparam != 0 => {
            if let Some(cue_w) = dark_cue_to_paint(hwnd) {
                paint_dark_cue(hwnd, wparam as Hdc, &cue_w);
            }
        }
        _ => {}
    }
    res
}

#[cfg(test)]
pub(crate) fn test_capture_print_window(
    hwnd: Hwnd,
    hdc: Hdc,
    invalidate: bool,
) -> Result<(), String> {
    use super::super::dynload::{load_lib, load_sym, Bool};
    let user32_mod = load_lib("user32.dll").ok_or("user32.dll unavailable")?;
    let gdi32_mod = load_lib("gdi32.dll").ok_or("gdi32.dll unavailable")?;
    // SAFETY: Exact Win32 `PrintWindow` signature (`PW_RENDERFULLCONTENT = 2`).
    let print_window: unsafe extern "system" fn(Hwnd, Hdc, u32) -> Bool =
        unsafe { load_sym(user32_mod, b"PrintWindow\0").ok_or("PrintWindow unavailable")? };
    // SAFETY: Exact Win32 `UpdateWindow` signature.
    let update_window: unsafe extern "system" fn(Hwnd) -> Bool =
        unsafe { load_sym(user32_mod, b"UpdateWindow\0").ok_or("UpdateWindow unavailable")? };
    // SAFETY: Exact Win32 `GdiFlush` signature.
    let gdi_flush: unsafe extern "system" fn() -> Bool =
        unsafe { load_sym(gdi32_mod, b"GdiFlush\0").ok_or("GdiFlush unavailable")? };
    if invalidate {
        let eu = edit_user32().ok_or("edit_user32 unavailable")?;
        // SAFETY: Valid owned `hwnd` invalidated before pumping paint messages.
        unsafe {
            let _ = (eu.invalidate_rect)(hwnd, ptr::null(), 1);
        }
        super::super::window::pump_messages();
        // SAFETY: Synchronously flushes any pending `WM_PAINT` on valid owned `hwnd`.
        unsafe {
            let _ = update_window(hwnd);
        }
    }
    // SAFETY: Flushes thread-local GDI batch before `PrintWindow` captures the surface.
    unsafe {
        let _ = gdi_flush();
    }
    // SAFETY: Valid owned `hwnd` and live memory `hdc`.
    let ok = unsafe { print_window(hwnd, hdc, 2) };
    if ok == 0 {
        Err("PrintWindow(PW_RENDERFULLCONTENT=2) failed".to_string())
    } else {
        Ok(())
    }
}
