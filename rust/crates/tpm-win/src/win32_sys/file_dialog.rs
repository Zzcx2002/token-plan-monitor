#![deny(unsafe_op_in_unsafe_fn)]

//! Native Win32 `GetSaveFileNameW` dialog resolved lazily from `comdlg32.dll`.
//! Returns `Ok(Some(path))` on save, `Ok(None)` on cancel, or `Err` if unavailable/failed
//! so callers can fall back cleanly in headless or non-interactive environments.

use std::ffi::c_void;
use std::path::PathBuf;
use std::ptr;

use super::dynload::{load_lib, load_sym, Hwnd};
use super::to_wide_nul;

const OFN_OVERWRITEPROMPT: u32 = 0x0000_0002;
const OFN_NOCHANGEDIR: u32 = 0x0000_0008;
const OFN_PATHMUSTEXIST: u32 = 0x0000_0800;

#[repr(C)]
struct OpenFileNameW {
    l_struct_size: u32,
    hwnd_owner: Hwnd,
    h_instance: *mut c_void,
    lpstr_filter: *const u16,
    lpstr_custom_filter: *mut u16,
    n_max_cust_filter: u32,
    n_filter_index: u32,
    lpstr_file: *mut u16,
    n_max_file: u32,
    lpstr_file_title: *mut u16,
    n_max_file_title: u32,
    lpstr_initial_dir: *const u16,
    lpstr_title: *const u16,
    flags: u32,
    n_file_offset: u16,
    n_file_extension: u16,
    lpstr_def_ext: *const u16,
    l_cust_data: isize,
    lpfn_hook: Option<unsafe extern "system" fn()>,
    lp_template_name: *const u16,
    pv_reserved: *mut c_void,
    dw_reserved: u32,
    flags_ex: u32,
}

type GetSaveFileNameWFn = unsafe extern "system" fn(*mut OpenFileNameW) -> i32;
type CommDlgExtendedErrorFn = unsafe extern "system" fn() -> u32;

/// Open native Win32 save-file dialog for `default_name`.
/// Safe against cancel (`Ok(None)`) and headless/missing `comdlg32.dll` (`Err`).
pub fn save_file_dialog(
    owner: Hwnd,
    title: &str,
    default_name: &str,
    default_ext: &str,
    filter_pairs: &[(&str, &str)],
) -> Result<Option<PathBuf>, String> {
    if owner.is_null() {
        return Err("save dialog owner hwnd is null".to_string());
    }
    let Some(module) = load_lib("comdlg32.dll") else {
        return Err("comdlg32.dll unavailable".to_string());
    };
    // SAFETY: Exact Win32 `comdlg32.dll` export signatures.
    let (get_save, ext_err): (GetSaveFileNameWFn, Option<CommDlgExtendedErrorFn>) = unsafe {
        let Some(f) = load_sym(module, b"GetSaveFileNameW\0") else {
            return Err("GetSaveFileNameW missing".to_string());
        };
        (f, load_sym(module, b"CommDlgExtendedError\0"))
    };

    let mut filter_w: Vec<u16> = Vec::new();
    for (desc, pat) in filter_pairs {
        filter_w.extend(desc.encode_utf16());
        filter_w.push(0);
        filter_w.extend(pat.encode_utf16());
        filter_w.push(0);
    }
    filter_w.push(0);

    let mut file_buf = vec![0u16; 1024];
    for (i, u) in default_name
        .encode_utf16()
        .take(file_buf.len() - 1)
        .enumerate()
    {
        file_buf[i] = u;
    }
    let title_w = to_wide_nul(title);
    let ext_w = to_wide_nul(default_ext);

    let mut ofn = OpenFileNameW {
        l_struct_size: std::mem::size_of::<OpenFileNameW>() as u32,
        hwnd_owner: owner,
        h_instance: ptr::null_mut(),
        lpstr_filter: filter_w.as_ptr(),
        lpstr_custom_filter: ptr::null_mut(),
        n_max_cust_filter: 0,
        n_filter_index: 1,
        lpstr_file: file_buf.as_mut_ptr(),
        n_max_file: file_buf.len() as u32,
        lpstr_file_title: ptr::null_mut(),
        n_max_file_title: 0,
        lpstr_initial_dir: ptr::null(),
        lpstr_title: title_w.as_ptr(),
        flags: OFN_OVERWRITEPROMPT | OFN_NOCHANGEDIR | OFN_PATHMUSTEXIST,
        n_file_offset: 0,
        n_file_extension: 0,
        lpstr_def_ext: ext_w.as_ptr(),
        l_cust_data: 0,
        lpfn_hook: None,
        lp_template_name: ptr::null(),
        pv_reserved: ptr::null_mut(),
        dw_reserved: 0,
        flags_ex: 0,
    };
    // SAFETY: All pointers in `ofn` point to live stack/heap buffers across `GetSaveFileNameW`.
    let ok = unsafe { get_save(&mut ofn) };
    if ok != 0 {
        let len = file_buf
            .iter()
            .position(|&c| c == 0)
            .unwrap_or(file_buf.len());
        let path = String::from_utf16_lossy(&file_buf[..len]);
        return Ok(Some(PathBuf::from(path)));
    }
    let code = ext_err.map_or(0, |f| {
        // SAFETY: `CommDlgExtendedError` takes no arguments and returns error code for failed dialog call.
        unsafe { f() }
    });
    if code == 0 {
        Ok(None)
    } else {
        Err(format!("GetSaveFileNameW failed: 0x{code:X}"))
    }
}

/// Resolve save target with safe fallback into `fallback_dir/default_name` when dialog is unavailable.
#[allow(dead_code)]
pub fn resolve_export_path(
    owner: Hwnd,
    default_name: &str,
    default_ext: &str,
    fallback_dir: &std::path::Path,
) -> Option<PathBuf> {
    let filter_pat = format!("*.{default_ext}");
    let filter_label = format!(
        "{} Files (*.{default_ext})",
        default_ext.to_ascii_uppercase()
    );
    match save_file_dialog(
        owner,
        "导出文件",
        default_name,
        default_ext,
        &[(&filter_label, &filter_pat), ("All Files (*.*)", "*.*")],
    ) {
        Ok(Some(p)) => Some(p),
        Ok(None) => None, // User explicitly cancelled.
        Err(_) => Some(fallback_dir.join(default_name)),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn null_owner_returns_err_and_fallback_resolves() {
        let res = save_file_dialog(
            ptr::null_mut(),
            "导出",
            "out.json",
            "json",
            &[("JSON", "*.json")],
        );
        assert!(res.is_err());
        let fb = std::env::temp_dir().join("tpm-fd-fallback");
        assert_eq!(
            resolve_export_path(ptr::null_mut(), "out.json", "json", &fb),
            Some(fb.join("out.json"))
        );
    }
}
