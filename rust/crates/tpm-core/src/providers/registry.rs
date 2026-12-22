#![forbid(unsafe_code)]

//! Provider registry metadata and default hookup URL builders
//! (parity with `src/token_plan_monitor/providers/registry.py`).

use crate::providers::models::{
    validate_region, ProviderErrorDetail, ProviderResult, PROVIDER_ANTIGRAVITY, PROVIDER_BAILIAN,
    PROVIDER_CODEX, PROVIDER_VOLCENGINE, PROVIDER_XIAOMI_MIMO,
};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ClaudeModelOption {
    pub id: &'static str,
    pub label: &'static str,
    pub lightweight: bool,
}

pub const BAILIAN_CLAUDE_MODELS: &[ClaudeModelOption] = &[
    ClaudeModelOption {
        id: "auto",
        label: "auto · 按请求自动匹配",
        lightweight: false,
    },
    ClaudeModelOption {
        id: "qwen3.8-max",
        label: "qwen3.8-max · 推理/视觉理解",
        lightweight: false,
    },
    ClaudeModelOption {
        id: "qwen3.8-flash",
        label: "qwen3.8-flash · 推理/视觉理解",
        lightweight: true,
    },
    ClaudeModelOption {
        id: "qwen3.7-max",
        label: "qwen3.7-max · 推理/文本",
        lightweight: false,
    },
    ClaudeModelOption {
        id: "qwen3.7-plus",
        label: "qwen3.7-plus · 推理/视觉理解",
        lightweight: false,
    },
    ClaudeModelOption {
        id: "qwen3.6-flash",
        label: "qwen3.6-flash · 推理/视觉理解",
        lightweight: true,
    },
    ClaudeModelOption {
        id: "deepseek-v4-pro",
        label: "deepseek-v4-pro · 推理/文本",
        lightweight: false,
    },
    ClaudeModelOption {
        id: "deepseek-v4.1-flash",
        label: "deepseek-v4.1-flash · 推理/视觉理解",
        lightweight: true,
    },
    ClaudeModelOption {
        id: "glm-5.3",
        label: "glm-5.3 · 推理/文本",
        lightweight: false,
    },
    ClaudeModelOption {
        id: "glm-5.2",
        label: "glm-5.2 · 推理/文本",
        lightweight: false,
    },
];

pub const MIMO_CLAUDE_MODELS: &[ClaudeModelOption] = &[
    ClaudeModelOption {
        id: "mimo-v2.6-pro",
        label: "mimo-v2.6-pro · 旗舰推理/代码",
        lightweight: false,
    },
    ClaudeModelOption {
        id: "mimo-v2-pro",
        label: "mimo-v2-pro · 推理/代码",
        lightweight: false,
    },
    ClaudeModelOption {
        id: "mimo-v2-flash",
        label: "mimo-v2-flash · 轻量高速",
        lightweight: true,
    },
];

#[derive(Debug, Clone, Copy)]
pub struct ProviderSpec {
    pub id: &'static str,
    pub label: &'static str,
    pub access_key_username: &'static str,
    pub secret_key_username: &'static str,
    pub default_region: &'static str,
    pub unit_label: &'static str,
    pub inference_key_username: &'static str,
    pub claude_base_url_template: &'static str,
    pub claude_base_url_verified: bool,
    pub claude_models: &'static [ClaudeModelOption],
    pub claude_default_model: &'static str,
    pub auth_mode: &'static str,
    pub supports_claude_hookup: bool,
    pub supports_codex_hookup: bool,
    pub codex_provider_id: &'static str,
    pub codex_base_url_template: &'static str,
    pub codex_base_url_verified: bool,
    pub codex_wire_api: &'static str,
    pub codex_env_key: &'static str,
    pub codex_models: &'static [ClaudeModelOption],
    pub codex_default_model: &'static str,
    pub brand_icon: &'static str,
}

impl ProviderSpec {
    fn safe_region(&self, region: &str) -> String {
        let trimmed = region.trim();
        let candidate = if trimmed.is_empty() {
            self.default_region
        } else {
            trimmed
        };
        validate_region(self.id, candidate).unwrap_or_else(|_| self.default_region.to_string())
    }

    pub fn default_claude_base_url(&self, region: &str, plan_type: &str) -> String {
        if self.id == PROVIDER_VOLCENGINE {
            return match plan_type {
                "agent_plan" => "https://ark.cn-beijing.volces.com/api/plan".to_string(),
                "coding_plan" => "https://ark.cn-beijing.volces.com/api/coding".to_string(),
                _ => String::new(),
            };
        }
        if self.id == PROVIDER_BAILIAN && plan_type == "coding_plan" {
            return "https://coding.dashscope.aliyuncs.com/apps/anthropic".to_string();
        }
        if self.claude_base_url_template.is_empty() {
            return String::new();
        }
        let reg = self.safe_region(region);
        self.claude_base_url_template.replace("{region}", &reg)
    }

    pub fn default_codex_base_url(&self, region: &str, plan_type: &str) -> String {
        if self.id == PROVIDER_VOLCENGINE {
            return match plan_type {
                "agent_plan" => "https://ark.cn-beijing.volces.com/api/plan/v3".to_string(),
                "coding_plan" => "https://ark.cn-beijing.volces.com/api/coding/v3".to_string(),
                _ => String::new(),
            };
        }
        if self.id == PROVIDER_BAILIAN {
            if plan_type == "coding_plan" {
                return "https://coding.dashscope.aliyuncs.com/v1".to_string();
            }
            if plan_type == "token_plan" {
                let reg = self.safe_region(region);
                return format!("https://token-plan.{reg}.maas.aliyuncs.com/compatible-mode/v1");
            }
        }
        if self.codex_base_url_template.is_empty() {
            return String::new();
        }
        let reg = self.safe_region(region);
        self.codex_base_url_template.replace("{region}", &reg)
    }

    pub fn default_codex_wire_api(&self, plan_type: &str) -> &'static str {
        if self.id == PROVIDER_BAILIAN {
            match plan_type {
                "token_plan" => return "responses",
                "coding_plan" => return "chat",
                _ => {}
            }
        }
        if self.codex_wire_api.is_empty() {
            "responses"
        } else {
            self.codex_wire_api
        }
    }

    pub fn default_openai_base_url(&self, region: &str, plan_type: &str) -> String {
        self.default_codex_base_url(region, plan_type)
    }

    pub fn default_hookup_base_url(&self, region: &str, api_mode: &str, plan_type: &str) -> String {
        if matches!(api_mode, "anthropic_messages" | "anthropic-messages") {
            self.default_claude_base_url(region, plan_type)
        } else {
            self.default_openai_base_url(region, plan_type)
        }
    }
}

pub const PROVIDERS: &[ProviderSpec] = &[
    ProviderSpec {
        id: PROVIDER_VOLCENGINE,
        label: "火山方舟",
        access_key_username: "volcengine_access_key_id",
        secret_key_username: "volcengine_secret_access_key",
        default_region: "cn-beijing",
        unit_label: "AFP",
        inference_key_username: "volcengine_inference_api_key",
        claude_base_url_template: "",
        claude_base_url_verified: true,
        claude_models: &[],
        claude_default_model: "",
        auth_mode: "ak_sk",
        supports_claude_hookup: true,
        supports_codex_hookup: true,
        codex_provider_id: "volcengine",
        codex_base_url_template: "",
        codex_base_url_verified: true,
        codex_wire_api: "responses",
        codex_env_key: "ARK_API_KEY",
        codex_models: &[],
        codex_default_model: "",
        brand_icon: "volcengine",
    },
    ProviderSpec {
        id: PROVIDER_BAILIAN,
        label: "阿里云百炼",
        access_key_username: "bailian_access_key_id",
        secret_key_username: "bailian_secret_access_key",
        default_region: "cn-beijing",
        unit_label: "额度",
        inference_key_username: "bailian_inference_api_key",
        claude_base_url_template: "https://token-plan.{region}.maas.aliyuncs.com/apps/anthropic",
        claude_base_url_verified: true,
        claude_models: BAILIAN_CLAUDE_MODELS,
        claude_default_model: "auto",
        auth_mode: "ak_sk",
        supports_claude_hookup: true,
        supports_codex_hookup: true,
        codex_provider_id: "bailian",
        codex_base_url_template: "https://token-plan.{region}.maas.aliyuncs.com/compatible-mode/v1",
        codex_base_url_verified: true,
        codex_wire_api: "responses",
        codex_env_key: "DASHSCOPE_API_KEY",
        codex_models: BAILIAN_CLAUDE_MODELS,
        codex_default_model: "auto",
        brand_icon: "bailian",
    },
    ProviderSpec {
        id: PROVIDER_ANTIGRAVITY,
        label: "Antigravity",
        access_key_username: "",
        secret_key_username: "",
        default_region: "local",
        unit_label: "Credits",
        inference_key_username: "",
        claude_base_url_template: "",
        claude_base_url_verified: false,
        claude_models: &[],
        claude_default_model: "",
        auth_mode: "local_ls",
        supports_claude_hookup: false,
        supports_codex_hookup: false,
        codex_provider_id: "",
        codex_base_url_template: "",
        codex_base_url_verified: false,
        codex_wire_api: "responses",
        codex_env_key: "",
        codex_models: &[],
        codex_default_model: "",
        brand_icon: "antigravity",
    },
    ProviderSpec {
        id: PROVIDER_XIAOMI_MIMO,
        label: "小米 MiMo",
        access_key_username: "xiaomi_mimo_access_key_id",
        secret_key_username: "xiaomi_mimo_token_plan_api_key",
        default_region: "cn",
        unit_label: "Credits",
        inference_key_username: "xiaomi_mimo_inference_api_key",
        claude_base_url_template: "https://token-plan-{region}.xiaomimimo.com/anthropic",
        claude_base_url_verified: true,
        claude_models: MIMO_CLAUDE_MODELS,
        claude_default_model: "mimo-v2.6-pro",
        auth_mode: "api_key",
        supports_claude_hookup: true,
        supports_codex_hookup: true,
        codex_provider_id: "mimo",
        codex_base_url_template: "https://token-plan-{region}.xiaomimimo.com/v1",
        codex_base_url_verified: true,
        codex_wire_api: "responses",
        codex_env_key: "MIMO_API_KEY",
        codex_models: MIMO_CLAUDE_MODELS,
        codex_default_model: "mimo-v2.6-pro",
        brand_icon: "xiaomi_mimo",
    },
    ProviderSpec {
        id: PROVIDER_CODEX,
        label: "Codex",
        access_key_username: "",
        secret_key_username: "",
        default_region: "local",
        unit_label: "",
        inference_key_username: "",
        claude_base_url_template: "",
        claude_base_url_verified: false,
        claude_models: &[],
        claude_default_model: "",
        auth_mode: "local_cli",
        supports_claude_hookup: false,
        supports_codex_hookup: false,
        codex_provider_id: "",
        codex_base_url_template: "",
        codex_base_url_verified: false,
        codex_wire_api: "responses",
        codex_env_key: "",
        codex_models: &[],
        codex_default_model: "",
        brand_icon: "codex",
    },
];

pub fn get_provider(provider: &str) -> ProviderResult<&'static ProviderSpec> {
    PROVIDERS
        .iter()
        .find(|spec| spec.id == provider)
        .ok_or_else(|| ProviderErrorDetail::configuration(format!("未知的服务商：{provider}")))
}
