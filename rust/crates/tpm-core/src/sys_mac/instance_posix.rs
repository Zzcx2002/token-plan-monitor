//! POSIX single-instance lock: atomic `flock(LOCK_EX | LOCK_NB)` on
//! `<data_dir>/locks/instance-<scope_hash>.lock`, held until `Drop`.

use std::fs::{self, File, OpenOptions};
use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
use std::os::unix::io::AsRawFd;
use std::path::{Path, PathBuf};

use crate::error::{CoreError, CoreResult};
use crate::paths::scope_hash;

const LOCK_EX: i32 = 2;
const LOCK_NB: i32 = 4;
const LOCK_UN: i32 = 8;

extern "C" {
    fn flock(fd: i32, operation: i32) -> i32;
}

/// Held POSIX advisory lock for one data directory.
pub struct PosixInstanceLock {
    file: File,
    path: PathBuf,
}

impl PosixInstanceLock {
    /// Compute `<data_dir>/locks/instance-<scope_hash>.lock`.
    pub fn lock_path(data_dir: &Path) -> CoreResult<PathBuf> {
        let hash = scope_hash(data_dir)?;
        Ok(data_dir.join("locks").join(format!("instance-{hash}.lock")))
    }

    /// Try to acquire the exclusive non-blocking lock. Returns `Ok(None)` when another
    /// process holds it; all other OS errors fail closed.
    pub fn try_acquire(data_dir: &Path) -> CoreResult<Option<Self>> {
        let path = Self::lock_path(data_dir)?;
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent)?;
        }
        let file = OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .mode(0o600)
            .open(&path)?;
        file.set_permissions(fs::Permissions::from_mode(0o600))?;
        let fd = file.as_raw_fd();
        // SAFETY: `fd` is a valid open file descriptor owned by `file`; flock does not retain
        // ownership past the call and is released automatically when the descriptor closes.
        let rc = unsafe { flock(fd, LOCK_EX | LOCK_NB) };
        if rc == 0 {
            return Ok(Some(Self { file, path }));
        }
        let err = std::io::Error::last_os_error();
        if err.kind() == std::io::ErrorKind::WouldBlock || err.raw_os_error() == Some(35) {
            return Ok(None);
        }
        Err(CoreError::Instance(format!(
            "flock failed for {}: {err}",
            path.display()
        )))
    }

    pub fn path(&self) -> &Path {
        &self.path
    }
}

impl Drop for PosixInstanceLock {
    fn drop(&mut self) {
        let fd = self.file.as_raw_fd();
        if fd >= 0 {
            // SAFETY: `fd` is still open (the `File` field drops after this Drop body) and
            // `LOCK_UN` releases the advisory lock held on it.
            unsafe {
                flock(fd, LOCK_UN);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn exclusive_lock_blocks_second_instance_until_drop() -> CoreResult<()> {
        let dir = std::env::temp_dir().join(format!(
            "tpm-posix-instance-{}",
            uuid::Uuid::new_v4().simple()
        ));
        fs::create_dir_all(&dir)?;
        let expected_hash = scope_hash(&dir)?;
        let expected_suffix = format!("instance-{expected_hash}.lock");
        assert!(PosixInstanceLock::lock_path(&dir)?
            .to_string_lossy()
            .ends_with(&expected_suffix));

        let first = PosixInstanceLock::try_acquire(&dir)?
            .ok_or_else(|| CoreError::Instance("expected first lock acquisition".to_string()))?;
        assert!(first.path().exists());
        assert_eq!(
            fs::metadata(first.path())?.permissions().mode() & 0o777,
            0o600
        );
        assert!(PosixInstanceLock::try_acquire(&dir)?.is_none());
        drop(first);
        let second = PosixInstanceLock::try_acquire(&dir)?
            .ok_or_else(|| CoreError::Instance("expected lock after release".to_string()))?;
        drop(second);
        let _ = fs::remove_dir_all(&dir);
        Ok(())
    }
}
