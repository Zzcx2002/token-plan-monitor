use std::fs;
use std::io;
use std::path::PathBuf;

use serde_json::{json, Value};

use crate::atomic_io::atomic_write_bytes;
use crate::error::CoreError;
use crate::hook::install::{
    has_tpm_hook_for_target, install_l1_hooks_atomic, install_l1_hooks_atomic_with_writer,
    merge_hook_remove_for_target, rollback_hook_journal, HookInstallTarget,
    CLOSED_SOURCE_IDE_AGENTS,
};
use crate::hookup::probe::HookupEnv;
use crate::schema::read_json_value;

type TestResult = Result<(), Box<dyn std::error::Error>>;

struct TmpDir(PathBuf);
impl TmpDir {
    fn new(tag: &str) -> Result<Self, io::Error> {
        let p = std::env::temp_dir().join(format!(
            "tpm-hook-install-{tag}-{}",
            uuid::Uuid::new_v4().simple()
        ));
        fs::create_dir_all(&p)?;
        Ok(Self(p))
    }
}
impl Drop for TmpDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
fn multi_target_idempotent_install_and_remove_preserve_user_config() -> TestResult {
    let dir = TmpDir::new("multi")?;
    let home = dir.0.join("home");
    let data = dir.0.join("data");
    fs::create_dir_all(home.join(".claude"))?;
    fs::create_dir_all(&data)?;
    let claude_path = home.join(".claude").join("settings.json");
    let initial = json!({
        "theme": "dark",
        "hooks": {
            "UserPromptSubmit": [
                { "matcher": "custom", "hooks": [{ "type": "command", "command": "echo keep" }] }
            ]
        }
    });
    fs::write(&claude_path, serde_json::to_string_pretty(&initial)?)?;

    let env = HookupEnv::empty();
    let targets = vec![
        "claude_code".to_string(),
        "qwen_code".to_string(),
        "gemini_cli".to_string(),
        "copilot_cli".to_string(),
    ];
    let r1 = install_l1_hooks_atomic(&data, &home, &env, &targets, "tpm.exe");
    assert!(r1.succeeded, "err={:?}", r1.error_zh);
    assert_eq!(r1.installed_agents.len(), 4);
    let r2 = install_l1_hooks_atomic(&data, &home, &env, &targets, "tpm.exe");
    assert!(
        r2.succeeded,
        "idempotent reinstall failed: {:?}",
        r2.error_zh
    );

    for t in [
        HookInstallTarget::ClaudeCode,
        HookInstallTarget::QwenCode,
        HookInstallTarget::GeminiCli,
        HookInstallTarget::CopilotCli,
    ] {
        let p = t.resolve_path(&home, &env);
        assert!(has_tpm_hook_for_target(t, &p), "missing hook for {t:?}");
    }

    let c_doc: Value = read_json_value(&claude_path)?.unwrap_or_default();
    assert_eq!(c_doc["theme"], "dark");
    let ups = c_doc["hooks"]["UserPromptSubmit"]
        .as_array()
        .ok_or("missing UserPromptSubmit")?;
    assert_eq!(ups.len(), 2, "must preserve user hook + 1 TPM hook");

    let mut c_map = c_doc.as_object().cloned().unwrap_or_default();
    let removed = merge_hook_remove_for_target(HookInstallTarget::ClaudeCode, &mut c_map);
    assert_eq!(removed, 3);
    assert_eq!(
        c_map["hooks"]["UserPromptSubmit"].as_array().map(Vec::len),
        Some(1)
    );
    Ok(())
}

#[test]
fn d40_refuses_closed_source_ides_without_touching_disk() -> TestResult {
    let dir = TmpDir::new("d40")?;
    let home = dir.0.join("home");
    let data = dir.0.join("data");
    fs::create_dir_all(&home)?;
    fs::create_dir_all(&data)?;
    let env = HookupEnv::empty();
    for &ide in CLOSED_SOURCE_IDE_AGENTS {
        let rep = install_l1_hooks_atomic(&data, &home, &env, &[ide.to_string()], "tpm.exe");
        assert!(!rep.succeeded);
        assert!(rep.error_zh.as_deref().is_some_and(|m| m.contains("D-40")));
        assert_eq!(rep.failed_agent.as_deref(), Some(ide));
    }
    assert_eq!(fs::read_dir(&home)?.count(), 0);
    Ok(())
}

#[test]
fn injected_io_error_rolls_back_byte_for_byte_with_zero_partials() -> TestResult {
    let dir = TmpDir::new("rb-io")?;
    let home = dir.0.join("home");
    let data = dir.0.join("data");
    fs::create_dir_all(home.join(".claude"))?;
    fs::create_dir_all(&data)?;
    let claude_path = home.join(".claude").join("settings.json");
    let orig = b"{\n  \"theme\": \"dark\",\n  \"keep_spacing\":   true\n}\n";
    fs::write(&claude_path, orig)?;
    let qwen_path = home.join(".qwen").join("settings.json");

    let env = HookupEnv::empty();
    let targets = vec!["claude_code".to_string(), "qwen_code".to_string()];
    let mut call_idx = 0usize;
    let rep =
        install_l1_hooks_atomic_with_writer(&data, &home, &env, &targets, "tpm.exe", |p, b| {
            call_idx += 1;
            if call_idx == 2 {
                return Err(CoreError::Io(io::Error::other("injected disk full")));
            }
            atomic_write_bytes(p, b, true)
        });

    assert!(!rep.succeeded);
    assert!(rep.rolled_back);
    assert!(rep.rollback_errors.is_empty());
    assert_eq!(rep.failed_agent.as_deref(), Some("qwen_code"));
    assert!(rep.error_zh.is_some());
    assert_eq!(fs::read(&claude_path)?, orig);
    assert!(!qwen_path.exists());
    for entry in fs::read_dir(home.join(".claude"))? {
        let name = entry?.file_name().to_string_lossy().to_string();
        assert!(!name.ends_with(".tmp"), "stray tmp file found: {name}");
    }
    Ok(())
}

#[test]
fn injected_permission_denied_rolls_back_and_reports_error() -> TestResult {
    let dir = TmpDir::new("rb-perm")?;
    let home = dir.0.join("home");
    let data = dir.0.join("data");
    fs::create_dir_all(home.join(".claude"))?;
    fs::create_dir_all(&data)?;
    let claude_path = home.join(".claude").join("settings.json");
    let orig = b"{\"user_key\": 123}\n";
    fs::write(&claude_path, orig)?;

    let env = HookupEnv::empty();
    let targets = vec!["claude_code".to_string(), "gemini_cli".to_string()];
    let mut calls = 0usize;
    let rep =
        install_l1_hooks_atomic_with_writer(&data, &home, &env, &targets, "tpm.exe", |p, b| {
            calls += 1;
            if calls == 2 {
                return Err(CoreError::Io(io::Error::new(
                    io::ErrorKind::PermissionDenied,
                    "access denied",
                )));
            }
            atomic_write_bytes(p, b, true)
        });

    assert!(!rep.succeeded);
    assert!(rep.rolled_back);
    assert_eq!(fs::read(&claude_path)?, orig);
    assert!(!home.join(".gemini").join("settings.json").exists());
    assert!(rep.error_zh.is_some());
    Ok(())
}

#[test]
fn journal_rollback_restores_exact_bytes_and_rejects_external_edits() -> TestResult {
    let dir = TmpDir::new("journal")?;
    let home = dir.0.join("home");
    let data = dir.0.join("data");
    fs::create_dir_all(home.join(".claude"))?;
    fs::create_dir_all(&data)?;
    let claude_path = home.join(".claude").join("settings.json");
    let orig = b"{\"theme\":\"warm\"}\n";
    fs::write(&claude_path, orig)?;

    let env = HookupEnv::empty();
    let rep = install_l1_hooks_atomic(
        &data,
        &home,
        &env,
        &["claude_code".to_string(), "copilot_cli".to_string()],
        "tpm.exe",
    );
    assert!(rep.succeeded);
    let copilot_path = home.join(".copilot").join("hooks").join("tpm-hooks.json");
    assert!(copilot_path.is_file());

    let restored = rollback_hook_journal(&data, &rep.journal).map_err(|e| e.join("; "))?;
    assert_eq!(restored.len(), 2);
    assert_eq!(fs::read(&claude_path)?, orig);
    assert!(!copilot_path.exists());

    // Reinstall, mutate externally, and assert rollback refuses to clobber user edit.
    let rep2 = install_l1_hooks_atomic(&data, &home, &env, &["claude_code".to_string()], "tpm.exe");
    assert!(rep2.succeeded);
    let user_edit = b"{\"theme\":\"edited_by_user\"}\n";
    fs::write(&claude_path, user_edit)?;
    let err = rollback_hook_journal(&data, &rep2.journal);
    assert!(err.is_err());
    assert_eq!(fs::read(&claude_path)?, user_edit);
    Ok(())
}

#[cfg(unix)]
#[test]
fn symlink_target_rejected_without_modification() -> TestResult {
    let dir = TmpDir::new("symlink-unix")?;
    let home = dir.0.join("home");
    let data = dir.0.join("data");
    fs::create_dir_all(home.join(".claude"))?;
    fs::create_dir_all(&data)?;
    let decoy = dir.0.join("decoy.json");
    fs::write(&decoy, b"{\"untouched\":true}\n")?;
    let link = home.join(".claude").join("settings.json");
    std::os::unix::fs::symlink(&decoy, &link)?;

    let rep = install_l1_hooks_atomic(
        &data,
        &home,
        &HookupEnv::empty(),
        &["claude_code".to_string()],
        "tpm.exe",
    );
    assert!(!rep.succeeded);
    assert_eq!(fs::read(&decoy)?, b"{\"untouched\":true}\n");
    Ok(())
}

#[cfg(windows)]
#[test]
fn windows_junction_rejected_without_modification() -> TestResult {
    use std::os::windows::process::CommandExt;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;

    let dir = TmpDir::new("junction-win")?;
    let home = dir.0.join("home");
    let data = dir.0.join("data");
    let real = dir.0.join("real_claude");
    fs::create_dir_all(&home)?;
    fs::create_dir_all(&data)?;
    fs::create_dir_all(&real)?;
    let decoy = real.join("settings.json");
    fs::write(&decoy, b"{\"untouched\":true}\n")?;
    let junc = home.join(".claude");
    let ok = std::process::Command::new("cmd")
        .args(["/C", "mklink", "/J"])
        .arg(&junc)
        .arg(&real)
        .creation_flags(CREATE_NO_WINDOW)
        .status()
        .map(|s| s.success())
        .unwrap_or(false);
    if ok {
        let rep = install_l1_hooks_atomic(
            &data,
            &home,
            &HookupEnv::empty(),
            &["claude_code".to_string()],
            "tpm.exe",
        );
        let _ = fs::remove_dir(&junc);
        assert!(!rep.succeeded);
        assert_eq!(fs::read(&decoy)?, b"{\"untouched\":true}\n");
    }
    Ok(())
}
