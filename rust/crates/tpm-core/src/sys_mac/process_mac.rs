//! macOS process sampling (`proc_listallpids` + `proc_pidinfo(PROC_PIDTASKALLINFO /
//! PROC_PIDTBSDINFO)` + `proc_pidpath` + `sysctl(CTL_KERN, KERN_PROCARGS2)`) and a
//! POSIX process-group guard. Zero `ps`/`pgrep` subprocesses; zero `pre_exec` closures.

use std::collections::{HashMap, HashSet};
use std::ffi::c_void;
use std::io;
use std::mem::zeroed;
use std::os::unix::process::CommandExt;
use std::process::{Child, Command};
use std::ptr;
use std::time::{Duration, Instant};

use crate::agent::normalize_exe_name;
use crate::error::{CoreError, CoreResult};

const CTL_KERN: i32 = 1;
const KERN_PROCARGS2: i32 = 49;
const PROC_PIDTASKALLINFO: i32 = 2;
const PROC_PIDTBSDINFO: i32 = 3;
const PROC_PIDPATH_BUFFER: usize = 4096;
const MAX_PROCARGS_BYTES: usize = 1024 * 1024;
const MAX_PID_LIST_BYTES: usize = 4 * 1024 * 1024;
const MAX_LIST_RETRIES: usize = 3;
const MAX_CMDLINE_CACHE_ENTRIES: usize = 1024;
const CMDLINE_CACHE_TTL: Duration = Duration::from_secs(600);
const SIGKILL: i32 = 9;

/// Exact XNU `struct proc_bsdinfo` layout (`bsd/sys/proc_info.h`, 136 bytes on 64-bit Darwin).
#[repr(C)]
#[derive(Clone, Copy)]
struct ProcBsdInfo {
    _pad0: [u32; 4], // flags, status, xstatus, pid
    pbi_ppid: u32,
    _pad1: [u32; 7], // uid, gid, ruid, rgid, svuid, svgid, rfu_1
    pbi_comm: [u8; 16],
    pbi_name: [u8; 32],
    _pad2: [u32; 6], // nfiles, pgid, pjobc, e_tdev, e_tpgid, nice
    pbi_start_tvsec: u64,
    pbi_start_tvusec: u64,
}
const _: () = assert!(size_of::<ProcBsdInfo>() == 136);

/// Exact XNU `struct proc_taskinfo` layout (`bsd/sys/proc_info.h`, 96 bytes on 64-bit Darwin).
#[repr(C)]
#[derive(Clone, Copy)]
struct ProcTaskInfo {
    _pad0: [u64; 2], // virtual_size, resident_size
    pti_total_user: u64,
    pti_total_system: u64,
    _pad1: [u64; 8], // threads_user/system + 12 i32 counters
}
const _: () = assert!(size_of::<ProcTaskInfo>() == 96);

/// Exact XNU `struct proc_taskallinfo` layout (`bsd/sys/proc_info.h`, 232 bytes on 64-bit Darwin).
#[repr(C)]
#[derive(Clone, Copy)]
struct ProcTaskAllInfo {
    pbsd: ProcBsdInfo,
    ptinfo: ProcTaskInfo,
}
const _: () = assert!(size_of::<ProcTaskAllInfo>() == 232);

#[repr(C)]
#[derive(Clone, Copy)]
struct MachTimebaseInfo {
    numer: u32,
    denom: u32,
}

extern "C" {
    fn proc_listallpids(buffer: *mut c_void, buffersize: i32) -> i32;
    fn proc_pidinfo(pid: i32, flavor: i32, arg: u64, buffer: *mut c_void, buffersize: i32) -> i32;
    fn proc_pidpath(pid: i32, buffer: *mut c_void, buffersize: u32) -> i32;
    fn mach_timebase_info(info: *mut MachTimebaseInfo) -> i32;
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

#[derive(Debug, Clone)]
struct CachedCmdline {
    value: String,
    cached_at: Instant,
}

/// Parsed macOS process row aligned with `tpm_core::agent::ProcessSample`.
#[derive(Debug, Clone, PartialEq)]
pub struct MacProcessRow {
    pub pid: u32,
    pub ppid: u32,
    pub image_name: String,
    pub executable_path: String,
    pub args: String,
    pub start_time_us: u64,
    pub cpu_percent: f64,
}

/// Stateful macOS process sampler with `(pid, start_time_us)` cmdline caching and CPU deltas.
pub struct MacProcessSampler {
    cmdline_cache: HashMap<(u32, u64), CachedCmdline>,
    prev_cpu_ns: HashMap<(u32, u64), u128>,
    prev_instant: Option<Instant>,
    timebase: (u64, u64),
}

impl Default for MacProcessSampler {
    fn default() -> Self {
        Self::new()
    }
}

impl MacProcessSampler {
    pub fn new() -> Self {
        Self {
            cmdline_cache: HashMap::new(),
            prev_cpu_ns: HashMap::new(),
            prev_instant: None,
            timebase: query_mach_timebase(),
        }
    }

    pub fn clear_cache(&mut self) {
        self.cmdline_cache.clear();
        self.prev_cpu_ns.clear();
        self.prev_instant = None;
    }

    /// Enumerate all PIDs and collect `ppid`, `cpu_percent`, path, and cached args metadata.
    pub fn poll(
        &mut self,
        candidate_exes: &HashSet<String>,
        exclude_pid: Option<u32>,
    ) -> CoreResult<Vec<MacProcessRow>> {
        let pids = list_all_pids()?;
        let now = Instant::now();
        let wall_ns = self
            .prev_instant
            .map(|p| now.saturating_duration_since(p).as_nanos())
            .unwrap_or(0);
        let filter = !candidate_exes.is_empty();
        let mut alive_keys: HashSet<(u32, u64)> = HashSet::with_capacity(pids.len());
        let mut next_cpu_ns: HashMap<(u32, u64), u128> = HashMap::with_capacity(pids.len());
        let mut rows = Vec::with_capacity(if filter { 8 } else { pids.len() });

        for pid in pids {
            if exclude_pid == Some(pid) {
                continue;
            }
            let (ppid, start_time_us, cpu_ns, fallback_name) = sample_proc_meta(pid, self.timebase);
            let Some(path) = query_pid_path(pid)
                .or_else(|| (!fallback_name.is_empty()).then_some(fallback_name))
            else {
                continue;
            };
            let key = (pid, start_time_us);
            alive_keys.insert(key);
            let cpu_percent = if let Some(cur_ns) = cpu_ns {
                let pct = self
                    .prev_cpu_ns
                    .get(&key)
                    .map(|&prev_ns| compute_cpu_percent(prev_ns, cur_ns, wall_ns))
                    .unwrap_or(0.0);
                next_cpu_ns.insert(key, cur_ns);
                pct
            } else {
                0.0
            };
            let image_name = path.rsplit('/').next().unwrap_or(&path).to_string();
            let normalized = normalize_exe_name(&image_name);
            if filter && !candidate_exes.contains(&normalized) {
                continue;
            }
            let args = if candidate_exes.contains(&normalized) {
                cached_or_query_args(&mut self.cmdline_cache, key, pid, now, CMDLINE_CACHE_TTL)
            } else {
                String::new()
            };
            rows.push(MacProcessRow {
                pid,
                ppid,
                image_name,
                executable_path: path,
                args,
                start_time_us,
                cpu_percent,
            });
        }
        self.cmdline_cache.retain(|k, _| alive_keys.contains(k));
        self.prev_cpu_ns = next_cpu_ns;
        self.prev_instant = Some(now);
        Ok(rows)
    }
}

fn sample_proc_meta(pid: u32, timebase: (u64, u64)) -> (u32, u64, Option<u128>, String) {
    if let Some(all) = query_pidinfo::<ProcTaskAllInfo>(pid, PROC_PIDTASKALLINFO) {
        let ticks = u128::from(all.ptinfo.pti_total_user)
            .saturating_add(u128::from(all.ptinfo.pti_total_system));
        let ns = scale_ticks_to_ns(ticks, timebase);
        return (
            all.pbsd.pbi_ppid,
            start_time_micros(&all.pbsd),
            Some(ns),
            bsd_fallback_name(&all.pbsd),
        );
    }
    if let Some(bsd) = query_pidinfo::<ProcBsdInfo>(pid, PROC_PIDTBSDINFO) {
        return (
            bsd.pbi_ppid,
            start_time_micros(&bsd),
            None,
            bsd_fallback_name(&bsd),
        );
    }
    (0, 0, None, String::new())
}

pub(crate) fn compute_cpu_percent(prev_ns: u128, cur_ns: u128, wall_ns: u128) -> f64 {
    if wall_ns == 0 {
        0.0
    } else {
        (cur_ns.saturating_sub(prev_ns) as f64 / wall_ns as f64 * 100.0).max(0.0)
    }
}

fn scale_ticks_to_ns(ticks: u128, timebase: (u64, u64)) -> u128 {
    ticks.saturating_mul(u128::from(timebase.0.max(1))) / u128::from(timebase.1.max(1))
}

fn query_mach_timebase() -> (u64, u64) {
    let mut tb = MachTimebaseInfo { numer: 1, denom: 1 };
    // SAFETY: `tb` is a valid writable `MachTimebaseInfo` out-parameter.
    let rc = unsafe { mach_timebase_info(&mut tb) };
    if rc == 0 && tb.numer > 0 && tb.denom > 0 {
        (u64::from(tb.numer), u64::from(tb.denom))
    } else {
        (1, 1)
    }
}

fn start_time_micros(bsd: &ProcBsdInfo) -> u64 {
    bsd.pbi_start_tvsec
        .saturating_mul(1_000_000)
        .saturating_add(bsd.pbi_start_tvusec)
}

fn cstr_from_bytes(buf: &[u8]) -> String {
    let end = buf.iter().position(|&b| b == 0).unwrap_or(buf.len());
    String::from_utf8_lossy(&buf[..end]).trim().to_string()
}

fn bsd_fallback_name(bsd: &ProcBsdInfo) -> String {
    let name = cstr_from_bytes(&bsd.pbi_name);
    if !name.is_empty() {
        name
    } else {
        cstr_from_bytes(&bsd.pbi_comm)
    }
}

fn query_pidinfo<T: Copy>(pid: u32, flavor: i32) -> Option<T> {
    let pid_i32 = i32::try_from(pid).ok()?;
    if pid_i32 <= 0 {
        return None;
    }
    // SAFETY: Callers pass plain-old-data C structs where all-zero bits are valid.
    let mut info: T = unsafe { zeroed() };
    let expected = size_of::<T>() as i32;
    // SAFETY: `info` is writable storage of exactly `expected` bytes for `flavor`.
    let got = unsafe {
        proc_pidinfo(
            pid_i32,
            flavor,
            0,
            (&mut info as *mut T).cast::<c_void>(),
            expected,
        )
    };
    (got == expected).then_some(info)
}

fn cached_or_query_args(
    cache: &mut HashMap<(u32, u64), CachedCmdline>,
    key: (u32, u64),
    pid: u32,
    now: Instant,
    ttl: Duration,
) -> String {
    if let Some(entry) = cache.get(&key) {
        if now.saturating_duration_since(entry.cached_at) < ttl {
            return entry.value.clone();
        }
    }
    let val = query_procargs2(pid)
        .map(|(_, args)| args)
        .unwrap_or_default();
    insert_cmdline_bounded(cache, key, val.clone(), now, ttl);
    val
}

fn insert_cmdline_bounded(
    cache: &mut HashMap<(u32, u64), CachedCmdline>,
    key: (u32, u64),
    value: String,
    now: Instant,
    ttl: Duration,
) {
    if cache.len() >= MAX_CMDLINE_CACHE_ENTRIES && !cache.contains_key(&key) {
        cache.retain(|_, v| now.saturating_duration_since(v.cached_at) < ttl);
        if cache.len() >= MAX_CMDLINE_CACHE_ENTRIES {
            if let Some(oldest) = cache
                .iter()
                .min_by_key(|(_, v)| v.cached_at)
                .map(|(k, _)| *k)
            {
                cache.remove(&oldest);
            }
        }
    }
    cache.insert(
        key,
        CachedCmdline {
            value,
            cached_at: now,
        },
    );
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
    let mut pos = 4usize;
    let path_start = pos;
    while pos < buf.len() && buf[pos] != 0 {
        pos += 1;
    }
    let exec_path = String::from_utf8_lossy(&buf[path_start..pos]).to_string();
    while pos < buf.len() && buf[pos] == 0 {
        pos += 1;
    }
    let mut args = Vec::with_capacity((argc as usize).min(256));
    for _ in 0..(argc as usize) {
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

fn list_all_pids() -> CoreResult<Vec<u32>> {
    // SAFETY: Null buffer is the documented probe for the PID count.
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
        // SAFETY: `buf` is writable aligned storage of `byte_len` bytes.
        let count = unsafe { proc_listallpids(buf.as_mut_ptr().cast::<c_void>(), byte_len as i32) };
        if count <= 0 || (count as usize) >= capacity {
            if attempt == MAX_LIST_RETRIES {
                return Err(CoreError::Io(io::Error::other(
                    "proc_listallpids buffer remained invalid",
                )));
            }
            capacity = capacity.saturating_mul(2);
            continue;
        }
        buf.truncate(count as usize);
        return Ok(buf
            .into_iter()
            .filter_map(|p| u32::try_from(p).ok())
            .filter(|p| *p > 0)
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
    // SAFETY: `buf` is writable storage of `PROC_PIDPATH_BUFFER` bytes.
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
    let n = (len as usize).min(PROC_PIDPATH_BUFFER);
    let end = buf[..n].iter().position(|&b| b == 0).unwrap_or(n);
    let path = (end > 0).then(|| String::from_utf8_lossy(&buf[..end]).to_string())?;
    (!path.trim().is_empty()).then_some(path)
}

fn query_procargs2(pid: u32) -> Option<(String, String)> {
    let pid_i32 = i32::try_from(pid).ok()?;
    if pid_i32 <= 0 {
        return None;
    }
    let mut mib = [CTL_KERN, KERN_PROCARGS2, pid_i32];
    let mut size: usize = 0;
    // SAFETY: Null oldp queries required byte size without reading process memory.
    let rc = unsafe {
        sysctl(
            mib.as_mut_ptr(),
            3,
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
    // SAFETY: `buf` is writable for `len` bytes and `len` is updated with actual length.
    let rc2 = unsafe {
        sysctl(
            mib.as_mut_ptr(),
            3,
            buf.as_mut_ptr().cast::<c_void>(),
            &mut len,
            ptr::null_mut(),
            0,
        )
    };
    if rc2 != 0 || len == 0 {
        return None;
    }
    parse_procargs2(&buf[..len.min(buf.len())])
}

/// POSIX process-group guard killing `-pgid` with `SIGKILL` on drop when `pgid > 0`.
#[derive(Debug)]
pub struct ProcessGroupGuard {
    pgid: i32,
}

impl ProcessGroupGuard {
    pub fn from_pgid(pgid: i32) -> Option<Self> {
        if pgid <= 0 {
            return None;
        }
        // SAFETY: `getpgrp` has no preconditions.
        let own = unsafe { getpgrp() };
        (pgid != own).then_some(Self { pgid })
    }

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

    pub fn disarm(&mut self) -> i32 {
        let pgid = self.pgid;
        self.pgid = 0;
        pgid
    }
}

impl Drop for ProcessGroupGuard {
    fn drop(&mut self) {
        if self.pgid > 0 {
            // SAFETY: Positive group ID owned by this guard; negative PID signals the group.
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
        let mut buf = 2i32.to_ne_bytes().to_vec();
        buf.extend_from_slice(
            b"/usr/local/bin/node\0\0\0\0\0node\0/usr/local/bin/zcode.cjs\0--flag\0",
        );
        let (path, args) = parse_procargs2(&buf).unwrap_or_default();
        assert_eq!(path, "/usr/local/bin/node");
        assert_eq!(args, "node /usr/local/bin/zcode.cjs");
        assert!(parse_procargs2(&[1, 2]).is_none());
        assert!(parse_procargs2(&(-1i32).to_ne_bytes()).is_none());
    }

    #[test]
    fn cpu_percent_and_cmdline_cache_bounds() {
        assert!((compute_cpu_percent(100, 350, 1000) - 25.0).abs() < 1e-6);
        assert_eq!(compute_cpu_percent(500, 100, 1000), 0.0);
        assert_eq!(compute_cpu_percent(0, 100, 0), 0.0);
        assert_eq!(scale_ticks_to_ns(30, (125, 3)), 1250);
        let mut cache = HashMap::new();
        let now = Instant::now();
        for i in 0..(MAX_CMDLINE_CACHE_ENTRIES + 5) {
            insert_cmdline_bounded(
                &mut cache,
                (i as u32, 1),
                format!("c-{i}"),
                now,
                CMDLINE_CACHE_TTL,
            );
        }
        assert!(cache.len() <= MAX_CMDLINE_CACHE_ENTRIES);
    }

    #[test]
    fn sampler_lists_current_process_with_ppid_and_start_time() -> CoreResult<()> {
        let self_pid = std::process::id();
        let mut sampler = MacProcessSampler::new();
        let rows = sampler.poll(&HashSet::new(), None)?;
        let me = rows
            .iter()
            .find(|r| r.pid == self_pid)
            .ok_or_else(|| CoreError::Io(io::Error::other("current process missing")))?;
        assert!(me.ppid > 0 && me.start_time_us > 0);
        assert!(!sampler
            .poll(&HashSet::new(), Some(self_pid))?
            .iter()
            .any(|r| r.pid == self_pid));
        Ok(())
    }

    #[test]
    fn process_group_guard_kills_and_disarms() -> io::Result<()> {
        let (mut c1, g1) = ProcessGroupGuard::spawn(Command::new("/bin/sleep").arg("30"))?;
        assert!(g1.pgid() > 0);
        drop(g1);
        assert_eq!(c1.wait()?.signal(), Some(SIGKILL));
        assert!(ProcessGroupGuard::from_pgid(0).is_none());
        let (mut c2, mut g2) = ProcessGroupGuard::spawn(Command::new("/bin/sleep").arg("30"))?;
        assert!(g2.disarm() > 0 && g2.pgid() == 0);
        drop(g2);
        c2.kill()?;
        let _ = c2.wait()?;
        Ok(())
    }
}
