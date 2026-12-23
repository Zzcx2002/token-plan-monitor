//! HKCU Run launch-at-startup helper (lazily loads `advapi32.dll`, zero static PE imports).

use std::ffi::{c_char, c_void};
use std::path::Path;
use std::ptr;
use std::sync::OnceLock;

use super::dynload::{GetProcAddress, LoadLibraryW};
use super::to_wide_nul;

const HKEY_CURRENT_USER: isize = -0x7FFF_FFFFisize;
const KEY_READ: u32 = 0x20019;
const KEY_SET_VALUE: u32 = 0x0002;
const REG_SZ: u32 = 1;
const ERROR_FILE_NOT_FOUND: i32 = 2;
const MAX_RUN_VALUE_BYTES: u32 = 65_536;
const RUN_SUBKEY: &str = "Software\\Microsoft\\Windows\\CurrentVersion\\Run";
const VALUE_NAME: &str = "TokenPlanMonitor";

type RegCreateKeyExWFn = unsafe extern "system" fn(
    isize,
    *const u16,
    u32,
    *const u16,
    u32,
    u32,
    *const c_void,
    *mut isize,
    *mut u32,
) -> i32;

struct StartupAdvapi {
    reg_open_key_ex_w: unsafe extern "system" fn(isize, *const u16, u32, u32, *mut isize) -> i32,
    reg_create_key_ex_w: RegCreateKeyExWFn,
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
                    reg_create_key_ex_w: load_sym(m, b"RegCreateKeyExW\0")?,
                    reg_query_value_ex_w: load_sym(m, b"RegQueryValueExW\0")?,
                    reg_set_value_ex_w: load_sym(m, b"RegSetValueExW\0")?,
                    reg_delete_value_w: load_sym(m, b"RegDeleteValueW\0")?,
                    reg_close_key: load_sym(m, b"RegCloseKey\0")?,
                })
            }
        })
        .as_ref()
}

pub(crate) fn normalize_startup_exe_path(raw: &str) -> String {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return String::new();
    }
    let extracted = if let Some(rest) = trimmed.strip_prefix('"') {
        let Some(end_quote) = rest.find('"') else {
            return String::new();
        };
        rest[..end_quote].trim()
    } else {
        trimmed
    };
    if extracted.is_empty() {
        return String::new();
    }
    let normalized = extracted.replace('/', "\\");
    let stripped = normalized
        .strip_prefix(r"\\?\")
        .unwrap_or(normalized.as_str());
    stripped.to_lowercase()
}

pub(crate) fn startup_value_matches_exe(raw_reg_value: &str, current_exe: &Path) -> bool {
    let reg_norm = normalize_startup_exe_path(raw_reg_value);
    if reg_norm.is_empty() {
        return false;
    }
    let exe_norm = normalize_startup_exe_path(&current_exe.to_string_lossy());
    !exe_norm.is_empty() && reg_norm == exe_norm
}

pub fn is_launch_at_startup_enabled() -> bool {
    let Ok(current_exe) = std::env::current_exe() else {
        return false;
    };
    let Some(a) = advapi() else {
        return false;
    };
    let sub = to_wide_nul(RUN_SUBKEY);
    let name = to_wide_nul(VALUE_NAME);
    let mut hkey: isize = 0;
    // SAFETY: Queries HKCU Run key read-only.
    let rc =
        unsafe { (a.reg_open_key_ex_w)(HKEY_CURRENT_USER, sub.as_ptr(), 0, KEY_READ, &mut hkey) };
    if rc != 0 {
        return false;
    }
    let mut ty: u32 = 0;
    let mut size: u32 = 0;
    // SAFETY: Queries byte length and type of value without mutating registry.
    let q_len = unsafe {
        (a.reg_query_value_ex_w)(
            hkey,
            name.as_ptr(),
            ptr::null_mut(),
            &mut ty,
            ptr::null_mut(),
            &mut size,
        )
    };
    let mut enabled = false;
    if q_len == 0 && ty == REG_SZ && (2..=MAX_RUN_VALUE_BYTES).contains(&size) {
        let mut buf = vec![0u16; (size as usize).div_ceil(2)];
        let mut read_bytes = (buf.len() * 2) as u32;
        // SAFETY: `buf` is sized for at least `size` bytes reported by `RegQueryValueExW`.
        let q_val = unsafe {
            (a.reg_query_value_ex_w)(
                hkey,
                name.as_ptr(),
                ptr::null_mut(),
                &mut ty,
                buf.as_mut_ptr().cast::<u8>(),
                &mut read_bytes,
            )
        };
        if q_val == 0 && ty == REG_SZ {
            let units = (read_bytes as usize / 2).min(buf.len());
            let end = buf[..units].iter().position(|&c| c == 0).unwrap_or(units);
            let value = String::from_utf16_lossy(&buf[..end]);
            enabled = startup_value_matches_exe(&value, &current_exe);
        }
    }
    // SAFETY: Closes handle opened by `RegOpenKeyExW`.
    unsafe {
        let _ = (a.reg_close_key)(hkey);
    }
    enabled
}

struct RegKeyGuard<'a>(&'a StartupAdvapi, isize);

impl Drop for RegKeyGuard<'_> {
    fn drop(&mut self) {
        if self.1 != 0 {
            // SAFETY: Closes handle opened by `RegCreateKeyExW` or `RegOpenKeyExW` once.
            unsafe {
                let _ = (self.0.reg_close_key)(self.1);
            }
            self.1 = 0;
        }
    }
}

pub fn set_launch_at_startup(enabled: bool) -> Result<(), String> {
    let exe_quoted = if enabled {
        let exe = std::env::current_exe().map_err(|e| e.to_string())?;
        Some(format!("\"{}\"", exe.display()))
    } else {
        None
    };
    let a = advapi().ok_or_else(|| "advapi32.dll unavailable".to_string())?;
    let sub = to_wide_nul(RUN_SUBKEY);
    let name = to_wide_nul(VALUE_NAME);
    let mut hkey: isize = 0;
    if let Some(quoted) = exe_quoted {
        // SAFETY: Creates or opens HKCU Run key with `KEY_SET_VALUE` so missing key succeeds.
        let rc = unsafe {
            (a.reg_create_key_ex_w)(
                HKEY_CURRENT_USER,
                sub.as_ptr(),
                0,
                ptr::null(),
                0,
                KEY_SET_VALUE,
                ptr::null(),
                &mut hkey,
                ptr::null_mut(),
            )
        };
        if rc != 0 {
            return Err(format!("RegCreateKeyExW failed: {rc}"));
        }
        let _guard = RegKeyGuard(a, hkey);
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
        // SAFETY: Opens HKCU Run key with `KEY_SET_VALUE`; missing key means already disabled.
        let rc = unsafe {
            (a.reg_open_key_ex_w)(HKEY_CURRENT_USER, sub.as_ptr(), 0, KEY_SET_VALUE, &mut hkey)
        };
        if rc == ERROR_FILE_NOT_FOUND {
            return Ok(());
        }
        if rc != 0 {
            return Err(format!("RegOpenKeyExW failed: {rc}"));
        }
        let _guard = RegKeyGuard(a, hkey);
        // SAFETY: Deletes only our own `TokenPlanMonitor` value.
        let st = unsafe { (a.reg_delete_value_w)(hkey, name.as_ptr()) };
        if st == 0 || st == ERROR_FILE_NOT_FOUND {
            Ok(())
        } else {
            Err(format!("RegDeleteValueW failed: {st}"))
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn startup_path_unquotes_normalizes_and_compares() {
        let exe = Path::new(r"E:\Apps\TokenPlanMonitor\TokenPlanMonitor.exe");
        assert!(startup_value_matches_exe(
            r#""E:\Apps\TokenPlanMonitor\TokenPlanMonitor.exe""#,
            exe
        ));
        assert!(startup_value_matches_exe(
            r"  e:/apps/tokenplanmonitor/tokenplanmonitor.exe  ",
            exe
        ));
        assert!(startup_value_matches_exe(
            r#""\\?\E:\APPS\TokenPlanMonitor\TokenPlanMonitor.exe" --minimized"#,
            exe
        ));
        assert!(!startup_value_matches_exe(
            r#""C:\Python312\pythonw.exe" -m token_plan_monitor"#,
            exe
        ));
        assert!(!startup_value_matches_exe(
            r"C:\Python312\pythonw.exe -m token_plan_monitor",
            exe
        ));
        assert!(!startup_value_matches_exe(
            r#""E:\Moved\TokenPlanMonitor\TokenPlanMonitor.exe""#,
            exe
        ));
        assert!(!startup_value_matches_exe("", exe));
        assert!(!startup_value_matches_exe(
            r#""E:\unterminated\path.exe"#,
            exe
        ));
        assert_eq!(
            normalize_startup_exe_path(r#""C:/Foo/Bar.EXE" --flag"#),
            r"c:\foo\bar.exe"
        );
    }
}
