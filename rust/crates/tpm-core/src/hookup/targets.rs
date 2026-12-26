#![forbid(unsafe_code)]

//! Declarative multi-CLI hookup target registry
//! (parity with `src/token_plan_monitor/core/hookup_targets.py`).

use crate::error::{CoreError, CoreResult};
use crate::providers::{PROVIDER_BAILIAN, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO};

pub const HOOKUP_TARGET_ORDER: &[&str] = &["claude", "codex", "hermes", "openclaw", "opencode"];
pub const GENERIC_HOOKUP_TARGET_IDS: &[&str] = &["hermes", "openclaw", "opencode"];
pub const SUPPORTED_GENERIC_PROVIDERS: &[&str] =
    &[PROVIDER_VOLCENGINE, PROVIDER_BAILIAN, PROVIDER_XIAOMI_MIMO];

#[derive(Debug, Clone, Copy)]
pub struct HookupTargetSpec {
    pub id: &'static str,
    pub display_name: &'static str,
    pub brand_icon: &'static str,
    pub catalog_scope: &'static str,
    pub supported_providers: &'static [&'static str],
    pub api_modes: &'static [(&'static str, &'static str)],
    pub default_api_mode: &'static str,
    pub auth_styles: &'static [(&'static str, &'static str)],
    pub default_auth_style: &'static str,
    pub supports_reasoning_effort: bool,
    pub supports_local_proxy: bool,
    pub supports_restore_default: bool,
}

impl HookupTargetSpec {
    pub fn is_anthropic_mode(&self, api_mode: &str) -> bool {
        let mode = if api_mode.trim().is_empty() {
            self.default_api_mode
        } else {
            api_mode.trim()
        };
        matches!(mode, "anthropic_messages" | "anthropic-messages")
    }

    pub fn catalog_scope_for(&self, api_mode: &str) -> &'static str {
        if matches!(self.id, "claude" | "codex") {
            return self.catalog_scope;
        }
        if self.is_anthropic_mode(api_mode) {
            "anthropic"
        } else {
            "openai"
        }
    }

    pub fn managed_provider_id<'a>(&self, provider: &'a str) -> &'a str {
        match self.id {
            "hermes" | "openclaw" | "opencode" => match provider {
                PROVIDER_VOLCENGINE => "tpm-volcengine",
                PROVIDER_BAILIAN => "tpm-bailian",
                PROVIDER_XIAOMI_MIMO => "tpm-mimo",
                _ => "tpm-custom",
            },
            _ => provider,
        }
    }
}

pub const HOOKUP_TARGETS: &[HookupTargetSpec] = &[
    HookupTargetSpec {
        id: "claude",
        display_name: "Claude Code",
        brand_icon: "claude_code",
        catalog_scope: "claude",
        supported_providers: SUPPORTED_GENERIC_PROVIDERS,
        api_modes: &[],
        default_api_mode: "",
        auth_styles: &[],
        default_auth_style: "api_key",
        supports_reasoning_effort: false,
        supports_local_proxy: true,
        supports_restore_default: false,
    },
    HookupTargetSpec {
        id: "codex",
        display_name: "Codex",
        brand_icon: "codex",
        catalog_scope: "codex",
        supported_providers: SUPPORTED_GENERIC_PROVIDERS,
        api_modes: &[],
        default_api_mode: "",
        auth_styles: &[],
        default_auth_style: "api_key",
        supports_reasoning_effort: true,
        supports_local_proxy: true,
        supports_restore_default: true,
    },
    HookupTargetSpec {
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
        default_api_mode: "chat_completions",
        auth_styles: &[
            ("api_key", "直写 API Key (0o600)"),
            ("env_key", "环境变量 key_env"),
        ],
        default_auth_style: "api_key",
        supports_reasoning_effort: true,
        supports_local_proxy: true,
        supports_restore_default: true,
    },
    HookupTargetSpec {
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
        default_api_mode: "openai-completions",
        auth_styles: &[
            ("api_key", "直写 API Key (0o600)"),
            ("env_key", "环境变量 SecretRef"),
        ],
        default_auth_style: "api_key",
        supports_reasoning_effort: false,
        supports_local_proxy: true,
        supports_restore_default: true,
    },
    HookupTargetSpec {
        id: "opencode",
        display_name: "OpenCode",
        brand_icon: "opencode",
        catalog_scope: "openai",
        supported_providers: SUPPORTED_GENERIC_PROVIDERS,
        api_modes: &[
            ("openai-completions", "OpenAI Completions"),
            ("openai-responses", "OpenAI Responses"),
        ],
        default_api_mode: "openai-completions",
        auth_styles: &[
            ("api_key", "直写 API Key (0o600)"),
            ("env_key", "环境变量 {env:VAR}"),
        ],
        default_auth_style: "api_key",
        supports_reasoning_effort: false,
        supports_local_proxy: true,
        supports_restore_default: true,
    },
];

pub fn get_hookup_target(target_id: &str) -> CoreResult<&'static HookupTargetSpec> {
    HOOKUP_TARGETS
        .iter()
        .find(|t| t.id == target_id)
        .ok_or_else(|| CoreError::Validation(format!("未知的接入目标：{target_id}")))
}
