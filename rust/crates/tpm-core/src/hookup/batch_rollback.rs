#![forbid(unsafe_code)]

//! Secret-free `BatchRollbackJournal`, pre-write snapshot capture, reverse
//! atomic rollback on partial failure, and full-batch journal undo (including Claude Code).

use std::fs;
use std::path::{Path, PathBuf};
use std::time::Duration;

use crate::atomic_io::{
    acquire_external_config_lock, atomic_write_bytes, guard_safe_config_path, read_file_bounded,
    with_external_config_lock, MAX_CONFIG_FILE_BYTES,
};
use crate::error::{CoreError, CoreResult};
use crate::hookup::matrix::PlanScopeKind;
use crate::providers::signing::sha256_hex;

pub(crate) const BATCH_LOCK_NAME: &str = ".hookup_batch_txn";

/// Secret-free journal entry describing one file modified or created by a batch apply.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BatchRollbackEntry {
    pub cli_target: String,
    pub file_path: PathBuf,
    pub lock_path: PathBuf,
    pub backup_path: Option<PathBuf>,
    pub existed_before: bool,
    pub pre_write_digest: String,
    pub post_write_digest: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct BatchRollbackJournal {
    pub plan_scope: PlanScopeKind,
    pub applied_at_secs: f64,
    pub entries: Vec<BatchRollbackEntry>,
}

impl BatchRollbackJournal {
    pub fn total_files(&self) -> usize {
        self.entries.len()
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BatchRollbackReport {
    pub succeeded: bool,
    pub restored_files: Vec<PathBuf>,
    pub removed_files: Vec<PathBuf>,
    pub errors: Vec<String>,
}

pub(crate) struct CapturedPreState {
    pub path: PathBuf,
    pub lock_path: PathBuf,
    pub raw_before: Option<Vec<u8>>,
}

pub(crate) fn reverse_rollback_snapshots(
    data_dir: &Path,
    snaps: &[CapturedPreState],
) -> Vec<String> {
    let mut errors = Vec::new();
    for snap in snaps.iter().rev() {
        let res =
            with_external_config_lock(data_dir, &snap.lock_path, Duration::from_secs(10), |_| {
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

pub(crate) fn find_backup_for(backups: &[PathBuf], target_path: &Path) -> Option<PathBuf> {
    let base = target_path.file_name()?.to_str()?;
    let prefix = format!("{base}.bak.");
    backups
        .iter()
        .find(|p| {
            p.file_name()
                .and_then(|s| s.to_str())
                .is_some_and(|n| n.starts_with(&prefix))
        })
        .cloned()
}

fn verify_rollback_entry(entry: &BatchRollbackEntry) -> CoreResult<Option<Vec<u8>>> {
    guard_safe_config_path(&entry.file_path)?;
    if !entry.file_path.exists() {
        return Err(CoreError::Validation(format!(
            "{} 在批处理后已被删除或移动，已拒绝回滚覆盖",
            entry.file_path.display()
        )));
    }
    let cur_bytes = read_file_bounded(&entry.file_path, MAX_CONFIG_FILE_BYTES)?;
    if sha256_hex(&cur_bytes) != entry.post_write_digest {
        return Err(CoreError::Validation(format!(
            "{} 在批处理后已被其他程序修改，已拒绝回滚覆盖",
            entry.file_path.display()
        )));
    }
    if !entry.existed_before {
        return Ok(None);
    }
    let Some(ref bak) = entry.backup_path else {
        return Err(CoreError::Validation(format!(
            "缺少 {} 的备份路径，无法回滚",
            entry.file_path.display()
        )));
    };
    guard_safe_config_path(bak)?;
    let bak_bytes = read_file_bounded(bak, MAX_CONFIG_FILE_BYTES)?;
    if sha256_hex(&bak_bytes) != entry.pre_write_digest {
        return Err(CoreError::Validation(format!(
            "备份 {} 校验摘要不一致，已拒绝覆盖",
            bak.display()
        )));
    }
    Ok(Some(bak_bytes))
}

/// Undo an entire batch (including Claude Code) after read-only pre-flight digest checks across
/// every entry so an external edit on any file leaves zero files mutated.
#[inline(never)]
pub fn rollback_batch_journal(
    data_dir: &Path,
    journal: &BatchRollbackJournal,
) -> BatchRollbackReport {
    let _batch_lock = match acquire_external_config_lock(
        data_dir,
        &data_dir.join(BATCH_LOCK_NAME),
        Duration::from_secs(10),
    ) {
        Ok(guard) => guard,
        Err(err) => {
            return BatchRollbackReport {
                succeeded: false,
                restored_files: Vec::new(),
                removed_files: Vec::new(),
                errors: vec![err.to_user_zh()],
            };
        }
    };

    let mut preflight_errors = Vec::new();
    for entry in &journal.entries {
        let res =
            with_external_config_lock(data_dir, &entry.lock_path, Duration::from_secs(10), |_| {
                verify_rollback_entry(entry).map(|_| ())
            });
        if let Err(err) = res {
            preflight_errors.push(format!(
                "{}: {}",
                entry.file_path.display(),
                err.to_user_zh()
            ));
        }
    }
    if !preflight_errors.is_empty() {
        return BatchRollbackReport {
            succeeded: false,
            restored_files: Vec::new(),
            removed_files: Vec::new(),
            errors: preflight_errors,
        };
    }

    let mut restored_files = Vec::new();
    let mut removed_files = Vec::new();
    let mut errors = Vec::new();

    for entry in journal.entries.iter().rev() {
        let res =
            with_external_config_lock(data_dir, &entry.lock_path, Duration::from_secs(10), |_| {
                match verify_rollback_entry(entry)? {
                    None => match fs::remove_file(&entry.file_path) {
                        Ok(()) => Ok(false),
                        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(false),
                        Err(e) => Err(CoreError::Io(e)),
                    },
                    Some(bak_bytes) => {
                        atomic_write_bytes(&entry.file_path, &bak_bytes, true)?;
                        Ok(true)
                    }
                }
            });
        match res {
            Ok(true) => restored_files.push(entry.file_path.clone()),
            Ok(false) => removed_files.push(entry.file_path.clone()),
            Err(err) => errors.push(format!(
                "{}: {}",
                entry.file_path.display(),
                err.to_user_zh()
            )),
        }
    }

    BatchRollbackReport {
        succeeded: errors.is_empty(),
        restored_files,
        removed_files,
        errors,
    }
}
