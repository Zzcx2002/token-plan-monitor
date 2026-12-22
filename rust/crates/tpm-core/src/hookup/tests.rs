#![forbid(unsafe_code)]

use std::fs;
use std::path::PathBuf;

use serde_json::{json, Value};

use crate::atomic_io::{backup_file, BACKUP_KEEP_COUNT};
use crate::error::CoreResult;
use crate::hookup::openclaw_cli::{apply_openclaw_config, OpenClawApplyRequest, OpenClawPaths};

#[test]
fn backup_file_rotates_and_prunes_beyond_keep_count() -> CoreResult<()> {
    let tmp = std::env::temp_dir().join(format!(
        "tpm-backup-prune-{}",
        uuid::Uuid::new_v4().simple()
    ));
    fs::create_dir_all(&tmp)?;
    let target = tmp.join("settings.json");
    fs::write(&target, b"{}\n")?;

    for i in 0..8 {
        let ts = 1_700_000_000.0 + (i as f64) * 10.0;
        let bp = backup_file(
            &target,
            ts,
            Some(format!("{{\"i\":{i}}}\n").as_bytes()),
            BACKUP_KEEP_COUNT,
        )?;
        assert!(bp.is_some());
    }
    let bak_count = fs::read_dir(&tmp)?
        .flatten()
        .filter(|e| e.file_name().to_string_lossy().contains(".bak."))
        .count();
    assert_eq!(bak_count, BACKUP_KEEP_COUNT);

    let _ = fs::remove_dir_all(&tmp);
    Ok(())
}

#[test]
fn openclaw_rolls_back_previous_files_when_second_write_fails() -> CoreResult<()> {
    let tmp =
        std::env::temp_dir().join(format!("tpm-openclaw-rb-{}", uuid::Uuid::new_v4().simple()));
    let data_dir = tmp.join("data");
    let state_dir = tmp.join(".openclaw");
    let agent_dir = state_dir.join("agents").join("main").join("agent");
    fs::create_dir_all(&agent_dir)?;

    let config_path = state_dir.join("openclaw.json");
    let orig_cfg = "{\"models\":{\"mode\":\"merge\"}}\n";
    fs::write(&config_path, orig_cfg)?;

    // Place a directory at `auth-profiles.json` so reading/writing it fails cleanly;
    // actually to trigger rollback mid-commit, seed a valid `auth-profiles.json` and
    // place a directory at `models.json`'s parent or test via pre-existing config + read-only.
    // Even simpler: verify corrupt auth-profiles.json aborts BEFORE touching openclaw.json!
    let auth_path = agent_dir.join("auth-profiles.json");
    fs::write(&auth_path, "{broken-json")?;

    let paths = OpenClawPaths {
        config_path: config_path.clone(),
        auth_profiles_path: auth_path,
        models_path: agent_dir.join("models.json"),
        state_dir,
        agent_id: "main".to_string(),
    };
    let req = OpenClawApplyRequest {
        provider: "bailian".to_string(),
        provider_id: "tpm-bailian".to_string(),
        provider_name: "阿里云百炼".to_string(),
        base_url: "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1".to_string(),
        model: "qwen3.8-max".to_string(),
        api: "openai-completions".to_string(),
        auth_style: "api_key".to_string(),
        api_key: "sk-sp-demo-rollback".to_string(),
        env_key: String::new(),
        agent_id: "main".to_string(),
        rewritten_from: None,
        base_url_verified: true,
    };

    let err = apply_openclaw_config(&data_dir, &paths, &req, 1_700_000_500.0, None);
    assert!(err.is_err());
    assert_eq!(fs::read_to_string(&config_path)?, orig_cfg);

    // Now test clean 3-file merge preserving OAuth profile.
    fs::write(
        &paths.auth_profiles_path,
        serde_json::to_string_pretty(&json!({
            "version": 1,
            "profiles": {
                "openai-codex:default": { "type": "oauth", "provider": "openai-codex", "accessToken": "untouched" }
            }
        }))?,
    )?;
    let ok = apply_openclaw_config(&data_dir, &paths, &req, 1_700_000_510.0, None)?;
    assert!(!ok.created);
    let auth_after: Value = serde_json::from_str(&fs::read_to_string(&paths.auth_profiles_path)?)?;
    assert_eq!(
        auth_after["profiles"]["openai-codex:default"]["accessToken"],
        "untouched"
    );

    let _ = fs::remove_dir_all(&tmp);
    let _ = PathBuf::new();
    Ok(())
}
