#![forbid(unsafe_code)]

//! Reverse rollback and digest-verified journal undo helpers for `hook::install`.

use std::fs;
use std::path::{Path, PathBuf};
use std::time::Duration;

use crate::atomic_io::{
    atomic_write_bytes, guard_safe_config_path, read_file_bounded, with_external_config_lock,
    MAX_CONFIG_FILE_BYTES,
};
use crate::error::{CoreError, CoreResult};
use crate::hook::install::HookRollbackEntry;
use crate::providers::signing::sha256_hex;

pub(crate) struct CapturedHookPreState {
    pub(crate) path: PathBuf,
    pub(crate) raw_before: Option<Vec<u8>>,
}

pub(crate) fn reverse_rollback_hook_states(
    data_dir: &Path,
    snaps: &[CapturedHookPreState],
) -> Vec<String> {
    let mut errors = Vec::new();
    for snap in snaps.iter().rev() {
        let res = with_external_config_lock(data_dir, &snap.path, Duration::from_secs(10), |_| {
            guard_safe_config_path(&snap.path)?;
            match &snap.raw_before {
                None => match fs::remove_file(&snap.path) {
                    Ok(()) => Ok(()),
                    Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
                    Err(e) => Err(CoreError::Io(e)),
                },
                Some(bytes) => atomic_write_bytes(&snap.path, bytes, true),
            }
        });
        if let Err(err) = res {
            errors.push(format!("{}: {}", snap.path.display(), err.to_user_zh()));
        }
    }
    errors
}

fn verify_hook_rollback_entry(entry: &HookRollbackEntry) -> CoreResult<Option<Vec<u8>>> {
    guard_safe_config_path(&entry.file_path)?;
    if !entry.file_path.exists() {
        return Err(CoreError::Validation(format!(
            "{} 在安装后已被删除或移动，拒绝回滚覆盖",
            entry.file_path.display()
        )));
    }
    let cur = read_file_bounded(&entry.file_path, MAX_CONFIG_FILE_BYTES)?;
    if sha256_hex(&cur) != entry.post_write_digest {
        return Err(CoreError::Validation(format!(
            "{} 在安装后已被其他程序修改，拒绝回滚覆盖",
            entry.file_path.display()
        )));
    }
    if !entry.existed_before {
        return Ok(None);
    }
    let Some(ref bak) = entry.backup_path else {
        return Err(CoreError::Validation(format!(
            "缺少 {} 的备份文件，无法回滚",
            entry.file_path.display()
        )));
    };
    guard_safe_config_path(bak)?;
    let bak_bytes = read_file_bounded(bak, MAX_CONFIG_FILE_BYTES)?;
    if sha256_hex(&bak_bytes) != entry.pre_write_digest {
        return Err(CoreError::Validation(format!(
            "备份 {} 摘要校验不一致，拒绝覆盖",
            bak.display()
        )));
    }
    Ok(Some(bak_bytes))
}

/// Undo an installed L1 Hook journal atomically after pre-flight digest verification.
pub fn rollback_hook_journal(
    data_dir: &Path,
    journal: &[HookRollbackEntry],
) -> Result<Vec<PathBuf>, Vec<String>> {
    let mut preflight_errs = Vec::new();
    for entry in journal {
        let res =
            with_external_config_lock(data_dir, &entry.file_path, Duration::from_secs(10), |_| {
                verify_hook_rollback_entry(entry).map(|_| ())
            });
        if let Err(err) = res {
            preflight_errs.push(format!(
                "{}: {}",
                entry.file_path.display(),
                err.to_user_zh()
            ));
        }
    }
    if !preflight_errs.is_empty() {
        return Err(preflight_errs);
    }
    let mut restored = Vec::new();
    let mut errs = Vec::new();
    for entry in journal.iter().rev() {
        let res =
            with_external_config_lock(data_dir, &entry.file_path, Duration::from_secs(10), |_| {
                match verify_hook_rollback_entry(entry)? {
                    None => match fs::remove_file(&entry.file_path) {
                        Ok(()) => Ok(()),
                        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
                        Err(e) => Err(CoreError::Io(e)),
                    },
                    Some(bak_bytes) => atomic_write_bytes(&entry.file_path, &bak_bytes, true),
                }
            });
        match res {
            Ok(()) => restored.push(entry.file_path.clone()),
            Err(err) => errs.push(format!(
                "{}: {}",
                entry.file_path.display(),
                err.to_user_zh()
            )),
        }
    }
    if errs.is_empty() {
        Ok(restored)
    } else {
        Err(errs)
    }
}
