#![forbid(unsafe_code)]

//! Official 21-agent public update-check endpoint registry:
//! 11 unconditionally verified public read-only endpoints,
//! 3 conditional deferred tracks (0 HTTP requests),
//! and 7 closed-source `Local-Only` apps (0 HTTP requests).

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum EndpointClass {
    VerifiedPublic,
    Deferred,
    LocalOnly,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum VersionJsonField {
    Version,
    TagName,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct AgentUpdateEndpointSpec {
    pub agent_id: &'static str,
    pub class: EndpointClass,
    pub url: Option<&'static str>,
    pub json_field: Option<VersionJsonField>,
    pub update_command: Option<&'static str>,
    pub release_url: Option<&'static str>,
}

const fn pub_spec(
    agent_id: &'static str,
    url: &'static str,
    json_field: VersionJsonField,
    update_command: Option<&'static str>,
    release_url: Option<&'static str>,
) -> AgentUpdateEndpointSpec {
    AgentUpdateEndpointSpec {
        agent_id,
        class: EndpointClass::VerifiedPublic,
        url: Some(url),
        json_field: Some(json_field),
        update_command,
        release_url,
    }
}

const fn inert_spec(agent_id: &'static str, class: EndpointClass) -> AgentUpdateEndpointSpec {
    AgentUpdateEndpointSpec {
        agent_id,
        class,
        url: None,
        json_field: None,
        update_command: None,
        release_url: None,
    }
}

pub const OPENCODE_PRIMARY_NPM_PACKAGE: &str = "@opencode/cli";
pub const OPENCODE_LEGACY_NPM_PACKAGE: &str = "opencode-ai";

/// Complete 21-agent endpoint registry: 11 VerifiedPublic, 3 Deferred, 7 LocalOnly.
pub const UPDATE_ENDPOINTS: &[AgentUpdateEndpointSpec] = &[
    pub_spec(
        "claude_code",
        "https://registry.npmjs.org/@anthropic-ai/claude-code/latest",
        VersionJsonField::Version,
        Some("npm i -g @anthropic-ai/claude-code@latest"),
        Some("https://www.npmjs.com/package/@anthropic-ai/claude-code"),
    ),
    pub_spec(
        "codex",
        "https://registry.npmjs.org/@openai/codex/latest",
        VersionJsonField::Version,
        Some("npm i -g @openai/codex@latest"),
        Some("https://www.npmjs.com/package/@openai/codex"),
    ),
    pub_spec(
        "openclaw",
        "https://registry.npmjs.org/openclaw/latest",
        VersionJsonField::Version,
        Some("npm i -g openclaw@latest"),
        Some("https://www.npmjs.com/package/openclaw"),
    ),
    pub_spec(
        "opencode",
        "https://api.github.com/repos/anomalyco/opencode/releases/latest",
        VersionJsonField::TagName,
        Some("npm i -g @opencode/cli@latest"),
        Some("https://github.com/anomalyco/opencode/releases/latest"),
    ),
    pub_spec(
        "hermes",
        "https://api.github.com/repos/NousResearch/hermes-agent/releases/latest",
        VersionJsonField::TagName,
        Some("hermes update"),
        Some("https://github.com/NousResearch/hermes-agent/releases/latest"),
    ),
    pub_spec(
        "qwen_code",
        "https://registry.npmjs.org/@qwen-code/qwen-code/latest",
        VersionJsonField::Version,
        Some("npm i -g @qwen-code/qwen-code@latest"),
        Some("https://www.npmjs.com/package/@qwen-code/qwen-code"),
    ),
    pub_spec(
        "gemini_cli",
        "https://registry.npmjs.org/@google/gemini-cli/latest",
        VersionJsonField::Version,
        Some("npm i -g @google/gemini-cli@latest"),
        Some("https://www.npmjs.com/package/@google/gemini-cli"),
    ),
    pub_spec(
        "kimi_code",
        "https://registry.npmjs.org/@moonshot-ai/kimi-code/latest",
        VersionJsonField::Version,
        Some("npm i -g @moonshot-ai/kimi-code@latest"),
        Some("https://www.npmjs.com/package/@moonshot-ai/kimi-code"),
    ),
    pub_spec(
        "copilot_cli",
        "https://registry.npmjs.org/@github/copilot/latest",
        VersionJsonField::Version,
        Some("npm i -g @github/copilot@latest"),
        Some("https://www.npmjs.com/package/@github/copilot"),
    ),
    pub_spec(
        "cline",
        "https://open-vsx.org/api/saoudrizwan/claude-dev/latest",
        VersionJsonField::Version,
        None,
        Some("https://github.com/cline/cline/releases/latest"),
    ),
    pub_spec(
        "roo_code",
        "https://open-vsx.org/api/RooVeterinaryInc/roo-cline/latest",
        VersionJsonField::Version,
        None,
        Some("https://github.com/RooCodeInc/Roo-Code/releases/latest"),
    ),
    // 3 conditional / CLI-track-only endpoints (deferred -> 0 HTTP requests).
    inert_spec("mimo_code", EndpointClass::Deferred),
    inert_spec("minimax_code", EndpointClass::Deferred),
    inert_spec("dsh", EndpointClass::Deferred),
    // 7 strictly Local-Only closed-source desktop/IDE apps (0 HTTP requests).
    inert_spec("zcode", EndpointClass::LocalOnly),
    inert_spec("antigravity", EndpointClass::LocalOnly),
    inert_spec("trae", EndpointClass::LocalOnly),
    inert_spec("qoder", EndpointClass::LocalOnly),
    inert_spec("cursor", EndpointClass::LocalOnly),
    inert_spec("windsurf", EndpointClass::LocalOnly),
    inert_spec("kiro", EndpointClass::LocalOnly),
];

pub fn endpoint_spec_for(agent_id: &str) -> Option<&'static AgentUpdateEndpointSpec> {
    UPDATE_ENDPOINTS.iter().find(|e| e.agent_id == agent_id)
}
