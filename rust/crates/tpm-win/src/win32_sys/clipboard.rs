//! Lazy runtime Win32 clipboard helper (UTF-16 `CF_UNICODETEXT`).
//! Zero static PE imports of `user32.dll`; uses lazy `LoadLibraryW` / `GetProcAddress`.

use std::ffi::{c_char, c_void};
use std::ptr;
use std::sync::OnceLock;

use super::dynload::{Bool, GetProcAddress, Handle, Hmodule, Hwnd, LoadLibraryW};
use super::to_wide_nul;

const CF_UNICODETEXT: u32 = 13;
const GMEM_MOVEABLE: u32 = 0x0002;

struct ClipboardApis {
    open_clipboard: unsafe extern "system" fn(Hwnd) -> Bool,
    close_clipboard: unsafe extern "system" fn() -> Bool,
    empty_clipboard: unsafe extern "system" fn() -> Bool,
    set_clipboard_data: unsafe extern "system" fn(u32, Handle) -> Handle,
    global_alloc: unsafe extern "system" fn(u32, usize) -> Handle,
    global_lock: unsafe extern "system" fn(Handle) -> *mut c_void,
    global_unlock: unsafe extern "system" fn(Handle) -> Bool,
    global_free: unsafe extern "system" fn(Handle) -> Handle,
}

static CLIPBOARD_APIS: OnceLock<Option<ClipboardApis>> = OnceLock::new();

/// # Safety
/// `module` must be valid, `name` NUL-terminated ASCII, and `T` must match the target ABI.
unsafe fn load_sym<T: Copy>(module: Hmodule, name: &[u8]) -> Option<T> {
    // SAFETY: Caller guarantees `module` validity and `name` NUL-termination.
    let ptr = unsafe { GetProcAddress(module, name.as_ptr().cast::<c_char>()) };
    if ptr.is_null() {
        return None;
    }
    // SAFETY: Caller guarantees `T` matches exported signature.
    Some(unsafe { std::mem::transmute_copy::<*mut c_void, T>(&ptr) })
}

fn load_lib(name: &str) -> Option<Hmodule> {
    let wide = to_wide_nul(name);
    // SAFETY: `wide` is a valid NUL-terminated UTF-16 DLL name.
    let m = unsafe { LoadLibraryW(wide.as_ptr()) };
    if m.is_null() {
        None
    } else {
        Some(m)
    }
}

fn apis() -> Option<&'static ClipboardApis> {
    CLIPBOARD_APIS
        .get_or_init(|| {
            let u32_mod = load_lib("user32.dll")?;
            let k32_mod = load_lib("kernel32.dll")?;
            // SAFETY: Exact Win32 `user32.dll` and `kernel32.dll` export signatures.
            unsafe {
                Some(ClipboardApis {
                    open_clipboard: load_sym(u32_mod, b"OpenClipboard\0")?,
                    close_clipboard: load_sym(u32_mod, b"CloseClipboard\0")?,
                    empty_clipboard: load_sym(u32_mod, b"EmptyClipboard\0")?,
                    set_clipboard_data: load_sym(u32_mod, b"SetClipboardData\0")?,
                    global_alloc: load_sym(k32_mod, b"GlobalAlloc\0")?,
                    global_lock: load_sym(k32_mod, b"GlobalLock\0")?,
                    global_unlock: load_sym(k32_mod, b"GlobalUnlock\0")?,
                    global_free: load_sym(k32_mod, b"GlobalFree\0")?,
                })
            }
        })
        .as_ref()
}

/// Write `text` as `CF_UNICODETEXT` to the Windows clipboard owned by `hwnd` (or null).
pub fn set_clipboard_text(hwnd: Hwnd, text: &str) -> Result<(), String> {
    let api = apis().ok_or_else(|| "clipboard APIs unavailable".to_string())?;
    let wide = to_wide_nul(text);
    let byte_len = wide
        .len()
        .checked_mul(std::mem::size_of::<u16>())
        .ok_or_else(|| "clipboard text too large".to_string())?;

    // SAFETY: Standard Win32 OpenClipboard/EmptyClipboard/GlobalAlloc/SetClipboardData sequence.
    // Ownership of `hmem` transfers to the OS ONLY when `SetClipboardData` returns non-null.
    unsafe {
        if (api.open_clipboard)(hwnd) == 0 {
            return Err("OpenClipboard failed".to_string());
        }
        let result = (|| -> Result<(), String> {
            if (api.empty_clipboard)() == 0 {
                return Err("EmptyClipboard failed".to_string());
            }
            let hmem = (api.global_alloc)(GMEM_MOVEABLE, byte_len);
            if hmem.is_null() {
                return Err("GlobalAlloc failed".to_string());
            }
            let dst = (api.global_lock)(hmem);
            if dst.is_null() {
                let _ = (api.global_free)(hmem);
                return Err("GlobalLock failed".to_string());
            }
            ptr::copy_nonoverlapping(wide.as_ptr().cast::<u8>(), dst.cast::<u8>(), byte_len);
            let _ = (api.global_unlock)(hmem);
            let placed = (api.set_clipboard_data)(CF_UNICODETEXT, hmem);
            if placed.is_null() {
                let _ = (api.global_free)(hmem);
                return Err("SetClipboardData failed".to_string());
            }
            Ok(())
        })();
        let _ = (api.close_clipboard)();
        result
    }
}
