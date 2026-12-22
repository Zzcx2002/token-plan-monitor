//! Isolated Windows FFI boundary (`unsafe` is permitted only inside `sys_win`).
//! Every `unsafe` block carries an explicit `// SAFETY:` justification.

#[cfg(windows)]
pub mod instance;
#[cfg(windows)]
pub mod wincred;

#[cfg(windows)]
pub(crate) fn to_wide_nul(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

/// Inspect a Windows path carrying `FILE_ATTRIBUTE_REPARSE_POINT` and return `true`
/// only when its reparse tag is a symlink (`0xA000000C`) or NTFS mount point/junction (`0xA0000003`).
#[cfg(windows)]
pub fn is_unsafe_reparse_point(path: &std::path::Path) -> bool {
    use std::mem::MaybeUninit;
    use windows_sys::Win32::Foundation::INVALID_HANDLE_VALUE;
    use windows_sys::Win32::Storage::FileSystem::{
        FindClose, FindFirstFileW, FILE_ATTRIBUTE_REPARSE_POINT, WIN32_FIND_DATAW,
    };

    const IO_REPARSE_TAG_MOUNT_POINT: u32 = 0xA000_0003;
    const IO_REPARSE_TAG_SYMLINK: u32 = 0xA000_000C;

    let raw = path.to_string_lossy();
    let trimmed = raw.trim_end_matches(['\\', '/']);
    if trimmed.is_empty() || trimmed.ends_with(':') {
        return false;
    }
    let wide = to_wide_nul(trimmed);
    let mut data = MaybeUninit::<WIN32_FIND_DATAW>::zeroed();
    // SAFETY: `wide` is a NUL-terminated UTF-16 path and `data` is valid writable storage.
    let handle = unsafe { FindFirstFileW(wide.as_ptr(), data.as_mut_ptr()) };
    if handle == INVALID_HANDLE_VALUE {
        return false;
    }
    // SAFETY: `FindFirstFileW` succeeded, so `data` is initialized and `handle` must be closed.
    unsafe {
        let info = data.assume_init();
        FindClose(handle);
        if (info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) != 0 {
            matches!(
                info.dwReserved0,
                IO_REPARSE_TAG_MOUNT_POINT | IO_REPARSE_TAG_SYMLINK
            )
        } else {
            false
        }
    }
}
