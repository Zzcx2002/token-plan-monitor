#![forbid(unsafe_code)]

use std::collections::HashMap;
use std::fs::{self, File};
use std::io::{Read, Write};
use std::path::{Component, Path, PathBuf};
use std::sync::{Arc, Condvar, Mutex, OnceLock};
use std::time::{Duration, Instant};

use crate::error::{CoreError, CoreResult};
use crate::paths::{normalize_scope_path_str, sha256_prefix16};

type ThreadLockState = Arc<(Mutex<bool>, Condvar)>;

fn thread_lock_registry() -> &'static Mutex<HashMap<PathBuf, ThreadLockState>> {
    static REGISTRY: OnceLock<Mutex<HashMap<PathBuf, ThreadLockState>>> = OnceLock::new();
    REGISTRY.get_or_init(|| Mutex::new(HashMap::new()))
}

struct OwnedThreadLock {
    state: ThreadLockState,
}

impl Drop for OwnedThreadLock {
    fn drop(&mut self) {
        if let Ok(mut held) = self.state.0.lock() {
            *held = false;
            self.state.1.notify_one();
        }
    }
}

fn acquire_owned_thread_lock(
    key: PathBuf,
    deadline: Instant,
    label: &Path,
) -> CoreResult<OwnedThreadLock> {
    let state = {
        let mut reg = thread_lock_registry()
            .lock()
            .map_err(|_| CoreError::LockTimeout("lock registry poisoned".to_string()))?;
        Arc::clone(
            reg.entry(key)
                .or_insert_with(|| Arc::new((Mutex::new(false), Condvar::new()))),
        )
    };

    let mut held = state
        .0
        .lock()
        .map_err(|_| CoreError::LockTimeout("thread lock poisoned".to_string()))?;
    while *held {
        let now = Instant::now();
        if now >= deadline {
            return Err(CoreError::LockTimeout(format!(
                "timed out waiting for thread lock {}",
                label.display()
            )));
        }
        let rem = deadline.saturating_duration_since(now);
        let (guard, _) = state
            .1
            .wait_timeout(held, rem)
            .map_err(|_| CoreError::LockTimeout("thread lock poisoned".to_string()))?;
        held = guard;
    }
    *held = true;
    drop(held);
    Ok(OwnedThreadLock { state })
}

/// Return `true` when `path` is a symlink, Windows NTFS junction/mount point,
/// or cannot be inspected safely (mirrors Python `core/agent_log_common.py::is_unsafe_path`).
pub fn is_unsafe_path(path: &Path) -> bool {
    let meta = match fs::symlink_metadata(path) {
        Ok(m) => m,
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => return false,
        #[cfg(unix)]
        Err(err) if err.kind() == std::io::ErrorKind::NotADirectory => return false,
        Err(_) => return true,
    };
    if meta.file_type().is_symlink() {
        #[cfg(target_os = "macos")]
        if is_macos_system_root_symlink(path) {
            return false;
        }
        return true;
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        const FILE_ATTRIBUTE_REPARSE_POINT: u32 = 0x0400;
        if (meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT) != 0
            && crate::sys_win::is_unsafe_reparse_point(path)
        {
            return true;
        }
    }
    false
}

#[cfg(target_os = "macos")]
fn is_macos_system_root_symlink(path: &Path) -> bool {
    let expected: &[&str] = match path {
        p if p == Path::new("/var") => &["private/var", "/private/var"],
        p if p == Path::new("/tmp") => &["private/tmp", "/private/tmp"],
        p if p == Path::new("/etc") => &["private/etc", "/private/etc"],
        _ => return false,
    };
    fs::read_link(path)
        .map(|target| expected.iter().any(|e| target == Path::new(e)))
        .unwrap_or(false)
}

/// Reject symlinks, Windows junctions, or uninspectable ancestors on `path`.
#[inline(never)]
pub fn guard_safe_config_path(path: &Path) -> CoreResult<()> {
    let abs = absolute_lexical_path(path)?;
    let mut cur: Option<&Path> = Some(abs.as_path());
    while let Some(candidate) = cur {
        if is_unsafe_path(candidate) {
            return Err(CoreError::UnsafePath(format!(
                "refusing symlink or unsafe reparse point: {}",
                candidate.display()
            )));
        }
        cur = candidate.parent();
    }
    Ok(())
}

/// Reject symlinks/junctions on `path` itself or any ancestor directory.
pub fn is_unsafe_path_tree(path: &Path) -> bool {
    is_unsafe_path(path) || guard_safe_config_path(path).is_err()
}

/// Compute the external config lock file path compatible with Python `core/atomic_io.py`:
/// `<data_dir>/locks/.{filename}.{sha256(lower(abs_path))[:16]}.lock`.
#[inline(never)]
pub fn external_lock_file_path(data_dir: &Path, target: &Path) -> CoreResult<PathBuf> {
    let abs = absolute_lexical_path(target)?;
    let normalized = normalize_scope_path_str(&abs.to_string_lossy());
    let digest = sha256_prefix16(normalized.as_bytes());
    let raw_name = target
        .file_name()
        .map(|s| s.to_string_lossy().to_string())
        .unwrap_or_else(|| "config".to_string());
    let clean_name = raw_name.trim_start_matches('.');
    let name = if clean_name.is_empty() {
        "config"
    } else {
        clean_name
    };
    Ok(data_dir
        .join("locks")
        .join(format!(".{name}.{digest}.lock")))
}

/// RAII exclusive advisory lock (holds both in-process thread lock and cross-process OS file lock
/// continuously until `Drop`).
pub struct ExclusiveFileLock {
    lock_file: PathBuf,
    // Field order matters: OS file handle unlocks/closes before `_thread_lock` releases.
    file: Option<File>,
    _thread_lock: OwnedThreadLock,
}

impl ExclusiveFileLock {
    pub fn lock_file(&self) -> &Path {
        &self.lock_file
    }
}

impl Drop for ExclusiveFileLock {
    fn drop(&mut self) {
        if let Some(file) = self.file.take() {
            let _ = file.unlock();
        }
    }
}

/// Acquire a fail-closed cross-thread and cross-process exclusive lock for `target`
/// under `<data_dir>/locks/.{filename}.{sha256(lower(abs_path))[:16]}.lock`,
/// after verifying `target` and its ancestors against symlinks / junctions.
#[inline(never)]
pub fn acquire_external_config_lock(
    data_dir: &Path,
    target: &Path,
    timeout: Duration,
) -> CoreResult<ExclusiveFileLock> {
    guard_safe_config_path(target)?;
    let lock_path = external_lock_file_path(data_dir, target)?;
    acquire_lock_on_path(lock_path, timeout)
}

/// Acquire a fail-closed exclusive lock directly on `lock_path`.
#[inline(never)]
pub fn acquire_lock_on_path(
    lock_path: PathBuf,
    timeout: Duration,
) -> CoreResult<ExclusiveFileLock> {
    let key = PathBuf::from(normalize_scope_path_str(
        &absolute_lexical_path(&lock_path)?.to_string_lossy(),
    ));
    let deadline = Instant::now() + timeout;
    let thread_lock = acquire_owned_thread_lock(key, deadline, &lock_path)?;

    if let Some(parent) = lock_path.parent() {
        fs::create_dir_all(parent)?;
    }
    let file = crate::atomic_io_unix::open_lock_file(&lock_path)?;

    let mut proc_delay = Duration::from_millis(5);
    loop {
        match file.try_lock() {
            Ok(()) => {
                return Ok(ExclusiveFileLock {
                    lock_file: lock_path,
                    file: Some(file),
                    _thread_lock: thread_lock,
                });
            }
            Err(std::fs::TryLockError::WouldBlock) => {
                if Instant::now() >= deadline {
                    return Err(CoreError::LockTimeout(format!(
                        "timed out waiting for advisory lock {}",
                        lock_path.display()
                    )));
                }
                let rem = deadline.saturating_duration_since(Instant::now());
                std::thread::sleep(proc_delay.min(rem));
                proc_delay = (proc_delay * 3 / 2).min(Duration::from_millis(50));
            }
            Err(std::fs::TryLockError::Error(err)) => return Err(CoreError::Io(err)),
        }
    }
}

#[inline(never)]
fn with_external_config_lock_dyn(
    data_dir: &Path,
    target: &Path,
    timeout: Duration,
    f: &mut dyn FnMut(&Path) -> CoreResult<()>,
) -> CoreResult<()> {
    let lock = acquire_external_config_lock(data_dir, target, timeout)?;
    f(lock.lock_file())
}

/// Run `f` while holding both an in-process thread lock and cross-process file lock
/// for `target` under `<data_dir>/locks/.{filename}.{sha256(lower(abs_path))[:16]}.lock`.
pub fn with_external_config_lock<T, F>(
    data_dir: &Path,
    target: &Path,
    timeout: Duration,
    f: F,
) -> CoreResult<T>
where
    F: FnOnce(&Path) -> CoreResult<T>,
{
    let mut f_opt = Some(f);
    let mut out: Option<T> = None;
    with_external_config_lock_dyn(data_dir, target, timeout, &mut |lock_file| {
        let Some(cb) = f_opt.take() else {
            return Err(CoreError::Validation(
                "external config lock callback invoked more than once".to_string(),
            ));
        };
        out = Some(cb(lock_file)?);
        Ok(())
    })?;
    out.ok_or_else(|| {
        CoreError::Validation("external config lock callback did not produce output".to_string())
    })
}

/// Atomically replace `dst` with `src`, retrying transient Windows sharing violations.
#[inline(never)]
pub fn atomic_replace(src: &Path, dst: &Path, retries: usize) -> CoreResult<()> {
    let attempts = retries.max(1);
    for attempt in 0..attempts {
        match fs::rename(src, dst) {
            Ok(()) => return Ok(()),
            Err(err) => {
                let is_retryable = cfg!(windows)
                    && (err.kind() == std::io::ErrorKind::PermissionDenied
                        || matches!(err.raw_os_error(), Some(5 | 32 | 33 | 1224)));
                if !is_retryable || attempt + 1 >= attempts {
                    return Err(CoreError::Io(err));
                }
                std::thread::sleep(Duration::from_millis(20 * (attempt as u64 + 1)));
            }
        }
    }
    Ok(())
}

/// Write `data` to a sibling temp file, optionally `fsync`, and atomically replace `path`.
/// Refuses symlink / reparse point targets and ancestors.
#[inline(never)]
pub fn atomic_write_bytes(path: &Path, data: &[u8], fsync: bool) -> CoreResult<()> {
    guard_safe_config_path(path)?;
    let parent = path.parent().ok_or_else(|| {
        CoreError::Validation(crate::error::join2(
            "path has no parent: ",
            &path.display().to_string(),
        ))
    })?;
    fs::create_dir_all(parent)?;

    let file_name = path
        .file_name()
        .map(|s| s.to_string_lossy().to_string())
        .unwrap_or_else(|| "file".to_string());
    let token = uuid::Uuid::new_v4().simple().to_string();
    let temp_path = parent.join({
        let mut s = String::with_capacity(file_name.len() + token.len() + 6);
        s.push('.');
        s.push_str(&file_name);
        s.push('.');
        s.push_str(&token);
        s.push_str(".tmp");
        s
    });

    let write_res = (|| -> CoreResult<()> {
        let mut handle = crate::atomic_io_unix::open_temp_file(&temp_path)?;
        handle.write_all(data)?;
        handle.flush()?;
        if fsync {
            handle.sync_all()?;
        }
        drop(handle);
        atomic_replace(&temp_path, path, 6)?;
        crate::atomic_io_unix::enforce_secret_mode(path)?;
        Ok(())
    })();

    if write_res.is_err() {
        let _ = fs::remove_file(&temp_path);
    }
    write_res
}

/// Atomically write UTF-8 text.
pub fn atomic_write_text(path: &Path, text: &str, fsync: bool) -> CoreResult<()> {
    atomic_write_bytes(path, text.as_bytes(), fsync)
}

/// Atomically write pretty-printed UTF-8 JSON with a trailing newline.
pub fn atomic_write_json<T: serde::Serialize>(
    path: &Path,
    value: &T,
    fsync: bool,
) -> CoreResult<()> {
    let mut payload = serde_json::to_string_pretty(value)?;
    payload.push('\n');
    atomic_write_bytes(path, payload.as_bytes(), fsync)
}

/// Number of rotating `.bak.<ts>` backup files retained per config target.
pub const BACKUP_KEEP_COUNT: usize = 5;

/// Upper bound (16 MiB) for reading external CLI configuration files to guard
/// against unexpectedly huge files causing memory spikes.
pub const MAX_CONFIG_FILE_BYTES: u64 = 16 * 1024 * 1024;

/// Read a file safely with a hard byte-size limit (`max_bytes`).
#[inline(never)]
pub fn read_file_bounded(path: &Path, max_bytes: u64) -> CoreResult<Vec<u8>> {
    let meta = fs::metadata(path)?;
    if meta.len() > max_bytes {
        return Err(CoreError::Validation(format!(
            "file {} exceeds maximum allowed size of {} bytes",
            path.display(),
            max_bytes
        )));
    }
    let file = File::open(path)?;
    let mut buf = Vec::with_capacity((meta.len() as usize).min(64 * 1024));
    file.take(max_bytes.saturating_add(1))
        .read_to_end(&mut buf)?;
    if (buf.len() as u64) > max_bytes {
        return Err(CoreError::Validation(format!(
            "file {} exceeds maximum allowed size of {} bytes",
            path.display(),
            max_bytes
        )));
    }
    Ok(buf)
}

fn backup_sort_key(base_name: &str, candidate: &Path) -> Option<(u64, u64)> {
    let name = candidate.file_name()?.to_str()?;
    let prefix = crate::error::join2(base_name, ".bak.");
    let rest = name.strip_prefix(&prefix)?;
    if let Some((ts_part, seq_part)) = rest.split_once('.') {
        let ts = ts_part.parse::<u64>().ok()?;
        let seq = seq_part.parse::<u64>().ok()?;
        Some((ts, seq))
    } else {
        let ts = rest.parse::<u64>().ok()?;
        Some((ts, 0))
    }
}

#[inline(never)]
fn prune_old_backups(path: &Path, keep_count: usize) {
    let Some(parent) = path.parent() else {
        return;
    };
    let Some(base_name) = path.file_name().and_then(|s| s.to_str()) else {
        return;
    };
    let Ok(entries) = fs::read_dir(parent) else {
        return;
    };
    let mut owned: Vec<((u64, u64), PathBuf)> = Vec::new();
    for entry in entries.flatten() {
        let candidate = entry.path();
        if let Some(key) = backup_sort_key(base_name, &candidate) {
            owned.push((key, candidate));
        }
    }
    crate::small_sort::sort_by_key(&mut owned, |a| std::cmp::Reverse(a.0));
    for (_, stale) in owned.into_iter().skip(keep_count) {
        let _ = fs::remove_file(stale);
    }
}

/// Copy `path` aside to `<name>.bak.<ts>[.<seq>]` and prune backups beyond `keep_count`.
/// Matches Python `core/atomic_io.py::backup_file`.
#[inline(never)]
pub fn backup_file(
    path: &Path,
    now_secs: f64,
    content: Option<&[u8]>,
    keep_count: usize,
) -> CoreResult<Option<PathBuf>> {
    guard_safe_config_path(path)?;
    let owned_payload: Vec<u8>;
    let payload: &[u8] = match content {
        Some(bytes) => bytes,
        None => {
            if !path.exists() {
                return Ok(None);
            }
            owned_payload = read_file_bounded(path, MAX_CONFIG_FILE_BYTES)?;
            &owned_payload
        }
    };
    let base_name = path.file_name().and_then(|s| s.to_str()).ok_or_else(|| {
        CoreError::Validation(crate::error::join2(
            "invalid filename: ",
            &path.display().to_string(),
        ))
    })?;
    let parent = path.parent().ok_or_else(|| {
        CoreError::Validation(crate::error::join2(
            "path has no parent: ",
            &path.display().to_string(),
        ))
    })?;
    let ts = if now_secs.is_finite() && now_secs >= 0.0 {
        now_secs.trunc() as u64
    } else {
        0
    };
    let mut bak_name = crate::error::join2(base_name, ".bak.");
    crate::error::push_u64(&mut bak_name, ts);
    let mut target = parent.join(&bak_name);
    if target.exists() {
        let frac = if now_secs.is_finite() && now_secs >= 0.0 {
            ((now_secs.fract()) * 1000.0) as u64
        } else {
            0
        };
        let mut seq = frac.max(1);
        loop {
            let mut cand_name = bak_name.clone();
            cand_name.push('.');
            crate::error::push_u64(&mut cand_name, seq);
            let candidate = parent.join(cand_name);
            if !candidate.exists() {
                target = candidate;
                break;
            }
            seq = seq.saturating_add(1);
        }
    }
    atomic_write_bytes(&target, payload, true)?;
    crate::atomic_io_unix::enforce_secret_mode(&target)?;
    prune_old_backups(path, keep_count);
    Ok(Some(target))
}

#[inline(never)]
fn absolute_lexical_path(path: &Path) -> CoreResult<PathBuf> {
    let abs = if path.is_absolute() {
        path.to_path_buf()
    } else {
        std::env::current_dir()?.join(path)
    };
    let mut out = PathBuf::new();
    for comp in abs.components() {
        match comp {
            Component::CurDir => {}
            Component::ParentDir => {
                out.pop();
            }
            other => out.push(other.as_os_str()),
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use std::sync::atomic::{AtomicUsize, Ordering};

    use super::*;

    #[test]
    fn atomic_write_and_external_lock_filename() -> CoreResult<()> {
        let tmp = std::env::temp_dir().join(format!(
            "tpm-atomic-io-test-{}",
            uuid::Uuid::new_v4().simple()
        ));
        fs::create_dir_all(&tmp)?;
        let target = tmp.join(".claude.json");

        with_external_config_lock(&tmp, &target, Duration::from_secs(2), |lock_path| {
            let name = lock_path
                .file_name()
                .map(|s| s.to_string_lossy().to_string())
                .unwrap_or_default();
            assert!(name.starts_with(".claude.json."));
            assert!(name.ends_with(".lock"));
            atomic_write_text(&target, "{\"ok\":true}\n", true)?;
            Ok(())
        })?;

        let content = fs::read_to_string(&target)?;
        assert_eq!(content, "{\"ok\":true}\n");
        let _ = fs::remove_dir_all(&tmp);
        Ok(())
    }

    #[test]
    fn exclusive_file_lock_enforces_in_process_thread_mutual_exclusion() -> CoreResult<()> {
        let tmp =
            std::env::temp_dir().join(format!("tpm-lock-mt-{}", uuid::Uuid::new_v4().simple()));
        fs::create_dir_all(&tmp)?;
        let target = tmp.join("settings.json");

        // While main thread holds ExclusiveFileLock, sibling thread with short timeout must time out.
        let held = acquire_external_config_lock(&tmp, &target, Duration::from_secs(2))?;
        let tmp_clone = tmp.clone();
        let target_clone = target.clone();
        let contender = std::thread::spawn(move || {
            acquire_external_config_lock(&tmp_clone, &target_clone, Duration::from_millis(40))
        });
        let contender_res = contender
            .join()
            .map_err(|_| CoreError::Validation("thread panicked".to_string()))?;
        assert!(matches!(contender_res, Err(CoreError::LockTimeout(_))));
        drop(held);

        // Concurrent threads serialize cleanly with max 1 active holder.
        let active = Arc::new(AtomicUsize::new(0));
        let max_active = Arc::new(AtomicUsize::new(0));
        let mut handles = Vec::new();
        for _ in 0..4 {
            let d = tmp.clone();
            let t = target.clone();
            let a = Arc::clone(&active);
            let m = Arc::clone(&max_active);
            handles.push(std::thread::spawn(move || -> CoreResult<()> {
                let _guard = acquire_external_config_lock(&d, &t, Duration::from_secs(5))?;
                let cur = a.fetch_add(1, Ordering::SeqCst) + 1;
                m.fetch_max(cur, Ordering::SeqCst);
                std::thread::sleep(Duration::from_millis(15));
                a.fetch_sub(1, Ordering::SeqCst);
                Ok(())
            }));
        }
        for h in handles {
            let res = h
                .join()
                .map_err(|_| CoreError::Validation("worker thread panicked".to_string()))?;
            res?;
        }
        assert_eq!(max_active.load(Ordering::SeqCst), 1);

        let _ = fs::remove_dir_all(&tmp);
        Ok(())
    }
}
