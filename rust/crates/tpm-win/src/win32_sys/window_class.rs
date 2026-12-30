//! Window class registration (embedded `app.ico` + `IDC_ARROW`) and message pump helpers.

use std::ptr;

use super::dynload::{user32, GetModuleHandleW, Hicon, Msg, WndClassExW};
use super::dynload_ui::user32_ui;
use super::to_wide_nul;
use super::window_proc::wnd_proc;
use super::window_proc_nc::IDC_ARROW;

pub const WM_QUIT: u32 = 0x0012;
const ERROR_CLASS_ALREADY_EXISTS: i32 = 1410;
const PM_REMOVE: u32 = 0x0001;
const IMAGE_ICON: u32 = 1;
const LR_DEFAULTSIZE: u32 = 0x0040;
const LR_SHARED: u32 = 0x8000;
const IDI_APPLICATION: u16 = 32512;
const APP_ICON_RES_ID: u16 = 1;
const SM_CXSMICON: i32 = 49;
const SM_CYSMICON: i32 = 50;

/// Load the embedded `assets/app.ico` resource (ID `1` from `build.rs`) once using
/// `LR_DEFAULTSIZE | LR_SHARED` (single shared handle avoids +3 extra GDI handles from a
/// separate `16x16` icon bitmap), falling back to `IDI_APPLICATION` only if missing.
///
/// # Safety
/// `hinst` must be a valid module instance handle (or null when loading the system fallback).
unsafe fn load_app_icon_shared(hinst: *mut std::ffi::c_void) -> Hicon {
    let Some(ui) = user32_ui() else {
        return ptr::null_mut();
    };
    // SAFETY: Shared resource icon handle requires no manual destruction.
    unsafe {
        let icon = (ui.load_image_w)(
            hinst,
            APP_ICON_RES_ID as usize as *const u16,
            IMAGE_ICON,
            0,
            0,
            LR_DEFAULTSIZE | LR_SHARED,
        );
        if !icon.is_null() {
            return icon;
        }
        (ui.load_icon_w)(ptr::null_mut(), IDI_APPLICATION as usize as *const u16)
    }
}

/// Load the embedded `SM_CXSMICON x SM_CYSMICON` icon frame without `LR_DEFAULTSIZE`.
///
/// # Safety
/// `hinst` must be a valid module instance handle.
unsafe fn load_app_icon_small_shared(hinst: *mut std::ffi::c_void, fallback: Hicon) -> Hicon {
    let Some(ui) = user32_ui() else {
        return fallback;
    };
    // SAFETY: Shared resource icon handle requires no manual destruction.
    unsafe {
        let cx = (ui.get_system_metrics)(SM_CXSMICON).max(16);
        let cy = (ui.get_system_metrics)(SM_CYSMICON).max(16);
        let icon = (ui.load_image_w)(
            hinst,
            APP_ICON_RES_ID as usize as *const u16,
            IMAGE_ICON,
            cx,
            cy,
            LR_SHARED,
        );
        if icon.is_null() {
            fallback
        } else {
            icon
        }
    }
}

/// Idempotently register `class_name` for the current module instance,
/// treating `ERROR_CLASS_ALREADY_EXISTS (1410)` as success.
/// Only the visible taskbar window class passes `with_icon = true`.
pub(super) fn ensure_class_registered(class_name: &str, with_icon: bool) -> Result<(), String> {
    let Some(u) = user32() else {
        return Err("user32.dll unavailable".to_string());
    };
    let class_w = to_wide_nul(class_name);
    // SAFETY: Retrieves current executable module handle.
    let hinst = unsafe { GetModuleHandleW(ptr::null()) };
    // SAFETY: Shared system/module cursor & icon handles require no manual destruction.
    let (h_cursor, h_icon, h_icon_sm) = unsafe {
        let cursor = user32_ui()
            .map(|ui| (ui.load_cursor_w)(ptr::null_mut(), IDC_ARROW as usize as *const u16))
            .unwrap_or(ptr::null_mut());
        let (icon, icon_sm) = if with_icon {
            let big = load_app_icon_shared(hinst);
            (big, load_app_icon_small_shared(hinst, big))
        } else {
            (ptr::null_mut(), ptr::null_mut())
        };
        (cursor, icon, icon_sm)
    };
    let wc = WndClassExW {
        cb_size: std::mem::size_of::<WndClassExW>() as u32,
        style: 0x0008, // CS_DBLCLKS (no CS_HREDRAW/CS_VREDRAW)
        lpfn_wnd_proc: Some(wnd_proc),
        cb_cls_extra: 0,
        cb_wnd_extra: 0,
        h_instance: hinst,
        h_icon,
        h_cursor,
        hbr_background: ptr::null_mut(),
        lpsz_menu_name: ptr::null(),
        lpsz_class_name: class_w.as_ptr(),
        h_icon_sm,
    };
    // SAFETY: `wc` and `class_w` remain valid across `RegisterClassExW`.
    let atom = unsafe { (u.register_class_ex_w)(&wc) };
    if atom != 0 {
        return Ok(());
    }
    let err = std::io::Error::last_os_error();
    if err.raw_os_error() == Some(ERROR_CLASS_ALREADY_EXISTS) {
        return Ok(());
    }
    Err(format!("RegisterClassExW failed for {class_name}: {err}"))
}

/// Keys forwarded from focused child `EDIT` controls to the parent `MainWindowSurface` (`P1-16`).
pub(crate) const fn should_forward_edit_keydown(vk: u16, ctrl_down: bool) -> bool {
    matches!(vk, 0x09 | 0x0D | 0x1B | 0x74)
        || (ctrl_down && matches!(vk, 0x52 | 0x42 | 0x31..=0x35))
}

/// Drain pending Win32 messages without blocking.
/// Returns `true` when `WM_QUIT` was received so the caller exits cleanly.
pub fn pump_messages() -> bool {
    let Some(u) = user32() else {
        return false;
    };
    let mut msg = Msg {
        hwnd: ptr::null_mut(),
        message: 0,
        wparam: 0,
        lparam: 0,
        time: 0,
        pt: Default::default(),
    };
    // SAFETY: Standard non-blocking Win32 message pump checking `WM_QUIT`.
    unsafe {
        while (u.peek_message_w)(&mut msg, ptr::null_mut(), 0, 0, PM_REMOVE) != 0 {
            if msg.message == WM_QUIT {
                return true;
            }
            // Intercept Tab/Esc/F5/Ctrl+R/Ctrl+B/Ctrl+1..5 strictly on EditHost-managed child EDITs.
            if msg.message == 0x0100 && super::edit_host::is_edit_host_hwnd(msg.hwnd as usize) {
                let vk = (msg.wparam & 0xFFFF) as u16;
                if let Some(ui) = user32_ui() {
                    let ctrl_down = ((ui.get_async_key_state)(0x11) as u16 & 0x8000) != 0;
                    if should_forward_edit_keydown(vk, ctrl_down) {
                        let parent = (ui.get_parent)(msg.hwnd);
                        if !parent.is_null() {
                            super::events::push_window_event(
                                parent as usize,
                                super::events::WindowEvent::KeyDown { vk },
                            );
                            continue;
                        }
                    }
                }
            }
            (u.translate_message)(&msg);
            (u.dispatch_message_w)(&msg);
        }
    }
    false
}

/// Create a dedicated hidden top-level `0x0` `WS_POPUP` owner HWND for tray registration
/// (NEVER `HWND_MESSAGE`, so broadcast `TaskbarCreated` messages arrive reliably).
pub(super) fn create_tray_owner_raw(
    class_name: &str,
    ex_style: u32,
    style: u32,
) -> Result<super::dynload::Hwnd, String> {
    let u = user32().ok_or_else(|| "failed to load user32.dll".to_string())?;
    ensure_class_registered(class_name, false)?;
    let class_w = to_wide_nul(class_name);
    let title_w = to_wide_nul("TPM Tray Owner");
    // SAFETY: Current module handle.
    let hinst = unsafe { GetModuleHandleW(ptr::null()) };
    // SAFETY: Top-level hidden `0x0` `WS_POPUP` (`hwnd_parent = NULL`, never `HWND_MESSAGE`).
    let hwnd = unsafe {
        (u.create_window_ex_w)(
            ex_style,
            class_w.as_ptr(),
            title_w.as_ptr(),
            style,
            0,
            0,
            0,
            0,
            ptr::null_mut(),
            ptr::null_mut(),
            hinst,
            ptr::null_mut(),
        )
    };
    if hwnd.is_null() {
        return Err(format!(
            "CreateWindowExW(tray owner) failed: {}",
            std::io::Error::last_os_error()
        ));
    }
    Ok(hwnd)
}

const HWND_TOPMOST: super::dynload::Hwnd = -1isize as super::dynload::Hwnd;
const HWND_NOTOPMOST: super::dynload::Hwnd = -2isize as super::dynload::Hwnd;
const SWP_NOACTIVATE: u32 = 0x0010;
const SWP_FRAMECHANGED: u32 = 0x0020;
const GWL_EXSTYLE: i32 = -20;

/// Apply `HWND_TOPMOST`/`HWND_NOTOPMOST` and retry once with `SWP_FRAMECHANGED` if `WS_EX_TOPMOST`
/// (`0x08`) does not reflect the requested band immediately.
pub(super) fn set_window_topmost(hwnd: super::dynload::Hwnd, topmost: bool) {
    let Some(u) = user32() else {
        return;
    };
    let z = if topmost {
        HWND_TOPMOST
    } else {
        HWND_NOTOPMOST
    };
    // SAFETY: Updates z-order band for valid `hwnd` without moving, resizing, or activating.
    let ok = unsafe { (u.set_window_pos)(hwnd, z, 0, 0, 0, 0, 0x0001 | 0x0002 | SWP_NOACTIVATE) };
    // SAFETY: Queries `GWL_EXSTYLE` for valid `hwnd`.
    let ex1 = unsafe { (u.get_window_long_ptr_w)(hwnd, GWL_EXSTYLE) };
    if ok == 0 || ((ex1 & 0x08) != 0) != topmost {
        // Classic Win11 Z-order band reset: bounce through opposite band before re-applying.
        if topmost {
            // SAFETY: Valid `hwnd`; harmless bounce to nudge DWM topmost band.
            unsafe {
                let _ = (u.set_window_pos)(
                    hwnd,
                    HWND_NOTOPMOST,
                    0,
                    0,
                    0,
                    0,
                    0x0001 | 0x0002 | SWP_NOACTIVATE,
                );
            }
        }
        // SAFETY: Retries once with `SWP_FRAMECHANGED` so DWM commits the topmost band.
        let ok2 = unsafe {
            (u.set_window_pos)(
                hwnd,
                z,
                0,
                0,
                0,
                0,
                0x0001 | 0x0002 | SWP_NOACTIVATE | SWP_FRAMECHANGED,
            )
        };
        // SAFETY: Queries `GWL_EXSTYLE` for valid `hwnd`.
        let ex2 = unsafe { (u.get_window_long_ptr_w)(hwnd, GWL_EXSTYLE) };
        if ok2 == 0 || ((ex2 & 0x08) != 0) != topmost {
            crate::logging::log_warn_rate_limited(
                "win32",
                "set_topmost",
                std::time::Duration::from_secs(10),
                &format!(
                    "set_topmost({topmost}) mismatch: ok={ok}/{ok2} ex_style=0x{ex2:X} err={}",
                    std::io::Error::last_os_error()
                ),
            );
        }
    }
}

#[allow(clippy::too_many_arguments)]
pub(super) fn create_raw_hwnd(
    ex_style: u32,
    class_w: &[u16],
    title_w: &[u16],
    style: u32,
    x: i32,
    y: i32,
    width: i32,
    height: i32,
    hinst: *mut std::ffi::c_void,
) -> super::dynload::Hwnd {
    let Some(u) = user32() else {
        return ptr::null_mut();
    };
    // SAFETY: Caller ensures window class is registered and UTF-16 slices are NUL-terminated.
    unsafe {
        (u.create_window_ex_w)(
            ex_style,
            class_w.as_ptr(),
            title_w.as_ptr(),
            style,
            x,
            y,
            width.max(1),
            height.max(1),
            ptr::null_mut(),
            ptr::null_mut(),
            hinst,
            ptr::null_mut(),
        )
    }
}

/// Drain pending Win32 messages with a scoped synchronous modal resize callback (`D-57`).
///
/// The hook is removed via RAII `Drop` even if `DispatchMessageW` or the callback unwinds.
pub fn pump_messages_with_modal_resize<F: FnMut(super::events::ModalResizeEvent)>(
    mut on_modal: F,
) -> bool {
    let cb: &mut (dyn FnMut(super::events::ModalResizeEvent) + '_) = &mut on_modal;
    // SAFETY: The erased trait-object pointer is only dereferenced synchronously on the current
    // UI thread during `pump_messages()` below, and `_guard` restores the previous hook on drop.
    let ptr: *mut (dyn FnMut(super::events::ModalResizeEvent) + 'static) =
        unsafe { std::mem::transmute(cb as *mut dyn FnMut(super::events::ModalResizeEvent)) };
    // SAFETY: `ptr` points to `on_modal` on this stack frame, strictly outliving `_guard`.
    let _guard = unsafe { super::window_proc::install_modal_resize_hook(ptr) };
    pump_messages()
}

/// Post `WM_QUIT` with `exit_code` to exit the main event loop cleanly.
pub fn post_quit_message(exit_code: i32) {
    if let Some(u) = user32_ui() {
        // SAFETY: Standard Win32 `PostQuitMessage` on the UI thread.
        unsafe {
            (u.post_quit_message)(exit_code);
        }
    }
}
