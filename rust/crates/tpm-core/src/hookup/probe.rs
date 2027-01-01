#![forbid(unsafe_code)]

//! Unified 9-CLI environment-override path resolver and disk status badge probe.
//! When `home_override.is_some()`, `HookupEnv::for_home` returns `HookupEnv::empty()`
//! so tests can never escape temp directories onto host user CLI configs.

use std::path::{Path, PathBuf};

use crate::atomic_io::{guard_safe_config_path, read_file_bounded, MAX_CONFIG_FILE_BYTES};
use crate::hookup::batch::BATCH_CLI_ORDER;
use crate::hookup::claude_code::resolve_settings_path;
use crate::hookup::codex_cli::resolve_codex_config_path;
use crate::hookup::hermes_cli::resolve_hermes_config_path;
use crate::hookup::kimi_cli::resolve_kimi_config_path;
use crate::hookup::minimax_cli::resolve_minimax_config_path;
use crate::hookup::openclaw_cli::{resolve_openclaw_paths, OpenClawPaths};
use crate::hookup::opencode_cli::resolve_opencode_config_path;
use crate::hookup::qwen_cli::resolve_qwen_config_path;
use crate::hookup::targets::CliTarget;
use crate::hookup::zcode_cli::resolve_zcode_config_path;

fn non_empty_env(name: &str) -> Option<String> {
    std::env::var(name)
        .ok()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
}

pub fn user_home() -> PathBuf {
    std::env::var_os("USERPROFILE")
        .or_else(|| std::env::var_os("HOME"))
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."))
}

pub fn resolve_home(home_override: Option<&Path>) -> PathBuf {
    home_override.map(PathBuf::from).unwrap_or_else(user_home)
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct HookupEnv {
    pub claude_config_dir: Option<String>,
    pub codex_home: Option<String>,
    pub hermes_home: Option<String>,
    pub local_appdata: Option<String>,
    pub openclaw_state_dir: Option<String>,
    pub openclaw_home: Option<String>,
    pub openclaw_config_path: Option<String>,
    pub opencode_config: Option<String>,
    pub xdg_config_home: Option<String>,
    pub xdg_data_home: Option<String>,
    pub opencode_data_dir: Option<String>,
    pub kimi_code_home: Option<String>,
    pub zcode_personal_provider_config_file: Option<String>,
    pub zcode_data_base_dir: Option<String>,
    pub home_env: Option<String>,
    pub minimax_data_dir: Option<String>,
    pub mavis_data_dir: Option<String>,
    pub minimax_profile: Option<String>,
    pub qwen_home: Option<String>,
}

impl HookupEnv {
    pub fn empty() -> Self {
        Self::default()
    }

    pub fn from_process() -> Self {
        Self {
            claude_config_dir: non_empty_env("CLAUDE_CONFIG_DIR"),
            codex_home: non_empty_env("CODEX_HOME"),
            hermes_home: non_empty_env("HERMES_HOME"),
            local_appdata: non_empty_env("LOCALAPPDATA"),
            openclaw_state_dir: non_empty_env("OPENCLAW_STATE_DIR"),
            openclaw_home: non_empty_env("OPENCLAW_HOME"),
            openclaw_config_path: non_empty_env("OPENCLAW_CONFIG_PATH"),
            opencode_config: non_empty_env("OPENCODE_CONFIG"),
            xdg_config_home: non_empty_env("XDG_CONFIG_HOME"),
            xdg_data_home: non_empty_env("XDG_DATA_HOME"),
            opencode_data_dir: non_empty_env("OPENCODE_DATA_DIR"),
            kimi_code_home: non_empty_env("KIMI_CODE_HOME"),
            zcode_personal_provider_config_file: non_empty_env(
                "ZCODE_PERSONAL_PROVIDER_CONFIG_FILE",
            ),
            zcode_data_base_dir: non_empty_env("ZCODE_DATA_BASE_DIR"),
            home_env: non_empty_env("HOME"),
            minimax_data_dir: non_empty_env("MINIMAX_DATA_DIR"),
            mavis_data_dir: non_empty_env("MAVIS_DATA_DIR"),
            minimax_profile: non_empty_env("MINIMAX_PROFILE"),
            qwen_home: non_empty_env("QWEN_HOME"),
        }
    }

    /// Returns `HookupEnv::empty()` whenever `home_override` is `Some` (test isolation).
    pub fn for_home(home_override: Option<&Path>) -> Self {
        if home_override.is_some() {
            Self::empty()
        } else {
            Self::from_process()
        }
    }

    pub fn claude_settings_path(&self, home: &Path) -> PathBuf {
        resolve_settings_path(self.claude_config_dir.as_deref(), home)
    }

    pub fn codex_config_path(&self, home: &Path) -> PathBuf {
        resolve_codex_config_path(self.codex_home.as_deref(), home)
    }

    pub fn hermes_config_path(&self, home: &Path) -> PathBuf {
        resolve_hermes_config_path(
            self.hermes_home.as_deref(),
            self.local_appdata.as_deref(),
            home,
            cfg!(windows),
        )
    }

    pub fn openclaw_paths(&self, home: &Path, agent_id: &str) -> Result<OpenClawPaths, String> {
        resolve_openclaw_paths(
            self.openclaw_state_dir.as_deref(),
            self.openclaw_home.as_deref(),
            self.openclaw_config_path.as_deref(),
            home,
            agent_id,
        )
        .map_err(|e| e.to_user_zh())
    }

    pub fn opencode_config_path(&self, home: &Path) -> PathBuf {
        resolve_opencode_config_path(
            self.opencode_config.as_deref(),
            self.xdg_config_home.as_deref(),
            home,
        )
    }

    pub fn opencode_db_path(&self, home: &Path) -> PathBuf {
        if let Some(raw) = self.opencode_data_dir.as_deref() {
            return PathBuf::from(raw).join("opencode.db");
        }
        let xdg = self
            .xdg_data_home
            .as_deref()
            .map(PathBuf::from)
            .unwrap_or_else(|| home.join(".local").join("share"));
        xdg.join("opencode").join("opencode.db")
    }

    pub fn kimi_config_path(&self, home: &Path) -> PathBuf {
        resolve_kimi_config_path(self.kimi_code_home.as_deref(), home)
    }

    pub fn zcode_config_path(&self, home: &Path) -> PathBuf {
        resolve_zcode_config_path(
            self.zcode_personal_provider_config_file.as_deref(),
            self.zcode_data_base_dir.as_deref(),
            self.home_env.as_deref(),
            home,
        )
    }

    pub fn minimax_config_path(&self, home: &Path) -> PathBuf {
        resolve_minimax_config_path(
            self.minimax_data_dir.as_deref(),
            self.mavis_data_dir.as_deref(),
            self.minimax_profile.as_deref(),
            home,
        )
    }

    pub fn qwen_config_path(&self, home: &Path) -> PathBuf {
        resolve_qwen_config_path(self.qwen_home.as_deref(), home)
    }

    /// Strict 9-CLI target resolver (fails closed on unknown target).
    pub fn resolve_target_path(
        &self,
        cli: &str,
        home: &Path,
        openclaw_agent_id: &str,
    ) -> Result<(PathBuf, Option<OpenClawPaths>), String> {
        match cli {
            "claude" => Ok((self.claude_settings_path(home), None)),
            "codex" => Ok((self.codex_config_path(home), None)),
            "hermes" => Ok((self.hermes_config_path(home), None)),
            "openclaw" => {
                let paths = self.openclaw_paths(home, openclaw_agent_id)?;
                Ok((paths.config_path.clone(), Some(paths)))
            }
            "opencode" => Ok((self.opencode_config_path(home), None)),
            "kimi_code" => Ok((self.kimi_config_path(home), None)),
            "zcode" => Ok((self.zcode_config_path(home), None)),
            "minimax_code" => Ok((self.minimax_config_path(home), None)),
            "qwen_code" => Ok((self.qwen_config_path(home), None)),
            other => Err(format!("未知的接入目标：{other}")),
        }
    }

    /// Primary config file path for display/probing across all 9 CLIs.
    pub fn cli_primary_path(&self, cli: &str, home: &Path) -> PathBuf {
        match cli {
            "claude" => self.claude_settings_path(home),
            "codex" => self.codex_config_path(home),
            "hermes" => self.hermes_config_path(home),
            "openclaw" => self
                .openclaw_paths(home, crate::hookup::openclaw_cli::DEFAULT_OPENCLAW_AGENT_ID)
                .map(|p| p.config_path)
                .unwrap_or_else(|_| home.join(".openclaw").join("openclaw.json")),
            "opencode" => self.opencode_config_path(home),
            "kimi_code" => self.kimi_config_path(home),
            "zcode" => self.zcode_config_path(home),
            "minimax_code" => self.minimax_config_path(home),
            "qwen_code" => self.qwen_config_path(home),
            _ => PathBuf::new(),
        }
    }

    /// Detect whether a CLI appears installed on disk (zero process spawn).
    pub fn is_cli_installed(&self, cli: &str, home: &Path) -> bool {
        let cfg = self.cli_primary_path(cli, home);
        let cfg_hit =
            !cfg.as_os_str().is_empty() && (cfg.exists() || cfg.parent().is_some_and(Path::exists));
        match cli {
            "claude" | "codex" => cfg_hit,
            "hermes" => cfg_hit || home.join(".hermes").exists(),
            "openclaw" => cfg_hit || home.join(".openclaw").exists(),
            "opencode" => {
                let win_local = cfg!(windows)
                    && self.local_appdata.as_deref().is_some_and(|la| {
                        Path::new(la).join("opencode").join("opencode.db").exists()
                    });
                cfg_hit || self.opencode_db_path(home).exists() || win_local
            }
            "kimi_code" => cfg_hit || home.join(".kimi-code").exists(),
            "zcode" => cfg_hit || home.join(".zcode").exists(),
            "minimax_code" => cfg_hit || home.join(".minimax").exists(),
            "qwen_code" => cfg_hit || home.join(".qwen").exists(),
            _ => false,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CliHookupProbe {
    pub cli_id: &'static str,
    pub cli_label: &'static str,
    pub installed: bool,
    pub resolved_path: PathBuf,
    pub status_badge: String,
}

/// Probe disk state using explicit `home` and `env`, distinguishing `"未安装"` vs `"原生默认"`.
pub fn probe_cli_hookup_badge_with_env(cli_id: &str, home: &Path, env: &HookupEnv) -> String {
    let path = env.cli_primary_path(cli_id, home);
    if path.as_os_str().is_empty() {
        return "未安装".to_string();
    }
    if guard_safe_config_path(&path).is_err() {
        return "无法读取".to_string();
    }
    if !path.is_file() {
        return if env.is_cli_installed(cli_id, home) {
            "原生默认".to_string()
        } else {
            "未安装".to_string()
        };
    }
    let Ok(raw) = read_file_bounded(&path, MAX_CONFIG_FILE_BYTES) else {
        return "无法读取".to_string();
    };
    let Ok(text) = std::str::from_utf8(&raw) else {
        return "无法读取".to_string();
    };
    let lower = text.to_ascii_lowercase();
    let has_tpm = lower.contains("tokenplanmonitor")
        || lower.contains("token-plan-monitor")
        || lower.contains("tpm-win")
        || lower.contains("tpm-volcengine")
        || lower.contains("tpm-bailian")
        || lower.contains("tpm-mimo")
        || lower.contains("tpm-custom");
    let has_custom_base = lower.contains("base_url")
        || lower.contains("baseurl")
        || lower.contains("anthropic_base_url");
    if has_tpm {
        "TPM 已接管".to_string()
    } else if has_custom_base {
        "自定义端点".to_string()
    } else {
        "已检测到配置".to_string()
    }
}

/// Probe real disk state for a CLI config file and return an honest status badge label.
pub fn probe_cli_hookup_badge(cli_id: &str) -> String {
    let env = HookupEnv::from_process();
    probe_cli_hookup_badge_with_env(cli_id, &user_home(), &env)
}

/// Probe all 9 CLIs in canonical order using explicit `home` and `env`.
pub fn probe_all_batch_clis_with_env(home: &Path, env: &HookupEnv) -> Vec<CliHookupProbe> {
    BATCH_CLI_ORDER
        .iter()
        .map(|&id| {
            let spec = CliTarget::from_id(id).unwrap_or(CliTarget::Claude).spec();
            CliHookupProbe {
                cli_id: spec.id,
                cli_label: spec.display_name,
                installed: env.is_cli_installed(id, home),
                resolved_path: env.cli_primary_path(id, home),
                status_badge: probe_cli_hookup_badge_with_env(id, home, env),
            }
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use std::fs;

    use super::*;

    struct TmpDir(PathBuf);
    impl TmpDir {
        fn new(tag: &str) -> Result<Self, std::io::Error> {
            let p = std::env::temp_dir().join(format!(
                "tpm-hookup-probe-{tag}-{}",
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
    fn for_home_override_is_isolated_and_badges_match() -> Result<(), Box<dyn std::error::Error>> {
        let dir = TmpDir::new("iso")?;
        let env = HookupEnv::for_home(Some(&dir.0));
        assert_eq!(env, HookupEnv::empty());
        assert_eq!(
            probe_cli_hookup_badge_with_env("claude", &dir.0, &env),
            "未安装"
        );

        let claude_dir = dir.0.join(".claude");
        fs::create_dir_all(&claude_dir)?;
        assert_eq!(
            probe_cli_hookup_badge_with_env("claude", &dir.0, &env),
            "原生默认"
        );
        fs::write(
            claude_dir.join("settings.json"),
            r#"{"env":{"ANTHROPIC_BASE_URL":"https://custom.example"}}"#,
        )?;
        assert_eq!(
            probe_cli_hookup_badge_with_env("claude", &dir.0, &env),
            "自定义端点"
        );
        fs::write(
            claude_dir.join("settings.json"),
            r#"{"env":{"TPM_TAG":"tokenplanmonitor"}}"#,
        )?;
        assert_eq!(
            probe_cli_hookup_badge_with_env("claude", &dir.0, &env),
            "TPM 已接管"
        );

        let probes = probe_all_batch_clis_with_env(&dir.0, &env);
        assert_eq!(probes.len(), 9);
        assert!(probes
            .iter()
            .any(|p| p.cli_id == "claude" && p.installed && p.status_badge == "TPM 已接管"));
        Ok(())
    }

    #[cfg(windows)]
    #[test]
    fn windows_junction_config_dir_reports_unreadable() -> Result<(), Box<dyn std::error::Error>> {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;

        let dir = TmpDir::new("junc")?;
        let real = dir.0.join("real");
        let junc = dir.0.join(".claude");
        fs::create_dir_all(&real)?;
        fs::write(real.join("settings.json"), r#"{"theme":"dark"}"#)?;
        let ok = std::process::Command::new("cmd")
            .args(["/C", "mklink", "/J"])
            .arg(&junc)
            .arg(&real)
            .creation_flags(CREATE_NO_WINDOW)
            .status()
            .map(|s| s.success())
            .unwrap_or(false);
        if ok {
            let env = HookupEnv::empty();
            let badge = probe_cli_hookup_badge_with_env("claude", &dir.0, &env);
            let _ = fs::remove_dir(&junc);
            assert_eq!(badge, "无法读取");
        }
        Ok(())
    }
}
