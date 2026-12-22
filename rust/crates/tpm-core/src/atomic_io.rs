#![forbid(unsafe_code)]

use std::collections::HashMap;
use std::fs::{self, File, OpenOptions};
use std::io::Write;
use std::path::{Component, Path, PathBuf};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, Instant};

use crate::error::{CoreError, CoreResult};
use crate::paths::{normalize_scope_path_str, sha256_prefix16};

fn thread_lock_registry() -> &'static Mutex<HashMap<PathBuf, Arc<Mutex<()>>>> {
    static REGISTRY: OnceLock<Mutex<HashMap<PathBuf, Arc<Mutex<()>>>>> = OnceLock::new();
    REGISTRY.get_or_init(|| Mutex::new(HashMap::new()))
}

/// Return `true` when `path` is a symlink, Windows NTFS junction/mount point,
/// or cannot be inspected safely (mirrors Python `core/agent_log_common.py::is_unsafe_path`).
pub fn is_unsafe_path(path: &Path) -> bool {
    let meta = match fs::symlink_metadata(path) {
        Ok(m) => m,
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => return false,
        Err(_) => return true,
    };
    if meta.file_type().is_symlink() {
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

/// Reject symlinks, Windows junctions, or uninspectable ancestors on `path`.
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

/// Compute the external config lock file path compatible with Python `core/atomic_io.py`:
/// `<data_dir>/locks/.{filename}.{sha256(lower(abs_path))[:16]}.lock`.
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

/// RAII exclusive advisory lock (cross-thread + cross-process via `File::try_lock`).
pub struct ExclusiveFileLock {
    lock_file: PathBuf,
    file: Option<File>,
    _thread_guard: Option<std::sync::MutexGuard<'static, ()>>,
    _thread_arc: Arc<Mutex<()>>,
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
        self._thread_guard = None;
    }
}

/// Acquire a fail-closed cross-thread and cross-process exclusive lock for `target`
/// under `<data_dir>/locks/.{filename}.{sha256(lower(abs_path))[:16]}.lock`,
/// after verifying `target` and its ancestors against symlinks / junctions.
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
pub fn acquire_lock_on_path(
    lock_path: PathBuf,
    timeout: Duration,
) -> CoreResult<ExclusiveFileLock> {
    let key = absolute_lexical_path(&lock_path)?;
    let arc = {
        let mut reg = thread_lock_registry()
            .lock()
            .map_err(|_| CoreError::LockTimeout("lock registry poisoned".to_string()))?;
        Arc::clone(reg.entry(key).or_insert_with(|| Arc::new(Mutex::new(()))))
    };

    let deadline = Instant::now() + timeout;
    let mut delay = Duration::from_millis(5);
    loop {
        match arc.try_lock() {
            Ok(_guard) => {
                // SAFETY-FREE design: store leak-free guard only after acquiring OS lock below.
                // Release temporary guard and re-acquire once we own the OS file lock? No: hold
                // thread lock while acquiring OS lock so sibling threads block cleanly.
                drop(_guard);
                break;
            }
            Err(std::sync::TryLockError::WouldBlock) => {
                if Instant::now() >= deadline {
                    return Err(CoreError::LockTimeout(format!(
                        "timed out waiting for thread lock {}",
                        lock_path.display()
                    )));
                }
                let rem = deadline.saturating_duration_since(Instant::now());
                std::thread::sleep(delay.min(rem));
                delay = (delay * 3 / 2).min(Duration::from_millis(50));
            }
            Err(std::sync::TryLockError::Poisoned(_)) => {
                return Err(CoreError::LockTimeout("thread lock poisoned".to_string()));
            }
        }
    }

    // Hold per-path thread lock via RAII helper scoped inside `with_external_config_lock`
    // or acquire OS file lock directly here.
    if let Some(parent) = lock_path.parent() {
        fs::create_dir_all(parent)?;
    }
    let file = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .open(&lock_path)?;

    let mut proc_delay = Duration::from_millis(5);
    loop {
        match file.try_lock() {
            Ok(()) => {
                return Ok(ExclusiveFileLock {
                    lock_file: lock_path,
                    file: Some(file),
                    _thread_guard: None,
                    _thread_arc: arc,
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

/// Run `f` while holding both an in-process thread mutex and cross-process file lock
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
    guard_safe_config_path(target)?;
    let lock_path = external_lock_file_path(data_dir, target)?;
    let key = absolute_lexical_path(&lock_path)?;
    let arc = {
        let mut reg = thread_lock_registry()
            .lock()
            .map_err(|_| CoreError::LockTimeout("lock registry poisoned".to_string()))?;
        Arc::clone(reg.entry(key).or_insert_with(|| Arc::new(Mutex::new(()))))
    };
    let deadline = Instant::now() + timeout;
    let mut delay = Duration::from_millis(5);
    let _thread_guard = loop {
        match arc.try_lock() {
            Ok(g) => break g,
            Err(std::sync::TryLockError::WouldBlock) => {
                if Instant::now() >= deadline {
                    return Err(CoreError::LockTimeout(format!(
                        "timed out waiting for thread lock {}",
                        lock_path.display()
                    )));
                }
                let rem = deadline.saturating_duration_since(Instant::now());
                std::thread::sleep(delay.min(rem));
                delay = (delay * 3 / 2).min(Duration::from_millis(50));
            }
            Err(std::sync::TryLockError::Poisoned(_)) => {
                return Err(CoreError::LockTimeout("thread lock poisoned".to_string()));
            }
        }
    };

    if let Some(parent) = lock_path.parent() {
        fs::create_dir_all(parent)?;
    }
    let file = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .open(&lock_path)?;

    let mut proc_delay = Duration::from_millis(5);
    loop {
        match file.try_lock() {
            Ok(()) => break,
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

    let result = f(&lock_path);
    let _ = file.unlock();
    result
}

/// Atomically replace `dst` with `src`, retrying transient Windows sharing violations.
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
pub fn atomic_write_bytes(path: &Path, data: &[u8], fsync: bool) -> CoreResult<()> {
    guard_safe_config_path(path)?;
    let parent = path
        .parent()
        .ok_or_else(|| CoreError::Validation(format!("path has no parent: {}", path.display())))?;
    fs::create_dir_all(parent)?;

    let file_name = path
        .file_name()
        .map(|s| s.to_string_lossy().to_string())
        .unwrap_or_else(|| "file".to_string());
    let token = uuid::Uuid::new_v4().simple().to_string();
    let temp_path = parent.join(format!(".{file_name}.{token}.tmp"));

    let write_res = (|| -> CoreResult<()> {
        let mut handle = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&temp_path)?;
        handle.write_all(data)?;
        handle.flush()?;
        if fsync {
            handle.sync_all()?;
        }
        drop(handle);
        atomic_replace(&temp_path, path, 6)?;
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
}
