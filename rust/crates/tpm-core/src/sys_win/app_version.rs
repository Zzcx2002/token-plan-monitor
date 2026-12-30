//! Windows PE version resource reader (`version.dll`) and Uninstall Registry enumerator
//! (`advapi32.dll`). Isolated inside `sys_win` so `tpm_core::agent` remains `#![forbid(unsafe_code)]`
//! and zero extra `windows-sys` features / crates are added.

use std::ffi::c_void;
use std::path::Path;
use std::ptr::null_mut;

use crate::atomic_io::is_unsafe_path;
use crate::sys_win::to_wide_nul;

const MAX_VERSION_INFO_BYTES: u32 = 4 * 1024 * 1024;
const MAX_SUBKEYS_PER_HIVE: u32 = 4096;
const MAX_REG_VALUE_BYTES: u32 = 1024;
const HKEY_CURRENT_USER: isize = 0x8000_0001_u32 as i32 as isize;
const HKEY_LOCAL_MACHINE: isize = 0x8000_0002_u32 as i32 as isize;
const KEY_READ: u32 = 0x0002_0019;
const REG_SZ: u32 = 1;
const REG_EXPAND_SZ: u32 = 2;
const ERROR_SUCCESS: i32 = 0;
const VS_FFI_SIGNATURE: u32 = 0xFEEF_04BD;

#[repr(C)]
#[derive(Clone, Copy)]
struct VsFixedFileInfo {
    dw_signature: u32,
    dw_struc_version: u32,
    dw_file_version_ms: u32,
    dw_file_version_ls: u32,
    dw_product_version_ms: u32,
    dw_product_version_ls: u32,
    _rest: [u32; 7],
}

#[link(name = "version")]
extern "system" {
    fn GetFileVersionInfoSizeW(lptstr_filename: *const u16, lpdw_handle: *mut u32) -> u32;
    fn GetFileVersionInfoW(
        lptstr_filename: *const u16,
        dw_handle: u32,
        dw_len: u32,
        lp_data: *mut c_void,
    ) -> i32;
    fn VerQueryValueW(
        p_block: *const c_void,
        lp_sub_block: *const u16,
        lplp_buffer: *mut *mut c_void,
        pu_len: *mut u32,
    ) -> i32;
}

#[link(name = "advapi32")]
extern "system" {
    fn RegOpenKeyExW(
        h_key: isize,
        lp_sub_key: *const u16,
        ul_options: u32,
        sam_desired: u32,
        phk_result: *mut isize,
    ) -> i32;
    fn RegEnumKeyExW(
        h_key: isize,
        dw_index: u32,
        lp_name: *mut u16,
        lpcch_name: *mut u32,
        lp_reserved: *mut u32,
        lp_class: *mut u16,
        lpcch_class: *mut u32,
        lpft_last_write_time: *mut c_void,
    ) -> i32;
    fn RegQueryValueExW(
        h_key: isize,
        lp_value_name: *const u16,
        lp_reserved: *mut u32,
        lp_type: *mut u32,
        lp_data: *mut u8,
        lpcb_data: *mut u32,
    ) -> i32;
    fn RegCloseKey(h_key: isize) -> i32;
}

struct RegKeyGuard(isize);

impl Drop for RegKeyGuard {
    fn drop(&mut self) {
        if self.0 != 0 {
            // SAFETY: `self.0` is an open registry key uniquely owned by this guard.
            unsafe {
                RegCloseKey(self.0);
            }
            self.0 = 0;
        }
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct PeVersionInfo {
    pub file_version: Option<String>,
    pub product_version: Option<String>,
    pub file_description: Option<String>,
    pub product_name: Option<String>,
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct UninstallRegEntry {
    pub key_name: String,
    pub display_name: String,
    pub display_version: String,
    pub install_location: String,
    pub display_icon: String,
    pub publisher: String,
}

fn wide_slice_to_trimmed_string(buf: &[u16]) -> Option<String> {
    let end = buf.iter().position(|&u| u == 0).unwrap_or(buf.len());
    if end == 0 {
        return None;
    }
    let s = String::from_utf16_lossy(&buf[..end]).trim().to_string();
    (!s.is_empty()).then_some(s)
}

fn query_string_value(block: &[u8], lang: u16, codepage: u16, key: &str) -> Option<String> {
    let sub = to_wide_nul(&format!(r"\StringFileInfo\{lang:04X}{codepage:04X}\{key}"));
    let mut ptr: *mut c_void = null_mut();
    let mut len_chars: u32 = 0;
    // SAFETY: `block` holds valid version-info data from `GetFileVersionInfoW`; `sub` is NUL-terminated.
    let ok = unsafe {
        VerQueryValueW(
            block.as_ptr().cast::<c_void>(),
            sub.as_ptr(),
            &mut ptr,
            &mut len_chars,
        )
    };
    if ok == 0 || ptr.is_null() || len_chars == 0 || len_chars > 4096 {
        return None;
    }
    // SAFETY: `VerQueryValueW` guarantees `ptr` points to `len_chars` UTF-16 code units within `block`.
    let slice = unsafe { std::slice::from_raw_parts(ptr.cast::<u16>(), len_chars as usize) };
    wide_slice_to_trimmed_string(slice)
}

fn query_fixed_versions(block: &[u8]) -> (Option<String>, Option<String>) {
    let root = to_wide_nul(r"\");
    let mut ptr: *mut c_void = null_mut();
    let mut len_bytes: u32 = 0;
    // SAFETY: `block` holds valid version-info data and `root` is NUL-terminated.
    let ok = unsafe {
        VerQueryValueW(
            block.as_ptr().cast::<c_void>(),
            root.as_ptr(),
            &mut ptr,
            &mut len_bytes,
        )
    };
    if ok == 0 || ptr.is_null() || (len_bytes as usize) < size_of::<VsFixedFileInfo>() {
        return (None, None);
    }
    // SAFETY: `ptr` points to at least `size_of::<VsFixedFileInfo>()` bytes inside `block`.
    let info = unsafe { std::ptr::read_unaligned(ptr.cast::<VsFixedFileInfo>()) };
    if info.dw_signature != VS_FFI_SIGNATURE {
        return (None, None);
    }
    let fmt = |ms: u32, ls: u32| {
        format!(
            "{}.{}.{}.{}",
            (ms >> 16) & 0xFFFF,
            ms & 0xFFFF,
            (ls >> 16) & 0xFFFF,
            ls & 0xFFFF
        )
    };
    (
        Some(fmt(info.dw_file_version_ms, info.dw_file_version_ls)),
        Some(fmt(info.dw_product_version_ms, info.dw_product_version_ls)),
    )
}

fn query_translations(block: &[u8]) -> Vec<(u16, u16)> {
    let sub = to_wide_nul(r"\VarFileInfo\Translation");
    let mut ptr: *mut c_void = null_mut();
    let mut len_bytes: u32 = 0;
    // SAFETY: `block` holds valid version-info data and `sub` is NUL-terminated.
    let ok = unsafe {
        VerQueryValueW(
            block.as_ptr().cast::<c_void>(),
            sub.as_ptr(),
            &mut ptr,
            &mut len_bytes,
        )
    };
    let mut out = Vec::new();
    if ok != 0 && !ptr.is_null() && len_bytes >= 4 {
        let count = ((len_bytes as usize) / 4).min(16);
        // SAFETY: `ptr` points to `count * 4` bytes inside `block`.
        let raw = unsafe { std::slice::from_raw_parts(ptr.cast::<u16>(), count * 2) };
        for &[lang, cp] in raw.as_chunks::<2>().0 {
            out.push((lang, cp));
        }
    }
    for fallback in [(0x0409, 0x04B0), (0x0409, 0x04E4), (0x0000, 0x04B0)] {
        if !out.contains(&fallback) {
            out.push(fallback);
        }
    }
    out
}

/// Read PE `VS_VERSIONINFO` strings and fixed file version without spawning subprocesses.
pub fn read_pe_version_info(path: &Path) -> Option<PeVersionInfo> {
    if !path.is_file() || is_unsafe_path(path) {
        return None;
    }
    let wide = to_wide_nul(&path.to_string_lossy());
    let mut handle: u32 = 0;
    // SAFETY: `wide` is a NUL-terminated UTF-16 path and `handle` is writable.
    let size = unsafe { GetFileVersionInfoSizeW(wide.as_ptr(), &mut handle) };
    if size == 0 || size > MAX_VERSION_INFO_BYTES {
        return None;
    }
    let mut buf = vec![0u8; size as usize];
    // SAFETY: `buf` has capacity `size` writable bytes and `wide` is NUL-terminated.
    let ok =
        unsafe { GetFileVersionInfoW(wide.as_ptr(), 0, size, buf.as_mut_ptr().cast::<c_void>()) };
    if ok == 0 {
        return None;
    }
    let translations = query_translations(&buf);
    let mut info = PeVersionInfo::default();
    for (lang, cp) in translations {
        if info.file_version.is_none() {
            info.file_version = query_string_value(&buf, lang, cp, "FileVersion");
        }
        if info.product_version.is_none() {
            info.product_version = query_string_value(&buf, lang, cp, "ProductVersion");
        }
        if info.file_description.is_none() {
            info.file_description = query_string_value(&buf, lang, cp, "FileDescription");
        }
        if info.product_name.is_none() {
            info.product_name = query_string_value(&buf, lang, cp, "ProductName");
        }
        if info.file_version.is_some()
            && info.product_version.is_some()
            && info.file_description.is_some()
            && info.product_name.is_some()
        {
            break;
        }
    }
    let (fixed_file, fixed_prod) = query_fixed_versions(&buf);
    if info.file_version.is_none() {
        info.file_version = fixed_file;
    }
    if info.product_version.is_none() {
        info.product_version = fixed_prod;
    }
    if info.file_version.is_none()
        && info.product_version.is_none()
        && info.file_description.is_none()
        && info.product_name.is_none()
    {
        None
    } else {
        Some(info)
    }
}

fn read_reg_sz(hkey: isize, value_name: &str) -> String {
    let name_w = to_wide_nul(value_name);
    let mut val_type: u32 = 0;
    let mut buf = vec![0u8; MAX_REG_VALUE_BYTES as usize];
    let mut byte_len: u32 = MAX_REG_VALUE_BYTES;
    // SAFETY: `hkey` is open, `name_w` is NUL-terminated, and `buf` is writable for `byte_len` bytes.
    let rc = unsafe {
        RegQueryValueExW(
            hkey,
            name_w.as_ptr(),
            null_mut(),
            &mut val_type,
            buf.as_mut_ptr(),
            &mut byte_len,
        )
    };
    if rc != ERROR_SUCCESS || !matches!(val_type, REG_SZ | REG_EXPAND_SZ) || byte_len < 2 {
        return String::new();
    }
    let u16_count = ((byte_len as usize) / 2).min(buf.len() / 2);
    let mut wide = Vec::with_capacity(u16_count);
    for &[lo, hi] in buf[..u16_count * 2].as_chunks::<2>().0 {
        wide.push(u16::from_le_bytes([lo, hi]));
    }
    wide_slice_to_trimmed_string(&wide).unwrap_or_default()
}

fn enum_uninstall_hive(root: isize, sub_path: &str, out: &mut Vec<UninstallRegEntry>) {
    let sub_w = to_wide_nul(sub_path);
    let mut hkey: isize = 0;
    // SAFETY: `sub_w` is NUL-terminated and `hkey` is a valid out-parameter.
    let rc = unsafe { RegOpenKeyExW(root, sub_w.as_ptr(), 0, KEY_READ, &mut hkey) };
    if rc != ERROR_SUCCESS || hkey == 0 {
        return;
    }
    let hive_guard = RegKeyGuard(hkey);
    let mut name_buf = vec![0u16; 512];
    for idx in 0..MAX_SUBKEYS_PER_HIVE {
        let mut name_len: u32 = name_buf.len() as u32;
        // SAFETY: `hive_guard.0` is open and `name_buf` has capacity `name_len` UTF-16 code units.
        let erc = unsafe {
            RegEnumKeyExW(
                hive_guard.0,
                idx,
                name_buf.as_mut_ptr(),
                &mut name_len,
                null_mut(),
                null_mut(),
                null_mut(),
                null_mut(),
            )
        };
        if erc != ERROR_SUCCESS {
            break;
        }
        let key_name =
            String::from_utf16_lossy(&name_buf[..(name_len as usize).min(name_buf.len())]);
        let key_w = to_wide_nul(&key_name);
        let mut child: isize = 0;
        // SAFETY: `hive_guard.0` is open and `key_w` is NUL-terminated.
        let crc = unsafe { RegOpenKeyExW(hive_guard.0, key_w.as_ptr(), 0, KEY_READ, &mut child) };
        if crc != ERROR_SUCCESS || child == 0 {
            continue;
        }
        let child_guard = RegKeyGuard(child);
        let display_name = read_reg_sz(child_guard.0, "DisplayName");
        let display_version = read_reg_sz(child_guard.0, "DisplayVersion");
        let install_location = read_reg_sz(child_guard.0, "InstallLocation");
        let display_icon = read_reg_sz(child_guard.0, "DisplayIcon");
        let publisher = read_reg_sz(child_guard.0, "Publisher");
        if display_name.is_empty() && install_location.is_empty() && display_icon.is_empty() {
            continue;
        }
        out.push(UninstallRegEntry {
            key_name,
            display_name,
            display_version,
            install_location,
            display_icon,
            publisher,
        });
    }
}

/// Enumerate Windows Uninstall Registry entries across HKCU, HKLM, and WOW6432Node.
pub fn list_uninstall_entries() -> Vec<UninstallRegEntry> {
    let mut out = Vec::new();
    enum_uninstall_hive(
        HKEY_CURRENT_USER,
        r"Software\Microsoft\Windows\CurrentVersion\Uninstall",
        &mut out,
    );
    enum_uninstall_hive(
        HKEY_LOCAL_MACHINE,
        r"Software\Microsoft\Windows\CurrentVersion\Uninstall",
        &mut out,
    );
    enum_uninstall_hive(
        HKEY_LOCAL_MACHINE,
        r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
        &mut out,
    );
    out
}

#[cfg(test)]
mod tests {
    use std::path::PathBuf;

    use super::*;

    #[test]
    fn reads_pe_version_from_system_dll_and_lists_uninstall_entries() {
        let root = std::env::var_os("SystemRoot").unwrap_or_else(|| r"C:\Windows".into());
        let k32 = PathBuf::from(root).join("System32").join("kernel32.dll");
        let info = read_pe_version_info(&k32);
        assert!(info
            .as_ref()
            .is_some_and(|i| { i.file_version.is_some() || i.product_version.is_some() }));
        let entries = list_uninstall_entries();
        assert!(!entries.is_empty());
    }
}
