//! Single-syscall Windows process enumerator via `NtQuerySystemInformation(5)`.
//!
//! Steady-state polling performs **0** `OpenProcess` calls. Only uncached
//! `(pid, create_time)` entries whose normalized executable name matches the
//! caller-provided `candidate_exes` set invoke `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)`
//! + `NtQueryInformationProcess(ProcessCommandLineInformation = 60)` and cache the result.

use std::collections::{HashMap, HashSet};
use std::ffi::c_void;
use std::mem::{align_of, size_of};
use std::ptr;
use std::time::{Duration, Instant};

use windows_sys::Win32::Foundation::{CloseHandle, HANDLE, NTSTATUS};
use windows_sys::Win32::System::Threading::{OpenProcess, PROCESS_QUERY_LIMITED_INFORMATION};

use crate::error::{CoreError, CoreResult};

const SYSTEM_PROCESS_INFORMATION: u32 = 5;
const PROCESS_COMMAND_LINE_INFORMATION: u32 = 60;
const STATUS_INFO_LENGTH_MISMATCH: NTSTATUS = -1073741820; // 0xC0000004
const STATUS_BUFFER_TOO_SMALL: NTSTATUS = -1073741789; // 0xC0000023
const STATUS_BUFFER_OVERFLOW: NTSTATUS = -2147483643; // 0x80000005

const INITIAL_SPI_BUFFER_BYTES: usize = 512 * 1024;
const MAX_SPI_BUFFER_BYTES: usize = 32 * 1024 * 1024;
const MAX_SPI_RETRIES: usize = 8;
const INITIAL_CMDLINE_BYTES: usize = 4096;
const MAX_CMDLINE_BYTES: usize = 64 * 1024;
const MAX_CMDLINE_CHARS: usize = 4096;
const MAX_CMDLINE_CACHE_ENTRIES: usize = 1024;
const CMDLINE_CACHE_TTL: Duration = Duration::from_secs(600);

#[derive(Debug, Clone)]
struct CachedCmdline {
    value: String,
    cached_at: Instant,
}

#[link(name = "ntdll")]
extern "system" {
    fn NtQuerySystemInformation(
        system_information_class: u32,
        system_information: *mut c_void,
        system_information_length: u32,
        return_length: *mut u32,
    ) -> NTSTATUS;

    fn NtQueryInformationProcess(
        process_handle: HANDLE,
        process_information_class: u32,
        process_information: *mut c_void,
        process_information_length: u32,
        return_length: *mut u32,
    ) -> NTSTATUS;
}

/// RAII wrapper ensuring Win32 `HANDLE` values are always released via `CloseHandle`.
struct OwnedHandle(HANDLE);

impl Drop for OwnedHandle {
    fn drop(&mut self) {
        if !self.0.is_null() {
            // SAFETY: `self.0` is a valid non-null handle owned uniquely by `OwnedHandle`
            // and closed exactly once on drop.
            unsafe {
                CloseHandle(self.0);
            }
        }
    }
}

/// Exact prefix layout of Windows `UNICODE_STRING` on x64/x86.
#[repr(C)]
#[derive(Clone, Copy)]
struct UnicodeString {
    length: u16,
    maximum_length: u16,
    buffer: *const u16,
}

/// Exact prefix layout of Windows `SYSTEM_PROCESS_INFORMATION` through `SessionId`
/// (verified for Windows 10/11 x64 and x86).
#[repr(C)]
#[derive(Clone, Copy)]
struct SystemProcessInformation {
    next_entry_offset: u32,
    number_of_threads: u32,
    working_set_private_size: i64,
    hard_fault_count: u32,
    number_of_threads_high_watermark: u32,
    cycle_time: u64,
    create_time: i64,
    user_time: i64,
    kernel_time: i64,
    image_name: UnicodeString,
    base_priority: i32,
    unique_process_id: usize,
    inherited_from_unique_process_id: usize,
    handle_count: u32,
    session_id: u32,
}

/// Parsed snapshot row for one OS process.
#[derive(Debug, Clone, PartialEq)]
pub struct SpiProcessRow {
    pub pid: u32,
    pub ppid: u32,
    pub image_name: String,
    pub args: String,
    pub create_time: i64,
    pub kernel_time: i64,
    pub user_time: i64,
    pub threads: u32,
    pub handles: u32,
    pub session_id: u32,
    pub cpu_percent: f64,
}

/// Diagnostic counters from the most recent `poll` call.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct SpiPollStats {
    pub total_processes: usize,
    pub open_process_calls: usize,
    pub cmdline_cache_hits: usize,
    pub buffer_retries: usize,
}

/// Stateful process sampler backed by a single `NtQuerySystemInformation(5)` call.
pub struct SpiProcessSampler {
    cmdline_cache: HashMap<(u32, i64), CachedCmdline>,
    prev_cpu: HashMap<(u32, i64), (i64, u64)>,
    prev_instant: Option<Instant>,
    last_stats: SpiPollStats,
}

impl Default for SpiProcessSampler {
    fn default() -> Self {
        Self::new()
    }
}

impl SpiProcessSampler {
    pub fn new() -> Self {
        Self {
            cmdline_cache: HashMap::new(),
            prev_cpu: HashMap::new(),
            prev_instant: None,
            last_stats: SpiPollStats::default(),
        }
    }

    pub fn last_stats(&self) -> SpiPollStats {
        self.last_stats
    }

    pub fn clear_cache(&mut self) {
        self.cmdline_cache.clear();
        self.prev_cpu.clear();
        self.prev_instant = None;
    }

    /// Enumerate all processes via a single `NtQuerySystemInformation(5)` call.
    ///
    /// Only uncached `(pid, create_time)` entries whose normalized image name is in
    /// `candidate_exes` call `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` and
    /// `NtQueryInformationProcess(ProcessCommandLineInformation = 60)`.
    pub fn poll(
        &mut self,
        candidate_exes: &HashSet<String>,
        exclude_pid: Option<u32>,
    ) -> CoreResult<Vec<SpiProcessRow>> {
        let (buffer, retries) = query_system_process_buffer()?;
        let now = Instant::now();
        let wall_delta = monotonic_delta_100ns(self.prev_instant, now);
        let parsed = parse_spi_buffer(&buffer)?;

        let mut alive_keys: HashSet<(u32, i64)> = HashSet::with_capacity(parsed.len());
        let mut next_cpu: HashMap<(u32, i64), (i64, u64)> = HashMap::with_capacity(parsed.len());
        let mut open_calls = 0usize;
        let mut cache_hits = 0usize;
        let mut rows: Vec<SpiProcessRow> = Vec::with_capacity(parsed.len());

        for raw in parsed {
            if raw.pid == 0 || exclude_pid == Some(raw.pid) {
                continue;
            }
            let key = (raw.pid, raw.create_time);
            alive_keys.insert(key);
            let total_cpu = raw.kernel_time.saturating_add(raw.user_time);
            let cpu_percent = if wall_delta > 0 {
                self.prev_cpu
                    .get(&key)
                    .map(|&(prev_total, _)| {
                        let delta = total_cpu.saturating_sub(prev_total).max(0) as f64;
                        (delta / (wall_delta as f64) * 100.0).max(0.0)
                    })
                    .unwrap_or(0.0)
            } else {
                0.0
            };
            next_cpu.insert(key, (total_cpu, raw.handles as u64));

            let norm = normalize_win_exe(&raw.image_name);
            let args = if !norm.is_empty() && candidate_exes.contains(&norm) {
                if let Some(cached) = self.cmdline_cache.get(&key) {
                    if now.saturating_duration_since(cached.cached_at) < CMDLINE_CACHE_TTL {
                        cache_hits += 1;
                        cached.value.clone()
                    } else {
                        open_calls += 1;
                        let cmd = query_process_command_line(raw.pid).unwrap_or_default();
                        insert_cmdline_bounded(
                            &mut self.cmdline_cache,
                            key,
                            cmd.clone(),
                            now,
                            CMDLINE_CACHE_TTL,
                        );
                        cmd
                    }
                } else {
                    open_calls += 1;
                    let cmd = query_process_command_line(raw.pid).unwrap_or_default();
                    insert_cmdline_bounded(
                        &mut self.cmdline_cache,
                        key,
                        cmd.clone(),
                        now,
                        CMDLINE_CACHE_TTL,
                    );
                    cmd
                }
            } else {
                String::new()
            };

            rows.push(SpiProcessRow {
                pid: raw.pid,
                ppid: raw.ppid,
                image_name: raw.image_name,
                args,
                create_time: raw.create_time,
                kernel_time: raw.kernel_time,
                user_time: raw.user_time,
                threads: raw.threads,
                handles: raw.handles,
                session_id: raw.session_id,
                cpu_percent,
            });
        }

        self.cmdline_cache.retain(|k, _| alive_keys.contains(k));
        self.prev_cpu = next_cpu;
        self.prev_instant = Some(now);
        self.last_stats = SpiPollStats {
            total_processes: rows.len(),
            open_process_calls: open_calls,
            cmdline_cache_hits: cache_hits,
            buffer_retries: retries,
        };
        Ok(rows)
    }
}

struct RawSpiEntry {
    pid: u32,
    ppid: u32,
    image_name: String,
    create_time: i64,
    kernel_time: i64,
    user_time: i64,
    threads: u32,
    handles: u32,
    session_id: u32,
}

fn monotonic_delta_100ns(prev: Option<Instant>, now: Instant) -> i64 {
    prev.map(|p| {
        let nanos = now.saturating_duration_since(p).as_nanos();
        (nanos / 100).min(i64::MAX as u128) as i64
    })
    .unwrap_or(0)
}

fn insert_cmdline_bounded(
    cache: &mut HashMap<(u32, i64), CachedCmdline>,
    key: (u32, i64),
    value: String,
    now: Instant,
    ttl: Duration,
) {
    if !cache.contains_key(&key) {
        if cache.len() >= MAX_CMDLINE_CACHE_ENTRIES {
            // Evict expired entries first.
            cache.retain(|_, entry| now.saturating_duration_since(entry.cached_at) < ttl);
        }
        while cache.len() >= MAX_CMDLINE_CACHE_ENTRIES {
            // Then evict strictly the oldest `cached_at` entry.
            if let Some(oldest) = cache
                .iter()
                .min_by_key(|(_, entry)| entry.cached_at)
                .map(|(k, _)| *k)
            {
                cache.remove(&oldest);
            } else {
                break;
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

fn normalize_win_exe(raw: &str) -> String {
    let trimmed = raw.trim().trim_matches('"').trim_matches('\'');
    let base = trimmed
        .rsplit(['/', '\\'])
        .next()
        .unwrap_or(trimmed)
        .to_ascii_lowercase();
    base.strip_suffix(".exe").unwrap_or(&base).to_string()
}

fn query_system_process_buffer() -> CoreResult<(Vec<u64>, usize)> {
    let mut cap_bytes = INITIAL_SPI_BUFFER_BYTES;
    for attempt in 0..MAX_SPI_RETRIES {
        // Backing store as Vec<u64> guarantees 8-byte alignment for SYSTEM_PROCESS_INFORMATION.
        let words = cap_bytes.div_ceil(size_of::<u64>());
        let mut buf: Vec<u64> = vec![0u64; words];
        let mut ret_len: u32 = 0;
        let byte_len = (buf.len() * size_of::<u64>()).min(u32::MAX as usize) as u32;
        // SAFETY: `buf` is a freshly allocated, 8-byte-aligned writable buffer of `byte_len`
        // bytes, and `ret_len` is a valid mutable `u32` stack variable.
        let status = unsafe {
            NtQuerySystemInformation(
                SYSTEM_PROCESS_INFORMATION,
                buf.as_mut_ptr().cast::<c_void>(),
                byte_len,
                &mut ret_len,
            )
        };
        if status >= 0 {
            let valid_bytes = if ret_len > 0 {
                (ret_len as usize).min(buf.len() * size_of::<u64>())
            } else {
                buf.len() * size_of::<u64>()
            };
            let valid_words = valid_bytes.div_ceil(size_of::<u64>());
            buf.truncate(valid_words);
            return Ok((buf, attempt));
        }
        if status == STATUS_INFO_LENGTH_MISMATCH {
            let hint = (ret_len as usize).saturating_add(64 * 1024);
            let doubled = cap_bytes.saturating_mul(2);
            cap_bytes = hint.max(doubled).min(MAX_SPI_BUFFER_BYTES);
            continue;
        }
        return Err(CoreError::Io(std::io::Error::other(format!(
            "NtQuerySystemInformation(5) failed with NTSTATUS 0x{:08X}",
            status as u32
        ))));
    }
    Err(CoreError::Io(std::io::Error::other(
        "NtQuerySystemInformation(5) exceeded retry limit",
    )))
}

fn parse_spi_buffer(buf: &[u64]) -> CoreResult<Vec<RawSpiEntry>> {
    let total_bytes = std::mem::size_of_val(buf);
    let base = buf.as_ptr().cast::<u8>();
    let mut offset = 0usize;
    let mut out: Vec<RawSpiEntry> = Vec::with_capacity(256);

    loop {
        if offset.saturating_add(size_of::<SystemProcessInformation>()) > total_bytes {
            break;
        }
        let entry_addr = (base as usize).saturating_add(offset);
        if !entry_addr.is_multiple_of(align_of::<SystemProcessInformation>()) {
            return Err(CoreError::Validation(
                "unaligned SYSTEM_PROCESS_INFORMATION entry offset".to_string(),
            ));
        }
        // SAFETY: `offset + size_of::<SystemProcessInformation>() <= total_bytes` and
        // `entry_addr` is aligned for `SystemProcessInformation`.
        let info = unsafe { ptr::read(base.add(offset).cast::<SystemProcessInformation>()) };

        let image_name = decode_unicode_string(info.image_name, base as usize, total_bytes);
        let pid = u32::try_from(info.unique_process_id).unwrap_or(0);
        let ppid = u32::try_from(info.inherited_from_unique_process_id).unwrap_or(0);
        out.push(RawSpiEntry {
            pid,
            ppid,
            image_name,
            create_time: info.create_time,
            kernel_time: info.kernel_time,
            user_time: info.user_time,
            threads: info.number_of_threads,
            handles: info.handle_count,
            session_id: info.session_id,
        });

        if info.next_entry_offset == 0 {
            break;
        }
        let next = offset.saturating_add(info.next_entry_offset as usize);
        if next <= offset || next >= total_bytes {
            break;
        }
        offset = next;
    }
    Ok(out)
}

fn decode_unicode_string(us: UnicodeString, buf_start: usize, buf_len: usize) -> String {
    if us.length == 0 || us.buffer.is_null() {
        return String::new();
    }
    let ptr_addr = us.buffer as usize;
    let buf_end = buf_start.saturating_add(buf_len);
    let byte_len = (us.length as usize) & !1;
    if byte_len == 0
        || ptr_addr < buf_start
        || ptr_addr.saturating_add(byte_len) > buf_end
        || !ptr_addr.is_multiple_of(align_of::<u16>())
    {
        return String::new();
    }
    let units = byte_len / size_of::<u16>();
    // SAFETY: `us.buffer` lies strictly within `[buf_start, buf_start + buf_len)`,
    // is 2-byte aligned, and spans `units` initialized `u16` elements.
    let slice = unsafe { std::slice::from_raw_parts(us.buffer, units) };
    String::from_utf16_lossy(slice)
}

fn query_process_command_line(pid: u32) -> Option<String> {
    // SAFETY: Calling `OpenProcess` with read-only limited query access and `bInheritHandle = 0`.
    let raw_handle = unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid) };
    if raw_handle.is_null() {
        return None;
    }
    let handle = OwnedHandle(raw_handle);

    let mut cap_bytes = INITIAL_CMDLINE_BYTES;
    for _ in 0..4 {
        let words = cap_bytes.div_ceil(size_of::<u64>());
        let mut buf: Vec<u64> = vec![0u64; words];
        let mut ret_len: u32 = 0;
        let byte_len = (buf.len() * size_of::<u64>()).min(u32::MAX as usize) as u32;
        // SAFETY: `handle.0` is an open process handle with `PROCESS_QUERY_LIMITED_INFORMATION`,
        // `buf` is 8-byte aligned and writable for `byte_len` bytes, and `ret_len` is valid.
        let status = unsafe {
            NtQueryInformationProcess(
                handle.0,
                PROCESS_COMMAND_LINE_INFORMATION,
                buf.as_mut_ptr().cast::<c_void>(),
                byte_len,
                &mut ret_len,
            )
        };
        if status >= 0 {
            let total_bytes = buf.len() * size_of::<u64>();
            if total_bytes < size_of::<UnicodeString>() {
                return None;
            }
            let base = buf.as_ptr().cast::<u8>();
            // SAFETY: `total_bytes >= size_of::<UnicodeString>()` and `buf` is 8-byte aligned.
            let us = unsafe { ptr::read(base.cast::<UnicodeString>()) };
            let decoded = decode_unicode_string(us, base as usize, total_bytes);
            if decoded.chars().count() > MAX_CMDLINE_CHARS {
                return Some(decoded.chars().take(MAX_CMDLINE_CHARS).collect());
            }
            return Some(decoded);
        }
        if matches!(
            status,
            STATUS_INFO_LENGTH_MISMATCH | STATUS_BUFFER_TOO_SMALL | STATUS_BUFFER_OVERFLOW
        ) {
            let needed = (ret_len as usize).saturating_add(256);
            if needed > MAX_CMDLINE_BYTES {
                return None;
            }
            cap_bytes = needed
                .max(cap_bytes.saturating_mul(2))
                .min(MAX_CMDLINE_BYTES);
            continue;
        }
        return None;
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn enumerates_self_pid_and_steady_state_zero_open_process() -> CoreResult<()> {
        let self_pid = std::process::id();
        let self_exe = std::env::current_exe()
            .ok()
            .and_then(|p| {
                p.file_name()
                    .map(|n| normalize_win_exe(&n.to_string_lossy()))
            })
            .unwrap_or_default();
        assert!(!self_exe.is_empty());

        let mut candidates = HashSet::new();
        candidates.insert(self_exe);

        let mut sampler = SpiProcessSampler::new();
        let first = sampler.poll(&candidates, None)?;
        assert!(first.iter().any(|r| r.pid == self_pid));
        assert!(
            sampler.last_stats().open_process_calls >= 1,
            "first poll must resolve cmdline for self candidate"
        );

        let second = sampler.poll(&candidates, None)?;
        assert!(second.iter().any(|r| r.pid == self_pid));
        assert_eq!(
            sampler.last_stats().open_process_calls,
            0,
            "steady-state poll must perform zero OpenProcess calls"
        );
        assert!(sampler.last_stats().cmdline_cache_hits >= 1);
        Ok(())
    }

    #[test]
    fn empty_candidates_perform_zero_open_process() -> CoreResult<()> {
        let mut sampler = SpiProcessSampler::new();
        let rows = sampler.poll(&HashSet::new(), None)?;
        assert!(!rows.is_empty());
        assert_eq!(sampler.last_stats().open_process_calls, 0);
        Ok(())
    }

    #[test]
    fn cmdline_cache_enforces_1024_hard_cap() {
        let mut cache = HashMap::new();
        let base = Instant::now();
        for i in 0..1500_u32 {
            insert_cmdline_bounded(
                &mut cache,
                (i, 1),
                format!("cmd-{i}"),
                base + Duration::from_millis(i as u64),
                CMDLINE_CACHE_TTL,
            );
        }
        assert_eq!(cache.len(), MAX_CMDLINE_CACHE_ENTRIES);
        assert_eq!(MAX_CMDLINE_CACHE_ENTRIES, 1024);
        // Oldest entries (0..476) must have been evicted; newest (1499) retained.
        assert!(!cache.contains_key(&(0, 1)));
        assert!(!cache.contains_key(&(475, 1)));
        assert!(cache.contains_key(&(476, 1)));
        assert!(cache.contains_key(&(1499, 1)));
        // Updating an existing key must not evict other entries unnecessarily.
        insert_cmdline_bounded(
            &mut cache,
            (1499, 1),
            "updated".to_string(),
            base + Duration::from_millis(2000),
            CMDLINE_CACHE_TTL,
        );
        assert_eq!(cache.len(), MAX_CMDLINE_CACHE_ENTRIES);
        assert_eq!(
            cache.get(&(1499, 1)).map(|e| e.value.as_str()),
            Some("updated")
        );
    }

    #[test]
    fn cmdline_cache_evicts_expired_before_oldest_fresh() {
        let mut cache = HashMap::new();
        let base = Instant::now();
        let ttl = Duration::from_secs(10);
        // Insert entry (1, 1) at t=0 (will be expired by t=15s).
        insert_cmdline_bounded(&mut cache, (1, 1), "expired".to_string(), base, ttl);
        // Fill remaining slots with fresh entries at t=10s..11s.
        for i in 2..=MAX_CMDLINE_CACHE_ENTRIES as u32 {
            insert_cmdline_bounded(
                &mut cache,
                (i, 1),
                format!("fresh-{i}"),
                base + Duration::from_secs(10) + Duration::from_micros(i as u64),
                ttl,
            );
        }
        // At t=15s, inserting a new key must evict expired (1, 1) and keep fresh (2, 1).
        insert_cmdline_bounded(
            &mut cache,
            (9999, 1),
            "newest".to_string(),
            base + Duration::from_secs(15),
            ttl,
        );
        assert_eq!(cache.len(), MAX_CMDLINE_CACHE_ENTRIES);
        assert!(!cache.contains_key(&(1, 1)));
        assert!(cache.contains_key(&(2, 1)));
        assert!(cache.contains_key(&(9999, 1)));
    }

    #[test]
    fn monotonic_delta_is_non_negative_and_tracks_elapsed() {
        let t0 = Instant::now();
        assert_eq!(monotonic_delta_100ns(None, t0), 0);
        let t1 = t0 + std::time::Duration::from_millis(250);
        assert_eq!(monotonic_delta_100ns(Some(t0), t1), 2_500_000);
        // Reversed timestamps clamp to 0 via saturating_duration_since.
        assert_eq!(monotonic_delta_100ns(Some(t1), t0), 0);
    }
}
