//! RAII Win32 Job Object guard ensuring zero orphan process trees and zero handle leaks.
//! Isolated inside `sys_win` so `tpm_core::runtime` remains 100% `#![forbid(unsafe_code)]`.

use std::ffi::c_void;
use std::io;
use std::os::windows::io::AsRawHandle;
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};

use windows_sys::Win32::Foundation::{CloseHandle, GetLastError, ERROR_ACCESS_DENIED, HANDLE};

use crate::atomic_io::is_unsafe_path;

pub const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const JOB_KILL_CLOSE: u32 = 0x0000_2000;

#[repr(C)]
#[derive(Clone, Copy, Default)]
struct JobExtLimits {
    _t: [i64; 2],
    flags: u32,
    _ws: [usize; 2],
    _a: u32,
    _af: usize,
    _ps: [u32; 2],
    _io: [u64; 6],
    _m: [usize; 4],
}

#[cfg(target_pointer_width = "64")]
const _: () = assert!(size_of::<JobExtLimits>() == 144);

#[link(name = "kernel32")]
extern "system" {
    fn CreateJobObjectW(attr: *const c_void, name: *const u16) -> HANDLE;
    fn SetInformationJobObject(job: HANDLE, cls: i32, info: *const c_void, len: u32) -> i32;
    fn AssignProcessToJobObject(job: HANDLE, proc_h: HANDLE) -> i32;
}

fn system32_exe(name: &str) -> PathBuf {
    let root = std::env::var_os("SystemRoot")
        .filter(|v| !v.to_string_lossy().trim().is_empty())
        .unwrap_or_else(|| r"C:\Windows".into());
    PathBuf::from(root.to_string_lossy().replace('/', "\\"))
        .join("System32")
        .join(name)
}

fn abs_file(p: &Path) -> bool {
    p.is_absolute() && p.is_file() && !is_unsafe_path(p)
}

/// RAII Win32 Job Object guard ensuring child process trees terminate on drop.
pub struct JobGuard {
    job: HANDLE,
    child: Child,
    denied: bool,
    fallback: bool,
}

impl JobGuard {
    /// Spawn `cmd` with `CREATE_NO_WINDOW` and attach the child to an anonymous kill-on-close job.
    pub fn spawn_no_window(cmd: &mut Command) -> io::Result<Self> {
        let child = cmd.creation_flags(CREATE_NO_WINDOW).spawn()?;
        Ok(Self::attach(child))
    }

    /// Attach an already-spawned `Child` to an anonymous kill-on-close Win32 Job Object.
    pub fn attach(child: Child) -> Self {
        // SAFETY: Null attributes/name creates a fresh anonymous job object.
        let mut job = unsafe { CreateJobObjectW(std::ptr::null(), std::ptr::null()) };
        let mut denied = false;
        if !job.is_null() {
            let info = JobExtLimits {
                flags: JOB_KILL_CLOSE,
                ..Default::default()
            };
            let p = (&info as *const JobExtLimits).cast::<c_void>();
            // SAFETY: `job` is live and `info` matches Win32 class 9 layout.
            let ok =
                unsafe { SetInformationJobObject(job, 9, p, size_of::<JobExtLimits>() as u32) };
            let h = child.as_raw_handle() as HANDLE;
            // SAFETY: `job` and `h` are valid live handles.
            if ok == 0 || unsafe { AssignProcessToJobObject(job, h) } == 0 {
                // SAFETY: Reads thread-local error code of the failed job call.
                denied = unsafe { GetLastError() } == ERROR_ACCESS_DENIED;
                // SAFETY: `job` is valid and closed on failure.
                unsafe { CloseHandle(job) };
                job = std::ptr::null_mut();
            }
        }
        Self {
            job,
            child,
            denied,
            fallback: false,
        }
    }

    pub fn mark_err(&mut self) {
        self.fallback = self.job.is_null();
    }

    pub fn take_stdout(&mut self) -> Option<ChildStdout> {
        self.child.stdout.take()
    }

    pub fn stdin_mut(&mut self) -> Option<&mut ChildStdin> {
        self.child.stdin.as_mut()
    }

    pub fn take_stdin(&mut self) -> Option<ChildStdin> {
        self.child.stdin.take()
    }

    pub fn try_wait(&mut self) -> io::Result<Option<std::process::ExitStatus>> {
        self.child.try_wait()
    }

    #[allow(dead_code)]
    pub fn wait(&mut self) -> io::Result<std::process::ExitStatus> {
        self.child.wait()
    }
}

impl Drop for JobGuard {
    fn drop(&mut self) {
        if !self.job.is_null() {
            // SAFETY: `self.job` is uniquely owned and closed once.
            unsafe { CloseHandle(self.job) };
            self.job = std::ptr::null_mut();
        } else if self.fallback && matches!(self.child.try_wait(), Ok(None)) {
            if self.denied {
                let tk_path = system32_exe("taskkill.exe");
                if abs_file(&tk_path) {
                    let mut tk = Command::new(&tk_path);
                    tk.args(["/F", "/T", "/PID", &self.child.id().to_string()]);
                    tk.stdin(Stdio::null())
                        .stdout(Stdio::null())
                        .stderr(Stdio::null());
                    let _ = tk.creation_flags(CREATE_NO_WINDOW).status();
                }
            }
            let _ = self.child.kill();
        }
        let _ = self.child.wait();
    }
}
