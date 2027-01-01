#![forbid(unsafe_code)]

//! Reverse rollback and digest-verified journal undo helpers for `hook::install`.

use std::fs;
use std::path::{Path, PathBuf};
use std::time::Duration;

use crate::atomic_io::{
    atomic_write_bytes, backup_file, guard_safe_config_path, read_file_bounded,
    with_external_config_lock, BACKUP_KEEP_COUNT, MAX_CONFIG_FILE_BYTES,
};
use crate::error::{CoreError, CoreResult};
use crate::hook::install::{
    hook_now_secs, merge_hook_remove_for_target, read_settings_jsonc_bytes, HookInstallReport,
    HookInstallTarget, HookRollbackEntry, CLOSED_SOURCE_IDE_AGENTS,
};
use crate::hookup::probe::HookupEnv;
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

pub(crate) fn uninstall_l1_hooks_atomic_with_writer<F>(
    data_dir: &Path,
    home: &Path,
    env: &HookupEnv,
    agent_ids: &[String],
    mut write_fn: F,
) -> HookInstallReport
where
    F: FnMut(&Path, &[u8]) -> CoreResult<()>,
{
    if agent_ids.is_empty() {
        return HookInstallReport {
            succeeded: true,
            installed_agents: Vec::new(),
            failed_agent: None,
            error_zh: None,
            rolled_back: false,
            rollback_errors: Vec::new(),
            journal: Vec::new(),
        };
    }
    let mut plan: Vec<(HookInstallTarget, PathBuf)> = Vec::with_capacity(agent_ids.len());
    for raw_id in agent_ids {
        let id = raw_id.trim();
        if CLOSED_SOURCE_IDE_AGENTS.contains(&id) {
            return HookInstallReport::fail_preflight(
                Some(id),
                format!("按安全约束，禁止自动修改闭源应用配置：{id}"),
            );
        }
        let Some(target) = HookInstallTarget::from_agent_id(id) else {
            return HookInstallReport::fail_preflight(
                Some(id),
                format!("该 Agent 不支持自动卸载 L1 Hook：{id}"),
            );
        };
        let path = target.resolve_path(home, env);
        if let Err(err) = guard_safe_config_path(&path) {
            return HookInstallReport::fail_preflight(
                Some(target.agent_id()),
                format!("不安全的配置路径：{}", err.to_user_zh()),
            );
        }
        plan.push((target, path));
    }
    let mut snaps: Vec<CapturedHookPreState> = Vec::with_capacity(plan.len());
    let mut removed_agents: Vec<String> = Vec::with_capacity(plan.len());
    let now_ts = hook_now_secs();
    for (target, path) in plan {
        let step_res: CoreResult<Option<CapturedHookPreState>> =
            with_external_config_lock(data_dir, &path, Duration::from_secs(10), |_| {
                guard_safe_config_path(&path)?;
                if !path.is_file() {
                    return Ok(None);
                }
                let (mut doc, raw_opt) = read_settings_jsonc_bytes(&path)?;
                let removed = merge_hook_remove_for_target(target, &mut doc);
                if removed == 0 {
                    return Ok(None);
                }
                let _ = match raw_opt.as_deref() {
                    Some(raw) => backup_file(&path, now_ts, Some(raw), BACKUP_KEEP_COUNT)?,
                    None => None,
                };
                let mut bytes = serde_json::to_vec_pretty(&serde_json::Value::Object(doc))
                    .map_err(CoreError::Json)?;
                bytes.push(b'\n');
                write_fn(&path, &bytes)?;
                Ok(Some(CapturedHookPreState {
                    path: path.clone(),
                    raw_before: raw_opt,
                }))
            });
        match step_res {
            Ok(Some(snap)) => {
                snaps.push(snap);
                removed_agents.push(target.agent_id().to_string());
            }
            Ok(None) => {
                removed_agents.push(target.agent_id().to_string());
            }
            Err(err) => {
                let rollback_errors = reverse_rollback_hook_states(data_dir, &snaps);
                let rolled_back = rollback_errors.is_empty();
                return HookInstallReport {
                    succeeded: false,
                    installed_agents: Vec::new(),
                    failed_agent: Some(target.agent_id().to_string()),
                    error_zh: Some(format!("卸载 Hook 失败：{}", err.to_user_zh())),
                    rolled_back,
                    rollback_errors,
                    journal: Vec::new(),
                };
            }
        }
    }
    HookInstallReport {
        succeeded: true,
        installed_agents: removed_agents,
        failed_agent: None,
        error_zh: None,
        rolled_back: false,
        rollback_errors: Vec::new(),
        journal: Vec::new(),
    }
}

/// Atomically uninstall L1 hooks for supported open CLIs with reverse rollback on error.
pub fn uninstall_l1_hooks_atomic(
    data_dir: &Path,
    home: &Path,
    env: &HookupEnv,
    agent_ids: &[String],
) -> HookInstallReport {
    uninstall_l1_hooks_atomic_with_writer(data_dir, home, env, agent_ids, |path, bytes| {
        atomic_write_bytes(path, bytes, true)
    })
}
