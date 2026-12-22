use std::ptr;

use windows_sys::Win32::Foundation::{
    CloseHandle, GetLastError, ERROR_ALREADY_EXISTS, HANDLE, WAIT_FAILED, WAIT_OBJECT_0,
    WAIT_TIMEOUT,
};
use windows_sys::Win32::System::Threading::{
    CreateEventW, CreateMutexW, OpenEventW, SetEvent, WaitForSingleObject, EVENT_MODIFY_STATE,
    INFINITE,
};

use super::to_wide_nul;
use crate::error::{CoreError, CoreResult};

/// Owned Win32 single-instance Mutex and auto-reset Raise Event handles.
pub struct WinSingleInstance {
    mutex_handle: HANDLE,
    raise_handle: Option<HANDLE>,
}

// SAFETY: Win32 kernel handles (`HANDLE`) returned by `CreateMutexW(..., FALSE, ...)`
// (not owned by the creating thread) and `CreateEventW` can safely be transferred
// between threads and waited on or closed from any thread.
unsafe impl Send for WinSingleInstance {}

impl WinSingleInstance {
    /// Attempt to acquire the named Mutex and create the companion auto-reset Raise Event.
    /// Returns `Ok(None)` when another instance already owns the Mutex (`ERROR_ALREADY_EXISTS`).
    pub fn try_acquire(mutex_name: &str, raise_event_name: &str) -> CoreResult<Option<Self>> {
        let wide_mutex = to_wide_nul(mutex_name);
        // SAFETY: `wide_mutex` is a valid NUL-terminated UTF-16 string; null security
        // attributes request default security descriptor and `bInitialOwner = 0`.
        let mutex_handle = unsafe { CreateMutexW(ptr::null(), 0, wide_mutex.as_ptr()) };
        if mutex_handle.is_null() {
            let err = std::io::Error::last_os_error();
            return Err(CoreError::Instance(format!(
                "CreateMutexW failed for {mutex_name}: {err}"
            )));
        }

        // SAFETY: `GetLastError` reads the thread-local Win32 error set by `CreateMutexW`.
        let last_err = unsafe { GetLastError() };
        if last_err == ERROR_ALREADY_EXISTS {
            // SAFETY: `mutex_handle` is a valid non-null handle returned by `CreateMutexW`.
            unsafe {
                CloseHandle(mutex_handle);
            }
            return Ok(None);
        }

        let wide_event = to_wide_nul(raise_event_name);
        // SAFETY: `wide_event` is NUL-terminated UTF-16; `bManualReset = 0` creates an
        // auto-reset event, `bInitialState = 0` starts nonsignaled.
        let event_handle = unsafe { CreateEventW(ptr::null(), 0, 0, wide_event.as_ptr()) };
        let raise_handle = if event_handle.is_null() {
            None
        } else {
            Some(event_handle)
        };

        Ok(Some(Self {
            mutex_handle,
            raise_handle,
        }))
    }

    /// Non-blocking poll for a raise signal (`WaitForSingleObject(h, 0) == WAIT_OBJECT_0`).
    pub fn poll_raise_signal(&self) -> bool {
        let Some(handle) = self.raise_handle else {
            return false;
        };
        // SAFETY: `handle` is an owned valid event handle alive for `&self`.
        let status = unsafe { WaitForSingleObject(handle, 0) };
        status == WAIT_OBJECT_0
    }

    /// Zero-polling blocking wait for a raise signal with bounded timeout in milliseconds.
    /// Returns `Ok(true)` if signaled, `Ok(false)` on timeout.
    pub fn wait_raise_signal(&self, timeout_ms: u32) -> CoreResult<bool> {
        let Some(handle) = self.raise_handle else {
            return Ok(false);
        };
        // SAFETY: `handle` is an owned valid event handle alive for `&self`.
        let status = unsafe { WaitForSingleObject(handle, timeout_ms) };
        match status {
            WAIT_OBJECT_0 => Ok(true),
            WAIT_TIMEOUT => Ok(false),
            WAIT_FAILED => {
                let err = std::io::Error::last_os_error();
                Err(CoreError::Instance(format!(
                    "WaitForSingleObject failed: {err}"
                )))
            }
            other => Err(CoreError::Instance(format!(
                "WaitForSingleObject returned unexpected status {other}"
            ))),
        }
    }

    /// Zero-polling indefinite wait for a raise signal (`WaitForSingleObject(h, INFINITE)`).
    pub fn wait_raise_signal_infinite(&self) -> CoreResult<bool> {
        self.wait_raise_signal(INFINITE)
    }

    /// Return the raw event handle value (`usize`) for integration with Win32 wait loops.
    pub fn raise_event_raw_handle(&self) -> Option<usize> {
        self.raise_handle.map(|h| h as usize)
    }
}

impl Drop for WinSingleInstance {
    fn drop(&mut self) {
        if let Some(raise_handle) = self.raise_handle.take() {
            // SAFETY: `raise_handle` was created by `CreateEventW` and is closed once here.
            unsafe {
                CloseHandle(raise_handle);
            }
        }
        if !self.mutex_handle.is_null() {
            // SAFETY: `mutex_handle` was created by `CreateMutexW` and is closed once here.
            unsafe {
                CloseHandle(self.mutex_handle);
            }
            self.mutex_handle = ptr::null_mut();
        }
    }
}

/// Signal an already-running primary instance via `OpenEventW(EVENT_MODIFY_STATE)` + `SetEvent`.
pub fn signal_raise_event(raise_event_name: &str) -> CoreResult<bool> {
    let wide = to_wide_nul(raise_event_name);
    // SAFETY: `wide` is NUL-terminated UTF-16; `bInheritHandle = 0`.
    let handle = unsafe { OpenEventW(EVENT_MODIFY_STATE, 0, wide.as_ptr()) };
    if handle.is_null() {
        return Ok(false);
    }
    // SAFETY: `handle` is valid and opened with `EVENT_MODIFY_STATE`, then closed unconditionally.
    let signaled = unsafe {
        let ok = SetEvent(handle) != 0;
        CloseHandle(handle);
        ok
    };
    Ok(signaled)
}
