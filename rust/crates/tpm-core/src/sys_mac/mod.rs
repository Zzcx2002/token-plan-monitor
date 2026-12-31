//! Isolated macOS native FFI boundary (Security.framework, libproc, sysctl, flock).
//! Every `unsafe` block carries an explicit `// SAFETY:` justification.

#[cfg(target_os = "macos")]
pub mod app_version;
#[cfg(target_os = "macos")]
pub mod cli_exec;
#[cfg(target_os = "macos")]
pub mod http_mac;
#[cfg(target_os = "macos")]
pub mod instance_posix;
#[cfg(target_os = "macos")]
pub mod keychain;
#[cfg(target_os = "macos")]
pub mod process_mac;
#[cfg(target_os = "macos")]
pub mod tcp_ports;

#[cfg(all(test, target_os = "macos"))]
mod tests {
    use std::fs;
    use std::os::unix::fs::symlink;
    use std::path::{Path, PathBuf};

    use crate::atomic_io::{guard_safe_config_path, is_unsafe_path};
    use crate::error::{CoreError, CoreResult};

    struct TempRoot(PathBuf);

    impl Drop for TempRoot {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    fn temp_root(label: &str) -> CoreResult<TempRoot> {
        let root = PathBuf::from("/tmp").join(format!(
            "tpm-m0-sysmac-{label}-{}",
            uuid::Uuid::new_v4().simple()
        ));
        fs::create_dir_all(&root)?;
        Ok(TempRoot(root))
    }

    #[test]
    fn system_root_symlinks_var_tmp_etc_are_allowed() -> CoreResult<()> {
        for root in [Path::new("/var"), Path::new("/tmp"), Path::new("/etc")] {
            assert!(!is_unsafe_path(root), "{} must be allowed", root.display());
        }
        assert!(guard_safe_config_path(Path::new("/var/tmp/tpm-m0-nonexistent")).is_ok());
        assert!(guard_safe_config_path(Path::new("/tmp/tpm-m0-nonexistent")).is_ok());
        Ok(())
    }

    #[test]
    fn user_leaf_and_intermediate_directory_symlinks_are_rejected() -> CoreResult<()> {
        let root = temp_root("leaf-intermediate")?;
        let real_dir = root.0.join("real");
        fs::create_dir_all(&real_dir)?;
        let real_file = real_dir.join("config.json");
        fs::write(&real_file, b"{}")?;

        let leaf_link = root.0.join("leaf.json");
        symlink(&real_file, &leaf_link)?;
        assert!(is_unsafe_path(&leaf_link));
        assert!(matches!(
            guard_safe_config_path(&leaf_link),
            Err(CoreError::UnsafePath(_))
        ));

        let dir_link = root.0.join("dir-link");
        symlink(&real_dir, &dir_link)?;
        let nested = dir_link.join("config.json");
        assert!(is_unsafe_path(&dir_link));
        assert!(matches!(
            guard_safe_config_path(&nested),
            Err(CoreError::UnsafePath(_))
        ));
        Ok(())
    }

    #[test]
    fn user_symlink_to_regular_file_used_as_parent_is_rejected() -> CoreResult<()> {
        let root = temp_root("file-parent-link")?;
        let real_file = root.0.join("regular.bin");
        fs::write(&real_file, b"not a directory")?;
        let file_link = root.0.join("link-to-file");
        symlink(&real_file, &file_link)?;
        let child = file_link.join("config.json");
        assert!(is_unsafe_path(&file_link));
        assert!(matches!(
            guard_safe_config_path(&child),
            Err(CoreError::UnsafePath(_))
        ));
        Ok(())
    }

    #[test]
    fn plain_regular_file_parent_enotdir_is_not_flagged() -> CoreResult<()> {
        let root = temp_root("enotdir")?;
        let blocker = root.0.join("plain-file");
        fs::write(&blocker, b"blocker")?;
        let child = blocker.join("config.json");
        assert!(!is_unsafe_path(&child));
        assert!(guard_safe_config_path(&child).is_ok());
        Ok(())
    }
}
