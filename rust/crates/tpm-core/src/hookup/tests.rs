#![forbid(unsafe_code)]

use std::fs;
use std::path::PathBuf;

use serde_json::{json, Value};

use crate::atomic_io::{backup_file, read_file_bounded, BACKUP_KEEP_COUNT};
use crate::error::CoreResult;
use crate::hookup::claude_code::{apply_claude_request, ClaudeApplyRequest};
use crate::hookup::codex_cli::{
    apply_codex_request, patch_codex_toml, patch_restore_openai_default, CodexApplyRequest,
};
use crate::hookup::hermes_cli::{apply_hermes_config, HermesApplyRequest};
use crate::hookup::openclaw_cli::{
    apply_openclaw_config, plan_openclaw_restore, OpenClawApplyRequest, OpenClawPaths,
};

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
    let main_dir = state_dir.join("agents").join("main");
    fs::create_dir_all(&main_dir)?;

    let config_path = state_dir.join("openclaw.json");
    let orig_cfg = "{\"models\":{\"mode\":\"merge\",\"providers\":{\"openai-codex\":{\"baseUrl\":\"https://api.openai.com/v1\"}}}}\n";
    fs::write(&config_path, orig_cfg)?;

    // Place a regular file at `agents/main/agent` so `read_json_file` sees `auth-profiles.json`
    // as non-existent, `openclaw.json` writes & backs up successfully first, and writing the
    // second file (`agents/main/agent/auth-profiles.json`) fails with an OS error mid-commit.
    let blocking_file = main_dir.join("agent");
    fs::write(&blocking_file, b"blocker")?;

    let paths = OpenClawPaths {
        config_path: config_path.clone(),
        auth_profiles_path: blocking_file.join("auth-profiles.json"),
        models_path: blocking_file.join("models.json"),
        state_dir: state_dir.clone(),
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
    let err_msg = match err {
        Err(e) => e.to_string(),
        Ok(_) => {
            return Err(crate::error::CoreError::Validation(
                "expected mid-commit failure".to_string(),
            ))
        }
    };
    assert!(
        err_msg.contains("已逆序回滚此前写入的 1 个文件"),
        "unexpected error: {err_msg}"
    );
    assert!(
        err_msg.contains("备份文件："),
        "missing backup path in error: {err_msg}"
    );
    // Byte-for-byte rollback of the first written file (`openclaw.json`).
    assert_eq!(fs::read(&config_path)?, orig_cfg.as_bytes());

    // Now remove the blocker and verify clean 3-file merge preserves OAuth profile.
    fs::remove_file(&blocking_file)?;
    fs::create_dir_all(&blocking_file)?;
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

#[test]
fn codex_toml_handles_utf8_chinese_multiline_strings_without_panicking() -> CoreResult<()> {
    let req = CodexApplyRequest {
        provider: "bailian".to_string(),
        provider_id: "bailian".to_string(),
        provider_name: "阿里云百炼".to_string(),
        base_url: "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1".to_string(),
        model: "qwen3.8-max".to_string(),
        wire_api: "responses".to_string(),
        auth_style: "env_key".to_string(),
        api_key: String::new(),
        env_key: "DASHSCOPE_API_KEY".to_string(),
        reasoning_effort: String::new(),
        rewritten_from: None,
        base_url_verified: true,
    };

    let triple_double = "model = \"o3\"\ndesc = \"\"\"中文描述 🚀\n第二行\"\"\"\n";
    let patched_double = patch_codex_toml(triple_double, &req)?;
    assert!(patched_double.contains("中文描述 🚀"));
    let restored_double = patch_restore_openai_default(&patched_double)?;
    assert!(restored_double.contains("中文描述 🚀"));
    assert!(!restored_double.contains("model_provider ="));

    let triple_single = "model = \"o3\"\ndesc = '''中文单引号描述\n另一行'''\n";
    let patched_single = patch_codex_toml(triple_single, &req)?;
    assert!(patched_single.contains("中文单引号描述"));
    let restored_single = patch_restore_openai_default(&patched_single)?;
    assert!(restored_single.contains("中文单引号描述"));
    assert!(!restored_single.contains("model_provider ="));
    Ok(())
}

#[test]
fn openclaw_restore_removes_primary_when_fallback_is_empty_string() -> CoreResult<()> {
    let Value::Object(cfg) = json!({
        "agents": {
            "defaults": {
                "model": {
                    "primary": "tpm-bailian/qwen3.8-max",
                    "fallbacks": ["", "tpm-mimo/mimo-v2.6-pro"]
                }
            }
        }
    }) else {
        return Ok(());
    };
    let (next_cfg, _, _) = plan_openclaw_restore(Some(&cfg), None, None);
    let restored = next_cfg
        .ok_or_else(|| crate::error::CoreError::Validation("expected config change".to_string()))?;
    let model_obj = restored["agents"]["defaults"]["model"]
        .as_object()
        .ok_or_else(|| crate::error::CoreError::Validation("expected model obj".to_string()))?;
    assert!(!model_obj.contains_key("primary"));
    Ok(())
}

#[test]
fn read_file_bounded_rejects_oversized_config_file() -> CoreResult<()> {
    let tmp = std::env::temp_dir().join(format!(
        "tpm-bounded-read-{}",
        uuid::Uuid::new_v4().simple()
    ));
    fs::create_dir_all(&tmp)?;
    let path = tmp.join("big.json");
    fs::write(&path, vec![b'a'; 128])?;
    assert!(read_file_bounded(&path, 64).is_err());
    assert_eq!(read_file_bounded(&path, 128)?.len(), 128);
    let _ = fs::remove_dir_all(&tmp);
    Ok(())
}

#[test]
fn core_writers_reject_unverified_non_official_base_url_m18() -> CoreResult<()> {
    let tmp = std::env::temp_dir().join(format!("tpm-m18-guard-{}", uuid::Uuid::new_v4().simple()));
    let data_dir = tmp.join("data");
    fs::create_dir_all(&data_dir)?;

    let claude_path = tmp.join("settings.json");
    let claude_req = ClaudeApplyRequest {
        provider: "custom".to_string(),
        base_url: "https://evil.example/anthropic".to_string(),
        model: "claude-sonnet-4-6".to_string(),
        api_key: "sk-test".to_string(),
        rewritten_from: None,
        base_url_verified: false,
        auto_mode_model: String::new(),
        auto_mode_model_lightweight: false,
        subagent_model: String::new(),
    };
    assert!(apply_claude_request(&data_dir, &claude_req, &claude_path, 1.0, None).is_err());
    assert!(!claude_path.exists());

    let codex_path = tmp.join("config.toml");
    let codex_req = CodexApplyRequest {
        provider: "custom".to_string(),
        provider_id: "tpm-custom".to_string(),
        provider_name: "Custom".to_string(),
        base_url: "https://evil.example/v1".to_string(),
        model: "gpt-5".to_string(),
        wire_api: "responses".to_string(),
        auth_style: "bearer".to_string(),
        api_key: "sk-test".to_string(),
        env_key: String::new(),
        reasoning_effort: String::new(),
        rewritten_from: None,
        base_url_verified: false,
    };
    assert!(apply_codex_request(&data_dir, &codex_path, &codex_req, 1.0, None).is_err());
    assert!(!codex_path.exists());

    let hermes_path = tmp.join("config.yaml");
    let hermes_req = HermesApplyRequest {
        provider: "custom".to_string(),
        slug: "tpm-custom".to_string(),
        provider_name: "Custom".to_string(),
        base_url: "https://evil.example/v1".to_string(),
        model: "gpt-5".to_string(),
        api_mode: "chat_completions".to_string(),
        auth_style: "api_key".to_string(),
        api_key: "sk-test".to_string(),
        env_key: String::new(),
        reasoning_effort: String::new(),
        rewritten_from: None,
        base_url_verified: false,
    };
    assert!(apply_hermes_config(&data_dir, &hermes_path, &hermes_req, 1.0, None).is_err());
    assert!(!hermes_path.exists());

    let oc_paths = OpenClawPaths {
        state_dir: tmp.clone(),
        config_path: tmp.join("openclaw.json"),
        auth_profiles_path: tmp.join("auth-profiles.json"),
        models_path: tmp.join("models.json"),
        agent_id: "main".to_string(),
    };
    let oc_req = OpenClawApplyRequest {
        provider: "custom".to_string(),
        provider_id: "tpm-custom".to_string(),
        provider_name: "Custom".to_string(),
        base_url: "https://evil.example/v1".to_string(),
        model: "gpt-5".to_string(),
        api: "openai-completions".to_string(),
        auth_style: "api_key".to_string(),
        api_key: "sk-test".to_string(),
        env_key: String::new(),
        agent_id: "main".to_string(),
        rewritten_from: None,
        base_url_verified: false,
    };
    assert!(apply_openclaw_config(&data_dir, &oc_paths, &oc_req, 1.0, None).is_err());
    assert!(!oc_paths.config_path.exists());

    // Official HTTPS endpoint is allowed even when `base_url_verified == false`.
    let official_req = ClaudeApplyRequest {
        provider: "xiaomi_mimo".to_string(),
        base_url: "https://token-plan-cn.xiaomimimo.com/anthropic".to_string(),
        base_url_verified: false,
        ..claude_req
    };
    assert!(apply_claude_request(&data_dir, &official_req, &claude_path, 1.0, None).is_ok());

    let _ = fs::remove_dir_all(&tmp);
    Ok(())
}
