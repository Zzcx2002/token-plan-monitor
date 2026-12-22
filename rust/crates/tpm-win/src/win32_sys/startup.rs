//! HKCU Run launch-at-startup helper (lazily loads `advapi32.dll`, zero static PE imports).

use std::ffi::{c_char, c_void};
use std::ptr;
use std::sync::OnceLock;

use super::dynload::{GetProcAddress, LoadLibraryW};
use super::to_wide_nul;

const HKEY_CURRENT_USER: isize = -0x7FFF_FFFFisize;
const KEY_READ: u32 = 0x20019;
const KEY_SET_VALUE: u32 = 0x0002;
const REG_SZ: u32 = 1;
const RUN_SUBKEY: &str = "Software\\Microsoft\\Windows\\CurrentVersion\\Run";
const VALUE_NAME: &str = "TokenPlanMonitor";

struct StartupAdvapi {
    reg_open_key_ex_w: unsafe extern "system" fn(isize, *const u16, u32, u32, *mut isize) -> i32,
    reg_query_value_ex_w:
        unsafe extern "system" fn(isize, *const u16, *mut u32, *mut u32, *mut u8, *mut u32) -> i32,
    reg_set_value_ex_w:
        unsafe extern "system" fn(isize, *const u16, u32, u32, *const u8, u32) -> i32,
    reg_delete_value_w: unsafe extern "system" fn(isize, *const u16) -> i32,
    reg_close_key: unsafe extern "system" fn(isize) -> i32,
}

static STARTUP_ADVAPI: OnceLock<Option<StartupAdvapi>> = OnceLock::new();

unsafe fn load_sym<T: Copy>(m: *mut c_void, name: &[u8]) -> Option<T> {
    // SAFETY: Valid module handle and NUL-terminated ASCII name.
    let p = unsafe { GetProcAddress(m, name.as_ptr().cast::<c_char>()) };
    if p.is_null() {
        return None;
    }
    // SAFETY: Exact Win32 `advapi32.dll` signature.
    Some(unsafe { std::mem::transmute_copy::<*mut c_void, T>(&p) })
}

fn advapi() -> Option<&'static StartupAdvapi> {
    STARTUP_ADVAPI
        .get_or_init(|| {
            let wide = to_wide_nul("advapi32.dll");
            // SAFETY: Valid NUL-terminated UTF-16 DLL name.
            let m = unsafe { LoadLibraryW(wide.as_ptr()) };
            if m.is_null() {
                return None;
            }
            // SAFETY: Exact `advapi32.dll` registry export signatures.
            unsafe {
                Some(StartupAdvapi {
                    reg_open_key_ex_w: load_sym(m, b"RegOpenKeyExW\0")?,
                    reg_query_value_ex_w: load_sym(m, b"RegQueryValueExW\0")?,
                    reg_set_value_ex_w: load_sym(m, b"RegSetValueExW\0")?,
                    reg_delete_value_w: load_sym(m, b"RegDeleteValueW\0")?,
                    reg_close_key: load_sym(m, b"RegCloseKey\0")?,
                })
            }
        })
        .as_ref()
}

pub fn is_launch_at_startup_enabled() -> bool {
    let Some(a) = advapi() else {
        return false;
    };
    let sub = to_wide_nul(RUN_SUBKEY);
    let name = to_wide_nul(VALUE_NAME);
    let mut hkey: isize = 0;
    // SAFETY: Queries HKCU Run key existence read-only.
    let rc =
        unsafe { (a.reg_open_key_ex_w)(HKEY_CURRENT_USER, sub.as_ptr(), 0, KEY_READ, &mut hkey) };
    if rc != 0 {
        return false;
    }
    let mut ty: u32 = 0;
    let mut size: u32 = 0;
    // SAFETY: Queries byte length of value without mutating registry.
    let q = unsafe {
        (a.reg_query_value_ex_w)(
            hkey,
            name.as_ptr(),
            ptr::null_mut(),
            &mut ty,
            ptr::null_mut(),
            &mut size,
        )
    };
    // SAFETY: Closes handle opened by `RegOpenKeyExW`.
    unsafe {
        let _ = (a.reg_close_key)(hkey);
    }
    q == 0 && size > 2
}

pub fn set_launch_at_startup(enabled: bool) -> Result<(), String> {
    let a = advapi().ok_or_else(|| "advapi32.dll unavailable".to_string())?;
    let sub = to_wide_nul(RUN_SUBKEY);
    let name = to_wide_nul(VALUE_NAME);
    let mut hkey: isize = 0;
    // SAFETY: Opens HKCU Run key with `KEY_SET_VALUE`.
    let rc = unsafe {
        (a.reg_open_key_ex_w)(HKEY_CURRENT_USER, sub.as_ptr(), 0, KEY_SET_VALUE, &mut hkey)
    };
    if rc != 0 {
        return Err(format!("RegOpenKeyExW failed: {rc}"));
    }
    let result = if enabled {
        let exe = std::env::current_exe().map_err(|e| e.to_string())?;
        let quoted = format!("\"{}\"", exe.display());
        let val_w = to_wide_nul(&quoted);
        let bytes = (val_w.len() * 2) as u32;
        // SAFETY: `val_w` is NUL-terminated UTF-16 `REG_SZ`.
        let st = unsafe {
            (a.reg_set_value_ex_w)(
                hkey,
                name.as_ptr(),
                0,
                REG_SZ,
                val_w.as_ptr().cast::<u8>(),
                bytes,
            )
        };
        if st == 0 {
            Ok(())
        } else {
            Err(format!("RegSetValueExW failed: {st}"))
        }
    } else {
        // SAFETY: Deletes only our own `TokenPlanMonitor` value.
        let st = unsafe { (a.reg_delete_value_w)(hkey, name.as_ptr()) };
        if st == 0 || st == 2 {
            Ok(())
        } else {
            Err(format!("RegDeleteValueW failed: {st}"))
        }
    };
    // SAFETY: Closes handle opened by `RegOpenKeyExW`.
    unsafe {
        let _ = (a.reg_close_key)(hkey);
    }
    result
}
