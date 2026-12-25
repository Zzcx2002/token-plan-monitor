#![forbid(unsafe_code)]

//! Atomic 3-file filesystem read/backup/commit/reverse-rollback layer for OpenClaw.

use std::fs;
use std::path::{Path, PathBuf};
use std::time::Duration;

use serde_json::{Map, Value};

use crate::atomic_io::{
    atomic_write_bytes, backup_file, guard_safe_config_path, read_file_bounded,
    with_external_config_lock, BACKUP_KEEP_COUNT, MAX_CONFIG_FILE_BYTES,
};
use crate::error::{CoreError, CoreResult};
use crate::hookup::openclaw_cli::{
    plan_openclaw_patch, plan_openclaw_restore, OpenClawApplyRequest, OpenClawApplyResult,
    OpenClawPaths,
};
use crate::hookup::url_util::require_verified_base_url;
use crate::providers::signing::sha256_hex;

type JsonMap = Map<String, Value>;
type ReadJsonFileResult = (Option<JsonMap>, Vec<u8>, String);
type PendingWrite = (PathBuf, Option<Vec<u8>>, Vec<u8>);

fn read_json_file(path: &Path, label: &str) -> CoreResult<ReadJsonFileResult> {
    guard_safe_config_path(path)?;
    if !path.exists() {
        return Ok((None, Vec::new(), String::new()));
    }
    let raw = read_file_bounded(path, MAX_CONFIG_FILE_BYTES)?;
    let text = std::str::from_utf8(&raw).map_err(|e| {
        CoreError::Validation(format!(
            "OpenClaw {label} JSON 语法损坏或不可读，已拒绝写入：{e}"
        ))
    })?;
    let trimmed = text.strip_prefix('\u{feff}').unwrap_or(text);
    let val: Value = serde_json::from_str(trimmed).map_err(|e| {
        CoreError::Validation(format!(
            "OpenClaw {label} JSON 语法损坏或不可读，已拒绝写入：{e}"
        ))
    })?;
    let Value::Object(map) = val else {
        return Err(CoreError::Validation(format!(
            "OpenClaw {label} 顶层必须是 JSON 对象"
        )));
    };
    let digest = sha256_hex(&raw);
    Ok((Some(map), raw, digest))
}

fn encode_json(doc: &JsonMap) -> CoreResult<Vec<u8>> {
    let mut s = serde_json::to_string_pretty(&Value::Object(doc.clone()))?;
    s.push('\n');
    Ok(s.into_bytes())
}

fn commit_openclaw_writes(
    writes: &[PendingWrite],
    now_secs: f64,
    action_label: &str,
) -> CoreResult<Vec<PathBuf>> {
    for (tp, _, _) in writes {
        guard_safe_config_path(tp)?;
    }
    let mut backups = Vec::new();
    let mut written: Vec<(&PathBuf, Option<&Vec<u8>>)> = Vec::new();
    for (tp, old_raw, new_raw) in writes {
        let step = (|| -> CoreResult<()> {
            if let Some(old) = old_raw.as_ref().filter(|b| !b.is_empty()) {
                if let Some(bp) = backup_file(tp, now_secs, Some(old), BACKUP_KEEP_COUNT)? {
                    backups.push(bp);
                }
            }
            atomic_write_bytes(tp, new_raw, true)?;
            Ok(())
        })();
        if let Err(err) = step {
            let written_count = written.len();
            let mut rollback_failed: Vec<String> = Vec::new();
            for (prev_path, prev_raw) in written.into_iter().rev() {
                let rb_res: CoreResult<()> = match prev_raw {
                    None => match fs::remove_file(prev_path) {
                        Ok(()) => Ok(()),
                        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
                        Err(e) => Err(CoreError::Io(e)),
                    },
                    Some(bytes) => atomic_write_bytes(prev_path, bytes, true),
                };
                if let Err(rb_err) = rb_res {
                    let name = prev_path
                        .file_name()
                        .map(|s| s.to_string_lossy().to_string())
                        .unwrap_or_else(|| prev_path.display().to_string());
                    rollback_failed.push(format!("{name}({rb_err})"));
                }
            }
            let rb_msg = if written_count == 0 {
                "此前无已落盘文件".to_string()
            } else if !rollback_failed.is_empty() {
                format!(
                    "已尝试逆序回滚 {written_count} 个文件，以下文件回滚失败：{}",
                    rollback_failed.join(", ")
                )
            } else {
                format!("已逆序回滚此前写入的 {written_count} 个文件")
            };
            let bp_msg = if backups.is_empty() {
                String::new()
            } else {
                let joined = backups
                    .iter()
                    .map(|p| p.display().to_string())
                    .collect::<Vec<_>>()
                    .join(", ");
                format!("；备份文件：{joined}")
            };
            let target_name = tp
                .file_name()
                .map(|s| s.to_string_lossy().to_string())
                .unwrap_or_else(|| tp.display().to_string());
            return Err(CoreError::Validation(format!(
                "{action_label}失败（{target_name}）：{err}；{rb_msg}{bp_msg}"
            )));
        }
        written.push((tp, old_raw.as_ref()));
    }
    Ok(backups)
}

pub(crate) struct OpenClawExpectedVersions<'a> {
    pub config: Option<&'a str>,
    pub auth_profiles: Option<&'a str>,
    pub models: Option<&'a str>,
}

pub(crate) struct OpenClawFileSnapshot {
    pub path: PathBuf,
    pub raw_before: Option<Vec<u8>>,
    pub pre_digest: String,
    pub post_digest: String,
}

pub(crate) struct OpenClawCheckedApplyResult {
    pub result: OpenClawApplyResult,
    pub snapshots: Vec<OpenClawFileSnapshot>,
}

#[inline(never)]
pub(crate) fn apply_openclaw_config_checked(
    data_dir: &Path,
    paths: &OpenClawPaths,
    request: &OpenClawApplyRequest,
    now_secs: f64,
    expected: OpenClawExpectedVersions<'_>,
) -> CoreResult<OpenClawCheckedApplyResult> {
    require_verified_base_url(&request.base_url, request.base_url_verified, "OpenClaw")?;
    with_external_config_lock(
        data_dir,
        &paths.config_path,
        Duration::from_secs(10),
        |_| {
            let (cfg, cfg_raw, cfg_pre_digest) =
                read_json_file(&paths.config_path, "openclaw.json")?;
            if let Some(exp) = expected.config {
                if exp != cfg_pre_digest {
                    return Err(CoreError::Validation(
                        "OpenClaw 配置文件刚刚被其他程序修改，请重新确认后再写入".to_string(),
                    ));
                }
            }
            let (auth, auth_raw, auth_pre_digest) =
                read_json_file(&paths.auth_profiles_path, "auth-profiles.json")?;
            if let Some(exp) = expected.auth_profiles {
                if exp != auth_pre_digest {
                    return Err(CoreError::Validation(
                        "OpenClaw auth-profiles.json 刚刚被其他程序修改，请重新确认后再写入"
                            .to_string(),
                    ));
                }
            }
            let (models, models_raw, models_pre_digest) =
                read_json_file(&paths.models_path, "models.json")?;
            if let Some(exp) = expected.models {
                if exp != models_pre_digest {
                    return Err(CoreError::Validation(
                        "OpenClaw models.json 刚刚被其他程序修改，请重新确认后再写入".to_string(),
                    ));
                }
            }
            let empty = Map::new();
            let (next_cfg, next_auth, next_models) = plan_openclaw_patch(
                cfg.as_ref().unwrap_or(&empty),
                auth.as_ref(),
                models.as_ref(),
                request,
            )?;
            let cfg_bytes = encode_json(&next_cfg)?;
            let cfg_digest = sha256_hex(&cfg_bytes);
            let mut snapshots = Vec::with_capacity(3);
            snapshots.push(OpenClawFileSnapshot {
                path: paths.config_path.clone(),
                raw_before: cfg.as_ref().map(|_| cfg_raw.clone()),
                pre_digest: cfg_pre_digest,
                post_digest: cfg_digest.clone(),
            });
            let mut writes = vec![(
                paths.config_path.clone(),
                cfg.as_ref().map(|_| cfg_raw),
                cfg_bytes,
            )];
            if let Some(ref na) = next_auth {
                let na_bytes = encode_json(na)?;
                let na_post = sha256_hex(&na_bytes);
                snapshots.push(OpenClawFileSnapshot {
                    path: paths.auth_profiles_path.clone(),
                    raw_before: auth.as_ref().map(|_| auth_raw.clone()),
                    pre_digest: auth_pre_digest,
                    post_digest: na_post,
                });
                writes.push((
                    paths.auth_profiles_path.clone(),
                    auth.as_ref().map(|_| auth_raw),
                    na_bytes,
                ));
            }
            let models_synced = next_models.is_some();
            if let Some(ref nm) = next_models {
                let nm_bytes = encode_json(nm)?;
                let nm_post = sha256_hex(&nm_bytes);
                snapshots.push(OpenClawFileSnapshot {
                    path: paths.models_path.clone(),
                    raw_before: models.as_ref().map(|_| models_raw.clone()),
                    pre_digest: models_pre_digest,
                    post_digest: nm_post,
                });
                writes.push((
                    paths.models_path.clone(),
                    models.as_ref().map(|_| models_raw),
                    nm_bytes,
                ));
            }
            let backups = commit_openclaw_writes(&writes, now_secs, "写入 OpenClaw 配置文件")?;
            Ok(OpenClawCheckedApplyResult {
                result: OpenClawApplyResult {
                    paths: paths.clone(),
                    backup_paths: backups,
                    provider_id: request.provider_id.clone(),
                    model: request.model.clone(),
                    api: request.api.clone(),
                    auth_style: request.auth_style.clone(),
                    created: cfg.is_none(),
                    written_digest: cfg_digest,
                    models_json_synced: models_synced,
                    restored_default: false,
                },
                snapshots,
            })
        },
    )
}

#[inline(never)]
pub fn apply_openclaw_config(
    data_dir: &Path,
    paths: &OpenClawPaths,
    request: &OpenClawApplyRequest,
    now_secs: f64,
    expected_version: Option<&str>,
) -> CoreResult<OpenClawApplyResult> {
    require_verified_base_url(&request.base_url, request.base_url_verified, "OpenClaw")?;
    with_external_config_lock(
        data_dir,
        &paths.config_path,
        Duration::from_secs(10),
        |_| {
            let (cfg, cfg_raw, digest) = read_json_file(&paths.config_path, "openclaw.json")?;
            if let Some(expected) = expected_version {
                if expected != digest {
                    return Err(CoreError::Validation(
                        "OpenClaw 配置文件刚刚被其他程序修改，请重新确认后再写入".to_string(),
                    ));
                }
            }
            let (auth, auth_raw, _) =
                read_json_file(&paths.auth_profiles_path, "auth-profiles.json")?;
            let (models, models_raw, _) = read_json_file(&paths.models_path, "models.json")?;
            let empty = Map::new();
            let (next_cfg, next_auth, next_models) = plan_openclaw_patch(
                cfg.as_ref().unwrap_or(&empty),
                auth.as_ref(),
                models.as_ref(),
                request,
            )?;
            let cfg_bytes = encode_json(&next_cfg)?;
            let cfg_digest = sha256_hex(&cfg_bytes);
            let mut writes = vec![(
                paths.config_path.clone(),
                cfg.as_ref().map(|_| cfg_raw),
                cfg_bytes,
            )];
            if let Some(ref na) = next_auth {
                writes.push((
                    paths.auth_profiles_path.clone(),
                    auth.as_ref().map(|_| auth_raw),
                    encode_json(na)?,
                ));
            }
            let models_synced = next_models.is_some();
            if let Some(ref nm) = next_models {
                writes.push((
                    paths.models_path.clone(),
                    models.as_ref().map(|_| models_raw),
                    encode_json(nm)?,
                ));
            }
            let backups = commit_openclaw_writes(&writes, now_secs, "写入 OpenClaw 配置文件")?;
            Ok(OpenClawApplyResult {
                paths: paths.clone(),
                backup_paths: backups,
                provider_id: request.provider_id.clone(),
                model: request.model.clone(),
                api: request.api.clone(),
                auth_style: request.auth_style.clone(),
                created: cfg.is_none(),
                written_digest: cfg_digest,
                models_json_synced: models_synced,
                restored_default: false,
            })
        },
    )
}

#[inline(never)]
pub fn restore_openclaw_default(
    data_dir: &Path,
    paths: &OpenClawPaths,
    now_secs: f64,
    expected_version: Option<&str>,
) -> CoreResult<OpenClawApplyResult> {
    with_external_config_lock(
        data_dir,
        &paths.config_path,
        Duration::from_secs(10),
        |_| {
            let (cfg, cfg_raw, digest) = read_json_file(&paths.config_path, "openclaw.json")?;
            if let Some(expected) = expected_version {
                if expected != digest {
                    return Err(CoreError::Validation(
                        "OpenClaw 配置文件刚刚被其他程序修改，请重新确认后再操作".to_string(),
                    ));
                }
            }
            let (auth, auth_raw, _) =
                read_json_file(&paths.auth_profiles_path, "auth-profiles.json")?;
            let (models, models_raw, _) = read_json_file(&paths.models_path, "models.json")?;
            let (next_cfg, next_auth, next_models) =
                plan_openclaw_restore(cfg.as_ref(), auth.as_ref(), models.as_ref());

            let mut writes = Vec::new();
            let mut out_digest = digest;
            if let Some(ref nc) = next_cfg {
                let bytes = encode_json(nc)?;
                out_digest = sha256_hex(&bytes);
                writes.push((paths.config_path.clone(), Some(cfg_raw), bytes));
            }
            if let Some(ref na) = next_auth {
                writes.push((
                    paths.auth_profiles_path.clone(),
                    Some(auth_raw),
                    encode_json(na)?,
                ));
            }
            let models_synced = next_models.is_some();
            if let Some(ref nm) = next_models {
                writes.push((
                    paths.models_path.clone(),
                    Some(models_raw),
                    encode_json(nm)?,
                ));
            }
            let backups = if writes.is_empty() {
                Vec::new()
            } else {
                commit_openclaw_writes(&writes, now_secs, "恢复 OpenClaw 默认配置")?
            };
            Ok(OpenClawApplyResult {
                paths: paths.clone(),
                backup_paths: backups,
                provider_id: String::new(),
                model: String::new(),
                api: String::new(),
                auth_style: String::new(),
                created: false,
                written_digest: out_digest,
                models_json_synced: models_synced,
                restored_default: true,
            })
        },
    )
}
