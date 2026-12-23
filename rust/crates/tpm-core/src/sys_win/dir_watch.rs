//! Event-driven Windows directory watcher backed by `ReadDirectoryChangesW`.
//!
//! Uses overlapped I/O (`FILE_FLAG_OVERLAPPED`) with a manual-reset event so
//! callers can poll non-blockingly or wait with a bounded timeout, and `Drop`
//! safely executes `CancelIoEx` + `GetOverlappedResult(..., TRUE)` before closing
//! handles and freeing the pinned notification buffer.

use std::ffi::c_void;
use std::path::{Path, PathBuf};
use std::ptr;
use std::time::{Duration, Instant};

use windows_sys::Win32::Foundation::{
    CloseHandle, GetLastError, ERROR_IO_INCOMPLETE, ERROR_IO_PENDING, ERROR_NOT_FOUND,
    ERROR_OPERATION_ABORTED, HANDLE, INVALID_HANDLE_VALUE, WAIT_OBJECT_0,
};
use windows_sys::Win32::Storage::FileSystem::{
    CreateFileW, ReadDirectoryChangesW, FILE_FLAG_BACKUP_SEMANTICS, FILE_FLAG_OVERLAPPED,
    FILE_LIST_DIRECTORY, FILE_NOTIFY_CHANGE_CREATION, FILE_NOTIFY_CHANGE_DIR_NAME,
    FILE_NOTIFY_CHANGE_FILE_NAME, FILE_NOTIFY_CHANGE_LAST_WRITE, FILE_NOTIFY_CHANGE_SIZE,
    FILE_SHARE_DELETE, FILE_SHARE_READ, FILE_SHARE_WRITE, OPEN_EXISTING,
};
use windows_sys::Win32::System::Threading::{CreateEventW, ResetEvent, WaitForSingleObject};
use windows_sys::Win32::System::IO::{CancelIoEx, GetOverlappedResult, OVERLAPPED};

use super::to_wide_nul;
use crate::error::{CoreError, CoreResult};

const WATCH_BUFFER_BYTES: usize = 16 * 1024;
const ERROR_NOTIFY_ENUM_DIR: u32 = 1022;
const WATCH_BUFFER_WORDS: usize = WATCH_BUFFER_BYTES / std::mem::size_of::<u32>();
const WATCH_NOTIFY_FILTER: u32 = FILE_NOTIFY_CHANGE_FILE_NAME
    | FILE_NOTIFY_CHANGE_DIR_NAME
    | FILE_NOTIFY_CHANGE_SIZE
    | FILE_NOTIFY_CHANGE_LAST_WRITE
    | FILE_NOTIFY_CHANGE_CREATION;

/// RAII overlapped `ReadDirectoryChangesW` watcher with debounced dirty signaling.
pub struct WinDirWatcher {
    path: PathBuf,
    recursive: bool,
    debounce: Duration,
    dir_handle: HANDLE,
    event_handle: HANDLE,
    // Heap-pinned DWORD-aligned boxed slice and OVERLAPPED keep stable addresses while I/O is pending.
    buffer: Box<[u32]>,
    overlapped: Box<OVERLAPPED>,
    pending: bool,
    dirty_since: Option<Instant>,
}

// SAFETY: Handles returned by `CreateFileW` and `CreateEventW` are not thread-affine,
// and `buffer` + `overlapped` are heap-allocated and uniquely owned by `WinDirWatcher`.
unsafe impl Send for WinDirWatcher {}

impl WinDirWatcher {
    /// Start watching `dir` (recursively if `recursive` is `true`) with optional debounce.
    pub fn watch(dir: &Path, recursive: bool, debounce: Duration) -> CoreResult<Self> {
        let wide = to_wide_nul(&dir.to_string_lossy());
        // SAFETY: `wide` is a valid NUL-terminated UTF-16 path; `CreateFileW` opens
        // the directory handle for async change notification without locking files.
        let dir_handle = unsafe {
            CreateFileW(
                wide.as_ptr(),
                FILE_LIST_DIRECTORY,
                FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                ptr::null(),
                OPEN_EXISTING,
                FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OVERLAPPED,
                ptr::null_mut(),
            )
        };
        if dir_handle == INVALID_HANDLE_VALUE || dir_handle.is_null() {
            return Err(CoreError::Io(std::io::Error::last_os_error()));
        }

        // SAFETY: Default security descriptor, manual-reset event (`bManualReset = 1`),
        // initially nonsignaled (`bInitialState = 0`), unnamed.
        let event_handle = unsafe { CreateEventW(ptr::null(), 1, 0, ptr::null()) };
        if event_handle.is_null() {
            let err = std::io::Error::last_os_error();
            // SAFETY: `dir_handle` is a valid open handle from `CreateFileW`.
            unsafe {
                CloseHandle(dir_handle);
            }
            return Err(CoreError::Io(err));
        }

        // SAFETY: `OVERLAPPED` is a plain C struct where all-zero bytes is a valid initial state.
        let mut overlapped = Box::new(unsafe { std::mem::zeroed::<OVERLAPPED>() });
        overlapped.hEvent = event_handle;

        let mut watcher = Self {
            path: dir.to_path_buf(),
            recursive,
            debounce,
            dir_handle,
            event_handle,
            buffer: vec![0u32; WATCH_BUFFER_WORDS].into_boxed_slice(),
            overlapped,
            pending: false,
            dirty_since: None,
        };
        watcher.issue_read()?;
        Ok(watcher)
    }

    pub fn path(&self) -> &Path {
        &self.path
    }

    pub fn is_recursive(&self) -> bool {
        self.recursive
    }

    fn issue_read(&mut self) -> CoreResult<()> {
        if self.pending {
            return Ok(());
        }
        // SAFETY: `self.event_handle` is a valid manual-reset event owned by `self`.
        unsafe {
            ResetEvent(self.event_handle);
        }
        self.overlapped.Internal = 0;
        self.overlapped.InternalHigh = 0;
        self.overlapped.Anonymous.Anonymous.Offset = 0;
        self.overlapped.Anonymous.Anonymous.OffsetHigh = 0;
        self.overlapped.hEvent = self.event_handle;

        let mut bytes_returned: u32 = 0;
        // SAFETY: `self.dir_handle` is an open overlapped directory handle,
        // `self.buffer` and `self.overlapped` are heap-allocated and remain valid
        // until canceled/completed in `Drop` or `drain_completed`.
        let ok = unsafe {
            ReadDirectoryChangesW(
                self.dir_handle,
                self.buffer.as_mut_ptr().cast::<c_void>(),
                std::mem::size_of_val(&*self.buffer) as u32,
                i32::from(self.recursive),
                WATCH_NOTIFY_FILTER,
                &mut bytes_returned,
                ptr::addr_of_mut!(*self.overlapped),
                None,
            )
        };
        if ok != 0 {
            self.pending = true;
            return Ok(());
        }
        // SAFETY: Reads thread-local error immediately after failed `ReadDirectoryChangesW`.
        let err = unsafe { GetLastError() };
        if err == ERROR_IO_PENDING {
            self.pending = true;
            return Ok(());
        }
        Err(CoreError::Io(std::io::Error::from_raw_os_error(err as i32)))
    }

    fn drain_completed(&mut self, now: Instant) -> CoreResult<bool> {
        if !self.pending {
            self.issue_read()?;
        }
        let mut bytes: u32 = 0;
        // SAFETY: `self.dir_handle` and `self.overlapped` are valid and an overlapped
        // operation is pending; `bWait = 0` performs a non-blocking completion check.
        let ok = unsafe {
            GetOverlappedResult(
                self.dir_handle,
                ptr::addr_of!(*self.overlapped),
                &mut bytes,
                0,
            )
        };
        if ok != 0 {
            self.pending = false;
            self.dirty_since.get_or_insert(now);
            let _ = self.issue_read();
            return Ok(true);
        }
        // SAFETY: Reads thread-local error immediately after `GetOverlappedResult`.
        let err = unsafe { GetLastError() };
        if err == ERROR_IO_INCOMPLETE {
            return Ok(false);
        }
        self.pending = false;
        if err == ERROR_OPERATION_ABORTED {
            return Ok(false);
        }
        if err == ERROR_NOTIFY_ENUM_DIR {
            self.dirty_since.get_or_insert(now);
            let _ = self.issue_read();
            return Ok(true);
        }
        let _ = self.issue_read();
        Ok(false)
    }

    /// Non-blocking poll returning `true` once debounced changes are ready.
    pub fn poll_dirty(&mut self) -> CoreResult<bool> {
        let now = Instant::now();
        let _ = self.drain_completed(now)?;
        if let Some(since) = self.dirty_since {
            if now.saturating_duration_since(since) >= self.debounce {
                self.dirty_since = None;
                return Ok(true);
            }
        }
        Ok(false)
    }

    /// Wait up to `timeout` for a filesystem change, respecting debounce.
    pub fn wait_dirty(&mut self, timeout: Duration) -> CoreResult<bool> {
        let deadline = Instant::now() + timeout;
        loop {
            if self.poll_dirty()? {
                return Ok(true);
            }
            let now = Instant::now();
            if now >= deadline {
                return Ok(false);
            }
            let mut wait_dur = deadline.saturating_duration_since(now);
            if let Some(since) = self.dirty_since {
                let rem_debounce = self
                    .debounce
                    .saturating_sub(now.saturating_duration_since(since));
                if rem_debounce < wait_dur {
                    wait_dur = rem_debounce;
                }
            }
            let wait_ms = duration_to_wait_ms(wait_dur);
            // SAFETY: `self.event_handle` is a valid event handle owned by `self`.
            let res = unsafe { WaitForSingleObject(self.event_handle, wait_ms) };
            if res == WAIT_OBJECT_0 {
                let _ = self.drain_completed(Instant::now())?;
            }
        }
    }
}

fn duration_to_wait_ms(wait_dur: Duration) -> u32 {
    if wait_dur.is_zero() {
        return 0;
    }
    let millis = wait_dur.as_millis();
    let subsec_extra = u128::from(!wait_dur.subsec_nanos().is_multiple_of(1_000_000));
    millis
        .saturating_add(subsec_extra)
        .max(1)
        .min(u32::MAX as u128 - 1) as u32
}

impl Drop for WinDirWatcher {
    fn drop(&mut self) {
        if self.pending && !self.dir_handle.is_null() && self.dir_handle != INVALID_HANDLE_VALUE {
            // SAFETY: Cancels the specific pending `ReadDirectoryChangesW` I/O tied
            // to `self.overlapped` on `self.dir_handle`.
            let canceled = unsafe { CancelIoEx(self.dir_handle, ptr::addr_of!(*self.overlapped)) };
            // SAFETY: Reads thread-local error code immediately after `CancelIoEx`.
            let last_err = if canceled == 0 {
                unsafe { GetLastError() }
            } else {
                0
            };
            if canceled != 0 || (last_err != ERROR_NOT_FOUND && last_err != ERROR_OPERATION_ABORTED)
            {
                let mut bytes: u32 = 0;
                // SAFETY: Wait for kernel to finish writing to `self.buffer`/`self.overlapped`
                // before `Drop` frees the heap allocations and closes handles.
                unsafe {
                    GetOverlappedResult(
                        self.dir_handle,
                        ptr::addr_of!(*self.overlapped),
                        &mut bytes,
                        1,
                    );
                }
            }
            self.pending = false;
        }
        if !self.event_handle.is_null() {
            // SAFETY: `self.event_handle` is closed exactly once on drop.
            unsafe {
                CloseHandle(self.event_handle);
            }
            self.event_handle = ptr::null_mut();
        }
        if !self.dir_handle.is_null() && self.dir_handle != INVALID_HANDLE_VALUE {
            // SAFETY: `self.dir_handle` is closed exactly once on drop.
            unsafe {
                CloseHandle(self.dir_handle);
            }
            self.dir_handle = INVALID_HANDLE_VALUE;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    #[test]
    fn detects_create_and_modify_events_recursive() -> CoreResult<()> {
        let root =
            std::env::temp_dir().join(format!("tpm-dirwatch-{}", uuid::Uuid::new_v4().simple()));
        let nested = root.join("sub");
        fs::create_dir_all(&nested)?;

        let mut watcher = WinDirWatcher::watch(&root, true, Duration::from_millis(20))?;

        let file_path = nested.join("sample.json");
        fs::write(&file_path, b"{\"v\":1}")?;
        assert!(
            watcher.wait_dirty(Duration::from_secs(2))?,
            "watcher must detect file creation"
        );

        fs::write(&file_path, b"{\"v\":2}")?;
        assert!(
            watcher.wait_dirty(Duration::from_secs(2))?,
            "watcher must detect file modification"
        );

        drop(watcher);
        let _ = fs::remove_dir_all(&root);
        Ok(())
    }

    #[test]
    fn drop_without_events_does_not_hang() -> CoreResult<()> {
        let root = std::env::temp_dir().join(format!(
            "tpm-dirwatch-idle-{}",
            uuid::Uuid::new_v4().simple()
        ));
        fs::create_dir_all(&root)?;
        let watcher = WinDirWatcher::watch(&root, false, Duration::from_millis(10))?;
        assert_eq!((watcher.buffer.as_ptr() as usize) % 4, 0);
        drop(watcher);
        let _ = fs::remove_dir_all(&root);
        Ok(())
    }

    #[test]
    fn wait_ms_rounds_sub_millisecond_nonzero_up_to_at_least_1ms() {
        assert_eq!(duration_to_wait_ms(Duration::ZERO), 0);
        assert_eq!(duration_to_wait_ms(Duration::from_nanos(1)), 1);
        assert_eq!(duration_to_wait_ms(Duration::from_micros(450)), 1);
        assert_eq!(duration_to_wait_ms(Duration::from_millis(1)), 1);
        assert_eq!(duration_to_wait_ms(Duration::from_micros(1200)), 2);
        assert_eq!(duration_to_wait_ms(Duration::from_millis(25)), 25);
    }
}
