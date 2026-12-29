//! macOS process sampling (`proc_listallpids` + `proc_pidpath` +
//! `sysctl(CTL_KERN, KERN_PROCARGS2)`) and a POSIX process-group guard.
//! Zero `ps`/`pgrep` subprocesses; zero `pre_exec` closures.

use std::collections::HashSet;
use std::ffi::c_void;
use std::io;
use std::os::unix::process::CommandExt;
use std::process::{Child, Command};
use std::ptr;

use crate::agent::normalize_exe_name;
use crate::error::{CoreError, CoreResult};

const CTL_KERN: i32 = 1;
const KERN_PROCARGS2: i32 = 49;
const PROC_PIDPATH_BUFFER: usize = 4096;
const MAX_PROCARGS_BYTES: usize = 1024 * 1024;
const MAX_PID_LIST_BYTES: usize = 4 * 1024 * 1024;
const MAX_LIST_RETRIES: usize = 3;
const SIGKILL: i32 = 9;

extern "C" {
    fn proc_listallpids(buffer: *mut c_void, buffersize: i32) -> i32;
    fn proc_pidpath(pid: i32, buffer: *mut c_void, buffersize: u32) -> i32;
    fn sysctl(
        name: *mut i32,
        namelen: u32,
        oldp: *mut c_void,
        oldlenp: *mut usize,
        newp: *mut c_void,
        newlen: usize,
    ) -> i32;
    fn kill(pid: i32, sig: i32) -> i32;
    fn getpgrp() -> i32;
}

/// Parsed macOS process row.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MacProcessRow {
    pub pid: u32,
    pub image_name: String,
    pub executable_path: String,
    pub args: String,
}

/// Stateless macOS process sampler.
#[derive(Debug, Default)]
pub struct MacProcessSampler;

impl MacProcessSampler {
    pub fn new() -> Self {
        Self
    }

    /// Enumerate all PIDs and collect path/args metadata.
    /// When `candidate_exes` is non-empty, only matching normalized exe names are returned
    /// and only those incur a `KERN_PROCARGS2` query.
    pub fn poll(
        &mut self,
        candidate_exes: &HashSet<String>,
        exclude_pid: Option<u32>,
    ) -> CoreResult<Vec<MacProcessRow>> {
        let pids = list_all_pids()?;
        let filter = !candidate_exes.is_empty();
        let mut rows = Vec::with_capacity(if filter { 8 } else { pids.len() });
        for pid in pids {
            if exclude_pid == Some(pid) {
                continue;
            }
            let Some(path) = query_pid_path(pid) else {
                continue;
            };
            let image_name = executable_basename(&path).to_string();
            let normalized = normalize_exe_name(&image_name);
            if filter && !candidate_exes.contains(&normalized) {
                continue;
            }
            let args = if candidate_exes.contains(&normalized) {
                query_procargs2(pid)
                    .map(|(_, args)| args)
                    .unwrap_or_default()
            } else {
                String::new()
            };
            rows.push(MacProcessRow {
                pid,
                image_name,
                executable_path: path,
                args,
            });
        }
        Ok(rows)
    }
}

/// Pure parser for the `KERN_PROCARGS2` buffer: returns `(executable_path, joined_argv)`.
pub(crate) fn parse_procargs2(buf: &[u8]) -> Option<(String, String)> {
    if buf.len() < 4 {
        return None;
    }
    let argc = i32::from_ne_bytes([buf[0], buf[1], buf[2], buf[3]]);
    if argc < 0 {
        return None;
    }
    let argc_usize = argc as usize;
    let mut pos = 4usize;
    let path_start = pos;
    while pos < buf.len() && buf[pos] != 0 {
        pos += 1;
    }
    let exec_path = String::from_utf8_lossy(&buf[path_start..pos]).to_string();
    while pos < buf.len() && buf[pos] == 0 {
        pos += 1;
    }
    let mut args: Vec<String> = Vec::with_capacity(argc_usize.min(256));
    for _ in 0..argc_usize {
        if pos >= buf.len() {
            break;
        }
        let start = pos;
        while pos < buf.len() && buf[pos] != 0 {
            pos += 1;
        }
        args.push(String::from_utf8_lossy(&buf[start..pos]).to_string());
        if pos < buf.len() {
            pos += 1;
        }
    }
    Some((exec_path, args.join(" ")))
}

fn executable_basename(path: &str) -> &str {
    path.rsplit('/').next().unwrap_or(path)
}

fn list_all_pids() -> CoreResult<Vec<u32>> {
    // SAFETY: A query with a null buffer is the documented probe for the PID count.
    let probe = unsafe { proc_listallpids(ptr::null_mut(), 0) };
    let mut capacity = if probe > 0 {
        (probe as usize).saturating_add(64)
    } else {
        4096
    };
    for attempt in 0..=MAX_LIST_RETRIES {
        let byte_len = capacity.saturating_mul(size_of::<i32>());
        if byte_len == 0 || byte_len > MAX_PID_LIST_BYTES {
            return Err(CoreError::Io(io::Error::other(
                "proc_listallpids capacity exceeds hard cap",
            )));
        }
        let mut buf = vec![0i32; capacity];
        // SAFETY: `buf` is a writable aligned buffer of `byte_len` bytes and `proc_listallpids`
        // writes at most that many bytes, returning the number of PIDs present.
        let count = unsafe { proc_listallpids(buf.as_mut_ptr().cast::<c_void>(), byte_len as i32) };
        if count <= 0 {
            if attempt == MAX_LIST_RETRIES {
                return Err(CoreError::Io(io::Error::other(
                    "proc_listallpids returned no processes",
                )));
            }
            capacity = capacity.saturating_mul(2);
            continue;
        }
        let count_usize = count as usize;
        if count_usize >= capacity {
            if attempt == MAX_LIST_RETRIES {
                return Err(CoreError::Io(io::Error::other(
                    "proc_listallpids buffer remained undersized",
                )));
            }
            capacity = capacity.saturating_mul(2);
            continue;
        }
        buf.truncate(count_usize);
        return Ok(buf
            .into_iter()
            .filter_map(|pid| u32::try_from(pid).ok())
            .filter(|pid| *pid > 0)
            .collect());
    }
    Err(CoreError::Io(io::Error::other(
        "proc_listallpids exceeded retry limit",
    )))
}

fn query_pid_path(pid: u32) -> Option<String> {
    let pid_i32 = i32::try_from(pid).ok()?;
    if pid_i32 <= 0 {
        return None;
    }
    let mut buf = [0u8; PROC_PIDPATH_BUFFER];
    // SAFETY: `buf` is writable storage of PROC_PIDPATH_BUFFER bytes; proc_pidpath writes at
    // most that length and returns the number of bytes written (0 on failure).
    let len = unsafe {
        proc_pidpath(
            pid_i32,
            buf.as_mut_ptr().cast::<c_void>(),
            PROC_PIDPATH_BUFFER as u32,
        )
    };
    if len <= 0 {
        return None;
    }
    let len_usize = (len as usize).min(PROC_PIDPATH_BUFFER);
    let end = buf[..len_usize]
        .iter()
        .position(|&b| b == 0)
        .unwrap_or(len_usize);
    if end == 0 {
        return None;
    }
    let path = String::from_utf8_lossy(&buf[..end]).to_string();
    if path.trim().is_empty() {
        None
    } else {
        Some(path)
    }
}

fn query_procargs2(pid: u32) -> Option<(String, String)> {
    let pid_i32 = i32::try_from(pid).ok()?;
    if pid_i32 <= 0 {
        return None;
    }
    let mut mib = [CTL_KERN, KERN_PROCARGS2, pid_i32];
    let mut size: usize = 0;
    // SAFETY: `mib` has 3 valid entries; a null oldp/size query writes the required byte size
    // into `size` and reads no process memory.
    let rc = unsafe {
        sysctl(
            mib.as_mut_ptr(),
            mib.len() as u32,
            ptr::null_mut(),
            &mut size,
            ptr::null_mut(),
            0,
        )
    };
    if rc != 0 || !(4..=MAX_PROCARGS_BYTES).contains(&size) {
        return None;
    }
    let mut buf = vec![0u8; size];
    let mut len = buf.len();
    // SAFETY: `buf` is writable for `len` bytes and `len` points to a live usize; sysctl
    // writes at most `len` bytes and updates `len` to the bytes actually written.
    let rc2 = unsafe {
        sysctl(
            mib.as_mut_ptr(),
            mib.len() as u32,
            buf.as_mut_ptr().cast::<c_void>(),
            &mut len,
            ptr::null_mut(),
            0,
        )
    };
    if rc2 != 0 || len == 0 {
        return None;
    }
    let valid_len = len.min(buf.len());
    parse_procargs2(&buf[..valid_len])
}

/// POSIX process-group guard. Children are spawned with
/// `std::os::unix::process::CommandExt::process_group(0)`; dropping the guard
/// sends `SIGKILL` to `-pgid` strictly when `pgid > 0`.
#[derive(Debug)]
pub struct ProcessGroupGuard {
    pgid: i32,
}

impl ProcessGroupGuard {
    /// Wrap an already-created process group leader PID. Rejects non-positive PIDs
    /// and the caller's own process group.
    pub fn from_pgid(pgid: i32) -> Option<Self> {
        if pgid <= 0 {
            return None;
        }
        // SAFETY: `getpgrp` has no preconditions and returns the caller's process group ID.
        let own = unsafe { getpgrp() };
        if pgid == own {
            return None;
        }
        Some(Self { pgid })
    }

    /// Spawn `command` as a new process-group leader and return `(child, guard)`.
    pub fn spawn(command: &mut Command) -> io::Result<(Child, Self)> {
        command.process_group(0);
        let child = command.spawn()?;
        let pid = i32::try_from(child.id())
            .map_err(|_| io::Error::other("child pid exceeds i32 range"))?;
        let guard = Self::from_pgid(pid)
            .ok_or_else(|| io::Error::other("failed to establish process group"))?;
        Ok((child, guard))
    }

    pub fn pgid(&self) -> i32 {
        self.pgid
    }

    /// Disarm the guard without signaling, returning the previously held pgid.
    pub fn disarm(&mut self) -> i32 {
        let pgid = self.pgid;
        self.pgid = 0;
        pgid
    }
}

impl Drop for ProcessGroupGuard {
    fn drop(&mut self) {
        if self.pgid > 0 {
            // SAFETY: `self.pgid` is a positive process-group ID owned by this guard; a
            // negative pid targets the entire group. `SIGKILL` has no preconditions.
            unsafe { kill(-self.pgid, SIGKILL) };
            self.pgid = 0;
        }
    }
}

#[cfg(test)]
mod tests {
    use std::os::unix::process::ExitStatusExt;

    use super::*;

    #[test]
    fn parses_procargs2_buffer() {
        let mut buf = Vec::new();
        buf.extend_from_slice(&2i32.to_ne_bytes());
        buf.extend_from_slice(b"/usr/local/bin/node\0");
        buf.extend_from_slice(&[0, 0, 0, 0]);
        buf.extend_from_slice(b"node\0/usr/local/bin/zcode.cjs\0--flag\0");
        let parsed = parse_procargs2(&buf);
        assert!(parsed.is_some());
        let (path, args) = parsed.unwrap_or_else(|| (String::new(), String::new()));
        assert_eq!(path, "/usr/local/bin/node");
        assert_eq!(args, "node /usr/local/bin/zcode.cjs");
        assert!(parse_procargs2(&[1, 2]).is_none());
        let negative = (-1i32).to_ne_bytes();
        assert!(parse_procargs2(&negative).is_none());
    }

    #[test]
    fn sampler_lists_current_process() -> CoreResult<()> {
        let self_pid = std::process::id();
        let mut sampler = MacProcessSampler::new();
        let rows = sampler.poll(&HashSet::new(), None)?;
        assert!(rows.iter().any(|r| r.pid == self_pid));
        let filtered = sampler.poll(&HashSet::new(), Some(self_pid))?;
        assert!(!filtered.iter().any(|r| r.pid == self_pid));
        Ok(())
    }

    #[test]
    fn process_group_guard_kills_children_without_pre_exec() -> io::Result<()> {
        let mut command = Command::new("/bin/sleep");
        command.arg("30");
        let (mut child, guard) = ProcessGroupGuard::spawn(&mut command)?;
        assert!(guard.pgid() > 0);
        drop(guard);
        let status = child.wait()?;
        assert_eq!(status.signal(), Some(SIGKILL));
        assert!(ProcessGroupGuard::from_pgid(0).is_none());
        assert!(ProcessGroupGuard::from_pgid(-5).is_none());
        Ok(())
    }

    #[test]
    fn process_group_guard_disarm_skips_signal() -> io::Result<()> {
        let mut command = Command::new("/bin/sleep");
        command.arg("30");
        let (mut child, mut guard) = ProcessGroupGuard::spawn(&mut command)?;
        assert!(guard.disarm() > 0);
        assert_eq!(guard.pgid(), 0);
        drop(guard);
        child.kill()?;
        let _ = child.wait()?;
        Ok(())
    }
}
