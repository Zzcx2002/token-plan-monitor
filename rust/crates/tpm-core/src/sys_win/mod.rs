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
}
