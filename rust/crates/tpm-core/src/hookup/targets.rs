#![forbid(unsafe_code)]

//! Declarative multi-CLI hookup target registry
//! (parity with `src/token_plan_monitor/core/hookup_targets.py`).

use crate::error::{CoreError, CoreResult};
use crate::providers::{PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO};

pub const HOOKUP_TARGET_ORDER: &[&str] = &[
    "claude",
    "codex",
    "hermes",
    "openclaw",
    "opencode",
    "kimi_code",
    "zcode",
    "minimax_code",
    "qwen_code",
];
pub const GENERIC_HOOKUP_TARGET_IDS: &[&str] = &[
    "hermes",
    "openclaw",
    "opencode",
    "kimi_code",
    "zcode",
    "minimax_code",
    "qwen_code",
];
pub const SUPPORTED_GENERIC_PROVIDERS: &[&str] =
    &[PROVIDER_VOLCENGINE, PROVIDER_BAILIAN, PROVIDER_XIAOMI_MIMO];

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum CliTarget {
    Claude,
    Codex,
    Hermes,
    OpenClaw,
    OpenCode,
    KimiCode,
    ZCode,
    MiniMaxCode,
    QwenCode,
}

impl CliTarget {
    pub const ALL: &[Self] = &[
        Self::Claude,
        Self::Codex,
        Self::Hermes,
        Self::OpenClaw,
        Self::OpenCode,
        Self::KimiCode,
        Self::ZCode,
        Self::MiniMaxCode,
        Self::QwenCode,
    ];

    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Claude => "claude",
            Self::Codex => "codex",
            Self::Hermes => "hermes",
            Self::OpenClaw => "openclaw",
            Self::OpenCode => "opencode",
            Self::KimiCode => "kimi_code",
            Self::ZCode => "zcode",
            Self::MiniMaxCode => "minimax_code",
            Self::QwenCode => "qwen_code",
        }
    }

    pub fn from_id(id: &str) -> Option<Self> {
        match id.trim() {
            "claude" => Some(Self::Claude),
            "codex" => Some(Self::Codex),
            "hermes" => Some(Self::Hermes),
            "openclaw" => Some(Self::OpenClaw),
            "opencode" => Some(Self::OpenCode),
            "kimi_code" => Some(Self::KimiCode),
            "zcode" => Some(Self::ZCode),
            "minimax_code" => Some(Self::MiniMaxCode),
            "qwen_code" => Some(Self::QwenCode),
            _ => None,
        }
    }

    pub const fn spec(self) -> &'static HookupTargetSpec {
        match self {
            Self::Claude => &HOOKUP_TARGETS[0],
            Self::Codex => &HOOKUP_TARGETS[1],
            Self::Hermes => &HOOKUP_TARGETS[2],
            Self::OpenClaw => &HOOKUP_TARGETS[3],
            Self::OpenCode => &HOOKUP_TARGETS[4],
            Self::KimiCode => &HOOKUP_TARGETS[5],
            Self::ZCode => &HOOKUP_TARGETS[6],
            Self::MiniMaxCode => &HOOKUP_TARGETS[7],
            Self::QwenCode => &HOOKUP_TARGETS[8],
        }
    }
}

#[derive(Debug, Clone, Copy)]
pub struct HookupTargetSpec {
    pub target: CliTarget,
    pub id: &'static str,
    pub display_name: &'static str,
    pub brand_icon: &'static str,
    pub catalog_scope: &'static str,
    pub supported_providers: &'static [&'static str],
    pub api_modes: &'static [(&'static str, &'static str)],
    pub allowed_api_modes: &'static [&'static str],
    pub default_api_mode: &'static str,
    pub auth_styles: &'static [(&'static str, &'static str)],
    pub allowed_auth_styles: &'static [&'static str],
    pub default_auth_style: &'static str,
    pub supports_reasoning_effort: bool,
    pub supports_local_proxy: bool,
    pub supports_restore_default: bool,
    pub requires_process_stopped: bool,
    pub primary_button_label: &'static str,
    pub restore_button_label: &'static str,
    pub env_override_hint: &'static str,
}

impl HookupTargetSpec {
    pub fn is_anthropic_mode(&self, api_mode: &str) -> bool {
        if self.target == CliTarget::Claude {
            return true;
        }
        let raw = api_mode.trim();
        let mode = if raw.is_empty() {
            self.default_api_mode
        } else {
            raw
        };
        let lower = mode.to_ascii_lowercase();
        matches!(
            lower.as_str(),
            "anthropic" | "anthropic_messages" | "anthropic-messages"
        )
    }

    pub fn supports_anthropic_mode(&self) -> bool {
        self.target == CliTarget::Claude
            || self.allowed_api_modes.iter().any(|m| {
                matches!(
                    *m,
                    "anthropic" | "anthropic_messages" | "anthropic-messages"
                )
            })
    }

    pub fn supports_api_mode(&self, mode_lower: &str) -> bool {
        mode_lower.is_empty() || self.allowed_api_modes.contains(&mode_lower)
    }

    pub fn supports_auth_style(&self, auth_lower: &str) -> bool {
        auth_lower.is_empty() || self.allowed_auth_styles.contains(&auth_lower)
    }

    pub fn catalog_scope_for(&self, api_mode: &str) -> &'static str {
        if matches!(self.target, CliTarget::Claude | CliTarget::Codex) {
            return self.catalog_scope;
        }
        if self.is_anthropic_mode(api_mode) {
            "anthropic"
        } else {
            "openai"
        }
    }

    pub fn managed_provider_id<'a>(&self, provider: &'a str) -> &'a str {
        if matches!(self.target, CliTarget::Claude | CliTarget::Codex) {
            return provider;
        }
        match provider {
            PROVIDER_VOLCENGINE => "tpm-volcengine",
            PROVIDER_BAILIAN => "tpm-bailian",
            PROVIDER_XIAOMI_MIMO => "tpm-mimo",
            _ => "tpm-custom",
        }
    }
}

pub const HOOKUP_TARGETS: &[HookupTargetSpec] = &[
    HookupTargetSpec {
        target: CliTarget::Claude,
        id: "claude",
        display_name: "Claude Code",
        brand_icon: "claude_code",
        catalog_scope: "claude",
        supported_providers: SUPPORTED_GENERIC_PROVIDERS,
        api_modes: &[],
        allowed_api_modes: &["anthropic", "anthropic_messages", "anthropic-messages"],
        default_api_mode: "",
        auth_styles: &[],
        allowed_auth_styles: &["api_key"],
        default_auth_style: "api_key",
        supports_reasoning_effort: false,
        supports_local_proxy: true,
        supports_restore_default: false,
        requires_process_stopped: false,
        primary_button_label: "写入 Claude 配置",
        restore_button_label: "恢复 Claude 默认",
        env_override_hint: "CLAUDE_CONFIG_DIR",
    },
    HookupTargetSpec {
        target: CliTarget::Codex,
        id: "codex",
        display_name: "Codex",
        brand_icon: "codex",
        catalog_scope: "codex",
        supported_providers: SUPPORTED_GENERIC_PROVIDERS,
        api_modes: &[],
        allowed_api_modes: &["responses", "chat"],
        default_api_mode: "",
        auth_styles: &[],
        allowed_auth_styles: &["bearer", "env_key"],
        default_auth_style: "api_key",
        supports_reasoning_effort: true,
        supports_local_proxy: true,
        supports_restore_default: true,
        requires_process_stopped: false,
        primary_button_label: "写入 Codex 配置",
        restore_button_label: "恢复 OpenAI 默认",
        env_override_hint: "CODEX_HOME",
    },
    HookupTargetSpec {
        target: CliTarget::Hermes,
        id: "hermes",
        display_name: "Hermes",
        brand_icon: "hermes",
        catalog_scope: "openai",
        supported_providers: SUPPORTED_GENERIC_PROVIDERS,
        api_modes: &[
            ("chat_completions", "Chat Completions（OpenAI 兼容）"),
            ("codex_responses", "Codex Responses"),
            ("anthropic_messages", "Anthropic Messages"),
        ],
        allowed_api_modes: &["chat_completions", "codex_responses", "anthropic_messages"],
        default_api_mode: "chat_completions",
        auth_styles: &[
            ("api_key", "直写 API Key (0o600)"),
            ("env_key", "环境变量 key_env"),
        ],
        allowed_auth_styles: &["api_key", "env_key"],
        default_auth_style: "api_key",
        supports_reasoning_effort: true,
        supports_local_proxy: true,
        supports_restore_default: true,
        requires_process_stopped: false,
        primary_button_label: "写入 Hermes 配置",
        restore_button_label: "恢复 Hermes 默认",
        env_override_hint: "HERMES_HOME",
    },
    HookupTargetSpec {
        target: CliTarget::OpenClaw,
        id: "openclaw",
        display_name: "OpenClaw",
        brand_icon: "openclaw",
        catalog_scope: "openai",
        supported_providers: SUPPORTED_GENERIC_PROVIDERS,
        api_modes: &[
            ("openai-completions", "OpenAI Completions"),
            ("openai-responses", "OpenAI Responses"),
            ("anthropic-messages", "Anthropic Messages"),
        ],
        allowed_api_modes: &[
            "openai-completions",
            "openai-responses",
            "anthropic-messages",
        ],
        default_api_mode: "openai-completions",
        auth_styles: &[
            ("api_key", "直写 API Key (0o600)"),
            ("env_key", "环境变量 SecretRef"),
        ],
        allowed_auth_styles: &["api_key", "env_key"],
        default_auth_style: "api_key",
        supports_reasoning_effort: false,
        supports_local_proxy: true,
        supports_restore_default: true,
        requires_process_stopped: false,
        primary_button_label: "写入 OpenClaw 配置",
        restore_button_label: "恢复 OpenClaw 默认",
        env_override_hint: "OPENCLAW_CONFIG_PATH",
    },
    HookupTargetSpec {
        target: CliTarget::OpenCode,
        id: "opencode",
        display_name: "OpenCode",
        brand_icon: "opencode",
        catalog_scope: "openai",
        supported_providers: SUPPORTED_GENERIC_PROVIDERS,
        api_modes: &[
            ("openai-completions", "OpenAI Completions"),
            ("openai-responses", "OpenAI Responses"),
        ],
        allowed_api_modes: &["openai-completions", "openai-responses"],
        default_api_mode: "openai-completions",
        auth_styles: &[
            ("api_key", "直写 API Key (0o600)"),
            ("env_key", "环境变量 {env:VAR}"),
        ],
        allowed_auth_styles: &["api_key", "env_key"],
        default_auth_style: "api_key",
        supports_reasoning_effort: false,
        supports_local_proxy: true,
        supports_restore_default: true,
        requires_process_stopped: false,
        primary_button_label: "写入 OpenCode 配置",
        restore_button_label: "恢复 OpenCode 默认",
        env_override_hint: "OPENCODE_CONFIG",
    },
    HookupTargetSpec {
        target: CliTarget::KimiCode,
        id: "kimi_code",
        display_name: "Kimi Code",
        brand_icon: "kimi",
        catalog_scope: "openai",
        supported_providers: SUPPORTED_GENERIC_PROVIDERS,
        api_modes: &[
            ("openai", "OpenAI Chat Completions"),
            ("openai_responses", "OpenAI Responses"),
            ("anthropic", "Anthropic Messages"),
        ],
        allowed_api_modes: &["openai", "openai_responses", "anthropic"],
        default_api_mode: "openai",
        auth_styles: &[
            ("api_key", "直写 API Key (0o600)"),
            ("env_key", "环境变量 api_key_env"),
        ],
        allowed_auth_styles: &["api_key", "env_key"],
        default_auth_style: "api_key",
        supports_reasoning_effort: false,
        supports_local_proxy: true,
        supports_restore_default: true,
        requires_process_stopped: false,
        primary_button_label: "写入 Kimi Code 配置",
        restore_button_label: "恢复 Kimi Code 默认",
        env_override_hint: "KIMI_CODE_HOME",
    },
    HookupTargetSpec {
        target: CliTarget::ZCode,
        id: "zcode",
        display_name: "ZCode",
        brand_icon: "zcode",
        catalog_scope: "openai",
        supported_providers: SUPPORTED_GENERIC_PROVIDERS,
        api_modes: &[
            ("openai-chat-completions", "OpenAI Chat Completions"),
            ("openai-responses", "OpenAI Responses"),
            ("anthropic-messages", "Anthropic Messages"),
        ],
        allowed_api_modes: &[
            "openai-chat-completions",
            "openai-responses",
            "anthropic-messages",
        ],
        default_api_mode: "openai-chat-completions",
        auth_styles: &[("api_key", "直写 API Key (0o600)")],
        allowed_auth_styles: &["api_key"],
        default_auth_style: "api_key",
        supports_reasoning_effort: false,
        supports_local_proxy: true,
        supports_restore_default: true,
        requires_process_stopped: true,
        primary_button_label: "写入 ZCode 配置",
        restore_button_label: "恢复 ZCode 默认",
        env_override_hint: "ZCODE_PERSONAL_PROVIDER_CONFIG_FILE",
    },
    HookupTargetSpec {
        target: CliTarget::MiniMaxCode,
        id: "minimax_code",
        display_name: "MiniMax Code",
        brand_icon: "minimax",
        catalog_scope: "openai",
        supported_providers: SUPPORTED_GENERIC_PROVIDERS,
        api_modes: &[
            ("openai-completions", "OpenAI Completions"),
            ("openai-responses", "OpenAI Responses"),
            ("anthropic-messages", "Anthropic Messages"),
        ],
        allowed_api_modes: &[
            "openai-completions",
            "openai-responses",
            "anthropic-messages",
        ],
        default_api_mode: "openai-completions",
        auth_styles: &[("api_key", "直写 API Key (0o600)")],
        allowed_auth_styles: &["api_key"],
        default_auth_style: "api_key",
        supports_reasoning_effort: false,
        supports_local_proxy: true,
        supports_restore_default: true,
        requires_process_stopped: false,
        primary_button_label: "写入 MiniMax Code 配置",
        restore_button_label: "恢复 MiniMax Code 默认",
        env_override_hint: "MINIMAX_DATA_DIR",
    },
    HookupTargetSpec {
        target: CliTarget::QwenCode,
        id: "qwen_code",
        display_name: "Qwen Code",
        brand_icon: "qwen",
        catalog_scope: "openai",
        supported_providers: SUPPORTED_GENERIC_PROVIDERS,
        api_modes: &[
            ("openai-completions", "OpenAI Completions"),
            ("openai-responses", "OpenAI Responses"),
            ("anthropic-messages", "Anthropic Messages"),
        ],
        allowed_api_modes: &[
            "openai-completions",
            "openai-responses",
            "anthropic-messages",
        ],
        default_api_mode: "openai-completions",
        auth_styles: &[
            ("api_key", "直写 API Key (env + envKey)"),
            ("env_key", "环境变量 envKey"),
        ],
        allowed_auth_styles: &["api_key", "env_key"],
        default_auth_style: "api_key",
        supports_reasoning_effort: false,
        supports_local_proxy: true,
        supports_restore_default: true,
        requires_process_stopped: false,
        primary_button_label: "写入 Qwen Code 配置",
        restore_button_label: "恢复 Qwen Code 默认",
        env_override_hint: "QWEN_HOME",
    },
];

pub fn get_hookup_target(target_id: &str) -> CoreResult<&'static HookupTargetSpec> {
    HOOKUP_TARGETS
        .iter()
        .find(|t| t.id == target_id)
        .ok_or_else(|| CoreError::Validation(format!("未知的接入目标：{target_id}")))
}
