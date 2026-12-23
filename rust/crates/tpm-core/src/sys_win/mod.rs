//! Isolated Windows FFI boundary (`unsafe` is permitted only inside `sys_win`).
//! Every `unsafe` block carries an explicit `// SAFETY:` justification.

#[cfg(windows)]
pub mod dir_watch;
#[cfg(windows)]
pub mod instance;
#[cfg(windows)]
pub mod process_spi;
#[cfg(windows)]
pub mod wincred;
#[cfg(windows)]
pub mod winhttp;

#[cfg(windows)]
pub(crate) fn to_wide_nul(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

#[cfg(windows)]
const IO_REPARSE_TAG_MOUNT_POINT: u32 = 0xA000_0003;
#[cfg(windows)]
const IO_REPARSE_TAG_SYMLINK: u32 = 0xA000_000C;

/// Pure fail-closed decision helper for a path already confirmed to carry
/// `FILE_ATTRIBUTE_REPARSE_POINT`:
/// - `None` (`FindFirstFileW` failed / uninspectable) -> `true` (fail-closed)
/// - `Some((attrs, tag))` -> `true` if symlink or NTFS mount point/junction, else `false`.
#[cfg(windows)]
fn classify_reparse_lookup(find_result: Option<(u32, u32)>) -> bool {
    use windows_sys::Win32::Storage::FileSystem::FILE_ATTRIBUTE_REPARSE_POINT;
    match find_result {
        None => true,
        Some((attrs, tag)) => {
            if (attrs & FILE_ATTRIBUTE_REPARSE_POINT) != 0 {
                matches!(tag, IO_REPARSE_TAG_MOUNT_POINT | IO_REPARSE_TAG_SYMLINK)
            } else {
                false
            }
        }
    }
}

/// Format a path for `FindFirstFileW`, adding `\\?\` for long paths (>= 248 chars)
/// while keeping drive roots clean.
#[cfg(windows)]
fn to_find_first_path(trimmed: &str) -> String {
    if trimmed.len() >= 248 && !trimmed.starts_with(r"\\?\") {
        if let Some(unc_rest) = trimmed.strip_prefix(r"\\") {
            format!(r"\\?\UNC\{unc_rest}")
        } else {
            format!(r"\\?\{trimmed}")
        }
    } else {
        trimmed.to_string()
    }
}

/// Inspect a Windows path already confirmed to carry `FILE_ATTRIBUTE_REPARSE_POINT`
/// and return `true` if it is a symlink, NTFS mount point/junction, or cannot be
/// inspected safely (fail-closed).
#[cfg(windows)]
pub fn is_unsafe_reparse_point(path: &std::path::Path) -> bool {
    use std::mem::MaybeUninit;
    use windows_sys::Win32::Foundation::INVALID_HANDLE_VALUE;
    use windows_sys::Win32::Storage::FileSystem::{FindClose, FindFirstFileW, WIN32_FIND_DATAW};

    let raw = path.to_string_lossy();
    let trimmed = raw.trim_end_matches(['\\', '/']);
    if trimmed.is_empty() || trimmed.ends_with(':') {
        return true;
    }
    let lookup_path = to_find_first_path(trimmed);
    let wide = to_wide_nul(&lookup_path);
    let mut data = MaybeUninit::<WIN32_FIND_DATAW>::zeroed();
    // SAFETY: `wide` is a NUL-terminated UTF-16 path and `data` is valid writable storage.
    let handle = unsafe { FindFirstFileW(wide.as_ptr(), data.as_mut_ptr()) };
    if handle == INVALID_HANDLE_VALUE {
        return classify_reparse_lookup(None);
    }
    // SAFETY: `FindFirstFileW` succeeded, so `data` is initialized and `handle` must be closed.
    let attrs_and_tag = unsafe {
        let info = data.assume_init();
        FindClose(handle);
        (info.dwFileAttributes, info.dwReserved0)
    };
    classify_reparse_lookup(Some(attrs_and_tag))
}

/// Read a stable Windows file fingerprint combining volume serial and file index
/// via `GetFileInformationByHandle` (returns `None` on failure).
#[cfg(windows)]
pub fn file_inode_from_file(file: &std::fs::File) -> Option<u64> {
    use std::mem::MaybeUninit;
    use std::os::windows::io::AsRawHandle;
    use windows_sys::Win32::Foundation::HANDLE;
    use windows_sys::Win32::Storage::FileSystem::{
        GetFileInformationByHandle, BY_HANDLE_FILE_INFORMATION,
    };

    let handle = file.as_raw_handle() as HANDLE;
    if handle.is_null() {
        return None;
    }
    let mut info = MaybeUninit::<BY_HANDLE_FILE_INFORMATION>::zeroed();
    // SAFETY: `handle` is borrowed from a live `std::fs::File` and `info` is valid writable storage.
    let ok = unsafe { GetFileInformationByHandle(handle, info.as_mut_ptr()) };
    if ok == 0 {
        return None;
    }
    // SAFETY: `GetFileInformationByHandle` returned non-zero so `info` is initialized.
    let info = unsafe { info.assume_init() };
    let file_index = ((info.nFileIndexHigh as u64) << 32) | (info.nFileIndexLow as u64);
    let vol = info.dwVolumeSerialNumber as u64;
    let mixed = file_index ^ vol.wrapping_mul(0x9E37_79B9_7F4A_7C15);
    Some(if mixed == 0 { 1 } else { mixed })
}

#[cfg(all(test, windows))]
mod tests {
    use super::*;
    use windows_sys::Win32::Storage::FileSystem::FILE_ATTRIBUTE_REPARSE_POINT;

    #[test]
    fn reparse_classification_is_fail_closed_and_allows_cloud_placeholders() {
        // Uninspectable confirmed reparse point must fail closed.
        assert!(classify_reparse_lookup(None));
        // Symlink and mount point/junction must be rejected.
        assert!(classify_reparse_lookup(Some((
            FILE_ATTRIBUTE_REPARSE_POINT,
            IO_REPARSE_TAG_SYMLINK,
        ))));
        assert!(classify_reparse_lookup(Some((
            FILE_ATTRIBUTE_REPARSE_POINT,
            IO_REPARSE_TAG_MOUNT_POINT,
        ))));
        // Non-symlink/non-junction reparse tag (e.g. OneDrive cloud placeholder) is allowed.
        assert!(!classify_reparse_lookup(Some((
            FILE_ATTRIBUTE_REPARSE_POINT,
            0x9000_001A,
        ))));
        // Missing/non-existent path passed directly to is_unsafe_reparse_point fails closed.
        assert!(is_unsafe_reparse_point(std::path::Path::new(
            r"C:\__tpm_nonexistent_reparse_probe_99999__"
        )));
    }

    #[test]
    fn file_inode_returns_stable_nonzero_value_and_differs_across_files() {
        let dir =
            std::env::temp_dir().join(format!("tpm-inode-test-{}", uuid::Uuid::new_v4().simple()));
        let _ = std::fs::create_dir_all(&dir);
        let p1 = dir.join("a.jsonl");
        let p2 = dir.join("b.jsonl");
        let _ = std::fs::write(&p1, b"hello\n");
        let _ = std::fs::write(&p2, b"hello\n");
        let f1 = std::fs::File::open(&p1).ok();
        let f2 = std::fs::File::open(&p2).ok();
        let i1 = f1.as_ref().and_then(file_inode_from_file);
        let i2 = f2.as_ref().and_then(file_inode_from_file);
        assert!(i1.is_some_and(|v| v != 0));
        assert!(i2.is_some_and(|v| v != 0));
        assert_ne!(i1, i2);
        drop(f1);
        drop(f2);
        let _ = std::fs::remove_dir_all(&dir);
    }
}
