#![forbid(unsafe_code)]

//! Unified 9-CLI environment-override path resolver with strict test isolation.
//! When `home_override.is_some()`, `HookupEnv::for_home` returns `HookupEnv::empty()`
//! so tests can never escape temp directories onto host user CLI configs.

use std::path::{Path, PathBuf};

use tpm_core::hookup::claude_code::resolve_settings_path;
use tpm_core::hookup::codex_cli::resolve_codex_config_path;
use tpm_core::hookup::hermes_cli::resolve_hermes_config_path;
use tpm_core::hookup::kimi_cli::resolve_kimi_config_path;
use tpm_core::hookup::minimax_cli::resolve_minimax_config_path;
use tpm_core::hookup::openclaw_cli::{resolve_openclaw_paths, OpenClawPaths};
use tpm_core::hookup::opencode_cli::resolve_opencode_config_path;
use tpm_core::hookup::qwen_cli::resolve_qwen_config_path;
use tpm_core::hookup::zcode_cli::resolve_zcode_config_path;

fn non_empty_env(name: &str) -> Option<String> {
    std::env::var(name)
        .ok()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
}

pub(crate) fn user_home() -> PathBuf {
    std::env::var_os("USERPROFILE")
        .or_else(|| std::env::var_os("HOME"))
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."))
}

pub(crate) fn resolve_home(home_override: Option<&Path>) -> PathBuf {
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
                .openclaw_paths(home, "default")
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
            "opencode" => cfg_hit || self.opencode_db_path(home).exists(),
            "kimi_code" => cfg_hit || home.join(".kimi-code").exists(),
            "zcode" => cfg_hit || home.join(".zcode").exists(),
            "minimax_code" => cfg_hit || home.join(".minimax").exists(),
            "qwen_code" => cfg_hit || home.join(".qwen").exists(),
            _ => false,
        }
    }
}
