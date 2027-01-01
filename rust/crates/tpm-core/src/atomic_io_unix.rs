#![forbid(unsafe_code)]

//! POSIX `0o600` secret-file creation and permission verification helpers (`D4-P0-05`).
//! Under Windows/non-Unix targets these helpers compile to zero-overhead no-ops so
//! existing Windows behavior stays unchanged.

use std::fs::{File, OpenOptions};
use std::path::Path;

use crate::error::CoreResult;

/// Open a brand-new sibling temporary file with mode `0o600` on Unix before any bytes are written.
#[cfg(unix)]
pub(crate) fn open_temp_file(path: &Path) -> std::io::Result<File> {
    use std::fs::Permissions;
    use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};

    let file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(path)?;
    file.set_permissions(Permissions::from_mode(0o600))?;
    Ok(file)
}

/// Open a brand-new sibling temporary file with default platform semantics on non-Unix targets.
#[cfg(not(unix))]
pub(crate) fn open_temp_file(path: &Path) -> std::io::Result<File> {
    OpenOptions::new().write(true).create_new(true).open(path)
}

/// Open or create an advisory lock file with mode `0o600` on Unix.
#[cfg(unix)]
pub(crate) fn open_lock_file(path: &Path) -> std::io::Result<File> {
    use std::fs::Permissions;
    use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};

    let file = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .mode(0o600)
        .open(path)?;
    file.set_permissions(Permissions::from_mode(0o600))?;
    Ok(file)
}

/// Open or create an advisory lock file with default platform semantics on non-Unix targets.
#[cfg(not(unix))]
pub(crate) fn open_lock_file(path: &Path) -> std::io::Result<File> {
    OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .open(path)
}

/// Enforce mode `0o600` on written secret configs and backups on Unix; no-op on non-Unix targets.
#[cfg(unix)]
pub(crate) fn enforce_secret_mode(path: &Path) -> CoreResult<()> {
    use std::fs::{self, Permissions};
    use std::os::unix::fs::PermissionsExt;

    let meta = fs::symlink_metadata(path)?;
    if meta.file_type().is_symlink() {
        return Ok(());
    }
    if (meta.permissions().mode() & 0o777) != 0o600 {
        fs::set_permissions(path, Permissions::from_mode(0o600))?;
    }
    Ok(())
}

/// Enforce mode `0o600` on Unix; no-op on non-Unix targets.
#[cfg(not(unix))]
pub(crate) fn enforce_secret_mode(_path: &Path) -> CoreResult<()> {
    Ok(())
}

#[cfg(all(test, unix))]
mod tests {
    use std::fs::{self, Permissions};
    use std::os::unix::fs::PermissionsExt;

    use crate::atomic_io::{atomic_write_bytes, backup_file};
    use crate::error::CoreResult;

    #[test]
    fn atomic_write_and_backup_enforce_0600_mode() -> CoreResult<()> {
        let dir =
            std::env::temp_dir().join(format!("tpm-atomic-0600-{}", uuid::Uuid::new_v4().simple()));
        fs::create_dir_all(&dir)?;
        let target = dir.join("secret.json");

        // Fresh write must land as 0o600.
        atomic_write_bytes(&target, b"{\"k\":\"v1\"}\n", true)?;
        assert_eq!(fs::metadata(&target)?.permissions().mode() & 0o777, 0o600);

        // Replacing a world-readable file must restore 0o600.
        fs::set_permissions(&target, Permissions::from_mode(0o644))?;
        atomic_write_bytes(&target, b"{\"k\":\"v2\"}\n", true)?;
        assert_eq!(fs::metadata(&target)?.permissions().mode() & 0o777, 0o600);

        // Backup file must also have 0o600.
        let bak = backup_file(&target, 1_700_000_001.0, None, 5)?
            .ok_or_else(|| crate::error::CoreError::Validation("expected backup".into()))?;
        assert_eq!(fs::metadata(&bak)?.permissions().mode() & 0o777, 0o600);

        let _ = fs::remove_dir_all(&dir);
        Ok(())
    }

    #[test]
    fn hook_lock_file_enforces_0600_mode() -> CoreResult<()> {
        let dir = std::env::temp_dir().join(format!(
            "tpm-hook-lock-0600-{}",
            uuid::Uuid::new_v4().simple()
        ));
        fs::create_dir_all(&dir)?;
        let target = dir.join("hook-target.json");
        let lock = crate::atomic_io::acquire_external_config_lock(
            &dir,
            &target,
            std::time::Duration::from_secs(2),
        )?;
        let lock_path = lock.lock_file().to_path_buf();
        assert_eq!(
            fs::metadata(&lock_path)?.permissions().mode() & 0o777,
            0o600
        );
        drop(lock);

        fs::set_permissions(&lock_path, Permissions::from_mode(0o644))?;
        let lock2 = crate::atomic_io::acquire_external_config_lock(
            &dir,
            &target,
            std::time::Duration::from_secs(2),
        )?;
        assert_eq!(
            fs::metadata(lock2.lock_file())?.permissions().mode() & 0o777,
            0o600
        );
        drop(lock2);

        crate::hook::write_hook_state_file(
            &dir,
            "claude_code",
            "running",
            "s1",
            "ok",
            None,
            "hook",
            false,
            None,
            None,
            "",
        )?;
        let locks_dir = dir.join("locks");
        let mut found_hook_lock = false;
        for entry in fs::read_dir(&locks_dir)? {
            let p = entry?.path();
            if p.file_name()
                .and_then(|n| n.to_str())
                .is_some_and(|n| n.starts_with(".hook-") && n.ends_with(".lock"))
            {
                assert_eq!(fs::metadata(&p)?.permissions().mode() & 0o777, 0o600);
                found_hook_lock = true;
            }
        }
        assert!(found_hook_lock, "expected .hook-*.lock file");

        let _ = fs::remove_dir_all(&dir);
        Ok(())
    }
}
