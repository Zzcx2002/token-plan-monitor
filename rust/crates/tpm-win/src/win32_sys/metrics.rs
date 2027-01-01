#![cfg_attr(not(feature = "bench-harness"), allow(dead_code))]
//! Process memory, GDI/USER object count, and loaded DLL inspection utilities.

use std::ffi::c_void;
use std::mem::size_of;
use std::ptr;

use super::dynload::{
    user32_if_loaded, GetCurrentProcess, K32EnumProcessModules, K32GetModuleBaseNameW,
    K32GetProcessMemoryInfo, ProcessMemoryCountersEx,
};

const GR_GDIOBJECTS: u32 = 0;
const GR_USEROBJECTS: u32 = 1;
const SYSTEM_PROCESS_INFORMATION: u32 = 5;

#[link(name = "ntdll")]
extern "system" {
    fn NtQuerySystemInformation(
        system_information_class: u32,
        system_information: *mut c_void,
        system_information_length: u32,
        return_length: *mut u32,
    ) -> i32;
}

/// Snapshot of current process resource consumption.
#[derive(Debug, Clone, Default)]
pub struct ProcessMetrics {
    pub private_ws_bytes: u64,
    pub total_ws_bytes: u64,
    pub commit_bytes: u64,
    pub gdi_objects: u32,
    pub user_objects: u32,
    pub loaded_modules: Vec<String>,
}

/// Forbidden GPU/heavy runtime DLL names (case-insensitive substring match).
pub const FORBIDDEN_GPU_DLLS: &[&str] = &[
    "d3d11.dll",
    "d2d1.dll",
    "dcomp.dll",
    "dxgi.dll",
    "nvwgf2umx.dll",
    "d3d10warp.dll",
];

/// Collect exact Private WS, Total WS, Commit, GDI/USER handles, and loaded DLL names.
pub fn collect_process_metrics() -> ProcessMetrics {
    let (total_ws_bytes, commit_bytes) = memory_counters();
    let private_ws_bytes = self_private_ws_bytes().unwrap_or(total_ws_bytes);
    let (gdi_objects, user_objects) = gui_object_counts();
    let loaded_modules = loaded_module_names();
    ProcessMetrics {
        private_ws_bytes,
        total_ws_bytes,
        commit_bytes,
        gdi_objects,
        user_objects,
        loaded_modules,
    }
}

/// Return any loaded module matching `FORBIDDEN_GPU_DLLS`.
pub fn find_gpu_dlls(modules: &[String]) -> Vec<String> {
    modules
        .iter()
        .filter(|m| {
            let lower = m.to_ascii_lowercase();
            FORBIDDEN_GPU_DLLS.iter().any(|bad| lower == *bad)
        })
        .cloned()
        .collect()
}

fn memory_counters() -> (u64, u64) {
    let mut pmc = ProcessMemoryCountersEx {
        cb: size_of::<ProcessMemoryCountersEx>() as u32,
        ..ProcessMemoryCountersEx::default()
    };
    // SAFETY: `GetCurrentProcess()` returns the current process pseudo-handle and `pmc`
    // has its `cb` initialized to `size_of::<ProcessMemoryCountersEx>()`.
    let ok = unsafe { K32GetProcessMemoryInfo(GetCurrentProcess(), &mut pmc, pmc.cb) };
    if ok == 0 {
        (0, 0)
    } else {
        (pmc.working_set_size as u64, pmc.private_usage as u64)
    }
}

#[repr(C)]
#[derive(Clone, Copy)]
struct UnicodeStringPrefix {
    length: u16,
    maximum_length: u16,
    buffer: *const u16,
}

/// Exact prefix layout of Windows `SYSTEM_PROCESS_INFORMATION` through `UniqueProcessId`
/// (matches `tpm-core::sys_win::process_spi`).
#[repr(C)]
#[derive(Clone, Copy)]
struct SystemProcessInformationPrefix {
    next_entry_offset: u32,
    number_of_threads: u32,
    working_set_private_size: i64,
    hard_fault_count: u32,
    number_of_threads_high_watermark: u32,
    cycle_time: u64,
    create_time: i64,
    user_time: i64,
    kernel_time: i64,
    image_name: UnicodeStringPrefix,
    base_priority: i32,
    unique_process_id: usize,
}

/// Query exact `WorkingSetPrivateSize` for the current PID from `NtQuerySystemInformation(5)`.
/// Reuses a thread-local buffer so consecutive `pre`/`post` calls don't trigger ±512 KB heap oscillation.
fn self_private_ws_bytes() -> Option<u64> {
    thread_local! {
        static SPI_BUF: std::cell::RefCell<Vec<u64>> = std::cell::RefCell::new(
            vec![0u64; (512 * 1024usize).div_ceil(size_of::<u64>())]
        );
    }
    let target_pid = std::process::id() as usize;
    SPI_BUF.with(|cell| {
        let mut buf = cell.borrow_mut();
        for _ in 0..6 {
            let mut ret_len: u32 = 0;
            let byte_len = (buf.len() * size_of::<u64>()).min(u32::MAX as usize) as u32;
            // SAFETY: `buf` is 8-byte aligned writable storage of `byte_len` bytes.
            let status = unsafe {
                NtQuerySystemInformation(
                    SYSTEM_PROCESS_INFORMATION,
                    buf.as_mut_ptr().cast::<c_void>(),
                    byte_len,
                    &mut ret_len,
                )
            };
            if status < 0 {
                let next_words = buf.len().saturating_mul(2).min(4 * 1024 * 1024);
                buf.resize(next_words, 0);
                continue;
            }
            let total_bytes = if ret_len > 0 {
                (ret_len as usize).min(buf.len() * size_of::<u64>())
            } else {
                buf.len() * size_of::<u64>()
            };
            let base = buf.as_ptr().cast::<u8>();
            let mut offset = 0usize;
            let prefix_size = size_of::<SystemProcessInformationPrefix>();
            while offset.saturating_add(prefix_size) <= total_bytes {
                // SAFETY: `offset + size_of::<SystemProcessInformationPrefix>() <= total_bytes`
                // and `read_unaligned` safely reads the `#[repr(C)]` prefix.
                let info = unsafe {
                    ptr::read_unaligned(base.add(offset).cast::<SystemProcessInformationPrefix>())
                };
                if info.unique_process_id == target_pid {
                    return Some(info.working_set_private_size.max(0) as u64);
                }
                if info.next_entry_offset == 0 {
                    break;
                }
                let next_off = offset.saturating_add(info.next_entry_offset as usize);
                if next_off <= offset {
                    break;
                }
                offset = next_off;
            }
            return None;
        }
        None
    })
}

/// Returns `(gdi_objects, user_objects)` without loading `user32.dll` if absent.
#[cfg_attr(not(test), allow(dead_code))]
pub(crate) fn gui_object_counts() -> (u32, u32) {
    let Some(get_gui) = user32_if_loaded() else {
        return (0, 0);
    };
    // SAFETY: `GetCurrentProcess()` is valid and `get_gui` is `GetGuiResources` from loaded `user32.dll`.
    unsafe {
        let proc_h = GetCurrentProcess();
        (
            get_gui(proc_h, GR_GDIOBJECTS),
            get_gui(proc_h, GR_USEROBJECTS),
        )
    }
}

/// Enumerate base names of all DLLs currently mapped into this process.
pub fn loaded_module_names() -> Vec<String> {
    let mut mods = vec![ptr::null_mut(); 256];
    let mut needed: u32 = 0;
    // SAFETY: Queries current process loaded modules into `mods`.
    let proc_h = unsafe { GetCurrentProcess() };
    // SAFETY: `mods` buffer size matches `cb` argument.
    let ok = unsafe {
        K32EnumProcessModules(
            proc_h,
            mods.as_mut_ptr(),
            (mods.len() * size_of::<*mut c_void>()) as u32,
            &mut needed,
        )
    };
    if ok == 0 {
        return Vec::new();
    }
    let count = (needed as usize / size_of::<*mut c_void>()).min(mods.len());
    let mut name_buf = [0u16; 260];
    let mut names = Vec::with_capacity(count);
    for &hmod in &mods[..count] {
        // SAFETY: `hmod` is a valid enumerated module handle and `name_buf` holds 260 UTF-16 units.
        let len = unsafe {
            K32GetModuleBaseNameW(proc_h, hmod, name_buf.as_mut_ptr(), name_buf.len() as u32)
        } as usize;
        if len > 0 {
            names.push(String::from_utf16_lossy(
                &name_buf[..len.min(name_buf.len())],
            ));
        }
    }
    names
}

/// Shared test mutex so process-wide `GetGuiResources` delta checks don't race parallel tests.
#[cfg(test)]
pub(crate) static GUI_METRICS_TEST_LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());

#[cfg(test)]
pub(crate) fn lock_gui_metrics_test() -> std::sync::MutexGuard<'static, ()> {
    GUI_METRICS_TEST_LOCK
        .lock()
        .unwrap_or_else(|e| e.into_inner())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn spi_prefix_layout_matches_windows_abi() {
        #[cfg(target_pointer_width = "64")]
        assert_eq!(
            std::mem::offset_of!(SystemProcessInformationPrefix, unique_process_id),
            80
        );
        assert!(size_of::<SystemProcessInformationPrefix>() <= 96);
    }
}
